"""DATABASE_URL and its password (opendmtq_tools/data/settings.py): the table of examples both languages run
(server/schema/settings.json, the PHP layer's file), and the forms around it: a password typed into the URL as it is,
its own variable and its file, the address shown without it, every URL the layer cannot open refused with what is wrong."""

import json
import os
import tempfile
import unittest

from opendmtq_tools.data import schema as sm
from opendmtq_tools.data import settings as st

# The shared examples, the PHP layer's file.
EXAMPLES = os.path.join(sm.schema_folder(), "settings.json")


class Forms(unittest.TestCase):
    """DB-073: each form of DATABASE_URL and what it names, a client certificate and its key among the options."""

    def test_sqlite(self):
        self.assertEqual(st.parse("sqlite:/srv/opendmtq/dmtq.db3").path, "/srv/opendmtq/dmtq.db3")
        self.assertEqual(st.parse("sqlite:///srv/opendmtq/dmtq.db3").path, "/srv/opendmtq/dmtq.db3")
        self.assertEqual(st.parse("sqlite:data/state/dmtq.db3", root="/opt/odq/").path, "/opt/odq/data/state/dmtq.db3")
        self.assertEqual(st.parse("sqlite:///C:/OpenDMTQ/data/dmtq.db3").path, "C:/OpenDMTQ/data/dmtq.db3")
        self.assertEqual(st.parse("sqlite:D:\\OpenDMTQ\\dmtq.db3").path, "D:\\OpenDMTQ\\dmtq.db3")
        self.assertEqual(st.parse("sqlite:/srv/my%20db.db3").path, "/srv/my db.db3")
        self.assertTrue(st.parse("sqlite:/x.db3").is_sqlite())

    def test_network(self):
        s = st.parse("mysql://opendmtq@192.168.1.20:3307/opendmtq")
        self.assertEqual((s.driver, s.user, s.host, s.port, s.name, s.password, s.password_from),
                         ("mysql", "opendmtq", "192.168.1.20", 3307, "opendmtq", "", ""))
        self.assertEqual((st.parse("mariadb://u@db/n").port, st.parse("mariadb://u@db/n").dialect), (3306, "mariadb"))
        self.assertEqual(st.parse("postgres://u@db/n").port, 5432)
        self.assertEqual(st.parse("postgresql://u@db/n").driver, "pgsql")
        self.assertEqual(st.parse("  POSTGRES://u@db/n ").driver, "pgsql")
        v6 = st.parse("postgres://u@[fd00::5]:5433/n")
        self.assertEqual((v6.host, v6.port), ("fd00::5", 5433))

    def test_options(self):
        s = st.parse("postgres://u@db/n?tls=verify&ca=/run/ca.pem&connect_timeout=2&lock_timeout=9&statement_timeout=0"
                     "&schema=odq&persistent=yes")
        self.assertEqual((s.tls, s.ca, s.connect_timeout, s.lock_timeout, s.statement_timeout, s.schema, s.persistent),
                         ("verify", "/run/ca.pem", 2, 9, 0, "odq", True))
        d = st.parse("mysql://u@db/n")
        self.assertEqual((d.tls, d.connect_timeout, d.lock_timeout, d.statement_timeout, d.persistent),
                         ("prefer", 5, 5, 30, False))
        self.assertEqual(d.for_tool().statement_timeout, 0)
        self.assertEqual(d.statement_timeout, 30)

    def test_client_certificate(self):
        # A client certificate and its key beside the authority (an @ in a path is the option's, not the account's).
        s = st.parse("mysql://opendmtq@192.168.1.20/opendmtq?tls=verify&ca=/run/secrets/ca.pem"
                     "&cert=/run/secrets/client.pem&key=/certs/a@b/client.key")
        self.assertEqual((s.user, s.host, s.tls, s.ca, s.cert, s.key, s.key_password, s.key_password_from),
                         ("opendmtq", "192.168.1.20", "verify", "/run/secrets/ca.pem", "/run/secrets/client.pem",
                          "/certs/a@b/client.key", "", ""))
        # Under the default prefer, on (a server that asks for one takes no plain connection); verify stays verify.
        self.assertEqual(st.parse("postgres://u@db/n?cert=/c.pem&key=/c.key").tls, "on")
        self.assertEqual(st.parse("postgres://u@db/n?tls=prefer&cert=/c.pem&key=/c.key").tls, "on")


class Passwords(unittest.TestCase):
    """DB-074: the password from DATABASE_PASSWORD_FILE (its first line), else DATABASE_PASSWORD (when not empty), else
    the URL's own (percent-encoded or typed as it is); a client key's from DATABASE_KEY_PASSWORD_FILE, else
    DATABASE_KEY_PASSWORD; never in the address the pages show."""

    def test_typed_into_the_url(self):
        for password in ("pa#ss/wo?rd@x", "a:b:c", "한글 암호"):
            raw = st.parse(f"mysql://opendmtq:{password}@db.example:3306/opendmtq?tls=off")
            self.assertEqual((raw.password, raw.password_from), (password, "url"))
            self.assertEqual((raw.host, raw.name, raw.tls), ("db.example", "opendmtq", "off"))
        self.assertEqual(st.parse("postgres://u:%23%2F%3F%40%3A@db/n").password, "#/?@:")

    def test_its_variable_and_its_file(self):
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "db-password")
            with open(secret, "w", encoding="utf-8", newline="") as f:
                f.write("from-the-file\r\nsecond line\n")
            env = {"DATABASE_URL": "mysql://u:in-url@db/n", "DATABASE_PASSWORD": "from-the-variable",
                   "DATABASE_PASSWORD_FILE": secret}
            self.assertEqual((st.from_environment(env).password, st.from_environment(env).password_from),
                             ("from-the-file", "file"))
            del env["DATABASE_PASSWORD_FILE"]
            self.assertEqual(st.from_environment(env).password_from, "env")
            # An empty variable is no password of its own: the URL's counts.
            env["DATABASE_PASSWORD"] = ""
            self.assertEqual(st.from_environment(env).password, "in-url")
            env["DATABASE_PASSWORD_FILE"] = os.path.join(d, "missing")
            with self.assertRaises(st.SettingsError) as caught:
                st.from_environment(env)
            self.assertEqual(caught.exception.why, "password_file")

    def test_the_keys_password(self):
        # The client key's password: its file's first line, else its variable (when not empty); never in the URL, the
        # address shown or repr().
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "key-password")
            with open(secret, "w", encoding="utf-8", newline="") as f:
                f.write("key-from-the-file\r\nsecond line\n")
            env = {"DATABASE_URL": "mysql://u:p@db/n?cert=/c.pem&key=/c.key", "DATABASE_KEY_PASSWORD": "key-from-env",
                   "DATABASE_KEY_PASSWORD_FILE": secret}
            s = st.from_environment(env)
            self.assertEqual((s.key_password, s.key_password_from, s.password_from), ("key-from-the-file", "file", "url"))
            self.assertNotIn("key-from", repr(s) + s.shown())
            del env["DATABASE_KEY_PASSWORD_FILE"]
            self.assertEqual((st.from_environment(env).key_password, st.from_environment(env).key_password_from),
                             ("key-from-env", "env"))
            env["DATABASE_KEY_PASSWORD"] = ""
            self.assertEqual(st.from_environment(env).key_password_from, "")
            env["DATABASE_KEY_PASSWORD_FILE"] = os.path.join(d, "missing")
            with self.assertRaises(st.SettingsError) as caught:
                st.from_environment(env)
            self.assertEqual(caught.exception.why, "key_password_file")
        self.assertEqual(st.parse("mysql://u@db/n?cert=/c.pem&key=/c.key", key_password="k").key_password, "k")

    def test_a_file_named_from_the_install_s_folder(self):
        # DB-174: .env names the server's own password files from the install's folder (data/secrets/...): read from
        # OPENDMTQ_ROOT, whichever folder the install was copied to; an absolute one (a Docker or Kubernetes secret) as
        # it is; the cache's alike (before: only an absolute path read, and data/ and .env copied to another folder
        # named the old one's files).
        from opendmtq_tools.data import cache as data_cache
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "data", "secrets"))
            for name, text in (("database-password", "db-word\n"), ("database-key-password", "key-word\n"),
                               ("cache-password", "cache-word\n")):
                with open(os.path.join(d, "data", "secrets", name), "w", encoding="utf-8") as f:
                    f.write(text)
            env = {"DATABASE_URL": "mysql://u@db/n?cert=/c.pem&key=/c.key", "OPENDMTQ_ROOT": d,
                   "DATABASE_PASSWORD_FILE": "data/secrets/database-password",
                   "DATABASE_KEY_PASSWORD_FILE": "data/secrets/database-key-password"}
            s = st.from_environment(env)
            self.assertEqual((s.password, s.password_from, s.key_password), ("db-word", "file", "key-word"))
            cache = data_cache.from_environment({"CACHE_URL": "redis://cachebox:6379/0", "OPENDMTQ_ROOT": d,
                                                 "CACHE_PASSWORD_FILE": "data/secrets/cache-password"})
            self.assertEqual(cache.password, "cache-word")
            # Absolute: as it is.
            env.update(DATABASE_PASSWORD_FILE=os.path.join(d, "data", "secrets", "database-password"), OPENDMTQ_ROOT="/nowhere")
            env["DATABASE_KEY_PASSWORD_FILE"] = os.path.join(d, "data", "secrets", "database-key-password")
            self.assertEqual(st.from_environment(env).password, "db-word")

    def test_never_shown(self):
        s = st.parse("mysql://opendmtq:hunter2@192.168.1.20:3306/opendmtq")
        self.assertEqual(s.shown(), "mysql://opendmtq@192.168.1.20:3306/opendmtq")
        self.assertNotIn("hunter2", repr(s))
        self.assertEqual(st.parse("postgres://u:p@[fd00::5]/n").shown(), "postgres://u@[fd00::5]:5432/n")
        self.assertEqual(st.parse("sqlite:/srv/x.db3").shown(), "sqlite:/srv/x.db3")


class Refused(unittest.TestCase):
    """DB-075: a URL the layer cannot open, refused with what is wrong (for the pages' words)."""

    def test_reasons(self):
        cases = {"oracle://u@db/n": "url_scheme", "no scheme at all": "url_scheme", "mysql:db/n": "url_scheme",
                 "mysql://u@/n": "url_host", "mysql://u@db:0/n": "url_port", "mysql://u@db:70000/n": "url_port",
                 "mysql://u@db:x/n": "url_port", "mysql://u@db": "url_name", "mysql://u@db/": "url_name",
                 "mysql://u@db/a/b": "url_name", "mysql://u@db/n?colour=red": "url_option",
                 "mysql://u@db/n?tls=maybe": "url_value", "mysql://u@db/n?lock_timeout=1.5": "url_value",
                 "mysql://u@db/n?persistent=sometimes": "url_value", "mysql://u@db/n?ca=": "url_value",
                 "sqlite:": "url_name", "postgres://u@[fd00::5/n": "url_host", "postgres://u@[fd00::5]x/n": "url_port",
                 # A client certificate without its key, a key without its certificate, either with TLS off, or empty.
                 "mysql://u@db/n?cert=/c.pem": "url_cert", "mysql://u@db/n?key=/c.key": "url_cert",
                 "postgres://u@db/n?tls=off&cert=/c.pem&key=/c.key": "url_cert", "mysql://u@db/n?cert=&key=/k": "url_value"}
        for url, why in cases.items():
            with self.assertRaises(st.SettingsError, msg=url) as caught:
                st.parse(url)
            self.assertEqual(caught.exception.why, why, url)


class Environment(unittest.TestCase):
    """DB-077: no DATABASE_URL: the SQLite file of OPENDMTQ_DB, else of OPENDMTQ_STATE, as every install has it today;
    DATABASE_PERSISTENT beats the URL's option."""

    def test_default(self):
        self.assertEqual(st.from_environment({}).path, st.DEFAULT_SQLITE)
        s = st.from_environment({"OPENDMTQ_DB": "/data/state/dmtq.db3", "DATABASE_URL": "  "})
        self.assertEqual((s.driver, s.path), ("sqlite", "/data/state/dmtq.db3"))
        self.assertEqual(st.from_environment({"OPENDMTQ_STATE": "/srv/state/"}).path, "/srv/state/dmtq.db3")
        n = st.from_environment({"DATABASE_URL": "mariadb://opendmtq@mariadb:3306/opendmtq", "DATABASE_PASSWORD": "x",
                                 "DATABASE_PERSISTENT": "yes", "OTHER": "ignored"})
        self.assertEqual((n.driver, n.host, n.password, n.persistent), ("mariadb", "mariadb", "x", True))


class SharedExamples(unittest.TestCase):
    """DB-076: the table of examples the PHP layer runs too (server/schema/settings.json): each environment gives what
    its "expect" says (only those keys), or is refused with its "error"."""

    def test_examples(self):
        if not os.path.isfile(EXAMPLES):
            self.skipTest(f"no examples at {EXAMPLES}: server/schema comes with the PHP data layer")
        with open(EXAMPLES, encoding="utf-8") as f:
            examples = json.load(f)["examples"]
        self.assertGreater(len(examples), 10)
        checked = 0
        with tempfile.TemporaryDirectory() as d:
            for n, ex in enumerate(examples):
                env = dict(ex["env"])
                for which in ("password_file", "key_password_file"):
                    if which in ex:
                        # The example's file, made here: {password_file} (or {key_password_file}) in its environment
                        # names it.
                        path = os.path.join(d, f"{which}-{n}")
                        with open(path, "w", encoding="utf-8", newline="") as f:
                            f.write(ex[which])
                        env = {k: v.replace("{" + which + "}", path) for k, v in env.items()}
                if "error" in ex:
                    with self.assertRaises(st.SettingsError, msg=ex["about"]) as caught:
                        st.parse_env(env)
                    self.assertEqual(caught.exception.why, ex["error"], ex["about"])
                    checked += 1
                    continue
                s = st.parse_env(env)
                for key, want in ex["expect"].items():
                    got = s.shown() if key == "shown" else getattr(s, key)
                    self.assertEqual(got, want, f"{ex['about']}: {key}")
                    checked += 1
        self.assertGreater(checked, len(examples))


if __name__ == "__main__":
    unittest.main()
