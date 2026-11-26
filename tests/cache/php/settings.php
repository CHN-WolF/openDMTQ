<?php
/*
 * CACHE-001, CACHE-003, CACHE-004: CACHE_URL and its passwords, as server/schema/settings.json's cache_examples say both
 * cache layers parse them (the Python test runs the same table); the shown address never holds a password; the
 * registry names the cache's settings. No store is needed.
 *
 * Usage: php tests/cache/php/settings.php
 */

require __DIR__ . '/lib.php';

$doc = json_decode(file_get_contents(ODQ_REPO . '/server/schema/settings.json'), true);
$dir = test_run();

// CACHE-001: every example parses to what it says, or fails with the reason it names.
foreach ($doc['cache_examples'] as $n => $ex) {
    $env = $ex['env'];
    foreach (['password_file', 'key_password_file'] as $kind) {
        if (isset($ex[$kind])) {
            // The example's file, made for it.
            $file = "$dir/$kind-$n";
            file_put_contents($file, $ex[$kind]);
            $env = array_map(fn($v) => str_replace('{' . $kind . '}', $file, $v), $env);
        }
    }
    try {
        $got = OdqCacheSettings::parse($env)->described();
        if (isset($ex['error'])) {
            check("CACHE-001 example $n ({$ex['about']}): refused as {$ex['error']}", false, 'parsed as ' . json_encode($got));
            continue;
        }
        // Only what the example names is compared (the rest is the defaults').
        $want = $ex['expect'];
        $seen = array_intersect_key($got, $want);
        ksort($want);
        ksort($seen);
        check_same("CACHE-001 example $n ({$ex['about']})", $want, $seen);
    } catch (OdqCacheSettingsError $e) {
        check("CACHE-001 example $n ({$ex['about']}): " . (isset($ex['error']) ? "refused as {$ex['error']}" : 'parsed'),
            ($ex['error'] ?? null) === $e->why, "refused as {$e->why}: {$e->getMessage()}");
    }
}

// CACHE-003: the shown address never holds a password, whichever way it came, nor the refusal's words.
$s = settings_for('rediss://odq:made-up-secret@192.168.1.30:6380/1?cert=/c.pem&key=/c.key', ['CACHE_KEY_PASSWORD' => 'made-up-key-secret']);
check('CACHE-003 the shown address leaves the password out', !str_contains($s->shown(), 'made-up-secret'), $s->shown());
check('CACHE-003 nor the key\'s password', !str_contains($s->shown(), 'made-up-key-secret'), $s->shown());
check_same('CACHE-003 the shown address', 'rediss://odq@192.168.1.30:6380/1', $s->shown());
try {
    OdqCacheSettings::parse(['CACHE_URL' => 'redis://odq:made-up-secret@192.168.1.30:99999']);
    check('CACHE-003 a refused URL is refused', false);
} catch (OdqCacheSettingsError $e) {
    check('CACHE-003 a refusal\'s words leave the password out', !str_contains($e->getMessage(), 'made-up-secret'), $e->getMessage());
}

// CACHE-004: the registry names the cache's settings, each once, as connection settings that need a restart; the
// passwords are secrets (never shown back by the pages).
$rows = array_column($doc['settings'], null, 'key');
foreach (['CACHE_URL', 'CACHE_PASSWORD', 'CACHE_PASSWORD_FILE', 'CACHE_KEY_PASSWORD', 'CACHE_KEY_PASSWORD_FILE'] as $k) {
    check("CACHE-004 the registry has $k", isset($rows[$k]) && $rows[$k]['kind'] === 'connection' && $rows[$k]['change'] === 'restart');
}
check('CACHE-004 the passwords are secrets', ($rows['CACHE_PASSWORD']['secret'] ?? false) && ($rows['CACHE_KEY_PASSWORD']['secret'] ?? false));
// The names the PHP layer reads are the registry's.
foreach (OdqCacheSettings::NAMES as $k) {
    check("CACHE-004 the PHP layer reads $k, a setting of the registry", isset($rows[$k]));
}
finish();
