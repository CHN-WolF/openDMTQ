<?php
/*
 * The database every part of the server shares: one handle per request on the data layer (data/db.php), which runs the
 * statements below on whichever database the server's settings name (the SQLite file data/state/dmtq.db3 by default, as
 * always; or MySQL, MariaDB or PostgreSQL), and the lookups of a player that most methods start with. The tables and their
 * columns are the game's: Member and Play keep the names, types and quirks of the tables earlier DMTQ servers used, so that
 * databases from those servers and from earlier OpenDMTQ versions open unchanged.
 */

require_once __DIR__ . '/config.php';
require_once __DIR__ . '/data/db.php';
// Monitoring's counters (DESIGN 8): what each request did, which the game's code tells it (OdqMetrics::game(), signin(),
// save(), purchase(), refusal(), error(), liveUpload(), with server/schema/metrics.json's labels). Nothing is written
// while METRICS is off, nor on the command line.
require_once __DIR__ . '/data/metrics.php';

/* A failure the server writes to its log, counted by monitoring as the database's or the code's (OdqMetrics::error()). */
function odq_count_error(Throwable $e): void
{
    OdqMetrics::error($e instanceof OdqDbError ? 'database' : 'exception');
}

/*
 * The request's database handle (the data layer's own, OdqDb::main()), opened at its first statement and closed when the
 * request ends. On SQLite it waits up to five seconds for another writer instead of failing at once ("database is
 * locked"), and in write-ahead mode a commit waits for the disk once, as it always did (the layer opens it so).
 */
function odq_db(): OdqDb
{
    return OdqDb::main();
}

/*
 * The handle a caller passed, on the data layer: the layer's own as it is; anything else (the site's pages, which open the
 * SQLite file with their own SQLite3 handle until they read through the layer too) as the request's own handle, which
 * reads the same file; none as the request's own.
 */
function odq_handle($db): OdqDb
{
    return $db instanceof OdqDb ? $db : odq_db();
}

/*
 * The words of the last error a read or a write the code lets fail met (odq_try_rows(), odq_try_run()), for the line the
 * server's log gets when a reply says so; '' when none failed. $said: what to keep (null: only read it).
 */
function odq_db_said(?string $said = null): string
{
    static $last = '';
    if ($said !== null) {
        $last = $said;
    }
    return $last;
}

/*
 * The rows of a statement the code lets fail, or null when it failed (a table an older database lacks, a database that
 * cannot be reached): what SQLite3's false result was before, read as nothing by the callers. Inside a write transaction a
 * failure goes up instead (odq_tolerated()).
 */
function odq_try_rows(OdqDb $db, string $sql, array $params = []): ?array
{
    try {
        return $db->rows($sql, $params);
    } catch (OdqDbError $e) {
        odq_tolerated($db, $e);
        return null;
    }
}

/* A write the code lets fail (a mark it can make again at the next call), outside a transaction: true when it ran. */
function odq_try_run(OdqDb $db, string $sql, array $params = []): bool
{
    try {
        $db->run($sql, $params);
        return true;
    } catch (OdqDbError $e) {
        odq_tolerated($db, $e);
        return false;
    }
}

/*
 * A failure the caller lets go, noted for the log (odq_db_said()); thrown again inside a write transaction: what the work
 * would do next would rest on a read or a write that did not happen, and PostgreSQL keeps nothing of a transaction one of
 * whose statements failed. A statement a transaction may lose is the layer's soft() instead.
 */
function odq_tolerated(OdqDb $db, OdqDbError $e): void
{
    odq_db_said($e->getMessage());
    if ($db->inTransaction()) {
        throw $e;
    }
}

/*
 * The first row of Member whose $column equals $value, as an associative array, or null. "First" is in rowid
 * order: a transfer code can give two rows one guid, and the game has always read the older one (the network databases
 * keep SQLite's row number as their rowid column). $value is what a request sent, compared as SQLite compares it with the
 * text the column holds (odq_compared()).
 */
function odq_member_by(string $column, $value): ?array
{
    // Only the three columns the game looks players up by; never a name from a request.
    if (!in_array($column, ['guid', 'puid', 'code'], true)) {
        return null;
    }
    $db = odq_db();
    // A database that cannot say is no player, as it always was.
    $rows = odq_try_rows($db, odq_member_sql($column), [':v' => odq_compared($value, 'text')]);
    return $rows[0] ?? null;
}

/*
 * The statement odq_member_by() runs for $column (guid, puid or code; :v the value). By the player id and by the platform
 * account it reads the players' indexes (Member_guid, Member_puid; setup-db.php), whose order after the value is the rowid's:
 * the first row without a sort, never a look through every player. tests/game/protocol.sh checks the plan SQLite makes of it.
 */
function odq_member_sql(string $column): string
{
    return "SELECT * FROM Member WHERE $column = :v ORDER BY rowid LIMIT 1";
}

/*
 * A value of a request (JSON's null, a bool, a number, a text, a list) as a statement binds it, the way SQLite3 bound it by
 * its PHP type before: ints and booleans as integers, floats as reals, null as NULL, text as text. Only what PDO binds
 * otherwise is put in the form SQLite3 gave it: a list as PHP's own text of one ("Array", whose warning SQLite3 never let
 * reach the log), an infinity (a number past a double's range in the JSON) as the text SQLite makes of one ("Inf"), not a
 * number as NULL (SQLite keeps no NaN).
 */
function odq_bound($value)
{
    if (is_array($value) || is_object($value)) {
        return 'Array';
    }
    if (is_float($value) && !is_finite($value)) {
        return is_nan($value) ? null : ($value > 0 ? 'Inf' : '-Inf');
    }
    return $value;
}

/*
 * A request's value as a statement binds it where a column of $type is compared with it: 'text' (Member's guid, puid and
 * code, which hold the numbers as text) or 'int' (a player's rows by their guid). On SQLite as SQLite3 bound it
 * (odq_bound()): SQLite then compares it as it always did, a number with a text column as text, a text with a number
 * column as a number when it reads as one. The network databases compare no text with a number (PostgreSQL refuses it,
 * MySQL turns both into numbers and finds the guid "5abc" for 5: DESIGN 2.4.5): there it is what SQLite would have
 * compared, the text of the number for a text column, the whole number of the text for a number column, and null (which
 * equals nothing) where SQLite would have found no row.
 */
function odq_compared($value, string $type)
{
    $value = odq_bound($value);
    if ($value === null || odq_db()->dialect() === 'sqlite') {
        return $value;
    }
    if ($type === 'text') {
        // A bool as SQLite's integer, an int as its digits, a real as SQLite writes one (odq_real_text()).
        if (is_bool($value) || is_int($value)) {
            return (string)(int)$value;
        }
        return is_float($value) ? odq_real_text($value) : (string)$value;
    }
    // A number column: a whole number as it is; a real or a text only when SQLite reads it as a whole number (5.0, " 5",
    // "5e0"), as SQLite's numeric affinity turns them into one; anything else matches no row there.
    if (is_bool($value) || is_int($value)) {
        return (int)$value;
    }
    $number = is_float($value) ? $value : (is_numeric($value) ? (float)$value : null);
    return $number !== null && floor($number) === $number && abs($number) < 9.0e18 ? (int)$number : null;
}

/*
 * A real as SQLite writes it as text (its "%!.15g"): fifteen significant digits, always with a point ("5.0", "1.5",
 * "1.0e+20"). A real compared with a text column on the network databases is compared as this text, as SQLite compared it.
 */
function odq_real_text(float $value): string
{
    $text = sprintf('%.15g', $value);
    // The point SQLite always writes: after the digits, or before the exponent.
    if (!str_contains($text, '.')) {
        $text = str_contains($text, 'e') ? str_replace('e', '.0e', $text) : $text . '.0';
    }
    return $text;
}

/*
 * A value as PHP turns it into text when it is written into a string ("5" for 5, "" for null and false, "1"
 * for true). Lists and objects, which no client sends where text is expected, become "".
 */
function odq_text($value): string
{
    if (is_array($value) || is_object($value)) {
        return '';
    }
    return (string)$value;
}

/*
 * A value as PHP turns it into an int with (int): the leading digits of a string ("12ab" is 12), 0 for
 * anything without them, for null and for lists.
 */
function odq_intval($value): int
{
    if (is_array($value) || is_object($value)) {
        return 0;
    }
    return (int)$value;
}
