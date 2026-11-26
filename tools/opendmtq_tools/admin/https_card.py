"""The Settings card's HTTPS group (DB-MSA decision 16): the certificate the server answers HTTPS with, as the edge says
it uses it (data/https/public, which these pages read at OPENDMTQ_HTTPS, else /srv/https): the server's own authority
(ca.crt, made by ./opendmtq up), or a certificate of the owner's that server/edge/check.php passed (edge-owner: its
subject, issuer, names, SHA-256 fingerprint and dates, and whether /ca.crt hands out the owner's authority or none for a
public one), or plain HTTP where the edge has no certificate it can use (edge-plain). The owner's certificate is taken,
checked and put in use where the edge's files are (data/https/serve), by the command line on the server PC, which also
starts the edge again with it: these pages name that command. A host install and the Windows bundle answer on plain HTTP
alone; on Kubernetes the router's certificate is the chart's (router.tls).
"""

import json
import math
import os
import shutil
import subprocess
import tempfile
import time

from markupsafe import Markup, escape
from . import api, core, lifecycle, settings
from .core import Refused, t

# Where the edge says what it uses (compose mounts data/https/public there for these pages; a host install's program
# names its own).
FOLDER_DEFAULT = "/srv/https"
# The Status page says an owner's certificate's end this many days ahead (decision 16), and so does this group's lamp.
ENDING_DAYS = 30


def folder():
    """The folder the edge writes what it uses into."""
    return os.environ.get("OPENDMTQ_HTTPS") or FOLDER_DEFAULT


def owner_in_use():
    """The owner's certificate the edge answers with (its check's description, edge-owner), or None."""
    try:
        with open(os.path.join(folder(), "edge-owner"), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and found.get("ok") else None


def plain_name(name):
    """A certificate's name as a person reads it, as the command line shows it: play.example.org for check.php's
    DNS:play.example.org, 192.168.1.10 for its IP Address:192.168.1.10."""
    kind, _, value = str(name).partition(":")
    return value.strip() if kind in ("DNS", "IP Address") and value else str(name)


def look():
    """The server's HTTPS as the group shows it: {"state": host | helm | owner | own | plain | none, "certificate":
    {subject, issuer, names, fingerprint, begins, ends} or None, "authority": own | owner | public | None}; none before the
    first up (no authority made yet), as the command line's https says it."""
    kind = settings.install_kind()
    if kind in ("host", "windows"):
        return {"state": "host", "certificate": None, "authority": None}
    if kind == "kubernetes":
        return {"state": "helm", "certificate": None, "authority": None}
    owner = owner_in_use()
    if owner is not None:
        cert = {k: owner.get(k) for k in ("subject", "issuer", "fingerprint", "begins", "ends")}
        # Its names as a person reads them (check.php writes them as DNS:x, IP Address:y).
        cert["names"] = [plain_name(n) for n in owner.get("names") or []]
        return {"state": "owner", "certificate": cert, "authority": "owner" if owner.get("authority") == "owner" else "public"}
    if os.path.exists(os.path.join(folder(), "edge-plain")):
        return {"state": "plain", "certificate": None, "authority": None}
    path = os.path.join(folder(), "ca.crt")
    if not os.path.isfile(path):
        # Before the first up: the server's own authority not made yet.
        return {"state": "none", "certificate": None, "authority": None}
    text = settings.read_pem(path)
    return {"state": "own", "certificate": settings.describe_cert(text) if text else None, "authority": "own"}


def commands():
    """The commands that change the certificate: the command line on the server PC (Docker Compose), or the chart's
    router.tls on Kubernetes."""
    if settings.install_kind() == "kubernetes":
        release, ns = lifecycle.kube_names()
        return [f"helm upgrade {release} <chart> -n {ns} --reuse-values --set router.tls.secretName=<secret>"]
    cli = settings.command_line()
    # The command line's twins (cli-host's notes): the check, a certificate of the owner's put in use, the server's own again.
    return [f"{cli} https check <chain.pem> <key.pem> [--ca <ca.pem>]", f"{cli} https use <chain.pem> <key.pem> [--ca <ca.pem>]",
            f"{cli} https own"]


def certificate_card(look_):
    """The certificate in use as its own card (the HTTPS flow's first page, the tile's details): its subject, issuer,
    names, SHA-256 fingerprint, its days from begin to end with how much of them is left (the bar), and what /ca.crt
    hands out. None where no certificate is in use."""
    cert = look_.get("certificate") or {}
    if not cert:
        return None
    begins, ends, now = cert.get("begins"), cert.get("ends"), time.time()
    days = math.floor((ends - now) / 86400) if ends else None
    # How much of its time is left, for the bar: all of it before it begins, none once it has ended.
    left = (max(0.0, min(1.0, (ends - now) / (ends - begins))) if begins and ends and ends > begins else None)
    authority = {"own": "https.authority_own", "owner": "https.authority_owner",
                 "public": "https.authority_public"}.get(look_.get("authority"))
    return {"subject": cert.get("subject") or "", "issuer": cert.get("issuer") or "",
            "names": [plain_name(n) for n in cert.get("names") or []], "fingerprint": cert.get("fingerprint") or "",
            "fingerprint_words": settings.fingerprint_words(cert.get("fingerprint") or ""),
            "begins": settings.day(begins) if begins else "", "ends": settings.day(ends) if ends else "",
            "days": days, "left": left, "ended": bool(ends and ends < now),
            "ending": bool(ends and 0 <= ends - now < ENDING_DAYS * 86400),
            "authority": t(authority) if authority else ""}


def tile(look_):
    """The HTTPS tile on the overview: one sentence of what answers HTTPS (the server's own certificate, or the owner's
    names), and at most two facts (its end with the days left, its issuer or what /ca.crt hands out)."""
    card = certificate_card(look_)
    state = look_["state"]
    if state not in ("own", "owner") or not card:
        return {"sentence": "", "facts": []}
    sentence = t("https.tile_own") if state == "own" else (", ".join(card["names"][:3]) or card["subject"])
    facts = []
    if card["ends"]:
        facts.append(t("https.fact_ended", ends=card["ends"]) if card["ended"] else
                     t("https.fact_ends", ends=card["ends"], days=f"{card['days']:,}"))
    facts.append(t("https.fact_ca_own") if state == "own" else t("https.fact_issuer", issuer=card["issuer"]))
    return {"sentence": sentence, "facts": facts[:2]}


# The check's items in the order the server's check holds a certificate to them, each with check.php's reasons that stop it
# there; a reason none of them names (no PHP, no openssl) stops the first.
CHECK_STEPS = (("cert", ("not_certificate",)), ("key", ("no_key", "key_encrypted", "key_mismatch")),
               ("chain", ("chain",)), ("names", ("names",)), ("dates", ("not_yet", "expired")))


def checklist(out):
    """A certificate's check as the flow shows it, item by item (database_card.checklist's form)."""
    why = out.get("why")
    stop = None if out.get("ok") else next((i for i, (_, reasons) in enumerate(CHECK_STEPS) if why in reasons), 0)
    cert = out.get("certificate") or {}
    facts = {"cert": cert.get("subject", ""), "key": "", "chain": cert.get("issuer", ""),
             "names": ", ".join(cert.get("names") or []),
             "dates": t("https.fact_ends", ends=settings.day(cert["ends"]), days=f"{math.floor((cert['ends'] - time.time()) / 86400):,}")
             if cert.get("ends") else ""}
    labels = {"cert": "https.check_cert", "key": "https.check_key", "chain": "https.check_chain", "names": "https.names",
              "dates": "https.check_dates"}
    items = []
    for i, (key, _) in enumerate(CHECK_STEPS):
        if stop is None or i < stop:
            state, note = "ok", facts[key]
        elif i == stop:
            # The check's own words for its reason, without the sentence's head ("This certificate cannot be used:").
            state, note = "bad", out.get("why_words") or out.get("words", "")
        else:
            state, note = "skip", ""
        items.append({"key": key, "label": t(labels[key]), "state": state, "note": str(note)})
    return items


def view():
    """The HTTPS group as the card shows it: the heading's state and lamp, the certificate's rows, and the command."""
    look_ = look()
    state = look_["state"]
    cert = look_["certificate"] or {}
    ends = cert.get("ends")
    rows = []
    lamp = "off"
    if state == "owner":
        ending = bool(ends and ends - time.time() < ENDING_DAYS * 86400)
        words = t("https.state_ending", ends=settings.day(ends)) if ending else t("https.state_owner")
        lamp = "bad" if ends and ends < time.time() else "wait" if ending else "on"
    elif state == "own":
        words, lamp = t("https.state_own"), "on"
    elif state == "plain":
        words, lamp = t("https.state_plain"), "wait"
    elif state == "none":
        words, lamp = t("https.state_none", cli=settings.command_line()), "wait"
    elif state == "helm":
        words = t("https.state_helm")
    else:
        words = t("https.state_host")
    if cert:
        rows.append({"label": t("https.certificate"), "value": cert.get("subject") or "", "note": ""})
        if cert.get("issuer") and cert.get("issuer") != cert.get("subject"):
            rows.append({"label": t("https.issuer"), "value": cert["issuer"], "note": ""})
        if cert.get("names"):
            rows.append({"label": t("https.names"), "value": ", ".join(cert["names"]), "note": ""})
        rows.append({"label": t("https.fingerprint"), "value": settings.fingerprint_words(cert.get("fingerprint") or ""),
                     "note": "", "code": True})
        if ends:
            rows.append({"label": t("https.ends"), "value": settings.day(ends), "note": "", "bad": ends < time.time()})
        authority = {"own": "https.authority_own", "owner": "https.authority_owner",
                     "public": "https.authority_public"}.get(look_["authority"])
        if authority:
            rows.append({"label": t("https.authority"), "value": t(authority), "note": ""})
    shows_commands = state in ("owner", "own", "plain", "none", "helm")
    return {"look": look_, "state": words, "lamp": lamp, "rows": rows, "tile": tile(look_),
            "card": certificate_card(look_), "cli": settings.command_line(),
            "can_check": state in ("owner", "own", "plain", "none"),
            "by_words": (t("https.by_helm") if state == "helm" else t("https.by_command")) if shows_commands else "",
            "commands": commands() if shows_commands else []}


# ------------------------------------------------------------------------------------------------ a certificate checked

# check.php's reasons (server/edge/check.php), each with the group's words for it.
CHECK_WORDS = {"not_certificate": "https.why_not_certificate", "no_key": "https.why_no_key",
               "key_encrypted": "https.why_key_encrypted", "key_mismatch": "https.why_key_mismatch",
               "not_yet": "https.why_not_yet", "expired": "https.why_expired", "chain": "https.why_chain",
               "no_openssl": "https.why_no_openssl", "mark": "https.why_mark", "no_php": "https.why_no_php"}


def check_command():
    """PHP's command line and the server's own check of an owner's certificate (server/edge/check.php, the one the edge's
    start and the command line run): OPENDMTQ_PHP, else php on the PATH; OPENDMTQ_EDGE_CHECK, else edge/check.php in
    OPENDMTQ_APP (the images' /opt/opendmtq), else the repository's beside these tools. None where either is not there."""
    php = os.environ.get("OPENDMTQ_PHP") or shutil.which("php")
    script = os.environ.get("OPENDMTQ_EDGE_CHECK", "")
    if not script:
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "server")
        for folder in ([os.environ["OPENDMTQ_APP"]] if os.environ.get("OPENDMTQ_APP") else []) + [here, "/server"]:
            candidate = os.path.join(folder, "edge", "check.php")
            if os.path.isfile(candidate):
                script = os.path.normpath(candidate)
                break
    if not php or not script or not os.path.isfile(script):
        return None
    return [php, script]


def given_file(form, files, field, folder):
    """A file the Check's form gives: its upload, written into folder for the check alone (never kept: a key among them),
    or a path on the server PC as it is; "" for neither."""
    upload = files.get(field + "_file") if files else None
    if upload is not None and getattr(upload, "filename", ""):
        data = upload.read(settings.PEM_MAX + 1)
        if len(data) > settings.PEM_MAX:
            raise Refused(400, "bad_pem", t("set.pem_too_big", name=os.path.basename(upload.filename) or field,
                                            max=core.human(settings.PEM_MAX)))
        path = os.path.join(folder, field + ".pem")
        with open(path, "wb") as f:
            f.write(data)
        return path
    return str(form.get(field + "_path") or "").strip()


def check(form, files=None):
    """The HTTPS group's Check: a certificate chain and its key of the owner's (and their authority, for one of their own),
    uploaded or named by a path on the server PC, held to what the server's HTTPS takes (check.php: the key the
    certificate's, the chain whole and ending at the authority or one the system trusts, the names covering the server's
    address, the dates good). Nothing is kept or put in use. {"ok", "why", "words", "certificate"}. Refused where the
    install has no HTTPS door (a host install, the Windows bundle), as the command line's check is there."""
    if settings.install_kind() in ("host", "windows"):
        raise Refused(409, "no_https", t("https.no_door"))
    command = check_command()
    if command is None:
        return {"ok": False, "why": "no_php", "words": t("https.not_checked", why=t("https.why_no_php")), "certificate": None}
    host = core.PUBLIC_HOST.rsplit(":", 1)[0] if core.PUBLIC_HOST.count(":") == 1 else core.PUBLIC_HOST
    with tempfile.TemporaryDirectory(prefix="odq-https-check-") as folder:
        cert = given_file(form, files, "cert", folder)
        key = given_file(form, files, "key", folder)
        ca = given_file(form, files, "ca", folder)
        if not cert or not key:
            raise Refused(400, "bad_pem", t("set.pem_pair"))
        args = command + ["--cert", cert, "--key", key, "--host", host] + (["--ca", ca] if ca else [])
        try:
            p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            answer = json.loads((p.stdout or "").strip().splitlines()[-1])
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
            return {"ok": False, "why": "other", "words": t("https.not_checked", why=t("https.why_other", detail=str(e)[:200])),
                    "certificate": None}
    if not answer.get("ok"):
        why = answer.get("why") or "other"
        words = t("https.why_names", host=host) if why == "names" else \
            t(CHECK_WORDS[why]) if why in CHECK_WORDS else t("https.why_other", detail=str(answer.get("detail", ""))[:200])
        return {"ok": False, "why": why, "words": t("https.not_checked", why=words), "why_words": words, "certificate": None}
    names = [plain_name(n) for n in answer.get("names") or []]
    cert = {"subject": answer.get("subject", ""), "issuer": answer.get("issuer", ""), "names": names,
            "fingerprint": answer.get("fingerprint", ""), "begins": answer.get("begins"), "ends": answer.get("ends"),
            "authority": answer.get("authority")}
    words = t("https.checked", subject=cert["subject"], issuer=cert["issuer"], names=", ".join(names),
              ends=settings.day(cert["ends"]) if cert["ends"] else "?",
              fp=Markup(":<wbr>").join(escape(part) for part in str(cert["fingerprint"] or "").split(":")))
    return {"ok": True, "why": None, "words": words, "certificate": cert}


@api.handler
def server_https_check(args):
    """A certificate of the owner's checked as the server's HTTPS takes one."""
    out = check({"cert_path": args.get("cert", ""), "key_path": args.get("key", ""), "ca_path": args.get("ca") or ""})
    return {"ok": out["ok"], "why": out["why"], "message": core.plain(out["words"]), "certificate": out["certificate"]}


@api.handler
def server_https_get(args):
    """The certificate the server answers HTTPS with."""
    look_ = look()
    return {"state": look_["state"], "certificate": look_["certificate"], "authority": look_["authority"],
            "commands": view()["commands"]}
