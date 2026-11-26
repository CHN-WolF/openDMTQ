<?php
/*
 * DB-017: every statement of the product, as the rewriter renders it for this backend, put to the server itself: EXPLAIN
 * of it on the schema made from nothing (in the second database) must parse it and find every table, column and function
 * it names. A statement the scanner says the port still answers by hand (its "port" rules in server/schema/corpus.json)
 * may fail until then and is counted apart; any other that fails is a rendering or a rule the rewriter and the scanner
 * lack. A statement the code runs on some dialects alone (the corpus's "only", from its odq: marks) is put to those
 * servers alone, and a dialect's own text the code hands to native() as it is written, never rendered (the layer runs
 * it so). Left out: what runs on SQLite alone, what the rewriter refuses, pieces of statements and statements with the
 * code's own {pieces} in them, and the SQLite path's scratch table.
 *
 * Usage: php tests/data/php/explain.php      (OPENDMTQ_TEST_DATABASE_URL: a network backend; nothing to do on SQLite)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

if (!odq_test_network()) {
    // SQLite runs every statement as the code writes it: the server's own tests run them.
    finish();
}
$db = odq_test_db(true);
OdqMigrate::run($db, ['step0' => false, 'state' => odq_test_dir() . '/none']);
$dialect = $db->dialect();
$corpus = json_decode(file_get_contents(ODQ_REPO . '/server/schema/corpus.json'), true);

$explained = 0;
$waiting = [];
foreach ($corpus['statements'] as $st) {
    // A dialect's own text runs as the code wrote it; any other as the rewriter renders it for this server.
    $sql = !empty($st['native']) ? $st['sqlite'] : $st[$dialect];
    // Another dialect's alone: this server never runs it.
    if (isset($st['only']) && !in_array($dialect, $st['only'], true)) {
        continue;
    }
    // What is left out (see the head).
    if (!empty($st['sqlite_only']) || !is_string($sql) || str_contains($st['sqlite'], '{')
        || !preg_match('/^\s*(SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH)\b/i', $st['sqlite']) || str_contains($st['sqlite'], 'PlayMerged')) {
        continue;
    }
    // Every parameter of it bound as 1 (the rewriter's own tokens: never a ? or :name inside a text).
    $named = [];
    $positional = 0;
    foreach (OdqSql::tokens($sql) as [$type, $text]) {
        if ($type === OdqSql::PARAM) {
            if ($text[0] === '?') {
                $positional++;
            } else {
                $named[$text] = true;
            }
        }
    }
    try {
        $q = $db->pdo()->prepare('EXPLAIN ' . $sql, $dialect === 'pgsql' ? [PDO::PGSQL_ATTR_DISABLE_PREPARES => true] : []);
        for ($i = 1; $i <= $positional; $i++) {
            $q->bindValue($i, 1, PDO::PARAM_INT);
        }
        foreach (array_keys($named) as $name) {
            $q->bindValue($name, 1, PDO::PARAM_INT);
        }
        $q->execute();
        $q->fetchAll();
        $explained++;
    } catch (PDOException $e) {
        $where = $st['where'][0];
        if (!empty($st['port'])) {
            // The port's: said by the scanner, answered by hand at the call site.
            $waiting[] = "$where (" . implode(', ', $st['port']) . ')';
            continue;
        }
        check("DB-017 $where renders to what the server takes", false, preg_replace('/\s+/', ' ', substr($e->getMessage(), 0, 200))
            . ' | ' . substr($sql, 0, 160));
    }
}
check("DB-017 the product's statements the server explains as they render ($explained; " . count($waiting) . ' wait for the port)',
    $explained > 150, implode('; ', array_slice($waiting, 0, 3)));
odq_test_empty($db);

finish();
