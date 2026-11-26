"""The admin service's own addresses for what runs it (DESIGN 6.3, 8.1), no sign-in: /opendmtq/admin/health (it answers),
/opendmtq/admin/ready (the database answers, at the schema's version, takes writes; the cache's state beside, which never
makes it unready) and /opendmtq/admin/metrics (this process's figures, metrics.answer: never through the server's proxy
for these pages). Every request's figures (its route, method, status, time and bytes) are counted here too."""

import json
import time

from flask import g, request

from .. import metrics, server_data
from ..data.cache import Cache
from . import core
from .core import DB_ERRORS, app, BASE, db

# How long the readiness waits for the database (seconds): a probe's answer comes well within its own limit.
READY_WAIT = 2


@app.after_request
def request_counted(response):
    """Every request in the figures: its route by its path (metrics.route_of), method, status, time and the bytes sent."""
    started = g.get("metrics_started")
    seconds = time.perf_counter() - started if started is not None else 0.0
    try:
        size = response.calculate_content_length() or 0
    except Exception:  # noqa: BLE001 - a streamed answer has no length to count
        size = 0
    metrics.http_request(metrics.route_of(request.path), request.method, response.status_code, seconds, size)
    return response


# The part this service is, in its probes' answers as the server's parts name theirs (portal/ready.php's role).
ROLE = "admin"


def cache_state():
    """The cache's state as every part's readiness says it beside its answer: {"cache": ok, down or none}, and with down
    its reason (cache_why). It never makes the service unready: the server works without its cache."""
    cache = Cache.main(database=lambda: core.ONE_SHOT)
    state = cache.state()
    return {"cache": state, "cache_why": cache.why()} if state == "down" else {"cache": state}


def readiness():
    """(ready, answer) as the probes read it, in the server's parts' form (portal/ready.php): {"ready", "role", "why"
    (database, schema_behind, schema_ahead, read_only, being_prepared) where not ready, "database" (its kind) and "schema"
    (its version) where ready, and the cache's state}."""
    answer = {"ready": False, "why": None, "role": ROLE, **cache_state()}
    if not core._prepared.is_set():
        # This service's start still prepares the database (setup-db.php --migrate-only runs or waits).
        answer["why"] = "being_prepared"
        return False, answer
    settings = core.database_settings()
    try:
        # A connection of its own with the readiness' time limit: a database that hangs answers "database", not a hang.
        with core.pool(settings.copy(connect_timeout=READY_WAIT)).connection() as con:
            version = con.schema_version()
            read_only = con.read_only()
    except DB_ERRORS:
        answer["why"] = "database"
        return False, answer
    schema = core.schema()
    if schema is not None and version != schema.version:
        answer["why"] = "schema_behind" if (version or 0) < schema.version else "schema_ahead"
        return False, answer
    if read_only:
        answer["why"] = "read_only"
        return False, answer
    answer.pop("why")
    answer.update(ready=True, database=settings.dialect, schema=version)
    return True, answer


@app.route(BASE + "/health")
def admin_health():
    """The process answers (no database asked): for liveness."""
    return app.response_class(json.dumps({"ok": True, "role": ROLE}), mimetype="application/json")


@app.route(BASE + "/ready")
def admin_ready():
    """200 while this service can serve its pages (readiness()), else 503 with why."""
    ok, answer = readiness()
    return app.response_class(json.dumps(answer), status=200 if ok else 503, mimetype="application/json")


@app.route(BASE + "/metrics")
def admin_metrics():
    """This process's figures in Prometheus' text format (metrics.answer: who may read them, METRICS, the internal key's
    signed scrape of the server on one PC). The gauges of the database and the data are this one's only where the worker
    runs inside it (one PC): a worker of its own gives them on its own port, so that nothing is counted twice."""
    from .. import worker
    inside = bool(worker._inside)
    cache = Cache.main(database=lambda: core.ONE_SHOT)
    try:
        with db() as con:
            if inside:
                # One PC: the worker's gauges are this process's, the database's, the cache's and the data's among them.
                status, headers, body = metrics.answer(
                    request.remote_addr, request.headers, database=lambda: con, cache=cache,
                    sizes={p: v["bytes"] for p, v in server_data.sizes(server_data.Layout()).items()})
            else:
                # A worker of its own gives those: this process its own figures alone, the internal key read here.
                status, headers, body = metrics.answer(request.remote_addr, request.headers,
                                                       key=metrics.internal_key(lambda: con))
    except DB_ERRORS:
        # No database: the figures this process has all the same (who may read them by the default rule).
        status, headers, body = metrics.answer(request.remote_addr, request.headers, key="")
    response = app.response_class(body, status=status)
    for name, value in headers:
        response.headers[name] = value
    return response
