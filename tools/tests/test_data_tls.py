"""TLS with the owner's own authority and client certificates (opendmtq_tools/data/db.py and settings.py), against the
run's MySQL, MariaDB or PostgreSQL server (OPENDMTQ_TEST_DATABASE_URL) whose certificate a test authority made for the
run signed, and which keeps an account that signs in only with a client certificate of that authority.

OPENDMTQ_TEST_TLS names the folder the runner made with the servers: ca.pem (the authority), ca-expired.pem (its name
and key under an ended certificate), server.pem and server.key
(its names the servers' addresses only), server-expired.pem (the same, ended: 127.0.0.1 among its names, for a
stand-in), client.pem and client.key (CN odq_x509), client-expired.pem and .key, client-encrypted.key
with key-password.txt, client-other.key (a key of no certificate here), other-ca.pem, other-client.pem and .key (of
another authority). The account odq_x509 has the test account's password (MySQL and MariaDB: REQUIRE X509;
PostgreSQL: `cert` over TLS only). OPENDMTQ_TEST_TLS_HOST: a name of the server its certificate does not hold."""

import os
import socket
import ssl
import struct
import threading
import unittest

from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import settings as st

from .test_data_common import backend_or_skip

# The account that signs in only with a client certificate the test authority signed.
CERT_ACCOUNT = "odq_x509"

# MySQL's capability flags a stand-in's greeting offers: 4.1's protocol and its sign-in, a plugin's name, and TLS.
MYSQL_CAPS = 0x00000001 | 0x00000200 | 0x00000800 | 0x00008000 | 0x00080000


def mysql_greeting():
    """A MySQL server's first packet (HandshakeV10) that offers TLS: what a client reads before it asks for TLS."""
    payload = (b"\x0a" + b"8.4.0-stand-in\x00" + struct.pack("<I", 1) + b"abcdefgh" + b"\x00"
               + struct.pack("<H", MYSQL_CAPS & 0xFFFF) + b"\x21" + struct.pack("<H", 2)
               + struct.pack("<H", MYSQL_CAPS >> 16) + bytes([21]) + b"\x00" * 10 + b"ijklmnopqrst\x00"
               + b"mysql_native_password\x00")
    # Three bytes of length, then the packet's number (0).
    return struct.pack("<I", len(payload))[:3] + b"\x00" + payload


def tls_stand_in(test, dialect, cert, key):
    """A stand-in server on 127.0.0.1 for one connection: it starts TLS as the dialect's server does (MySQL: a greeting
    that offers it, then the client's 36-byte request; PostgreSQL: the client's SSLRequest answered S) and shows cert.
    Returns its port; the test's cleanup closes it."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(10)
    test.addCleanup(listener.close)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)

    def serve():
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(10)
            try:
                if dialect == "mysql":
                    conn.sendall(mysql_greeting())
                    conn.recv(36)
                else:
                    conn.recv(8)
                    conn.sendall(b"S")
                # The handshake the client ends when it checks the certificate.
                server.wrap_socket(conn, server_side=True).close()
            except (OSError, ssl.SSLError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    return listener.getsockname()[1]


class TlsTest(unittest.TestCase):
    """The run's server and the test authority's folder, or the test skipped."""

    def setUp(self):
        self.s = backend_or_skip()
        self.folder = os.environ.get("OPENDMTQ_TEST_TLS", "")
        if not self.folder or not os.path.isfile(os.path.join(self.folder, "ca.pem")):
            self.skipTest("no test authority for this run (OPENDMTQ_TEST_TLS)")

    def file(self, name):
        """A file of the test authority's folder."""
        return os.path.join(self.folder, name)

    def connect(self, s):
        """A connection with settings s, closed at the test's end."""
        d = dbm.Database.connect(s, "test", timed=False)
        self.addCleanup(d.close)
        return d

    def why(self, s):
        """Why a connection with settings s cannot be made (a connect failure, as the pages get it)."""
        with self.assertRaises(dbm.DbError) as caught:
            self.connect(s)
        self.assertEqual(caught.exception.kind, "connect")
        return caught.exception.why

    def encrypted(self, d):
        """True when the connection is encrypted, as the server itself says."""
        if d.dialect == "pgsql":
            return bool(d.value("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"))
        row = d._raw("SHOW SESSION STATUS LIKE 'Ssl_cipher'").fetchone()
        return bool(row and row[1])

    def with_cert(self, cert="client.pem", key="client.key", **changes):
        """The certificate account's settings with a client certificate of the folder (verify against ca.pem unless
        changes say another mode)."""
        values = dict(user=CERT_ACCOUNT, tls="verify", ca=self.file("ca.pem"), cert=self.file(cert) if cert else "",
                      key=self.file(key) if key else "")
        values.update(changes)
        return self.s.copy(**values)


class ServerCertificate(TlsTest):
    """DB-071: the server's certificate of an authority of the owner's is checked against it (ca=) with the server's
    name; another authority, another name, an ended certificate or authority refused (certificate), an authority's
    file that is not there too (ca); on and prefer encrypted without the check; off plain."""

    def test_the_owners_authority(self):
        d = self.connect(self.s.copy(tls="verify", ca=self.file("ca.pem")))
        self.assertTrue(self.encrypted(d))
        # Another authority signed it not: refused, as a certificate this server does not trust.
        self.assertEqual(self.why(self.s.copy(tls="verify", ca=self.file("other-ca.pem"))), "certificate")
        # A name the certificate does not hold (the server's own name on the network: the certificate names its
        # address only).
        name = os.environ.get("OPENDMTQ_TEST_TLS_HOST", "")
        if name:
            self.assertEqual(self.why(self.s.copy(tls="verify", ca=self.file("ca.pem"), host=name)), "certificate")
        # An authority's file that is not there: said before any connection.
        self.assertEqual(self.why(self.s.copy(tls="verify", ca=self.file("no-such-ca.pem"))), "ca")
        # The authority's own certificate ended (its name and key, so that the chain is whole): refused too.
        if os.path.isfile(self.file("ca-expired.pem")):
            self.assertEqual(self.why(self.s.copy(tls="verify", ca=self.file("ca-expired.pem"))), "certificate")

    def test_an_expired_server_certificate(self):
        # A server whose certificate has ended: refused under verify. A stand-in on this container's own address shows
        # the servers' certificate already ended (the same authority, a name it holds: only its dates are wrong), as
        # each server starts its TLS (MySQL's greeting offers it, PostgreSQL answers S).
        if not os.path.isfile(self.file("server-expired.pem")):
            self.skipTest("no expired certificate in the test authority's folder")
        # The stand-in's address must be one of its names, so that only the dates are wrong (another maker's file may
        # name the servers' addresses alone).
        try:
            names = [v for k, v in ssl._ssl._test_decode_cert(self.file("server-expired.pem")).get("subjectAltName", ())
                     if k == "IP Address"]
        except (AttributeError, ssl.SSLError, OSError):
            names = ["127.0.0.1"]
        if "127.0.0.1" not in names:
            self.skipTest("the expired certificate does not name 127.0.0.1, the stand-in's address")
        for dialect in ("mysql", "pgsql"):
            port = tls_stand_in(self, dialect, self.file("server-expired.pem"), self.file("server.key"))
            s = self.s.copy(driver=dialect, host="127.0.0.1", port=port, tls="verify", ca=self.file("ca.pem"),
                            connect_timeout=5)
            with self.assertRaises(dbm.DbError) as caught:
                self.connect(s)
            self.assertEqual((caught.exception.kind, caught.exception.why), ("connect", "certificate"), dialect)
            self.assertIn("expired", str(dbm.socket_error(caught.exception)), dialect)

    def test_the_other_modes(self):
        # on and prefer take the certificate unchecked (the other authority given changes nothing), off is plain.
        self.assertTrue(self.encrypted(self.connect(self.s.copy(tls="on", ca=self.file("other-ca.pem")))))
        self.assertTrue(self.encrypted(self.connect(self.s.copy(tls="prefer"))))
        self.assertFalse(self.encrypted(self.connect(self.s.copy(tls="off"))))


class ClientCertificate(TlsTest):
    """DB-109: an account that signs in only with a client certificate (MySQL and MariaDB REQUIRE X509, PostgreSQL's
    cert): with one of the authority's, in every mode but off (prefer is on then); without one, with an expired one, with
    one of another authority, with a key that does not match it, with an encrypted key and a wrong password or none:
    refused, each with its reason."""

    def test_every_mode(self):
        for mode in ("verify", "on", "prefer"):
            d = self.connect(self.with_cert(tls=mode))
            self.assertTrue(self.encrypted(d), mode)
            self.assertEqual(d.value("SELECT 1"), 1)
        # The same from a DATABASE_URL, as an owner writes it.
        s = self.s
        scheme = {"mysql": "mysql", "mariadb": "mariadb", "pgsql": "postgres"}[s.dialect]
        url = (f"{scheme}://{CERT_ACCOUNT}@{s.host}:{s.port}/{s.name}?tls=verify&ca={self.file('ca.pem')}"
               f"&cert={self.file('client.pem')}&key={self.file('client.key')}")
        self.assertTrue(self.encrypted(self.connect(st.parse(url, password=s.password))))

    def test_refused(self):
        pgsql = self.s.dialect == "pgsql"
        # None given: PostgreSQL says it wants one; MySQL and MariaDB say only that the sign-in failed (1045), which over
        # TLS is the password or a client certificate (DB-151).
        self.assertEqual(self.why(self.with_cert(cert="", key="")), "client_cert_needed" if pgsql else "login_cert")
        # Without TLS at all: PostgreSQL's rule takes encrypted connections only; MySQL's sign-in fails, and again over
        # TLS without a certificate.
        self.assertEqual(self.why(self.with_cert(cert="", key="", tls="off")), "tls_needed" if pgsql else "login_cert")
        # Expired, or of an authority the server does not trust: the server refuses it in the handshake.
        self.assertEqual(self.why(self.with_cert("client-expired.pem", "client-expired.key")), "client_cert_refused")
        self.assertEqual(self.why(self.with_cert("other-client.pem", "other-client.key")), "client_cert_refused")
        # A key that does not match the certificate, a certificate's file that is no certificate: said before any
        # connection.
        self.assertEqual(self.why(self.with_cert(key="client-other.key")), "client_cert")
        self.assertEqual(self.why(self.with_cert(cert="client.key")), "client_cert")
        self.assertEqual(self.why(self.with_cert(cert="no-such.pem")), "client_cert")

    def test_an_encrypted_key(self):
        with open(self.file("key-password.txt"), encoding="utf-8") as f:
            password = f.read().splitlines()[0]
        d = self.connect(self.with_cert(key="client-encrypted.key", key_password=password))
        self.assertTrue(self.encrypted(d))
        # A wrong password, or none: the key cannot be read (and nothing asks for it on a console).
        self.assertEqual(self.why(self.with_cert(key="client-encrypted.key", key_password="wrong")), "client_cert")
        self.assertEqual(self.why(self.with_cert(key="client-encrypted.key")), "client_cert")

    def test_an_account_without_the_rule_takes_one_too(self):
        # The test account (a password alone) with the same certificate given: the server takes both.
        d = self.connect(self.with_cert(user=self.s.user))
        self.assertTrue(self.encrypted(d))
