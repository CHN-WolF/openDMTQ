<?php
/*
 * Runs the data layer's tests on the database OPENDMTQ_TEST_DATABASE_URL names (tests/data/run.sh sets it for each
 * backend; without it: SQLite in a folder of the test's own): each test file in its own PHP process, in the order below,
 * their lines as they come. OPENDMTQ_TEST_ONLY names some of them (space-separated). Exit status 1 when any check failed.
 *
 * Usage: php tests/data/php/run.php
 */

// The tests, in the order they build on each other: what needs no database first.
$all = ['settings', 'rewriter', 'corpus', 'schema', 'explain', 'layer', 'tls', 'guards', 'migrate', 'maintenance'];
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
    // Its own process: a test's functions, statics and connections never meet another's. Its lines pass through as they
    // come, and whether one of them was a FAIL is noted.
    $p = proc_open([PHP_BINARY, $file], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
    $said = false;
    while (($line = fgets($pipes[1])) !== false) {
        echo $line;
        $said = $said || str_starts_with($line, 'FAIL ');
    }
    // What it wrote to its errors (a fatal error's trace) after its lines.
    echo stream_get_contents($pipes[2]);
    $code = proc_close($p);
    if ($code !== 0) {
        $failed++;
        // A file that ended badly without a FAIL of its own (it died before its checks): that is a failure too.
        if (!$said) {
            echo 'FAIL [' . (getenv('OPENDMTQ_TEST_DIALECT') ?: 'sqlite') . "] $name.php ended with $code before its checks\n";
        }
    }
}
exit($failed > 0 ? 1 : 0);
