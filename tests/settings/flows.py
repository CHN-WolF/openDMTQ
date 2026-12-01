"""The Settings card's flows against real servers, for tests/settings/run.sh (which starts them, and makes the restarts
the pages ask for as a host install's program makes them). The standard library only: a browser's form posts (with a
signed-in cookie, a file upload among them) and the API's routes (with an API token made as the owner makes one).

    python3 flows.py seed DATABASE   a few players, plays and an account in a new server's SQLite database
    python3 flows.py run             the flows; prints PASS and FAIL lines, exit status 1 when anything failed

At three moments the flows ask run.sh for a look in a browser (tests/settings/look.js, through the folder /look): the first
setup's other database while the server is on its file, the card on PostgreSQL with every certificate's row, and with
Valkey in use. Its lines count as the flows' own.

Reads ADMIN (the admin service's address), OWNER_PASSWORD, PASSWORD (the database accounts'), CACHE_PASSWORD, and the
servers' addresses MARIADB, POSTGRES, VALKEY. The test authority's files are under /certs (tests/data/php/tls-make.php).
"""

import html
import http.cookiejar
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ADMIN = os.environ.get("ADMIN", "")
A = ADMIN + "/opendmtq/admin"
V1 = ADMIN + "/opendmtq/api/v1"
OWNER_PASSWORD = os.environ.get("OWNER_PASSWORD", "")
PASSWORD = os.environ.get("PASSWORD", "")
CACHE_PASSWORD = os.environ.get("CACHE_PASSWORD", "")
MARIADB = os.environ.get("MARIADB", "")
POSTGRES = os.environ.get("POSTGRES", "")
VALKEY = os.environ.get("VALKEY", "")
CERTS = "/certs"
# The install's own SQLite file, as the admin service sees it (run.sh's layout).
SQLITE_FILE = "/install/data/state/dmtq.db3"
# Where run.sh takes the looks' requests and leaves their answers (none: NO_LOOK).
LOOKS = "/look"
# The tables a player's data lives in: held the same across every move (the server's own state rows change with use).
GAME_TABLES = ("Member", "Play", "PlayLog", "SiteUser", "PlayerState", "LiveSwitch", "GameSetting")

failures = []


def check(name, ok, detail=""):
    """One PASS or FAIL line; a failure's detail beside it."""
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or not detail else f": {str(detail)[:400]}"), flush=True)
    if not ok:
        failures.append(name)
    return ok


# ------------------------------------------------------------------------------------------------ the seed

def seed(path):
    """Players with names in both scripts, their bests and plays, and an account linked to one: what a move must carry."""
    con = sqlite3.connect(path)
    con.executemany("INSERT INTO Member (id, nickname, guid, udid) VALUES (?, ?, ?, ?)",
                    [(1, "민호", "1", "device-1"), (2, "Ann Lee", "2", "device-2"), (3, "유나 ", "3", "device-3")])
    # As the game writes them: the judgement in tenths of a percent (985 is 98.5 %), the marks as letters.
    con.executemany("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(101, 1, 912345, "S", "Y", "N", 985, 0), (102, 2, 700000, "A", "N", "N", 912, 1)])
    con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [(1, 101, 912345, "S", 985, 1, 1795600000, 0), (2, 102, 700000, "A", 912, 1, 1795600100, 1)])
    con.execute("INSERT INTO SiteUser (name, pass, note, created_at, guid) VALUES ('minho', 'x', 'made up', 1795600000, 1)")
    con.commit()
    con.close()


# ------------------------------------------------------------------------------------------------ a browser

class Browser:
    """A browser's look at the admin pages: a cookie jar, forms posted (multipart where a file goes with them), and the
    redirects followed."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def open(self, request, timeout=120):
        try:
            with self.opener.open(request, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace"), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), e.geturl()

    def get(self, path):
        return self.open(urllib.request.Request(A + path))

    def post(self, path, fields, files=None):
        """A form sent as a browser sends it: urlencoded, or multipart with files ({name: (filename, bytes)})."""
        if files:
            boundary = uuid.uuid4().hex
            parts = []
            for k, v in fields.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (filename, data) in files.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{filename}"\r\n'
                             f'Content-Type: application/x-pem-file\r\n\r\n'.encode() + data + b"\r\n")
            body = b"".join(parts) + f"--{boundary}--\r\n".encode()
            kind = f"multipart/form-data; boundary={boundary}"
        else:
            body = urllib.parse.urlencode(fields).encode()
            kind = "application/x-www-form-urlencoded"
        return self.open(urllib.request.Request(A + path, data=body, method="POST", headers={"Content-Type": kind}))


def look(name, *options):
    """The card in a browser as it is now (tests/settings/look.js, which run.sh runs when asked): the pages' measurers and
    the card's rules, each of its lines counted here as a flow's. Nothing where run.sh gives no folder for it."""
    if not os.path.isdir(LOOKS):
        return
    # The request, its words the look's options; run.sh answers with the lines, then marks it done.
    with open(f"{LOOKS}/{name}.request", "w", encoding="utf-8") as f:
        f.write(" ".join(options))
    for _ in range(900):
        if os.path.exists(f"{LOOKS}/{name}.done"):
            break
        time.sleep(1)
    else:
        check(f"look {name}: the browser answered", False, "nothing in 15 minutes")
        return
    with open(f"{LOOKS}/{name}.txt", encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    results = [line for line in lines if line.startswith(("PASS ", "FAIL "))]
    # A browser that did not start says so, not nothing.
    check(f"look {name}: the browser's checks ran", bool(results), "\n".join(lines[-12:]))
    for line in results:
        word, _, rest = line.partition(" ")
        check(rest, word == "PASS")


def said(page):
    """The server's words on a page: its messages (flash), as text."""
    return [html.unescape(re.sub(r"<[^>]+>", "", m)) for m in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', page, re.S)]


def text_of(page, region):
    """A part of the page (its id) as text, its tags gone."""
    m = re.search(r'id="' + re.escape(region) + r'"[^>]*>(.*?)</(?:table|div)>', page, re.S)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else ""


def api(method, path, token, body=None, raw=False):
    """A route of the API with a token: (status, its JSON or its bytes)."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": "Bearer " + token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(V1 + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as r:
            content = r.read()
            return r.status, content if raw else json.loads(content or b"{}")
    except urllib.error.HTTPError as e:
        content = e.read()
        try:
            return e.code, json.loads(content)
        except ValueError:
            return e.code, content


def instance():
    """Which process of the admin service answers now, or None while none does."""
    try:
        with urllib.request.urlopen(A + "/setup/ping", timeout=5) as r:
            return json.loads(r.read())["instance"]
    except (OSError, ValueError, KeyError):
        return None


def wait_up(seconds=120):
    """Until the admin service answers."""
    until = time.time() + seconds
    while time.time() < until:
        if instance():
            return True
        time.sleep(1)
    return False


def wait_restart(before, seconds=120):
    """Until another process than before answers, twice in a row (as the restart's page waits)."""
    until, seen = time.time() + seconds, None
    while time.time() < until:
        now = instance()
        if now and now != before and now == seen:
            return True
        seen = now if now and now != before else None
        time.sleep(1)
    return False


def csrf_of(page):
    m = re.search(r'name="csrf" value="([^"]+)"', page)
    return m.group(1) if m else ""


def sign_in(b):
    b.post("/login", {"name": "admin", "password": OWNER_PASSWORD})
    status, page, _ = b.get("/server")
    return status == 200 and 'class="set-tile"' in page


def make_token(b):
    """A write token, made on the Accounts page as the owner makes one."""
    _, page, _ = b.get("/accounts")
    _, page, _ = b.post("/accounts", {"csrf": csrf_of(page), "action": "token", "token_name": "settings flows", "scope": "write"})
    m = re.search(r'id="token-secret">([^<]+)', page)
    return m.group(1).strip() if m else ""


def server_page(b):
    status, page, _ = b.get("/server")
    return page if status == 200 else ""


def follow_job(b, job, seconds=600):
    """A job until it ends: its state and log."""
    until = time.time() + seconds
    while time.time() < until:
        status, text, _ = b.open(urllib.request.Request(f"{A}/jobs/{job}", headers={"X-Requested-With": "fetch"}))
        if status == 200:
            got = json.loads(text)
            if got["state"] != "running":
                return got
        time.sleep(1)
    return {"state": "timeout", "log": [], "why": None}


def game_dump(token):
    """The canonical dump's lines of the game's tables (GET /server/database/dump), by table."""
    status, content = api("GET", "/server/database/dump", token, raw=True)
    if status != 200:
        return None
    out, table = {}, None
    for line in content.decode("utf-8").splitlines():
        row = json.loads(line)
        if isinstance(row, dict) and "table" in row and len(row) <= 3:
            table = row["table"]
            continue
        if table in GAME_TABLES:
            out.setdefault(table, []).append(line)
    return out


# ------------------------------------------------------------------------------------------------ the flows

def test_typed(b, fields, files=None):
    """The Move form's Test with these fields: the server's words."""
    page = server_page(b)
    form = {"csrf": csrf_of(page), "which": "move", "tls": "prefer"}
    form.update(fields)
    _, page, _ = b.post("/server/settings/db/test", form, files)
    return " ".join(said(page))


def move(b, fields, files=None):
    """The Move form's Move: the job followed to its end and the restart waited for, then the page it lands on. Returns
    (job, the page after, the words said on it)."""
    before = instance()
    page = server_page(b)
    form = {"csrf": csrf_of(page), "which": "move", "tls": "prefer"}
    form.update(fields)
    status, page, url = b.post("/server/settings/db/move", form, files)
    m = re.search(r"job=([0-9a-f]+)", url)
    if not m:
        return {"state": "refused", "log": said(page)}, page, said(page)
    job = follow_job(b, m.group(1))
    if job["state"] != "done":
        return job, "", []
    if not wait_restart(before):
        return dict(job, state="no restart"), "", []
    page = server_page(b)
    return job, page, said(page)


def apply_and_restart(b, path, fields):
    """A form that applies a change and restarts (the Change's Apply, the cache's Use and Stop): the page after it."""
    before = instance()
    page = server_page(b)
    form = {"csrf": csrf_of(page)}
    form.update(fields)
    status, answer, _ = b.post(path, form)
    if "restart-wait" not in answer:
        return None, said(answer)
    if not wait_restart(before):
        return None, ["no restart"]
    page = server_page(b)
    return page, said(page)


def run():
    if not check("the admin service answers", wait_up()):
        return 1
    b = Browser()
    check("signed in, the Server page shows the Settings card", sign_in(b))
    token = make_token(b)
    check("an API token made on the Accounts page", token.startswith("odq_"))
    page = server_page(b)
    rows = text_of(page, "set-db-more")
    check("the database: SQLite, connected, its size with the plays and players",
          "Connected" in text_of(page, "set-db") and "SQLite, a file on the server PC" in rows and "2 plays, 3 players" in rows,
          rows)
    _, page, _ = b.post("/server/settings/db/test", {"csrf": csrf_of(page)})
    check("the Test of the server's own", any(w.startswith("The database answered in") for w in said(page)), said(page))

    # The refusals' words, each as the Database group says it.
    mariadb = {"kind": "mysql", "host": MARIADB, "port": "3306", "name": "opendmtq", "user": "opendmtq"}
    words = test_typed(b, dict(mariadb, password="wrong-password"))
    check("a wrong password", "the user or the password is not right" in words, words)
    words = test_typed(b, dict(mariadb, name="odq_other", password=PASSWORD))
    check("a database holding another program's tables", "it holds tables that are not OpenDMTQ's" in words, words)
    words = test_typed(b, dict(mariadb, password=PASSWORD, tls="verify", ca_path=f"{CERTS}/ca.pem"))
    check("MariaDB, its certificate checked against the test authority", "The database answered in" in words and "MariaDB 12.3" in words, words)
    words = test_typed(b, dict(mariadb, password=PASSWORD, tls="verify", ca_path=f"{CERTS}/other-ca.pem"))
    check("MariaDB against another authority", "its certificate is not one this server trusts" in words, words)
    x509 = dict(mariadb, name="odq_x509", user="odq_x509", password=PASSWORD, tls="verify", ca_path=f"{CERTS}/ca.pem")
    words = test_typed(b, x509)
    check("MariaDB's REQUIRE X509 account without a client certificate", "the user or the password is not right" in words, words)
    with open(f"{CERTS}/key-password.txt", encoding="ascii") as f:
        key_password = f.read().strip()
    words = test_typed(b, dict(x509, cert_path=f"{CERTS}/client.pem", key_path=f"{CERTS}/client-encrypted.key",
                               key_password=key_password))
    check("MariaDB's REQUIRE X509 account with its client certificate and encrypted key", "The database answered in" in words, words)
    words = test_typed(b, dict(x509, cert_path=f"{CERTS}/client.pem", key_path=f"{CERTS}/client-other.key"))
    check("a client certificate with another key", "The key is not the certificate's." in words, words)
    words = test_typed(b, dict(x509, cert_path=f"{CERTS}/client.pem", key_path=f"{CERTS}/client-encrypted.key",
                               key_password="not-it"))
    check("an encrypted key with a wrong password", "The key is encrypted, and its password is missing or not right." in words, words)
    postgres = {"kind": "pgsql", "host": POSTGRES, "port": "5432", "name": "odq_x509", "user": "odq_x509", "tls": "verify"}
    words = test_typed(b, dict(postgres, ca_path=f"{CERTS}/ca.pem"))
    check("PostgreSQL's certificate account without a client certificate", "it asks for a client certificate" in words, words)
    # The authority sent from the browser: kept on the server, the test made with it.
    with open(f"{CERTS}/ca.pem", "rb") as f:
        ca = f.read()
    words = test_typed(b, {"kind": "pgsql", "host": POSTGRES, "port": "5432", "name": "opendmtq", "user": "opendmtq",
                           "password": PASSWORD, "tls": "verify", "ca_path": ""}, files={"ca_file": ("ca.pem", ca)})
    check("PostgreSQL with the authority uploaded", "The database answered in" in words and "PostgreSQL 19" in words, words)

    # The first setup's other database while the server is still on its file: its sheet walked to MariaDB in a browser.
    look("setup", "setup")

    # SQLite to MariaDB, its certificate checked: every row there, the move said once on the page it lands on.
    before = game_dump(token)
    check("the dump of the game's tables on SQLite", bool(before and before.get("Member")), before)
    job, page, words = move(b, dict(mariadb, password=PASSWORD, tls="verify", ca_path=f"{CERTS}/ca.pem"))
    log = "\n".join(job.get("log", []))
    check("the move to MariaDB: every step in its log", job["state"] == "done" and "Comparing the two databases" in log
          and "Switching to the new database and restarting" in log, job)
    # Named by what the server said it is: a MariaDB (the form's kind is "MySQL or MariaDB"), as its tile names it, and the
    # file it left as the file on the server PC (ADM-538).
    target = f"the MariaDB database opendmtq on {MARIADB}"
    check("the page after the restart says where the data is now",
          any(w == f"The server now keeps its data in {target}. The data in the file on the server PC stays as it was."
              for w in words), words)
    rows = text_of(page, "set-db-more")
    check("the database's rows: MariaDB, checked encryption, the authority's subject and fingerprint, from .env",
          "MariaDB 12.3" in rows and "On, its certificate checked" in rows and "valid until" in rows and "SHA-256" in rows
          and re.search(r"\.env\b", rows) is not None and "Set in" not in rows, rows)
    check("the data on MariaDB is the data that was on SQLite", job["state"] == "done" and game_dump(token) == before)
    page = server_page(b)
    check("the move is said once", not any("now keeps its data" in w for w in said(page)))

    # The same database reached another way: encryption on without the check, a shorter connect time.
    page, words = apply_and_restart(b, "/server/settings/db/change", {
        "tls": "on", "ca_path": "", "cert_path": "", "key_path": "", "connect_timeout": "7", "lock_timeout": "5",
        "statement_timeout": "30", "persistent": "no"})
    rows = text_of(page or "", "set-db-more")
    check("Change: restarted with the new settings", page is not None and "On, its certificate not checked" in rows
          and "connecting 7 s" in rows and any("reaches" in w for w in words), (rows, words))

    # MariaDB to PostgreSQL as the account that signs in with its client certificate (its key encrypted).
    job, page, words = move(b, dict(postgres, ca_path=f"{CERTS}/ca.pem", cert_path=f"{CERTS}/client.pem",
                                    key_path=f"{CERTS}/client-encrypted.key", key_password=key_password))
    check("the move to PostgreSQL with a client certificate", job["state"] == "done", job)
    rows = text_of(page, "set-db-more")
    check("PostgreSQL's rows: its version and the client certificate's subject",
          "PostgreSQL 19" in rows and "CN=odq_x509" in rows, rows)
    # Every certificate's row and the game server's connections: the card's widest names of both languages on the page.
    look("database", "widest", "database")
    check("the data on PostgreSQL is the data that was on SQLite", job["state"] == "done" and game_dump(token) == before)

    # MariaDB holds this server's older copy (its database id: the move that went there): no other server's data, so a
    # move back there would ask nothing (another server's data is asked about and kept in a backup: test_admin_backends).
    words = test_typed(b, dict(mariadb, password=PASSWORD))
    check("a database holding this server's own older copy is no other server's",
          "The database answered in" in words and "Replace it with this server's?" not in words, words)

    # PostgreSQL back to this install's own SQLite file: the file there kept aside.
    job, page, words = move(b, {"kind": "sqlite", "file": ""})
    check("the move back to SQLite", job["state"] == "done", job)
    check("back on SQLite, the data the same", job["state"] == "done" and "SQLite, a file on the server PC" in text_of(page, "set-db-more")
          and game_dump(token) == before)
    check(".env names no database again (the install's own file)", "DATABASE_URL=\n" in open("/install/.env").read()
          if os.path.exists("/install/.env") else True)

    # The cache: refusals, then Valkey over TLS with an ACL user, emptied, stopped.
    page = server_page(b)
    _, page, _ = b.post("/server/settings/cache/test", {"csrf": csrf_of(page), "which": "use", "host": VALKEY, "port": "6379",
                                                         "db": "0", "tls": "off", "password": "wrong"})
    check("a store's wrong password", any("the user or the password is not right" in w for w in said(page)), said(page))
    _, page, _ = b.post("/server/settings/cache/test", {"csrf": csrf_of(page), "which": "use", "host": VALKEY, "port": "6380",
                                                         "db": "0", "tls": "verify", "user": "odq", "password": CACHE_PASSWORD,
                                                         "ca_path": f"{CERTS}/other-ca.pem"})
    check("a store's certificate against another authority", any("its certificate is not one this server trusts" in w
                                                                  for w in said(page)), said(page))
    use = {"which": "use", "host": VALKEY, "port": "6380", "db": "0", "prefix": "opendmtq:", "tls": "verify", "user": "odq",
           "password": CACHE_PASSWORD, "ca_path": f"{CERTS}/ca.pem", "cert_path": "", "key_path": ""}
    page, words = apply_and_restart(b, "/server/settings/cache/use", use)
    rows = text_of(page or "", "set-cache-more")
    check("Use: Valkey over TLS, its rows", page is not None and "Valkey 8.1" in rows and f"rediss://odq@{VALKEY}:6380/0" in rows
          and "Memory" in rows, (rows, words))
    look("cache", "cache")
    _, page, _ = b.post("/server/settings/cache/test", {"csrf": csrf_of(page or server_page(b))})
    check("the cache's Test", any(w.startswith("The cache answered in") for w in said(page)), said(page))
    _, page, _ = b.post("/server/settings/cache/empty", {"csrf": csrf_of(page)})
    check("the cache emptied", any(re.match(r"The cache is empty\. [\d,]+ keys went\.", w) for w in said(page)), said(page))
    status, got = api("GET", "/server/cache", token)
    check("GET /server/cache", status == 200 and got.get("state") == "ok" and got.get("server") == "valkey", got)
    page, words = apply_and_restart(b, "/server/settings/cache/off", {})
    check("Stop: no cache again", page is not None and "Not used" in text_of(page, "set-cache"), words)

    # The figures' and logs' settings, kept in the database as the command line keeps them.
    page = server_page(b)
    _, page, _ = b.post("/server/settings/monitoring", {"csrf": csrf_of(page), "metrics": "on", "metrics_from": "token",
                                                         "log_format": "json", "log_level": "debug"})
    check("Monitoring's Save", any("Who may read the figures now" in w for w in said(page)), said(page))
    status, got = api("GET", "/settings", token)
    kept = {s["key"]: (s["value"], s["source"]) for s in got.get("settings", [])} if status == 200 else {}
    check("GET /settings: the figures' readers and the logs from these pages",
          kept.get("METRICS_FROM") == ("token", "db") and kept.get("LOG_LEVEL") == ("debug", "db"), kept)
    status, got = api("DELETE", "/settings/LOG_LEVEL", token)
    check("DELETE /settings/LOG_LEVEL", status == 200 and got.get("value") == "info", got)

    print(f"{len(failures)} failed" if failures else "every flow passed", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "seed":
        seed(sys.argv[2])
        sys.exit(0)
    sys.exit(run())
