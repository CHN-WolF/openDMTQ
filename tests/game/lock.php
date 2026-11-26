<?php
/*
 * Storing achievements while another writer holds the player's write lock (tests/game/protocol.sh runs this inside the
 * throwaway server, on its database, whichever it is): the store gives up after the one wait for the lock, stores nothing
 * and warns about nothing; once the lock is free, the same store keeps every row. A save that earns achievements while a
 * backup or another phone's save holds the lock must never leave PHP warnings in the log, nor wait once per row. The other
 * writer is a process of its own, as another request is: on SQLite it holds the whole file (BEGIN IMMEDIATE, as SQLite's
 * writers always did), elsewhere the player's own guard (the data layer's write('player:<guid>')).
 *
 * Usage: php tests/game/lock.php <database file>      (exit status 0 when every check passed; DATABASE_URL, when the
 *                                                     server's environment has it, names the database instead)
 */

// The server's own code: the image's, or a host install's (OPENDMTQ_APP names its server/ folder).
$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/achievement.php";

// The database under test: the one the throwaway server runs on (its SQLite file; DATABASE_URL wins where it is set).
putenv('OPENDMTQ_DB=' . $argv[1]);

// Any warning or notice is a failure, also one the code silenced with @ (PHP 8 still calls the handler for those, with
// a lower error_reporting(); they are left alone here, as they never reach the log).
$complaints = [];
set_error_handler(function (int $level, string $message) use (&$complaints): bool {
    // Silenced with @: not logged, so not a complaint.
    if (!(error_reporting() & $level)) {
        return false;
    }
    $complaints[] = $message;
    return true;
});

// One line per check, as protocol.py prints them; the count of failures decides the exit status.
$failures = 0;
function check(string $name, bool $ok, string $detail = ''): void
{
    global $failures;
    if (!$ok) {
        $failures++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . $name . ($detail !== '' ? " | $detail" : '') . "\n";
}

// A player no test uses (achievements are stored per player), and two of the game's achievement ids.
$guid = 990001;
$times = [11 => time(), 13 => time()];
// How many of this player's achievements are stored, through a handle of its own (the store's is the request's).
$stored = function () use ($guid): int {
    return (int)OdqDb::open(OdqDbSettings::current(), 'opendmtq-test')->value('SELECT COUNT(*) FROM AchievementDate WHERE user_id = :g', [':g' => $guid]);
};

// Another writer: a process of its own takes the player's write lock and keeps it for 8 seconds, saying "held" once it
// has it. The same settings as this one's (its environment), the same code.
$hold = 'require getenv("OPENDMTQ_APP") . "/game/src/data/db.php";
    OdqDb::open(OdqDbSettings::current(), "opendmtq-test")->write("player:' . $guid . '", function () {
        echo "held\n";
        fflush(STDOUT);
        sleep(8);
    });';
$holder = proc_open([PHP_BINARY, '-r', $hold], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null,
    getenv() + ['OPENDMTQ_APP' => $app, 'OPENDMTQ_DB' => $argv[1]]);
$said = trim((string)fgets($pipes[1]));
$start = microtime(true);
odq_store_achievements($guid, $times);
$waited = microtime(true) - $start;
// One wait for the lock (the layer waits 5 s for it), not one per row: the two rows would take 10 s and more.
check('with the lock taken, the store gives up after one wait', $said === 'held' && $waited > 4 && $waited < 8,
    sprintf('%s, %.1f s', $said, $waited));
// The other writer done: its lock is free again.
stream_get_contents($pipes[1]);
$err = stream_get_contents($pipes[2]);
$code = proc_close($holder);
check('with the lock taken, nothing is stored', $stored() === 0);
check('with the lock taken, PHP warns about nothing', !$complaints && $code === 0, implode('; ', $complaints) . trim($err));

// The lock is free: the same store keeps both rows, again without a warning (only this step's count).
$complaints = [];
odq_store_achievements($guid, $times);
check('with the lock free, every row is stored', $stored() === 2);
check('with the lock free, PHP warns about nothing', !$complaints, implode('; ', $complaints));

exit($failures ? 1 : 0);
