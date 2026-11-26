"""The statement rewriter (opendmtq_tools/data/sql.py): SQLite's text untouched, the tokens, each rule's form on MySQL,
MariaDB and PostgreSQL, and the shared corpus (server/schema/corpus.json, the PHP layer's file): every statement of the
code and every hand-made case rendered for the three dialects exactly as the file says, which the PHP layer's test
(tests/data/php/corpus.php) checks against the same file."""

import json
import os
import unittest

from opendmtq_tools.data import schema as sm
from opendmtq_tools.data import sql

from .test_data_common import schema_or_skip

# The corpus beside the schema, the PHP layer's.
CORPUS = os.path.join(sm.schema_folder(), "corpus.json")


def r(text, dialect, schema=None):
    """The statement as dialect runs it."""
    return sql.render(text, dialect, schema)


def refused(test, text, dialect, why):
    """text is refused on dialect, by the rule why."""
    with test.assertRaises(sql.Refused, msg=text) as caught:
        r(text, dialect)
    test.assertEqual(caught.exception.why, why, text)


class SqliteUntouched(unittest.TestCase):
    """DB-060: on SQLite the code's text runs as it is written, byte for byte; an unknown dialect is refused."""

    def test_sqlite_text_is_never_rewritten(self):
        for text in ("SELECT max(a, b), CAST(guid AS INTEGER) FROM Play ORDER BY score DESC",
                     "INSERT OR IGNORE INTO LiveSetting (name, value) VALUES ('on', ?)",
                     "  \n\tUPDATE Play SET keys = 1 WHERE user_id IS NOT :g", "PRAGMA journal_mode",
                     "SELECT '김하늘' FROM SiteUser WHERE name = ? COLLATE NOCASE"):
            self.assertIs(r(text, "sqlite"), text)
        with self.assertRaises(ValueError):
            r("SELECT 1", "oracle")


class Tokens(unittest.TestCase):
    """DB-061: the tokens join back to the statement, character for character, whatever it holds; literals, names,
    pieces and comments are one token each."""

    def test_round_trip(self):
        for text in ("SELECT a, b FROM t WHERE c = 'x''y' AND d = \"q\"\"r\" AND e = `k``l`",
                     "SELECT '김하늘', 'Zoë ' FROM Member WHERE nickname = :n AND id = ?2 -- 끝",
                     "SELECT 'unterminated", "x\x0b\x0cy\r\nz", "SELECT 1.5, 2e10, 3e, .4 /* a */ {$x} {a{b}c}", "",
                     "SELECT a <= b, a <> b, a || b, a != b"):
            self.assertEqual("".join(t[1] for t in sql.tokens(text)), text)

    def test_kinds(self):
        kinds = [k for k, _ in sql.tokens("'a' \"b\" `c` {$d} -- e\n/* f */ :g ?3 h 4.5e6 <= .")]
        self.assertEqual([k for k in kinds if k != sql.WS],
                         [sql.STR, sql.QID, sql.BQ, sql.PIECE, sql.CMT, sql.CMT, sql.PARAM, sql.PARAM, sql.WORD, sql.NUM,
                          sql.OP, sql.OP])

    def test_words_are_ascii_only(self):
        # A letter outside ASCII is no part of a word (the PHP layer reads bytes; the two cut alike).
        self.assertEqual([t[1] for t in sql.tokens("ab김c")], ["ab", "김", "c"])


class Refusals(unittest.TestCase):
    """DB-062: the forms no dialect but SQLite's runs, and the ones the rewriter cannot render, refused by name; a
    temporary table the one schema statement it lets through."""

    def test_sqlite_own_statements(self):
        for text, why in (("PRAGMA quick_check", "pragma"), ("BEGIN IMMEDIATE", "transaction"), ("COMMIT", "transaction"),
                          ("ATTACH DATABASE 'x' AS y", "attach"), ("VACUUM", "vacuum"), ("CREATE TABLE t (x)", "ddl"),
                          ("CREATE INDEX i ON t (x)", "ddl"), ("ALTER TABLE t ADD COLUMN y", "ddl"),
                          ("DROP TABLE t", "ddl"), ("SELECT name FROM sqlite_master", "sqlite_master")):
            for dialect in ("mysql", "mariadb", "pgsql"):
                refused(self, text, dialect, why)
        self.assertEqual(r("CREATE TEMP TABLE x AS SELECT 1", "pgsql"), "CREATE TEMP TABLE x AS SELECT 1")

    def test_temp(self):
        # A temporary table is the one schema statement the rewriter lets through: TEMPORARY on MySQL and MariaDB.
        for dialect in ("mysql", "mariadb"):
            self.assertEqual(r("CREATE TEMP TABLE PlayMerged AS SELECT 1", dialect), "CREATE TEMPORARY TABLE PlayMerged AS SELECT 1")
        self.assertEqual(r("CREATE TEMP TABLE PlayMerged AS SELECT 1", "pgsql"), 'CREATE TEMP TABLE "PlayMerged" AS SELECT 1')

    def test_shapes(self):
        for dialect in ("mysql", "mariadb", "pgsql"):
            refused(self, "SELECT COUNT(*) FROM (SELECT 1)", dialect, "derived_alias")
            refused(self, "SELECT * FROM SiteUser WHERE name = ? COLLATE NOCASE", dialect, "nocase_compare")
            # a || b COLLATE NOCASE collates b alone to SQLite: no lower() can stand for that.
            refused(self, "SELECT name FROM SiteUser ORDER BY note || name COLLATE NOCASE", dialect, "is_operand")
        # x IS NOT y + 1 is x IS NOT (y + 1) to SQLite, which MySQL's <=> would not keep; PostgreSQL's words bind as IS.
        for dialect in ("mysql", "mariadb"):
            refused(self, "SELECT 1 FROM PlayerState WHERE mpoint IS NOT qpoint + 1", dialect, "is_operand")
            refused(self, "SELECT 1 FROM PlayerState WHERE 1 + mpoint IS qpoint", dialect, "is_operand")
        self.assertEqual(r("SELECT 1 FROM PlayerState WHERE mpoint IS NOT qpoint + 1", "pgsql"),
                         'SELECT 1 FROM "PlayerState" WHERE mpoint IS DISTINCT FROM qpoint + 1')
        # A call rule 3 or 4 wrote is one operand, whole.
        self.assertEqual(r("SELECT 1 FROM SiteUser WHERE ifnull(note, '') IS NOT :n", "mysql"),
                         "SELECT 1 FROM SiteUser WHERE NOT (COALESCE(note, '') <=> :n)")
        self.assertEqual(r("SELECT 1 FROM Play WHERE max(a, b) IS :n", "mariadb"),
                         "SELECT 1 FROM Play WHERE (GREATEST(a, b) <=> :n)")
        self.assertEqual(r("SELECT COUNT(*) FROM (SELECT 1) AS r", "pgsql"), "SELECT COUNT(*) FROM (SELECT 1) AS r")
        for dialect in ("mysql", "mariadb"):
            refused(self, "DELETE FROM SignIn WHERE access IN (SELECT access FROM SignIn WHERE at < 5)", dialect, "own_table")
            # Read through a derived table (MySQL materialises it), the same is no refusal.
            r("DELETE FROM SignIn WHERE access IN (SELECT access FROM (SELECT access FROM SignIn WHERE at < 5) AS k)", dialect)
            refused(self, "SELECT a FROM t WHERE b IN (SELECT b FROM u LIMIT 3)", dialect, "limit_in")
            refused(self, "INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2 WHERE t.a > 0", dialect,
                    "upsert_where")
            refused(self, "SELECT CAST(? AS INTEGER)", dialect, "cast_param")
        self.assertIn("LIMIT 3", r("SELECT a FROM t WHERE b IN (SELECT b FROM u LIMIT 3)", "pgsql"))


class Functions(unittest.TestCase):
    """DB-063: scalar max()/min() of two or more (an aggregate stays), ifnull() as COALESCE(), CAST by SQLite's rules."""

    def test_max_min(self):
        text = "SELECT MAX(score), max(score, :s), min(a, b, c), MIN(x) FROM Play"
        self.assertEqual(r(text, "mysql"), "SELECT MAX(score), GREATEST(score, :s), LEAST(a, b, c), MIN(x) FROM Play")
        self.assertEqual(r(text, "pgsql"),
                         'SELECT MAX(score), odq_greatest(score, :s), odq_least(odq_least(a, b), c), MIN(x) FROM "Play"')
        self.assertEqual(r("SET score = MIN(MAX(score, 0), 2147483647)", "mariadb"), "SET score = LEAST(GREATEST(score, 0), 2147483647)")
        self.assertEqual(r("SELECT ifnull(a, 0), IFNULL(b, 1)", "pgsql"), "SELECT COALESCE(a, 0), COALESCE(b, 1)")

    def test_casts(self):
        self.assertEqual(r("SELECT CAST(guid AS INTEGER) FROM Member", "pgsql"), 'SELECT odq_int(guid) FROM "Member"')
        self.assertEqual(r("SELECT CAST(guid AS INTEGER) FROM Member", "mysql"),
                         "SELECT (CASE WHEN (guid) IS NULL THEN NULL ELSE CAST(COALESCE(NULLIF(REGEXP_SUBSTR(guid, "
                         "'^[[:space:]]*[-+]?[0-9]+'), ''), '0') AS SIGNED) END) FROM Member")
        self.assertEqual(r("SELECT CAST(x AS TEXT), CAST(y AS REAL)", "mysql"), "SELECT CAST(x AS CHAR), CAST(y AS DOUBLE)")
        self.assertEqual(r("SELECT CAST(x AS TEXT), CAST(y AS REAL)", "pgsql"), "SELECT CAST(x AS TEXT), CAST(y AS DOUBLE PRECISION)")
        self.assertIn("REGEXP_SUBSTR(`keys`,", r("SELECT CAST(keys AS INTEGER)", "mysql"))


class IsValue(unittest.TestCase):
    """DB-064: x IS v and x IS NOT v (v no NULL, TRUE, FALSE or DISTINCT) as NULL-safe equality."""

    def test_forms(self):
        self.assertEqual(r("WHERE udid IS NOT :check AND toast IS 'ban' AND x IS NOT NULL", "pgsql"),
                         "WHERE udid IS DISTINCT FROM :check AND toast IS NOT DISTINCT FROM 'ban' AND x IS NOT NULL")
        self.assertEqual(r("WHERE udid IS NOT ? AND LiveSwitch.toast IS 'ban'", "mysql"),
                         "WHERE NOT (udid <=> ?) AND (LiveSwitch.toast <=> 'ban')")
        self.assertEqual(r("WHERE lower(n) IS NOT ?", "mysql"), "WHERE NOT (lower(n) <=> ?)")
        self.assertEqual(r("WHERE p.by IS NOT ?", "mysql"), "WHERE NOT (p.`by` <=> ?)")


class Order(unittest.TestCase):
    """DB-065: an ORDER BY's COLLATE NOCASE as a binary order of lower(x); PostgreSQL's ORDER BY terms with SQLite's place
    for NULLs (first going up, last going down), right after each term's last word."""

    def test_nocase(self):
        text = "SELECT name FROM SiteUser ORDER BY name COLLATE NOCASE"
        self.assertEqual(r(text, "mysql"), "SELECT name FROM SiteUser ORDER BY LOWER(name) COLLATE utf8mb4_0900_bin")
        self.assertEqual(r(text, "mariadb"), "SELECT name FROM SiteUser ORDER BY LOWER(name) COLLATE utf8mb4_nopad_bin")
        self.assertEqual(r(text, "pgsql"), 'SELECT name FROM "SiteUser" ORDER BY lower(name) COLLATE "C" NULLS FIRST')

    def test_nulls(self):
        self.assertEqual(r("SELECT a FROM t\n ORDER BY a DESC,\n   b, c ASC\n LIMIT 1", "pgsql"),
                         "SELECT a FROM t\n ORDER BY a DESC NULLS LAST,\n   b NULLS FIRST, c ASC NULLS FIRST\n LIMIT 1")
        self.assertEqual(r("SELECT a FROM t ORDER BY a DESC, b", "mysql"), "SELECT a FROM t ORDER BY a DESC, b")
        self.assertEqual(
            r("SELECT ROW_NUMBER() OVER (PARTITION BY g ORDER BY (id = x) DESC, id) AS p FROM t ORDER BY p", "pgsql"),
            "SELECT ROW_NUMBER() OVER (PARTITION BY g ORDER BY (id = x) DESC NULLS LAST, id NULLS FIRST) AS p FROM t "
            "ORDER BY p NULLS FIRST")
        self.assertEqual(r("SELECT 1 ORDER BY MIN(MAX(l.score, 0), 2147483647) DESC", "pgsql"),
                         "SELECT 1 ORDER BY odq_least(odq_greatest(l.score, 0), 2147483647) DESC NULLS LAST")
        self.assertEqual(r("SELECT a FROM t ORDER BY a NULLS LAST", "pgsql"), "SELECT a FROM t ORDER BY a NULLS LAST")


class Inserts(unittest.TestCase):
    """DB-066 to DB-068: INSERT OR IGNORE, SQLite's upsert and INSERT OR REPLACE as each dialect's."""

    def test_or_ignore(self):
        one = "INSERT OR IGNORE INTO LiveSetting (name, value) VALUES ('on', :v)"
        self.assertEqual(r(one, "mysql"), "INSERT INTO LiveSetting (name, value) VALUES ('on', :v)" + sql.IGNORE_ONE)
        self.assertEqual(r(one, "pgsql"), "INSERT INTO \"LiveSetting\" (name, value) VALUES ('on', :v) ON CONFLICT DO NOTHING")
        self.assertEqual(r("INSERT OR IGNORE INTO t (a) VALUES (1), (2)", "mariadb"),
                         "INSERT IGNORE INTO t (a) VALUES (1), (2)" + sql.IGNORE_MANY)
        self.assertEqual(r("INSERT INTO t (a) SELECT a FROM u WHERE a > 0 ON CONFLICT (a) DO NOTHING", "mysql"),
                         "INSERT IGNORE INTO t (a) SELECT a FROM u WHERE a > 0" + sql.IGNORE_MANY)

    def test_upserts(self):
        text = ("INSERT INTO PlayerState (guid, mpoint) VALUES (:g, :m) ON CONFLICT (guid) DO UPDATE SET "
                "mpoint = excluded.mpoint, qpoint = PlayerState.qpoint + 1")
        self.assertEqual(r(text, "mysql"), "INSERT INTO PlayerState (guid, mpoint) VALUES (:g, :m) AS odq_new ON DUPLICATE "
                                           "KEY UPDATE mpoint = odq_new.mpoint, qpoint = PlayerState.qpoint + 1")
        self.assertEqual(r(text, "mariadb"), "INSERT INTO PlayerState (guid, mpoint) VALUES (:g, :m) ON DUPLICATE KEY UPDATE "
                                             "mpoint = VALUES(mpoint), qpoint = PlayerState.qpoint + 1")
        self.assertEqual(r(text, "pgsql"), text.replace("PlayerState", '"PlayerState"'))
        self.assertEqual(r("INSERT INTO PlayerBan (guid, by) VALUES (?, ?) ON CONFLICT (guid) DO UPDATE SET by = excluded.by",
                           "mariadb"),
                         "INSERT INTO PlayerBan (guid, `by`) VALUES (?, ?) ON DUPLICATE KEY UPDATE `by` = VALUES(`by`)")

    def test_upsert_names(self):
        # DB-119: a name of the row there in an upsert's SET, which SQLite reads as that row: qualified by the table where
        # the new row's names make it ambiguous (MySQL's alias holds the listed columns, PostgreSQL's excluded every
        # column); MariaDB's VALUES(c) and MySQL's of several rows have no second row in scope. Targets, calls,
        # subqueries and RETURNING keep their names.
        schema = schema_or_skip()
        text = ("INSERT INTO GameSetting (name, value) VALUES (:n, :v) ON CONFLICT (name) DO UPDATE SET "
                "value = value || excluded.value")
        self.assertEqual(r(text, "mysql", schema), "INSERT INTO GameSetting (name, value) VALUES (:n, :v) AS odq_new ON "
                                                   "DUPLICATE KEY UPDATE value = GameSetting.value || odq_new.value")
        self.assertEqual(r(text, "mariadb", schema), "INSERT INTO GameSetting (name, value) VALUES (:n, :v) ON DUPLICATE "
                                                     "KEY UPDATE value = value || VALUES(value)")
        self.assertEqual(r(text, "pgsql", schema), 'INSERT INTO "GameSetting" (name, value) VALUES (:n, :v) ON CONFLICT '
                                                   '(name) DO UPDATE SET value = "GameSetting".value || excluded.value')
        two = ("INSERT INTO PlayerState (guid, mpoint) VALUES (1, 2), (3, 4) ON CONFLICT (guid) DO UPDATE SET "
               "mpoint = mpoint + excluded.mpoint, exp = exp + 1")
        self.assertEqual(r(two, "mysql", schema), "INSERT INTO PlayerState (guid, mpoint) VALUES (1, 2), (3, 4) ON "
                                                  "DUPLICATE KEY UPDATE mpoint = mpoint + VALUES(mpoint), exp = exp + 1")
        self.assertEqual(r(two, "pgsql", schema), 'INSERT INTO "PlayerState" (guid, mpoint) VALUES (1, 2), (3, 4) ON '
                                                  'CONFLICT (guid) DO UPDATE SET mpoint = "PlayerState".mpoint + '
                                                  'excluded.mpoint, exp = "PlayerState".exp + 1')
        kept = ("INSERT INTO PlayerState (guid, mpoint) VALUES (1, 2) ON CONFLICT (guid) DO UPDATE SET "
                "mpoint = max(mpoint, (SELECT max(guid) FROM PlayerItem)) RETURNING mpoint")
        self.assertEqual(r(kept, "mysql", schema), "INSERT INTO PlayerState (guid, mpoint) VALUES (1, 2) AS odq_new ON "
                                                   "DUPLICATE KEY UPDATE mpoint = GREATEST(PlayerState.mpoint, (SELECT "
                                                   "max(guid) FROM PlayerItem)) RETURNING mpoint")

    def test_or_replace(self):
        self.assertEqual(r("INSERT OR REPLACE INTO WebhookState (name, value) VALUES ('state', ?)", "mysql"),
                         "REPLACE INTO WebhookState (name, value) VALUES ('state', ?)")
        schema = schema_or_skip()
        self.assertEqual(r("INSERT OR REPLACE INTO WebhookState (name, value) VALUES ('state', ?)", "pgsql", schema),
                         "INSERT INTO \"WebhookState\" (name, value) VALUES ('state', ?) ON CONFLICT (name) DO UPDATE SET "
                         "value = excluded.value")
        rendered = r("INSERT OR REPLACE INTO LiveSwitch (guid, live) VALUES (?, 1)", "pgsql", schema)
        self.assertIn(" ON CONFLICT (guid) DO UPDATE SET live = excluded.live, token = DEFAULT", rendered)
        with self.assertRaises(sql.Refused) as caught:
            r("INSERT OR REPLACE INTO NoSuchTable (a) VALUES (1)", "pgsql", schema)
        self.assertEqual(caught.exception.why, "replace_table")


class Names(unittest.TestCase):
    """DB-069: MySQL's reserved names (as the code writes them, in lower case) and double-quoted names in backticks;
    PostgreSQL's mixed-case names and backticked names in double quotes; none inside a literal or a piece."""

    def test_names(self):
        self.assertEqual(r("SELECT keys, key, by, before, KEY FROM Play WHERE x = 'keys' ORDER BY keys", "mysql"),
                         "SELECT `keys`, `key`, `by`, `before`, KEY FROM Play WHERE x = 'keys' ORDER BY `keys`")
        self.assertEqual(r('SELECT "a""b" FROM t', "mysql"), 'SELECT `a"b` FROM t')
        self.assertEqual(r("SELECT isAllCombo, `x` FROM Play WHERE 'Play' = ? AND {$isAll}", "pgsql"),
                         "SELECT \"isAllCombo\", \"x\" FROM \"Play\" WHERE 'Play' = ? AND {$isAll}")


class Changed(unittest.TestCase):
    """DB-070: the table a statement changes (the rankings' change number rises after a change of PlayLog, Play or
    Member), as the PHP layer reads it."""

    def test_tables(self):
        for text, table in (("INSERT INTO PlayLog (a) VALUES (1)", "PlayLog"), ("INSERT OR IGNORE INTO Play (a) VALUES (1)", "Play"),
                            ("  UPDATE Member SET a = 1", "Member"), ("UPDATE OR IGNORE Play SET a = 1", "Play"),
                            ("DELETE FROM PlayerState", "PlayerState"), ('REPLACE INTO "Play" (a) VALUES (1)', "Play"),
                            ("SELECT * FROM Play", None)):
            self.assertEqual(sql.changed_table(text), table, text)


class SharedCorpus(unittest.TestCase):
    """DB-072: every statement and hand-made case of server/schema/corpus.json rendered for MySQL, MariaDB and PostgreSQL
    exactly as the file says (the PHP layer's test reads the same file): the two layers' rules are one."""

    def test_every_statement(self):
        if not os.path.isfile(CORPUS):
            self.skipTest(f"no corpus at {CORPUS}: server/schema comes with the PHP data layer")
        schema = schema_or_skip()
        with open(CORPUS, encoding="utf-8") as f:
            corpus = json.load(f)
        entries = corpus["cases"] + corpus["statements"]
        self.assertGreater(len(corpus["statements"]), 100)
        checked = 0
        for s in entries:
            for dialect in corpus["dialects"]:
                try:
                    got = sql.render(s["sqlite"], dialect, schema)
                except sql.Refused as e:
                    got = {"refused": e.why}
                self.assertEqual(got, s[dialect], f"{s.get('id') or s.get('where')} on {dialect}")
                checked += 1
        self.assertEqual(checked, len(corpus["dialects"]) * len(entries))


if __name__ == "__main__":
    unittest.main()
