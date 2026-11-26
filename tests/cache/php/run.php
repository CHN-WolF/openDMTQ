<?php
/*
 * Runs the cache's PHP tests (tests/cache/run.sh starts the stores and runs this): each test file in its own PHP process,
 * in the order below, their lines as they come. Exit status 1 when any check failed.
 *
 * Usage: php tests/cache/php/run.php
 */

// What needs no store first.
$all = ['settings', 'none', 'resp', 'cache', 'tls'];
$failed = 0;
foreach ($all as $name) {
    $p = proc_open([PHP_BINARY, __DIR__ . "/$name.php"], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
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
            echo "FAIL [php] $name.php ended with $code before its checks\n";
        }
    }
}
exit($failed > 0 ? 1 : 0);
