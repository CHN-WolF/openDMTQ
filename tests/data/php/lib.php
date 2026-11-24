<?php
/*
 * What every test of the data layer shares (tests/data/php/*.php): the layer itself, one line per check ("PASS name" or
 * "FAIL name | detail", as the other suites print them), the database under test (OPENDMTQ_TEST_DATABASE_URL, set by
 * tests/data/run.sh: SQLite, or a server of MySQL, MariaDB or PostgreSQL), and a database emptied of every table so that
 * each test starts from nothing.
 */

// The repository: two folders up from here (tests/data/php).
define('ODQ_REPO', dirname(__DIR__, 3));
// The settings and the rewriter (which loads the schema): what every test reads. A test of the database itself loads
// db.php and migrate.php too.
require_once ODQ_REPO . '/server/game/src/data/settings.php';
require_once ODQ_REPO . '/server/game/src/data/sql.php';

// Any warning or notice the layer leaves is a failure of the test that caused it (a server's log must never get one).
$GLOBALS['odq_complaints'] = [];
set_error_handler(function (int $level, string $message, string $file = '', int $line = 0): bool {
    // Silenced with @: the code chose not to log it.
    if (!(error_reporting() & $level)) {
        return false;
    }
    $GLOBALS['odq_complaints'][] = "$message ($file:$line)";
    return true;
});

// The checks' counts: the exit status says whether any failed.
$GLOBALS['odq_failures'] = 0;
$GLOBALS['odq_checks'] = 0;

/* One check: PASS or FAIL with its test ID and name, and what was seen when it failed. */
function check(string $name, bool $ok, string $detail = ''): void
{
    $GLOBALS['odq_checks']++;
    if (!$ok) {
        $GLOBALS['odq_failures']++;
    }
    // The backend in each line, so that a summary of several backends says where a check failed.
    $where = odq_test_dialect();
    echo ($ok ? 'PASS ' : 'FAIL ') . "[$where] $name" . (!$ok && $detail !== '' ? " | $detail" : '') . "\n";
}

/* The same check, comparing two values (shown when they differ). */
function check_same(string $name, $want, $got): void
{
    $ok = $want === $got;
    check($name, $ok, $ok ? '' : 'want ' . json_encode($want, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE)
        . ', got ' . json_encode($got, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE));
}

/* The check that nothing complained (a warning in the layer is a failure), then the exit status of the test file. */
function finish(): void
{
    $complaints = $GLOBALS['odq_complaints'];
    check('PHP warned about nothing', !$complaints, implode('; ', array_slice($complaints, 0, 3)));
    exit($GLOBALS['odq_failures'] > 0 ? 1 : 0);
}

/* What the backend is, as run.sh names it (sqlite, mysql, mariadb, pgsql), for the lines. */
function odq_test_dialect(): string
{
    static $d = null;
    if ($d === null) {
        $d = getenv('OPENDMTQ_TEST_DIALECT') ?: 'sqlite';
    }
    return $d;
}

/* True when the tests run on a network database (not SQLite). */
function odq_test_network(): bool
{
    return odq_test_dialect() !== 'sqlite';
}

/* The settings of the database under test ($second: its second, empty database, opendmtq_b). */
function odq_test_settings(bool $second = false): OdqDbSettings
{
    $url = getenv('OPENDMTQ_TEST_DATABASE_URL') ?: 'sqlite:' . odq_test_dir() . '/dmtq.db3';
    if ($second) {
        // The same server's second database; SQLite: a second file.
        $url = str_starts_with($url, 'sqlite:') ? 'sqlite:' . odq_test_dir() . '/second.db3'
            : preg_replace('#/opendmtq(\?|$)#', '/opendmtq_b$1', $url);
    }
    $env = ['DATABASE_URL' => $url];
    if (getenv('OPENDMTQ_TEST_DATABASE_PASSWORD')) {
        $env['DATABASE_PASSWORD'] = getenv('OPENDMTQ_TEST_DATABASE_PASSWORD');
    }
    return OdqDbSettings::parse($env);
}

/* A folder of this test's own for SQLite files and the like (made once per process, removed at its end). */
function odq_test_dir(): string
{
    static $dir = null;
    if ($dir === null) {
        $dir = sys_get_temp_dir() . '/odq-data-' . getmypid() . '-' . bin2hex(random_bytes(3));
        mkdir($dir, 0777, true);
        register_shutdown_function(function () use ($dir) {
            // Everything the test left there.
            foreach (glob("$dir/{,.}*", GLOB_BRACE) ?: [] as $f) {
                if (is_file($f)) {
                    @unlink($f);
                }
            }
            @rmdir($dir);
        });
    }
    return $dir;
}

/* A handle on the database under test, emptied of every table first ($second: the second database). */
function odq_test_db(bool $second = false, string $role = 'opendmtq-test'): OdqDb
{
    $db = OdqDb::open(odq_test_settings($second)->forTool(), $role);
    odq_test_empty($db);
    return $db;
}

/* Drops every table, function and type the database has, so that a test starts from an empty one. */
function odq_test_empty(OdqDb $db): void
{
    $pdo = $db->pdo();
    switch ($db->dialect()) {
        case 'sqlite':
            // Tables, then whatever else (indexes and triggers go with their tables).
            foreach ($pdo->query("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")->fetchAll(PDO::FETCH_COLUMN) as $t) {
                $pdo->exec('DROP TABLE IF EXISTS "' . $t . '"');
            }
            break;
        case 'pgsql':
            foreach ($pdo->query("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")->fetchAll(PDO::FETCH_COLUMN) as $t) {
                $pdo->exec('DROP TABLE IF EXISTS "' . $t . '" CASCADE');
            }
            foreach ($pdo->query("SELECT p.oid::regprocedure FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                                  WHERE n.nspname = current_schema() AND p.proname LIKE 'odq\\_%'")->fetchAll(PDO::FETCH_COLUMN) as $f) {
                $pdo->exec("DROP FUNCTION IF EXISTS $f CASCADE");
            }
            $pdo->exec('DROP EXTENSION IF EXISTS citext CASCADE');
            break;
        default:
            foreach ($pdo->query("SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()")->fetchAll(PDO::FETCH_COLUMN) as $t) {
                $pdo->exec('DROP TABLE IF EXISTS `' . $t . '`');
            }
    }
}

/* The PHP command a test starts another process with (the same interpreter, the same settings in its environment). */
function odq_test_php(array $args): array
{
    return array_merge([PHP_BINARY], $args);
}

/* Starts a PHP process of a test's own (a second writer, a migration, a holder of a lock): [process, its stdout]. */
function odq_test_spawn(string $script, array $args = []): array
{
    $pipes = [];
    $p = proc_open(odq_test_php(array_merge([$script], $args)), [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, null);
    return [$p, $pipes];
}

/* Waits for a spawned process: its standard output, its errors and its exit status. */
function odq_test_wait(array $spawned): array
{
    [$p, $pipes] = $spawned;
    $out = stream_get_contents($pipes[1]);
    $err = stream_get_contents($pipes[2]);
    $code = proc_close($p);
    return [$out, $err, $code];
}
