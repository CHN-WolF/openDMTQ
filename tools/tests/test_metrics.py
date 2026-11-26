"""Tests for the figures of the Python parts (opendmtq_tools.metrics), MON-040 to MON-052: the registry both languages
read, the text both write alike (tests/metrics/render.json), the hooks, the data layer's observer, the gauges of the
database (on a SQLite file with the schema's own columns), the cache, the backups and the disk, who may read them
(tests/metrics/access.json, the PHP side's table), the internal key's signature, one scrape's answer, and no person's
name, id or address in any label."""

import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools import metrics

# The fixtures both languages' tests run.
TESTS = os.path.join(os.path.dirname(metrics.schema_folder()), "..", "tests", "metrics")
with open(os.path.join(metrics.schema_folder(), "schema.json"), encoding="utf-8") as _f:
    SCHEMA = {t["name"]: t for t in json.load(_f)["tables"]}


def fixture(name):
    """A fixture of tests/metrics (beside server/, as the repository and CI's container have it), or None."""
    for folder in (TESTS, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "tests", "metrics")):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return None


# The tables the gauges read, with the schema's own column names (checked against schema.json below), as SQLite has them.
TABLES = {
    "Member": "id INTEGER, nickname NVARCHAR(255), guid VARCHAR(255), puid VARCHAR(255), udid TEXT, code TEXT",
    "SignIn": "access TEXT PRIMARY KEY, puid TEXT NOT NULL, at INTEGER NOT NULL, key TEXT, guid INTEGER, play_token TEXT",
    "LiveSwitch": "guid INTEGER PRIMARY KEY, live INTEGER NOT NULL DEFAULT 0, playing INTEGER NOT NULL DEFAULT 0, "
                  "play_at INTEGER, stream_at INTEGER",
    "WebhookMessage": "id INTEGER PRIMARY KEY, hook INTEGER NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL, "
                      "event TEXT NOT NULL, made_at INTEGER NOT NULL, next_at REAL NOT NULL, state TEXT NOT NULL",
    "Job": "id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, started INTEGER NOT NULL",
    "ServerState": "name TEXT PRIMARY KEY, value TEXT NOT NULL, changed_at INTEGER NOT NULL",
    "ServerKey": "name TEXT PRIMARY KEY, secret TEXT NOT NULL, made_at INTEGER NOT NULL",
    "OdqSchema": "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at INTEGER NOT NULL",
}


class SqliteDb:
    """The data layer's handle as the gauges use it (value, rows, execute, size, schema_version, dialect), on a SQLite
    file: the Python layer's Database offers the same calls."""

    dialect = "sqlite"

    def __init__(self, path):
        self.path = path
        self.con = sqlite3.connect(path)

    def value(self, sql, params=(), default=None):
        row = self.con.execute(sql, params).fetchone()
        return row[0] if row else default

    def rows(self, sql, params=()):
        return self.con.execute(sql, params).fetchall()

    def execute(self, sql, params=()):
        cur = self.con.execute(sql, params)
        self.con.commit()
        return cur

    def size(self):
        return os.path.getsize(self.path)

    def schema_version(self):
        return self.value("SELECT MAX(version) FROM OdqSchema")


class Base(unittest.TestCase):
    def setUp(self):
        metrics.reset()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def database(self):
        """A SQLite file with the gauges' tables, and a callable that gives its handle."""
        db = SqliteDb(os.path.join(self.d, "dmtq.db3"))
        for name, columns in TABLES.items():
            db.execute(f"CREATE TABLE {name} ({columns})")
        return db


class RegistryTest(Base):
    """MON-040, MON-050: the registry, and labels only from its lists."""

    def test_the_tables_columns_are_the_schemas(self):
        """The test's tables use the schema's own column names (a renamed column fails here, not in a server)."""
        for name, columns in TABLES.items():
            known = {c["name"] for c in SCHEMA[name]["columns"]}
            for col in columns.split(", "):
                self.assertIn(col.split()[0], known, f"{name}.{col}")

    def test_every_figure_with_its_type(self):
        r = metrics.registry()
        self.assertEqual(len(r["metrics"]), 43)
        self.assertEqual(r["byName"]["opendmtq_http_request_duration_seconds"]["type"], "histogram")
        self.assertEqual(r["buckets"]["request"], [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10])

    def test_a_value_outside_its_list_is_never_counted(self):
        """MON-050: a person's name, a device id, an address, a token: not a value of any list, so never counted."""
        for values in (("Kim", "ok"), ("platform", "203.0.113.7"), ("site", "odq_aaaaaaaaaaaa_x")):
            self.assertFalse(metrics.add("opendmtq_signins_total", values))
        self.assertFalse(metrics.add("opendmtq_http_requests_total", ("admin", "api", "GET", "2000")))
        self.assertFalse(metrics.add("opendmtq_no_such_figure", ()))
        text = metrics.render()
        for word in ("Kim", "203.0.113.7", "odq_aaaa", "2000"):
            self.assertNotIn(word, text)


class RenderTest(Base):
    """MON-041, MON-051: the text both languages write alike."""

    def test_the_shared_fixture(self):
        fx = fixture("render.json")
        if fx is None:
            self.skipTest("needs tests/metrics/render.json")
        r = metrics.registry()
        for name, values, n in fx["counters"]:
            metrics._counters[(name, tuple(values))] = n
        for name, values, counts, us in fx["histograms"]:
            metrics._histograms[(name, tuple(values))] = [list(counts), us]
        gauges = {}
        for name, values, v in fx["gauges"]:
            gauges.setdefault(name, []).append((tuple(values), v))
        text = metrics.render(gauges)
        self.assertEqual([line for line in text.splitlines() if line and not line.startswith("#")], fx["expect"])
        types = [line for line in text.splitlines() if line.startswith("# TYPE ")]
        self.assertEqual(types, [f"# TYPE {m['name']} {m['type']}" for m in r["metrics"]])
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("# HELP ")), len(r["metrics"]))
        open_text = metrics.render(gauges, open_metrics=True)
        self.assertIn("# TYPE opendmtq_http_requests counter\n", open_text)
        self.assertTrue(open_text.endswith("# EOF\n"))
        for n, want in fx["numbers"]:
            self.assertEqual(metrics.number(n), want, n)


class HooksTest(Base):
    """MON-042, MON-043: the hooks and the data layer's observer."""

    def test_requests_and_routes(self):
        self.assertEqual([metrics.route_of(p) for p in ("/opendmtq/api/v1/status", "/opendmtq/admin/players", "/admin",
                                                         "/opendmtq/admin/health", "/opendmtq/admin/ready",
                                                         "/opendmtq/admin/metrics", "/metrics", "/opendmtq/sso/start")],
                         ["api", "admin_page", "admin_page", "health", "ready", "metrics", "metrics", "sso"])
        metrics.http_request("api", "GET", 200, 0.003, 512)
        metrics.http_request("api", "BREW", 418, 0.2)
        self.assertEqual(metrics._counters[("opendmtq_http_requests_total", ("admin", "api", "GET", "200"))], 1)
        self.assertEqual(metrics._counters[("opendmtq_http_requests_total", ("admin", "api", "other", "418"))], 1)
        self.assertEqual(metrics._counters[("opendmtq_http_response_bytes_total", ("admin", "api"))], 512)
        counts, total = metrics._histograms[("opendmtq_http_request_duration_seconds", ("admin", "api"))]
        self.assertEqual((counts[0], counts[5], sum(counts)), (1, 1, 2))
        # Kept in whole microseconds: ten of a thousandth of a second sum to exactly a hundredth, as PHP's do.
        self.assertEqual(total, 203000)
        for _ in range(10):
            metrics.http_request("metrics", "GET", 200, 0.001)
        self.assertIn('opendmtq_http_request_duration_seconds_sum{part="admin",route="metrics"} 0.01\n', metrics.render())

    def test_the_part_names_the_worker(self):
        self.addCleanup(metrics.set_part, "admin")
        metrics.set_part("worker")
        metrics.webhook_send("discord", "sent")
        metrics.backup_done("made")
        metrics.build_done("built", 95.0, ended_at=1700000000)
        metrics.lease_held("worker", True)
        metrics.error("database")
        text = metrics.render()
        for line in ('opendmtq_webhook_sends_total{kind="discord",outcome="sent"} 1', 'opendmtq_backups_total{outcome="made"} 1',
                     'opendmtq_builds_total{outcome="built"} 1', "opendmtq_build_last_success_timestamp_seconds 1700000000",
                     'opendmtq_lease_held{name="worker"} 1', 'opendmtq_errors_total{part="worker",kind="database"} 1',
                     'opendmtq_build_duration_seconds_bucket{le="120.0"} 1', "opendmtq_build_duration_seconds_sum 95.0"):
            self.assertIn(line + "\n", text)
        metrics.lease_held("worker", False)
        self.assertIn('opendmtq_lease_held{name="worker"} 0\n', metrics.render())

    def test_the_data_layers_events(self):
        for event, fields in (("query", {"kind": "read", "ms": 0.4}), ("query", {"kind": "write", "ms": 7.0}),
                              ("connect", {"ms": 12.0}), ("transaction", {"guard": "player", "outcome": "committed"}),
                              ("transaction", {"guard": "unknown-one", "outcome": "retried"}),
                              ("retry", {"why": "deadlock"}), ("error", {"kind": "lock_wait", "reason": ""}),
                              ("error", {"kind": "connect", "reason": "refused"})):
            metrics._db_event(event, dialect="sqlite", role="admin", **fields)
        c = metrics._counters
        self.assertEqual(c[("opendmtq_db_queries_total", ("admin", "read"))], 1)
        self.assertEqual(c[("opendmtq_db_queries_total", ("admin", "write"))], 1)
        self.assertEqual(c[("opendmtq_db_transactions_total", ("admin", "player", "committed"))], 1)
        self.assertEqual(c[("opendmtq_db_transactions_total", ("admin", "other", "retried"))], 1)
        self.assertEqual(c[("opendmtq_db_retries_total", ("admin", "deadlock"))], 1)
        self.assertEqual(c[("opendmtq_db_errors_total", ("admin", "other"))], 1)
        self.assertEqual(c[("opendmtq_db_errors_total", ("admin", "connect"))], 1)
        self.assertEqual(sum(metrics._histograms[("opendmtq_db_connect_duration_seconds", ("admin",))][0]), 1)


class GaugesTest(Base):
    """MON-044, MON-048, MON-049: the database's, the cache's, the backups' and the disk's gauges."""

    def test_the_databases(self):
        db = self.database()
        now = 1700000000
        # Three players with an account (one of them on two phones), the check account aside.
        for row in ((1, "A", "1", "p1", "phone-1"), (2, "B", "2", "p2", "phone-2"), (3, "A", "1", "p1b", "phone-3"),
                    (4, "C", "4", "p4", "phone-4"), (5, "check", "5", "p5", metrics.CHECK_UDID)):
            db.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)", row)
        # Signed in within the hour: 1 and 2 (and the check account); 4 a day ago.
        for access, guid, at in (("a1", 1, now - 60), ("a2", 2, now - 3000), ("a5", 5, now - 10), ("a4", 4, now - 86400)):
            db.execute("INSERT INTO SignIn (access, puid, at, guid) VALUES (?, 'p', ?, ?)", (access, at, guid))
        # In a song: 1 now; 2 started an hour ago (no song lasts that long); on air: 1 uploaded 5 s ago.
        db.execute("INSERT INTO LiveSwitch (guid, playing, play_at, stream_at) VALUES (1, 1, ?, ?)", (now - 30, now - 5))
        db.execute("INSERT INTO LiveSwitch (guid, playing, play_at, stream_at) VALUES (2, 1, ?, ?)", (now - 3600, now - 600))
        for i, state in enumerate(("waiting", "waiting", "failed", "sent")):
            db.execute("INSERT INTO WebhookMessage (id, hook, key, kind, event, made_at, next_at, state) "
                       "VALUES (?, 1, ?, 'discord', 'e', 1, 1, ?)", (i + 1, f"k{i}", state))
        db.execute("INSERT INTO Job (id, kind, state, started) VALUES ('j1', 'backup', 'running', 1)")
        db.execute("INSERT INTO Job (id, kind, state, started) VALUES ('j2', 'import', 'done', 1)")
        db.execute("INSERT INTO OdqSchema (version, name, applied_at) VALUES (1, '0.12.0', 1)")
        g = metrics.collect(lambda: db, now=now, folders={})
        one = {name: dict(series) for name, series in g.items()}
        self.assertEqual(one["opendmtq_db_up"][()], 1)
        self.assertEqual(one["opendmtq_players"][()], 3)
        self.assertEqual(one["opendmtq_players_signed_in"][()], 2)
        self.assertEqual(one["opendmtq_players_in_song"][()], 1)
        self.assertEqual(one["opendmtq_broadcasts_on_air"][()], 1)
        self.assertEqual(one["opendmtq_webhook_messages"], {("waiting",): 2, ("sending",): 0, ("failed",): 1})
        self.assertEqual(one["opendmtq_jobs_running"][("backup",)], 1)
        self.assertEqual(one["opendmtq_jobs_running"][("import",)], 0)
        self.assertEqual(one["opendmtq_db_schema_version"][()], 1)
        self.assertGreater(one["opendmtq_db_size_bytes"][()], 0)
        version, part, database, php, python = next(iter(one["opendmtq_build_info"]))
        self.assertEqual((part, database, php), ("admin", "sqlite", ""))
        # The text of it, every series valid.
        text = metrics.render(g)
        self.assertIn('opendmtq_webhook_messages{state="failed"} 1\n', text)

    def test_a_database_that_does_not_answer(self):
        def broken():
            raise OSError("no database")
        g = metrics.collect(broken, folders={})
        self.assertEqual(dict(g["opendmtq_db_up"]), {(): 0})
        self.assertNotIn("opendmtq_players", g)

    def test_the_caches(self):
        class Fake:
            def __init__(self, info):
                self._info = info

            def on(self):
                return True

            def info(self):
                return self._info

        g = metrics.collect(cache=Fake({"memory": 1024, "keys": 7, "server": "valkey", "version": "8.1.12"}), folders={})
        self.assertEqual((dict(g["opendmtq_cache_up"]), dict(g["opendmtq_cache_memory_bytes"]), dict(g["opendmtq_cache_keys"])),
                         ({(): 1}, {(): 1024}, {(): 7}))
        g = metrics.collect(cache=Fake(None), folders={})
        self.assertEqual(dict(g["opendmtq_cache_up"]), {(): 0})
        self.assertNotIn("opendmtq_cache_memory_bytes", g)

    def test_backups_and_free_space(self):
        backups = os.path.join(self.d, "backups")
        os.makedirs(backups)
        for name, size, at in (("opendmtq-server-backup-20261101-030000-auto.tar.gz", 100, 1000),
                               ("opendmtq-server-backup-20261102-030000-auto.tar.gz", 200, 2000),
                               ("opendmtq-server-backup-20261103-120000-admin.tar.gz", 300, 1500),
                               ("notes.txt", 5, 9000)):
            path = os.path.join(backups, name)
            with open(path, "wb") as f:
                f.write(b"x" * size)
            os.utime(path, (at, at))
        with mock.patch.dict(os.environ, {"OPENDMTQ_BACKUPS": backups}):
            g = metrics.collect(folders={"backups": backups}, sizes={"database": 4096, "songs": 10})
        self.assertEqual(dict(g["opendmtq_backup_last_timestamp_seconds"]), {("auto",): 2000, ("hand",): 1500})
        self.assertEqual(dict(g["opendmtq_backup_last_size_bytes"]), {("auto",): 200, ("hand",): 300})
        self.assertGreater(dict(g["opendmtq_data_free_bytes"])[("backups",)], 0)
        self.assertEqual(dict(g["opendmtq_data_size_bytes"]), {("database",): 4096, ("songs",): 10})


class AccessTest(Base):
    """MON-045, MON-046, MON-047, MON-052: who may read, the internal key and its signature, one scrape's answer."""

    def test_the_shared_table(self):
        acc = fixture("access.json")
        if acc is None:
            self.skipTest("needs tests/metrics/access.json")
        for n, c in enumerate(acc["cases"]):
            headers = dict(c.get("headers", {}))
            if "token" in c:
                headers["Authorization"] = "Bearer odq_" + ("a" * 12 if c["token"] == "good" else "b" * 12) + "_" + "x" * 43
            with self.subTest(n=n, about=c["about"]):
                ok, status, _ = metrics.allowed(c["from"], c["addr"], headers, lambda t: t.startswith("odq_aaaaaaaaaaaa_"))
                self.assertEqual([ok, status], c["expect"])

    def test_the_signature(self):
        header = "1700000000:587c0efd41d477c74e4760beabadee0a56d3a3674ed90d1143f5b378266a3713"
        self.assertTrue(metrics.signed(header, "made-up-internal-key", now=1700000030))
        self.assertFalse(metrics.signed(header, "made-up-internal-key", now=1700000100))
        self.assertFalse(metrics.signed(header, "another-key", now=1700000000))
        self.assertFalse(metrics.signed("1700000000:zz", "made-up-internal-key", now=1700000000))
        self.assertFalse(metrics.signed("", "made-up-internal-key"))

    def test_the_internal_key(self):
        db = self.database()
        k1 = metrics.internal_key(lambda: db)
        self.assertRegex(k1, r"\A[0-9a-f]{64}\Z")
        self.assertEqual(metrics.internal_key(lambda: db), k1)

    def test_one_scrape(self):
        db = self.database()
        key = metrics.internal_key(lambda: db)
        with mock.patch.dict(os.environ, {"METRICS": "", "METRICS_FROM": ""}):
            status, headers, body = metrics.answer("192.168.1.10", {}, database=lambda: db)
            self.assertEqual((status, dict(headers)["Content-Type"]), (200, "text/plain; version=0.0.4; charset=utf-8"))
            self.assertIn("opendmtq_db_up 1\n", body)
            # From the internet: refused; with the internal signature: the one-PC scrape reads them.
            self.assertEqual(metrics.answer("203.0.113.7", {}, database=lambda: db)[0], 403)
            t = int(time.time())
            import hashlib
            import hmac
            sig = hmac.new(key.encode(), f"metrics:{t}".encode(), hashlib.sha256).hexdigest()
            self.assertEqual(metrics.answer("203.0.113.7", {"X-OpenDMTQ-Internal": f"{t}:{sig}"}, database=lambda: db)[0], 200)
            # Never through the admin pages' address (the server's proxy sets X-Real-IP on every visit it passes on).
            self.assertEqual(metrics.answer("192.168.1.10", {"X-Real-IP": "192.168.1.11"}, database=lambda: db)[0], 404)
            # The pages' METRICS_FROM (ServerState), then the environment's.
            db.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('METRICS_FROM', ?, 1)", (json.dumps("token"),))
            status, headers, _ = metrics.answer("127.0.0.1", {}, database=lambda: db)
            self.assertEqual((status, dict(headers).get("WWW-Authenticate")), (401, 'Bearer realm="OpenDMTQ figures"'))
            status, _, _ = metrics.answer("127.0.0.1", {"Authorization": "Bearer odq_" + "c" * 12 + "_" + "y" * 43},
                                          database=lambda: db, check_token=lambda t: True)
            self.assertEqual(status, 200)
            open_status, open_headers, open_body = metrics.answer(
                "127.0.0.1", {"Accept": "application/openmetrics-text; version=1.0.0", "Authorization": "Bearer x"},
                database=lambda: db, check_token=lambda t: True)
            self.assertEqual(dict(open_headers)["Content-Type"], "application/openmetrics-text; version=1.0.0; charset=utf-8")
            self.assertTrue(open_body.endswith("# EOF\n"))
        with mock.patch.dict(os.environ, {"METRICS": "off"}):
            self.assertEqual(metrics.answer("127.0.0.1", {}, database=lambda: db)[0], 404)


class LooksTest(Base):
    """MON-053: the Cache group's hits of the last hour, from another part's figures fetched signed and this process's."""

    def test_the_hour(self):
        looks = metrics.Looks()
        self.assertEqual(looks.last_hour(now=1000), (None, 0))
        # Every minute: 30 looks, 24 of them hits; then a restart of the server (the totals start again), then two hours.
        t, hits, misses = 0, 0, 0
        for minute in range(30):
            hits, misses = hits + 24, misses + 6
            t = 60 * minute
            looks.note(hits, misses, now=t)
        self.assertEqual(looks.last_hour(now=t), (80.0, 29 * 30))
        looks.note(10, 0, now=t + 60)
        self.assertEqual(looks.last_hour(now=t + 60), (round(100 * (29 * 24 + 10) / (29 * 30 + 10), 1), 29 * 30 + 10))
        looks.note(10, 0, now=t + 60 + 2 * 3600)
        self.assertEqual(looks.last_hour(now=t + 60 + 2 * 3600), (None, 0))

    def test_the_looks_in_a_text_and_a_signed_fetch(self):
        text = ('# TYPE opendmtq_cache_requests_total counter\n'
                'opendmtq_cache_requests_total{part="game",op="get",outcome="hit"} 40\n'
                'opendmtq_cache_requests_total{part="site",op="get",outcome="hit"} 2\n'
                'opendmtq_cache_requests_total{part="game",op="get",outcome="miss"} 8\n'
                'opendmtq_cache_requests_total{part="game",op="set",outcome="ok"} 8\n')
        self.assertEqual(metrics.cache_looks(text), (42.0, 8.0))
        import http.server
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                ok = metrics.signed(self.headers.get("X-OpenDMTQ-Internal", ""), "made-up-internal-key")
                seen["signed"] = ok
                body = text.encode() if ok else b"no"
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/opendmtq/metrics"
        self.assertEqual(metrics.fetch(url, "made-up-internal-key"), text)
        self.assertTrue(seen["signed"])
        self.assertIsNone(metrics.fetch(url, "another-key"))
        self.assertIsNone(metrics.fetch("http://127.0.0.1:1/opendmtq/metrics", "made-up-internal-key", timeout=0.5))


if __name__ == "__main__":
    unittest.main()
