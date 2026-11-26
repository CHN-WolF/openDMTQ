<?php
/*
 * CACHE-022: the cache under Apache with persistent sockets (tests/cache/run.sh runs ab against tests/cache/www/reuse.php
 * between the two phases): each cached request sends its own GET and SET and nothing else; AUTH and SELECT go once per
 * socket (an Apache process), never once per request.
 *
 * Usage: STORE=valkey81 php tests/cache/php/apache.php reset|check AB_OUTPUT
 */

require __DIR__ . '/lib.php';

$store = test_store((string)getenv('STORE'));
$GLOBALS['odq_where'] = $store ? "{$store['name']} {$store['version']} apache" : 'apache';
if ($store === null) {
    check('CACHE-022 the store is in the run', false);
    finish();
}
$admin = admin($store, 3);
if (($argv[1] ?? '') === 'reset') {
    // The store's own counts of commands from now on.
    $admin->command('CONFIG', 'RESETSTAT');
    check('CACHE-022 the store\'s counts start from nothing', true);
    finish();
}
$ab = (string)@file_get_contents($argv[2] ?? '');
preg_match('/Complete requests:\s+(\d+)/', $ab, $done);
preg_match('/Failed requests:\s+(\d+)/', $ab, $failed);
$requests = (int)($done[1] ?? 0);
check_same('CACHE-022 ab made its 400 requests, none failed', [400, 0], [$requests, (int)($failed[1] ?? -1)]);
$stats = [];
foreach (preg_split('/\r?\n/', (string)$admin->command('INFO', 'commandstats')) as $line) {
    if (preg_match('/^cmdstat_([a-z|]+):calls=(\d+)/', $line, $m)) {
        $stats[$m[1]] = (int)$m[2];
    }
}
// Each request: one GET and one SET (the page's own), and the processes' sockets made once each.
check_same('CACHE-022 one GET and one SET a request', [$requests, $requests], [$stats['get'] ?? 0, $stats['set'] ?? 0]);
$auth = $stats['auth'] ?? 0;
// The processes ab met (prefork starts a handful and adds more for 8 at once); some had their socket from the warm-up.
check('CACHE-022 AUTH once a socket (an Apache process), never once a request', $auth <= 64, "AUTH $auth for $requests requests");
check('CACHE-022 SELECT with it, as often as AUTH', ($stats['select'] ?? 0) === $auth, json_encode($stats));
finish();
