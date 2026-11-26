<?php
/*
 * CACHE-005, CACHE-023, CACHE-036: the cache when there is none, when its address refuses, and when CACHE_URL names
 * nothing usable: every call a miss for the caller, never an exception; no store means no cost at all; a store that
 * failed is left alone for 10 seconds by a marker in the run folder. No store is needed (127.0.0.1:1 refuses).
 *
 * Usage: php tests/cache/php/none.php
 */

require __DIR__ . '/lib.php';

$run = test_run();
array_map('unlink', glob("$run/*") ?: []);

// CACHE-005: no CACHE_URL: none; every call is a miss or a no; kept() makes the value; nothing is written anywhere.
putenv('CACHE_URL');
$none = OdqCache::main();
check_same('CACHE-005 no CACHE_URL: none', 'none', $none->state());
check('CACHE-005 not on, not usable', !$none->on() && !$none->usable());
check_same('CACHE-005 get is a miss', null, $none->get('x'));
check_same('CACHE-005 set takes nothing', false, $none->set('x', 'y', 10));
check_same('CACHE-005 incr cannot count (the database counts)', null, $none->incr('try:site:x', 600));
check_same('CACHE-005 lease cannot say (the Lease row decides)', null, $none->lease('worker', 'me', 1000));
$made = 0;
$v = $none->kept('board', 5, function () use (&$made) {
    $made++;
    return [[1, 100, 2]];
});
check_same('CACHE-005 kept() makes the value itself', [[[1, 100, 2]], 1], [$v, $made]);
$without = $none->kept('board', 5, fn() => 'made', 3600, fn() => 'the run folder');
check_same("CACHE-005 kept() takes the caller's own way when there is one", 'the run folder', $without);
check_same('CACHE-005 info and empty: none', [null, null], [$none->info(), $none->empty()]);
check_same('CACHE-005 nothing written in the run folder', [], glob("$run/*") ?: []);

// CACHE-023: an address that refuses: a miss at once (no time limit waited), the marker written, then 10 seconds in
// which no call tries the store (each costs a stat).
$refused = OdqCache::open(settings_for('redis://127.0.0.1:1/0?prefix=odqt:'), $run);
$refused->useDbId('feedc0de');
[$got, $ms] = timed(fn() => $refused->get('x'));
check('CACHE-023 a refused port is a miss within 20 ms', $got === null && $ms < 20, sprintf('%.1f ms', $ms));
check_same('CACHE-023 its reason', 'refused', $refused->why());
$markers = glob("$run/cache-away.*") ?: [];
check('CACHE-023 the away marker is written, its time 10 s ahead', count($markers) === 1
    && abs(filemtime($markers[0]) - (time() + OdqCache::AWAY_SECONDS)) <= 1, json_encode($markers));
check_same('CACHE-023 the marker holds the reason', 'refused', trim((string)@file_get_contents($markers[0] ?? '')));
// A new handle (the next request) sees the marker and asks nothing.
$next = OdqCache::open(settings_for('redis://127.0.0.1:1/0?prefix=odqt:'), $run);
$next->useDbId('feedc0de');
check_same('CACHE-023 the next request is down without trying', 'down', $next->state());
check_same("CACHE-023 and knows why from the marker", 'refused', $next->why());
[$got, $ms] = timed(function () use ($next) {
    for ($i = 0; $i < 1000; $i++) {
        $next->get("x$i");
    }
    return $next->get('y');
});
check('CACHE-023 a thousand calls while away cost under 50 ms together', $got === null && $ms < 50, sprintf('%.1f ms', $ms));
// Another store has a marker of its own: one store away never stops another.
$other = OdqCache::open(settings_for('redis://127.0.0.1:2/0?prefix=odqt:'), $run);
check('CACHE-023 another store is not left alone by this one\'s marker', $other->usable());
// The log is written once a minute: a second failure within the minute adds no line (its marker says when).
check('CACHE-023 the log\'s marker is there after the first failure', count(glob("$run/cache-logged.*") ?: []) === 1);

// CACHE-036: a CACHE_URL that names nothing usable: set and down with its reason; every call a miss.
putenv('CACHE_URL=memcached://192.168.1.30:11211');
// The request's handle is made once: a fresh process would read the new value; here the handle is made again.
$prop = new ReflectionProperty(OdqCache::class, 'main');
$prop->setValue(null, null);
$broken = OdqCache::main();
check_same('CACHE-036 a CACHE_URL of no store this server works with is set and down', ['down', true],
    [$broken->state(), $broken->on()]);
check_same('CACHE-036 with its reason', 'url_scheme', $broken->why());
check_same('CACHE-036 every call is a miss', [null, false, null], [$broken->get('x'), $broken->set('x', 'y', 5), $broken->incr('x', 5)]);
check_same('CACHE-036 kept() makes the value', 7, $broken->kept('b', 1, fn() => 7));
putenv('CACHE_URL');
finish();
