<?php
/*
 * What every test of the cache shares (tests/cache/php/*.php): the cache's code, one line per check ("PASS name" or
 * "FAIL name | detail", as the other suites print them), the stores of the run (OPENDMTQ_TEST_CACHE: the list
 * tests/cache/run.sh writes), the test authority's folder (OPENDMTQ_TEST_TLS), and a store's settings and an
 * administrator's connection to look at what the cache wrote.
 */

// The repository: three folders up from here (tests/cache/php).
define('ODQ_REPO', dirname(__DIR__, 3));
require_once ODQ_REPO . '/server/game/src/data/cache.php';
require_once ODQ_REPO . '/server/game/src/data/metrics.php';

// Any warning or notice the cache leaves is a failure of the test that caused it (a server's log must never get one).
$GLOBALS['odq_complaints'] = [];
set_error_handler(function (int $level, string $message, string $file = '', int $line = 0): bool {
    // Silenced with @: the code chose not to log it.
    if (!(error_reporting() & $level)) {
        return false;
    }
    $GLOBALS['odq_complaints'][] = "$message ($file:$line)";
    return true;
});
$GLOBALS['odq_failures'] = 0;
$GLOBALS['odq_checks'] = 0;
// The store a check is about, in its line.
$GLOBALS['odq_where'] = 'php';

/* One check: PASS or FAIL with its test ID and name, and what was seen when it failed. */
function check(string $name, bool $ok, string $detail = ''): void
{
    $GLOBALS['odq_checks']++;
    if (!$ok) {
        $GLOBALS['odq_failures']++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . "[{$GLOBALS['odq_where']}] $name" . (!$ok && $detail !== '' ? " | $detail" : '') . "\n";
}

/* The same check, comparing two values (shown when they differ). */
function check_same(string $name, $want, $got): void
{
    $ok = $want === $got;
    check($name, $ok, $ok ? '' : 'want ' . json_encode($want, JSON_UNESCAPED_SLASHES) . ', got ' . json_encode($got, JSON_UNESCAPED_SLASHES));
}

/* The check that nothing complained, then the exit status of the test file. */
function finish(): void
{
    $GLOBALS['odq_where'] = 'php';
    $complaints = $GLOBALS['odq_complaints'];
    check('PHP warned about nothing', !$complaints, implode('; ', array_slice($complaints, 0, 3)));
    exit($GLOBALS['odq_failures'] > 0 ? 1 : 0);
}

/* The run's stores (name, server, version, host, ip, port, tls_port, container, alias), [] without a run. */
function test_stores(): array
{
    $file = getenv('OPENDMTQ_TEST_CACHE') ?: '';
    $list = $file !== '' ? json_decode((string)@file_get_contents($file), true) : null;
    return is_array($list) ? $list : [];
}

/* One store of the run by its name, or null. */
function test_store(string $name): ?array
{
    foreach (test_stores() as $s) {
        if ($s['name'] === $name) {
            return $s;
        }
    }
    return null;
}

/* The four stores of the versions the server works with (not the special ones: mtls, expired). */
function test_main_stores(): array
{
    return array_values(array_filter(test_stores(), fn($s) => !in_array($s['name'], ['mtls', 'expired'], true)));
}

/* The test authority's folder. */
function tls_dir(): string
{
    return rtrim(getenv('OPENDMTQ_TEST_TLS') ?: '/out', '/');
}

/* Settings for a store from a CACHE_URL and its passwords' variables. */
function settings_for(string $url, array $env = []): OdqCacheSettings
{
    return OdqCacheSettings::parse(['CACHE_URL' => $url] + $env);
}

/* A cache on a store as the limited ACL user (odq) in database 2, prefix odqt:, the run's own away folder, a made-up id. */
function test_cache(array $store, string $extra = '', ?string $run = null): OdqCache
{
    $c = OdqCache::open(settings_for("redis://odq@{$store['ip']}:{$store['port']}/2?prefix=odqt:$extra",
        ['CACHE_PASSWORD' => 'odq-cache-test']), $run ?? test_run());
    $c->useDbId('feedc0de');
    return $c;
}

/* The run folder of these tests (the away markers), one per test file so that two files never meet. */
function test_run(): string
{
    $run = (getenv('OPENDMTQ_RUN') ?: sys_get_temp_dir() . '/odq-cache-run') . '/' . basename($_SERVER['argv'][0] ?? 'x', '.php');
    @mkdir($run, 0777, true);
    return $run;
}

/* The store's MONITOR, as its administrator on the plain port: from now on every command the store runs, one line each, in
   the order it runs them ("+<time> [<db> <client>] "SET" "<key>" ..."). */
function monitor(array $store)
{
    $s = fsockopen($store['ip'], (int)$store['port'], $errno, $errstr, 2);
    if ($s === false) {
        return null;
    }
    $resp = function (array $args): string {
        $out = '*' . count($args) . "\r\n";
        foreach ($args as $a) {
            $out .= '$' . strlen($a) . "\r\n$a\r\n";
        }
        return $out;
    };
    fwrite($s, $resp(['AUTH', 'admin', 'odq-cache-admin']) . $resp(['MONITOR']));
    stream_set_timeout($s, 2);
    // The two answers: AUTH's and MONITOR's +OK.
    fgets($s);
    fgets($s);
    return $s;
}

/* The lines a MONITOR has to give now: read until it has said nothing for half a second. */
function monitor_lines($s): array
{
    $lines = [];
    stream_set_timeout($s, 0, 500000);
    while (($line = fgets($s)) !== false) {
        $lines[] = rtrim($line, "\r\n");
    }
    return $lines;
}

/* The store's administrator (every key, every database) on the plain port, for looking at what the cache wrote. */
function admin(array $store, int $db = 2): OdqResp
{
    $r = new OdqResp(['host' => $store['ip'], 'port' => $store['port'], 'user' => 'admin', 'password' => 'odq-cache-admin',
        'db' => $db, 'connect_timeout' => 2, 'timeout' => 5, 'persistent' => false]);
    $r->connect();
    return $r;
}

/* Milliseconds a call took, with its result. */
function timed(callable $fn): array
{
    $t = hrtime(true);
    $out = $fn();
    return [$out, (hrtime(true) - $t) / 1e6];
}
