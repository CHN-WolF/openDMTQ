<?php
/* Machine-readable status for the container healthcheck and `opendmtq doctor`. */
require __DIR__ . '/lib.php';

header('Content-Type: application/json');
header('Cache-Control: no-store');

// This page is asked every 30 seconds whoever else is around: the live view's cleanup can count on it, where the live
// view's window is (the whole server, or the live view alone).
if (in_array(strtolower(trim((string)getenv('ROLE'))), ['', 'all', 'api', 'live'], true)) {
    live_sweep();
}

// Asset replicas have no database of their own: never asked, whatever DATABASE_URL their pod has.
$db = strtolower(trim((string)getenv('ROLE'))) === 'assets' ? null : db();
$apk = apk_manifest();
$host = public_host();
$status = [
    'host' => $host,
    'songs' => song_count(),
    // The client data (the client's tables and the images of its screens): without it the game cannot start, with no
    // songs it starts with an empty song list, which is a server that works.
    'game_data' => game_data_present(),
    'patch' => patch_version(),
    'database' => $db !== null,
    'players' => $db ? player_count($db) : null,
    'apk' => $apk ? ['file' => $apk['file'], 'host' => $apk['host'], 'built_at' => $apk['built_at']] : null,
    // The phone can only reach this server if the APK was built for the current address.
    'apk_matches_host' => $apk ? $apk['host'] === $host : null,
];
// Whether visitors are sent to HTTPS, as plain_pages in entrypoint.sh decides it (the admin pages write the site's address so):
// the edge answers HTTPS with the server's own certificate (its authority's there) or with the owner's (the edge says so).
$https = odq_https_dir();
$status['https'] = ((is_file("$https/ca.crt") || is_file("$https/edge-owner")) && !is_file("$https/edge-plain")) || getenv('ROUTER_TLS') === 'yes';
// The part this server is (ROLE, entrypoint.sh): api for the whole server, as it always said (ROLE all or api, or none),
// else game, site, live or assets, each alone as the Helm chart runs them. Asset replicas serve files only and have no
// database of their own.
$part = strtolower(trim((string)getenv('ROLE')));
$status['role'] = in_array($part, ['game', 'site', 'live', 'assets'], true) ? $part : 'api';
// The game writes players and scores: a database this server cannot write (data/state owned by another user, a server that
// is a read-only replica) answers every read and silently loses every save. The data layer says which (DESIGN.md 6.3).
// (An asset replica's never: it has none to ask.)
$reach = $status['role'] === 'assets' ? null : site_db();
try {
    $status['writable'] = $status['role'] === 'assets' ? null : ($reach !== null && !$reach->readOnly());
} catch (OdqDbError $e) {
    // A server that stopped answering takes no write either.
    $status['writable'] = false;
}
$status['ok'] = ($status['role'] === 'assets' || ($status['database'] && $status['writable'])) && $status['game_data'] && $host !== '';
// Unhealthy answers with 503 so the healthcheck fails on it.
http_response_code($status['ok'] ? 200 : 503);
echo json_encode($status, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES), "\n";
