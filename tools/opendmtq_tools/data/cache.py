"""The cache of the Python parts (the admin pages and their API, the worker), DESIGN.md 7: none by default, and then
every call is a miss that costs nothing; with CACHE_URL set, a Redis-protocol store (Valkey 7.2 and later, Redis 7 and
later) the replicas share, through redis-py. It holds only what the database can give again (the admin pages' figures,
sign-in tries, leases, presence): emptying it loses time, never data. Every failure of the store is a miss for the
caller, counted (metrics.py) and logged at most once a minute, never raised; a store that failed is left alone for 10
seconds (kept in the process's memory), so that an address that dropped costs one connect's wait per 10 seconds.

    cache = Cache.main()                         the process's, on its environment (CACHE_URL unset: none)
    cache.get(key), cache.set(key, value, ttl)   text values under this server's keys
    cache.remembered(key, make, ttl)             a JSON value made once and kept (the dashboard's figures)
    cache.incr(key, ttl)                         a counter with its expiry (None: count in the database instead)
    cache.lease(name, holder, ms), cache.release(name, holder)   one holder at a time, by the store's own clock
    cache.state(), cache.why(), cache.info(), cache.empty(), test(settings)   readiness, the Cache group, the metrics

redis-py is always given both time limits and no retries (its 8.x default of ten retries made a dead store 3.8 to 5.3 s a
call; 4.3.4 has no socket time limit at all: a hung store blocked a call for good), and one BlockingConnectionPool of 8
per process. Keys are <prefix><db_id>:<key>, as the PHP layer writes them (server/game/src/data/cache.php), so that a
lease or a count the game takes is the one the admin pages see.

CACHE_URL is parsed by the PHP layer's rules, rule for rule, in DATABASE_URL's forms (server/schema/settings.json's
cache_examples run in both languages' tests):
    redis://[user[:password]@]host[:6379][/database]   plain TCP
    rediss://...                                       TLS, the store's certificate checked (tls=on: not checked)
    ?prefix=opendmtq:&tls=off|on|verify&ca=PATH&cert=PATH&key=PATH&connect_timeout=0.05&timeout=0.1
The password from CACHE_PASSWORD_FILE (its first line), else CACHE_PASSWORD, else the URL's own; a client key's password
from CACHE_KEY_PASSWORD_FILE, else CACHE_KEY_PASSWORD.
"""

import json
import logging
import os
import re
import secrets
import ssl
import threading
import time
import urllib.parse

# The process's log for the cache's failures (at most one line a minute).
log = logging.getLogger("opendmtq.cache")

# The prefix when CACHE_URL names none, and the time limits in seconds (connecting, with TLS's handshake; every read and
# write after it).
DEFAULT_PREFIX = "opendmtq:"
CONNECT_TIMEOUT = 0.05
TIMEOUT = 0.1
# A store that failed is left alone this long; a failure is logged at most this often; one pool of this many connections
# per process (gunicorn's and waitress's threads), and a thread waits this long for one of them before it is a miss.
AWAY_SECONDS = 10
LOG_SECONDS = 60
POOL = 8
POOL_WAIT = 0.5
# The database's id under every key is read again this often (a database deleted and made again has another).
DB_ID_SECONDS = 60

# The environment's names the settings come from (the PHP layer reads the same ones).
NAMES = ("CACHE_URL", "CACHE_PASSWORD", "CACHE_PASSWORD_FILE", "CACHE_KEY_PASSWORD", "CACHE_KEY_PASSWORD_FILE")
# The options after "?", each with what it takes: a tuple of values, "text" (any but none), "seconds", "prefix".
OPTIONS = {"prefix": "prefix", "tls": ("off", "on", "verify"), "ca": "text", "cert": "text", "key": "text",
           "connect_timeout": "seconds", "timeout": "seconds"}
# A prefix: letters, digits and . _ : - only, so that it is also a pattern of its own in SCAN and an ACL.
PREFIX = re.compile(r"[A-Za-z0-9._:-]{1,64}\Z")
# A number of seconds as an option writes it (at most three decimals), a port, a database's number (ASCII digits only:
# Python's \d would take other scripts' digits, which the PHP layer does not).
SECONDS = re.compile(r"[0-9]{1,2}(?:\.[0-9]{1,3})?\Z")
DIGITS5 = re.compile(r"[0-9]{1,5}\Z")
# The database's id as the migration makes it: hex only, so that nothing else ever goes into a key.
DB_ID = re.compile(r"[0-9a-f]{8,64}\Z")

# The lease's taking and giving back, the PHP layer's own scripts word for word (the store keeps one copy of each).
LUA_LEASE = ("local v = redis.call('GET', KEYS[1]) if v == ARGV[1] then redis.call('PEXPIRE', KEYS[1], ARGV[2]) "
             "return 1 end if v then return 0 end redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2]) return 1")
LUA_RELEASE = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"


class CacheSettingsError(ValueError):
    """A CACHE_URL (or one of its passwords' files) that names nothing the cache can use: why says which part (url_scheme,
    url_host, url_port, url_db, url_option, url_value, url_cert, password_file, key_password_file: the same in both
    languages); never a password in its words."""

    def __init__(self, why, message=""):
        super().__init__(message or why)
        self.why = why


class CacheSettings:
    """One store's settings, as OdqCacheSettings holds them: none or redis; the address, port, database number and ACL
    user; the password and where it came from (file, env, url, or ''); TLS's mode (off, on, verify) with its authority, a
    client certificate with its key and the key's password (file, env or ''); the key prefix; the time limits in
    seconds."""

    def __init__(self, kind="none", host="", port=0, db=0, user="", password="", password_from="", tls="off", ca="",
                 cert="", key="", key_password="", key_password_from="", prefix=DEFAULT_PREFIX,
                 connect_timeout=CONNECT_TIMEOUT, timeout=TIMEOUT):
        self.kind = kind
        self.host = host
        self.port = port
        self.db = db
        self.user = user
        # Never shown, never in a log line: shown() and repr() leave it out.
        self.password = password
        self.password_from = password_from
        self.tls = tls
        self.ca = ca
        self.cert = cert
        self.key = key
        self.key_password = key_password
        self.key_password_from = key_password_from
        self.prefix = prefix
        self.connect_timeout = connect_timeout
        self.timeout = timeout

    def shown(self):
        """The store as the pages and the logs show it: rediss://opendmtq@192.168.1.30:6379/0, never a password."""
        if self.kind == "none":
            return ""
        host = f"[{self.host}]" if ":" in self.host else self.host
        user = urllib.parse.quote(self.user, safe="") + "@" if self.user else ""
        return f"{'redis' if self.tls == 'off' else 'rediss'}://{user}{host}:{self.port}/{self.db}"

    def described(self):
        """Every setting as the examples' table (settings.json's cache_examples) writes them, the made-up passwords included."""
        return {"kind": self.kind, "host": self.host, "port": self.port, "db": self.db, "user": self.user,
                "password": self.password, "password_from": self.password_from, "tls": self.tls, "ca": self.ca,
                "cert": self.cert, "key": self.key, "key_password": self.key_password,
                "key_password_from": self.key_password_from, "prefix": self.prefix,
                "connect_timeout": self.connect_timeout, "timeout": self.timeout, "shown": self.shown()}

    def __repr__(self):
        # Never a password, in a log or a traceback.
        return f"<CacheSettings {self.shown() or 'none'}>"


def seconds(text):
    """A number of seconds as an option writes it (0.001 to 60), or None."""
    if not SECONDS.match(text):
        return None
    value = float(text)
    return value if 0 < value <= 60 else None


def secret(env, name, why):
    """A secret from <name>_FILE's first line, else <name>: (value, 'file' | 'env' | ''); why for a file not there. A
    relative file from the install's folder (data/settings.py install_file: .env names data/secrets/cache-password)."""
    from .settings import install_file
    path = install_file(str(env.get(name + "_FILE", "") or ""), env)
    if path != "":
        try:
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            raise CacheSettingsError(why, f"cannot read {name}_FILE: {path}") from None
        return re.split(r"\r?\n", text, maxsplit=1)[0], "file"
    if str(env.get(name, "") or "") != "":
        return env[name], "env"
    return "", ""


def parse_env(env):
    """The settings env (name: value, as the environment has them) gives; unset or empty CACHE_URL: none. Raises
    CacheSettingsError."""
    s = CacheSettings()
    url = str(env.get("CACHE_URL", "") or "").strip()
    if url == "":
        return s
    colon = url.find(":")
    scheme = "" if colon < 0 else url[:colon].lower()
    if scheme not in ("redis", "rediss") or url[colon:colon + 3] != "://":
        raise CacheSettingsError("url_scheme", "CACHE_URL names no store this server works with: it starts with "
                                               "redis:// or rediss://")
    s.kind = "redis"
    # rediss:// is TLS with the certificate checked unless tls= says otherwise; redis:// is plain unless tls= says so.
    s.tls = "verify" if scheme == "rediss" else "off"
    rest = url[colon + 3:]
    # The options: from the first "?" that an option's name and "=" follow, else none.
    query = ""
    first = re.search(r"\?(?=(?:" + "|".join(re.escape(name) for name in OPTIONS) + r")=)", rest)
    if first is not None:
        query, rest = rest[first.start() + 1:], rest[:first.start()]
    # The account: everything before the last "@" of what is left (a password may hold "@", "/", "?" or "#").
    at = rest.rfind("@")
    if at >= 0:
        account, rest = rest[:at], rest[at + 1:]
        c = account.find(":")
        s.user = urllib.parse.unquote(account if c < 0 else account[:c])
        if c >= 0 and account[c + 1:] != "":
            s.password = urllib.parse.unquote(account[c + 1:])
            s.password_from = "url"
    # A "?" that no option follows ends the address too (an unknown option is said below).
    q = rest.find("?")
    if q >= 0:
        query = rest[q + 1:] + ("&" + query if query else "")
        rest = rest[:q]
    # The database's number after the first "/" (none, or nothing after it: 0).
    slash = rest.find("/")
    host_port = rest if slash < 0 else rest[:slash]
    db_text = "" if slash < 0 else rest[slash + 1:]
    # [IPv6]:port, host:port, or a host alone.
    if host_port.startswith("["):
        end = host_port.find("]")
        if end < 0:
            raise CacheSettingsError("url_host", 'CACHE_URL has an address that opens "[" and does not close it')
        s.host = host_port[1:end]
        port_text = host_port[end + 1:]
        port_text = port_text[1:] if port_text.startswith(":") else ("" if port_text == "" else "!")
    else:
        c = host_port.rfind(":")
        s.host = urllib.parse.unquote(host_port if c < 0 else host_port[:c])
        port_text = "" if c < 0 else host_port[c + 1:]
    if s.host == "":
        raise CacheSettingsError("url_host", "CACHE_URL names no address of the store")
    if port_text == "":
        s.port = 6379
    elif DIGITS5.match(port_text) and 1 <= int(port_text) <= 65535:
        s.port = int(port_text)
    else:
        raise CacheSettingsError("url_port", f"CACHE_URL has a port that is no number from 1 to 65535: {port_text}")
    if db_text != "":
        if not DIGITS5.match(db_text):
            raise CacheSettingsError("url_db", f"CACHE_URL has a database that is no number: {db_text}")
        s.db = int(db_text)
    tls_set = None
    for pair in (query.split("&") if query != "" else []):
        eq = pair.find("=")
        key = urllib.parse.unquote(pair if eq < 0 else pair[:eq])
        value = urllib.parse.unquote("" if eq < 0 else pair[eq + 1:])
        if key not in OPTIONS:
            raise CacheSettingsError("url_option", f"CACHE_URL has an option this server does not know: {key}")
        takes = OPTIONS[key]
        if isinstance(takes, tuple):
            ok = value in takes
        elif takes == "seconds":
            ok = seconds(value) is not None
        elif takes == "prefix":
            ok = PREFIX.match(value) is not None
        else:
            ok = value != ""
        if not ok:
            raise CacheSettingsError("url_value", f"CACHE_URL's option {key} has a value it does not take: {value}")
        if key == "tls":
            tls_set = value
        elif takes == "seconds":
            setattr(s, key, seconds(value))
        else:
            setattr(s, key, value)
    if tls_set is not None:
        # rediss:// is TLS itself: a tls=off with it says two things at once.
        if scheme == "rediss" and tls_set == "off":
            raise CacheSettingsError("url_value", "CACHE_URL is rediss:// (TLS) with tls=off: write redis:// for a "
                                                  "connection without TLS")
        s.tls = tls_set
    # A client certificate and its key go together, and need TLS.
    if (s.cert == "") != (s.key == ""):
        raise CacheSettingsError("url_cert", "CACHE_URL names a client certificate without its key, or a key without "
                                             "its certificate: cert= and key= go together")
    if s.cert != "" and s.tls == "off":
        raise CacheSettingsError("url_cert", "CACHE_URL names a client certificate on a connection without TLS: "
                                             "rediss:// or tls=on")
    # The password: its file's first line, else its variable, else the URL's.
    password, source = secret(env, "CACHE_PASSWORD", "password_file")
    if source:
        s.password, s.password_from = password, source
    # The key's password, the same way (never in the URL).
    s.key_password, s.key_password_from = secret(env, "CACHE_KEY_PASSWORD", "key_password_file")
    return s


def from_environment(environ=None):
    """The settings of this process: its environment (the host program and the Windows zip hand .env to their programs
    in it)."""
    environ = os.environ if environ is None else environ
    env = {name: environ[name] for name in NAMES if name in environ}
    # The install's folder, which a relative password's file is read from (secret()).
    if environ.get("OPENDMTQ_ROOT"):
        env["OPENDMTQ_ROOT"] = environ["OPENDMTQ_ROOT"]
    return parse_env(env)


def parse(url, password=None, key_password=None):
    """The settings one CACHE_URL gives (the Cache group's Test and Use): password and key_password, when given, as
    CACHE_PASSWORD and CACHE_KEY_PASSWORD give them."""
    env = {"CACHE_URL": url}
    if password is not None:
        env["CACHE_PASSWORD"] = password
    if key_password is not None:
        env["CACHE_KEY_PASSWORD"] = key_password
    return parse_env(env)


def why_of(error):
    """What a redis-py failure means for the pages and the metrics, the PHP client's reasons: refused, name, timeout,
    certificate, client_cert (the certificate or key cannot be used), client_cert_refused, tls, login, permission, busy,
    full, read_only, other."""
    import redis
    words = str(error)
    upper = words.upper()
    # The store's own error replies, by their code (its first word).
    if isinstance(error, redis.exceptions.AuthenticationError) or upper.startswith(("WRONGPASS", "NOAUTH", "INVALIDPASSWORD")):
        return "login"
    if upper.startswith("NOPERM") or type(error).__name__ == "NoPermissionError":
        return "permission"
    if isinstance(error, redis.exceptions.BusyLoadingError) or upper.startswith(("LOADING", "BUSY", "MASTERDOWN")):
        return "busy"
    if upper.startswith("OOM"):
        return "full"
    if isinstance(error, redis.exceptions.ReadOnlyError) or upper.startswith("READONLY"):
        return "read_only"
    # The socket's or TLS's own error under redis-py's, through the chain of causes.
    seen = error
    for _ in range(8):
        if seen is None:
            break
        if isinstance(seen, ssl.SSLCertVerificationError):
            return "certificate"
        if isinstance(seen, ssl.SSLError):
            text = f"{getattr(seen, 'reason', '') or ''} {seen}".upper()
            if "CERTIFICATE_REQUIRED" in text or "CERTIFICATE REQUIRED" in text:
                return "client_cert_refused"
            if "UNKNOWN_CA" in text or "BAD_CERTIFICATE" in text or "UNKNOWN CA" in text:
                return "client_cert_refused"
            if "PEM" in text or "KEY_VALUES_MISMATCH" in text or "BAD_DECRYPT" in text:
                return "client_cert"
            return "tls"
        seen = seen.__cause__ or seen.__context__
    lower = words.lower()
    if "certificate verify failed" in lower:
        return "certificate"
    if "name or service not known" in lower or "nodename nor servname" in lower or "getaddrinfo" in lower \
            or "temporary failure in name resolution" in lower:
        return "name"
    if isinstance(error, redis.exceptions.TimeoutError) or "timed out" in lower or "timeout" in lower:
        return "timeout"
    if "refused" in lower or "error 111" in lower or "error 10061" in lower:
        return "refused"
    if "ssl" in lower or "tls" in lower:
        return "tls"
    if "closed" in lower or "reset" in lower:
        return "refused"
    return "other"


def connection_kwargs(s):
    """What redis-py's connections take for settings s: both time limits, no retries, TLS by the owner's mode."""
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    # No retries: with retry_on_error unset, redis-py 4.3 retries nothing and 6.0 on take this Retry of none (its
    # retry_on_timeout is deprecated there, and with no tries it changes nothing).
    kw = {"host": s.host, "port": s.port, "db": s.db, "socket_connect_timeout": s.connect_timeout,
          "socket_timeout": s.timeout, "retry": Retry(NoBackoff(), 0), "health_check_interval": 0}
    if s.user:
        # An ACL user with no password is one the store keeps without (nopass): AUTH still names it.
        kw["username"] = s.user
        kw["password"] = s.password
    elif s.password:
        kw["password"] = s.password
    if s.tls != "off":
        verify = s.tls == "verify"
        kw.update({"ssl_cert_reqs": "required" if verify else "none", "ssl_check_hostname": verify,
                   "ssl_ca_certs": s.ca or None})
        if s.cert:
            # A client certificate with its key, and the key's password when it is encrypted.
            kw.update({"ssl_certfile": s.cert, "ssl_keyfile": s.key, "ssl_password": s.key_password or None})
    return kw


def connection_class(s):
    """redis-py's connection class for settings s: SSLConnection for TLS."""
    import redis
    return redis.SSLConnection if s.tls != "off" else redis.Connection


def test(s, db_id="opendmtq-test"):
    """The Cache group's Test of settings s (another store, or the server's own): connects anew (no pool), asks the store
    who it is, and writes and deletes a key under the prefix, as the cache would. {"ok": True, "ms", "server", "version",
    "memory", "max_memory"} or {"ok": False, "why", "detail"} (why: the reasons of why_of, or redis for a missing
    redis-py)."""
    if s.kind == "none":
        return {"ok": False, "why": "none", "detail": "no cache is set"}
    try:
        import redis
    except ImportError:
        return {"ok": False, "why": "redis", "detail": "the redis package for Python is not installed"}
    started = time.perf_counter()
    # A pool of its own of one connection (redis.Redis takes TLS's class only through a pool), closed at the end.
    client = redis.Redis(connection_pool=redis.ConnectionPool(max_connections=1, connection_class=connection_class(s),
                                                               **connection_kwargs(s)))
    try:
        info = client.info()
        # A key of our own form under the prefix, written and deleted: an ACL user limited elsewhere is said now.
        probe = f"{s.prefix}{db_id}:test:{secrets.token_hex(6)}"
        client.set(probe, "1", px=1000)
        client.unlink(probe)
        ms = round((time.perf_counter() - started) * 1000, 1)
        server, version = server_of(info)
        return {"ok": True, "ms": ms, "server": server, "version": version,
                "memory": int(info.get("used_memory", 0) or 0), "max_memory": int(info.get("maxmemory", 0) or 0)}
    except Exception as e:  # noqa: BLE001 - every failure is a reason for the page, never a crash of it
        return {"ok": False, "why": why_of(e), "detail": str(e)[:300]}
    finally:
        client.connection_pool.disconnect()


def server_of(info):
    """valkey or redis, and its version, from the store's INFO."""
    valkey = "valkey_version" in info or str(info.get("server_name", "")) == "valkey"
    return ("valkey" if valkey else "redis"), str(info.get("valkey_version") or info.get("redis_version") or "")


class Cache:
    """The process's cache (the module's docstring); every method is a miss or a no when the store is away."""

    # The process's own, made at its first use from the environment.
    _main = None
    _main_lock = threading.Lock()

    def __init__(self, settings, db_id=None, database=None, error=None):
        """settings: CacheSettings; db_id: the database's id when the caller has it; database: a callable that gives a
        handle of the data layer (with value()), to read the id from ServerState when db_id is None; error: the
        CacheSettingsError a CACHE_URL gave (the cache is then set and down)."""
        self.settings = settings
        self.error = error
        self._db_id = db_id
        self._db_id_at = time.monotonic() if db_id is not None else 0.0
        self._database = database
        self._client = None
        self._lock = threading.Lock()
        # Left alone until this moment (monotonic) after a failure, and the failure's reason.
        self._away_until = 0.0
        self._why = error.why if error is not None else ""
        self._logged_at = -LOG_SECONDS

    @classmethod
    def main(cls, database=None):
        """The process's cache, on its environment (CACHE_URL unset: none); database as __init__'s."""
        with cls._main_lock:
            if cls._main is None:
                try:
                    cls._main = Cache(from_environment(), database=database)
                except CacheSettingsError as e:
                    cls._main = Cache(None, database=database, error=e)
            return cls._main

    def on(self):
        """True when a store is set (a CACHE_URL that names nothing usable counts: set, and down)."""
        return self.error is not None or (self.settings is not None and self.settings.kind != "none")

    def usable(self):
        """True when the store may be asked now: set, usable, and not left alone after a failure."""
        return (self.settings is not None and self.settings.kind != "none" and self.error is None
                and time.monotonic() >= self._away_until)

    def state(self):
        """none, ok (it answers now) or down: readiness's word."""
        if not self.on():
            return "none"
        if not self.usable():
            return "down"
        try:
            return "ok" if self._redis().ping() else "down"
        except Exception as e:  # noqa: BLE001 - a failure is a state
            self._failed(e, "get")
            return "down"

    def why(self):
        """What the last failure was (the reasons of why_of, or a CACHE_URL's error)."""
        return self._why

    def key(self, key):
        """The key as the store holds it: <prefix><db_id>:<key>."""
        return f"{self.settings.prefix}{self.db_id()}:{key}"

    def db_id(self):
        """The database's id under every key, read from ServerState at most once a minute ('' when it cannot be)."""
        now = time.monotonic()
        if self._db_id is None or (self._database is not None and now - self._db_id_at >= DB_ID_SECONDS):
            self._db_id_at = now
            found = ""
            if self._database is not None:
                try:
                    raw = self._database().value("SELECT value FROM ServerState WHERE name = 'db_id'")
                    value = json.loads(raw) if isinstance(raw, str) else None
                    found = value if isinstance(value, str) and DB_ID.match(value) else ""
                except Exception:  # noqa: BLE001 - a database that cannot say: no keys, so no cache, this time
                    found = ""
            self._db_id = found
        return self._db_id

    def get(self, key):
        """A text value, or None (none there, no cache, or the store failed)."""
        if not self._ready("get"):
            return None
        try:
            value = self._redis().get(self.key(key))
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "get")
            return None
        self._count("get", "miss" if value is None else "hit")
        return None if value is None else value.decode("utf-8", "replace")

    def set(self, key, value, ttl):
        """Keeps a text value for ttl seconds: True when the store took it."""
        if not self._ready("set"):
            return False
        try:
            ok = bool(self._redis().set(self.key(key), value, ex=max(1, int(ttl))))
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "set")
            return False
        self._count("set", "ok")
        return ok

    def delete(self, key):
        """Forgets a value: True when the store answered."""
        if not self._ready("delete"):
            return False
        try:
            self._redis().unlink(self.key(key))
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "delete")
            return False
        self._count("delete", "ok")
        return True

    def remembered(self, key, make, ttl):
        """A JSON value kept under key: the store's while it has it, else make()'s, kept for ttl seconds (the admin pages'
        figures, keyed by what makes them right: the change number and the minute). Without a usable store: make()."""
        raw = self.get(key)
        if raw is not None:
            try:
                return json.loads(raw)
            except ValueError:
                pass
        value = make()
        if self.usable():
            self.set(key, json.dumps(value, separators=(",", ":")), ttl)
        return value

    def incr(self, key, ttl):
        """A counter with its expiry (INCR, and EXPIRE NX in the same round trip): the count, or None when the cache cannot
        count (the caller counts in the database then)."""
        if not self._ready("incr"):
            return None
        try:
            k = self.key(key)
            n, _ = self._redis().pipeline(transaction=False).incr(k).expire(k, max(1, int(ttl)), nx=True).execute()
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "incr")
            return None
        self._count("incr", "ok")
        return int(n)

    def lease(self, name, holder, ms):
        """A lease for holder for ms milliseconds by the store's own clock: True when taken or renewed, False when another
        holds it, None when the cache cannot say (the caller takes the database's Lease row then)."""
        if not self._ready("lease"):
            return None
        try:
            got = self._redis().eval(LUA_LEASE, 1, self.key(f"lease:{name}"), holder, str(max(1, int(ms))))
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "lease")
            return None
        self._count("lease", "ok")
        return int(got) == 1

    def release(self, name, holder):
        """Gives a lease back if holder still has it: True when it did, False when it had not, None when the store failed."""
        if not self._ready("lease"):
            return None
        try:
            gone = self._redis().eval(LUA_RELEASE, 1, self.key(f"lease:{name}"), holder)
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "lease")
            return None
        self._count("lease", "ok")
        return int(gone) == 1

    def info(self, budget=0.5):
        """The store as the Cache group and the metrics show it: its server (valkey or redis) and version, the memory it
        uses and may use, its own hits and misses, and the keys under the prefix (None when counting them took more than
        budget seconds). None when it cannot be asked."""
        if not self.usable():
            return None
        try:
            info = self._redis().info()
            server, version = server_of(info)
            return {"server": server, "version": version, "memory": int(info.get("used_memory", 0) or 0),
                    "max_memory": int(info.get("maxmemory", 0) or 0), "hits": int(info.get("keyspace_hits", 0) or 0),
                    "misses": int(info.get("keyspace_misses", 0) or 0), "keys": self._count_keys(budget)}
        except Exception as e:  # noqa: BLE001 - a store that cannot say is away
            self._failed(e, "get")
            return None

    def _count_keys(self, budget):
        """The keys under the prefix by SCAN (never KEYS, which stops the store), or None past budget seconds."""
        until = time.monotonic() + budget
        cursor, n = 0, 0
        while True:
            cursor, keys = self._redis().scan(cursor, match=self.settings.prefix + "*", count=1000)
            n += len(keys)
            if int(cursor) == 0:
                return n
            if time.monotonic() > until:
                return None

    def empty(self):
        """Empties every key under the prefix (SCAN and UNLINK): how many went, or None when the store cannot be asked."""
        if not self.usable():
            return None
        try:
            r = self._redis()
            cursor, n = 0, 0
            while True:
                cursor, keys = r.scan(cursor, match=self.settings.prefix + "*", count=500)
                if keys:
                    n += int(r.unlink(*keys))
                if int(cursor) == 0:
                    return n
        except Exception as e:  # noqa: BLE001 - every failure is a miss
            self._failed(e, "delete")
            return None

    def close(self):
        """Closes the pool's connections (a test's end, a restart of the settings)."""
        with self._lock:
            if self._client is not None:
                try:
                    self._client.connection_pool.disconnect()
                except Exception:  # noqa: BLE001 - a store that is gone has nothing to close
                    pass
                self._client = None

    # ------------------------------------------------------------------------------------------------------ inside

    def _ready(self, op):
        """True when an operation may ask the store now; otherwise it is counted as an error (no cache: nothing)."""
        if not self.on():
            return False
        if not self.usable() or self.db_id() == "":
            self._count(op, "error")
            return False
        return True

    def _redis(self):
        """The client on the process's one pool, made at the first use."""
        with self._lock:
            if self._client is None:
                import redis
                s = self.settings
                pool = redis.BlockingConnectionPool(max_connections=POOL, timeout=POOL_WAIT,
                                                    connection_class=connection_class(s), **connection_kwargs(s))
                self._client = redis.Redis(connection_pool=pool)
            return self._client

    def _failed(self, error, op):
        """A failure: counted, the store left alone for 10 seconds (unless it answered with an error of its own), logged
        once a minute."""
        self._why = why_of(error)
        self._count(op, "error")
        reply = self._why in ("permission", "busy", "full", "read_only") or (
            type(error).__name__ in ("ResponseError", "NoPermissionError", "NoScriptError"))
        if not reply:
            self._away_until = time.monotonic() + AWAY_SECONDS
            # The pool's connections go too: the next try after the wait starts from a clean socket.
            if self._client is not None:
                try:
                    self._client.connection_pool.disconnect()
                except Exception:  # noqa: BLE001 - a store that is gone has nothing to close
                    pass
        now = time.monotonic()
        if now - self._logged_at >= LOG_SECONDS:
            self._logged_at = now
            shown = self.settings.shown() if self.settings is not None else ""
            log.warning("the cache at %s did not answer (%s): the server works without it and tries again in %d seconds",
                        shown, self._why, AWAY_SECONDS)
            self._metrics(lambda m: m.error("cache"))

    def _count(self, op, outcome):
        """The operation's outcome in the process's metrics."""
        self._metrics(lambda m: m.cache(op, outcome))

    @staticmethod
    def _metrics(do):
        """Tells the process's metrics, never failing the cache's caller."""
        try:
            from .. import metrics
            do(metrics)
        except Exception:  # noqa: BLE001 - the metrics' trouble is never the cache's caller's
            pass
