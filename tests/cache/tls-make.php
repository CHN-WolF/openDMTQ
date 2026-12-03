<?php
/*
 * The test authority and the certificates of the cache's TLS tests (tests/cache/run.sh), made new for each run in a
 * folder that the stores and the test containers mount. Made-up material only, thrown away with the run:
 *
 *   ca.pem, ca.key                 the test authority
 *   server.pem, server.key         the stores' certificate, signed by it, for the names and addresses given (one name
 *                                  is left out on purpose by the caller: connecting by it is a wrong name)
 *   server-expired.pem             the same stores' certificate on the same key, ended when it was made
 *   client.pem, client.key         a client certificate signed by the authority
 *   client-encrypted.key           client.key under the password in key-password.txt
 *   client-other.key               a key of no certificate here (a key that does not match client.pem)
 *   other-ca.pem                   another authority (a wrong one to check the stores against)
 *   other-client.pem, .key         a client certificate signed by the other authority (the stores refuse it)
 *   users.acl                      the stores' users: default off; admin; odq limited to the tests' prefixes with what
 *                                  the cache needs (+@all -@dangerous +info +select, docs/cache.md); odqnopass the
 *                                  same without a password
 *
 * Usage: php tests/cache/tls-make.php FOLDER NAME_OR_IP...   (PHP's openssl; nothing leaves the folder)
 */

// The folder and the stores' names and addresses, from the command line.
$folder = $argv[1] ?? '';
$names = array_slice($argv, 2);
if ($folder === '' || !$names) {
    fwrite(STDERR, "usage: php tls-make.php FOLDER NAME_OR_IP...\n");
    exit(2);
}
if (!is_dir($folder) && !mkdir($folder, 0755, true)) {
    fwrite(STDERR, "tls-make.php: cannot make $folder\n");
    exit(1);
}

// The certificate's names: an IP address as an IP name, anything else as a DNS name.
$alt = implode(',', array_map(fn($n) => (filter_var($n, FILTER_VALIDATE_IP) ? 'IP:' : 'DNS:') . $n, $names));
// OpenSSL's sections for the extensions each kind of certificate gets: written to a file, as openssl_csr_sign reads them.
$config = sys_get_temp_dir() . '/odq-cache-tls-' . getmypid() . '.cnf';
file_put_contents($config, implode("\n", [
    '[req]',
    'distinguished_name = dn',
    'prompt = no',
    '[dn]',
    // An authority: may sign certificates, nothing else.
    '[authority]',
    'basicConstraints = critical,CA:TRUE,pathlen:0',
    'keyUsage = critical,keyCertSign,cRLSign',
    'subjectKeyIdentifier = hash',
    // A store: the names it is reached by.
    '[server]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = serverAuth',
    "subjectAltName = $alt",
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    // A client of a store that asks for a certificate.
    '[client]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = clientAuth',
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    '',
]));

/* A new RSA key of 2048 bits (every store's TLS library takes it). */
function new_key()
{
    return openssl_pkey_new(['private_key_bits' => 2048, 'private_key_type' => OPENSSL_KEYTYPE_RSA]);
}

/* A certificate of the common name $cn on $key, signed by $caCert's $caKey (null: by itself), valid for $days days
   from now (0: ended when it was made), with the extensions of section $section. */
function certificate(string $cn, $key, $caCert, $caKey, int $days, string $section)
{
    global $config;
    $csr = openssl_csr_new(['organizationName' => 'OpenDMTQ tests', 'commonName' => $cn], $key, ['config' => $config]);
    // A serial number of its own, at random (two certificates of one authority never share one).
    return openssl_csr_sign($csr, $caCert, $caKey ?? $key, $days, ['config' => $config, 'x509_extensions' => $section,
        'digest_alg' => 'sha256'], random_int(1, PHP_INT_MAX));
}

/* A file of the folder with its text (readable by the stores' own user: made-up material in a run's own folder). */
function put(string $name, string $text): void
{
    global $folder;
    file_put_contents("$folder/$name", $text);
    chmod("$folder/$name", 0644);
}

/* A certificate as PEM text. */
function pem_of($cert): string
{
    openssl_x509_export($cert, $out);
    return $out;
}

/* A key as PEM text, under $password when one is given (AES-256). */
function key_pem($key, ?string $password = null): string
{
    openssl_pkey_export($key, $out, $password, $password === null ? [] : ['encrypt_key_cipher' => OPENSSL_CIPHER_AES_256_CBC]);
    return $out;
}

$caKey = new_key();
$ca = certificate('OpenDMTQ cache test authority', $caKey, null, null, 30, 'authority');
put('ca.pem', pem_of($ca));
put('ca.key', key_pem($caKey));
$serverKey = new_key();
put('server.pem', pem_of(certificate('OpenDMTQ cache test store', $serverKey, $ca, $caKey, 30, 'server')));
put('server-expired.pem', pem_of(certificate('OpenDMTQ cache test store', $serverKey, $ca, $caKey, 0, 'server')));
put('server.key', key_pem($serverKey));
$clientKey = new_key();
put('client.pem', pem_of(certificate('OpenDMTQ cache test client', $clientKey, $ca, $caKey, 30, 'client')));
put('client.key', key_pem($clientKey));
$password = 'made-up-key-password';
put('key-password.txt', "$password\n");
put('client-encrypted.key', key_pem($clientKey, $password));
put('client-other.key', key_pem(new_key()));
$otherKey = new_key();
$other = certificate('Another test authority', $otherKey, null, null, 30, 'authority');
put('other-ca.pem', pem_of($other));
$otherClientKey = new_key();
put('other-client.pem', pem_of(certificate('Another test client', $otherClientKey, $other, $otherKey, 30, 'client')));
put('other-client.key', key_pem($otherClientKey));
// The stores' users. ACL files take no comments, so the file is bare (the header above says what each user is).
put('users.acl', implode("\n", [
    'user default off',
    'user admin on >odq-cache-admin ~* &* +@all',
    'user odq on >odq-cache-test ~opendmtq:* ~odqt:* resetchannels +@all -@dangerous +info +select',
    'user odqnopass on nopass ~odqt:* resetchannels +@all -@dangerous +info +select',
    '',
]));
@unlink($config);
echo "made the test authority and certificates in $folder\n";
