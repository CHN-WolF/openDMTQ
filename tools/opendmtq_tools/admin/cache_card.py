"""The Settings card's Cache group (DESIGN 10.3, DB-MSA decisions 12 and 16): none, or a Redis-protocol store (Valkey,
Redis) the server's parts share, as rows (its kind and version, where it is, its key prefix, its encryption with the
authority and client certificate in use, the share of looks found in it over the last hour, its memory and keys), its
state, a test of it or of another, a store used (tested, written to .env, the server started again with it), the cache
stopped, and the cache emptied (nothing is lost: the database is the only truth). Changes are made where these pages
keep .env (a host install, the Windows bundle); elsewhere the group names the command. Each action has its API route
(the handlers below) and its command line twin (./opendmtq cache, cache test, cache use, cache off, cache empty).
"""

import importlib.util
import os
import urllib.parse

from ..data import cache as data_cache
from . import api, core, database_card, lifecycle, settings, setup
from .core import Refused, changed, t, tp

# The cache's settings, as .env and the environment name them (data/cache.py NAMES).
KEYS = data_cache.NAMES
# The encryption modes of a store in the order a person reads them (no "prefer": a store is TLS or not); off is the
# default (redis://).
TLS_WORDS = {"off": "db.tls_off", "on": "db.tls_on", "verify": "db.tls_verify"}
TLS_DEFAULT = "off"
# The store's kinds as the Kind row names them.
SERVERS = {"valkey": "Valkey", "redis": "Redis"}
# The default port and prefix, written in no address that keeps them.
PORT = 6379


# ------------------------------------------------------------------------------------------------ the words

def why_words(why, detail="", s=None):
    """A store's reason in the page's words: the database's where they are the same (refused, name, timeout,
    certificate, the client certificate's, the password's files, an address that is none), the cache's own otherwise;
    none (no cache is set) as the group's own state says it."""
    if why == "none":
        return t("cache.state_none")
    own = {"tls": "cache.why_tls", "permission": "cache.why_permission", "busy": "cache.why_busy",
           "full": "cache.why_full", "redis": "cache.why_redis"}
    if why in own:
        return t(own[why])
    where = {"address": f"{getattr(s, 'host', '')}:{getattr(s, 'port', '')}", "host": getattr(s, "host", ""),
             "seconds": getattr(s, "connect_timeout", 0.05)}
    if why == "read_only":
        return t("db.why_read_only")
    return database_card.why_words(why or "other", detail, where)


# ------------------------------------------------------------------------------------------------ a look at it

def current():
    """The cache this process's environment names: (CacheSettings, None), or (None, the CacheSettingsError of a CACHE_URL
    that names nothing usable)."""
    try:
        return data_cache.from_environment(), None
    except data_cache.CacheSettingsError as e:
        return None, e


def looks_of_the_hour():
    """The cache's looks over the last hour, from the worker's minute (worker.LOOKS, where the worker runs inside these
    pages' service): (rate or None, looks), or None where nothing counts them in this process."""
    if importlib.util.find_spec(f"{__package__.rsplit('.', 1)[0]}.worker") is None:
        return None
    from .. import worker
    looks = getattr(worker, "LOOKS", None)
    return looks.last_hour() if looks is not None else None


def look():
    """The cache as the group shows it: its settings (never a password), state (none, ok, down), why it cannot be
    reached, and the store's own answer (server, version, memory, max_memory, keys)."""
    s, error = current()
    if error is not None:
        return {"state": "down", "why": error.why, "detail": str(error), "kind": "redis", "shown": "", "info": None}
    out = {"kind": s.kind, "shown": s.shown(), "host": s.host, "port": s.port, "db": s.db, "user": s.user,
           "prefix": s.prefix, "tls": s.tls, "ca": s.ca, "cert": s.cert, "key": s.key,
           "password_from": s.password_from, "key_password_from": s.key_password_from, "info": None, "why": None,
           "detail": ""}
    if s.kind == "none":
        out["state"] = "none"
        return out
    # The store's own INFO through a handle of this look's (a look writes nothing there: the Test does): None when it
    # cannot be asked, with the reason the cache's layer gives.
    cache = data_cache.Cache(s, db_id="pages")
    try:
        info = cache.info()
        why = cache.why()
    finally:
        cache.close()
    if info is None:
        out.update({"state": "down", "why": why or "other"})
        return out
    out.update({"state": "ok", "server": info.get("server"), "version": info.get("version"), "info": info})
    return out


def state_words(look_):
    """The heading's line of state, and its lamp."""
    if look_["state"] == "none":
        return t("cache.state_none"), "off"
    if look_["state"] == "ok":
        return t("cache.state_ok"), "on"
    return t("cache.state_down", why=why_words(look_.get("why"), look_.get("detail", ""), current()[0])), "bad"


# The store's check items in the order a connection goes through them, each with the reasons that stop it there.
CHECK_STEPS = (("reach", ("refused", "name", "timeout", "redis", "other", "none")),
               ("tls", ("tls", "certificate", "ca", "client_cert", "client_cert_refused", "client_cert_needed")),
               ("login", ("login", "permission", "password_file", "key_password_file")),
               ("version", ("busy", "full", "read_only")))


def tile(look_):
    """The Cache tile on the overview: one sentence of what is in use, at most two facts (the last hour's hit rate, its
    memory)."""
    if look_["state"] == "none":
        return {"sentence": t("cache.tile_none"), "facts": []}
    server = SERVERS.get(look_.get("server"), look_.get("server") or "Redis")
    named = f"{server} {look_.get('version', '')}".strip() if look_.get("server") else server
    facts = []
    hour = looks_of_the_hour()
    if hour is not None and hour[0] is not None:
        facts.append(t("cache.fact_hits", rate=hour[0]))
    info = look_.get("info") or {}
    if info.get("memory") is not None:
        facts.append(t("cache.fact_memory", used=core.human(info.get("memory") or 0)))
    return {"sentence": t("cache.tile_server", server=named, address=look_.get("shown", "")), "facts": facts[:2]}


def checklist(out, s):
    """A store's test as the flow's check shows it, item by item (database_card.checklist's form): each item before the
    one the reason stops at passed, that one says why, the rest were not reached."""
    why = out.get("why")
    stop = None if out.get("ok") else next((i for i, (_, reasons) in enumerate(CHECK_STEPS) if why in reasons), 0)
    facts = {"reach": t("db.check_ms", ms=out.get("ms")) if out.get("ms") is not None else "",
             "tls": t(TLS_WORDS.get(getattr(s, "tls", "off"), "db.tls_off")),
             "login": t("db.check_as", user=s.user) if getattr(s, "user", "") else "",
             "version": f"{SERVERS.get(out.get('server'), out.get('server') or '')} {out.get('version') or ''}".strip()}
    items = []
    for i, (key, _) in enumerate(CHECK_STEPS):
        if stop is None or i < stop:
            state, note = "ok", facts[key]
        elif i == stop:
            state, note = "bad", why_words(why, out.get("detail", ""), s)
        else:
            state, note = "skip", ""
        items.append({"key": key, "label": t(database_card.CHECK_LABELS[key]), "state": state, "note": str(note)})
    return items


def commands():
    """The commands that change the cache where these pages do not: the install's command line, or the chart's values."""
    if settings.install_kind() == "kubernetes":
        release, ns = lifecycle.kube_names()
        return [f"helm upgrade {release} <chart> -n {ns} --reuse-values --set cache.url=redis://<address>:6379/0 "
                "--set cache.existingSecret=<secret>"]
    cli = settings.command_line()
    return [f"{cli} cache use redis://<address>:6379/0", f"{cli} cache off"]


def view():
    """The Cache group as the card shows it: the heading, its rows, and what the pages offer here."""
    file_values = settings.env_file_values()
    look_ = look()
    words, lamp = state_words(look_)
    source = settings.source_cell(settings.outer_source("CACHE_URL", file_values) or "default")
    rows = []

    def row(label, value, note="", bad=False, where=source):
        rows.append({"label": t(label), "value": value, "source": where, "note": note, "bad": bad})

    if look_["state"] != "none" and look_.get("shown"):
        if look_.get("server"):
            row("cache.kind", t("cache.kind_value", server=SERVERS.get(look_["server"], look_["server"]),
                                version=look_.get("version", "")))
        row("cache.where", look_["shown"])
        row("cache.prefix", look_.get("prefix", ""))
        row("db.tls", t(TLS_WORDS.get(look_.get("tls"), "db.tls_off")))
        if look_.get("ca"):
            c = settings.cert_line(look_["ca"])
            row("set.row_ca", c["words"], c["fingerprint"], c["bad"])
        if look_.get("cert"):
            c = settings.cert_line(look_["cert"])
            row("cache.field_cert", c["words"], c["fingerprint"], c["bad"])
        pw_where = settings.outer_source("CACHE_PASSWORD_FILE" if look_.get("password_from") == "file" else "CACHE_PASSWORD",
                                         file_values)
        row("cache.field_password", settings.secret_words(look_.get("password_from", ""),
                                                          os.environ.get("CACHE_PASSWORD_FILE") or
                                                          file_values.get("CACHE_PASSWORD_FILE", "")),
            where=settings.source_cell(pw_where) if pw_where else source)
        hour = looks_of_the_hour()
        if hour is not None:
            rate, n = hour
            row("cache.hits", t("cache.hits_value", rate=rate, n=f"{n:,}") if rate is not None else t("cache.hits_none"),
                where="")
        info = look_.get("info") or {}
        if info:
            used = core.human(info.get("memory") or 0)
            row("cache.memory", t("cache.memory_value", used=used, max=core.human(info["max_memory"]))
                if info.get("max_memory") else t("cache.memory_value_nomax", used=used), where="")
            if info.get("keys") is not None:
                row("cache.keys", t("cache.keys_value", n=f"{info['keys']:,}"), where="")
    fixed = next((k for k in KEYS if settings.outer_source(k, file_values) in ("env", "helm")), None)
    here = settings.pages_write_env() and fixed is None
    where = settings.source_words(settings.outer_source(fixed, file_values) if fixed else
                                  ("helm" if settings.install_kind() == "kubernetes" else "env_file"))
    return {"look": look_, "state": words, "lamp": lamp, "rows": rows, "here": here, "set": look_["state"] != "none",
            "by_words": t("cache.by_helm") if settings.install_kind() == "kubernetes" else t("cache.by_command", where=where),
            "commands": commands(), "tls_choices": [(k, t(w)) for k, w in TLS_WORDS.items()], "tls_default": TLS_DEFAULT,
            "form": {"host": look_.get("host", ""), "port": look_.get("port") or PORT, "db": look_.get("db", 0),
                     "user": look_.get("user", ""), "prefix": look_.get("prefix") or data_cache.DEFAULT_PREFIX,
                     "tls": look_.get("tls") or "off", "ca": look_.get("ca", ""), "cert": look_.get("cert", ""),
                     "key": look_.get("key", "")},
            "tile": tile(look_)}


# ------------------------------------------------------------------------------------------------ an address

def url_of(s):
    """CACHE_URL for settings s: rediss:// for TLS (tls=on where its certificate is not checked), the ACL user, the
    address, the database number, and each option that is not its default; never a password."""
    scheme = "redis" if s.tls == "off" else "rediss"
    user = urllib.parse.quote(s.user, safe="") + "@" if s.user else ""
    host = f"[{s.host}]" if ":" in s.host else s.host
    url = f"{scheme}://{user}{host}:{s.port}/{s.db}"
    options = []
    if s.tls == "on":
        options.append(("tls", "on"))
    if s.prefix and s.prefix != data_cache.DEFAULT_PREFIX:
        options.append(("prefix", s.prefix))
    for name in ("ca", "cert", "key"):
        if getattr(s, name, ""):
            options.append((name, getattr(s, name)))
    if options:
        url += "?" + "&".join(f"{k}={urllib.parse.quote(str(v), safe='/:._-~')}" for k, v in options)
    return url


def target_from_form(form, files):
    """The store a Use or Change form (or the API's body) names: the whole address (url), else its fields (host, port,
    db, user, prefix, tls), its authority, client certificate and key (an upload or a path), the key's password and the
    password. Returns (settings, password, key_password)."""
    url = str(form.get("url") or "").strip()
    password = form.get("password") or None
    key_password = form.get("key_password") or None
    if not url:
        host = str(form.get("host") or "").strip()
        port = str(form.get("port") or "").strip() or str(PORT)
        db = str(form.get("db") or "").strip() or "0"
        user = str(form.get("user") or "").strip()
        tls = str(form.get("tls") or "off").strip()
        if tls not in TLS_WORDS:
            raise Refused(400, "bad_field", t("db.why_url", detail=f"tls: {tls}"))
        prefix = str(form.get("prefix") or "").strip()
        address = f"[{host}]" if ":" in host else host
        account = urllib.parse.quote(user, safe="") + "@" if user else ""
        url = f"{'redis' if tls == 'off' else 'rediss'}://{account}{address}:{port}/{db}"
        options = [("tls", "on")] if tls == "on" else []
        if prefix:
            options.append(("prefix", prefix))
        if options:
            url += "?" + "&".join(f"{k}={urllib.parse.quote(v, safe='/:._-~')}" for k, v in options)
    try:
        s = data_cache.parse(url, password=password, key_password=key_password)
    except data_cache.CacheSettingsError as e:
        raise Refused(400, "bad_address", t("db.why_url", detail=str(e))) from e
    if s.kind == "none":
        raise Refused(400, "bad_address", t("db.why_url", detail="CACHE_URL"))
    for field in ("ca", "cert", "key"):
        path = settings.pem_from_form(form, files, field, "key" if field == "key" else "cert", f"cache-{field}")
        if path:
            setattr(s, field, path)
    if s.cert and s.tls == "off":
        raise Refused(400, "bad_pem", t("set.pem_pair"))
    settings.check_pair(s.cert, s.key, s.key_password)
    return s, password, key_password


# ------------------------------------------------------------------------------------------------ the actions

def test(target=None):
    """The group's Test: the server's own cache (target None) or another answers (data/cache.py test). {"ok", "why",
    "ms", "server", "version", "words"}."""
    s = target
    if s is None:
        s, error = current()
        if error is not None:
            return {"ok": False, "why": error.why, "detail": str(error),
                    "words": t("cache.test_failed", why=why_words(error.why, str(error)))}
        if s.kind == "none":
            # No cache to test: the group's own words for that.
            return {"ok": False, "why": "none", "detail": "", "words": t("cache.state_none")}
    out = data_cache.test(s)
    if out.get("ok"):
        out["words"] = t("cache.tested", ms=out.get("ms"), server=SERVERS.get(out.get("server"), out.get("server", "")),
                         version=out.get("version", ""))
    else:
        out["words"] = t("cache.test_failed", why=why_words(out.get("why"), out.get("detail", ""), s))
    return out


def refuse_unless_here():
    """Refused (409 by_command, with the command) where these pages do not keep the cache's settings."""
    v = view()
    if not v["here"]:
        raise Refused(409, "by_command", v["by_words"] + " " + " / ".join(v["commands"]),
                      message="These pages do not change the cache on this install: " + " / ".join(v["commands"]))


def typed_store(form, files):
    """The store a Use or Change form names (target_from_form), with the passwords set now where it is the same store
    reached another way (its prefix, its encryption) and none is typed, as the database's Change keeps its own; another
    store takes only what its form gives. Returns (settings, password, key_password, keep_password, keep_key_password)."""
    s, password, key_password = target_from_form(form, files)
    now, _ = current()
    same = now is not None and now.kind != "none" and (now.host, now.port) == (s.host, s.port)
    keep_password = same and not password and s.password_from != "url" and bool(now.password)
    keep_key_password = same and not key_password and bool(now.key_password)
    if keep_password:
        s.password = now.password
    if keep_key_password:
        s.key_password = now.key_password
    return s, password, key_password, keep_password, keep_key_password


def use(form, files):
    """Use (or Change) the cache: the store tested, then in .env (its password and its key's password each in a file of
    data/secrets, never in .env), and the server started again. Refused where the command line does it, and when the
    store does not answer (nothing changed). Returns the words of what it did."""
    refuse_unless_here()
    s, password, key_password, keep_password, keep_key_password = typed_store(form, files)
    out = test(s)
    if not out.get("ok"):
        raise Refused(409, "cache_unreachable", t("cache.not_used", why=why_words(out.get("why"), out.get("detail", ""), s)))
    updates = {"CACHE_URL": url_of(s)}
    # A password typed (or in the address) goes into a file of its own; with none, nothing names one, but the one kept.
    password = password or (s.password if s.password_from == "url" else None)
    if password:
        # Named from the install's folder, as the database's (settings.env_path).
        updates["CACHE_PASSWORD_FILE"] = settings.env_path(settings.keep_secret("cache-password", (password + "\n").encode()))
        updates["CACHE_PASSWORD"] = ""
    elif not keep_password:
        updates.update({"CACHE_PASSWORD_FILE": "", "CACHE_PASSWORD": ""})
    if key_password:
        updates["CACHE_KEY_PASSWORD_FILE"] = settings.env_path(settings.keep_secret("cache-key-password",
                                                                                    (key_password + "\n").encode()))
        updates["CACHE_KEY_PASSWORD"] = ""
    elif not keep_key_password:
        updates.update({"CACHE_KEY_PASSWORD_FILE": "", "CACHE_KEY_PASSWORD": ""})
    setup.save_env(updates)
    changed("server_settings:cache", s.shown())
    database_card.restart_soon()
    return t("cache.used", address=s.shown())


def stop():
    """Stop using the cache: CACHE_URL and its passwords taken out of .env, and the server started again. Refused where
    the command line does it. Returns the words of what it did."""
    refuse_unless_here()
    setup.save_env({k: "" for k in KEYS})
    changed("server_settings:cache", "none")
    database_card.restart_soon()
    return t("cache.unused")


def empty():
    """Every key under this server's prefix gone (SCAN and UNLINK): (True, the words with how many), or (False, why)."""
    s, error = current()
    if error is None and s is not None and s.kind == "none":
        # No cache to empty: the group's own words for that.
        return False, t("cache.state_none")
    if error is not None or s is None:
        return False, t("cache.not_emptied", why=why_words(error.why if error is not None else "other", str(error or "")))
    cache = data_cache.Cache(s, db_id="pages")
    try:
        n = cache.empty()
        why = cache.why()
    finally:
        cache.close()
    if n is None:
        return False, t("cache.not_emptied", why=why_words(why or "other", ""))
    changed("server_settings:cache-empty", f"{n}")
    return True, t("cache.emptied", n=f"{n:,}")


# ------------------------------------------------------------------------------------------------ the API

def form_of(args):
    """The API's body as the page's form names its fields."""
    out = {}
    for key, value in args.items():
        if key in ("ca", "cert", "key"):
            out[key + "_path"] = value or ""
        elif value is not None:
            out[key] = str(value)
    return out


@api.handler
def server_cache_get(args):
    """The cache as the Cache group shows it."""
    look_ = look()
    out = {k: look_.get(k) for k in ("kind", "shown", "host", "port", "db", "user", "prefix", "tls", "ca", "cert", "key",
                                     "password_from", "state", "why", "server", "version")}
    out["why_words"] = core.plain(why_words(look_.get("why"), look_.get("detail", ""), current()[0])) if look_.get("why") else None
    info = look_.get("info") or {}
    out.update({"memory": info.get("memory"), "max_memory": info.get("max_memory"), "keys": info.get("keys")})
    hour = looks_of_the_hour()
    out["hits_last_hour"] = {"rate": hour[0], "looks": hour[1]} if hour else None
    out["source"] = settings.outer_source("CACHE_URL") or "default"
    out["may_change"] = view()["here"]
    return out


@api.handler
def server_cache_test(args):
    """A test of the server's cache, or of another."""
    if args.get("url"):
        s, _, _ = target_from_form(form_of(args), None)
        out = test(s)
    else:
        out = test(None)
    return {"ok": bool(out.get("ok")), "why": out.get("why"), "message": core.plain(out["words"]), "ms": out.get("ms"),
            "server": out.get("server"), "version": out.get("version")}


@api.handler
def server_cache_put(args):
    """A cache used, tested first; the server restarts."""
    return {"message": core.plain(use(form_of(args), None)), "restarting": True}, 202


@api.handler
def server_cache_delete(args):
    """No cache from now on; the server restarts."""
    return {"message": core.plain(stop()), "restarting": True}, 202


@api.handler
def server_cache_empty(args):
    """The cache emptied."""
    ok, words = empty()
    if not ok:
        raise Refused(409, "cache_unreachable", words)
    return {"message": core.plain(words)}
