<?php
/*
 * DB-005 to DB-008: the statement rewriter against server/schema/corpus.json, which the Python layer's test reads too
 * (tools/tests/test_data_sql.py): every statement of the product and every case made by hand renders to exactly the text
 * the corpus holds for MySQL, MariaDB and PostgreSQL (or is refused by the rule it names), SQLite's text stays as it is,
 * and every rule the rewriter refuses by has a case. No database is needed.
 *
 * Usage: php tests/data/php/corpus.php
 */

require __DIR__ . '/lib.php';

$corpus = json_decode(file_get_contents(ODQ_REPO . '/server/schema/corpus.json'), true);

/* What the rewriter makes of $sql for $dialect, as the corpus writes it (a refusal as {"refused": rule}). */
function rendered(string $sql, string $dialect)
{
    try {
        return OdqSql::render($sql, $dialect);
    } catch (OdqSqlRefused $e) {
        return ['refused' => $e->why];
    }
}

// DB-005: every hand-made case, each dialect.
foreach ($corpus['cases'] as $case) {
    foreach (['mysql', 'mariadb', 'pgsql'] as $d) {
        check_same("DB-005 case {$case['id']} on $d ({$case['note']})", $case[$d], rendered($case['sqlite'], $d));
    }
}

// DB-006: every statement of the product, each dialect (one line per dialect with the ones that differ, so that a
// change of the rules shows where without 1,200 lines).
foreach (['mysql', 'mariadb', 'pgsql'] as $d) {
    $differ = [];
    foreach ($corpus['statements'] as $st) {
        if ($st[$d] !== rendered($st['sqlite'], $d)) {
            $differ[] = $st['where'][0] . ': ' . substr($st['sqlite'], 0, 80);
        }
    }
    check("DB-006 the product's " . count($corpus['statements']) . " statements render as the corpus has them on $d",
        !$differ, count($differ) . ' differ: ' . implode(' | ', array_slice($differ, 0, 3)));
}

// DB-007: SQLite's text is never rendered, a rendering is the same every time (the cache gives what it gave).
$same = true;
foreach (array_merge($corpus['cases'], $corpus['statements']) as $st) {
    $same = $same && OdqSql::render($st['sqlite'], 'sqlite') === $st['sqlite'];
}
check('DB-007 on SQLite every statement runs as the code writes it', $same);
$again = true;
foreach ($corpus['statements'] as $st) {
    $again = $again && rendered($st['sqlite'], 'pgsql') === rendered($st['sqlite'], 'pgsql');
}
check('DB-007 a statement renders the same the second time', $again);
$threw = false;
try {
    OdqSql::render('SELECT 1', 'oracle');
} catch (InvalidArgumentException $e) {
    $threw = true;
}
check('DB-007 a dialect the layer does not know is refused, never taken for one', $threw);

// DB-008: every rule the rewriter refuses by has a case, and the corpus says its rules for the other layer.
$codes = [];
foreach ($corpus['cases'] as $case) {
    foreach (['mysql', 'mariadb', 'pgsql'] as $d) {
        if (is_array($case[$d])) {
            $codes[$case[$d]['refused']] = true;
        }
    }
}
foreach (['pragma', 'sqlite_master', 'transaction', 'attach', 'vacuum', 'ddl', 'derived_alias', 'limit_in', 'own_table',
          'upsert_where', 'nocase_compare', 'cast_param', 'replace_table', 'is_operand'] as $why) {
    check("DB-008 a case shows the refusal $why", isset($codes[$why]));
}
check('DB-008 the corpus writes its rules down for the Python layer', count($corpus['rules']) >= 10);

finish();
