<?php
/*
 * The other processes of the data layer's concurrency tests (guards.php and migrate.php start them): each opens its own
 * handle on the database under test (the same environment) and does one thing, then prints one JSON line of what it did.
 *
 *   deadlock-a / deadlock-b         two transactions taking PlayerState's rows 1 and 2 in opposite orders
 *   heavy                           a transaction holding row 2 (after 20 log rows), then asking for row 1
 *   login N                         N logins under the member guard: the next number from MAX(id) + 1, one Member row each
 *   hold-player G SECONDS           the guard player:G held that long
 *   lone N START FOR                lone INSERTs into PlayLog from START for FOR seconds, as a sign-in's note is
 *   saver N START FOR               saves of player N under its guard (currency + 150 and a log row) for that long
 *   hold-row SECONDS                a transaction holding a lock on PlayerState's row 1 that long (SQLite: the whole file)
 *   migrate-hold SECONDS            the migration lock taken, the migration run, the lock held that long more
 *   migrate                         the migration, as a start runs it: what it found and how long it waited
 *   lock-forever                    the migration lock taken and held until the process is killed
 *
 * Usage: php tests/data/php/process.php MODE [ARGS]
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

$mode = $argv[1] ?? '';
$db = OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test-process');
$out = ['mode' => $mode];
switch ($mode) {
    case 'deadlock-a':
    case 'deadlock-b':
        // a takes row 1 then row 2; b row 2 then row 1; each waits between so that both hold one.
        $order = $mode === 'deadlock-a' ? [1, 2] : [2, 1];
        $runs = 0;
        $db->write("dead-$mode", function (OdqDb $d) use ($order, &$runs) {
            $runs++;
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => $order[0]]);
            usleep(400000);
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => $order[1]]);
        });
        $out += ['runs' => $runs, 'retries' => $db->retries];
        break;
    case 'heavy':
        // The heavier of the two (20 log rows first), so that a database rolls back the lone statement it meets.
        $runs = 0;
        $db->write('heavy', function (OdqDb $d) use (&$runs) {
            $runs++;
            for ($i = 0; $i < 20; $i++) {
                $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (9, 9, 1, 'A', 1, 0, 1)");
            }
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 2');
            usleep(500000);
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1');
        });
        $out += ['runs' => $runs, 'retries' => $db->retries];
        break;
    case 'login':
        // As the platform's login numbers a new account: under the member guard, the next number is free and is taken.
        $made = [];
        $errors = [];
        for ($i = 0; $i < (int)$argv[2]; $i++) {
            try {
                $made[] = $db->write('member', function (OdqDb $d) {
                    $next = (int)$d->value('SELECT COALESCE(MAX(id), 0) + 1 FROM Member');
                    $d->run("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (:i, 'NewUser', :g, :g, :u)",
                        [':i' => $next, ':g' => (string)$next, ':u' => 'device-' . bin2hex(random_bytes(6))]);
                    return $next;
                });
            } catch (Throwable $e) {
                $errors[] = substr($e->getMessage(), 0, 160);
            }
        }
        $out += ['made' => $made, 'errors' => $errors, 'retries' => $db->retries];
        break;
    case 'hold-player':
        // One player's guard, held a while: another player's guard must not wait for it.
        $t0 = microtime(true);
        $db->write('player:' . (int)$argv[2], function (OdqDb $d) use ($argv) {
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => (int)$argv[2]]);
            usleep((int)((float)$argv[3] * 1e6));
        });
        $out += ['seconds' => microtime(true) - $t0];
        break;
    case 'lone':
    case 'saver':
        [$n, $start, $for] = [(int)$argv[2], (float)$argv[3], (float)$argv[4]];
        while (microtime(true) < $start) {
            usleep(500);
        }
        $ids = [];
        $errors = [];
        while (microtime(true) < $start + $for) {
            try {
                if ($mode === 'lone') {
                    // One lone INSERT: its id is what the writer was told it wrote.
                    $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:w, 1, 1, 'A', 1, 0, :t)",
                        [':w' => $n, ':t' => (int)(microtime(true) * 1e6)]);
                    $ids[] = $db->insertId();
                } else {
                    // A save: the player's currency and a log row, under the player's guard.
                    $ids[] = $db->write("player:$n", function (OdqDb $d) use ($n) {
                        $d->run('UPDATE PlayerState SET mpoint = mpoint + 150 WHERE guid = :g', [':g' => $n]);
                        $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:w, 2, 1, 'A', 1, 0, :t)",
                            [':w' => $n, ':t' => (int)(microtime(true) * 1e6)]);
                        return $d->insertId();
                    });
                }
            } catch (Throwable $e) {
                $errors[] = substr($e->getMessage(), 0, 160);
            }
            usleep(3000);
        }
        $out += ['ids' => $ids, 'errors' => $errors, 'retries' => $db->retries];
        break;
    case 'hold-row':
        // Another writer, holding its lock while the test's own write waits for it.
        $db->write('player:1', function (OdqDb $d) use ($argv) {
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1');
            echo "held\n";
            usleep((int)((float)$argv[2] * 1e6));
        });
        break;
    case 'migrate-hold':
        // A start that migrates and keeps the lock a while: a second start waits for it.
        $release = OdqMigrate::lock($db, 30);
        $t0 = microtime(true);
        $report = OdqMigrate::run($db, ['lock' => false, 'step0' => false, 'by' => 'first']);
        echo "migrated\n";
        usleep((int)((float)$argv[2] * 1e6));
        $release();
        $out += ['from' => $report['from'], 'to' => $report['to'], 'held' => microtime(true) - $t0];
        break;
    case 'migrate':
        $report = OdqMigrate::run($db, ['step0' => false, 'wait' => 60, 'by' => 'second']);
        $out += ['from' => $report['from'], 'to' => $report['to'], 'steps' => $report['steps'], 'waited' => $report['waited']];
        break;
    case 'lock-forever':
        // Kept: on SQLite the lock is the open file's, which goes when nothing holds the closure any more.
        $release = OdqMigrate::lock($db, 30);
        echo "locked\n";
        sleep(60);
        break;
    default:
        fwrite(STDERR, "process.php: no mode $mode\n");
        exit(2);
}
echo json_encode($out), "\n";
