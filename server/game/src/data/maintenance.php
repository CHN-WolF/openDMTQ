<?php
/*
 * The clean-ups (DESIGN.md 3.4): a year of plays and of purchases kept, and what has run out deleted (the admin pages'
 * sign-ins, the one-time links, the values shown once, the sign-in tries past their ten minutes, the leases), the jobs and
 * the record of changes kept to their newest, every account's game sign-ins kept to its newest eight. One statement each,
 * through the data layer: SQLite's start runs them as it ran the year's clean-up (setup-db.php), and on a network database
 * the worker runs them once a day (php setup-db.php --maintenance), whatever the number of replicas.
 */

require_once __DIR__ . '/db.php';

final class OdqMaintenance
{
    // What is kept: a year of plays and purchases, ten minutes of sign-in tries, twenty ended jobs, 5,000 changes, the
    // newest eight sign-ins of an account (src/signin.php's OPENDMTQ_SIGN_INS).
    public const YEAR = 365 * 86400;
    public const TRIES = 600;
    public const JOBS = 20;
    public const CHANGES = 5000;
    public const SIGN_INS = 8;

    /*
     * Every clean-up, on $db at the time $now (the program's clock, bound: never the database's): what each deleted, by
     * name. A table the database does not have yet (an SQLite file before its migration) is passed over.
     */
    public static function run(OdqDb $db, ?int $now = null): array
    {
        $now ??= time();
        $done = [];
        $steps = [
            // A year of plays and of purchases (the rankings, the pages and the shop's history read no further back).
            'plays' => ['PlayLog', 'DELETE FROM PlayLog WHERE played_at < :t', [':t' => $now - self::YEAR]],
            'purchases' => ['PlayerPurchase', 'DELETE FROM PlayerPurchase WHERE at < :t', [':t' => $now - self::YEAR]],
            // What has run out.
            'admin sign-ins' => ['AdminSession', 'DELETE FROM AdminSession WHERE until < :t', [':t' => $now]],
            'one-time links' => ['OneTimeLink', 'DELETE FROM OneTimeLink WHERE expires < :t', [':t' => $now]],
            'values shown once' => ['ShownOnce', 'DELETE FROM ShownOnce WHERE expires < :t', [':t' => $now]],
            'sign-in tries' => ['SignInTry', 'DELETE FROM SignInTry WHERE at < :t', [':t' => $now - self::TRIES]],
            'leases' => ['Lease', 'DELETE FROM Lease WHERE until < :t', [':t' => $now]],
            // The jobs: every running one, and the newest twenty ended (through a derived table: MySQL reads its own
            // table in a subquery no other way).
            'jobs' => ['Job', 'DELETE FROM Job WHERE ended IS NOT NULL AND id NOT IN (SELECT id FROM (SELECT id FROM Job
                       WHERE ended IS NOT NULL ORDER BY ended DESC, id DESC LIMIT ' . self::JOBS . ') AS keep)', []],
            // Every account's game sign-ins past its newest eight, by time and then by row, as each login trims its own.
            'game sign-ins' => ['SignIn', 'DELETE FROM SignIn WHERE access NOT IN (SELECT access FROM (SELECT access,
                       ROW_NUMBER() OVER (PARTITION BY puid ORDER BY at DESC, rowid DESC) AS n FROM SignIn) AS ranked
                       WHERE n <= ' . self::SIGN_INS . ')', []],
        ];
        foreach ($steps as $what => [$table, $sql, $params]) {
            if (!$db->tableExists($table)) {
                continue;
            }
            $db->run($sql, $params);
            $done[$what] = $db->changes();
        }
        // The record of changes: its newest 5,000 rows (the cut by its id: one read, then one delete).
        if ($db->tableExists('AuditLog')) {
            $cut = $db->value('SELECT id FROM AuditLog ORDER BY id DESC LIMIT 1 OFFSET ' . self::CHANGES);
            $done['changes'] = 0;
            if ($cut !== null) {
                $db->run('DELETE FROM AuditLog WHERE id <= :cut', [':cut' => (int)$cut]);
                $done['changes'] = $db->changes();
            }
        }
        return $done;
    }
}
