<?php
/*
 * One of the site's changes, made by a process of its own so that tests/site/changes.php can make several at the same
 * moment, as two browsers (or two copies of the site) would: it waits for the start time it is given, does the one thing,
 * and prints what came of it.
 *
 * Usage: php tests/site/attempt.php <start time, microseconds> <what> [arguments]
 *   sign-in ADDRESS NAME     a sign-in attempt (dl_attempt_begin()): "granted" or "throttled"
 *   claim ACCOUNT DEVICE     the launcher's link of the account to the device's player (client_claim()): its answer as JSON
 *   rename OLD PASS NEW      MY PAGE's change of the ID (me_rename()): moved, taken or failed
 *   take TOKEN               a one-time link taken (once_take()): its account, or "none"
 *   cookie NAME              the site's sign-in cookie for the account (dl_cookie()), as a browser would keep it
 *   who COOKIE               the account a browser with that cookie is signed in as (site_user()), or "nobody"
 *   onair                    who is on air as the site says it (live_on_air()), as JSON
 */

// The site's library, as a page has it, MY PAGE's (the rename) and the PC client's (the claim).
require __DIR__ . '/../../server/portal/lib.php';
require_once __DIR__ . '/../../server/portal/me_lib.php';
require_once __DIR__ . '/../../server/portal/client_lib.php';

[, $start, $what] = $argv;
// The same moment as the others (each process started a little apart).
while (microtime(true) * 1e6 < (float)$start) {
    usleep(200);
}
switch ($what) {
    case 'sign-in':
        $_SERVER['REMOTE_ADDR'] = $argv[3];
        echo dl_attempt_begin($argv[4]) === null ? 'throttled' : 'granted', "\n";
        break;
    case 'claim':
        echo json_encode(client_claim($argv[3], $argv[4])), "\n";
        break;
    case 'rename':
        echo me_rename($argv[3], $argv[4], $argv[5]), "\n";
        break;
    case 'take':
        echo once_take($argv[3])['account'] ?? 'none', "\n";
        break;
    case 'cookie':
        // The cookie as dl_cookie() sets it for the rest of the request, as the browser would send it back.
        dl_cookie($argv[3]);
        echo $_COOKIE[DL_COOKIE] ?? '', "\n";
        break;
    case 'who':
        $_COOKIE[DL_COOKIE] = $argv[3];
        echo site_user() ?? 'nobody', "\n";
        break;
    case 'onair':
        echo json_encode(array_keys(live_on_air(site_db()))), "\n";
        break;
}
