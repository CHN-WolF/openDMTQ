<?php
/*
 * DB-009 to DB-019: the schema as server/schema/schema.json defines it and OdqSchema renders it.
 *   On every backend: SQLite's rendering is the database the server made before 0.12.0, word for word: a database made
 *   by setup-db.php's step 0 and the admin pages' own statements of 0.11.3 (admin-tables-0.11.3.php) holds the same tables,
 *   columns, keys, indexes and triggers as one made from the schema as of version 0, and their statements are the same
 *   tokens; the newest SQLite rendering makes what a migrated old database holds.
 *   On a network backend: the schema made from nothing there has every table, column, type, key, index, collation and
 *   first row the schema names, and PostgreSQL's functions answer as SQLite does.
 *
 * Usage: php tests/data/php/schema.php      (OPENDMTQ_TEST_DATABASE_URL: the backend; SQLite without it)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';
// The start's look at who else is using the database (odq_used_by_another).
require_once ODQ_REPO . '/server/game/src/config.php';

$schema = OdqSchema::main();
$dir = odq_test_dir();

/* A statement's tokens with its whitespace made one space (and none inside parentheses' edges), for word-for-word. */
function words(string $sql): string
{
    $s = preg_replace('/\s+/', ' ', trim($sql));
    return preg_replace(['/\(\s+/', '/\s+\)/', '/\s*,\s*/'], ['(', ')', ', '], $s);
}

/* Every table, column, index and trigger of a SQLite file, as SQLite itself reports them. */
function sqlite_shape(string $path): array
{
    $pdo = new PDO("sqlite:$path");
    $out = [];
    foreach ($pdo->query("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")->fetchAll(PDO::FETCH_ASSOC) as $o) {
        if ($o['type'] === 'table') {
            $out["table {$o['name']}"] = ['sql' => words($o['sql']),
                'columns' => $pdo->query("PRAGMA table_info(\"{$o['name']}\")")->fetchAll(PDO::FETCH_ASSOC)];
            // Its indexes, the keys' own (sqlite_autoindex_) too, each with its columns and whether it is unique.
            foreach ($pdo->query("PRAGMA index_list(\"{$o['name']}\")")->fetchAll(PDO::FETCH_ASSOC) as $ix) {
                $cols = array_column($pdo->query("PRAGMA index_info(\"{$ix['name']}\")")->fetchAll(PDO::FETCH_ASSOC), 'name');
                // With its statement, read before (indexes come first in the catalogue's order), kept.
                $out["index {$ix['name']}"] = array_merge($out["index {$ix['name']}"] ?? [], ['table' => $o['name'],
                    'unique' => (int)$ix['unique'], 'origin' => $ix['origin'], 'partial' => (int)$ix['partial'], 'columns' => $cols]);
            }
        } elseif ($o['sql'] !== null) {
            // A made index's and a trigger's statement, word for word.
            $out["{$o['type']} {$o['name']}"]['sql'] = words($o['sql']);
        }
    }
    $out['BoardStamp rows'] = $pdo->query('SELECT n FROM BoardStamp')->fetchAll(PDO::FETCH_COLUMN);
    return $out;
}

// ---------------------------------------------------------------------------------------------------------- SQLite

// A start: setup-db.php on a new file (its folder its state folder) makes the database at the code's version, and notes
// the address it serves in the database (ServerState 'address', {"host"}: the game's src/config.php odq_note_address()).
mkdir("$dir/start");
$cmd = 'OPENDMTQ_STATE=' . escapeshellarg("$dir/start") . ' ' . escapeshellarg(PHP_BINARY) . ' '
    . escapeshellarg(ODQ_REPO . '/server/game/bin/setup-db.php') . ' ' . escapeshellarg("$dir/start/dmtq.db3") . ' 2>&1';
exec($cmd, $said, $code);
$started = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$dir/start/dmtq.db3"])->forTool(), 'opendmtq-test');
check('DB-009 setup-db.php makes a new database at the code\'s version', $code === 0 && $started->schemaVersion() === $schema->version(),
    implode(' ', $said));
check('DB-009 and notes the address it serves', is_array(json_decode((string)$started->value("SELECT value FROM ServerState WHERE name = 'address'"), true)));
// A start on an older database (step 0's below) still deletes the plays and purchases older than a year, as it did.
$started->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 1, 1, 'A', 1, 0, :t)",
    [':t' => time() - 400 * 86400]);
$started->run("INSERT INTO PlayerPurchase (guid, product_id, item_id, currency, price, paid, at) VALUES (1, 1, 1, 'm', 1, 1, :t)",
    [':t' => time() - 400 * 86400]);
$started->close();
exec($cmd, $said, $code);
$started = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$dir/start/dmtq.db3"])->forTool(), 'opendmtq-test');
check_same('DB-009 the next start deletes the plays and purchases older than a year', [0, 0, 0],
    [$code, (int)$started->value('SELECT COUNT(*) FROM PlayLog'), (int)$started->value('SELECT COUNT(*) FROM PlayerPurchase')]);
$started->close();

// DB-173: a start on a database another OpenDMTQ server is using now (its last start served another address, its
// worker's lease renewed while the start watches) refuses it in words with a status of its own, and notes nothing; the
// same address (this server's own run, its other copies), a lease left unrenewed or run out: it starts (before: it started
// on the other server's data with no word, and noted that server's address as its own move).
$db = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$dir/start/dmtq.db3"])->forTool(), 'opendmtq-test');
$db->run("DELETE FROM ServerState WHERE name IN ('address', 'address_moved')");
$db->run("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', :v, 1)", [':v' => '{"host":"192.168.1.11:8791"}']);
$db->run("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'other-pc:7:x', :u, 'worker')", [':u' => time() + 30]);
// Held, not renewed: a server that stopped without giving it back.
check_same('DB-173 a lease held and not renewed is no running server\'s', null, odq_used_by_another($db, '192.168.1.10:8791', 2));
// Renewed every half second meanwhile by "the other server" (a process of its own), for twelve seconds.
$renew = 'for ($i = 0; $i < 24; $i++) { (new PDO("sqlite:" . $argv[1]))->exec("UPDATE Lease SET until = " . (time() + 30)'
    . ' . " WHERE name = \'worker\'"); usleep(500000); }';
$renewer = proc_open([PHP_BINARY, '-r', $renew, "$dir/start/dmtq.db3"], [], $pipes);
check_same('DB-173 a lease renewed while the start watches: that server\'s address', '192.168.1.11:8791',
    odq_used_by_another($db, '192.168.1.10:8791', 4));
check_same('DB-173 the same address is this server\'s own', null, odq_used_by_another($db, '192.168.1.11:8791', 2));
// DB-181: renewed by this server's own worker, up before this part at the server's new address (the chart's pods after
// publicHost changed, Docker Compose's two containers): no other server, at once; another address's worker is one.
$db->run("UPDATE Lease SET note = '192.168.1.10:8791' WHERE name = 'worker'");
$began = microtime(true);
check_same('DB-181 a lease of this server\'s own worker at its new address is no other server\'s', [null, true],
    [odq_used_by_another($db, '192.168.1.10:8791', 4), microtime(true) - $began < 1]);
$db->run("UPDATE Lease SET note = '192.168.1.12:8791' WHERE name = 'worker'");
check_same('DB-181 one of a worker at a third address is', '192.168.1.11:8791', odq_used_by_another($db, '192.168.1.10:8791', 4));
$db->run("UPDATE Lease SET note = '192.168.1.11:8791' WHERE name = 'worker'");
exec('PUBLIC_HOST=192.168.1.10:8791 OPENDMTQ_STATE=' . escapeshellarg("$dir/start") . ' ' . escapeshellarg(PHP_BINARY) . ' '
    . escapeshellarg(ODQ_REPO . '/server/game/bin/setup-db.php') . ' ' . escapeshellarg("$dir/start/dmtq.db3") . ' 2>&1', $said, $code);
check_same('DB-173 setup-db.php refuses that start with its own status, in words', [5, true],
    [$code, str_contains(implode(' ', $said), 'another OpenDMTQ server, at 192.168.1.11:8791, is using this database now')]);
check_same('DB-173 and notes nothing of its own', '{"host":"192.168.1.11:8791"}',
    $db->value("SELECT value FROM ServerState WHERE name = 'address'"));
proc_close($renewer);
// Its lease run out: that server stopped; the start goes on and notes its own address.
$db->run("UPDATE Lease SET until = :u WHERE name = 'worker'", [':u' => time() - 1]);
$said = [];
exec('PUBLIC_HOST=192.168.1.10:8791 OPENDMTQ_STATE=' . escapeshellarg("$dir/start") . ' ' . escapeshellarg(PHP_BINARY) . ' '
    . escapeshellarg(ODQ_REPO . '/server/game/bin/setup-db.php') . ' ' . escapeshellarg("$dir/start/dmtq.db3") . ' 2>&1', $said, $code);
check_same('DB-173 a lease run out: the start goes on', [0, '192.168.1.10:8791'],
    [$code, json_decode((string)$db->value("SELECT value FROM ServerState WHERE name = 'address'"), true)['host'] ?? null]);
$db->close();

// Its options: --check says where a database stands (and makes none to look), --migrate-only migrates and notes no address.
$setup = escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(ODQ_REPO . '/server/game/bin/setup-db.php');
mkdir("$dir/options");
exec("$setup " . escapeshellarg("$dir/options/dmtq.db3") . ' --check 2>&1', $said, $code);
check_same('DB-009 --check on a file that is not there: behind (3), and no file made', [3, false], [$code, is_file("$dir/options/dmtq.db3")]);
exec('OPENDMTQ_STATE=' . escapeshellarg("$dir/options") . " $setup " . escapeshellarg("$dir/options/dmtq.db3") . ' --migrate-only 2>&1', $said, $code);
$options = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$dir/options/dmtq.db3"])->forTool(), 'opendmtq-test');
check_same('DB-009 --migrate-only migrates and notes no address', [0, null], [$code, $options->value("SELECT value FROM ServerState WHERE name = 'address'")]);
$options->close();
exec("$setup " . escapeshellarg("$dir/options/dmtq.db3") . ' --check 2>&1', $said, $code);
check_same('DB-009 --check at the code\'s version: 0', 0, $code);
exec("$setup --no-such-option 2>&1", $said, $code);
check_same('DB-009 an option it does not know: 2', 2, $code);

// Today's database: step 0 alone (src/data/sqlite_upgrade.php: what setup-db.php did before 0.12.0) on a new file, then
// the statements the admin pages and the platform's login make where they are first needed.
mkdir("$dir/today");
$cmd = escapeshellarg(PHP_BINARY) . ' -r ' . escapeshellarg('require $argv[1]; odq_sqlite_upgrade($argv[2]);') . ' '
    . escapeshellarg(ODQ_REPO . '/server/game/src/data/sqlite_upgrade.php') . ' ' . escapeshellarg("$dir/today/dmtq.db3") . ' 2>&1';
exec($cmd, $said, $code);
check('DB-009 step 0 alone makes the database setup-db.php made before 0.12.0', $code === 0, implode(' ', $said));
$today = new PDO("sqlite:$dir/today/dmtq.db3");
// The admin pages' own tables of 0.11.3 (made where first needed, before the schema made every table), as that
// release's files had them: the tree keeps no statement of the admin pages' since 0.12.0.
$admin = require __DIR__ . '/admin-tables-0.11.3.php';
require_once ODQ_REPO . '/server/game/src/device.php';
$admin[] = OPENDMTQ_DEVICE_TABLE;
foreach ($admin as $sql) {
    $today->exec($sql);
}
// The admin pages' account_table(): the game player's column on a table setup-db.php made.
$have = array_column($today->query('PRAGMA table_info(SiteUser)')->fetchAll(PDO::FETCH_ASSOC), 'name');
if (!in_array('guid', $have, true)) {
    $today->exec('ALTER TABLE SiteUser ADD COLUMN guid INTEGER');
}
$today = null;

// The schema's database as of version 0: what the server made before the versions began.
$pdo = new PDO("sqlite:$dir/schema0.db3", null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
foreach ($schema->createAll('sqlite', 0) as [$sql, $params]) {
    $pdo->prepare($sql)->execute($params);
}
$pdo = null;
$a = sqlite_shape("$dir/today/dmtq.db3");
$b = sqlite_shape("$dir/schema0.db3");
check_same("DB-010 SQLite's rendering has today's tables, indexes and triggers, no more, no fewer", array_keys($a), array_keys($b));
foreach ($a as $what => $shape) {
    if (str_starts_with($what, 'table ')) {
        check_same("DB-010 $what: today's statement, word for word", $shape['sql'], $b[$what]['sql'] ?? null);
        check_same("DB-010 $what: its columns as SQLite reads them (type, NOT NULL, default, key)", $shape['columns'], $b[$what]['columns'] ?? null);
    } elseif (str_starts_with($what, 'index ') || str_starts_with($what, 'trigger ')) {
        check_same("DB-010 $what", $shape, $b[$what] ?? null);
    }
}
check_same("DB-010 BoardStamp's one row", $a['BoardStamp rows'], $b['BoardStamp rows']);

// The newest rendering on SQLite is what an old database becomes when it is migrated: today's file brought to the code's
// version (no step 0: it ran above), against a file made new from the schema.
$old = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => "sqlite:$dir/today/dmtq.db3"])->forTool(), 'opendmtq-test');
$report = OdqMigrate::run($old, ['step0' => false, 'state' => "$dir/today"]);
check_same('DB-011 an old SQLite database is migrated to the code\'s version', $schema->version(), $report['to']);
$old->close();
$pdo = new PDO("sqlite:$dir/new.db3", null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
foreach ($schema->createAll('sqlite') as [$sql, $params]) {
    $pdo->prepare($sql)->execute($params);
}
$pdo = null;
$a = sqlite_shape("$dir/today/dmtq.db3");
$b = sqlite_shape("$dir/new.db3");
check_same('DB-011 the migrated database and a new one have the same tables, indexes and triggers', array_keys($a), array_keys($b));
foreach ($a as $what => $shape) {
    if (str_starts_with($what, 'table ')) {
        check_same("DB-011 $what: the same columns migrated or new", $shape['columns'], $b[$what]['columns'] ?? null);
    }
}

// ---------------------------------------------------------------------------------------------- a network backend

if (odq_test_network()) {
    $db = odq_test_db();
    $dialect = $db->dialect();
    // As the migrations make it: in their transaction (PostgreSQL), their writes without the guards (MySQL).
    $db->plain(function (OdqDb $db) use ($schema, $dialect) {
        foreach ($schema->createAll($dialect) as [$sql, $params]) {
            $db->native($sql, $params);
        }
    });
    // Every table, and each one's columns with their types and NOT NULL, from the server's own catalogue.
    $tables = OdqMigrate::tablesOf($db);
    sort($tables);
    $want = $schema->tableNames($dialect);
    sort($want);
    check_same("DB-012 every table of the schema is made on $dialect", $want, $tables);
    $bad = [];
    foreach ($schema->tableNames($dialect) as $table) {
        $cols = OdqMigrate::columnsOf($db, $table);
        if ($cols !== array_column($schema->columns($table, $dialect), 'name')) {
            $bad[] = "$table: " . implode(',', $cols);
        }
    }
    check("DB-012 every table has the schema's columns in its order", !$bad, implode(' | ', $bad));
    if ($dialect === 'pgsql') {
        $types = [];
        foreach ($db->native("SELECT table_name, column_name, data_type, is_nullable, is_identity, column_default FROM information_schema.columns WHERE table_schema = current_schema()")->all() as $r) {
            $types["{$r['table_name']}.{$r['column_name']}"] = $r;
        }
        check_same('DB-013 a 64-bit integer is bigint', 'bigint', $types['PlayLog.score']['data_type'] ?? null);
        check_same('DB-013 an auto id is an identity', 'YES', $types['PlayLog.id']['is_identity'] ?? null);
        check_same("DB-013 SQLite's rowid is an identity column of its own", 'YES', $types['Member.rowid']['is_identity'] ?? null);
        check_same('DB-013 a case-free name is citext', 'USER-DEFINED', $types['SiteUser.name']['data_type'] ?? null);
        check_same('DB-013 a real is double precision', 'double precision', $types['WebhookMessage.next_at']['data_type'] ?? null);
        check_same('DB-013 NOT NULL as the schema says', 'NO', $types['PlayerState.mpoint']['is_nullable'] ?? null);
        check_same('DB-013 a default as the schema says', "''::text", $types['PlayerBan.by']['column_default'] ?? null);
        $def = (string)$db->value("SELECT indexdef FROM pg_indexes WHERE indexname = 'PlayLog_records'");
        check('DB-013 an index is NULLS FIRST, a partial one keeps its WHERE', str_contains($def, 'NULLS FIRST') && str_contains($def, 'WHERE (is_record = 1)'), $def);
        // The functions the rewriter names, against SQLite's own answers.
        $sqlite = new PDO('sqlite::memory:');
        foreach (["'12abc'", "'  -7x'", "'abc'", "''", "'+5'", "NULL", '3.9', '-3.9', "'99999999999999999999'"] as $v) {
            $want = $sqlite->query("SELECT CAST($v AS INTEGER)")->fetchColumn();
            $want = $want === null ? null : (int)$want;
            $pgv = str_contains($v, "'") || $v === 'NULL' ? ($v === 'NULL' ? 'CAST(NULL AS text)' : $v . '::text') : $v;
            $got = $db->native("SELECT odq_int($pgv) AS v")->fetch()['v'];
            check_same("DB-014 odq_int($v) is SQLite's CAST", $want, $got);
        }
        check_same('DB-014 odq_greatest(1, NULL) is NULL as SQLite\'s max(1, NULL)', null, $db->native('SELECT odq_greatest(1, NULL) AS v')->fetch()['v']);
        check_same('DB-014 odq_least(3, 2) is 2', 2, $db->native('SELECT odq_least(3, 2) AS v')->fetch()['v']);
    } else {
        $cols = [];
        // Each name given as it is read back (MySQL 8 names the catalogue's columns in capitals).
        foreach ($db->native("SELECT table_name AS t, column_name AS c, column_type AS column_type, is_nullable AS is_nullable,
                              collation_name AS collation_name, extra AS extra, column_default AS column_default
                              FROM information_schema.columns WHERE table_schema = DATABASE()")->all() as $r) {
            $cols["{$r['t']}.{$r['c']}"] = $r;
        }
        $collation = OdqSchema::BINARY[$dialect];
        check_same('DB-013 a 64-bit integer is bigint', 'bigint', preg_replace('/\(\d+\)/', '', $cols['PlayLog.score']['column_type'] ?? ''));
        check_same('DB-013 an auto id is AUTO_INCREMENT', 'auto_increment', $cols['PlayLog.id']['extra'] ?? null);
        check_same('DB-013 text is MEDIUMTEXT', 'mediumtext', $cols['PlayerBan.reason']['column_type'] ?? null);
        check_same('DB-013 a key of text is VARCHAR of its length', 'varchar(64)', $cols['SignIn.access']['column_type'] ?? null);
        check_same('DB-013 text compares byte for byte, no padding', $collation, $cols['SignIn.access']['collation_name'] ?? null);
        check_same('DB-013 a case-free name has its case-free NO PAD collation', OdqSchema::NOCASE[$dialect], $cols['SiteUser.name']['collation_name'] ?? null);
        check('DB-013 the long address is unique by its stored hash', str_contains(strtolower((string)($cols['Webhook.url_hash']['extra'] ?? '')), 'stored')
            || str_contains(strtolower((string)($cols['Webhook.url_hash']['extra'] ?? '')), 'persistent'), json_encode($cols['Webhook.url_hash'] ?? null));
        $tableCollations = array_unique(array_column($db->native("SELECT table_collation AS c FROM information_schema.tables WHERE table_schema = DATABASE()")->all(), 'c'));
        check_same("DB-013 every table's collation is $collation", [$collation], array_values($tableCollations));
        $prefix = $db->native("SELECT sub_part AS p FROM information_schema.statistics WHERE table_schema = DATABASE() AND index_name = 'Member_udid'")->fetch()['p'] ?? null;
        check_same('DB-013 unlimited text is indexed by its first 191 characters', 191, (int)$prefix);
    }
    // The first rows: BoardStamp's 16 slots, OdqLock's global row (MySQL and MariaDB).
    check_same('DB-015 BoardStamp has its 16 slots', 16, (int)$db->value('SELECT COUNT(*) FROM BoardStamp'));
    check_same('DB-015 the change number starts at 0', 0, (int)$db->value('SELECT SUM(n) FROM BoardStamp'));
    if ($dialect !== 'pgsql') {
        check_same('DB-015 the global guard has its row', 'global', $db->native('SELECT name FROM `OdqLock`')->fetch()['name'] ?? null);
    }
    // Unique keys as SQLite has them: the long address, a message's key per webhook, a chart's row per player.
    $db->run("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES (:u, 'discord', 'en', 'record', 1)", [':u' => str_repeat('a', 900)]);
    $refused = false;
    try {
        $db->run("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES (:u, 'discord', 'en', 'record', 1)", [':u' => str_repeat('a', 900)]);
    } catch (OdqDbError $e) {
        $refused = $e->kind === 'constraint';
    }
    check('DB-016 a webhook\'s address of 900 characters is unique', $refused);
    $db->run("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES (:u, 'discord', 'en', 'record', 1)", [':u' => str_repeat('a', 899) . 'b']);
    check_same('DB-016 another address of the same length is taken', 2, (int)$db->value('SELECT COUNT(*) FROM Webhook'));
}

finish();
