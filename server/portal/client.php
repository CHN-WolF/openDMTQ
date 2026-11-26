<?php
/* What the PC client (the launcher, client/opendmtq_client) asks the site, as JSON:

     GET  client.php?about    whether this is an OpenDMTQ server, and its name and address (no sign-in)
     POST client.php?signin   an account's ID and password (user, password): the site's sign-in cookie, as the sign-in
                              page gives a browser, which the launcher keeps instead of the password; 403 {"error":
                              "banned", ...} for a banned player's account, 403 {"error": "off"} for an account switched
                              off on the Accounts page (both said only after the right password)
     GET  client.php?app      the app on offer for this address, to download from /apk (signed in)
     POST client.php?link     a one-time link that signs a browser in to the same account and opens the player's page
                              (My page on the site): {"url", "page", "expires"} (signed in)
     GET  client.php?records  the account's player's latest plays and best records, each with its place on the chart
                              and the keyboard's mark, as the player's page lists them (signed in)
     POST client.php?claim    device: the PC's game player linked to the account, at the launcher's first PLAY, when
                              the account has no player and that player no account (client_claim): {"linked", "now",
                              "player"} or {"linked": false, "why"} (signed in; from 0.11.3)

   The app itself comes from /apk with the cookie, as a phone's browser gets it. */
require __DIR__ . '/lib.php';
// The link of an account to the PC's player and the player's records: a library of their own, which the site's tests load
// too.
require __DIR__ . '/client_lib.php';

/* One answer as JSON with its status, and the end. Never kept by a cache: each says how things stand now. */
function answer(int $status, array $body): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($body, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    exit;
}

// A browser's request from another site (it says so) is no launcher's: nobody's browser gets signed in from elsewhere.
// The same rule as the sign-in page's (auth.php).
if (from_another_site()) {
    // Refused before any work (the server's figures count it).
    OdqMetrics::refusal('cross_site');
    answer(403, ['error' => 'cross-site']);
}

if (isset($_GET['about'])) {
    $m = apk_manifest();
    // The app is there for this address, and the builder has not given up on it.
    $app = $m && $m['host'] === public_host() && !build_failed();
    answer(200, ['opendmtq' => server_version()[0], 'name' => server_name(), 'address' => public_host(), 'app' => (bool)$app]);
}

if (isset($_GET['signin'])) {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $user = trim((string)($_POST['user'] ?? ''));
    $password = (string)($_POST['password'] ?? '');
    // As the sign-in page does it (login.php): the same throttle, the same check, the same cookie.
    // Each sign-in counted at the launcher's door by what came of it (opendmtq_signins_total), as the sign-in page
    // counts its own.
    if (!site_sign_in_works()) {
        OdqMetrics::signin('launcher', 'down');
        answer(503, ['error' => 'down']);
    }
    // For the account named: one with admin rights counts toward the limit for the whole server as well.
    $attempt = dl_attempt_begin($user);
    if ($attempt === null) {
        OdqMetrics::signin('launcher', 'throttled');
        answer(429, ['error' => 'throttled']);
    }
    // The account the ID and the password are right for, on or switched off (site_password_row, as login.php asks it).
    $row = site_password_row($user, $password);
    if ($row !== null && $row['off']) {
        // The right password of an account switched off on the Accounts page: not a guess, and no sign-in; answered in
        // its own word, to whoever knows the password alone (a wrong one is told only that it is wrong), as the sign-in
        // page says it. The launcher shows its own line for it (server.py, error.signin.off).
        dl_attempt_succeeded($attempt);
        OdqMetrics::signin('launcher', 'off');
        answer(403, ['error' => 'off']);
    }
    $who = $row !== null ? (string)$row['name'] : null;
    if ($who === null) {
        // A wrong password takes a second, as on the sign-in page.
        sleep(1);
        OdqMetrics::signin('launcher', 'wrong');
        answer(401, ['error' => 'wrong']);
    }
    dl_attempt_succeeded($attempt);
    // A banned player's account: no sign-in, with the owner's reason and the end when there is one (Unix time, or null).
    $ban = site_ban($row);
    if ($ban !== null) {
        OdqMetrics::signin('launcher', 'banned');
        answer(403, ['error' => 'banned', 'reason' => $ban['reason'], 'until' => $ban['until']]);
    }
    dl_sign_in($who);
    OdqMetrics::signin('launcher', 'ok');
    answer(200, ['account' => $who, 'expires' => time() + DL_DAYS * 86400]);
}

if (isset($_GET['app'])) {
    if (!dl_signed_in()) {
        answer(403, ['error' => 'signin']);
    }
    $m = apk_manifest();
    if (!$m) {
        answer(build_failed() ? 503 : 404, ['error' => build_failed() ? 'failed' : 'none']);
    }
    // Built for another address: it cannot reach this server (the builder is making the one for this address).
    if ($m['host'] !== public_host()) {
        answer(build_failed() ? 503 : 409, ['error' => build_failed() ? 'failed' : 'stale']);
    }
    answer(200, ['file' => basename((string)$m['file']), 'sha256' => (string)($m['sha256'] ?? ''), 'size' => (int)($m['size'] ?? 0),
        'built_at' => (string)($m['built_at'] ?? ''), 'label' => (string)($m['label'] ?? app_name()), 'package' => (string)($m['package'] ?? ''),
        'address' => public_host()]);
}

if (isset($_GET['link'])) {
    // A link is a sign-in: asked for with a POST, as client.php?signin is.
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    // MY PAGE, the account's own page: its game player's profile, plays and records when the account is linked to one,
    // and the account's settings in any case (the owner's account, linked to no player, included).
    $page = '/opendmtq/me.php';
    $token = once_issue($who, $page);
    if ($token === null) {
        answer(503, ['error' => 'down']);
    }
    answer(200, ['url' => '/opendmtq/login.php?once=' . $token, 'page' => $page, 'expires' => time() + ONCE_LIFE]);
}

if (isset($_GET['records'])) {
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    $me = site_me();
    $db = db();
    // An account linked to no game player has no records of its own to show: said so, with nothing in the lists.
    $figures = ($me !== null && $db) ? player_figures($db, $me) : null;
    if ($me === null || !$figures) {
        answer(200, ['account' => $who, 'player' => null, 'recent' => [], 'best' => []]);
    }
    answer(200, ['account' => $who, 'player' => ['id' => $me, 'name' => (string)$figures['name'], 'rank' => $figures['rank'],
        'total' => (int)$figures['total'], 'charts' => (int)$figures['charts']], 'page' => '/opendmtq/player.php?id=' . $me]
        + client_records($db, $me));
}

if (isset($_GET['claim'])) {
    // A link is a change: asked for with a POST, as client.php?signin is.
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    $claimed = client_claim($who, (string)($_POST['device'] ?? ''));
    if ($claimed === null) {
        answer(503, ['error' => 'down']);
    }
    answer(200, $claimed);
}

answer(404, ['error' => 'unknown']);
