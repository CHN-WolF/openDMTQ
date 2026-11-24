<?php
/*
 * Runs the data layer's tests on the database OPENDMTQ_TEST_DATABASE_URL names (tests/data/run.sh sets it for each
 * backend; without it: SQLite in a folder of the test's own): each test file in its own PHP process, in the order below,
 * their lines as they come. OPENDMTQ_TEST_ONLY names some of them (space-separated). Exit status 1 when any check failed.
 *
 * Usage: php tests/data/php/run.php
 */

// The tests, in the order they build on each other: what needs no database first.
$all = ['settings', 'rewriter', 'corpus', 'schema', 'layer', 'guards', 'migrate', 'maintenance'];
$only = array_filter(explode(' ', (string)getenv('OPENDMTQ_TEST_ONLY')));
$failed = 0;
foreach ($all as $name) {
    if ($only && !in_array($name, $only, true)) {
        continue;
    }
    $file = __DIR__ . "/$name.php";
    if (!is_file($file)) {
        continue;
    }
    // Its own process: a test's functions, statics and connections never meet another's.
    passthru(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg($file), $code);
    if ($code !== 0) {
        $failed++;
        echo "FAIL [" . (getenv('OPENDMTQ_TEST_DIALECT') ?: 'sqlite') . "] $name.php ended with $code\n";
    }
}
exit($failed > 0 ? 1 : 0);
