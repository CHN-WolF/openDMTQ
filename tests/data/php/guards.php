<?php
/*
 * DB-040 to DB-046: write transactions guarded per purpose, with other processes at once (tests/data/php/process.php):
 * a deadlock between two of them ends with both committed, a lone statement that loses one runs again, the member guard
 * numbers accounts without a gap or a twin, one player's guard never waits for another's, a restore with players saving
 * and signing in meanwhile loses none of their writes, and a lock held too long ends in an error after the tries (on
 * SQLite: after its one wait, as now).
 *
 * Usage: php tests/data/php/guards.php      (OPENDMTQ_TEST_DATABASE_URL: the backend; SQLite without it)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

$db = odq_test_db();
OdqMigrate::run($db, ['step0' => false, 'state' => odq_test_dir() . '/none']);
$dialect = $db->dialect();
$process = __DIR__ . '/process.php';
// The SQLite file the other processes open must be this one: they get its URL.
putenv('OPENDMTQ_TEST_DATABASE_URL=' . (getenv('OPENDMTQ_TEST_DATABASE_URL') ?: 'sqlite:' . $db->settings()->path));

/* The JSON line another process printed last, or what went wrong. */
function result(array $spawned): array
{
    [$out, $err, $code] = odq_test_wait($spawned);
    $lines = array_values(array_filter(explode("\n", trim($out)), fn($l) => str_starts_with($l, '{')));
    return $lines ? json_decode(end($lines), true) : ['error' => trim($err . ' ' . $out), 'code' => $code];
}

/* Waits until another process printed $word (it holds what it was to hold), at most 10 s. */
function wait_for(array $spawned, string $word): bool
{
    $deadline = microtime(true) + 10;
    $seen = '';
    stream_set_blocking($spawned[1][1], false);
    while (microtime(true) < $deadline) {
        $seen .= (string)fgets($spawned[1][1]);
        if (str_contains($seen, $word)) {
            stream_set_blocking($spawned[1][1], true);
            return true;
        }
        usleep(20000);
    }
    stream_set_blocking($spawned[1][1], true);
    return false;
}

// ---------------------------------------------------------------------------------------------- DB-040 a deadlock

$db->run('DELETE FROM PlayerState');
$db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0), (2, 0, 0, 0)');
$a = odq_test_spawn($process, ['deadlock-a']);
usleep(100000);
$b = odq_test_spawn($process, ['deadlock-b']);
[$ra, $rb] = [result($a), result($b)];
$rows = $db->rows('SELECT guid, mpoint FROM PlayerState ORDER BY guid');
check_same('DB-040 two transactions in a deadlock both end committed (each row raised twice)', [['guid' => 1, 'mpoint' => 2], ['guid' => 2, 'mpoint' => 2]], $rows);
// SQLite's BEGIN IMMEDIATE takes the whole file first: no deadlock to lose there.
check('DB-040 the one that lost ran its work again', $dialect === 'sqlite' || ($ra['retries'] ?? 0) + ($rb['retries'] ?? 0) >= 1,
    json_encode([$ra, $rb]));

// A deadlock the work lets go (it catches the error and writes on): the layer must not keep half of the work (MySQL rolled
// all of it back, and the rest would run outside any transaction): the work runs again, whole.
$db->run('UPDATE PlayerState SET mpoint = 0');
$db->run("DELETE FROM GameSetting WHERE name = 'swallow-mark'");
$a = odq_test_spawn($process, ['deadlock-a']);
usleep(100000);
$b = odq_test_spawn($process, ['deadlock-swallow']);
[$ra, $rb] = [result($a), result($b)];
check_same('DB-040 a deadlock the work let go: both rows raised twice, no half work kept', [['guid' => 1, 'mpoint' => 2], ['guid' => 2, 'mpoint' => 2]],
    $db->rows('SELECT guid, mpoint FROM PlayerState ORDER BY guid'));
check_same('DB-040 and its own row written once', '1', $db->value("SELECT value FROM GameSetting WHERE name = 'swallow-mark'"));

// ---------------------------------------------------------------------------------------------- DB-041 a lone statement

$db->run('UPDATE PlayerState SET mpoint = 0');
$h = odq_test_spawn($process, ['heavy']);
usleep(250000);
$lone = OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test');
$failed = '';
try {
    // It takes row 1, then waits for row 2, which the heavy transaction holds while it asks for row 1.
    $lone->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid IN (1, 2)');
} catch (Throwable $e) {
    $failed = $e->getMessage();
}
$rh = result($h);
check_same('DB-041 a lone statement in a deadlock with a transaction ends done', '', $failed);
check_same('DB-041 and so does the transaction (each row raised twice)', [['guid' => 1, 'mpoint' => 2], ['guid' => 2, 'mpoint' => 2]],
    $db->rows('SELECT guid, mpoint FROM PlayerState ORDER BY guid'));

// ---------------------------------------------------------------------------------------------- DB-042 the member guard

$db->run('DELETE FROM Member');
$logins = [];
for ($w = 0; $w < 6; $w++) {
    $logins[] = odq_test_spawn($process, ['login', '5']);
}
$made = [];
$errors = [];
foreach ($logins as $l) {
    $r = result($l);
    $made = array_merge($made, $r['made'] ?? []);
    $errors = array_merge($errors, $r['errors'] ?? [$r['error'] ?? '']);
}
sort($made);
check_same('DB-042 30 logins at once from 6 processes: no error', [], array_values(array_filter($errors)));
check_same('DB-042 the accounts are numbered 1 to 30, each once', range(1, 30), $made);
check_same('DB-042 and the table holds exactly those', range(1, 30), array_map('intval', array_column($db->rows('SELECT id FROM Member ORDER BY id'), 'id')));

// ---------------------------------------------------------------------------------------------- DB-043 two players

if ($dialect !== 'sqlite') {
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (3, 0, 0, 0)');
    $p1 = odq_test_spawn($process, ['hold-player', '1', '1.5']);
    usleep(300000);
    $t0 = microtime(true);
    $db->write('player:3', fn(OdqDb $d) => $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 3'));
    $waited = microtime(true) - $t0;
    result($p1);
    check("DB-043 one player's guard does not wait for another's", $waited < 0.8, sprintf('%.2f s', $waited));
}

// Guards by name whatever the case of its letters (an account's name is case-free), and a name of any length.
if ($dialect !== 'sqlite') {
    $holder = odq_test_spawn($process, ['hold-guard', 'site-user:Ann', '1.5']);
    check('DB-043 an account\'s guard is held', wait_for($holder, 'held'));
    $t0 = microtime(true);
    $db->write('site-user:ann', fn(OdqDb $d) => $d->value('SELECT 1'));
    $waited = microtime(true) - $t0;
    result($holder);
    check("DB-043 the same account's guard in other letters waits for it", $waited > 0.8, sprintf('%.2f s', $waited));
}
$long = '';
try {
    $db->write('site-user:' . str_repeat('x', 300), fn(OdqDb $d) => $d->value('SELECT 1'));
} catch (OdqDbError $e) {
    $long = $e->getMessage();
}
check_same('DB-043 a guard of a long name is taken', '', $long);

// ---------------------------------------------------------------------------------------------- DB-044 a restore

$db->run('DELETE FROM PlayLog');
$db->run('DELETE FROM PlayerState');
for ($n = 1; $n <= 4; $n++) {
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (:g, 0, 0, 0)', [':g' => 100 + $n]);
}
$start = microtime(true) + 1.0;
$writers = [];
for ($n = 1; $n <= 4; $n++) {
    $writers[] = odq_test_spawn($process, ['lone', (string)$n, sprintf('%.6f', $start), '2.5']);
    $writers[] = odq_test_spawn($process, ['saver', (string)(100 + $n), sprintf('%.6f', $start), '2.5']);
}
while (microtime(true) < $start + 0.8) {
    usleep(1000);
}
// The restore: today's rows of the writers read under its guard, everything deleted, a snapshot put back with them.
$db->write('restore', function (OdqDb $d) {
    $kept = $d->rows('SELECT id, user_id, pattern_id, played_at FROM PlayLog');
    $state = $d->rows('SELECT guid, mpoint FROM PlayerState');
    usleep(300000);
    $d->run('DELETE FROM PlayLog');
    for ($i = 0; $i < 100; $i++) {
        $d->run("INSERT INTO PlayLog (id, user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:id, 99, 3, 1, 'S', 1, 0, 0)",
            [':id' => 10_000_000 + $i]);
    }
    foreach ($kept as $k) {
        $d->run("INSERT INTO PlayLog (id, user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:id, :u, :p, 1, 'A', 1, 0, :t)",
            [':id' => $k['id'], ':u' => $k['user_id'], ':p' => $k['pattern_id'], ':t' => $k['played_at']]);
    }
    // PostgreSQL's identity past the highest id, as a restore sets it.
    if ($d->dialect() === 'pgsql') {
        $d->native("SELECT setval(pg_get_serial_sequence('\"PlayLog\"', 'id'), (SELECT MAX(id) FROM \"PlayLog\"))");
    }
});
$told = [];
$errors = [];
$saves = [];
foreach ($writers as $w) {
    $r = result($w);
    $told = array_merge($told, $r['ids'] ?? []);
    $errors = array_merge($errors, $r['errors'] ?? [$r['error'] ?? 'no answer']);
    if (($r['mode'] ?? '') === 'saver') {
        $saves[] = count($r['ids'] ?? []);
    }
}
$there = array_map('intval', array_column($db->rows('SELECT id FROM PlayLog WHERE user_id <> 99'), 'id'));
check_same('DB-044 players saving and signing in through a restore: no error', [], array_values(array_filter($errors)));
check_same('DB-044 every row a writer was told it wrote is there after the restore', [], array_values(array_diff($told, $there)));
check_same("DB-044 the snapshot's rows are whole", 100, (int)$db->value('SELECT COUNT(*) FROM PlayLog WHERE user_id = 99'));
check('DB-044 the writers wrote meanwhile', count($told) > 20, (string)count($told));
check_same('DB-044 every save was paid once (150 a save)', array_map(fn($n) => $n * 150, $saves),
    array_map('intval', array_column($db->rows('SELECT mpoint FROM PlayerState WHERE guid > 100 ORDER BY guid'), 'mpoint')));

// ---------------------------------------------------------------------------------------------- DB-045 a lock held

$db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0) ON CONFLICT (guid) DO NOTHING');
$holder = odq_test_spawn($process, ['hold-row', '4']);
check('DB-045 another writer holds the lock', wait_for($holder, 'held'));
$short = odq_test_settings()->forTool();
$short->lockTimeout = 1;
$waiter = OdqDb::open($short, 'opendmtq-test');
$t0 = microtime(true);
$kind = '';
try {
    $waiter->write('player:1', fn(OdqDb $d) => $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1'), 2);
} catch (OdqDbError $e) {
    $kind = $e->kind;
}
$took = microtime(true) - $t0;
result($holder);
if ($dialect === 'sqlite') {
    // SQLite: one wait for the busy file, then the error, as the save's "busy" answer has it today.
    check_same('DB-045 SQLite: the write gives up as busy', 'busy', $kind);
    check('DB-045 after its one wait, not one per try', $took > 0.8 && $took < 1.9, sprintf('%.2f s', $took));
} else {
    check_same('DB-045 the write gives up as a lock wait', 'lock_wait', $kind);
    check('DB-045 after its two tries of one second each', $took > 1.8 && $took < 3.9, sprintf('%.2f s', $took));
    check_same('DB-045 the retry was counted', 1, $waiter->retries);
}

finish();
