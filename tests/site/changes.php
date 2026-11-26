<?php
/*
 * The site's changes on the database under test (DATABASE_URL, as tests/site/run.php sets it), on tests/site/seed.php's
 * rows: what the site writes, and what it decides from what is written, as one copy of the site and as several at the same
 * moment (processes of tests/site/attempt.php started together, as two browsers or two replicas would be).
 *
 *   PAGE-310  the sign-in's limit on wrong passwords, counted in the database: ten from one address, thirty at accounts
 *             with admin rights from everywhere, a right password giving its place back, ten minutes' worth, and no more
 *             let through by twenty attempts at once
 *   PAGE-311  the launcher's link of an account to its player: two accounts claiming one player at once, one gets it
 *   PAGE-312  MY PAGE's changes of an account: a new ID taken by two at once goes to one; a password changed only while
 *             it is the one checked; Sign out everywhere else
 *   LIVE-200  who is on air, as the live view notes it in the database with each upload and end: on air at once on a copy
 *             of the site that has none of the live view's files, off air at the end or 15 seconds after the last upload,
 *             every stream ended at the live view's start, and how long a broadcast has been on air from its recording
 *   PAGE-314  the one-time links (the PC client's My page, the admin API's), kept in the database: taken once, on any
 *             copy of the site; of two takings at once one gets it; run out, none; one the admin pages wrote, taken
 *   PAGE-315  the cookie's key, made once in the database: two copies of the site asking for it at once take the one that
 *             stayed, and a cookie one of them made signs the browser in on the other; a key the migrations took in from
 *             download.key signs as that file did
 *
 * Usage: DATABASE_URL=... php tests/site/changes.php   (run.php runs it; its lines as the other tests print them)
 */

// The checks' lines (the data layer's tests' own), then the rows, then the site as a page loads it.
require_once __DIR__ . '/../data/php/lib.php';
$seeded = shell_exec(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(__DIR__ . '/seed.php'));
check('PAGE-310 the rows for the changes are there', str_starts_with((string)$seeded, 'seeded '), (string)$seeded);
require __DIR__ . '/../../server/portal/lib.php';
require_once __DIR__ . '/../../server/portal/me_lib.php';
require_once __DIR__ . '/../../server/portal/client_lib.php';
$db = site_db();

/* Starts $n processes of attempt.php ($each($i) gives the i-th's arguments, $env($i) what its environment has besides
   this one's) at one moment, and returns their answers, one line each, in their order. */
function at_once(int $n, callable $each, ?callable $env = null): array
{
    // Half a second from now: every process is up and waiting by then.
    $start = (string)(int)(microtime(true) * 1e6 + 500000);
    $running = [];
    for ($i = 0; $i < $n; $i++) {
        $pipes = [];
        $p = proc_open(array_merge([PHP_BINARY, __DIR__ . '/attempt.php', $start], $each($i)), [1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
            $pipes, null, ($env ? $env($i) : []) + getenv());
        $running[] = [$p, $pipes];
    }
    return array_map(fn($p) => trim(odq_test_wait($p)[0]), $running);
}

/* A made-up account of these tests' own: its name, linked to $guid (or none), with the password "pass-<name>". */
function account(OdqDb $db, string $name, ?int $guid = null, int $admin = 0): string
{
    $salt = substr(hash('sha256', "salt-$name"), 0, 32);
    $pass = 'pbkdf2_sha256$1000$' . $salt . '$' . hash_pbkdf2('sha256', "pass-$name", hex2bin($salt), 1000, 64);
    $db->run('INSERT INTO SiteUser (name, pass, note, admin, created_at, off, guid) VALUES (:n, :p, :note, :a, :t, 0, :g)',
        [':n' => $name, ':p' => $pass, ':note' => '', ':a' => $admin, ':t' => time(), ':g' => $guid]);
    return $pass;
}

// ---------------------------------------------------------------------------------------------- PAGE-310 the limit
$_SERVER['REMOTE_ADDR'] = '192.0.2.10';
$granted = 0;
for ($i = 0; $i < 12; $i++) {
    $granted += dl_attempt_begin('bob') !== null ? 1 : 0;
}
check_same('PAGE-310 ten wrong passwords from one address, then no more', 10, $granted);
check_same('PAGE-310 counted in the database, the site\'s door', 10, (int)$db->value("SELECT COUNT(*) FROM SignInTry WHERE door = 'site' AND address = '192.0.2.10'"));
$_SERVER['REMOTE_ADDR'] = '192.0.2.11';
check('PAGE-310 another address still signs in', dl_attempt_begin('bob') !== null);
// A right password gives its place back: nine more fit after it.
$right = dl_attempt_begin('bob');
dl_attempt_succeeded((string)$right);
$more = 0;
for ($i = 0; $i < 10; $i++) {
    $more += dl_attempt_begin('bob') !== null ? 1 : 0;
}
check_same('PAGE-310 a right password gives its place back', 9, $more);
// Refusals older than ten minutes count no more (and go).
$db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.0.2.12', 'old', 0, :t)", [':t' => time() - 600]);
for ($i = 0; $i < 9; $i++) {
    $db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.0.2.12', 'old', 0, :t)", [':t' => time() - 700]);
}
$_SERVER['REMOTE_ADDR'] = '192.0.2.12';
check('PAGE-310 ten refusals of more than ten minutes ago count no more', dl_attempt_begin('bob') !== null);
check_same('PAGE-310 and they are gone', 1, (int)$db->value("SELECT COUNT(*) FROM SignInTry WHERE address = '192.0.2.12'"));
// Thirty wrong passwords at accounts with admin rights, from thirty addresses: the next one at such an account, from yet
// another address, is refused; one at another account is not.
for ($i = 0; $i < 30; $i++) {
    $_SERVER['REMOTE_ADDR'] = "198.51.100.$i";
    dl_attempt_begin('Carol');
}
$_SERVER['REMOTE_ADDR'] = '198.51.100.99';
check('PAGE-310 the thirty-first at an account with admin rights is refused, from anywhere', dl_attempt_begin('Carol') === null);
check('PAGE-310 one at an account without them is not', dl_attempt_begin('bob') !== null);
// Twenty attempts from one address at the same moment, ten to each of two copies of the site (each with a run folder of
// its own, as two replicas have): ten are let through in all.
$runs = [odq_test_dir() . '/run-a', odq_test_dir() . '/run-b'];
foreach ($runs as $r) {
    @mkdir($r, 0777, true);
}
$answers = at_once(20, fn($i) => ['sign-in', '203.0.113.7', 'bob'], fn($i) => ['OPENDMTQ_RUN' => $runs[$i % 2]]);
check_same('PAGE-310 twenty attempts at once from one address to two copies of the site: ten let through', 10, count(array_keys($answers, 'granted', true)));
check_same('PAGE-310 and ten refused', 10, count(array_keys($answers, 'throttled', true)));

// ---------------------------------------------------------------------------------------------- PAGE-311 the claim
// Players 4, 6, 7 and 11 have no account; each round two new accounts claim one of them at the same moment.
foreach ([[4, 'dev-4'], [6, 'dev-6'], [7, 'dev-7'], [11, 'dev-11']] as $round => [$guid, $device]) {
    account($db, "race-$round-a");
    account($db, "race-$round-b");
    $answers = array_map(fn($a) => json_decode($a, true), at_once(2, fn($i) => ['claim', "race-$round-" . ($i ? 'b' : 'a'), $device]));
    $made = array_filter($answers, fn($a) => ($a['linked'] ?? false) && ($a['now'] ?? false));
    $taken = array_filter($answers, fn($a) => ($a['linked'] ?? true) === false && ($a['why'] ?? '') === 'taken');
    check_same("PAGE-311 two accounts claim player $guid at once: one is linked now", 1, count($made));
    check_same("PAGE-311 and the other hears the player is taken", 1, count($taken));
    check_same("PAGE-311 and the player has one account", 1, (int)$db->value('SELECT COUNT(*) FROM SiteUser WHERE guid = :g', [':g' => $guid]));
}
check_same('PAGE-311 a banned player is never claimed', ['linked' => false, 'why' => 'banned'],
    (function () use ($db) { account($db, 'race-ban'); return client_claim('race-ban', 'dev-5'); })());

// ---------------------------------------------------------------------------------------------- PAGE-312 MY PAGE
// Two accounts take one new ID at the same moment, in other letters each: one gets it, the other hears it is taken.
$a = account($db, 'name-a');
$b = account($db, 'name-b');
$answers = at_once(2, fn($i) => ['rename', $i ? 'name-b' : 'name-a', $i ? $b : $a, $i ? 'Wanted' : 'wanted']);
sort($answers);
check_same('PAGE-312 two renames to one ID at once: one moved, one taken', ['moved', 'taken'], $answers);
check_same('PAGE-312 one account has the ID, in its own letters', 1, (int)$db->value("SELECT COUNT(*) FROM SiteUser WHERE name = 'wanted'"));
// Carol's own API token moves with her new ID; the owner's token (owner = 1) stays.
$carol = (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'Carol'");
check_same('PAGE-312 an account renamed', 'moved', me_rename('Carol', $carol, 'Carol2'));
check_same('PAGE-312 its own token under its new ID', ['t1' => 'Carol2', 't2' => 'Carol'],
    array_column($db->rows('SELECT id, admin FROM ApiToken ORDER BY id'), 'admin', 'id'));
check('PAGE-312 its sign-ins from before end (their moment is the next second)', (int)$db->value("SELECT signed_out_at FROM SiteUser WHERE name = 'Carol2'") > time() - 2);
check_same('PAGE-312 a rename with a password changed meanwhile does nothing', 'failed', me_rename('Carol2', 'pbkdf2_sha256$1$00$' . str_repeat('0', 64), 'Carol3'));
// A password written only while it is the one checked.
$bob = (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'bob'");
check('PAGE-312 a new password, the one checked still there', me_write_password('bob', $bob, 'pbkdf2_sha256$1000$aa$' . str_repeat('1', 64)));
check('PAGE-312 and not after another changed it', !me_write_password('bob', $bob, 'pbkdf2_sha256$1000$aa$' . str_repeat('2', 64)));
check_same('PAGE-312 the first new one stands', 'pbkdf2_sha256$1000$aa$' . str_repeat('1', 64), (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'bob'"));

// ---------------------------------------------------------------------------------------------- LIVE-200 on air
// The seed's switches: players 1 and 2 on, 5 on but banned. Nobody has uploaded in this run's database yet.
$db->run('UPDATE LiveSwitch SET stream_at = NULL, stream_ended = NULL');
$elsewhere = fn() => at_once(1, fn($i) => ['onair'], fn($i) => ['OPENDMTQ_STATE' => odq_test_dir() . '/state-elsewhere'])[0];
@mkdir(odq_test_dir() . '/state-elsewhere', 0777, true);
check_same('LIVE-200 nobody uploading: nobody on air', '[]', $elsewhere());
// Player 1's phone sends a segment (as /live/upload stores one): on air on a copy of the site with none of its files.
check('LIVE-200 a segment stored', live_add_segment(1, 0, 2000, str_repeat("\0", 1880)));
check_same('LIVE-200 on air at once on another copy of the site, from the database', '[1]', $elsewhere());
check('LIVE-200 its time noted', abs((int)$db->value('SELECT stream_at FROM LiveSwitch WHERE guid = 1') - time()) <= 1);
// The phone ends the broadcast: off air at once.
live_end_stream(1);
check_same('LIVE-200 ended: off air at once', '[]', $elsewhere());
check('LIVE-200 its end noted', (int)$db->value('SELECT stream_ended FROM LiveSwitch WHERE guid = 1') > 0);
// Uploading again starts a new stream; a phone that goes silent is off air 15 seconds after its last segment.
check('LIVE-200 a new segment after the end', live_add_segment(1, 1, 2000, str_repeat("\0", 1880)));
check_same('LIVE-200 on air again', '[1]', $elsewhere());
// (12 seconds: the other copy asks a second or so later, its process started apart.)
$db->run('UPDATE LiveSwitch SET stream_at = :t WHERE guid = 1', [':t' => time() - 12]);
check_same('LIVE-200 12 seconds after its last segment: still on air', '[1]', $elsewhere());
$db->run('UPDATE LiveSwitch SET stream_at = :t WHERE guid = 1', [':t' => time() - 15]);
check_same('LIVE-200 15 seconds after: off air', '[]', $elsewhere());
// The banned player's phone uploading: never on air.
$db->run('UPDATE LiveSwitch SET stream_at = :t, stream_ended = NULL WHERE guid IN (1, 5)', [':t' => time()]);
check_same('LIVE-200 a banned player uploading is not on air', '[1]', $elsewhere());
// The live view's start empties its window: every stream the database has going ended.
live_window_cleared();
check_same('LIVE-200 the live view started again: nobody on air', '[]', $elsewhere());
check_same('LIVE-200 every stream of before ended', 0, (int)$db->value('SELECT COUNT(*) FROM LiveSwitch WHERE stream_at IS NOT NULL AND stream_ended IS NULL'));
// How long a broadcast has been on air: from the recording it goes into, the newest of the player's still open.
@mkdir(LIVE_REC_DIR . '/2/1700000000', 0777, true);
@mkdir(LIVE_REC_DIR . '/2/1700000100', 0777, true);
touch(LIVE_REC_DIR . '/2/1700000100/.open');
@mkdir(LIVE_REC_DIR . '/2/1700000200', 0777, true);
check_same('LIVE-200 the recording a broadcast goes into: the open one', 1700000100, live_rec_current(2));
check_same('LIVE-200 none for a player recording nothing', 0, live_rec_current(3));

// ---------------------------------------------------------------------------------------------- PAGE-314 the links
$token = once_issue('Ann', '/opendmtq/me.php');
check('PAGE-314 a link made', is_string($token) && strlen($token) === 43);
check_same('PAGE-314 kept under its hash alone', 1, (int)$db->value('SELECT COUNT(*) FROM OneTimeLink WHERE hash = :h AND account = :a',
    [':h' => hash('sha256', (string)$token), ':a' => 'Ann']));
// Taken on another copy of the site (a state folder of its own), once.
$other = fn(string $t) => at_once(1, fn($i) => ['take', $t], fn($i) => ['OPENDMTQ_STATE' => odq_test_dir() . '/state-elsewhere'])[0];
check_same('PAGE-314 taken on another copy of the site', 'Ann', $other((string)$token));
check_same('PAGE-314 and not again', 'none', $other((string)$token));
// Two takings of one link at the same moment: one gets it.
$token = (string)once_issue('Ann', '/opendmtq/me.php');
$answers = at_once(2, fn($i) => ['take', $token]);
sort($answers);
check_same('PAGE-314 two takings at once: one signs in', ['Ann', 'none'], $answers);
// Run out: nothing (and gone with the next link made).
$token = (string)once_issue('Ann', '/opendmtq/me.php');
$db->run('UPDATE OneTimeLink SET expires = :t WHERE hash = :h', [':t' => time() - 1, ':h' => hash('sha256', $token)]);
check_same('PAGE-314 a link run out signs nobody in', null, once_take($token));
// One the admin pages wrote (site_links.py: the same row), taken by the site's sign-in page.
$admins = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
$db->run('INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (:h, :a, :n, :e)',
    [':h' => hash('sha256', $admins), ':a' => 'Carol2', ':n' => '/opendmtq/ranking.php', ':e' => time() + 60]);
check_same('PAGE-314 a link the admin pages wrote, taken', ['account' => 'Carol2', 'next' => '/opendmtq/ranking.php'], once_take($admins));
check('PAGE-314 no file beside the database holds them', !is_dir(odq_state_dir() . '/signin-links'));

// ---------------------------------------------------------------------------------------------- PAGE-315 the key
// Two copies of the site, each with a state folder of its own (as two replicas have), make Ann's cookie at the same
// moment: a third, with yet another, takes both.
$states = [odq_test_dir() . '/state-a', odq_test_dir() . '/state-b', odq_test_dir() . '/state-c'];
foreach ($states as $st) {
    @mkdir($st, 0777, true);
}
$db->run("DELETE FROM ServerKey WHERE name = 'site_cookie'");
$cookies = at_once(2, fn($i) => ['cookie', 'Ann'], fn($i) => ['OPENDMTQ_STATE' => $states[$i]]);
check_same('PAGE-315 the key made once, by one of the two', 1, (int)$db->value("SELECT COUNT(*) FROM ServerKey WHERE name = 'site_cookie'"));
$who = at_once(2, fn($i) => ['who', $cookies[$i]], fn($i) => ['OPENDMTQ_STATE' => $states[2]]);
check_same('PAGE-315 a cookie of either copy signs the browser in on a third', ['Ann', 'Ann'], $who);
check('PAGE-315 no file beside the database holds it', !is_file($states[0] . '/download.key') && !is_file($states[2] . '/download.key'));
// The key of a server from before 0.12.0, as the migrations take download.key's text in: a cookie signed with it as the
// site of then signed one stays good.
$db->run("UPDATE ServerKey SET secret = :s WHERE name = 'site_cookie'", [':s' => str_repeat('ab', 32)]);
$ann = $db->row("SELECT name, pass FROM SiteUser WHERE name = 'Ann'");
$expires = (string)(time() + 86400);
$then = $expires . '.' . bin2hex($ann['name']) . '.' . hash_hmac('sha256', "$expires|{$ann['name']}|{$ann['pass']}",
    hash_hmac('sha256', 'opendmtq-site', str_repeat('ab', 32), true));
check_same('PAGE-315 a cookie signed with the key of before signs in', ['Ann'], at_once(1, fn($i) => ['who', $then]));

finish();
