<?php
/*
 * The owner's own certificate for the server's HTTPS, checked before the edge uses it (DB-MSA decision 16): a chain of the
 * owner's (from their organisation's authority, or a public one got by a DNS challenge) and its key, instead of the
 * certificate the server's own authority makes (tools/opendmtq_tools/tls.py). Run by whatever takes the owner's files (the
 * admin pages' HTTPS group, ./opendmtq), on any PHP with its openssl extension (the server image's, the tools image's):
 *
 *   php check.php --cert CHAIN --key KEY [--ca AUTHORITY] --host HOST [--mark FOLDER] [--now TIME]
 *     CHAIN      the certificate first, then the authorities between it and the root (PEM, one file)
 *     KEY        its private key (PEM, without a password: the edge starts with nobody to type one)
 *     AUTHORITY  the owner's own authority (PEM), which the chain ends at; without it, the chain ends at an authority the
 *                system trusts (a public one)
 *     HOST       the address the server serves (PUBLIC_HOST; a port after it is left out): the certificate's names must
 *                cover it
 *     FOLDER     on success, the mark the edge goes by there (owner.ok: the hashes of exactly these files) and what the
 *                certificate is (owner.json); on failure, both removed
 *     TIME       the moment the dates are held to (Unix time; the tests' own), else now
 *
 * Prints one JSON object: {"ok": true, "subject", "issuer", "names", "fingerprint" (SHA-256), "begins", "ends" (Unix times),
 * "authority" ("owner" or "public"), "chain" (how many certificates)} or {"ok": false, "why", "detail"}, why one of
 * not_certificate (a file holds no PEM certificate), no_key, key_encrypted, key_mismatch (the key is not the
 * certificate's), not_yet, expired (which one in the detail), names (they do not cover the address), chain (not whole, or
 * not ending at the authority), no_openssl. Exit status 0 when it may be used, 1 when not, 2 for a wrong command line.
 * The words a person reads are the caller's (the pages, the command line), in both languages, by why.
 */

// The command line: each option with its value.
$opts = [];
for ($i = 1; $i < count($argv); $i++) {
    if (!preg_match('/^--(cert|key|ca|host|mark|now)$/', $argv[$i], $m) || !isset($argv[$i + 1])) {
        fwrite(STDERR, "usage: php check.php --cert CHAIN --key KEY [--ca AUTHORITY] --host HOST [--mark FOLDER] [--now TIME]\n");
        exit(2);
    }
    $opts[$m[1]] = $argv[++$i];
}
if (!isset($opts['cert'], $opts['key'], $opts['host'])) {
    fwrite(STDERR, "usage: php check.php --cert CHAIN --key KEY [--ca AUTHORITY] --host HOST [--mark FOLDER] [--now TIME]\n");
    exit(2);
}

/* The answer, the mark beside it when asked for, and the end. */
function answer(array $out, array $opts): void
{
    $mark = $opts['mark'] ?? '';
    if ($mark !== '') {
        if ($out['ok']) {
            // The files' hashes, a line each, as the edge's start reads them (busybox's sha256sum gives the same).
            $lines = 'cert ' . hash_file('sha256', $opts['cert']) . "\nkey " . hash_file('sha256', $opts['key']) . "\nca "
                . (isset($opts['ca']) ? hash_file('sha256', $opts['ca']) : '-') . "\n";
            // Each written whole beside it, then put in place: the edge never reads half of one.
            foreach (['owner.json' => json_encode($out, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "\n", 'owner.ok' => $lines] as $name => $text) {
                $tmp = "$mark/$name." . getmypid();
                if (@file_put_contents($tmp, $text) === false || !@rename($tmp, "$mark/$name")) {
                    @unlink($tmp);
                    $out = ['ok' => false, 'why' => 'mark', 'detail' => "cannot write $mark/$name"];
                    break;
                }
            }
        }
        if (!$out['ok']) {
            // A certificate that does not pass is never used: the edge goes back to the server's own.
            @unlink("$mark/owner.ok");
            @unlink("$mark/owner.json");
        }
    }
    echo json_encode($out, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), "\n";
    exit($out['ok'] ? 0 : 1);
}

/* A refusal: why (a word the callers turn into theirs) and what exactly. */
function refuse(string $why, string $detail, array $opts): void
{
    answer(['ok' => false, 'why' => $why, 'detail' => $detail], $opts);
}

/* Every PEM certificate in a file, in its order, as OpenSSL's; [] when it holds none. */
function certificates(string $file): array
{
    $text = (string)@file_get_contents($file);
    preg_match_all('/-----BEGIN CERTIFICATE-----[A-Za-z0-9+\/=\s]+-----END CERTIFICATE-----/', $text, $m);
    $out = [];
    foreach ($m[0] as $pem) {
        $cert = @openssl_x509_read($pem);
        if ($cert === false) {
            return [];
        }
        $out[] = [$cert, $pem];
    }
    return $out;
}

/* A certificate's name (its subject or its issuer) as one line: CN=..., O=..., in the certificate's own order. */
function dn(array $parts): string
{
    $out = [];
    foreach ($parts as $k => $v) {
        foreach ((array)$v as $one) {
            $out[] = "$k=$one";
        }
    }
    return implode(', ', $out);
}

/* Whether a name of the certificate ("DNS:x" or "IP Address:x") covers the address: the same address, or a wildcard of
   one label in front of the same name (*.example.org covers a.example.org, not example.org nor a.b.example.org). */
function covers(string $name, string $host): bool
{
    if (str_starts_with($name, 'IP Address:')) {
        $ip = @inet_pton(trim(substr($name, 11)));
        $want = @inet_pton($host);
        return $ip !== false && $want !== false && $ip === $want;
    }
    if (!str_starts_with($name, 'DNS:') || @inet_pton($host) !== false) {
        return false;
    }
    $dns = strtolower(trim(substr($name, 4)));
    $host = strtolower(rtrim($host, '.'));
    if (str_starts_with($dns, '*.')) {
        $rest = substr($dns, 1);
        // One label, of something, before the rest.
        return str_ends_with($host, $rest) && strpos(substr($host, 0, -strlen($rest)), '.') === false && strlen($host) > strlen($rest);
    }
    return $dns === $host;
}

if (!function_exists('openssl_x509_read')) {
    refuse('no_openssl', 'this PHP has no openssl extension', $opts);
}
$now = isset($opts['now']) ? (int)$opts['now'] : time();
// The address without its port; an IPv6 address may come in brackets.
$host = preg_replace('/:\d+$/', '', trim($opts['host']));
$host = trim((string)$host, '[]');

$chain = certificates($opts['cert']);
if (!$chain) {
    refuse('not_certificate', "{$opts['cert']} holds no PEM certificate", $opts);
}
$authority = [];
if (isset($opts['ca'])) {
    $authority = certificates($opts['ca']);
    if (!$authority) {
        refuse('not_certificate', "{$opts['ca']} holds no PEM certificate", $opts);
    }
}
// The key: plain PEM (an encrypted one the edge could not open at its start).
$keyText = (string)@file_get_contents($opts['key']);
$key = @openssl_pkey_get_private($keyText);
if ($key === false) {
    refuse(str_contains($keyText, 'ENCRYPTED') ? 'key_encrypted' : 'no_key', "{$opts['key']} holds no PEM key it can open", $opts);
}
[$leaf] = $chain[0];
if (!openssl_x509_check_private_key($leaf, $key)) {
    refuse('key_mismatch', "{$opts['key']} is not the key of the certificate in {$opts['cert']}", $opts);
}
// The dates of every certificate of the chain and of the authority: each begun and not ended.
foreach (array_merge($chain, $authority) as $n => [$cert]) {
    $info = openssl_x509_parse($cert);
    $what = $n === 0 ? 'the certificate' : ($n < count($chain) ? "the chain's certificate $n" : 'the authority');
    if ($now < (int)$info['validFrom_time_t']) {
        refuse('not_yet', "$what begins at " . gmdate('Y-m-d H:i', (int)$info['validFrom_time_t']) . ' UTC', $opts);
    }
    if ($now >= (int)$info['validTo_time_t']) {
        refuse('expired', "$what ended at " . gmdate('Y-m-d H:i', (int)$info['validTo_time_t']) . ' UTC', $opts);
    }
}
// The names: the certificate's alternative names must cover the address (what every browser goes by).
$info = openssl_x509_parse($leaf);
$names = array_values(array_filter(array_map('trim', explode(',', (string)($info['extensions']['subjectAltName'] ?? '')))));
if (!array_filter($names, fn($name) => covers($name, $host))) {
    refuse('names', 'the certificate names ' . ($names ? implode(', ', $names) : 'no address') . ", not $host", $opts);
}
// The chain whole: each certificate signed by the next one's key, and the last by the owner's authority or by one the
// system trusts, as OpenSSL verifies a server's chain (the certificates between given as untrusted ones).
for ($n = 0; $n + 1 < count($chain); $n++) {
    if (openssl_x509_verify($chain[$n][0], openssl_pkey_get_public($chain[$n + 1][0])) !== 1) {
        refuse('chain', "the chain's certificate " . ($n + 1) . ' did not sign the one before it', $opts);
    }
}
$between = tempnam(sys_get_temp_dir(), 'odq-chain');
file_put_contents($between, implode("\n", array_column(array_slice($chain, 1), 1)) . "\n");
$trusted = isset($opts['ca']) ? [$opts['ca']] : array_values(array_filter([openssl_get_cert_locations()['default_cert_file'] ?? '',
    openssl_get_cert_locations()['default_cert_dir'] ?? ''], fn($p) => $p !== '' && file_exists($p)));
$verified = openssl_x509_checkpurpose($leaf, X509_PURPOSE_SSL_SERVER, $trusted, count($chain) > 1 ? $between : null);
@unlink($between);
if ($verified !== true) {
    refuse('chain', isset($opts['ca']) ? "the chain does not end at the authority in {$opts['ca']}"
        : 'the chain does not end at an authority this system trusts (give the owner\'s own with --ca)', $opts);
}
answer(['ok' => true, 'subject' => dn($info['subject']), 'issuer' => dn($info['issuer']), 'names' => $names,
    'fingerprint' => strtoupper(implode(':', str_split(openssl_x509_fingerprint($leaf, 'sha256'), 2))),
    'begins' => (int)$info['validFrom_time_t'], 'ends' => (int)$info['validTo_time_t'],
    'authority' => isset($opts['ca']) ? 'owner' : 'public', 'chain' => count($chain)], $opts);
