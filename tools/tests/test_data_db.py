"""The data layer's handle (opendmtq_tools/data/db.py) on SQLite and, when the run names one (OPENDMTQ_TEST_DATABASE_URL),
on a MySQL, MariaDB or PostgreSQL server: SQLite's types and rows, the parameters, SQLite's counts, the guarded write
transactions and their retries, soft statements, the rankings' change number, the time limits, the connection's
failures and TLS, the pool, the session's text rules, local days, and the rewritten statements giving SQLite's results."""

import os
import socket
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import settings as st

from .test_data_common import FreshDatabases, backend_settings, backend_or_skip, schema_or_skip


def seed_players(d, n=3):
    """n made-up players with a row of Member each."""
    for i in range(1, n + 1):
        d.execute("INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES (?, ?, ?, ?, ?, ?)",
                  (i, f"player {i}", str(i), str(i), f"phone {i}", f"c{i}"))


def with_settings(settings, **changes):
    """A copy of settings with changes (a shorter time limit, another TLS mode)."""
    return settings.copy(**changes)


class Values(FreshDatabases):
    """DB-082, DB-083, DB-084: the connection says what it is; values come back in SQLite's types; rows read as
    sqlite3.Row does."""

    def test_what_it_is(self):
        for d in self.dbs:
            self.assertIn(d.dialect, ("sqlite", "mysql", "mariadb", "pgsql"))
            self.assertTrue(d.supported(), d.server_version)
            self.assertFalse(d.read_only())
            self.assertEqual(d.schema_version(), self.schema.version)
        if self.net is not None and self.net.dialect in ("mysql", "mariadb"):
            # A mysql:// URL on a MariaDB server is MariaDB's dialect: the server says which it is.
            s = backend_settings()
            mysql_url = with_settings(s)
            mysql_url.dialect = "mysql"
            d = self.connect(mysql_url)
            self.assertEqual(d.dialect, "mariadb" if "mariadb" in d.server_version.lower() else "mysql")

    def test_types(self):
        for d in self.dbs:
            d.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                      "(1, 1, 3, 'A', 10, 1, 100)")
            d.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                      "(1, 2, 4, 'B', 20, 0, 101)")
            self.assertEqual(d.value("SELECT SUM(score) FROM PlayLog"), 7)
            self.assertIs(type(d.value("SELECT SUM(score) FROM PlayLog")), int)
            self.assertEqual(d.value("SELECT AVG(score) FROM PlayLog"), 3.5)
            self.assertIs(type(d.value("SELECT AVG(judgement) FROM PlayLog")), float)
            self.assertEqual(d.value("SELECT COUNT(*) FROM PlayLog WHERE score > 99"), 0)
            self.assertIsNone(d.value("SELECT SUM(score) FROM PlayLog WHERE score > 99"))
            # A comparison as a value: 0 or 1 (PostgreSQL's booleans too).
            self.assertEqual([tuple(r) for r in d.rows("SELECT score = 3, score > 3 FROM PlayLog ORDER BY id")], [(1, 0), (0, 1)])
            self.assertEqual(d.value("SELECT EXISTS (SELECT 1 FROM PlayLog)"), 1)
            d.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)", (9, "김하늘 ", "9", "9", "x"))
            self.assertEqual(d.value("SELECT nickname FROM Member WHERE id = 9"), "김하늘 ")
            d.execute("INSERT INTO WebhookMessage (hook, key, kind, event, made_at, next_at) VALUES (1, 'k', 'd', 'e', 1, ?)",
                      (1700000000.123456,))
            self.assertEqual(d.value("SELECT next_at FROM WebhookMessage"), 1700000000.123456)
            self.assertEqual(d.value("SELECT nickname FROM Member WHERE id = 99", default="none"), "none")

    def test_rows_read_as_sqlite_rows(self):
        for d in self.dbs:
            seed_players(d, 2)
            row = d.row("SELECT guid, nickname AS Name FROM Member WHERE id = ?", (1,))
            self.assertEqual((row[0], row["guid"], row["GUID"], row["name"], row["Name"]), ("1", "1", "1", "player 1", "player 1"))
            self.assertEqual(row.keys(), ["guid", "Name"])
            self.assertEqual(dict(row), {"guid": "1", "Name": "player 1"})
            self.assertEqual(tuple(row), ("1", "player 1"))
            self.assertEqual(len(row), 2)
            self.assertEqual(row, d.row("SELECT guid, nickname AS Name FROM Member WHERE id = ?", (1,)))
            with self.assertRaises(IndexError):
                row["nope"]
            self.assertEqual([r[0] for r in d.execute("SELECT id FROM Member ORDER BY id")], [1, 2])
            cur = d.execute("SELECT id FROM Member ORDER BY id")
            self.assertEqual((cur.fetchone()[0], [r[0] for r in cur.fetchall()]), (1, [2]))
            self.assertIsNone(d.row("SELECT id FROM Member WHERE id = 99"))


class Catalogue(FreshDatabases):
    """DB-113, DB-114: a dialect's own text run as it is (native()), whether a table is there, the database's size; the
    events the metrics read (Database.observer), with the PHP layer's names."""

    def test_native_table_exists_size(self):
        for d in self.dbs:
            self.assertTrue(d.table_exists("PlayLog"))
            self.assertFalse(d.table_exists("NoSuchTable"))
            self.assertGreater(d.size(), 0)
            if d.dialect == "pgsql":
                self.assertEqual(d.native("SELECT current_setting('TimeZone') IS NOT NULL").fetchone()[0], 1)
            elif d.dialect != "sqlite":
                self.assertEqual(d.native("SELECT @@SESSION.sql_mode LIKE ?", ("%PIPES_AS_CONCAT%",)).fetchone()[0], 1)

    def test_observer(self):
        seen = []
        dbm.Database.observer = lambda event, **fields: seen.append((event, fields))
        self.addCleanup(setattr, dbm.Database, "observer", None)
        for d in self.dbs:
            seen.clear()
            d.value("SELECT COUNT(*) FROM PlayLog")
            d.write("player:5", lambda tx: tx.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (5, 0, 0, 0)"))
            with self.assertRaises(dbm.DbError):
                d.write("site-user:ann", lambda tx: tx.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) "
                                                               "VALUES (5, 0, 0, 0)"))
            events = [(e, f.get("kind"), f.get("guard"), f.get("outcome")) for e, f in seen]
            self.assertIn(("query", "read", None, None), events)
            self.assertIn(("query", "write", None, None), events)
            self.assertIn(("transaction", None, "player", "committed"), events)
            self.assertIn(("transaction", None, "site_user", "rolled_back"), events)
            self.assertIn(("error", "constraint", None, None), events)
            self.assertTrue(all("ms" in f for e, f in seen if e == "query"))
        dbm.Database.observer = lambda event, **fields: 1 / 0
        # The metrics' trouble is never the data's.
        self.assertEqual(self.lite.value("SELECT 1"), 1)


class Parameters(FreshDatabases):
    """DB-085: ? and :name as the code writes them (a name used twice), a literal % inside and outside quotes with
    parameters and without, a ? inside a literal no parameter."""

    def test_forms(self):
        for d in self.dbs:
            seed_players(d, 3)
            self.assertEqual(d.value("SELECT COUNT(*) FROM Member WHERE id = :x OR guid = :g OR id > :x", {"x": 2, "g": "1"}), 3)
            self.assertEqual(d.value("SELECT nickname FROM Member WHERE id = ? AND nickname LIKE 'player%'", (1,)), "player 1")
            self.assertEqual(d.value("SELECT COUNT(*) FROM Member WHERE nickname LIKE 'player%'"), 3)
            self.assertEqual(d.value("SELECT '?' FROM Member WHERE id = ?", (1,)), "?")
            self.assertEqual(d.value("SELECT ':x' FROM Member WHERE id = :i", {"i": 1}), ":x")
            self.assertEqual(d.value("SELECT 7 % 3 FROM Member WHERE id = ?", (1,)), 1)
            self.assertEqual(d.value("SELECT 7 % 3"), 1)
            with self.assertRaises(dbm.DbError):
                d.value("SELECT ? + ?", (1,))

    def test_a_float_against_whole_numbers(self):
        # A moment of time.time() against a column of whole seconds, as the admin pages and the worker compare them: a
        # number on every database (PostgreSQL took pg8000's text of it for the column's type, and refused 100.5).
        for d in self.dbs:
            for at in (100, 101):
                d.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                          "(1, 1, 3, 'A', 10, 1, ?)", (at,))
            self.assertEqual(d.value("SELECT COUNT(*) FROM PlayLog WHERE played_at < ?", (100.5,)), 1)
            self.assertEqual(d.value("SELECT COUNT(*) FROM PlayLog WHERE played_at >= :t", {"t": 100.5}), 1)
            self.assertEqual(d.value("SELECT COUNT(*) FROM PlayLog WHERE played_at > ? AND played_at <= ?", (99.5, 100.0)), 1)
            # A clean-up's DELETE by such a moment, as the worker's.
            d.execute("DELETE FROM PlayLog WHERE played_at < ?", (100.25,))
            self.assertEqual(d.changes(), 1)
            self.assertEqual(d.value("SELECT played_at FROM PlayLog"), 101)


class Counts(FreshDatabases):
    """DB-086, DB-087: changes() and insert_id() as SQLite counts them, and insert-if-absent of several rows."""

    def test_changes(self):
        for d in self.dbs:
            seed_players(d, 3)
            d.execute("UPDATE Member SET nickname = nickname WHERE id <= 2")
            self.assertEqual(d.changes(), 2, d.dialect)
            d.execute("UPDATE Member SET nickname = 'x' WHERE id = 99")
            self.assertEqual(d.changes(), 0)
            up = "INSERT INTO GameSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value"
            d.execute(up, ("a", "1"))
            self.assertEqual(d.changes(), 1)
            d.execute(up, ("a", "2"))
            self.assertEqual(d.changes(), 1, d.dialect)
            d.execute(up, ("a", "2"))
            self.assertEqual(d.changes(), 1, d.dialect)
            ignore = "INSERT OR IGNORE INTO LiveSetting (name, value) VALUES ('on', ?)"
            d.execute(ignore, ("1",))
            self.assertEqual(d.changes(), 1)
            before = d.insert_id()
            d.execute(ignore, ("2",))
            # Ignored: none changed, and the last id as it was (SQLite's last_insert_rowid() keeps it).
            self.assertEqual((d.changes(), d.insert_id()), (0, before))
            self.assertEqual(d.value("SELECT value FROM LiveSetting WHERE name = 'on'"), "1")
            rep = "INSERT OR REPLACE INTO WebhookState (name, value) VALUES ('state', ?)"
            d.execute(rep, ("x",))
            d.execute(rep, ("y",))
            self.assertEqual((d.changes(), d.value("SELECT value FROM WebhookState")), (1, "y"))
            d.execute("DELETE FROM Member WHERE id >= 2")
            self.assertEqual(d.changes(), 2)
            d.executemany("INSERT INTO PlayerUnlock (guid, product_id, at) VALUES (?, ?, ?)", [(1, 1, 1), (1, 2, 1), (1, 3, 1)])
            self.assertEqual(d.changes(), 3)

    def test_insert_ids(self):
        for d in self.dbs:
            d.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                      "(1, 1, 3, 'A', 10, 1, 100)")
            self.assertEqual(d.insert_id(), d.value("SELECT MAX(id) FROM PlayLog"))
            d.execute("INSERT INTO PlayLog (id, user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                      "(500, 1, 1, 3, 'A', 10, 1, 100)")
            self.assertEqual(d.insert_id(), 500)
            d.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                      "(1, 1, 3, 'A', 10, 1, 100)")
            # After explicit ids the next one is past them (PostgreSQL's identity is set past them by a load only, so
            # a plain insert after an explicit id is SQLite's and MySQL's matter: here only its being a new id).
            self.assertEqual(d.insert_id(), d.value("SELECT MAX(id) FROM PlayLog WHERE id <> 500") if d.dialect == "pgsql"
                             else 501)
            seed_players(d, 1)
            rowid = "rowid" if d.dialect == "sqlite" else d.q("rowid")
            self.assertEqual(d.insert_id(), d.value(f"SELECT MAX({rowid}) FROM Member"))

    def test_insert_if_absent_of_several_rows(self):
        for d in self.dbs:
            d.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
            d.execute("INSERT OR IGNORE INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 9, 9, 9), (5, 9, 9, 9)")
            self.assertEqual(d.changes(), 1)
            self.assertEqual([tuple(r) for r in d.rows("SELECT guid, mpoint FROM PlayerState ORDER BY guid")], [(1, 0), (5, 9)])
            d.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) SELECT guid + 10, 7, 7, 7 FROM PlayerState WHERE "
                      "guid > 0 ON CONFLICT (guid) DO NOTHING")
            self.assertEqual(d.changes(), 2)
            refused = "INSERT OR IGNORE INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (30, NULL, 1, 1), (31, 1, 1, 1)"
            if d.dialect == "sqlite":
                # SQLite's OR IGNORE skips a row that breaks NOT NULL too, and keeps the others.
                d.execute(refused)
                self.assertEqual([r[0] for r in d.rows("SELECT guid FROM PlayerState WHERE guid >= 30")], [31])
                continue
            # Elsewhere a row the database refuses is no duplicate: the statement fails, and none of its rows stays (the
            # code never counts on OR IGNORE skipping such a row).
            with self.assertRaises(dbm.DbError) as caught:
                d.execute(refused)
            self.assertEqual(caught.exception.kind, "constraint")
            self.assertEqual(d.value("SELECT COUNT(*) FROM PlayerState WHERE guid >= 30"), 0)

    def test_several_rows_and_other_shapes(self):
        # DB-117: what every database answers as SQLite: an INSERT of two rows names the last id; an upsert and an OR
        # REPLACE of two rows, one there, count two; a write after a comment, one ending in ";" and one after a WITH are
        # writes (counted, and on the network databases run under the global guard); a statement's own RETURNING gives
        # its rows to the caller.
        log = "INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
        answers = {}
        for d in self.dbs:
            got = []
            d.execute(log + "(5, 5, 5, 'A', 5, 0, 5), (6, 6, 6, 'A', 6, 0, 6)")
            got.append((d.changes(), d.insert_id() == d.value("SELECT MAX(id) FROM PlayLog")))
            d.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
            d.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 5, 5, 5), (2, 5, 5, 5) "
                      "ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint")
            got.append(d.changes())
            d.execute("INSERT INTO PlayerDevice (puid, kind, at) VALUES ('7', 'pc', 1)")
            d.execute("INSERT OR REPLACE INTO PlayerDevice (puid, kind, at) VALUES ('7', 'pc', 3), ('8', 'pc', 3)")
            got.append(d.changes())
            d.execute("/* a note */ " + log + "(3, 3, 3, 'A', 3, 0, 3)")
            got.append((d.changes(), d.insert_id() == d.value("SELECT MAX(id) FROM PlayLog")))
            d.execute(log + "(4, 4, 4, 'A', 4, 0, 4);")
            got.append((d.changes(), d.insert_id() == d.value("SELECT MAX(id) FROM PlayLog")))
            if d.dialect == "mariadb":
                # MariaDB has no WITH before an UPDATE (a statement the code cannot use): the plain one there.
                d.execute("UPDATE PlayerState SET exp = 1 WHERE mpoint < 9")
            else:
                d.execute("WITH low AS (SELECT guid FROM PlayerState WHERE mpoint < 9) UPDATE PlayerState SET exp = 1 "
                          "WHERE guid IN (SELECT guid FROM low)")
            got.append(d.changes())
            got.append([tuple(r) for r in d.rows("SELECT guid, mpoint, exp FROM PlayerState ORDER BY guid")])
            got.append([tuple(r) for r in d.rows("SELECT puid, at FROM PlayerDevice ORDER BY puid")])
            answers[d.dialect] = got
            if d.dialect == "pgsql":
                self.assertEqual([tuple(r) for r in d.rows(log + "(9, 9, 9, 'A', 9, 0, 9) RETURNING user_id")], [(9,)])
        self.assertEqual(answers["sqlite"], [(2, True), 2, 2, (1, True), (1, True), 2, [(1, 5, 1), (2, 5, 1)],
                                             [("7", 3), ("8", 3)]])
        for dialect, got in answers.items():
            self.assertEqual(got, answers["sqlite"], dialect)


class Transactions(FreshDatabases):
    """DB-088 to DB-092: write() commits its work or none of it, gives the work's value, the attempts loop is the same,
    a write inside one joins it; a deadlock is run again; guards keep their writers apart; a lone write waits for a
    restore; soft() loses its statement only."""

    def test_commit_and_rollback(self):
        for d in self.dbs:
            seed_players(d, 1)
            self.assertEqual(d.write("player:1", lambda tx: tx.execute("UPDATE Member SET nickname = 'a' WHERE id = 1").rowcount), 1)
            with self.assertRaises(ZeroDivisionError):
                d.write("player:1", lambda tx: (tx.execute("UPDATE Member SET nickname = 'b' WHERE id = 1"), 1 / 0))
            self.assertEqual(d.value("SELECT nickname FROM Member WHERE id = 1"), "a")
            self.assertFalse(d.in_transaction)
            for tx in d.attempts("player:1"):
                with tx:
                    tx.execute("UPDATE Member SET nickname = 'c' WHERE id = 1")
                    inner = tx.write("player:2", lambda t2: t2.execute("UPDATE Member SET code = 'z' WHERE id = 1").rowcount)
            self.assertEqual((inner, tuple(d.row("SELECT nickname, code FROM Member WHERE id = 1"))), (1, ("c", "z")))

    def test_a_deadlock_is_run_again(self):
        if self.net is None:
            self.skipTest("a deadlock needs a network database")
        self.net.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0), (2, 0, 0, 0)")
        a, b = self.connect(), self.connect()
        runs = {"a": 0, "b": 0}
        errors = []

        def side(d, name, first, second):
            def work(tx):
                runs[name] += 1
                tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = ?", (first,))
                time.sleep(0.3)
                tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = ?", (second,))
            try:
                d.write("dead-" + name, work)
            except Exception as e:  # Recorded: the test says what failed.
                errors.append(repr(e))

        threads = [threading.Thread(target=side, args=(a, "a", 1, 2)), threading.Thread(target=side, args=(b, "b", 2, 1))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertGreaterEqual(runs["a"] + runs["b"], 3, runs)
        self.assertEqual([tuple(r) for r in self.net.rows("SELECT guid, mpoint FROM PlayerState ORDER BY guid")], [(1, 2), (2, 2)])
        self.assertGreaterEqual(a.retries + b.retries, 1)

    def test_a_deadlock_the_work_lets_go_is_run_again_whole(self):
        # DB-115: code that catches a statement's error and writes on. MySQL rolled the whole transaction back at the
        # deadlock (what came after would run outside it); PostgreSQL aborted it: either way the work runs again, whole.
        if self.net is None:
            self.skipTest("a deadlock needs a network database")
        self.net.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0), (2, 0, 0, 0), "
                         "(10, 0, 0, 0), (11, 0, 0, 0), (12, 0, 0, 0)")
        a, b = self.connect(), self.connect()
        errors = []
        runs = []

        def plain(tx):
            # The larger of the two (InnoDB rolls back the smaller), and the later to wait (PostgreSQL's first waiter
            # finds the deadlock and loses it): the other one is the deadlock's loser on every server.
            tx.execute("UPDATE PlayerState SET exp = exp + 1 WHERE guid >= 10")
            tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1")
            time.sleep(0.6)
            tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 2")

        def swallowing(tx):
            runs.append(1)
            tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 2")
            time.sleep(0.2)
            try:
                tx.execute("UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1")
            except dbm.DbError:
                # Let go, as code that thinks a failed statement leaves the rest of its transaction as it was.
                pass
            tx.execute("INSERT INTO GameSetting (name, value) VALUES ('mark', '1') "
                       "ON CONFLICT (name) DO UPDATE SET value = value || '1'")

        def side(d, guard, work, pause):
            time.sleep(pause)
            try:
                d.write(guard, work)
            except Exception as e:  # Recorded: the test says what failed.
                errors.append(repr(e))

        threads = [threading.Thread(target=side, args=(a, "dead-a", plain, 0)),
                   threading.Thread(target=side, args=(b, "dead-b", swallowing, 0.1))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        # The swallowing work lost the deadlock and ran again; both rows raised by each work once, and its own row
        # written once: no half of it kept.
        self.assertGreaterEqual(len(runs), 2)
        self.assertEqual([tuple(r) for r in self.net.rows("SELECT guid, mpoint, exp FROM PlayerState ORDER BY guid")],
                         [(1, 2, 0), (2, 2, 0), (10, 0, 1), (11, 0, 1), (12, 0, 1)])
        self.assertEqual(self.net.value("SELECT value FROM GameSetting WHERE name = 'mark'"), "1")

    def test_guards_whatever_the_case_and_length(self):
        # DB-116: an account's guard is one lock whatever the case of its ASCII letters (site-user:Ann is site-user:ann,
        # as the PHP layer takes it), and a guard of a long name is taken too (its OdqLock row by its hash).
        if self.net is None:
            self.skipTest("the guards' own locks are the network databases'")
        self.assertEqual(dbm.guard_lock("site-user:Ann"), "site-user:ann")
        self.assertEqual(dbm.guard_lock("site-user:Änn"), "site-user:Änn")
        self.assertEqual(dbm.lock_row("x" * 191), "x" * 191)
        self.assertEqual(dbm.lock_row("x" * 192), "sha256:" + __import__("hashlib").sha256(b"x" * 192).hexdigest())
        # Bytes, not characters: 96 two-byte letters are 192 bytes.
        self.assertTrue(dbm.lock_row("é" * 96).startswith("sha256:"))
        holder, waiter = self.connect(), self.connect()
        held = threading.Event()

        def hold():
            def work(tx):
                held.set()
                time.sleep(1.2)
            holder.write("site-user:Ann", work)

        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(held.wait(10))
        started = time.monotonic()
        waiter.write("site-user:ann", lambda tx: tx.value("SELECT 1"))
        waited = time.monotonic() - started
        thread.join(30)
        self.assertGreater(waited, 0.7)
        self.assertEqual(waiter.write("site-user:" + "x" * 300, lambda tx: tx.value("SELECT 1")), 1)

    def test_a_guard_keeps_its_writers_apart(self):
        databases = [(self.lite, lambda: self.connect(self.lite.settings))]
        if self.net is not None:
            databases.append((self.net, self.connect))
        for d, other in databases:
            d.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
            handles = [other(), other()]

            def add(h):
                def work(tx):
                    # Read, wait, write: two writers that met would both write the same number.
                    n = tx.value("SELECT mpoint FROM PlayerState WHERE guid = 1")
                    time.sleep(0.2)
                    tx.execute("UPDATE PlayerState SET mpoint = ? WHERE guid = 1", (n + 1,))
                h.write("player:1", work)

            threads = [threading.Thread(target=add, args=(h,)) for h in handles]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
            self.assertEqual(d.value("SELECT mpoint FROM PlayerState WHERE guid = 1"), 2, d.dialect)

    def test_a_lone_write_waits_for_a_restore(self):
        if self.net is None:
            self.skipTest("the global guard is the network databases'")
        restorer, writer = self.connect(), self.connect()
        times = {}

        def restore():
            def work(tx):
                times["restore_in"] = time.monotonic()
                time.sleep(0.6)
                tx.execute("DELETE FROM PlayLog")
                times["restore_out"] = time.monotonic()
            restorer.write("restore", work)

        t = threading.Thread(target=restore)
        t.start()
        while "restore_in" not in times:
            time.sleep(0.01)
        writer.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                       "(1, 1, 1, 'A', 1, 0, 1)")
        times["written"] = time.monotonic()
        t.join(30)
        # The write waited for the restore's end, and its row is there after it (the restore deleted every row).
        self.assertGreaterEqual(times["written"], times["restore_out"])
        self.assertEqual(self.net.value("SELECT COUNT(*) FROM PlayLog"), 1)

    def test_soft(self):
        for d in self.dbs:
            def work(tx):
                lost = tx.soft("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, NULL, 0, 0)")
                tx.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (2, 5, 0, 0)")
                kept = tx.soft("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (3, 6, 0, 0)")
                return lost, kept
            self.assertEqual(d.write("player:1", work), (False, True), d.dialect)
            self.assertEqual([r[0] for r in d.rows("SELECT guid FROM PlayerState ORDER BY guid")], [2, 3], d.dialect)
            self.assertFalse(d.soft("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (4, NULL, 0, 0)"))


class ChangeNumber(FreshDatabases):
    """DB-093: the rankings' change number rises with every change of PlayLog, Play or Member: on SQLite by its triggers
    (one a row, as now); elsewhere once a transaction, on one of its sixteen rows, and not for other tables or for a
    statement that changed nothing."""

    def test_rises(self):
        for d in self.dbs:
            stamp = lambda: d.value("SELECT SUM(n) FROM BoardStamp")
            before = stamp()
            d.write("player:1", lambda tx: [tx.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, "
                                                       "isPerfectPlay, judgement) VALUES (?, 1, 1, 'A', 'N', 'N', 1)", (p,))
                                            for p in (1, 2, 3)])
            self.assertEqual(stamp() - before, 3 if d.dialect == "sqlite" else 1, d.dialect)
            before = stamp()
            d.execute("UPDATE PlayerState SET mpoint = 1")
            d.execute("UPDATE Play SET score = 2 WHERE pattern_id = 99")
            self.assertEqual(stamp(), before)
            d.execute("DELETE FROM Play WHERE pattern_id = 1")
            self.assertEqual(stamp() - before, 1)
            if d.dialect != "sqlite":
                self.assertEqual(d.value("SELECT COUNT(*) FROM BoardStamp"), 16)


class Limits(FreshDatabases):
    """DB-094: a write waits for another's lock as long as lock_timeout says, then runs again; a request's statement
    stops at statement_timeout, a tool's does not."""

    network = True

    def test_lock_wait(self):
        s = with_settings(backend_settings(), lock_timeout=1)
        self.net.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
        holder, waiter = self.connect(s), self.connect(s)
        held = threading.Event()

        def hold():
            def work(tx):
                tx.execute("UPDATE PlayerState SET mpoint = 1 WHERE guid = 1")
                held.set()
                time.sleep(2.2)
            holder.write("a", work)

        t = threading.Thread(target=hold)
        t.start()
        held.wait(10)
        started = time.monotonic()
        waiter.write("b", lambda tx: tx.execute("UPDATE PlayerState SET mpoint = mpoint + 10 WHERE guid = 1"))
        took = time.monotonic() - started
        t.join(30)
        self.assertGreaterEqual(waiter.retries, 1)
        self.assertGreater(took, 1.0)
        self.assertEqual(self.net.value("SELECT mpoint FROM PlayerState WHERE guid = 1"), 11)

    def test_statement_time_limit(self):
        s = with_settings(backend_settings(), statement_timeout=1)
        slow = {"pgsql": "SELECT pg_sleep(3)", "mariadb": "SELECT SLEEP(3)",
                "mysql": "SELECT COUNT(*) FROM information_schema.columns a, information_schema.columns b, "
                         "information_schema.columns c"}[self.net.dialect]
        timed = self.connect(s, timed=True)
        with self.assertRaises(dbm.DbError) as caught:
            timed.execute(slow)
        self.assertEqual(caught.exception.kind, "timeout")
        # A tool's connection (a move, a backup) has no such limit: a statement of 1.5 s ends by itself.
        tool = self.connect(s, timed=False)
        pause = "SELECT pg_sleep(1.5)" if self.net.dialect == "pgsql" else "SELECT SLEEP(1.5)"
        tool.execute(pause)


class Failures(unittest.TestCase):
    """DB-095, DB-096: a connection that cannot be made says why, for the pages' words; each TLS mode does what it
    says."""

    def connect(self, s, **kw):
        d = dbm.Database.connect(s, "test", timed=False, **kw)
        self.addCleanup(d.close)
        return d

    def why(self, s):
        with self.assertRaises(dbm.DbError) as caught:
            self.connect(s)
        return caught.exception.why

    def test_sqlite_file_not_there(self):
        s = st.DbSettings("sqlite", path="/nonexistent-folder/dmtq.db3")
        self.assertEqual(self.why(s), "no_database")

    def test_reasons(self):
        s = backend_or_skip()
        # A port nothing listens on.
        self.assertEqual(self.why(st.DbSettings(s.dialect, host=s.host, port=1, name=s.name, user=s.user,
                                                password=s.password)), "refused")
        self.assertEqual(self.why(st.DbSettings(s.dialect, host="no-such-host.invalid", port=s.port, name=s.name, user=s.user,
                                                password=s.password)), "name")
        # A wrong password: PostgreSQL says so; MySQL and MariaDB say 1045 alike for it and for an account that takes a
        # client certificate only, which over TLS (a server that offers it) cannot be told apart (DB-151).
        wrong = st.DbSettings(s.dialect, host=s.host, port=s.port, name=s.name, user=s.user, password=s.password + "-wrong")
        self.assertEqual(self.why(wrong), "login_cert" if s.dialect != "pgsql" and self.tls_offered(s) else "login")
        # MySQL and MariaDB answer an account with no right on a database (1044) whether it is there or not: either, in
        # the reason (DB-150); PostgreSQL says the database is not there.
        self.assertEqual(self.why(st.DbSettings(s.dialect, host=s.host, port=s.port, name="no_such_database", user=s.user,
                                                password=s.password)), "no_database" if s.dialect == "pgsql" else "no_access")
        far = st.DbSettings(s.dialect, host="10.255.255.1", port=s.port, name=s.name, user=s.user, password=s.password,
                            connect_timeout=1)
        started = time.monotonic()
        self.assertEqual(self.why(far), "timeout")
        self.assertLess(time.monotonic() - started, 5)
        # A database's name with a space reaches the server as that name.
        self.assertIn(self.why(st.DbSettings(s.dialect, host=s.host, port=s.port, name="no such db", user=s.user,
                                             password=s.password)), ("no_database", "no_access"))
        if s.dialect == "pgsql":
            # A schema the search path cannot reach: refused, never public in its place.
            self.assertEqual(self.why(with_settings(s, schema="odq_not_there")), "no_schema")

    def test_a_listener_that_says_nothing(self):
        # DB-118: a connect stops at its time limit at a listener that takes the connection and says nothing (a
        # service of another kind there, a firewall that holds it): the sign-in's wait is the connect's too.
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        self.addCleanup(listener.close)
        held = []
        stop = threading.Event()

        def take():
            listener.settimeout(0.2)
            while not stop.is_set():
                try:
                    held.append(listener.accept()[0])
                except OSError:
                    continue

        thread = threading.Thread(target=take, daemon=True)
        thread.start()
        self.addCleanup(lambda: [c.close() for c in held])
        self.addCleanup(stop.set)
        port = listener.getsockname()[1]
        for dialect in ("mysql", "pgsql"):
            try:
                __import__("pymysql" if dialect == "mysql" else "pg8000")
            except ImportError:
                continue
            s = st.DbSettings(dialect, host="127.0.0.1", port=port, name="opendmtq", user="opendmtq", password="x",
                              connect_timeout=2, tls="off")
            started = time.monotonic()
            with self.assertRaises(dbm.DbError) as caught:
                self.connect(s)
            took = time.monotonic() - started
            self.assertEqual((caught.exception.kind, caught.exception.why), ("connect", "timeout"), dialect)
            self.assertLess(took, 5, dialect)

    def tls_offered(self, s):
        """Whether the server encrypts a connection that prefers it."""
        d = self.connect(with_settings(s, tls="prefer"))
        if d.dialect == "pgsql":
            return bool(d.value("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"))
        row = d._raw("SHOW SESSION STATUS LIKE 'Ssl_cipher'").fetchone()
        return bool(row and row[1])

    def test_tls_modes(self):
        s = backend_or_skip()
        offered = self.tls_offered(s)
        self.assertEqual(self.connect(with_settings(s, tls="off")).value("SELECT 1"), 1)
        if offered:
            self.assertEqual(self.connect(with_settings(s, tls="on")).value("SELECT 1"), 1)
            # The servers' own certificates name no host: checked, they are refused.
            self.assertEqual(self.why(with_settings(s, tls="verify")), "certificate")
        else:
            self.assertEqual(self.why(with_settings(s, tls="on")), "no_tls")
            self.assertEqual(self.why(with_settings(s, tls="verify")), "no_tls")


class RefusedSignIn(unittest.TestCase):
    """DB-150, DB-151: MySQL's and MariaDB's refusals that say less than what happened, told apart as far as the server
    lets anyone: 1044 is a database that is not there or one the account may not use (no_access); 1045 is a wrong
    password, an account that takes encrypted connections only, or one that takes a client certificate only. The driver's
    errors are the ones MariaDB 12.3 and MySQL 8.4 gave (their words, the address made up)."""

    DENIED = "Access denied for user 'opendmtq'@'192.168.1.30' (using password: YES)"

    def setUp(self):
        try:
            import pymysql
        except ImportError:
            self.skipTest("PyMySQL is not installed (the tools image has it)")
        self.pymysql = pymysql
        # What each connection the layer makes did: its options, in order.
        self.made = []

    def fake(self, first, offers_tls, again=None):
        """The driver stood in for: the layer's connection fails with first (an error or None), its server offering TLS
        or not; a second connection (the layer's try over TLS) fails with again or is made."""
        test = self
        flags = (self.pymysql.constants.CLIENT.SSL if offers_tls else 0) | self.pymysql.constants.CLIENT.PROTOCOL_41

        class Connection:
            def __init__(self, defer_connect=False, **options):
                # The layer's own look at the driver (pymysql_prefers) names no server: not a connection.
                if options:
                    test.made.append(options)
                self.server_capabilities = 0

            def connect(self):
                # The greeting read first (what the server offers), then the sign-in refused.
                self.server_capabilities = flags
                if first is not None:
                    raise first

        def connect(**options):
            test.made.append(options)
            if again is not None:
                raise again
            return mock.Mock()

        return mock.patch.multiple(self.pymysql.connections, Connection=Connection), \
            mock.patch.object(self.pymysql, "connect", connect)

    def why(self, first, offers_tls, again=None, **settings):
        one, two = self.fake(first, offers_tls, again)
        s = st.DbSettings("mariadb", host="192.168.1.20", port=3306, name="opendmtq", user="opendmtq", password="pw",
                          **settings)
        with one, two, self.assertRaises(dbm.DbError) as caught:
            dbm.Database.connect(s, "test", timed=False)
        self.assertEqual(caught.exception.kind, "connect")
        return caught.exception.why

    def denied(self, code=1045, words=None):
        return self.pymysql.err.OperationalError(code, words or self.DENIED)

    def test_a_database_not_there_or_not_the_accounts(self):
        # DB-150: 1044, which MariaDB and MySQL say for a database that is not there too (before: "may not make tables").
        refused = self.denied(1044, "Access denied for user 'opendmtq'@'%' to database 'opendmtq_none'")
        self.assertEqual(self.why(refused, offers_tls=True), "no_access")

    def test_encrypted_connections_only(self):
        # DB-151: encryption off, an account that takes encrypted connections only (REQUIRE SSL): the same sign-in over
        # TLS is taken, so that is why (before: "the user or the password is not right").
        self.assertEqual(self.why(self.denied(), offers_tls=True, tls="off"), "tls_needed")
        # Tried once more over TLS, the certificate not checked, the same account and password.
        self.assertEqual(len(self.made), 2)
        self.assertNotIn("ssl_disabled", self.made[1])
        self.assertIn("ssl", self.made[1])
        self.assertEqual((self.made[1]["user"], self.made[1]["password"]), ("opendmtq", "pw"))

    def test_a_client_certificate_or_the_password(self):
        # Refused over TLS too (REQUIRE X509 with no certificate given, or a wrong password): the server says the same
        # for both, and so do the words (before: the password alone).
        self.assertEqual(self.why(self.denied(), offers_tls=True, again=self.denied(), tls="off"), "login_cert")
        self.made.clear()
        # Over TLS already (prefer on a server that offers it): no second try.
        self.assertEqual(self.why(self.denied(), offers_tls=True, tls="prefer"), "login_cert")
        self.assertEqual(len(self.made), 1)

    def test_a_server_without_tls_or_a_certificate_given(self):
        # A server that offers no TLS has no account that takes a certificate: the password.
        self.assertEqual(self.why(self.denied(), offers_tls=False), "login")
        self.assertEqual(self.why(self.denied(), offers_tls=False, tls="off"), "login")
        self.assertEqual(len(self.made), 2)


class Pooled(FreshDatabases):
    """DB-097: at most size connections out; one given back with its transaction open is rolled back; the next waits and
    gives up after its time; SQLite's file opened for each request."""

    def test_network_pool(self):
        if self.net is None:
            self.skipTest("the pool keeps network connections only")
        pool = dbm.Pool(backend_settings(), "test", size=2, schema=self.schema)
        self.addCleanup(pool.close)
        a, b = pool.get(), pool.get()
        with self.assertRaises(dbm.DbError) as caught:
            pool.get(timeout=0.2)
        self.assertEqual(caught.exception.kind, "busy")
        a._begin("player:1")
        a.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
        pool.put(a)
        c = pool.get(timeout=1)
        self.assertIs(c, a)
        self.assertFalse(c.in_transaction)
        self.assertEqual(c.value("SELECT COUNT(*) FROM PlayerState"), 0)
        pool.put(b)
        pool.put(c)
        with pool.connection() as d:
            self.assertEqual(d.value("SELECT 1"), 1)

    def test_a_connection_the_server_ended_is_not_handed_out(self):
        """DB-100: a pooled connection the server ended (its restart, its idle limit) is asked before it is handed out
        again and a new one opened in its place; one whose statement failed for the connection's sake is not kept."""
        if self.net is None:
            self.skipTest("the pool keeps network connections only")
        pool = dbm.Pool(backend_settings(), "test", size=2, schema=self.schema)
        self.addCleanup(pool.close)
        a = pool.get()
        session = a.value("SELECT pg_backend_pid()" if a.dialect == "pgsql" else "SELECT CONNECTION_ID()")
        pool.put(a)
        # The server ends that session, as a restart would (the number written in: pg_terminate_backend takes an
        # integer, and a parameter would come as a bigint).
        if self.net.dialect == "pgsql":
            self.net.value(f"SELECT pg_terminate_backend({int(session)})")
        else:
            self.net._raw(f"KILL {int(session)}")
        time.sleep(0.3)
        # Idle long enough to be asked first.
        a.used_at -= dbm.IDLE_CHECK + 1
        b = pool.get()
        self.assertEqual(b.value("SELECT 1"), 1)
        self.assertNotEqual(b.value("SELECT pg_backend_pid()" if b.dialect == "pgsql" else "SELECT CONNECTION_ID()"), session)
        session_of = lambda d: d.value("SELECT pg_backend_pid()" if d.dialect == "pgsql" else "SELECT CONNECTION_ID()")

        def end(session):
            # The server ends a session, as its restart would.
            if self.net.dialect == "pgsql":
                self.net.value(f"SELECT pg_terminate_backend({int(session)})")
            else:
                self.net._raw(f"KILL {int(session)}")
            time.sleep(0.3)

        # A read on a connection ended mid-request: a new connection, once, and the read again.
        first = session_of(b)
        end(first)
        self.assertEqual(b.value("SELECT 1"), 1)
        self.assertNotEqual(session_of(b), first)
        # A write whose connection was gone before it began: nothing of it ran, so it runs on a new connection.
        second = session_of(b)
        end(second)
        b.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)")
        self.assertNotEqual(session_of(b), second)
        self.assertEqual(self.net.value("SELECT COUNT(*) FROM PlayerState"), 1)
        # Gone in the middle of a transaction, before its COMMIT: the server rolled back what it had, so the work runs
        # again on a new connection, whole, and its rows are there once.
        runs = []
        for tx in b.attempts("player:1"):
            with tx:
                runs.append(session_of(tx))
                tx.execute("UPDATE PlayerState SET mpoint = mpoint + 5 WHERE guid = 1")
                if len(runs) == 1:
                    end(runs[0])
                tx.execute("UPDATE PlayerState SET qpoint = qpoint + 5 WHERE guid = 1")
        self.assertEqual(len(runs), 2)
        self.assertNotEqual(runs[0], runs[1])
        self.assertEqual(tuple(self.net.row("SELECT mpoint, qpoint FROM PlayerState WHERE guid = 1")), (5, 5))
        self.assertFalse(b.broken)
        # Lost at its COMMIT, whether the database kept the work is unknown: it never runs again, its error goes up,
        # and put() drops the connection.
        runs = []
        with self.assertRaises(dbm.DbError) as caught:
            for tx in b.attempts("player:1"):
                with tx:
                    runs.append(1)
                    tx.execute("UPDATE PlayerState SET exp = exp + 1 WHERE guid = 1")
                    session, real = session_of(tx), b.raw.commit

                    def commit_after_the_end():
                        end(session)
                        real()

                    b.raw.commit = commit_after_the_end
        self.assertEqual((len(runs), caught.exception.kind, caught.exception.at_commit), (1, "gone", True))
        self.assertTrue(b.broken)
        pool.put(b)
        self.assertIsNone(b.raw)

    def test_sqlite_pool(self):
        pool = dbm.Pool(self.lite.settings, "test", schema=self.schema)
        a = pool.get()
        b = pool.get()
        self.assertIsNot(a, b)
        pool.put(a)
        self.assertIsNone(a.raw)
        pool.put(b)


class Session(FreshDatabases):
    """DB-098: text compared as SQLite compares it (byte for byte, no padding; the case-free names case-free and unique so),
    a backslash a backslash, every selected column grouped or aggregated on the network databases."""

    def test_text(self):
        for d in self.dbs:
            self.assertEqual(d.value("SELECT ? = ?", ("a", "A")), 0)
            self.assertEqual(d.value("SELECT ? = ?", ("a", "a ")), 0)
            self.assertEqual(d.value("SELECT length('a\\b')"), 3)
            d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Ann', 'x', 0, 1)")
            self.assertEqual(d.value("SELECT name FROM SiteUser WHERE name = ?", ("ann",)), "Ann")
            with self.assertRaises(dbm.DbError) as caught:
                d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('ANN', 'y', 0, 1)")
            self.assertEqual(caught.exception.kind, "constraint", d.dialect)
            d.execute("INSERT INTO GameSetting (name, value) VALUES ('a', '1'), ('a ', '2'), ('A', '3')")
            self.assertEqual(d.value("SELECT COUNT(*) FROM GameSetting WHERE name = 'a'"), 1)
            # Sorted and compared byte by byte too, as SQLite does (PostgreSQL's database collation, en_US in the
            # official images, would put a before B).
            d.execute("INSERT INTO GameSetting (name, value) VALUES ('B', '4'), ('b', '5')")
            self.assertEqual([r[0] for r in d.rows("SELECT name FROM GameSetting ORDER BY name")],
                             ["A", "B", "a", "a ", "b"], d.dialect)
            self.assertEqual(d.value("SELECT COUNT(*) FROM GameSetting WHERE name < 'a'"), 2, d.dialect)

    def test_bare_columns_refused_on_network_databases(self):
        if self.net is None:
            self.skipTest("SQLite takes a bare column")
        with self.assertRaises(dbm.DbError):
            self.net.rows("SELECT user_id, score FROM PlayLog GROUP BY user_id")


class LocalTimes(FreshDatabases):
    """DB-099: a time's local day, weekday and hour read as SQLite's 'localtime' reads them, the session in this process's
    zone."""

    network = True

    def test_local_times(self):
        if not hasattr(time, "tzset"):
            # Windows' Python takes its zone from the system alone: the zones below cannot be tried in one run there.
            self.skipTest("time.tzset() is Unix's")
        old = os.environ.get("TZ")
        try:
            for zone in ("Asia/Seoul", "America/New_York", "UTC"):
                os.environ["TZ"] = zone
                time.tzset()
                lite = self.connect(self.lite.settings)
                net = self.connect()
                for d in (lite, net):
                    d.execute("DELETE FROM PlayLog")
                    d.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) "
                                  "VALUES (1, 1, 1, 'A', 1, 0, ?)",
                                  [(t,) for t in (1700000000, 1710054000, 1710057600, 1730613600, 1735689599, 1735689600)])
                got = []
                for d in (lite, net):
                    got.append([tuple(r) for r in d.rows(
                        f"SELECT {d.local_day('played_at')}, {d.local_weekday('played_at')}, {d.local_hour('played_at')} "
                        "FROM PlayLog ORDER BY played_at")])
                self.assertEqual(got[1], got[0], zone)
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()


class Results(FreshDatabases):
    """DB-101: the forms the rewriter makes give SQLite's results: ties and NULLs in an order, NULL-safe equality, the
    integer cast of junk text, max()/min() with NULL, a case-free order, upserts and replaces."""

    network = True

    def same(self, text, params=()):
        """The statement's rows on SQLite and on the network database, equal."""
        want = [tuple(r) for r in self.lite.rows(text, params)]
        got = [tuple(r) for r in self.net.rows(text, params)]
        self.assertEqual(got, want, text)
        return want

    def test_results(self):
        for d in self.dbs:
            for i, (nick, guid, udid) in enumerate([("a", "7", "p"), ("b", "12ab", None), ("c", "  3", "q"), (None, "-4", "q"),
                                                    ("e", "x", "opendmtq-check")]):
                d.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)", (i, nick, guid, guid, udid))
            for p, u, score in [(1, 1, 5), (1, 2, 5), (1, 3, None), (2, 1, 9), (2, 2, None), (3, 3, 1)]:
                d.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) "
                          "VALUES (?, ?, ?, 'A', 'N', 'N', 1)", (p, u, score))
            for name in ("bob", "a_b", "Ann", "a-b", "ZED", "amy"):
                d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES (?, 'x', 0, 1)", (name,))
        self.same("SELECT pattern_id, user_id, score FROM Play ORDER BY score DESC, user_id")
        self.same("SELECT pattern_id, user_id, score FROM Play ORDER BY score, user_id DESC")
        self.same("SELECT id FROM Member WHERE udid IS NOT ? ORDER BY id", ("opendmtq-check",))
        self.same("SELECT id FROM Member WHERE udid IS ? ORDER BY id", ("q",))
        self.same("SELECT id, CAST(guid AS INTEGER) FROM Member ORDER BY id")
        # A NULL score gives NULL, as SQLite's scalar max() and min() give it.
        self.same("SELECT max(score, 3), min(score, 3) FROM Play ORDER BY pattern_id, user_id")
        self.same("SELECT name FROM SiteUser ORDER BY name COLLATE NOCASE")
        self.same("SELECT COUNT(*), SUM(score), MAX(score) FROM Play")
        self.same("SELECT ifnull(nickname, '-') FROM Member ORDER BY id")
        self.same("SELECT user_id, COUNT(*) AS n FROM Play WHERE score IS NOT NULL GROUP BY user_id ORDER BY n DESC, user_id")


if __name__ == "__main__":
    unittest.main()
