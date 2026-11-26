<?php
/*
 * Made-up certificates for the owner's own HTTPS (tests/site/https.sh): an authority of the owner's, an authority between
 * it and the server's certificate, and the certificates the checks need, all made here with PHP's openssl (Docker alone).
 *
 *   ca.pem, ca.key                 the owner's authority ("OpenDMTQ test owner authority"), valid 30 days
 *   int.pem, int.key               an authority between, signed by it
 *   good.pem (the chain: the certificate, then int.pem), good.key: names 127.0.0.1, localhost, edge and
 *                                  play.example.org, signed by int
 *   alone.pem                      the same certificate without the authority between (a chain that is not whole)
 *   expired.pem, expired.key       the same names, ended when it was made
 *   other.pem, other.key           names of another server only (another.example.org)
 *   stranger.key                   a key of no certificate here
 *   locked.key                     good.key under a password
 *   stranger-ca.pem                another authority, which signed none of these
 *   own.pem, own.key               a stand-in for the server's own certificate (tools/opendmtq_tools/tls.py makes the real
 *                                  one): itself its authority, names 127.0.0.1, localhost and edge
 *
 * Usage: php tests/site/https-make.php <folder>
 */

$folder = rtrim($argv[1] ?? '', '/');
if ($folder === '' || !is_dir($folder)) {
    fwrite(STDERR, "usage: php https-make.php <folder>\n");
    exit(2);
}
// OpenSSL's configuration for the extensions each kind of certificate takes, in a file of its own.
$config = "$folder/openssl.cnf";
file_put_contents($config, implode("\n", [
    '[req]',
    'distinguished_name = dn',
    '[dn]',
    // An authority: it may sign certificates, and nothing else.
    '[authority]',
    'basicConstraints = critical,CA:TRUE',
    'keyUsage = critical,keyCertSign,cRLSign',
    'subjectKeyIdentifier = hash',
    '[server]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = serverAuth',
    'subjectAltName = IP:127.0.0.1,DNS:localhost,DNS:edge,DNS:play.example.org',
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    '[other]',
    'basicConstraints = critical,CA:FALSE',
    'keyUsage = critical,digitalSignature,keyEncipherment',
    'extendedKeyUsage = serverAuth',
    'subjectAltName = DNS:another.example.org',
    'subjectKeyIdentifier = hash',
    'authorityKeyIdentifier = keyid',
    '',
]));

/* A new RSA key of 2048 bits (what nginx and every browser take). */
function new_key()
{
    return openssl_pkey_new(['private_key_bits' => 2048, 'private_key_type' => OPENSSL_KEYTYPE_RSA]);
}

/* A certificate of the common name $cn on $key, signed by $caCert's $caKey (null: by itself), valid $days days from now
   (0: ended when it was made), with the extensions of section $section. */
function certificate(string $cn, $key, $caCert, $caKey, int $days, string $section)
{
    global $config;
    $csr = openssl_csr_new(['organizationName' => 'OpenDMTQ tests', 'commonName' => $cn], $key, ['config' => $config]);
    return openssl_csr_sign($csr, $caCert, $caKey ?? $key, $days, ['config' => $config, 'x509_extensions' => $section,
        'digest_alg' => 'sha256'], random_int(1, PHP_INT_MAX));
}

/* A file of the folder. */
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

/* A key as PEM text, under $password when one is given. */
function key_pem($key, ?string $password = null): string
{
    openssl_pkey_export($key, $out, $password, $password === null ? [] : ['encrypt_key_cipher' => OPENSSL_CIPHER_AES_256_CBC]);
    return $out;
}

$caKey = new_key();
$ca = certificate('OpenDMTQ test owner authority', $caKey, null, null, 30, 'authority');
put('ca.pem', pem_of($ca));
put('ca.key', key_pem($caKey));
$intKey = new_key();
$int = certificate('OpenDMTQ test authority between', $intKey, $ca, $caKey, 30, 'authority');
put('int.pem', pem_of($int));
$goodKey = new_key();
$good = certificate('play.example.org', $goodKey, $int, $intKey, 30, 'server');
put('good.pem', pem_of($good) . pem_of($int));
put('alone.pem', pem_of($good));
put('good.key', key_pem($goodKey));
put('locked.key', key_pem($goodKey, 'made-up-password'));
$expiredKey = new_key();
put('expired.pem', pem_of(certificate('play.example.org', $expiredKey, $int, $intKey, 0, 'server')) . pem_of($int));
put('expired.key', key_pem($expiredKey));
$otherKey = new_key();
put('other.pem', pem_of(certificate('another.example.org', $otherKey, $int, $intKey, 30, 'other')) . pem_of($int));
put('other.key', key_pem($otherKey));
put('stranger.key', key_pem(new_key()));
$strangerKey = new_key();
put('stranger-ca.pem', pem_of(certificate('OpenDMTQ test stranger authority', $strangerKey, null, null, 30, 'authority')));
$ownKey = new_key();
put('own.pem', pem_of(certificate('OpenDMTQ test server', $ownKey, null, null, 30, 'server')));
put('own.key', key_pem($ownKey));
echo "made\n";
