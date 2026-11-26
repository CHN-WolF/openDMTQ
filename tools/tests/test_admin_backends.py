"""The admin pages and their API on MySQL, MariaDB and PostgreSQL answer as on SQLite (ADM-410, API-300): the same
made-up server's data in a SQLite database and in the run's network database (OPENDMTQ_TEST_DATABASE_URL, as
tests/data/run.sh and CI's db job set it), the same script of requests on both (every read route of the API; every change
the pages and the API make, in the same order: accounts, tokens, the notice, maintenance, the game's settings and a
player's state, a ban, broadcasts, the recordings' limits, webhooks and their loop, backups, a restore, a player's reset
and deletion; every read again after them), and every answer compared once what differs by nature (the moment it is
now, ids and secrets made at random, a backup's time in its name and its bytes) is set aside. The pages draw from the
same functions; a few are asked on both and their words compared. Skipped without a network database.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import json
import os
import re
import time
import unittest
from unittest import mock

from tests.test_admin import HAVE_FLASK, Install
from tests.test_data_common import backend_settings, empty_tables, make_schema

if HAVE_FLASK:
    from opendmtq_tools import admin
    from opendmtq_tools.data import db as dbm

V1 = "/opendmtq/api/v1"
# The made-up server: players 7 (Sena, two phones), 8 (Yuna), 9 (no name yet) and the server's check account; their
# bests and plays as the game saves them, two of them with the keyboard; their devices; a catalog's equipment; a song
# list of two songs and three charts.
T0 = 1_790_000_000
MEMBERS = [(7, "Sena", "7", "acc-7", "phone-a"), (8, "Yuna", "8", "acc-8", "phone-b"), (9, "", "9", "acc-9", "phone-c"),
           (10, "check", "10", "acc-10", "opendmtq-check"), (11, "Sena", "7", "acc-7", "phone-d")]
PLAYS = [(11, 7, 900000, "S", "Y", "N", 950, 1), (12, 7, 800000, "A", "N", "N", 900, 0), (11, 8, 700000, "B", "N", "N", 850, 0),
         (21, 8, 700000, "B", "N", "N", 800, 0), (21, 9, 650000, "C", "N", "N", 700, 1)]
LOG = [(7, 11, 900000, "S", 950, 1, T0 + 10, 1), (7, 12, 800000, "A", 900, 1, T0 + 20, 0), (8, 11, 700000, "B", 850, 1, T0 + 30, 0),
       (8, 21, 700000, "B", 800, 1, T0 + 40, 0), (9, 21, 650000, "C", 700, 1, T0 + 50, 1), (8, 11, 600000, "C", 800, 0, T0 + 60, 0)]
SONGS = [{"song_id": 1, "name": "paperplanes", "full_name": "Paper Planes", "artist_name": "Ann", "genre": "Pop",
          "song_patterns": [{"pattern_id": 11, "line": 3, "signature": 1, "difficulty": 3},
                            {"pattern_id": 12, "line": 5, "signature": 2, "difficulty": 7}]},
         {"song_id": 2, "name": "neonrain", "full_name": "Neon Rain", "artist_name": "Bo", "genre": "Rock",
          "song_patterns": [{"pattern_id": 21, "line": 4, "signature": 3, "difficulty": 9}]}]
CATALOG = {"items": [100001], "products": {}, "gear": {"C": [[100001, "Yellowish"], [100002, "Blue"]]},
           "names": {"en": {"100001": "Yellowish"}}}

# Every read route of the API this script asks (each with what it takes in its address).
READS = ["/status/activity", "/players", "/players/7", "/players/8/game", "/players/download", "/bans", "/game",
         "/accounts", "/tokens", "/notice", "/maintenance", "/webhooks", "/broadcasts", "/recordings",
         "/recordings/limits", "/backups/auto", "/logs/plays", "/logs/plays?player=7", "/logs/plays/download",
         "/logs/changes", "/songs", "/site/home", "/site/songs", "/site/songs/1", "/site/charts/11/ranking",
         "/site/rankings", "/site/rankings?sort=s_count", "/site/rankings?sort=perfect", "/site/rankings/month",
         "/site/players/7", "/site/players/7/records", "/site/plays/recent", "/site/plays/recent?records=1",
         "/site/live"]
# The pages asked on both, whose words are compared.
PAGES = ["/opendmtq/admin/players", "/opendmtq/admin/players/7", "/opendmtq/admin/accounts",
         "/opendmtq/admin/logs?tab=plays", "/opendmtq/admin/logs?tab=changes", "/opendmtq/admin/recordings"]

# What differs between two servers by nature: a moment of the run (within a week of now: a ban's end, the next daily
# backup; the made-up server's own times are two months before), what is made at random (a token, a password, a job's or
# a token's id, a one-time link), a backup's time in its name and its size in bytes, the disk's free bytes.
NOW_WINDOW = 8 * 86400
VOLATILE = ("instance", "uptime", "health", "machine", "size", "password", "free")


def normal(value, now):
    """value with what differs by nature set aside."""
    if isinstance(value, dict):
        return {k: ("…" if k in VOLATILE else normal(v, now)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normal(v, now) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)) and now - NOW_WINDOW <= value <= now + NOW_WINDOW:
        return "NOW"
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, str):
        value = re.sub(r"odq_[0-9a-f]{12}_[A-Za-z0-9_-]{43}", "TOKEN", value)
        # A token as the pages show it (its id, then dots), and a password made at random in the message to send.
        value = re.sub(r"odq_[0-9a-f]{12}_", "odq_ID_", value)
        value = re.sub(r"(Password|비밀번호): [A-Za-z0-9]{10}\b", r"\1: PW", value)
        value = re.sub(r"\d+(\.\d+)? (GB|MB|TB|KB) free", "SIZE free", value)
        value = re.sub(r"\b[0-9a-f]{12}\b", "ID", value)
        value = re.sub(r"\d{8}-\d{6}(-\d+)?", "STAMP", value)
        value = re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?", "WHEN", value)
        value = re.sub(r"once=[A-Za-z0-9_-]+", "once=ONCE", value)
        value = re.sub(r"\b1[78]\d{8}\b", lambda m: "NOW" if abs(int(m.group(0)) - now) <= NOW_WINDOW else m.group(0), value)
    return value


def page_words(html, now):
    """A page's words, its markup and its form tokens out, times set aside: what the owner reads."""
    html = re.sub(r'name="csrf" value="[^"]*"', "", html)
    html = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\b(\d+ (s|min|h|d|mo)|just now|now)\b", "AGO", text)
    return normal(" ".join(text.split()), now)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class BackendsTest(unittest.TestCase):
    """The same script on a SQLite server and on a server of the run's network database: every answer alike."""

    @classmethod
    def setUpClass(cls):
        cls.net = backend_settings()
        if cls.net is None:
            raise unittest.SkipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        cls.schema = admin.core.schema()
        handle = dbm.connect(cls.net, "test", timed=False, schema=cls.schema)
        try:
            # The tables as the migrations leave them, once a run; emptied for each server.
            make_schema(handle, cls.schema)
        finally:
            handle.close()

    def run_script(self, network):
        """The whole script on one server: [(what was asked, its answer)]."""
        out = []
        with Install(database=not network) as inst:
            env = {"DATABASE_URL": self.net.url, "DATABASE_PASSWORD": self.net.password or ""} if network else {"DATABASE_URL": ""}
            with mock.patch.dict(os.environ, env), mock.patch.object(admin.songs, "CONTENT", inst.path("content")):
                if network:
                    handle = dbm.connect(self.net, "test", timed=False, schema=self.schema)
                    try:
                        empty_tables(handle, self.schema)
                    finally:
                        handle.close()
                # Nothing of the other server stays in this process's memory.
                admin.jobs._jobs.clear()
                admin.auth._sessions.clear()
                admin.core._kept_key = False
                self.seed(inst)
                self.script(inst, out)
        return out

    def seed(self, inst):
        """The made-up server's files and rows, through the data layer as the game would leave them."""
        os.makedirs(inst.path("content"), exist_ok=True)
        inst.write("content/songs.json", json.dumps(SONGS))
        inst.write("custom/catalog.json", json.dumps(CATALOG))
        with admin.core.db() as con:
            con.executemany("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)", MEMBERS)
            con.executemany("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", PLAYS)
            con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", LOG)
            con.executemany("INSERT INTO PlayerDevice (puid, kind, at) VALUES (?, ?, ?)",
                            [("acc-7", "android", T0), ("acc-8", "pc", T0 + 1)])
            con.execute("INSERT INTO MemberNumber (last) VALUES (11)")
        with admin.app.test_request_context():
            _, inst.token = admin.tokens.make("tests", "write", ("admin", True, None))
        inst.sign_in()

    def ask(self, inst, method, path, out, **kw):
        """One API request with the owner's token: its answer kept in out, and given back."""
        r = inst.client.open(V1 + path, method=method, headers={"Authorization": f"Bearer {inst.token}"}, **kw)
        try:
            body = r.get_json()
        except Exception:  # noqa: BLE001 - a file, not JSON
            body = None
        answer = (r.status_code, body if body is not None else r.get_data(as_text=True))
        out.append((f"{method} {path}", answer))
        return answer[1]

    def follow(self, inst, job_id, out):
        """A job followed to its end (its answer kept)."""
        for _ in range(600):
            job = inst.client.get(V1 + f"/jobs/{job_id}", headers={"Authorization": f"Bearer {inst.token}"}).get_json()["job"]
            if job["state"] != "running":
                out.append(("job", job))
                return job
            time.sleep(0.1)
        raise AssertionError(f"job {job_id} did not end")

    def script(self, inst, out):
        """The requests, in order."""
        for path in READS:
            self.ask(inst, "GET", path, out)
        for path in PAGES:
            out.append((f"page {path}", inst.client.get(path).get_data(as_text=True)))
        # Accounts.
        self.ask(inst, "POST", "/accounts", out, json={"name": "helper", "password": "hunter22222", "admin": True})
        self.ask(inst, "POST", "/accounts", out, json={"name": "friend", "note": "a friend", "player": 8})
        for action in ("password", "disable", "enable", "make-admin", "make-player"):
            self.ask(inst, "POST", f"/accounts/friend/{action}", out)
        self.ask(inst, "POST", "/accounts/friend/link", out, json={"player": 7})
        self.ask(inst, "GET", "/accounts", out)
        # Tokens.
        made = self.ask(inst, "POST", "/tokens", out, json={"name": "script", "scope": "read"})
        self.ask(inst, "DELETE", f"/tokens/{made['token']['id']}", out)
        # The notice and maintenance.
        self.ask(inst, "PUT", "/notice", out, json={"text": "Open late tonight."})
        self.ask(inst, "GET", "/notice", out)
        self.ask(inst, "DELETE", "/notice", out)
        self.ask(inst, "PUT", "/maintenance", out, json={"message": "Back at nine."})
        self.ask(inst, "GET", "/maintenance", out)
        self.ask(inst, "DELETE", "/maintenance", out)
        # The game's settings and a player's state.
        self.ask(inst, "PUT", "/game", out, json={"unlimited": False, "start_mpoint": 1000, "start_level": 5})
        self.ask(inst, "POST", "/players/7/game/currency", out, json={"currency": "max", "how": "add", "amount": 500})
        self.ask(inst, "POST", "/players/7/game/level", out, json={"level": 10})
        self.ask(inst, "POST", "/players/7/game/items/100002", out)
        self.ask(inst, "DELETE", "/players/7/game/items/100002", out)
        self.ask(inst, "POST", "/players/7/game/unlimited", out)
        self.ask(inst, "DELETE", "/players/7/game/unlimited", out)
        self.ask(inst, "POST", "/players/8/ban", out, json={"reason": "Made-up scores", "days": 3})
        self.ask(inst, "GET", "/bans", out)
        self.ask(inst, "DELETE", "/players/8/ban", out)
        self.ask(inst, "POST", "/players/9/rename", out, json={"name": "Nine"})
        # Broadcasts and the recordings' limits.
        self.ask(inst, "PUT", "/broadcasts", out, json={"on": True, "quality": "sharp", "new_players": True})
        self.ask(inst, "POST", "/players/7/live", out)
        self.ask(inst, "DELETE", "/players/7/live", out)
        self.ask(inst, "PUT", "/recordings/limits", out, json={"cap_gb": 5, "days": 7})
        # Webhooks, and the loop's look at what happened.
        # A documentation address (TEST-NET-1): the loop only queues here, nothing is sent.
        hook = self.ask(inst, "POST", "/webhooks", out, json={"url": "https://192.0.2.10/hooks/made-up-1234", "language": "en"})
        admin.webhooks.detect()
        with admin.core.db() as con:
            con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                        "VALUES (8, 12, 990000, 'S', 999, 1, ?, 0)", (int(time.time()),))
            con.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
                        "VALUES (12, 8, 990000, 'S', 'Y', 'N', 999, 0)")
        admin.webhooks.detect()
        with admin.core.db() as con:
            out.append(("queued", [tuple(r) for r in con.rows("SELECT kind, event, state FROM WebhookMessage ORDER BY id")]))
        # And sent, the chat standing in: claimed, sent, settled, as the loop's sending does it.
        took = {"ok": True, "status": 204, "code": None, "retry_after": None}
        with mock.patch.object(admin.webhooks, "post", lambda url, body, timeout=None: took):
            out.append(("sent", admin.webhooks.deliver()))
        with admin.core.db() as con:
            out.append(("after sending", [tuple(r) for r in con.rows("SELECT kind, state, tries FROM WebhookMessage ORDER BY id")]))
        self.ask(inst, "PUT", f"/webhooks/{hook['webhook']['id']}", out, json={"language": "ko"})
        self.ask(inst, "GET", "/webhooks", out)
        self.ask(inst, "DELETE", f"/webhooks/{hook['webhook']['id']}", out)
        # Backups: one by hand, a player's reset and their deletion (each with its own), the first one restored.
        self.ask(inst, "PUT", "/backups/auto", out, json={"on": False})
        first = self.ask(inst, "POST", "/backups", out)
        name = first["backup"]["name"] if "backup" in first else None
        if name is None:
            self.follow(inst, first["job"]["id"], out)
            name = sorted(n for n in os.listdir(inst.path("backups")) if n.endswith("-admin.tar.gz"))[-1]
        self.ask(inst, "POST", "/players/9/reset", out)
        self.ask(inst, "DELETE", "/players/9", out)
        for path in ("/players", "/site/rankings"):
            self.ask(inst, "GET", path, out)
        job = self.ask(inst, "POST", f"/backups/{name}/restore", out)
        self.follow(inst, job["job"]["id"], out)
        # Everything again, after the restore.
        for path in READS:
            self.ask(inst, "GET", path, out)
        self.ask(inst, "POST", "/site/link", out, json={"next": "/opendmtq/player.php?id=7"})

    def test_the_same_script_answers_alike(self):
        now = time.time()
        lite = self.run_script(False)
        net = self.run_script(True)
        # The same requests in the same order (an id made at random in an address set aside).
        self.assertEqual([normal(w, now) for w, _ in lite], [normal(w, now) for w, _ in net])
        for (what, a), (_, b) in zip(lite, net):
            with self.subTest(what=what, dialect=self.net.dialect):
                if what.startswith("page "):
                    self.assertEqual(page_words(a, now), page_words(b, now))
                else:
                    self.assertEqual(normal(a, now), normal(b, now))
