<?php
/* The site's one way to the database: the request's handle of the data layer, for the pages, the sign-in, MY PAGE, the PC
   client's requests and the live view's endpoints alike. Loaded by auth.php and live_lib.php; never a page of its own
   (server/apache/site.conf). */

// The data layer: every statement of the site runs through it, on whichever database the server uses (DATABASE_URL:
// SQLite as now, MySQL, MariaDB or PostgreSQL).
require_once __DIR__ . '/../game/src/data/db.php';
// The server's figures (DESIGN.md 8): a database failure written to the log is counted among the errors they show.
require_once __DIR__ . '/../game/src/data/metrics.php';

/* A failure of the database, written to the part's log as it always was ("opendmtq: <what>: <the layer's words>") and
   counted among the errors the figures show (opendmtq_errors_total, kind database). */
function site_db_error(string $what, Throwable $e): void
{
    error_log('opendmtq: ' . $what . ': ' . $e->getMessage());
    OdqMetrics::error('database');
}

/*
 * The request's database handle (OdqDb::main(): the site, the sign-in, the live view and the game's own reads share it),
 * or null while there is none to reach: a SQLite file that is not there or is empty (the site never makes one: the start
 * does), a DATABASE_URL that names nothing the layer can open, a server that does not answer. Asked once a request: a
 * server that does not answer costs one connect timeout, not one a statement.
 */
function site_db(): ?OdqDb
{
    static $db = false;
    if ($db === false) {
        $db = null;
        try {
            $main = OdqDb::main();
            $s = $main->settings();
            // SQLite opens a file that is not there by making it: looked at first, as before.
            if ($s->driver !== 'sqlite' || (is_file($s->path) && filesize($s->path) > 0)) {
                // The connection now, so that a server that does not answer is found here, once.
                $main->connect();
                $db = $main;
            }
        } catch (OdqDbSettingsError | OdqDbError $e) {
            // In the container's log, as SQLite3 said why it could not open a file: the pages say the site is down.
            site_db_error('the site cannot reach its database', $e);
            $db = null;
        }
    }
    return $db;
}

/*
 * What the server keeps in the database that two of its parts share (DESIGN.md 6.4), where files beside the database
 * held it before 0.12.0 (the migrations copied each file in once, server/game/src/data/migrate.php import_files): every
 * part reads the one row, whichever replica or PC wrote it.
 *
 *   ServerState  one named value a row, as JSON (the owner's notice, the in-game maintenance's last change)
 *   ServerKey    the server's secrets (the cookie's key, the owner's site account, the owner's Sign out everywhere else)
 */

/* ServerState's value of $name as PHP reads its JSON, or null when there is none (or no database to ask). */
function server_state(string $name)
{
    $db = site_db();
    try {
        $value = $db?->value('SELECT value FROM ServerState WHERE name = :n', [':n' => $name]);
    } catch (OdqDbError $e) {
        // A database without the table (one the start has not prepared) holds no such value.
        return null;
    }
    return is_string($value) ? json_decode($value, true) : null;
}

/*
 * One of the server's secrets (ServerKey), or null when there is none (or no database). With $make, a secret that is
 * missing is made: $make() gives a new one, written only where no row is (insert-if-absent), then read back, so that two
 * parts making it at once both take the one that stayed.
 */
function server_key(string $name, ?callable $make = null): ?string
{
    $db = site_db();
    if ($db === null) {
        return null;
    }
    try {
        $secret = $db->value('SELECT secret FROM ServerKey WHERE name = :n', [':n' => $name]);
        if ($secret === null && $make !== null) {
            $db->run('INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (:n, :s, :t)',
                [':n' => $name, ':s' => (string)$make(), ':t' => time()]);
            $secret = $db->value('SELECT secret FROM ServerKey WHERE name = :n', [':n' => $name]);
        }
    } catch (OdqDbError $e) {
        site_db_error("the site cannot read the server's key $name", $e);
        return null;
    }
    return $secret === null ? null : (string)$secret;
}

/* Sets one of the server's secrets (ServerKey) to $secret, whether it was there or not. False when the database could not
   take it. */
function server_key_set(string $name, string $secret): bool
{
    $db = site_db();
    try {
        $db?->run('INSERT INTO ServerKey (name, secret, made_at) VALUES (:n, :s, :t)
                   ON CONFLICT (name) DO UPDATE SET secret = excluded.secret, made_at = excluded.made_at',
            [':n' => $name, ':s' => $secret, ':t' => time()]);
    } catch (OdqDbError $e) {
        site_db_error("the site cannot write the server's key $name", $e);
        return false;
    }
    return $db !== null;
}
