<?php
/*
 * A server moved to another address (another port, another PC): tests/game/protocol.sh runs this inside the throwaway
 * server. Each start notes the address it serves (bin/setup-db.php, odq_note_address()), in the database (ServerState's
 * address and address_moved, DESIGN 6.4); a start at another address than the last notes the move, and the site's download
 * page says, for a month, that phones need the app built for the new address (PAGE-47). On the server's own database,
 * whichever it is, its two rows put back as they were after the noting's own checks.
 *
 * Usage: php tests/game/moved.php <database file> <base address of the server>      (exit status 0 when every check passed)
 */

// The pages date a move in the server's zone: the entrypoint gives the server's PHP the zone TZ names. This check runs
// by docker exec, without that setting, so it takes the same zone; else its date and the page's differ for the hours
// in which the day in UTC and the server's day are not the same (00:00 to 09:00 in Seoul).
$zone = getenv('TZ');
if ($zone && in_array($zone, timezone_identifiers_list(), true)) {
    date_default_timezone_set($zone);
}

// The server's own code: the image's, or a host install's (OPENDMTQ_APP names its server/ folder).
$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/config.php";
// The data layer, through which the checks read and write the server's own database (src/db.php).
require_once "$app/game/src/db.php";
[$_, $path, $base] = $argv;

// One line per check, as protocol.py prints them; the count of failures decides the exit status.
$failures = 0;
function check(string $name, bool $ok, string $detail = ''): void
{
    global $failures;
    if (!$ok) {
        $failures++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . $name . ($detail !== '' && !$ok ? " | $detail" : '') . "\n";
}

// The server's own database, as the server's settings name it (its SQLite file, or DATABASE_URL), through the data layer;
// its two rows of the record as they are now, put back after the noting's checks.
$db = OdqDb::main();
$kept = $db->rows("SELECT name, value, changed_at FROM ServerState WHERE name IN ('address', 'address_moved')");
$db->run("DELETE FROM ServerState WHERE name IN ('address', 'address_moved')");
// The noting itself: a first start, the same address again, then another one.
check('a first start notes its address and no move', odq_note_address($db, '192.168.1.10') === null
    && odq_server_state($db, 'address') === ['host' => '192.168.1.10']);
check('a start at the same address notes no move', odq_note_address($db, '192.168.1.10') === null
    && odq_server_state($db, 'address_moved') === null);
$moved = odq_note_address($db, '192.168.1.10:8792');
check('a start at another port notes the move, from where to where', ($moved['from'] ?? '') === '192.168.1.10'
    && ($moved['to'] ?? '') === '192.168.1.10:8792' && odq_address_moved($db, '192.168.1.10:8792') !== null
    && odq_server_state($db, 'address') === ['host' => '192.168.1.10:8792']);
check('which the site reads only at the address moved to', odq_address_moved($db, '192.168.1.11') === null);
// A month on: no longer said.
$old = odq_server_state($db, 'address_moved');
$old['at'] -= (ODQ_MOVED_DAYS + 1) * 86400;
odq_server_state_set($db, 'address_moved', $old);
check('and not after a month', odq_address_moved($db, '192.168.1.10:8792') === null);
// The record as the server had it.
$db->run("DELETE FROM ServerState WHERE name IN ('address', 'address_moved')");
foreach ($kept as $row) {
    $db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)', [':n' => $row['name'], ':v' => $row['value'], ':t' => $row['changed_at']]);
}

// The download page of this server, as a player signed in sees it after a move to the address it serves now: an account
// of this check's own, made as the admin pages make one (PBKDF2-SHA256, auth.php).
$salt = random_bytes(16);
$pass = 'pbkdf2_sha256$120000$' . bin2hex($salt) . '$' . hash_pbkdf2('sha256', 'moved-pass', $salt, 120000, 64);
$db->run("DELETE FROM SiteUser WHERE name = 'movedcheck'");
$db->run("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('movedcheck', :pass, '', 0, :at)", [':pass' => $pass, ':at' => time()]);
$had = odq_server_state($db, 'address_moved');
odq_server_state_set($db, 'address_moved', ['from' => 'old.example.net:8790', 'to' => odq_host(), 'at' => time()]);

// Signed in as a browser is (the site's cookie), then the page.
$signin = stream_context_create(['http' => ['method' => 'POST', 'follow_location' => 0, 'ignore_errors' => true,
    'header' => "Content-Type: application/x-www-form-urlencoded\r\n",
    'content' => http_build_query(['user' => 'movedcheck', 'password' => 'moved-pass', 'next' => '/opendmtq/download.php'])]]);
@file_get_contents("$base/opendmtq/login.php", false, $signin);
$cookie = '';
foreach ($http_response_header ?? [] as $line) {
    if (preg_match('/^Set-Cookie:\s*([^;]+)/i', $line, $m)) {
        $cookie .= ($cookie !== '' ? '; ' : '') . $m[1];
    }
}
check('the check signs in to the site', $cookie !== '', implode(' / ', $http_response_header ?? []));
$page = (string)@file_get_contents("$base/opendmtq/download.php", false, stream_context_create(['http' => [
    'header' => "Cookie: $cookie; opendmtq_lang=en\r\n", 'ignore_errors' => true]]));
check('the download page says the server moved, from where to where, that phones and tablets need the new app, and what PCs do',
    str_contains($page, 'id="moved"') && str_contains($page, 'old.example.net:8790')
    && str_contains($page, h_like(odq_host())) && str_contains($page, 'Phones and tablets need the app built for the new address')
    && str_contains($page, 'On a Windows PC, run the installer from this page'),
    substr(strip_tags($page), 0, 300));
// The home page, where players land, says it too, under its download, with the way to the download page (SRV-90).
$home = (string)@file_get_contents("$base/opendmtq/", false, stream_context_create(['http' => [
    'header' => "Cookie: $cookie; opendmtq_lang=en\r\n", 'ignore_errors' => true]]));
check('the home page says the server moved too, with the way to the download page',
    str_contains($home, 'id="moved"') && str_contains($home, 'This server moved on ' . date('Y-m-d'))
    && str_contains($home, 'href="download.php#moved"'),
    substr(strip_tags($home), 0, 300));
// The move goes again: the page, still signed in, says none. Then its own account goes: the rest of the run sees the
// server as it was.
$db->run("DELETE FROM ServerState WHERE name = 'address_moved'");
$page = (string)@file_get_contents("$base/opendmtq/download.php", false, stream_context_create(['http' => [
    'header' => "Cookie: $cookie; opendmtq_lang=en\r\n", 'ignore_errors' => true]]));
check('without a move, the page says none', str_contains($page, 'id="install"') && !str_contains($page, 'id="moved"'));
$home = (string)@file_get_contents("$base/opendmtq/", false, stream_context_create(['http' => [
    'header' => "Cookie: $cookie; opendmtq_lang=en\r\n", 'ignore_errors' => true]]));
check('nor the home page', str_contains($home, 'id="install"') && !str_contains($home, 'id="moved"'));
$db->run("DELETE FROM SiteUser WHERE name = 'movedcheck'");
// The server's own move, when it had one, as it was.
if ($had !== null) {
    odq_server_state_set($db, 'address_moved', $had);
}

/* An address as the page prints it (escaped). */
function h_like(string $text): string
{
    return htmlspecialchars($text, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

exit($failures > 0 ? 1 : 0);
