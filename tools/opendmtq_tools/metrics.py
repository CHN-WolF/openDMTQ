"""The figures of the Python parts (the admin service and its API, the worker) for monitoring, DESIGN.md 8: counters,
histograms and gauges kept in the process's memory under a lock (one process each), given in Prometheus' text format
(OpenMetrics when asked) at the admin service's /opendmtq/admin/metrics and the worker's :8001/metrics, with the same
names, types, help lines and labels as the PHP parts' (server/schema/metrics.json, read by both). On one PC the server's
/opendmtq/metrics fetches this process's figures over loopback, signed with the server's internal key, so that the
whole server is in one answer; in Kubernetes each pod is scraped on its own.

The hooks the admin pages and the worker call (each a dictionary update under a lock):
    http_request(route, method, code, seconds, size)   every request the admin service answers
    signin(door, outcome), error(kind), cache(op, outcome)
    webhook_send(kind, outcome), build_done(outcome, seconds, ended_at), backup_done(outcome), lease_held(name, held)
    watch_database()                                   the data layer's statements, transactions, retries, connections
    collect(database, cache, sizes)                    the gauges of the database, the cache, the disk, the backups
    answer(remote_addr, headers, ...)                  one scrape: (status, headers, body)
    fetch(url, key), cache_looks(text), Looks          the Cache group's hits of the last hour, from the server's own
                                                       figures (signed with the internal key) and this process's

No label ever holds a player's name, id or address, an account's name, a device id or a token: every value comes from
the registry's fixed lists, and a value outside them is not counted.
"""

import collections
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import shutil
import threading
import time
import urllib.request

# The part this process is (admin, worker, builder): the worker's start says so (set_part).
PART = "admin"
# When this process started, for its uptime.
STARTED = time.time()
# The headers a proxy adds to say whom it passes on: a visit that carries one is not the server PC's nor the local
# network's (the PHP rule's list; X-Forwarded-Proto is left out there because the server's doors set it).
FORWARDED = ("X-Forwarded-For", "Forwarded", "X-Real-IP", "X-Forwarded-Host", "Via")
# How far apart two clocks of one server may be for the internal key's signature, in seconds.
SIGNED_SECONDS = 60
# The admin service's figures come only straight to it (a pod's scrape, the one-PC scrape), never through the server's
# proxy for the admin pages, which sets this header on every visit it passes on.
PROXIED = "X-Real-IP"
# A token as the API makes them (tools/opendmtq_tools/admin/tokens.py SHAPE).
TOKEN = re.compile(r"odq_([0-9a-f]{12})_[A-Za-z0-9_-]{43}\Z")
# What reads figures: the metrics scope, and the read and write scopes, which read everything.
READING_SCOPES = ("metrics", "read", "write")
# A game player counts as in a song for at most this long after its start (server/portal/live_lib.php LIVE_SONG_MAX),
# a broadcast is on air while it uploaded within this long, and a sign-in counts for an hour.
SONG_MAX = 1200
ON_AIR = 15
SIGNED_IN = 3600
# The server's own check account (server/game/src/config.php OPENDMTQ_CHECK_UDID): never a player.
CHECK_UDID = "opendmtq-check"
# The guards the transactions' metric names (the data layer's families); any other is counted as other.
GUARDS = ("member", "player", "site_user", "game_settings", "live_settings", "webhooks", "restore", "migrate", "none")

_lock = threading.Lock()
# Counters: (name, label values) -> number. Histograms: (name, label values) -> [count per bucket (the last is +Inf),
# sum in whole microseconds, so that sums stay exact as the PHP side's]. Gauges this process sets itself (a lease held):
# (name, label values) -> number.
_counters = {}
_histograms = {}
_gauges = {}
# The registry once read.
_registry = None


def schema_folder():
    """The folder that holds metrics.json: $OPENDMTQ_APP/schema where OPENDMTQ_APP names the server's code (the images'
    /opt/opendmtq), else server/schema beside this package's tools/ folder (the repository, the Windows zip's app/, a
    host install, CI's container with tools at /t and the server's files at /server), as the data layer finds schema.json."""
    app = os.environ.get("OPENDMTQ_APP", "")
    if app and os.path.isfile(os.path.join(app, "schema", "metrics.json")):
        return os.path.join(app, "schema")
    # This file is tools/opendmtq_tools/metrics.py: two folders up is tools/, and server/ is beside it.
    tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(os.path.dirname(tools), "server", "schema")


def registry():
    """server/schema/metrics.json, read once: the metrics by name, the shared label lists, the histograms' bounds."""
    global _registry
    if _registry is None:
        with open(os.path.join(schema_folder(), "metrics.json"), encoding="utf-8") as f:
            r = json.load(f)
        r["byName"] = {m["name"]: m for m in r["metrics"]}
        _registry = r
    return _registry


def label_ok(spec, value):
    """True when a label's value is one its metric takes: in its list, or of its pattern (versions, status codes)."""
    allowed = registry()["labels"][spec] if isinstance(spec, str) else spec
    if isinstance(allowed, list):
        return value in allowed
    return re.search(allowed, value) is not None


def valid(name, values):
    """True when values are the label values name takes, in its labels' order."""
    m = registry()["byName"].get(name)
    if m is None or len(values) != len(m["labels"]):
        return False
    return all(label_ok(spec, str(v)) for (_, spec), v in zip(m["labels"], values))


def set_part(part):
    """The part this process is (admin, worker, builder): the worker's and the builder's starts call it."""
    global PART
    PART = part


def add(name, values=(), n=1):
    """Adds n to a counter's series; a series the registry does not take is not counted (False)."""
    values = tuple(str(v) for v in values)
    if not valid(name, values):
        return False
    with _lock:
        _counters[(name, values)] = _counters.get((name, values), 0) + n
    return True


def observe(name, seconds, values=()):
    """One observation of a histogram's series: its bucket and its sum."""
    values = tuple(str(v) for v in values)
    m = registry()["byName"].get(name)
    if m is None or m["type"] != "histogram" or not valid(name, values):
        return False
    bounds = registry()["buckets"][m["buckets"]]
    index = next((i for i, le in enumerate(bounds) if seconds <= le), len(bounds))
    with _lock:
        h = _histograms.setdefault((name, values), [[0] * (len(bounds) + 1), 0])
        h[0][index] += 1
        h[1] += int(round(max(0.0, float(seconds)) * 1e6))
    return True


def set_gauge(name, value, values=()):
    """Sets a gauge this process keeps itself (a lease held); None takes the series away."""
    values = tuple(str(v) for v in values)
    if not valid(name, values):
        return False
    with _lock:
        if value is None:
            _gauges.pop((name, values), None)
        else:
            _gauges[(name, values)] = value
    return True


def reset():
    """Every series gone (the tests)."""
    with _lock:
        _counters.clear()
        _histograms.clear()
        _gauges.clear()


# ------------------------------------------------------------------------------------------------------------ hooks


def route_of(path):
    """The route of a request the admin service answers, by its path: admin_page, api, sso, or health and ready."""
    if path.startswith("/opendmtq/api"):
        return "api"
    if path.startswith("/opendmtq/sso"):
        return "sso"
    if re.match(r"/(?:opendmtq/)?admin/(?:health|ready)\Z", path):
        return "health" if path.endswith("health") else "ready"
    if re.match(r"/(?:opendmtq/)?admin/metrics\Z", path) or path == "/metrics":
        return "metrics"
    return "admin_page"


def http_request(route, method, code, seconds, size=0):
    """A request this process answered: its route (route_of), method, status, time and the bytes of its body."""
    method = method if method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS") else "other"
    add("opendmtq_http_requests_total", (PART, route, method, str(int(code))))
    observe("opendmtq_http_request_duration_seconds", seconds, (PART, route))
    if size:
        add("opendmtq_http_response_bytes_total", (PART, route), int(size))


def signin(door, outcome):
    """A sign-in at the admin pages' door or the API's (admin, api) and its outcome."""
    add("opendmtq_signins_total", (door, outcome))


def error(kind):
    """An error written to the log, by kind (php, exception, database, cache)."""
    add("opendmtq_errors_total", (PART, kind))


def cache(op, outcome):
    """The cache's use (data/cache.py calls it)."""
    add("opendmtq_cache_requests_total", (PART, op, outcome))


def webhook_send(kind, outcome):
    """A webhook message sent (discord, slack), and how it ended (sent, failed, dropped)."""
    add("opendmtq_webhook_sends_total", (kind, outcome))


def build_done(outcome, seconds=None, ended_at=None):
    """An app build's end (built, current, failed), its time, and when it ended (a good one's time is the gauge's)."""
    add("opendmtq_builds_total", (outcome,))
    if seconds is not None:
        observe("opendmtq_build_duration_seconds", seconds)
    if outcome in ("built", "current"):
        set_gauge("opendmtq_build_last_success_timestamp_seconds", int(ended_at if ended_at is not None else time.time()))


def backup_done(outcome):
    """A backup made or failed."""
    add("opendmtq_backups_total", (outcome,))


def lease_held(name, held):
    """1 while this process holds the lease (worker, build), 0 when it gave it up."""
    set_gauge("opendmtq_lease_held", 1 if held else 0, (name,))


def _db_event(event, dialect=None, role=None, **f):
    """The data layer's observer (data/db.py Database.observer): its events and their figures."""
    if event == "query":
        kind = "write" if f.get("kind") == "write" else "read"
        add("opendmtq_db_queries_total", (PART, kind))
        observe("opendmtq_db_query_duration_seconds", float(f.get("ms", 0)) / 1000, (PART, kind))
    elif event == "connect":
        observe("opendmtq_db_connect_duration_seconds", float(f.get("ms", 0)) / 1000, (PART,))
    elif event == "transaction":
        guard = f.get("guard") if f.get("guard") in GUARDS else "other"
        add("opendmtq_db_transactions_total", (PART, guard, f.get("outcome", "committed")))
    elif event == "retry":
        add("opendmtq_db_retries_total", (PART, f.get("why", "busy")))
    elif event == "error":
        kind = f.get("kind")
        add("opendmtq_db_errors_total", (PART, kind if kind in ("connect", "timeout", "constraint") else "other"))


def watch_database():
    """Counts every statement, transaction, retry, connection and error of this process's data layer."""
    from .data import db as data_db
    data_db.Database.observer = _db_event


# ------------------------------------------------------------------------------------------------------------- gauges


def collect(database=None, cache=None, sizes=None, folders=None, now=None):
    """The gauges this process gives at a scrape: its version and uptime; and, where it is the one that looks (the
    worker, or the admin service with the worker inside on one PC), the database's (answering, size, version, players
    signed in, in a song, on air, with an account, the webhooks' queue, the jobs), the cache's, the data's sizes (sizes:
    {part: bytes} as server_data.sizes gives them), free space and the newest backups. database: a callable giving a
    data layer handle (value(), rows(), size(), schema_version()); cache: a data.cache.Cache; folders: {volume: path}
    (else the environment's). {name: [(label values, value)]}."""
    now = int(time.time() if now is None else now)
    g = {}

    def put(name, value, values=()):
        if value is not None and valid(name, tuple(str(v) for v in values)):
            g.setdefault(name, []).append((tuple(str(v) for v in values), value))

    version = os.environ.get("OPENDMTQ_VERSION", "").strip()
    put("opendmtq_build_info", 1, (version if label_ok("version", version) else "", PART, _database_kind(database), "",
                                  platform.python_version()))
    # Whole seconds, as the PHP parts give theirs.
    put("opendmtq_uptime_seconds", int(time.time() - STARTED), (PART,))
    if database is not None:
        _collect_database(put, database, now)
    if cache is not None and cache.on():
        info = cache.info()
        put("opendmtq_cache_up", 1 if info is not None else 0)
        if info is not None:
            put("opendmtq_cache_memory_bytes", info["memory"])
            if info["keys"] is not None:
                put("opendmtq_cache_keys", info["keys"])
    for part, size in (sizes or {}).items():
        put("opendmtq_data_size_bytes", int(size), (part,))
    for volume, path in (folders if folders is not None else _volumes()).items():
        try:
            put("opendmtq_data_free_bytes", shutil.disk_usage(path).free, (volume,))
        except OSError:
            pass
    for kind, (at, size) in _newest_backups(os.environ.get("OPENDMTQ_BACKUPS", "")).items():
        put("opendmtq_backup_last_timestamp_seconds", at, (kind,))
        put("opendmtq_backup_last_size_bytes", size, (kind,))
    return g


def _database_kind(database):
    """The database's kind for build_info: sqlite, mysql, mariadb, postgres, or none."""
    if database is None:
        return "none"
    try:
        dialect = database().dialect
    except Exception:  # noqa: BLE001 - a database that cannot say
        return "none"
    return {"pgsql": "postgres"}.get(dialect, dialect) if dialect in ("sqlite", "mysql", "mariadb", "pgsql") else "none"


def _collect_database(put, database, now):
    """The database's gauges, each from its own statement, so that one the schema does not have yet leaves the others."""
    try:
        db = database()
        db.value("SELECT 1")
        put("opendmtq_db_up", 1)
    except Exception:  # noqa: BLE001 - a database that does not answer is the figure
        put("opendmtq_db_up", 0)
        return

    def one(fn):
        try:
            fn()
        except Exception:  # noqa: BLE001 - a figure this database cannot give is left out
            pass

    one(lambda: put("opendmtq_db_size_bytes", int(db.size())))
    one(lambda: put("opendmtq_db_schema_version", db.schema_version()))
    one(lambda: put("opendmtq_players", int(db.value(
        "SELECT COUNT(*) FROM (SELECT DISTINCT CAST(guid AS INTEGER) AS g FROM Member WHERE udid IS NOT ? AND guid IS NOT NULL) AS p",
        (CHECK_UDID,)) or 0)))

    def signed_in():
        # The check account's own sign-ins are never a player's.
        check = {int(r[0]) for r in db.rows("SELECT CAST(guid AS INTEGER) FROM Member WHERE udid = ? AND guid IS NOT NULL",
                                            (CHECK_UDID,))}
        guids = {int(r[0]) for r in db.rows("SELECT DISTINCT guid FROM SignIn WHERE at >= ? AND guid IS NOT NULL",
                                            (now - SIGNED_IN,))}
        put("opendmtq_players_signed_in", len(guids - check))

    one(signed_in)
    one(lambda: put("opendmtq_players_in_song", int(db.value(
        "SELECT COUNT(*) FROM LiveSwitch WHERE playing = 1 AND play_at >= ?", (now - SONG_MAX,)) or 0)))
    one(lambda: put("opendmtq_broadcasts_on_air", int(db.value(
        "SELECT COUNT(*) FROM LiveSwitch WHERE stream_at >= ?", (now - ON_AIR,)) or 0)))

    def queue():
        found = {r[0]: int(r[1]) for r in db.rows(
            "SELECT state, COUNT(*) FROM WebhookMessage WHERE state IN ('waiting', 'sending', 'failed') GROUP BY state")}
        for state in ("waiting", "sending", "failed"):
            put("opendmtq_webhook_messages", found.get(state, 0), (state,))

    one(queue)

    def jobs():
        found = {r[0]: int(r[1]) for r in db.rows("SELECT kind, COUNT(*) FROM Job WHERE state = 'running' GROUP BY kind")}
        for kind in ("import", "build", "backup", "restore", "move", "repair", "delete"):
            put("opendmtq_jobs_running", found.get(kind, 0), (kind,))

    one(jobs)


def _volumes():
    """The folders whose free space the figures give, as the environment names them (those that are there)."""
    db = os.environ.get("OPENDMTQ_DB", "")
    folders = {"state": os.path.dirname(db) if db else "", "backups": os.environ.get("OPENDMTQ_BACKUPS", ""),
               "custom": os.environ.get("OPENDMTQ_CUSTOM", ""), "apk": os.environ.get("OPENDMTQ_APK", "")}
    return {k: v for k, v in folders.items() if v and os.path.isdir(v)}


# The part of a backup's name that says it holds another server's data (server_data.OTHER_SERVER, not imported: this
# module stays one the data layer can import).
OTHER_SERVER = "-before-replace"


def _newest_backups(folder):
    """The newest backup of each kind in folder (auto: the daily one; hand: every other), as (time, size). Another
    server's data kept before a move replaced it is no backup of this server's: it counts as neither."""
    newest = {}
    try:
        names = os.listdir(folder) if folder else []
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".tar.gz") or OTHER_SERVER in name:
            continue
        kind = "auto" if name.endswith("-auto.tar.gz") else "hand"
        try:
            st = os.stat(os.path.join(folder, name))
        except OSError:
            continue
        if kind not in newest or st.st_mtime > newest[kind][0]:
            newest[kind] = (int(st.st_mtime), int(st.st_size))
    return newest


# ---------------------------------------------------------------------------------------------------------- the text


def number(v):
    """A number as both languages write it: an integer as it is, a real in its shortest exact form with a point (1.0)."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    f = float(v)
    if f != f:
        return "NaN"
    if f in (float("inf"), float("-inf")):
        return "+Inf" if f > 0 else "-Inf"
    # repr writes a float's shortest exact form with ".0" for a whole one, as PHP's var_export does; both write an
    # exponent for some (1e-06 here, 1.0E-6 there), which goes into plain decimals, so that one text comes of both.
    return plain(repr(f))


def plain(text):
    """A number's shortest form without its exponent: 1e-06 is 0.000001, 1e+20 is 100000000000000000000.0."""
    m = re.match(r"(-?)([0-9]+)(?:\.([0-9]*))?[eE]([-+]?[0-9]+)\Z", text)
    if not m:
        return text
    sign, whole, fraction, exp = m.group(1), m.group(2), m.group(3) or "", int(m.group(4))
    digits = whole + fraction
    # Where the point goes in the digits once the exponent is applied.
    point = len(whole) + exp
    if point <= 0:
        out = "0." + "0" * -point + digits
    elif point >= len(digits):
        out = digits + "0" * (point - len(digits)) + ".0"
    else:
        out = digits[:point] + "." + digits[point:]
    # No zeros at either end that say nothing (one digit stays on each side of the point).
    out = out.lstrip("0")
    out = "0" + out if out == "" or out[0] == "." else out
    out = out.rstrip("0")
    return sign + (out + "0" if out.endswith(".") else out)


def _escape_value(v):
    """A label's value as the format writes it: backslash, quote and line end escaped."""
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _labels(names, values, more=()):
    """{a="x",b="y"} from the label names and values (and any more, such as le), or '' when there are none."""
    pairs = [f'{n}="{_escape_value(str(v))}"' for n, v in zip(names, values)] + [f'{n}="{_escape_value(v)}"' for n, v in more]
    return "{" + ",".join(pairs) + "}" if pairs else ""


def render(gauges=None, open_metrics=False):
    """The text a scraper reads: every metric of the registry with its help and type, this process's counters,
    histograms and its own gauges, and gauges (collect()'s), in Prometheus' text format or OpenMetrics'."""
    r = registry()
    with _lock:
        counters = dict(_counters)
        histograms = {k: ([*v[0]], v[1]) for k, v in _histograms.items()}
        own = dict(_gauges)
    out = []
    for m in r["metrics"]:
        name = m["name"]
        names = [label for label, _ in m["labels"]]
        family = name[:-6] if open_metrics and m["type"] == "counter" and name.endswith("_total") else name
        out.append(f"# HELP {family} " + m["help"].replace("\\", "\\\\").replace("\n", "\\n"))
        out.append(f"# TYPE {family} {m['type']}")
        if m["type"] == "histogram":
            bounds = r["buckets"][m["buckets"]]
            for (n, values), (counts, total) in sorted((k, v) for k, v in histograms.items() if k[0] == name):
                cum = 0
                for i, le in enumerate(bounds):
                    cum += counts[i]
                    out.append(f"{name}_bucket{_labels(names, values, [('le', number(float(le)))])} {cum}")
                cum += counts[len(bounds)]
                out.append(f"{name}_bucket{_labels(names, values, [('le', '+Inf')])} {cum}")
                out.append(f"{name}_sum{_labels(names, values)} {number(total / 1e6)}")
                out.append(f"{name}_count{_labels(names, values)} {cum}")
        else:
            series = {values: v for (n, values), v in counters.items() if n == name}
            series.update({values: v for (n, values), v in own.items() if n == name})
            for values, value in (gauges or {}).get(name, []):
                series[tuple(values)] = value
            for values in sorted(series):
                out.append(f"{name}{_labels(names, values)} {number(series[values])}")
    if open_metrics:
        out.append("# EOF")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------------------------- who reads


def private(address):
    """A private address of the local network: 10/8, 172.16/12, 192.168/16, link-local, IPv6's unique local and
    link-local (an IPv4 address written as IPv6 is read as the IPv4 address it is)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.version == 4:
        return any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
    return any(ip in ipaddress.ip_network(n) for n in ("fc00::/7", "fe80::/10"))


def loopback(address):
    """The server PC's own visit by its address: loopback (an IPv4 address written as IPv6 too)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def allowed(setting, remote_addr, headers, token_works):
    """Whether a scrape may read the figures, the PHP rule (server/game/src/data/metrics.php allowed()): a token that
    reads figures always may; without one, METRICS_FROM says who: local (loopback), lan (and private addresses), token
    (nobody without a token); a visit a proxy passed on is never local nor the network's. (True, 200, "") or (False,
    401 | 403, why). headers: a mapping with case-free lookups (Flask's, or a dict of title-cased names);
    token_works: fn(token) -> bool."""
    auth = headers.get("Authorization", "") or ""
    m = re.match(r"Bearer\s+(\S+)\s*\Z", auth, re.I)
    if m:
        # A token sent is a token checked: a wrong or revoked one is refused even where the address would do.
        return (True, 200, "") if token_works(m.group(1)) else (False, 401, "token")
    forwarded = any(headers.get(h) for h in FORWARDED)
    local = not forwarded and loopback(remote_addr)
    lan = not forwarded and (local or private(remote_addr))
    ok = {"local": local, "token": False}.get(setting, lan)
    return (True, 200, "") if ok else (False, 401 if setting == "token" else 403, "not_local")


def signed(header, key, now=None):
    """True when header (X-OpenDMTQ-Internal: <time>:<hex HMAC-SHA256 of "metrics:<time>" by the internal key>) was made
    by a part of this server within SIGNED_SECONDS."""
    if not header or not key:
        return False
    m = re.match(r"([0-9]{1,12}):([0-9a-f]{64})\Z", header.strip())
    if not m:
        return False
    when = int(m.group(1))
    if abs((time.time() if now is None else now) - when) > SIGNED_SECONDS:
        return False
    want = hmac.new(key.encode("utf-8"), f"metrics:{when}".encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, m.group(2))


def setting(name, default, database=None):
    """A behaviour setting (DESIGN.md 4.2): the environment, then the database (ServerState: name = the setting's key,
    value = its JSON text), then default."""
    value = os.environ.get(name, "").strip()
    if value:
        return value.lower()
    if database is not None:
        try:
            raw = database().value("SELECT value FROM ServerState WHERE name = ?", (name,))
            kept = json.loads(raw) if isinstance(raw, str) else None
            if isinstance(kept, str) and kept:
                return kept.lower()
        except Exception:  # noqa: BLE001 - not prepared yet, or not answering: the default
            pass
    return default


def internal_key(database):
    """The server's internal key (ServerKey's internal row, made with the database by the migrations; made here by
    insert-if-absent and read back only where a database lacks it: every part and replica takes the winner's), as the PHP
    layer reads it; '' when the database cannot give it."""
    try:
        db = database()
        key = db.value("SELECT secret FROM ServerKey WHERE name = 'internal'")
        if not isinstance(key, str) or not key:
            db.execute("INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (?, ?, ?)",
                       ("internal", os.urandom(32).hex(), int(time.time())))
            key = db.value("SELECT secret FROM ServerKey WHERE name = 'internal'")
        return key if isinstance(key, str) else ""
    except Exception:  # noqa: BLE001 - a database that cannot say signs nothing
        return ""


def token_works(sent):
    """True when sent is an API token of this server that reads figures and works now (the API's own check:
    admin/tokens.py)."""
    if not TOKEN.match(sent or ""):
        return False
    try:
        from .admin import tokens
        row = tokens.check(sent)
    except Exception:  # noqa: BLE001 - a database that cannot say: no token works now
        return False
    return bool(row and row.get("works") and row.get("scope") in READING_SCOPES)


def sign(key, now=None):
    """The X-OpenDMTQ-Internal header's value a part of this server sends with the internal key."""
    when = int(time.time() if now is None else now)
    return f"{when}:" + hmac.new(key.encode("utf-8"), f"metrics:{when}".encode("ascii"), hashlib.sha256).hexdigest()


def fetch(url, key, timeout=1.0):
    """Another part's figures in Prometheus' text format, signed with the internal key (the worker's look at the server's
    /opendmtq/metrics on one PC, which then gives that Apache's own figures): the text, or None when it does not answer
    in time or refuses."""
    if not key:
        return None
    request = urllib.request.Request(url, headers={"X-OpenDMTQ-Internal": sign(key), "Accept": "text/plain"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace") if r.status == 200 else None
    except (OSError, ValueError):
        return None


def figures(text):
    """A text in Prometheus' format as {series (name{labels}): value}."""
    out = {}
    for line in (text or "").splitlines():
        if not line or line.startswith("#"):
            continue
        series, _, value = line.rpartition(" ")
        try:
            out[series] = float(value)
        except ValueError:
            continue
    return out


def cache_looks(text):
    """The cache's looks in a text of figures: (hits, misses) of its gets, every part's together."""
    hits = misses = 0.0
    for series, value in figures(text).items():
        if series.startswith("opendmtq_cache_requests_total{") and 'op="get"' in series:
            if 'outcome="hit"' in series:
                hits += value
            elif 'outcome="miss"' in series:
                misses += value
    return hits, misses


class Looks:
    """The cache's looks of the last hour, for the Cache group ("{rate} % of {n} looks in the last hour"): the totals of
    gets that hit and missed, noted every minute or so by whoever looks (the worker's loop, from the server's figures and
    its own), and the hour's share of hits worked out from them. A total that went down is a counter that started again
    (a restart): what it holds then is all new."""

    def __init__(self, hour=3600):
        self.hour = hour
        self.samples = collections.deque()
        self.lock = threading.Lock()

    def note(self, hits, misses, now=None):
        """The totals now."""
        now = time.time() if now is None else now
        with self.lock:
            self.samples.append((now, float(hits), float(misses)))
            # One sample from before the hour stays, as the hour's start.
            while len(self.samples) > 2 and self.samples[1][0] <= now - self.hour:
                self.samples.popleft()

    def last_hour(self, now=None):
        """(the share of hits in percent, the looks) over the last hour; (None, 0) before two notes or with no look."""
        now = time.time() if now is None else now
        with self.lock:
            kept = [s for s in self.samples if s[0] >= now - self.hour - 1e-9]
            older = [s for s in self.samples if s[0] < now - self.hour]
            if older:
                kept.insert(0, older[-1])
        hits = misses = 0.0
        for (_, h0, m0), (_, h1, m1) in zip(kept, kept[1:]):
            hits += h1 - h0 if h1 >= h0 else h1
            misses += m1 - m0 if m1 >= m0 else m1
        looks = hits + misses
        return (round(100.0 * hits / looks, 1) if looks else None), int(looks)


def answer(remote_addr, headers, database=None, cache=None, sizes=None, check_token=None, key=None):
    """One scrape of this process's figures (the admin service's /opendmtq/admin/metrics, the worker's :8001/metrics):
    (status, [(header, value)], body). 404 while METRICS is off, and for a visit the server's proxy passed on (the
    figures never go through the admin pages' address); the one-PC scrape signed with the internal key may always read
    them; else allowed()'s rule. database, cache, sizes: as collect()'s; check_token: fn(token) -> bool (token_works by
    default); key: the internal key (internal_key(database) by default)."""
    plain = [("Content-Type", "text/plain; charset=utf-8"), ("Cache-Control", "no-store")]
    if setting("METRICS", "on", database) == "off" or headers.get(PROXIED):
        return 404, plain, "Not Found\n"
    internal = headers.get("X-OpenDMTQ-Internal", "")
    if not (internal and signed(internal, key if key is not None else internal_key(database) if database else "")):
        ok, status, why = allowed(setting("METRICS_FROM", "lan", database), remote_addr, headers,
                                  check_token or token_works)
        if not ok:
            if status == 401:
                return 401, plain + [("WWW-Authenticate", 'Bearer realm="OpenDMTQ figures"')], \
                    ("This server's figures are read with an API token that reads figures.\n"
                     "이 서버의 지표는 지표를 읽는 API 토큰으로 읽습니다.\n")
            return 403, plain, ("This server's figures are read on its own network, or with an API token that reads figures.\n"
                                "이 서버의 지표는 이 서버의 네트워크에서 읽거나, 지표를 읽는 API 토큰으로 읽습니다.\n")
    open_metrics = "application/openmetrics-text" in (headers.get("Accept", "") or "")
    body = render(collect(database, cache, sizes), open_metrics)
    kind = "application/openmetrics-text; version=1.0.0; charset=utf-8" if open_metrics else \
        "text/plain; version=0.0.4; charset=utf-8"
    return 200, [("Content-Type", kind), ("Cache-Control", "no-store")], body
