<?php
/*
 * CACHE-017 to CACHE-020: the cache over TLS with the run's own test authority (DB-MSA decision 16): verify against the
 * owner's authority by address and by name on every store, on (encrypted, not checked); refused for a wrong authority, a
 * wrong name and an ended certificate; a client certificate where the store asks for one (given, under a password, and
 * missing, one of another authority, a key that is not the certificate's, a wrong key password); a plain client at the
 * TLS port and TLS at the plain port.
 *
 * Usage: php tests/cache/php/tls.php
 */

require __DIR__ . '/lib.php';

$tls = tls_dir();
$auth = ['CACHE_PASSWORD' => 'odq-cache-test'];

/* A cache by CACHE_URL (as the limited user, database 2, prefix odqt:), its first set and get: [worked, why]. */
function attempt(string $url, array $env = []): array
{
    $c = OdqCache::open(settings_for($url, $env + ['CACHE_PASSWORD' => 'odq-cache-test']), test_run() . '/' . md5($url . json_encode($env)));
    $c->useDbId('feedc0de');
    $ok = $c->set('tls', 'yes', 30) && $c->get('tls') === 'yes';
    return [$ok, $c->why()];
}

foreach (test_main_stores() as $store) {
    $GLOBALS['odq_where'] = "{$store['name']} {$store['version']}";
    // CACHE-017: verify against the test authority, by the store's address (an IP name of its certificate) and its name.
    check_same('CACHE-017 rediss: verified against the owner\'s authority, by address', [true, ''],
        attempt("rediss://odq@{$store['ip']}:{$store['tls_port']}/2?prefix=odqt:&ca=$tls/ca.pem"));
    check_same('CACHE-017 and by name', [true, ''],
        attempt("rediss://odq@{$store['host']}:{$store['tls_port']}/2?prefix=odqt:&ca=$tls/ca.pem"));
    check_same('CACHE-017 tls=on: encrypted, its certificate not checked (no authority given)', [true, ''],
        attempt("rediss://odq@{$store['ip']}:{$store['tls_port']}/2?prefix=odqt:&tls=on"));
    // CACHE-018: a wrong authority, and the system's authorities (which never signed the test's): refused, said so.
    check_same('CACHE-018 another authority: refused as certificate', [false, 'certificate'],
        attempt("rediss://odq@{$store['ip']}:{$store['tls_port']}/2?prefix=odqt:&ca=$tls/other-ca.pem"));
    check_same("CACHE-018 the system's authorities: refused as certificate", [false, 'certificate'],
        attempt("rediss://odq@{$store['ip']}:{$store['tls_port']}/2?prefix=odqt:"));
    // CACHE-020: a plain client at the TLS port, TLS at the plain port: a miss, quickly, with a reason.
    [[$ok, $why], $ms] = timed(fn() => attempt("redis://odq@{$store['ip']}:{$store['tls_port']}/2?prefix=odqt:&timeout=0.2"));
    check('CACHE-020 plain TCP at the TLS port: a miss within the read limit', !$ok && $ms < 400, "$why, $ms ms");
    [[$ok, $why], $ms] = timed(fn() => attempt("rediss://odq@{$store['ip']}:{$store['port']}/2?prefix=odqt:&tls=on&timeout=0.2"));
    check('CACHE-020 TLS at the plain port: a miss within the limits, as a TLS failure', !$ok && $why === 'tls' && $ms < 400,
        "$why, $ms ms");
}

// CACHE-021: a TLS socket is a persistent socket too: the next handle of the process takes it over, handshake and AUTH
// done once.
$v = test_store('valkey81');
if ($v !== null) {
    $GLOBALS['odq_where'] = "valkey81 {$v['version']} tls";
    $o = ['host' => $v['ip'], 'port' => $v['tls_port'], 'tls' => 'verify', 'ca' => "$tls/ca.pem", 'user' => 'odq',
        'password' => 'odq-cache-test', 'db' => 2, 'connect_timeout' => 1, 'timeout' => 2, 'persistent' => true];
    $first = new OdqResp($o);
    $first->command('SET', 'odqt:tls:persistent', 'yes', 'EX', '30');
    $second = new OdqResp($o);
    check_same('CACHE-021 the next handle reads through the TLS socket it takes over', 'yes',
        $second->command('GET', 'odqt:tls:persistent'));
    check('CACHE-021 taken over, not made anew', $second->reused);
}

// CACHE-018: a wrong name (an alias of the store its certificate does not hold), and an ended certificate.
$v = test_store('valkey81');
if ($v !== null && $v['alias'] !== '') {
    $GLOBALS['odq_where'] = "valkey81 {$v['version']}";
    check_same('CACHE-018 a name the certificate does not hold: refused as certificate', [false, 'certificate'],
        attempt("rediss://odq@{$v['alias']}:{$v['tls_port']}/2?prefix=odqt:&ca=$tls/ca.pem"));
    check_same('CACHE-018 the same name with tls=on: encrypted, not checked', [true, ''],
        attempt("rediss://odq@{$v['alias']}:{$v['tls_port']}/2?prefix=odqt:&tls=on"));
}
$e = test_store('expired');
if ($e !== null) {
    $GLOBALS['odq_where'] = "expired {$e['version']}";
    check_same('CACHE-018 an ended certificate: refused as certificate', [false, 'certificate'],
        attempt("rediss://odq@{$e['ip']}:{$e['tls_port']}/2?prefix=odqt:&ca=$tls/ca.pem"));
}

// CACHE-019: a store that asks every client for a certificate.
$m = test_store('mtls');
if ($m !== null) {
    $GLOBALS['odq_where'] = "mtls {$m['version']}";
    $base = "rediss://odq@{$m['ip']}:{$m['tls_port']}/2?prefix=odqt:&ca=$tls/ca.pem";
    check_same('CACHE-019 with a client certificate of the authority it trusts', [true, ''],
        attempt("$base&cert=$tls/client.pem&key=$tls/client.key"));
    check_same('CACHE-019 its key under a password, the password from its variable', [true, ''],
        attempt("$base&cert=$tls/client.pem&key=$tls/client-encrypted.key", ['CACHE_KEY_PASSWORD' => 'made-up-key-password']));
    check_same('CACHE-019 the password from its file', [true, ''],
        attempt("$base&cert=$tls/client.pem&key=$tls/client-encrypted.key", ['CACHE_KEY_PASSWORD_FILE' => "$tls/key-password.txt"]));
    [$ok, $why] = attempt($base);
    check('CACHE-019 without one: refused (the store asked for a certificate)', !$ok && in_array($why, ['client_cert_refused', 'tls', 'refused'], true), $why);
    [$ok, $why] = attempt("$base&cert=$tls/other-client.pem&key=$tls/other-client.key");
    check('CACHE-019 one of another authority: refused by the store', !$ok && in_array($why, ['client_cert_refused', 'tls', 'refused'], true), $why);
    check_same('CACHE-019 a key that is not the certificate\'s: refused before anything is sent', [false, 'client_cert'],
        attempt("$base&cert=$tls/client.pem&key=$tls/client-other.key"));
    check_same('CACHE-019 a wrong key password: refused before anything is sent', [false, 'client_cert'],
        attempt("$base&cert=$tls/client.pem&key=$tls/client-encrypted.key", ['CACHE_KEY_PASSWORD' => 'not-it']));
}
finish();
