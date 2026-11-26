<?php
/* The site's one way to the database: the request's handle of the data layer, for the pages, the sign-in, MY PAGE, the PC
   client's requests and the live view's endpoints alike. Loaded by auth.php and live_lib.php; never a page of its own
   (server/apache/site.conf). */

// The data layer: every statement of the site runs through it, on whichever database the server uses (DATABASE_URL:
// SQLite as now, MySQL, MariaDB or PostgreSQL).
require_once __DIR__ . '/../game/src/data/db.php';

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
            error_log('opendmtq: the site cannot reach its database: ' . $e->getMessage());
            $db = null;
        }
    }
    return $db;
}

