<?php
/*
 * What the metrics' PHP tests share (tests/metrics/php/*.php): the metrics' code, one line per check ("PASS name" or
 * "FAIL name | detail"), a run folder of the test's own, and a fresh SQLite database made by the server's own start
 * (bin/setup-db.php --migrate-only: every table at the schema's version, as a server has them).
 */

define('ODQ_REPO', dirname(__DIR__, 3));
require_once ODQ_REPO . '/server/game/src/data/metrics.php';

// Any warning or notice the code leaves is a failure of the test that caused it.
$GLOBALS['odq_complaints'] = [];
set_error_handler(function (int $level, string $message, string $file = '', int $line = 0): bool {
    if (!(error_reporting() & $level)) {
        return false;
    }
    $GLOBALS['odq_complaints'][] = "$message ($file:$line)";
    return true;
});
$GLOBALS['odq_failures'] = 0;

/* One check: PASS or FAIL with its test ID and name, and what was seen when it failed. */
function check(string $name, bool $ok, string $detail = ''): void
{
    if (!$ok) {
        $GLOBALS['odq_failures']++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . "[php] $name" . (!$ok && $detail !== '' ? " | $detail" : '') . "\n";
}

/* The same check, comparing two values (shown when they differ). */
function check_same(string $name, $want, $got): void
{
    $ok = $want === $got;
    check($name, $ok, $ok ? '' : 'want ' . json_encode($want, JSON_UNESCAPED_SLASHES) . ', got ' . json_encode($got, JSON_UNESCAPED_SLASHES));
}

/* The same check for two maps of series, whatever their keys' order. */
function check_same_map(string $name, array $want, array $got): void
{
    ksort($want);
    ksort($got);
    check_same($name, $want, $got);
}

/* The check that nothing complained, then the exit status of the test file. */
function finish(): void
{
    $complaints = $GLOBALS['odq_complaints'];
    check('PHP warned about nothing', !$complaints, implode('; ', array_slice($complaints, 0, 3)));
    exit($GLOBALS['odq_failures'] > 0 ? 1 : 0);
}

/* A run folder of the test's own, empty. */
function fresh_run(string $name): string
{
    $dir = (getenv('OPENDMTQ_TEST_OUT') ?: sys_get_temp_dir()) . "/odq-metrics-$name-" . getmypid();
    if (is_dir("$dir/metrics")) {
        array_map('unlink', glob("$dir/metrics/*") ?: []);
    }
    @mkdir("$dir/metrics", 0777, true);
    OdqMetrics::useRun($dir);
    return $dir;
}

/* A new SQLite database at the schema's version, made as a server's start makes it; its handle. */
function fresh_db(string $dir): OdqDb
{
    $file = "$dir/dmtq.db3";
    @unlink($file);
    $out = [];
    exec(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(ODQ_REPO . '/server/game/bin/setup-db.php') . ' '
        . escapeshellarg($file) . ' --migrate-only 2>&1', $out, $code);
    if ($code !== 0) {
        fwrite(STDERR, implode("\n", $out) . "\n");
    }
    putenv("DATABASE_URL=sqlite:$file");
    return OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$file"]), 'opendmtq-test');
}

/* $_SERVER's form of a request: the visitor's address and its headers by name. */
function server_of(string $addr, array $headers = []): array
{
    $s = ['REMOTE_ADDR' => $addr, 'REQUEST_METHOD' => 'GET', 'REQUEST_URI' => '/opendmtq/metrics'];
    foreach ($headers as $name => $value) {
        $s['HTTP_' . strtoupper(str_replace('-', '_', $name))] = $value;
    }
    return $s;
}
