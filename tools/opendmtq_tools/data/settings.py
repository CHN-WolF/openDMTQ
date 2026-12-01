"""Where the server keeps its data: DATABASE_URL, unset for the SQLite file as now, with the password from
DATABASE_PASSWORD_FILE (a Docker or Kubernetes secret: its first line), else DATABASE_PASSWORD, else the URL's own.
Parsed by our own parser, the PHP layer's (server/game/src/data/settings.php, OdqDbSettings) rule for rule: PHP's
parse_url() gives false for sqlite:///path and breaks on a password with # or /, so neither language uses its
library's, and both run the table of examples in server/schema/settings.json.

    unset or empty                     the SQLite file OPENDMTQ_DB names (else dmtq.db3 in OPENDMTQ_STATE, else /data)
    sqlite:///srv/opendmtq/dmtq.db3    another SQLite file; sqlite:data/state/dmtq.db3 relative to OPENDMTQ_ROOT
    mysql://user[:password]@host[:3306]/name     MySQL 8.4 or later (MariaDB when the server says it is)
    mariadb://user@host[:3306]/name              MariaDB 10.11 or later
    postgres://user@host[:5432]/name             PostgreSQL 14 or later (postgresql:// too)
    ?tls=prefer|off|on|verify&ca=/path/ca.pem&connect_timeout=5&lock_timeout=5&statement_timeout=30&schema=public
     &persistent=no                    (times in whole seconds; statement_timeout=0 is none, as a tool has)
     &cert=/path/client.pem&key=/path/client.key    a client certificate and its key, for a server that asks for one
                                       (MySQL's and MariaDB's REQUIRE X509, PostgreSQL's cert): both or neither, never
                                       with tls=off, and prefer is on with them; the key's password from
                                       DATABASE_KEY_PASSWORD_FILE (its first line), else DATABASE_KEY_PASSWORD

An address is shown without its password (shown()), and no key's password is ever shown.
"""

import os
import re
import urllib.parse

# The SQLite file when nothing names another (config.php's odq_db_path(), the admin pages' OPENDMTQ_DB default).
DEFAULT_SQLITE = "/data/dmtq.db3"

# The URL's schemes and the driver each names; the default port of each.
SCHEMES = {"mysql": "mysql", "mariadb": "mariadb", "postgres": "pgsql", "postgresql": "pgsql"}
PORTS = {"mysql": 3306, "mariadb": 3306, "pgsql": 5432}

# The options after "?", each with the values it takes (None: a number of seconds, "": any text but none).
OPTIONS = {"tls": ("prefer", "off", "on", "verify"), "ca": "", "connect_timeout": None, "lock_timeout": None,
           "statement_timeout": None, "schema": "", "persistent": ("yes", "no"), "cert": "", "key": ""}

# The environment's names the settings come from (the PHP layer reads the same ones).
NAMES = ("DATABASE_URL", "DATABASE_PASSWORD", "DATABASE_PASSWORD_FILE", "DATABASE_PERSISTENT", "DATABASE_KEY_PASSWORD",
         "DATABASE_KEY_PASSWORD_FILE", "OPENDMTQ_DB", "OPENDMTQ_STATE", "OPENDMTQ_ROOT")

# A whole number of seconds, as an option writes it.
SECONDS = re.compile(r"[0-9]{1,6}\Z")
# A port, as a URL writes it.
PORT = re.compile(r"[0-9]{1,5}\Z")
# A Windows path in a URL's form (/C:/x) and a Windows path as it is (C:/x, C:\x).
URL_DRIVE = re.compile(r"/[A-Za-z]:[/\\]")
DRIVE = re.compile(r"[A-Za-z]:[/\\]")

# The ways to the server: prefer (encrypted when the server offers it, its certificate not checked, else plain), off,
# on (encrypted or no connection), verify (encrypted, checked against ca or the system's authorities, and its name).
TLS_MODES = OPTIONS["tls"]


class SettingsError(ValueError):
    """A DATABASE_URL (or its password's file) that names nothing the layer can open: why says which part (url_scheme,
    url_host, url_port, url_name, url_option, url_value, url_cert, password_file, key_password_file: the same in both
    languages); never a password in its words."""

    def __init__(self, why, message=""):
        super().__init__(message or why)
        self.why = why
        self.code = why


class DbSettings:
    """One database's settings, as OdqDbSettings holds them: the driver (sqlite, mysql: MySQL or MariaDB told apart by the
    server, mariadb, pgsql), SQLite's file or the server's address, port, database and account, where the password came
    from (file, env, url, or ''), the TLS mode and its authority, a client certificate with its key and the key's
    password (and where that came from: file, env or ''), the time limits in seconds (statement_timeout 0: none),
    PostgreSQL's schema, persistent connections (PHP's)."""

    def __init__(self, driver="sqlite", path="", host="", port=0, name="", user="", password="", password_from="",
                 tls="prefer", ca="", connect_timeout=5, lock_timeout=5, statement_timeout=30, schema="",
                 persistent=False, url="", cert="", key="", key_password="", key_password_from=""):
        # sqlite, mysql, mariadb or pgsql.
        self.driver = driver
        # SQLite: the file. Others: the server's address and port, the database's name, the account.
        self.path = path
        self.host = host
        self.port = port
        self.name = name
        self.user = user
        # Never shown, never in a log line: shown() and repr() leave it out.
        self.password = password
        # file, env, url or '' (none): the page shows where it came from, never what it is.
        self.password_from = password_from
        # The way to the server and the authority its certificate is checked against (verify).
        self.tls = tls
        self.ca = ca
        # Whole seconds: to connect, to wait for another writer's lock, one statement of a request (0: none).
        self.connect_timeout = connect_timeout
        self.lock_timeout = lock_timeout
        self.statement_timeout = statement_timeout
        # PostgreSQL's schema (search_path), '' for the server's default.
        self.schema = schema
        # PHP's persistent connections (one per Apache process); the Python layer pools its own anyway.
        self.persistent = persistent
        # The URL as given (its password inside it, if it had one): never shown, kept for a move's switch.
        self.url = url
        # A client certificate (PEM: the certificate, then any chain) and its private key, for a server that asks for
        # one; both or neither.
        self.cert = cert
        self.key = key
        # The key's password when it is encrypted: never shown, as the account's; file, env or '' (none).
        self.key_password = key_password
        self.key_password_from = key_password_from

    @property
    def dialect(self):
        """The driver, as the data layer names the dialects (a mysql URL may turn out MariaDB: the connection says)."""
        return self.driver

    @dialect.setter
    def dialect(self, value):
        self.driver = value

    def is_sqlite(self):
        """True for a SQLite file."""
        return self.driver == "sqlite"

    def shown(self):
        """The database as the pages and the logs show it: mysql://opendmtq@192.168.1.20:3306/opendmtq, never the
        password."""
        if self.driver == "sqlite":
            return "sqlite:" + self.path
        scheme = {"mysql": "mysql", "mariadb": "mariadb", "pgsql": "postgres"}[self.driver]
        # An IPv6 address in brackets, as a URL writes it.
        host = f"[{self.host}]" if ":" in self.host else self.host
        user = urllib.parse.quote(self.user, safe="") + "@" if self.user else ""
        return f"{scheme}://{user}{host}:{self.port}/{urllib.parse.quote(self.name, safe='')}"

    # The older name of shown(), as the layer's first callers wrote it.
    display = shown

    def for_tool(self):
        """The same settings for a tool (a move, a backup, the migrations): no time limit on one statement."""
        copy = DbSettings(**{k: v for k, v in vars(self).items()})
        copy.statement_timeout = 0
        return copy

    def copy(self, **changes):
        """The same settings with changes (another time limit, another TLS mode)."""
        values = dict(vars(self))
        values.update(changes)
        return DbSettings(**values)

    def __repr__(self):
        # Never the password, in a log or a traceback.
        return f"<DbSettings {self.shown()}>"


def sqlite_path(rest, root):
    """The file of a sqlite: URL: sqlite:///abs/path is /abs/path (and /C:/x on Windows is C:/x), sqlite:/abs/path the
    same, sqlite:rel/path relative to the install's folder (OPENDMTQ_ROOT, else the working folder)."""
    # sqlite://rest: the two slashes of an authority that is not there.
    path = rest[2:] if rest.startswith("//") else rest
    path = urllib.parse.unquote(path)
    # /C:/OpenDMTQ/... (a URL's form of a Windows path): C:/OpenDMTQ/...
    if URL_DRIVE.match(path):
        path = path[1:]
    if path == "":
        raise SettingsError("url_name", "DATABASE_URL names no SQLite file after sqlite:")
    # Absolute already (/x, C:/x, C:\x, \\server\share).
    if path[0] == "/" or DRIVE.match(path) or path.startswith("\\\\"):
        return path
    base = root if root != "" else (os.getcwd() or ".")
    return base.rstrip("/\\") + "/" + path


def install_file(path, env):
    """A file a password's setting names (DATABASE_PASSWORD_FILE and the like), as it is read: a relative one from the
    install's folder (OPENDMTQ_ROOT in env, else this process's, else the working folder), as .env names the server's own
    secrets (data/secrets/database-password), so that the folder taken elsewhere with data/ and .env still reads them;
    an absolute one (a Docker or Kubernetes secret) as it is."""
    if path == "" or path[0] == "/" or DRIVE.match(path) or path.startswith("\\\\"):
        return path
    root = str(env.get("OPENDMTQ_ROOT", "") or os.environ.get("OPENDMTQ_ROOT", "") or "")
    return os.path.join(root, path) if root != "" else path


def parse_env(env):
    """The settings that env (name: value, as the environment has them) gives. Unset or empty DATABASE_URL: the SQLite
    file OPENDMTQ_DB names, else dmtq.db3 in OPENDMTQ_STATE, else /data/dmtq.db3. Raises SettingsError."""
    s = DbSettings()
    url = str(env.get("DATABASE_URL", "") or "").strip()
    if url == "":
        if str(env.get("OPENDMTQ_DB", "") or "") != "":
            s.path = env["OPENDMTQ_DB"]
        else:
            state = str(env.get("OPENDMTQ_STATE", "") or "")
            s.path = (state if state != "" else "/data").rstrip("/") + "/dmtq.db3"
        return s
    s.url = url
    colon = url.find(":")
    scheme = "" if colon < 0 else url[:colon].lower()
    if scheme == "sqlite":
        s.path = sqlite_path(url[colon + 1:], str(env.get("OPENDMTQ_ROOT", "") or ""))
        return s
    if scheme not in SCHEMES or url[colon:colon + 3] != "://":
        raise SettingsError("url_scheme", "DATABASE_URL names no database this server works with: it starts with "
                                          "sqlite:, mysql://, mariadb://, postgres:// or postgresql://")
    s.driver = SCHEMES[scheme]
    rest = url[colon + 3:]
    # The options: from the first "?" that an option's name and "=" follow (a password may hold a "?", an option's value
    # an "@": /certs/a@b/ca.pem), else none.
    query = ""
    first = re.search(r"\?(?=(?:" + "|".join(re.escape(name) for name in OPTIONS) + r")=)", rest)
    if first is not None:
        query, rest = rest[first.start() + 1:], rest[:first.start()]
    # The account: everything before the last "@" of what is left (a password may hold "@", "/", "?" or "#" unencoded).
    at = rest.rfind("@")
    if at >= 0:
        account, rest = rest[:at], rest[at + 1:]
        c = account.find(":")
        s.user = urllib.parse.unquote(account if c < 0 else account[:c])
        if c >= 0:
            s.password = urllib.parse.unquote(account[c + 1:])
            s.password_from = "url"
    # A "?" that no option follows ends the address too (an empty or unknown option is said below).
    q = rest.find("?")
    if q >= 0:
        query = rest[q + 1:] + ("&" + query if query else "")
        rest = rest[:q]
    # The database's name after the first "/".
    slash = rest.find("/")
    host_port = rest if slash < 0 else rest[:slash]
    s.name = "" if slash < 0 else urllib.parse.unquote(rest[slash + 1:])
    # [IPv6]:port, host:port, or a host alone.
    if host_port.startswith("["):
        end = host_port.find("]")
        if end < 0:
            raise SettingsError("url_host", 'DATABASE_URL has an address that opens "[" and does not close it')
        s.host = host_port[1:end]
        port_text = host_port[end + 1:]
        port_text = port_text[1:] if port_text.startswith(":") else ("" if port_text == "" else "!")
    else:
        c = host_port.rfind(":")
        s.host = urllib.parse.unquote(host_port if c < 0 else host_port[:c])
        port_text = "" if c < 0 else host_port[c + 1:]
    if s.host == "":
        raise SettingsError("url_host", "DATABASE_URL names no address of the database server")
    if port_text == "":
        s.port = PORTS[s.driver]
    elif PORT.match(port_text) and 1 <= int(port_text) <= 65535:
        s.port = int(port_text)
    else:
        raise SettingsError("url_port", f"DATABASE_URL has a port that is no number from 1 to 65535: {port_text}")
    if s.name == "" or "/" in s.name:
        raise SettingsError("url_name", "DATABASE_URL names no database after the address (.../opendmtq)")
    for pair in (query.split("&") if query != "" else []):
        eq = pair.find("=")
        key = urllib.parse.unquote(pair if eq < 0 else pair[:eq])
        value = urllib.parse.unquote("" if eq < 0 else pair[eq + 1:])
        if key not in OPTIONS:
            raise SettingsError("url_option", f"DATABASE_URL has an option this server does not know: {key}")
        allowed = OPTIONS[key]
        ok = SECONDS.match(value) is not None if allowed is None else (value != "" if allowed == "" else value in allowed)
        if not ok:
            raise SettingsError("url_value", f"DATABASE_URL's option {key} has a value it does not take: {value}")
        if key == "persistent":
            s.persistent = value == "yes"
        elif allowed is None:
            setattr(s, key, int(value))
        else:
            setattr(s, key, value)
    # A client certificate and its key go together, and need TLS.
    if (s.cert == "") != (s.key == ""):
        raise SettingsError("url_cert", "DATABASE_URL names a client certificate without its key, or a key without its "
                                        "certificate: cert= and key= go together")
    if s.cert != "" and s.tls == "off":
        raise SettingsError("url_cert", "DATABASE_URL names a client certificate with tls=off: a client certificate "
                                        "needs TLS")
    # A server that asks for a client certificate takes no plain connection: prefer is on then (as the PHP layer reads it).
    if s.cert != "" and s.tls == "prefer":
        s.tls = "on"
    # DATABASE_PERSISTENT beats the URL's option (the Helm chart and .env set it on its own).
    persistent = str(env.get("DATABASE_PERSISTENT", "") or "").strip().lower()
    if persistent != "":
        s.persistent = persistent in ("yes", "true", "1", "on")
    # The password: its file's first line, else its variable, else the URL's.
    path = install_file(str(env.get("DATABASE_PASSWORD_FILE", "") or ""), env)
    if path != "":
        try:
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            raise SettingsError("password_file", f"cannot read DATABASE_PASSWORD_FILE: {path}") from None
        s.password = re.split(r"\r?\n", text, maxsplit=1)[0]
        s.password_from = "file"
    elif str(env.get("DATABASE_PASSWORD", "") or "") != "":
        s.password = env["DATABASE_PASSWORD"]
        s.password_from = "env"
    # The key's password, the same way: its file's first line, else its variable (none in the URL).
    path = install_file(str(env.get("DATABASE_KEY_PASSWORD_FILE", "") or ""), env)
    if path != "":
        try:
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            raise SettingsError("key_password_file", f"cannot read DATABASE_KEY_PASSWORD_FILE: {path}") from None
        s.key_password = re.split(r"\r?\n", text, maxsplit=1)[0]
        s.key_password_from = "file"
    elif str(env.get("DATABASE_KEY_PASSWORD", "") or "") != "":
        s.key_password = env["DATABASE_KEY_PASSWORD"]
        s.key_password_from = "env"
    return s


def from_environment(environ=None):
    """The settings of this process: its environment (the process's environment first; the host program and
    the Windows zip hand .env to their programs in it)."""
    environ = os.environ if environ is None else environ
    return parse_env({name: environ[name] for name in NAMES if name in environ})


def parse(url, password=None, root=None, key_password=None):
    """The settings one DATABASE_URL gives (a move's target, the Database card's Test): password and key_password, when
    given, as DATABASE_PASSWORD and DATABASE_KEY_PASSWORD give them; root the folder a relative sqlite: path starts
    from."""
    env = {"DATABASE_URL": url}
    if password is not None:
        env["DATABASE_PASSWORD"] = password
    if key_password is not None:
        env["DATABASE_KEY_PASSWORD"] = key_password
    if root is not None:
        env["OPENDMTQ_ROOT"] = root
    return parse_env(env)
