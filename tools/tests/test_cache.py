"""Tests for the cache of the Python parts (opendmtq_tools.data.cache): CACHE_URL's examples as both languages parse
them (CACHE-002), no cache and an address that refuses (CACHE-005, CACHE-023, CACHE-033, CACHE-036), and, when
tests/cache/run.sh names its stores (OPENDMTQ_TEST_CACHE), every operation on every store as the limited ACL user, its
TLS cases, the Cache group's test, the keys and scripts the PHP layer shares (CACHE-028 to CACHE-035), and the phases of a
store going away and coming back (AwayPhase, CACHE-031)."""

import json
import os
import re
import tempfile
import time
import unittest
from unittest import mock

from opendmtq_tools import metrics
from opendmtq_tools.data import cache as cache_module
from opendmtq_tools.data.cache import Cache, CacheSettingsError, parse, parse_env

# The settings' table both languages run (server/schema/settings.json's cache_examples).
with open(os.path.join(metrics.schema_folder(), "settings.json"), encoding="utf-8") as _f:
    SETTINGS = json.load(_f)

# The run's stores (tests/cache/run.sh's list), none outside a run; the test authority's folder.
try:
    with open(os.environ.get("OPENDMTQ_TEST_CACHE", ""), encoding="utf-8") as _f:
        STORES = json.load(_f)
except (OSError, ValueError):
    STORES = []
TLS = os.environ.get("OPENDMTQ_TEST_TLS", "/out").rstrip("/")
# The four stores of the versions the server works with (not the special ones).
MAIN = [s for s in STORES if s["name"] not in ("mtls", "expired")]

try:
    import redis
except ImportError:
    redis = None


def store(name):
    """One store of the run by its name, or None."""
    return next((s for s in STORES if s["name"] == name), None)


def cache_on(s, extra="", db_id="feedc0de", url=None, **env):
    """A cache on store s as the limited ACL user (odq) in database 2, prefix odqt:, a made-up database id."""
    env.setdefault("CACHE_PASSWORD", "odq-cache-test")
    url = url or f"redis://odq@{s['ip']}:{s['port']}/2?prefix=odqt:{extra}"
    return Cache(parse_env(dict(env, CACHE_URL=url)), db_id=db_id)


def admin(s, db=2):
    """The store's administrator on the plain port, for looking at what the cache wrote."""
    return redis.Redis(host=s["ip"], port=s["port"], db=db, username="admin", password="odq-cache-admin",
                       socket_connect_timeout=2, socket_timeout=5)


class ExamplesTest(unittest.TestCase):
    """CACHE-002: every example of the table parses to what it says, or fails with the reason it names, as in PHP."""

    def test_every_example(self):
        d = tempfile.mkdtemp()
        for n, ex in enumerate(SETTINGS["cache_examples"]):
            env = dict(ex["env"])
            for kind in ("password_file", "key_password_file"):
                if kind in ex:
                    path = os.path.join(d, f"{kind}-{n}")
                    with open(path, "w", encoding="utf-8", newline="") as f:
                        f.write(ex[kind])
                    env = {k: v.replace("{" + kind + "}", path) for k, v in env.items()}
            with self.subTest(n=n, about=ex["about"]):
                if "error" in ex:
                    with self.assertRaises(CacheSettingsError) as caught:
                        parse_env(env)
                    self.assertEqual(caught.exception.why, ex["error"])
                else:
                    got = parse_env(env).described()
                    self.assertEqual({k: got[k] for k in ex["expect"]}, ex["expect"])

    def test_shown_never_holds_a_password(self):
        """CACHE-003: the shown address, the settings' repr and a refusal's words leave every password out."""
        s = parse("rediss://odq:made-up-secret@192.168.1.30:6380/1?cert=/c.pem&key=/c.key", key_password="made-up-key")
        for text in (s.shown(), repr(s)):
            self.assertNotIn("made-up-secret", text)
            self.assertNotIn("made-up-key", text)
        self.assertEqual(s.shown(), "rediss://odq@192.168.1.30:6380/1")
        with self.assertRaises(CacheSettingsError) as caught:
            parse("redis://odq:made-up-secret@192.168.1.30:99999")
        self.assertNotIn("made-up-secret", str(caught.exception))

    def test_names_are_the_registry_and_the_php_layers(self):
        """CACHE-004: the names read are the registry's settings, and the PHP layer's own list."""
        keys = {row["key"] for row in SETTINGS["settings"]}
        self.assertTrue(set(cache_module.NAMES) <= keys)
        php_file = os.path.join(os.path.dirname(metrics.schema_folder()), "game", "src", "data", "cache.php")
        php = ""
        if os.path.isfile(php_file):
            with open(php_file, encoding="utf-8") as f:
                php = f.read()
        if php:
            listed = re.search(r"public const NAMES = \[([^\]]*)\]", php).group(1)
            self.assertEqual(tuple(re.findall(r"'([A-Z_]+)'", listed)), cache_module.NAMES)


class NoCacheTest(unittest.TestCase):
    """CACHE-005, CACHE-023, CACHE-033, CACHE-036: no store, an address that refuses, a CACHE_URL of nothing usable."""

    def setUp(self):
        metrics.reset()

    def test_no_cache_costs_nothing(self):
        """CACHE-005: none: every call a miss or a no, the value made by the caller's function, nothing counted."""
        c = Cache(parse_env({}))
        self.assertEqual(c.state(), "none")
        self.assertFalse(c.on() or c.usable())
        self.assertIsNone(c.get("x"))
        self.assertFalse(c.set("x", "y", 10))
        self.assertIsNone(c.incr("try:admin:x", 600))
        self.assertIsNone(c.lease("worker", "me", 1000))
        self.assertEqual(c.remembered("admin:figure", lambda: {"n": 1}, 60), {"n": 1})
        self.assertIsNone(c.info())
        self.assertIsNone(c.empty())
        # The family's help and type are there, as every family's; no series of it.
        self.assertNotIn("opendmtq_cache_requests_total{", metrics.render())
        self.assertFalse([k for k in metrics._counters if k[0] == "opendmtq_cache_requests_total"])

    @unittest.skipIf(redis is None, "needs redis-py")
    def test_a_refused_address_is_left_alone(self):
        """CACHE-023, CACHE-033: a refused port is a miss at once (no retries, both limits set); the next calls make no
        attempt for 10 seconds; then it is tried again."""
        c = Cache(parse("redis://127.0.0.1:1/0?prefix=odqt:"), db_id="feedc0de")
        started = time.perf_counter()
        self.assertIsNone(c.get("x"))
        self.assertLess(time.perf_counter() - started, 0.5)
        self.assertEqual(c.why(), "refused")
        self.assertEqual(c.state(), "down")
        started = time.perf_counter()
        for i in range(1000):
            self.assertIsNone(c.get(f"x{i}"))
        self.assertLess(time.perf_counter() - started, 0.1)
        # Counted every time (a miss to the caller, an error to the metrics), logged once.
        errors = metrics._counters.get(("opendmtq_cache_requests_total", ("admin", "get", "error")), 0)
        self.assertGreaterEqual(errors, 1001)
        self.assertEqual(metrics._counters.get(("opendmtq_errors_total", ("admin", "cache"))), 1)
        # Once the time is over, the next call tries again (and fails again here).
        with mock.patch.object(cache_module.time, "monotonic", return_value=time.monotonic() + cache_module.AWAY_SECONDS + 1):
            self.assertTrue(c.usable())

    def test_connections_take_both_limits_and_no_retries(self):
        """CACHE-033: redis-py is always given its two time limits and no retries (8.x retries ten times by default)."""
        if redis is None:
            self.skipTest("needs redis-py")
        kw = cache_module.connection_kwargs(parse("redis://192.168.1.30?connect_timeout=0.2&timeout=0.3"))
        self.assertEqual((kw["socket_connect_timeout"], kw["socket_timeout"]), (0.2, 0.3))
        self.assertEqual(kw["retry"]._retries, 0)
        self.assertNotIn("retry_on_error", kw)

    def test_a_cache_url_of_nothing_usable_is_set_and_down(self):
        """CACHE-036: set and down with its reason; every call a miss."""
        with mock.patch.dict(os.environ, {"CACHE_URL": "memcached://192.168.1.30:11211"}):
            with mock.patch.object(Cache, "_main", None):
                c = Cache.main()
                self.assertEqual((c.on(), c.state(), c.why()), (True, "down", "url_scheme"))
                self.assertEqual((c.get("x"), c.set("x", "y", 5), c.incr("x", 5)), (None, False, None))


@unittest.skipUnless(MAIN and redis is not None, "needs the stores of tests/cache/run.sh and redis-py")
class StoreTest(unittest.TestCase):
    """CACHE-028 to CACHE-035 on every store, with this Python's redis-py."""

    def setUp(self):
        metrics.reset()

    def test_operations(self):
        """CACHE-028: values, counters, leases, info and emptying, under <prefix><db_id>: in the URL's database."""
        for s in MAIN:
            with self.subTest(store=s["name"], version=s["version"], redis_py=redis.__version__):
                a = admin(s)
                a.flushdb()
                c = cache_on(s)
                self.assertEqual(c.state(), "ok")
                self.assertTrue(c.set("k1", "v1", 60))
                self.assertEqual(c.get("k1"), "v1")
                self.assertIsNone(c.get("nothing"))
                self.assertEqual(a.get("odqt:feedc0de:k1"), b"v1")
                self.assertTrue(0 < a.ttl("odqt:feedc0de:k1") <= 60)
                self.assertTrue(c.delete("k1"))
                self.assertIsNone(c.get("k1"))
                self.assertEqual([c.incr("try:admin:a", 600) for _ in range(3)], [1, 2, 3])
                self.assertTrue(590 < a.ttl("odqt:feedc0de:try:admin:a") <= 600)
                # Leases: taken, refused, renewed, not given back by another, given back, ending by themselves.
                self.assertIs(c.lease("build", "holder-a", 30000), True)
                self.assertIs(c.lease("build", "holder-b", 30000), False)
                self.assertIs(c.lease("build", "holder-a", 30000), True)
                self.assertIs(c.release("build", "holder-b"), False)
                self.assertIs(c.release("build", "holder-a"), True)
                self.assertIs(c.lease("build", "holder-b", 200), True)
                time.sleep(0.35)
                self.assertIs(c.lease("build", "holder-c", 30000), True)
                # The dashboard's figures: made once, kept as JSON.
                made = []
                for _ in range(3):
                    value = c.remembered("admin:dashboard:7:123", lambda: made.append(1) or {"players": 5}, 60)
                self.assertEqual((value, len(made)), ({"players": 5}, 1))
                info = c.info()
                self.assertEqual((info["server"], info["version"]), (s["server"], s["version"]))
                self.assertEqual(info["keys"], len(a.keys("odqt:*")))
                a.set("opendmtq:feedc0de:theirs", "x")
                self.assertEqual(c.empty(), info["keys"])
                self.assertEqual(a.keys("odqt:*"), [])
                self.assertEqual(a.get("opendmtq:feedc0de:theirs"), b"x")
                a.flushdb()
                c.close()

    def test_the_acl_users_limits(self):
        """CACHE-029: a key outside the user's prefixes refused as permission, the store not left alone; a user without
        a password; a wrong password (login, down)."""
        for s in MAIN:
            with self.subTest(store=s["name"], redis_py=redis.__version__):
                outside = cache_on(s, url=f"redis://odq@{s['ip']}/2?prefix=elsewhere:")
                self.assertFalse(outside.set("k", "v", 10))
                self.assertEqual(outside.why(), "permission")
                self.assertTrue(outside.usable())
                nopass = Cache(parse(f"redis://odqnopass@{s['ip']}/2?prefix=odqt:"), db_id="feedc0de")
                self.assertTrue(nopass.set("nopass", "yes", 10))
                self.assertEqual(nopass.get("nopass"), "yes")
                wrong = Cache(parse(f"redis://odq:not-it@{s['ip']}/2?prefix=odqt:"), db_id="feedc0de")
                self.assertIsNone(wrong.get("x"))
                self.assertEqual((wrong.why(), wrong.state()), ("login", "down"))
                for c in (outside, nopass, wrong):
                    c.close()

    def test_tls(self):
        """CACHE-030: verify against the owner's authority by address and by name, on; a wrong authority, a wrong name
        and an ended certificate refused as certificate; a client certificate where the store asks for one."""
        for s in MAIN:
            with self.subTest(store=s["name"], redis_py=redis.__version__):
                base = f"rediss://odq@{{host}}:{s['tls_port']}/2?prefix=odqt:"
                for host in (s["ip"], s["host"]):
                    c = cache_on(s, url=base.format(host=host) + f"&ca={TLS}/ca.pem")
                    self.assertTrue(c.set("tls", "yes", 30), c.why())
                    c.close()
                c = cache_on(s, url=base.format(host=s["ip"]) + "&tls=on")
                self.assertTrue(c.set("tls", "yes", 30), c.why())
                bad = cache_on(s, url=base.format(host=s["ip"]) + f"&ca={TLS}/other-ca.pem")
                self.assertFalse(bad.set("tls", "yes", 30))
                self.assertEqual(bad.why(), "certificate")
                for x in (c, bad):
                    x.close()
        v = store("valkey81")
        if v and v.get("alias"):
            c = cache_on(v, url=f"rediss://odq@{v['alias']}:{v['tls_port']}/2?prefix=odqt:&ca={TLS}/ca.pem")
            self.assertFalse(c.set("tls", "yes", 30))
            self.assertEqual(c.why(), "certificate")
        e = store("expired")
        if e:
            c = cache_on(e, url=f"rediss://odq@{e['ip']}:{e['tls_port']}/2?prefix=odqt:&ca={TLS}/ca.pem")
            self.assertFalse(c.set("tls", "yes", 30))
            self.assertEqual(c.why(), "certificate")
        m = store("mtls")
        if m:
            base = f"rediss://odq@{m['ip']}:{m['tls_port']}/2?prefix=odqt:&ca={TLS}/ca.pem"
            good = cache_on(m, url=f"{base}&cert={TLS}/client.pem&key={TLS}/client.key")
            self.assertTrue(good.set("mtls", "yes", 30), good.why())
            locked = cache_on(m, url=f"{base}&cert={TLS}/client.pem&key={TLS}/client-encrypted.key",
                              CACHE_KEY_PASSWORD="made-up-key-password")
            self.assertTrue(locked.set("mtls", "yes", 30), locked.why())
            for url, env, whys in ((base, {}, ("client_cert_refused", "tls", "refused")),
                                   (f"{base}&cert={TLS}/other-client.pem&key={TLS}/other-client.key", {},
                                    ("client_cert_refused", "tls", "refused")),
                                   (f"{base}&cert={TLS}/client.pem&key={TLS}/client-other.key", {}, ("client_cert",)),
                                   (f"{base}&cert={TLS}/client.pem&key={TLS}/client-encrypted.key",
                                    {"CACHE_KEY_PASSWORD": "not-it"}, ("client_cert",))):
                with self.subTest(url=url.replace(TLS, "TLS"), env=env):
                    c = cache_on(m, url=url, **env)
                    self.assertFalse(c.set("mtls", "yes", 30))
                    self.assertIn(c.why(), whys)
                    c.close()

    def test_the_cache_groups_test(self):
        """CACHE-034: the Cache group's Test: ok with its time and the store's name and version, or the reason."""
        for s in MAIN:
            with self.subTest(store=s["name"], redis_py=redis.__version__):
                ok = cache_module.test(parse(f"redis://odq@{s['ip']}/2?prefix=odqt:", password="odq-cache-test"))
                self.assertTrue(ok["ok"], ok)
                self.assertEqual((ok["server"], ok["version"]), (s["server"], s["version"]))
                self.assertGreater(ok["ms"], 0)
                self.assertEqual(cache_module.test(parse(f"redis://odq:not-it@{s['ip']}/2"))["why"], "login")
                self.assertEqual(cache_module.test(parse(f"redis://odq@{s['ip']}/2?prefix=elsewhere:",
                                                         password="odq-cache-test"))["why"], "permission")
                self.assertEqual(cache_module.test(parse(f"redis://{s['ip']}:1"))["why"], "refused")
        self.assertEqual(cache_module.test(parse("redis://no-such-store.invalid"))["why"], "name")

    def test_keys_and_scripts_are_the_php_layers(self):
        """CACHE-035: a lease the game takes is the one the admin pages see: the same key (<prefix><db_id>:lease:<name>)
        and the same scripts, word for word, as server/game/src/data/cache.php."""
        s = MAIN[0]
        c = cache_on(s)
        a = admin(s)
        self.assertIs(c.lease("worker", "python", 5000), True)
        self.assertEqual(a.get("odqt:feedc0de:lease:worker"), b"python")
        a.delete("odqt:feedc0de:lease:worker")
        php_file = os.path.join(os.path.dirname(metrics.schema_folder()), "game", "src", "data", "cache.php")
        if os.path.isfile(php_file):
            with open(php_file, encoding="utf-8") as f:
                php = f.read()

            def php_const(name):
                body = re.search(name + r' = (.*?);\n', php, re.S).group(1)
                return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', body))

            self.assertEqual(php_const("LUA_LEASE"), cache_module.LUA_LEASE)
            self.assertEqual(php_const("LUA_RELEASE"), cache_module.LUA_RELEASE)
        c.close()


@unittest.skipUnless(os.environ.get("OPENDMTQ_TEST_CACHE_PHASE") and redis is not None, "a phase of tests/cache/run.sh")
class AwayPhase(unittest.TestCase):
    """CACHE-031: the store of OPENDMTQ_TEST_CACHE_STORE gone (stopped), paused, or back: the first call within its limit,
    the calls after it free for 10 seconds, readiness down; back: it answers again."""

    def test_phase(self):
        phase = os.environ["OPENDMTQ_TEST_CACHE_PHASE"]
        s = store(os.environ.get("OPENDMTQ_TEST_CACHE_STORE", ""))
        self.assertIsNotNone(s)
        c = cache_on(s)
        if phase == "back":
            # A new process after the store came back: it answers at once.
            self.assertTrue(c.set("again", "yes", 60), c.why())
            self.assertEqual(c.get("again"), "yes")
            self.assertEqual(c.state(), "ok")
            return
        limit = 0.05 if phase == "gone" else 0.1
        started = time.perf_counter()
        self.assertIsNone(c.get("away"))
        self.assertLess(time.perf_counter() - started, limit + 0.08)
        self.assertIn(c.why(), ("timeout", "refused"))
        started = time.perf_counter()
        for _ in range(100):
            self.assertIsNone(c.get("away"))
        self.assertLess(time.perf_counter() - started, 0.02)
        self.assertEqual(c.state(), "down")


if __name__ == "__main__":
    unittest.main()
