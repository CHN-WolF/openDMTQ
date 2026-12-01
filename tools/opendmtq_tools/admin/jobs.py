"""Work in the background (the import, a build of the app, a restore, a backup made on its page, a change to the songs): its
output kept for the page, or the API, to follow.

A job runs in the process that started it (a thread, or a child process of it, as before 0.12.0), which keeps it in its
memory and writes its row in the server's database (Job) as it goes, every second at most, and at its end: any replica of
the admin pages answers for any job from that row (DESIGN 6.5). While it runs, its process holds the job's lease
(Lease job:<id>, renewed every RENEW_EVERY seconds): a process that stops leaves it to run out, and the next look at the
job marks it ended with its replica."""

import json
import re
import subprocess
import threading
import time
import uuid

from flask import abort, flash, jsonify, redirect, url_for
from markupsafe import Markup

from .. import metrics, shared
from . import core
from .core import DB_ERRORS, app, BASE, db

# This process's jobs, by id (the ones it started: their threads, their events, their explain), and the lock for it: one
# a thread may take again (a page that holds it while it looks through every job, setup.py and apps.py, calls listing()).
_here = {}
_jobs_lock = threading.RLock()

# What a job's view leaves out: its function for the words of a failure, the sign that it has ended, and what a page's
# job says on its page (in that page's language, with its markup).
PRIVATE = ("explain", "ended", "said", "shown", "written", "mine")

# How long a page's form waits for the job it started: one that ends in this time answers as it always did, with the page
# and what it says; a longer one (a backup with gigabytes of added songs) is followed on the page (?job=), and holds no
# request while it runs.
PAGE_WAIT = 3

# A job's row is written at most this often while it runs (seconds): its log grows a line at a time.
WRITE_EVERY = 1.0

# A running job's lease lasts LEASE_SECONDS and is renewed every RENEW_EVERY seconds by its process.
LEASE_SECONDS = 30
RENEW_EVERY = 10

# The lines of a job's log its row keeps, and the ended jobs kept.
LOG_KEPT = 200
ENDED_KEPT = 20

# Why a job whose process stopped while it ran ended (the API's why; the page says job.failed's words).
STOPPED = "stopped with its replica: the admin service that ran it stopped"

# The stages of the jobs a page follows step by step, the setup's import and an app's build: each named, and known by the
# first line of the job's own output that belongs to it (the tools write their lines in English; the pages say each stage
# in their own words, job.stage.<kind>.<name>). A job is at the last stage whose line has come; the first is where it
# starts.
STAGES = {
    # importer.py: the base APK first ("base APK: ..."), then each source of the client data and the songs ("client data
    # and songs: folder ...", "songs: x.rar (...), extracting"), the copy's end ("  client data and 26 songs, ... ->
    # data/content"), after which the song list is made (songs.py, "song list: ...").
    "import": (("app", None), ("data", re.compile(r"^(client data and songs|client data|songs): ")),
               ("list", re.compile(r"-> data/content$|^song list: "))),
    # builder.py and patch_apk.py: the runtime looked at and the game's Android app unpacked, then its edits ("patching"),
    # then the app packed again and signed ("rebuilding and signing").
    "build": (("unpack", None), ("patch", re.compile(r"^patching$")), ("sign", re.compile(r"^rebuilding and signing$"))),
}


# The stage a failure belongs to where it is not the stage the job had come to: a build refused before its first stage's
# work for what its last stage needs (the signing key the phones' apps were signed with, gone), which the pages mark at
# that stage, the stages before it not reached (before: its first stage, unpacking, marked as the one that failed).
FAILS_AT = {
    "build": ((2, re.compile(r"^the signing key data/apk/keystore/opendmtq\.jks is missing")),),
}


def stage_words(kind):
    """The stages of a kind in the page's words, in their order (job_wait.html draws them)."""
    if kind == "import":
        return [core.t("job.stage.import.app"), core.t("job.stage.import.data"), core.t("job.stage.import.list")]
    return [core.t("job.stage.build.unpack"), core.t("job.stage.build.patch"), core.t("job.stage.build.sign")]


# For the pages that draw them.
app.jinja_env.globals["stage_words"] = stage_words


def advance(job, line):
    """The job's stage after a line of its output (STAGES): never back, and only for the kinds that have stages."""
    stages = STAGES.get(job.get("kind"))
    if not stages:
        return
    for stage, rule in FAILS_AT.get(job.get("kind"), ()):
        if rule.search(line.strip()):
            job["failed_at"] = stage
    for i in range(len(stages) - 1, job.get("stage", 0), -1):
        if stages[i][1].search(line):
            job["stage"] = i
            return


def lease_name(job_id):
    """The lease a running job's process holds."""
    return f"job:{job_id}"


# ------------------------------------------------------------------------------------------------ the rows

def _row_values(job):
    """A job of this process as its row keeps it."""
    details = {k: v for k, v in job.items()
               if k not in PRIVATE and k not in ("id", "kind", "state", "log", "started", "why", "ended_at", "said_row")}
    said = job.get("said")
    return {"id": job["id"], "kind": job["kind"], "state": job["state"], "started": int(job["started"]),
            "ended": int(job["ended_at"]) if job.get("ended_at") else None, "holder": shared.HOLDER,
            "details": json.dumps(details, ensure_ascii=False, default=str),
            "log": json.dumps(job["log"][-LOG_KEPT:], ensure_ascii=False),
            "why": why_failed(job), "said": json.dumps({"lines": [[tone, None if words is None else str(words)]
                                                                for tone, words in (said or [])],
                                                       "set": said is not None, "shown": bool(job.get("shown"))},
                                                      ensure_ascii=False)}


def _write(job, force=False):
    """The job's row as it stands now: at most every WRITE_EVERY seconds while it runs (force: now, as at its start and its
    end). A database that cannot take it now leaves the row as it was: this process still answers for the job, and its
    next write catches up."""
    now = time.monotonic()
    if not force and now - job.get("written", 0) < WRITE_EVERY:
        return
    job["written"] = now
    v = _row_values(job)
    try:
        with db() as con:
            con.execute("INSERT INTO Job (id, kind, state, started, ended, holder, details, log, why, said) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET state = excluded.state, "
                        "ended = excluded.ended, log = excluded.log, why = excluded.why, said = excluded.said, "
                        "details = excluded.details",
                        (v["id"], v["kind"], v["state"], v["started"], v["ended"], v["holder"], v["details"], v["log"],
                         v["why"], v["said"]))
    except DB_ERRORS as e:
        app.logger.debug("job %s: its row waits: %s", job["id"], e)


def _from_row(row):
    """A job of another replica (or of this one before a restart) as this process's jobs look: its details among its keys,
    its log, its why, and what it said for its page."""
    try:
        details = json.loads(row["details"] or "{}")
    except ValueError:
        details = {}
    try:
        log = json.loads(row["log"] or "[]")
    except ValueError:
        log = []
    try:
        said = json.loads(row["said"] or "{}")
    except ValueError:
        said = {}
    job = {**(details if isinstance(details, dict) else {}), "id": row["id"], "kind": row["kind"], "state": row["state"],
           "log": log if isinstance(log, list) else [], "started": row["started"], "why": row["why"], "mine": False,
           "said_row": row["said"]}
    if said.get("set"):
        # The words are the page's own HTML (made by t(), each value escaped): flashed as such again.
        job["said"] = [(tone, None if words is None else Markup(words)) for tone, words in said.get("lines", [])]
    job["shown"] = bool(said.get("shown"))
    return job


def _stopped(con, row):
    """A running row whose process no longer holds its lease: marked ended with its replica (once: of two looks, one
    writes it), and the row as it is then."""
    con.execute("UPDATE Job SET state = 'failed', ended = ?, why = ? WHERE id = ? AND state = 'running'",
                (int(time.time()), STOPPED, row["id"]))
    return con.row("SELECT id, kind, state, started, ended, holder, details, log, why, said FROM Job WHERE id = ?", (row["id"],))


def _look(job_id):
    """A job this process did not start, from its row (None: no such job, or no database to ask)."""
    try:
        with db() as con:
            row = con.row("SELECT id, kind, state, started, ended, holder, details, log, why, said FROM Job WHERE id = ?",
                          (str(job_id),))
            if row is not None and row["state"] == "running" and shared.lease_holder(con, lease_name(row["id"])) is None:
                row = _stopped(con, row)
    except DB_ERRORS:
        return None
    return _from_row(row) if row is not None else None


def get(job_id):
    """A job by its id: this process's own, else any replica's from its row; None for none."""
    with _jobs_lock:
        job = _here.get(job_id)
    return job if job is not None else _look(job_id)


class Registry:
    """The jobs as the pages ask for them (jobs._jobs): a mapping by id over this process's jobs and every replica's
    rows, so that a page's ?job= or the API's /jobs/<id> answers on any replica."""

    def get(self, job_id, default=None):
        found = get(job_id) if job_id else None
        return default if found is None else found

    def __getitem__(self, job_id):
        found = self.get(job_id)
        if found is None:
            raise KeyError(job_id)
        return found

    def __contains__(self, job_id):
        return self.get(job_id) is not None

    def __setitem__(self, job_id, job):
        """A job of this process put in by hand (what a test stands in for): kept with this process's own."""
        with _jobs_lock:
            _here[job_id] = job

    def __delitem__(self, job_id):
        self.pop(job_id)

    def pop(self, job_id, default=None):
        """A job of this process taken out of this process's own (its row stays the database's)."""
        with _jobs_lock:
            return _here.pop(job_id, default)

    def __iter__(self):
        return iter([j["id"] for j in listing()])

    def keys(self):
        return [j["id"] for j in listing()]

    def update(self, other):
        """Jobs of this process put in by hand (mock.patch.dict's way)."""
        with _jobs_lock:
            _here.update(other)

    def values(self):
        return listing()

    def items(self):
        return [(j["id"], j) for j in listing()]

    def clear(self):
        """Every job forgotten (a test's fresh start): this process's, and the rows."""
        with _jobs_lock:
            _here.clear()
        try:
            with db() as con:
                con.execute("DELETE FROM Job")
        except DB_ERRORS:
            pass


_jobs = Registry()


# ------------------------------------------------------------------------------------------------ starting

def _new(kind, explain, details):
    """A new job, running, kept with the others: its row written, its lease taken."""
    job_id = uuid.uuid4().hex[:12]
    job = {"id": job_id, "kind": kind, "state": "running", "log": [], "started": time.time(), "explain": explain,
           "ended": threading.Event(), "mine": True, **details}
    # A job the pages follow by its stages starts at its first; the stage goes into its row with its details, so that any
    # replica says where it is, whatever lines its row has kept.
    if kind in STAGES:
        job["stage"] = 0
    with _jobs_lock:
        _here[job_id] = job
    try:
        with db() as con:
            shared.take_lease(con, lease_name(job_id), LEASE_SECONDS, note=kind)
    except DB_ERRORS:
        pass
    _write(job, force=True)
    _renewing()
    return job


def _ended(job, state):
    """The job's end: its state, its row, its lease given back, and whoever waits for it (a page's form) told at once."""
    job["state"] = state
    job["ended_at"] = time.time()
    if job["kind"] == "build":
        # An app's build these pages started: built or failed, its time, when it ended.
        metrics.build_done("built" if state == "done" else "failed", job["ended_at"] - job["started"], job["ended_at"])
    _write(job, force=True)
    try:
        with db() as con:
            shared.give_back(con, lease_name(job["id"]))
    except DB_ERRORS:
        pass
    job["ended"].set()


def _say(job):
    """A job's say(line): the line in its log, the row written when a second has passed."""
    def say(line):
        job["log"].append(str(line))
        # Where it is now, by what it just said (its stages, when it has them).
        advance(job, str(line))
        _write(job)
    return say


_renewer = []


def _renewing():
    """The thread that renews this process's running jobs' leases, started with the first job."""
    with _jobs_lock:
        if _renewer:
            return
        thread = threading.Thread(target=_renew_loop, name="job-leases", daemon=True)
        _renewer.append(thread)
    thread.start()


def _renew_loop():
    """Every RENEW_EVERY seconds: each running job of this process keeps its lease, and its row its latest lines."""
    while True:
        time.sleep(RENEW_EVERY)
        with _jobs_lock:
            running = [j for j in _here.values() if j["state"] == "running"]
        if not running:
            continue
        try:
            with db() as con:
                for job in running:
                    shared.take_lease(con, lease_name(job["id"]), LEASE_SECONDS, note=job["kind"])
        except DB_ERRORS:
            pass
        for job in running:
            _write(job)


def _forget_old():
    """Keep the last twenty jobs' output; older ones are of no use to anyone: this process's, and the rows."""
    with _jobs_lock:
        for old in sorted(_here.values(), key=lambda j: j["started"])[:-ENDED_KEPT]:
            if old["state"] != "running":
                del _here[old["id"]]
    try:
        with db() as con:
            ended = [r[0] for r in con.execute("SELECT id FROM Job WHERE state <> 'running' ORDER BY started DESC, id")
                     .fetchall()]
            for old in ended[ENDED_KEPT:]:
                con.execute("DELETE FROM Job WHERE id = ?", (old,))
    except DB_ERRORS:
        pass


def start_job(kind, cmd, env=None, explain=None, **details):
    """Run a command in the background; its output is kept for the page to poll. cmd may also be a list of commands,
    run one after the other until one fails (the setup's import, then the song list). env, when given, is the
    commands' environment. explain: what a failed job's output means in the page's words (a function of its lines).
    details (a build's address) stay with the job for the page."""
    job = _new(kind, explain, details)
    # One command, or several in order.
    cmds = cmd if cmd and isinstance(cmd[0], (list, tuple)) else [cmd]
    say = _say(job)

    def run():
        state = "failed"
        try:
            for one in cmds:
                # The tools write UTF-8 (-X utf8); a byte that is not cannot stop the job's log.
                p = subprocess.Popen(one, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                     errors="replace", env=env)
                for line in p.stdout:
                    say(line.rstrip())
                if p.wait() != 0:
                    return
            state = "done"
        except OSError as e:
            say(str(e))
        finally:
            _ended(job, state)

    threading.Thread(target=run, daemon=True).start()
    _forget_old()
    return job["id"]


def start_task(kind, work, **details):
    """Run work(say) in a thread of this process as a job: say(line) adds a line to its output. work returns None when
    it did what it was for, or the words of why it did not (the job then failed, and says that as its why). An exception
    fails the job too, and is in the log of this service. details stay with the job, as start_job's do."""
    job = _new(kind, None, details)
    _run(job, work)
    return job["id"]


def _run(job, work):
    """work(say) for job in a thread of its own, as start_task describes."""
    def run():
        try:
            why = work(_say(job))
        except Exception as e:  # noqa: BLE001 - whatever stops the work, the job must not stay running for ever
            app.logger.exception("job %s failed", job["id"])
            why = f"{e.__class__.__name__}: {e}"
        if why:
            job["why"] = str(why)
        _ended(job, "failed" if why else "done")

    threading.Thread(target=run, daemon=True).start()
    _forget_old()


def start_page_task(kind, work, **details):
    """A form's work as a job, for a page and the API alike (start_task): work(say) runs in the language of the request
    that started it, and notes its changes by whoever sent it, as it would in that request, which has ended by then
    (core.acting_as). It returns what the page says of it, [(tone, words)] in the page's words, and whether it did what it
    was for. Those words are the job's log as plain text, its why when it failed, and what its page shows once it has
    ended (flash_said)."""
    speaking, who = core.lang(), core.acting_who()
    job = _new(kind, None, details)

    def run(say):
        with core.acting_as(speaking, who):
            said, ok = work(say)
        # What the page shows once the job has ended, and the same words in its log for the API.
        job["said"] = said
        for _, words in said:
            say(core.plain(words))
        if ok:
            return None
        # Failed: why, in its own words, the first that says what went wrong.
        bad = [words for tone, words in said if tone == "bad"] or [words for _, words in said]
        return core.plain(bad[0]) if bad else "failed"

    _run(job, run)
    return job["id"]


# ------------------------------------------------------------------------------------------------ following

def _wait(job_id, seconds):
    """The job, once it has ended within seconds (this process's by its event, another replica's by its row), else
    None."""
    job = get(job_id)
    if job is None:
        return None
    if job.get("mine"):
        return job if job["ended"].wait(seconds) else None
    deadline = time.monotonic() + seconds
    while job is not None and job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
        job = get(job_id)
    return job if job is not None and job["state"] != "running" else None


def answer(job_id, endpoint):
    """The answer to a page's form that started a job (start_page_task): its page with what the job said once it ends
    within PAGE_WAIT, as a quick one always answered; otherwise its page following it (?job=)."""
    job = _wait(job_id, PAGE_WAIT)
    if job:
        flash_said(job)
        return redirect(url_for(endpoint))
    return redirect(url_for(endpoint, job=job_id))


def nothing_to_follow(job_id):
    """For a page's ?job=: True when there is no job to follow there, as it has ended (what it said is now on the page) or
    nobody knows it any more; the page is then shown without it. False while it runs."""
    job = get(job_id)
    if job and job["state"] == "running":
        return False
    if job:
        flash_said(job)
    return True


def flash_said(job):
    """What a page's job said, on its page, once (whichever replica shows it: the row says it was shown): its own words, or
    for one stopped by an error of its own (in this service's log), that it did not work."""
    if job.get("shown"):
        return
    if job.get("mine"):
        job["shown"] = True
        _write(job, force=True)
    else:
        # Another replica's job: shown here only when this look is the one that marks it so.
        try:
            kept = json.loads(job.get("said_row") or "{}")
        except ValueError:
            kept = {}
        kept = kept if isinstance(kept, dict) else {}
        try:
            with db() as con:
                con.execute("UPDATE Job SET said = ? WHERE id = ? AND said = ?",
                            (json.dumps({**kept, "shown": True}, ensure_ascii=False), job["id"], job.get("said_row") or ""))
                if con.changes() != 1:
                    return
        except DB_ERRORS:
            return
        job["shown"] = True
    said = job.get("said")
    if said is None and job.get("why") == STOPPED:
        # Ended with the replica that ran it: said so in the page's words.
        said = [("bad", core.t("job.stopped_replica"))]
    if said is None:
        said = [("bad", core.t("job.failed"))] if job["state"] == "failed" else []
    for tone, words in said:
        if words is not None:
            flash(words, tone)


def running_build():
    """The build of the app that runs now, on any replica: this process's, else another's row with its lease held; None
    for none."""
    with _jobs_lock:
        here = next((j for j in _here.values() if j["kind"] == "build" and j["state"] == "running"), None)
    if here is not None:
        return here
    return next((j for j in listing() if j["kind"] == "build" and j["state"] == "running"), None)


def why_failed(job):
    """Why a job failed, in the page's language, when anything says so: a task's own words, or what a command's lines
    mean (its explain); None for a job that did not fail."""
    if job["state"] != "failed":
        return None
    if job.get("why") == STOPPED:
        # Ended with the copy of the admin service that ran it: in the page's words.
        return core.t("job.stopped_replica")
    if job.get("why"):
        return job["why"]
    return job["explain"](job["log"]) if job.get("explain") else None


def view(job):
    """A job as the API shows it: id, kind, state (running, done or failed), started (a Unix time), its last 200 lines of
    output, why it failed, and its details (a build's address, an import's path, a restore's backup)."""
    out = {k: v for k, v in job.items() if k not in PRIVATE and k not in ("log", "said_row", "ended_at")}
    out.update(started=int(job["started"]), log=job["log"][-LOG_KEPT:], why=why_failed(job))
    return out


def listing():
    """The jobs the server keeps (the last twenty ended, and every one running, on any replica), newest first: this
    process's as it has them, the others' from their rows (a running one whose process stopped marked so)."""
    with _jobs_lock:
        here = dict(_here)
    found = dict(here)
    try:
        with db() as con:
            for row in con.execute("SELECT id, kind, state, started, ended, holder, details, log, why, said FROM Job "
                                   "ORDER BY started DESC, id").fetchall():
                if row["id"] in here:
                    continue
                if row["state"] == "running" and shared.lease_holder(con, lease_name(row["id"])) is None:
                    row = _stopped(con, row)
                found[row["id"]] = _from_row(row)
    except DB_ERRORS:
        pass
    return sorted(found.values(), key=lambda j: j["started"], reverse=True)


@app.route(BASE + "/jobs/<job_id>")
def job_status(job_id):
    job = get(job_id) or abort(404)
    # Why it failed, in the page's language: the programs' own lines are in English. Its stage, for a page that follows
    # it by its stages (STAGES), else none.
    return jsonify(state=job["state"], log=job["log"][-LOG_KEPT:], why=why_failed(job), stage=job.get("stage"),
                   failed_at=job.get("failed_at"))
