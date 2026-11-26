<?php
/*
 * DB-001 to DB-004: DATABASE_URL and its password, as server/schema/settings.json's examples say both data layers parse
 * them (the Python layer runs the same table); the settings' registry names every setting once with what it needs.
 * No database is needed.
 *
 * Usage: php tests/data/php/settings.php
 */

require __DIR__ . '/lib.php';

$doc = json_decode(file_get_contents(ODQ_REPO . '/server/schema/settings.json'), true);

// DB-001: every example parses to what it says, or fails with the reason it names.
foreach ($doc['examples'] as $n => $ex) {
    $env = $ex['env'];
    $file = null;
    if (isset($ex['password_file'])) {
        // The example's password file, made for it.
        $file = odq_test_dir() . "/password-$n";
        file_put_contents($file, $ex['password_file']);
        $env = array_map(fn($v) => str_replace('{password_file}', $file, $v), $env);
    }
    if (isset($ex['key_password_file'])) {
        // The example's file of the key's password, the same way.
        $file = odq_test_dir() . "/key-password-$n";
        file_put_contents($file, $ex['key_password_file']);
        $env = array_map(fn($v) => str_replace('{key_password_file}', $file, $v), $env);
    }
    try {
        $got = OdqDbSettings::parse($env)->described();
        if (isset($ex['error'])) {
            check("DB-001 example $n ({$ex['about']}): refused as {$ex['error']}", false, 'parsed as ' . json_encode($got));
            continue;
        }
        // Only what the example names is compared (the rest is the defaults').
        $want = $ex['expect'];
        $seen = array_intersect_key($got, $want);
        ksort($want);
        ksort($seen);
        check_same("DB-001 example $n ({$ex['about']})", $want, $seen);
    } catch (OdqDbSettingsError $e) {
        check("DB-001 example $n ({$ex['about']}): " . (isset($ex['error']) ? "refused as {$ex['error']}" : 'parsed'),
            ($ex['error'] ?? null) === $e->why, "refused as {$e->why}: {$e->getMessage()}");
    }
}

// DB-002: the shown address never holds the password, whichever way it came.
$s = OdqDbSettings::parse(['DATABASE_URL' => 'mysql://opendmtq:made-up-secret@192.168.1.20:3306/opendmtq']);
check('DB-002 the shown address leaves the password out', !str_contains($s->shown(), 'made-up-secret'), $s->shown());
check_same('DB-002 the shown address', 'mysql://opendmtq@192.168.1.20:3306/opendmtq', $s->shown());
$k = OdqDbSettings::parse(['DATABASE_URL' => 'mysql://opendmtq@192.168.1.20/opendmtq?cert=/c.pem&key=/c.key', 'DATABASE_KEY_PASSWORD' => 'made-up-key-secret']);
check("DB-002 nor the key's password", !str_contains($k->shown(), 'made-up-key-secret'), $k->shown());

// DB-003: a tool's settings have no time limit on one statement; a request's keep 30 s.
check_same("DB-003 a request's statement time limit", 30, $s->statementTimeout);
check_same("DB-003 a tool's has none", 0, $s->forTool()->statementTimeout);
check_same("DB-003 the tool's copy leaves the request's as it was", 30, $s->statementTimeout);

// DB-004: the registry names each setting once, with a kind, a default and what a change needs.
$keys = array_column($doc['settings'], 'key');
check_same('DB-004 each setting is named once', count($keys), count(array_unique($keys)));
$bad = [];
foreach ($doc['settings'] as $row) {
    // A kind and what a change needs, from the fixed sets; a default that is one of its choices.
    if (!in_array($row['kind'], ['connection', 'behaviour'], true) || !in_array($row['change'], ['nothing', 'reload', 'restart'], true)
        || (isset($row['choices']) && !in_array($row['default'], $row['choices'], true)) || empty($row['parts'])) {
        $bad[] = $row['key'];
    }
}
check('DB-004 every setting has a kind, a change, its parts and a default among its choices', !$bad, implode(', ', $bad));
foreach (['DATABASE_URL', 'DATABASE_PASSWORD', 'DATABASE_PASSWORD_FILE', 'DATABASE_KEY_PASSWORD', 'DATABASE_KEY_PASSWORD_FILE',
          'DATABASE_PERSISTENT', 'CACHE_URL', 'CACHE_PASSWORD', 'CACHE_PASSWORD_FILE', 'METRICS', 'METRICS_FROM', 'LOG_FORMAT',
          'LOG_LEVEL'] as $k) {
    check("DB-004 the registry has $k", in_array($k, $keys, true));
}

finish();
