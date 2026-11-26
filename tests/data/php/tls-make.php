<?php
/*
 * The test authority and the certificates of the client-certificate tests (tests/data/php/tls.php), made new for each
 * run of the servers in a folder that the servers and the test containers mount (OPENDMTQ_TEST_TLS). The Python layer's
 * tests take the same names, so that one set serves both:
 *
 *   ca.pem, ca.key              the test authority
 *   ca-expired.pem              the same authority (its name and key) under a certificate that has ended
 *   server.pem, server.key      the servers' certificate, signed by it; its only names the servers' IP addresses (so
 *                               that a host name is a wrong name); server.key readable by group 999 (the servers' own
 *                               user in the MySQL, MariaDB and PostgreSQL images; PostgreSQL takes a root-owned key of
 *                               0640)
 *   server-valid.pem            server.pem again, to put back after the test that swaps the next one in
 *   server-expired.pem          the servers' certificate on the same key, ended when it was made
 *   client.pem, client.key      CN odq_x509 (the account that requires a certificate), signed by ca, valid
 *   client-expired.pem, .key    the same, ended when it was made
 *   client-encrypted.key        client.key under the password in key-password.txt
 *   client-other.key            a key of no certificate here (a key that does not match client.pem)
 *   other-ca.pem, other-ca.key  another authority
 *   other-client.pem, .key      CN odq_x509 signed by the other authority
 *   pg_hba.conf                 PostgreSQL's rules: odq_x509 by its certificate over TLS only, the rest as the image's
 *
 * Usage: php tests/data/php/tls-make.php FOLDER IP...   (PHP's openssl; nothing leaves the folder)
 */

// The folder and the servers' addresses, from the command line.
$folder = $argv[1] ?? '';
$addresses = array_slice($argv, 2);
if ($folder === '' || !$addresses) {
    fwrite(STDERR, "usage: php tls-make.php FOLDER IP...\n");
    exit(2);
}
// Every address a real one: a mistyped one would make a certificate no test could use.
foreach ($addresses as $a) {
    if (filter_var($a, FILTER_VALIDATE_IP) === false) {
        fwrite(STDERR, "tls-make.php: $a is no IP address\n");
        exit(2);
    }
}
// The folder, made if it is not there.
if (!is_dir($folder) && !mkdir($folder, 0755, true)) {
    fwrite(STDERR, "tls-make.php: cannot make $folder\n");
    exit(1);
}

// OpenSSL's sections for the extensions each kind of certificate gets: written to a file, as openssl_csr_sign reads them.
$config = sys_get_temp_dir() . '/odq-tls-make-' . getmypid() . '.cnf';
file_put_contents($config, implode("\n", [
    // A request's names come from the code, not from prompts.
    '[req]',
    'distinguished_name = dn',
    'prompt = no',
    '[dn]',
    // An authority: may sign certificates and lists of revoked ones, nothing else.
    '[authority]',
    'basicConstraints = critical,CA:TRUE,pathlen:0',
    'keyUsage = critical,keyCertSign,cRLSign',
    'subjectKeyIdentifier = hash',
    // A server: its IP addresses its only names.
    '[server]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = serverAuth',
    'subjectAltName = ' . implode(',', array_map(fn($a) => "IP:$a", $addresses)),
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    // A client: no name but its CN, which PostgreSQL's cert authentication takes as the role.
    '[client]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = clientAuth',
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    '',
]));

/* A new RSA key of 2048 bits (every server's TLS library takes it). */
function new_key()
{
    return openssl_pkey_new(['private_key_bits' => 2048, 'private_key_type' => OPENSSL_KEYTYPE_RSA]);
}

/*
 * A certificate of the common name $cn on $key, signed by $caCert's $caKey (null: by itself, an authority), valid for
 * $days days from now (0: ended when it was made), with the extensions of section $section.
 */
function certificate(string $cn, $key, $caCert, $caKey, int $days, string $section)
{
    global $config;
    // The subject: a made-up organisation and the name.
    $csr = openssl_csr_new(['organizationName' => 'OpenDMTQ tests', 'commonName' => $cn], $key, ['config' => $config]);
    // A serial number of its own, at random (two certificates of one authority never share one).
    $serial = random_int(1, PHP_INT_MAX);
    return openssl_csr_sign($csr, $caCert, $caKey ?? $key, $days, ['config' => $config, 'x509_extensions' => $section,
        'digest_alg' => 'sha256'], $serial);
}

/* A file of the folder with its text and mode (and its group, for the servers' key). */
function put(string $name, string $text, int $mode = 0644, ?int $group = null): void
{
    global $folder;
    $path = "$folder/$name";
    file_put_contents($path, $text);
    chmod($path, $mode);
    if ($group !== null) {
        // Numeric: the group need not exist in this container, only in the servers'.
        chgrp($path, $group);
    }
}

/* A certificate as PEM text. */
function pem_of($cert): string
{
    openssl_x509_export($cert, $out);
    return $out;
}

/* A key as PEM text, under $password when one is given (AES-256, PKCS#8). */
function key_pem($key, ?string $password = null): string
{
    openssl_pkey_export($key, $out, $password, $password === null ? [] : ['encrypt_key_cipher' => OPENSSL_CIPHER_AES_256_CBC]);
    return $out;
}

// The test authority, valid for 30 days (a kept run's servers use it that long).
$caKey = new_key();
$ca = certificate('OpenDMTQ test authority', $caKey, null, null, 30, 'authority');
put('ca.pem', pem_of($ca));
put('ca.key', key_pem($caKey), 0600);
// The same authority, ended: what a client checks the servers' certificate against when the owner's has run out (MySQL
// will not load an ended certificate of its own, so this is how an ended one reaches each backend's clients).
put('ca-expired.pem', pem_of(certificate('OpenDMTQ test authority', $caKey, null, null, 0, 'authority')));

// The servers' certificate and key, and the same key under an ended certificate.
$serverKey = new_key();
$server = certificate('OpenDMTQ test server', $serverKey, $ca, $caKey, 30, 'server');
put('server.pem', pem_of($server));
put('server-valid.pem', pem_of($server));
put('server-expired.pem', pem_of(certificate('OpenDMTQ test server', $serverKey, $ca, $caKey, 0, 'server')));
put('server.key', key_pem($serverKey), 0640, 999);

// The client's certificate and key; an ended one; its key under a password; a key of no certificate.
$clientKey = new_key();
put('client.pem', pem_of(certificate('odq_x509', $clientKey, $ca, $caKey, 30, 'client')));
put('client.key', key_pem($clientKey));
$expiredKey = new_key();
put('client-expired.pem', pem_of(certificate('odq_x509', $expiredKey, $ca, $caKey, 0, 'client')));
put('client-expired.key', key_pem($expiredKey));
// A made-up password, in the file the tests read it from.
$password = 'made-up-key-password';
put('key-password.txt', "$password\n");
put('client-encrypted.key', key_pem($clientKey, $password));
put('client-other.key', key_pem(new_key()));

// Another authority, and a client certificate of the same name that it signed.
$otherKey = new_key();
$other = certificate('Another test authority', $otherKey, null, null, 30, 'authority');
put('other-ca.pem', pem_of($other));
put('other-ca.key', key_pem($otherKey), 0600);
$otherClientKey = new_key();
put('other-client.pem', pem_of(certificate('odq_x509', $otherClientKey, $other, $otherKey, 30, 'client')));
put('other-client.key', key_pem($otherClientKey));

// PostgreSQL's rules: odq_x509 only over TLS and only by its certificate; the image's own rules for everyone else
// (the local socket and 127.0.0.1 trusted, as the image's set-up needs; any other address by password).
put('pg_hba.conf', implode("\n", [
    '# OpenDMTQ tests: odq_x509 by its certificate over TLS only, every other account as the image has it.',
    'hostnossl all odq_x509 all reject',
    'hostssl all odq_x509 all cert',
    'local all all trust',
    'host all all 127.0.0.1/32 trust',
    'host all all ::1/128 trust',
    'local replication all trust',
    'host replication all 127.0.0.1/32 trust',
    'host all all all scram-sha-256',
    '',
]));

// The extensions' file is the maker's alone.
unlink($config);
echo "tls-make.php: the test authority and its certificates in $folder for " . implode(', ', $addresses) . "\n";
