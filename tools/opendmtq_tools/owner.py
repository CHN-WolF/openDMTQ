"""The owner's account for the players' site (ServerKey owner in the server's database, {"name", "pass"} as JSON; owner.pass
beside the database until 0.12.0, which the migrations copied in): its ID, and its password as the site's accounts table
keeps one (PBKDF2-SHA256, which the site's PHP checks). The admin pages write it at their start (admin/auth.py) and the
repair writes it again (repair.py); the standard library and the data layer only, so the repair runs without the admin
pages' libraries."""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time

from .data.db import DbError

# The server's secret the site reads the owner's account from (server/portal/auth.php site_owner()).
KEY = "owner"

# An owner's ID the players' site takes (server/portal/auth.php site_owner(), whose sign-in cookie carries 1 to 40 of its
# bytes): any other opens the admin pages and never the site, whose sign-in then answers "Wrong ID or password". The
# command line's copy, for its starts: cli/opendmtq_cli/env.py OWNER_ID.
OWNER_ID = re.compile(r"[A-Za-z0-9._-]{1,40}")

# The rounds of the accounts' passwords (admin/auth.py ACCOUNT_ROUNDS, the site's SITE_ROUNDS): the same number.
ROUNDS = 120000


def password_hash(password, salt=None):
    """A password as the accounts table keeps it: pbkdf2_sha256$<rounds>$<salt, hex>$<hash, hex>."""
    salt = secrets.token_bytes(16) if salt is None else salt
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ROUNDS)
    return f"pbkdf2_sha256${ROUNDS}${salt.hex()}${digest.hex()}"


def password_ok(stored, password):
    """Whether password is the one stored, as password_hash wrote it (with the rounds it was written with)."""
    parts = (stored or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[1].isdigit() or not 1000 <= int(parts[1]) <= 5000000:
        return False
    try:
        salt = bytes.fromhex(parts[2])
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), salt, int(parts[1]))
    return hmac.compare_digest(digest.hex(), parts[3])


def read_key(con):
    """The owner's account as the server's database keeps it: (ID, the password's hash), or None when there is none (or it
    is no account: a row written by hand)."""
    raw = con.value("SELECT secret FROM ServerKey WHERE name = ?", (KEY,))
    try:
        kept = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(kept, dict) or not isinstance(kept.get("name"), str) or not isinstance(kept.get("pass"), str):
        return None
    return kept["name"], kept["pass"]


def write_key(con, user, password, hash_fn=password_hash, check_fn=password_ok):
    """The owner's account in the server's database (con, a handle of the data layer) made right for this ID and password:
    "kept" when it was already (its salt kept, so a sign-in on the site outlives a restart), "written", "removed" (no
    password set: nothing to sign in with on the site either), or "failed" when the database cannot take it."""
    try:
        if not password:
            con.execute("DELETE FROM ServerKey WHERE name = ?", (KEY,))
            return "removed" if con.changes() else "kept"
        kept = read_key(con)
        if kept and kept[0] == user and check_fn(kept[1], password):
            return "kept"
        # One statement: the site reads the old account or the new one, never half of either.
        secret = json.dumps({"name": user, "pass": hash_fn(password)}, ensure_ascii=False, separators=(",", ":"))
        con.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES (?, ?, ?) "
                    "ON CONFLICT (name) DO UPDATE SET secret = excluded.secret, made_at = excluded.made_at",
                    (KEY, secret, int(time.time())))
        return "written"
    except (DbError, sqlite3.Error):
        return "failed"
