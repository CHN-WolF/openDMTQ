<?php
/*
 * Each part's health and readiness (DESIGN.md 6.3), for Kubernetes' probes and whatever else watches the server, on every
 * role (site.conf names both addresses for each):
 *
 *   GET /opendmtq/health  200 {"ok": true, "role"}: the part answers. Nothing else is asked (a liveness probe must not
 *                         restart a part because its database is away).
 *   GET /opendmtq/ready   200 {"ready": true, "role", "database", "schema", "cache"} when the database answers within 2
 *                         seconds, is at the schema's version this code needs, and takes writes (a replica server would
 *                         take every read and lose every save), and the role has what it needs: the game and the assets
 *                         the client data, the live view its window folder writable. Else 503 {"ready": false, "why",
 *                         "role", "cache"}, why one of database, schema_behind, schema_ahead, read_only, game_data,
 *                         live_folder. The cache's state ("ok", "down" or "none", and with down its reason, "cache_why")
 *                         is said beside it and never makes a part unready: the server works without its cache (DESIGN.md
 *                         7.4).
 *
 * No sign-in, and nothing more than ready or why not. Loads none of the site's pages: a probe every few seconds costs one
 * look at the database and two at the disk.
 */

// Where everything is (the folders, the client data's address) and the data layer with its migrations' version check.
require_once __DIR__ . '/../game/src/config.php';
require_once __DIR__ . '/../game/src/data/db.php';
require_once __DIR__ . '/../game/src/data/migrate.php';
// The cache's own client (its state for the answer) and the server's figures: the probe is a request like any other, and
// counts itself (its route, status and time; a database failure among the errors).
require_once __DIR__ . '/../game/src/data/cache.php';
require_once __DIR__ . '/../game/src/data/metrics.php';
OdqMetrics::begin();

// The answers are for programs: JSON, never kept by a cache.
header('Content-Type: application/json');
header('Cache-Control: no-store');

/* This server's role as its start named it (ROLE): game, site, live, assets, or all (every part, as one PC runs it; the
   chart's and the image's older name api is the same). */
function ready_role(): string
{
    $role = strtolower(trim((string)getenv('ROLE')));
    return in_array($role, ['game', 'site', 'live', 'assets'], true) ? $role : 'all';
}

/* One answer and the end. */
function ready_answer(int $status, array $body): void
{
    http_response_code($status);
    echo json_encode($body, JSON_UNESCAPED_SLASHES), "\n";
    exit;
}

/* The cache's state beside the answer: {"cache": "none"} without CACHE_URL, "ok" while the store answers, "down" with its
   reason ("cache_why": refused, name, timeout, certificate, login, ..., or a CACHE_URL's own error) when it does not or
   failed within the last 10 seconds. Asked of the cache's own client (OdqCache::main()->state(), a PING), which never
   throws. */
function ready_cache(): array
{
    $cache = OdqCache::main();
    $state = $cache->state();
    return $state === 'down' ? ['cache' => $state, 'cache_why' => $cache->why()] : ['cache' => $state];
}

/* Whether the client data is there (the client's tables and its screens' images): without it the game cannot start, and
   the assets have nothing to serve. As health.php's game_data finds it. */
function ready_game_data(): bool
{
    return odq_served_file('patch/phone_new/' . odq_patch_id() . '/android/patch_new.csv.lz4') !== null;
}

$role = ready_role();
$path = parse_url((string)($_SERVER['REQUEST_URI'] ?? ''), PHP_URL_PATH);

// Liveness: the part answers, and that is all.
if ($path === '/opendmtq/health') {
    ready_answer(200, ['ok' => true, 'role' => $role]);
}

// The live view's clean-up of what stopped streams left, once a minute at most, where its window is: the probe that asks
// every few seconds is the one thing sure to come (health.php does the same).
if (in_array($role, ['all', 'live'], true)) {
    require_once __DIR__ . '/live_lib.php';
    live_sweep();
}

$cache = ready_cache();
// What the role needs besides the database: the client data for the game and the assets.
if (in_array($role, ['all', 'game', 'assets'], true) && !ready_game_data()) {
    ready_answer(503, ['ready' => false, 'why' => 'game_data', 'role' => $role] + $cache);
}
// The live view's window, where the uploads go (data/state/live): a folder it can write.
if (in_array($role, ['all', 'live'], true)) {
    $window = odq_state_dir() . '/live';
    if (!is_dir($window) || !is_writable($window)) {
        ready_answer(503, ['ready' => false, 'why' => 'live_folder', 'role' => $role] + $cache);
    }
}
// The assets serve files alone: no database of theirs to ask.
if ($role === 'assets') {
    ready_answer(200, ['ready' => true, 'role' => $role] + $cache);
}

// The database within 2 seconds: the server's own settings with a short connect and statement limit, on a handle of the
// probe's own (named so to the database server).
try {
    $settings = clone OdqDbSettings::current();
    $settings->connectTimeout = 2;
    $settings->statementTimeout = 2;
    $settings->lockTimeout = 2;
    // A SQLite file that is not there is no database: the probe never makes one.
    if ($settings->driver === 'sqlite' && (!is_file($settings->path) || filesize($settings->path) === 0)) {
        ready_answer(503, ['ready' => false, 'why' => 'database', 'role' => $role] + $cache);
    }
    $db = OdqDb::open($settings, 'opendmtq-ready');
    // At the schema's version this code needs: behind it, the migrations have not run yet (a pod newer than its database
    // waits for the migration Job); ahead of it, a newer release prepared it.
    $status = OdqMigrate::status($db);
    if ($status !== OdqMigrate::CURRENT) {
        ready_answer(503, ['ready' => false, 'why' => $status === OdqMigrate::AHEAD ? 'schema_ahead' : 'schema_behind',
            'role' => $role] + $cache);
    }
    if ($db->readOnly()) {
        ready_answer(503, ['ready' => false, 'why' => 'read_only', 'role' => $role] + $cache);
    }
    // Which database answered, and at what version of the schema: for whoever reads the probe by hand.
    $answer = ['ready' => true, 'role' => $role, 'database' => $db->dialect(), 'schema' => $db->schemaVersion()] + $cache;
    $db->close();
    ready_answer(200, $answer);
} catch (Throwable $e) {
    // A DATABASE_URL that names nothing, a server that does not answer in time, a schema this code cannot read: why in the
    // part's log, the probe's answer as short as the others.
    error_log('opendmtq: not ready, the database: ' . $e->getMessage());
    OdqMetrics::error('database');
    ready_answer(503, ['ready' => false, 'why' => 'database', 'role' => $role] + $cache);
}
