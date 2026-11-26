"""A throwaway install for command tests.

The repository root is a temporary folder, and everything that reaches outside the process is a
recorder: docker compose and the tools container, other programs, PowerShell, HTTP, the terminal.
A command that tries to run any other program fails the test instead of touching this machine.
"""

import argparse
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
from unittest import mock

from opendmtq_cli import app, backup, checks, db, env, keep_tokens, system

# The real repository, for files a command reads from it (the firewall script).
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The data layer, which the restore's keep rules run on (the tools image has it; here the repository's).
if os.path.join(REPO, "tools") not in sys.path:
    sys.path.append(os.path.join(REPO, "tools"))


def done(code=0, stdout="", stderr=""):
    """A finished program's result."""
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Sandbox:
    def __init__(self, env_text="PUBLIC_HOST=192.168.0.10\n", detected="192.168.0.10", wsl=False):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.data = os.path.join(self.root, "data")
        self.env_file = os.path.join(self.root, ".env")
        if env_text is not None:
            self.write(".env", env_text)
        os.makedirs(os.path.join(self.root, "cli"))
        shutil.copyfile(os.path.join(REPO, "cli", "firewall.ps1"), os.path.join(self.root, "cli", "firewall.ps1"))
        self.detected = detected
        self.wsl = wsl
        # Ports something else on the machine answers on, and the one this server's own edge publishes.
        self.busy_ports = set()
        self.edge_port = None
        # The port this server's own admin pages publish, as a server set up before 0.11.0 had them (None: none).
        self.admin_port = None
        # Docker Engine unless a test says Docker Desktop or rootless Docker (each decides whether the server PC's visits
        # can be told apart).
        self.docker_desktop = False
        self.rootless = False
        # What `docker inspect` says about the server container, and whether its portal answers.
        self.state = None
        self.healthy = True
        # What the HTTPS probe reports (None: the door answers with a fitting certificate).
        self.https = None
        # The edge container's state (the public port).
        self.edge = "running"
        # What the server-side builder reports: True when it built a new app.
        self.built = False
        self.compose_calls, self.tool_calls, self.urls, self.scripts = [], [], [], []
        self.tool_services = []
        # How many API tokens the last restore's job kept (keep_tokens.keep), None before one ran; how many accounts
        # (keep_tokens.keep_accounts), None too when the backup's stayed.
        self.tokens_kept = None
        self.accounts_kept = None
        # How many webhooks of the Notices page it kept (keep_tokens.keep_webhooks), None before one ran.
        self.webhooks_kept = None
        # The restored copies the migrations' runner prepared (setup-db.php --snapshot), and its result when a test says
        # it fails: (exit status, output, error).
        self.prepared = []
        self.prepare_fails = None
        # The database's steps the tools container was asked for ({"step", "args"} each), and stand-ins by a step's name
        # for those that need a network database (a function of the step's arguments, giving its answer).
        self.db_steps = []
        self.steps = {}
        # Tool module -> function(args, extra_env) run in its place, returning its exit code, or its whole result (done())
        # where what it prints matters.
        self.tools = {}
        # Program name prefix -> result, for the programs a command may run.
        self.programs = {("docker", "info"): done(0, "29.0.0\n"), ("docker", "exec"): done(0),
                         # WSL in NAT mode, as the tests that pass wsl=True picture it.
                         ("wslinfo", "--networking-mode"): done(0, "nat\n")}
        # Windows side: False while PowerShell cannot be reached (see windows_reachable).
        self.windows = False
        self.out, self.err = io.StringIO(), io.StringIO()

    # ------------------------------------------------------------------ files

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, content):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb" if isinstance(content, bytes) else "w") as f:
            f.write(content)
        return path

    def read(self, rel):
        with open(self.path(rel), "rb") as f:
            return f.read()

    def env(self):
        return env.load(self.env_file)

    def archive(self, rel, members):
        """A backup archive at rel holding {name: bytes}; returns its file name."""
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            for name, data in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return os.path.basename(path)

    def backups(self):
        folder = os.path.join(self.data, "backups")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def output(self):
        return self.out.getvalue() + self.err.getvalue()

    def windows_reachable(self):
        """PowerShell answers."""
        self.windows = True

    def call(self, fn, **args):
        """Run a command function; returns its exit status (a SystemExit's included)."""
        try:
            return fn(argparse.Namespace(**args)) or 0
        except SystemExit as e:
            return e.code

    # ------------------------------------------------------------------ recorders

    def _compose(self, *args, extra_env=None, check=True, capture=False):
        self.compose_calls.append(args)
        words = " ".join(args)
        if "cp /in/dmtq.db3 " in words or "/in/keep_tokens.py" in words or "rm -f /data/state/.restoring.db3" in words:
            # The restore's jobs in the tools container: each shell line, step by step, on this sandbox's folders.
            self._restore_job(args[-1], (extra_env or {}).get("IMPORT_FROM", ""))
        elif "--snapshot" in args:
            # The migrations' runner on the restored copy, in the server's image (data/state is /data there).
            return self._prepare_snapshot(args[args.index("--snapshot") + 1])
        elif "python3" in args and "-c" in args and "OPENDMTQ_DB_STEP" in (extra_env or {}):
            # One step of the database's commands in the tools container (system.db_step).
            return self._db_step(json.loads(extra_env["OPENDMTQ_DB_STEP"]))
        elif args[0] == "down":
            self.state = None
        elif args[0] == "stop":
            self.state = "exited"
        elif args[0] == "start" or (args[0] == "up" and "server" in args):
            self.state = "running"
        return done()

    # What a database file starts with: the restore's jobs leave the tests' archives that hold a few bytes for one alone
    # (the restore's own check of the archive, database_problem, stands before them in a real run).
    SQLITE_HEADER = b"SQLite format 3\x00"

    def is_database(self, path):
        """True when path is a SQLite database file."""
        try:
            with open(path, "rb") as f:
                return f.read(16) == self.SQLITE_HEADER
        except OSError:
            return False

    def _prepare_snapshot(self, path):
        """setup-db.php --snapshot, standing in: the restored copy at this release's schema, its tables made where it has
        none (the data layer's SQLite rendering of the schema, as the runner's versions make them). The server's /data is
        this sandbox's data/state."""
        here = os.path.join(self.data, "state", path[len("/data/"):])
        self.prepared.append(here)
        if self.prepare_fails:
            return done(*self.prepare_fails)
        if self.is_database(here):
            from opendmtq_tools.data import schema as data_schema
            s = data_schema.Schema.load()
            con = sqlite3.connect(here)
            try:
                for statement in s.create("sqlite"):
                    try:
                        con.execute(statement)
                    except sqlite3.OperationalError:
                        # A table from long ago without a column an index names: the real runner adds it first.
                        pass
                con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) SELECT ?, '0.12.0', 1, 'test' "
                            "WHERE NOT EXISTS (SELECT 1 FROM OdqSchema)", (s.version,))
                con.commit()
            finally:
                con.close()
        return done(0, "opendmtq: the database is at schema version 1 now\n")

    def _db_step(self, asked):
        """A step of cli/opendmtq_cli/db.py as the tools container answers it: a test's stand-in (steps[name](args)) or
        the step itself here, the container's /data as this sandbox's data folder; its answer the last line printed."""
        self.db_steps.append(asked)

        def here(value):
            if isinstance(value, dict):
                return {k: here(v) for k, v in value.items()}
            return value.replace("/data/", self.data + "/") if isinstance(value, str) else value

        stand_in = self.steps.get(asked["step"])
        answer = stand_in(asked["args"]) if stand_in else db.STEPS[asked["step"]](*[here(a) for a in asked["args"]])
        return done(0, "compose's own line\n" + json.dumps(answer) + "\n")

    def _restore_job(self, line, folder):
        """The restore's shell lines in the tools container, as the container would run them: /data is this sandbox's data
        folder, /in the folder the restore unpacked the archive into. Each step its own way here: mkdir -p, cp, rm -f, mv,
        and python3 -I of keep_tokens.py (the module itself, called with the same paths)."""
        def here(path):
            # A container path on this machine.
            if path.startswith("/data/"):
                return os.path.join(self.data, path[len("/data/"):])
            if path.startswith("/in/"):
                return os.path.join(folder, path[len("/in/"):])
            raise AssertionError(f"the restore's line names a path outside /data and /in: {path}")

        for step in line.split("&&"):
            words = step.split()
            if words[:2] == ["mkdir", "-p"]:
                for path in words[2:]:
                    os.makedirs(here(path), exist_ok=True)
            elif words[0] == "cp":
                shutil.copyfile(here(words[1]), here(words[2]))
            elif words[:2] == ["rm", "-f"]:
                for path in words[2:]:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(here(path))
            elif words[0] == "mv":
                os.replace(here(words[1]), here(words[2]))
            elif words[:3] == ["python3", "-I", "/in/keep_tokens.py"]:
                # The script the restore put beside the archive's files: the package's own module, on a database.
                if self.is_database(here(words[4])):
                    self.tokens_kept, self.accounts_kept, self.webhooks_kept = keep_tokens.keep_all(here(words[3]),
                                                                                                    here(words[4]))
            else:
                raise AssertionError(f"the restore's line has a step this sandbox does not know: {step.strip()}")

    def _tool(self, module, *args, extra_env=None, as_invoker=False, service="tools", capture=False, container_env=None):
        # What compose gets and what the module itself gets, together: the tests look at where each part is.
        self.tool_calls.append((module, args, {**(extra_env or {}), **(container_env or {})}))
        # The compose service each module ran in (the import has one of its own).
        self.tool_services.append((module, service))
        fn = self.tools.get(module)
        result = fn(args, extra_env or {}) if fn else 0
        # A stand-in's whole result as it is; an exit code, with nothing printed.
        return result if isinstance(result, subprocess.CompletedProcess) else done(result or 0)

    def _run(self, cmd, *args, **kwargs):
        for prefix, result in self.programs.items():
            if tuple(cmd[:len(prefix)]) == prefix:
                return result
        # This copy's version, for the pages (system.code_version: its commit, its release's tag): no git checkout in a
        # test's folder.
        if cmd[:1] == ["git"] and ("log" in cmd or "rev-parse" in cmd):
            return done(1)
        raise AssertionError(f"a test ran an unexpected program: {cmd}")

    def _http(self, url, data=None, json_body=None, method=None, timeout=10, headers=None):
        self.urls.append(url)
        if url.endswith("/opendmtq/health.php"):
            if not self.healthy:
                return 0, b""
            host = self.env().get("PUBLIC_HOST", "")
            return 200, json.dumps({"ok": True, "host": host, "songs": 1, "players": 0,
                                    "patch": "1.003.005"}).encode()
        if url.endswith("/opendmtq/admin/login"):
            where = urllib.parse.urlsplit(url).hostname or ""
            bind = self.env().get("BIND_ADDRESS", "")
            loopback = where == "localhost" or where.startswith("127.")
            # A port published on one other address alone (BIND_ADDRESS): nothing answers on this PC's loopback.
            if loopback and bind and bind != "0.0.0.0" and not bind.startswith("127."):
                return 0, b""
            # A plain-HTTP visit to any other address than loopback, while HTTPS works (https_problem None), is sent
            # to the HTTPS door (server/entrypoint.sh): urllib follows it there and does not take the server's own
            # certificate, as a real server answers checks.http.
            if not loopback and self.https is None:
                return 0, b""
            return 200, b""
        return 0, b""

    def _powershell(self, script, timeout=60):
        self.scripts.append(script)
        if not self.windows:
            return None
        if "Get-NetFirewallRule" in script:
            return done(0, "none\r\n")
        # The elevated run of cli/firewall.ps1.
        return done(0, "exit 0\r\n")

    # ------------------------------------------------------------------ context

    def __enter__(self):
        self._stack = contextlib.ExitStack()
        s = self._stack
        paths = dict(ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data)
        s.enter_context(mock.patch.multiple(
            system, **paths, compose=self._compose, tool=self._tool, container_state=lambda service="server": self.state if service in ("server", "admin") else self.edge,
            require_docker=lambda: None, own_data_dirs=lambda *a, **k: None, first_build_notice=lambda: False,
            powershell=self._powershell, port_busy=lambda port: port in self.busy_ports, project_folder=lambda name: None,
            edge_holds=lambda port: port == self.edge_port, admin_holds=lambda port: port == self.admin_port,
            docker_desktop=lambda: self.docker_desktop,
            cannot_tell=lambda: "Docker Desktop" if self.docker_desktop else "rootless Docker" if self.rootless else None))
        s.enter_context(mock.patch.multiple(app, **paths, wait_builder=lambda since=None: self.built))
        s.enter_context(mock.patch.multiple(
            backup, DATA=self.data, ENV_FILE=self.env_file, BACKUPS=os.path.join(self.data, "backups"),
            DB=os.path.join(self.data, "state", "dmtq.db3"), KEYSTORE=os.path.join(self.data, "apk", "keystore"),
            # The tests' archives hold a few bytes for a database; RealDatabaseTest checks the real thing.
            database_problem=lambda archive: None))
        s.enter_context(mock.patch.multiple(checks, DATA=self.data, ENV_FILE=self.env_file, http=self._http,
                                            https_problem=lambda host: self.https))
        s.enter_context(mock.patch.multiple(env, detect_host=lambda: self.detected, has_address=lambda address: False, is_wsl=lambda: self.wsl))
        s.enter_context(mock.patch("subprocess.run", self._run))
        # No prompts: a test's stdin is not a terminal.
        s.enter_context(mock.patch("sys.stdin", io.StringIO()))
        s.enter_context(contextlib.redirect_stdout(self.out))
        s.enter_context(contextlib.redirect_stderr(self.err))
        return self

    def __exit__(self, *exc):
        self._stack.close()
        self._tmp.cleanup()
        return False
