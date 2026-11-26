<?php
/*
 * CACHE-024 to CACHE-027: a store that goes away and comes back, in phases tests/cache/run.sh calls around its own
 * docker stop, start, pause and unpause of the store (STORE names it): before (it answers; a key is kept), gone (stopped:
 * its address drops, so the first call waits the connect's limit and every call after it nothing, for 10 seconds;
 * readiness says down), paused (it takes the connection and never answers: the read's limit, then the same), back (the
 * same handles work again once the 10 seconds are over, with nothing restarted; the log said it once).
 *
 * Usage: STORE=valkey81 php tests/cache/php/away.php before|gone|paused|back
 */

require __DIR__ . '/lib.php';

$phase = $argv[1] ?? '';
$store = test_store((string)getenv('STORE'));
if ($store === null) {
    check("CACHE-024 the store $phase names is in the run", false, (string)getenv('STORE'));
    finish();
}
$GLOBALS['odq_where'] = "{$store['name']} {$store['version']} $phase";
// One run folder for every phase of this store (the marker lives across the phases' processes, as across requests).
$run = (getenv('OPENDMTQ_RUN') ?: '/tmp') . "/away-{$store['name']}";
@mkdir($run, 0777, true);
$c = test_cache($store, '', $run);

if ($phase === 'before') {
    array_map('unlink', glob("$run/*") ?: []);
    check('CACHE-024 before: the store answers and keeps a key', $c->set('away', 'kept', 600) && $c->get('away') === 'kept');
    check_same('CACHE-024 before: readiness says ok', 'ok', $c->state());
} elseif ($phase === 'gone' || $phase === 'paused') {
    // The first call waits the limit it has (connect 50 ms for an address that dropped, read 100 ms for a store that
    // never answers), and only once.
    [$got, $ms] = timed(fn() => $c->get('away'));
    $limit = $phase === 'gone' ? 50 : 100;
    check("CACHE-02" . ($phase === 'gone' ? '4' : '6') . " $phase: the first call is a miss within its limit ($limit ms and a little)",
        $got === null && $ms < $limit + 60, sprintf('%s after %.1f ms', var_export($got, true), $ms));
    check("CACHE-02" . ($phase === 'gone' ? '4' : '6') . " $phase: said as a time limit or a refusal",
        in_array($c->why(), ['timeout', 'refused'], true), $c->why());
    // Every request after it, for 10 seconds, asks nothing: a hundred calls of a new handle cost almost nothing.
    $next = test_cache($store, '', $run);
    [$got, $ms] = timed(function () use ($next) {
        $all = [];
        for ($i = 0; $i < 100; $i++) {
            $all[] = $next->get('away');
        }
        return array_unique($all);
    });
    check("CACHE-02" . ($phase === 'gone' ? '4' : '6') . " $phase: the next request's hundred calls cost under 20 ms together",
        $got === [null] && $ms < 20, sprintf('%.1f ms', $ms));
    check_same("CACHE-02" . ($phase === 'gone' ? '4' : '6') . " $phase: readiness says down (and stays ready: its word only)",
        'down', $next->state());
    check("CACHE-027 $phase: the failure was logged once, its marker kept a minute", count(glob("$run/cache-logged.*") ?: []) === 1);
    // kept() takes the caller's own way at once.
    [$v, $ms] = timed(fn() => $next->kept('b', 1, fn() => 'made', 60, fn() => 'the run folder'));
    check("CACHE-024 $phase: kept() takes the caller's own way at once", $v === 'the run folder' && $ms < 5, sprintf('%.1f ms', $ms));
} elseif ($phase === 'back') {
    // The marker's 10 seconds run out; then the same kind of handle works again (a request after it), the value kept by
    // the store before it went (a stop of a store with nothing on disk empties it: a miss is right then, never an error).
    $markers = glob("$run/cache-away.*") ?: [];
    $until = $markers ? filemtime($markers[0]) : time();
    while (time() <= $until) {
        usleep(200000);
    }
    $value = $c->get('away');
    check('CACHE-025 back: the store answers again without any restart', $c->usable() && $c->set('again', 'yes', 60)
        && $c->get('again') === 'yes', $c->why());
    check('CACHE-025 back: what it kept is there, or (after a stop) a plain miss', in_array($value, ['kept', null], true));
    check_same('CACHE-025 back: readiness says ok', 'ok', $c->state());
} else {
    check("CACHE-024 a phase this test knows ($phase)", false);
}
finish();
