"""One-time sign-in links to the players' site, made here for the API (POST /site/link) as the site makes them for the PC
client's My page on the site (server/portal/auth.php once_issue(), client.php?link): a link that signs a browser in to an
account once, in the minute after it was made, at /opendmtq/login.php?once=<token>.

The server's database keeps them (OneTimeLink: the SHA-256 of the token, the account, the page to go on to, until when;
the token itself is written nowhere), so that any copy of the site takes a link any copy of the admin pages made
(signin-links/ beside the database until 0.12.0, which the migrations copied in). The site takes one by deleting its row,
so that a link opened twice signs in once; links that ran out go whenever a new one is made, on either side.
"""

import hashlib
import re
import secrets
import time

from . import core
from .core import DB_ERRORS, Refused, db

# How long a link works after it was made (seconds): ONCE_LIFE in server/portal/auth.php.
LIFE = 60
# A page of the site to go on to, as the site's safe_next() takes one: a path on this site, nothing that leads elsewhere.
PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.?=&%-]*\Z")


def issue(account, page="/opendmtq/"):
    """A new link that signs a browser in to the players' site as `account` and opens `page` (a path on the site):
    (its address on the site, when it stops working). Refused: a page that is no path on the site (400), or a database
    that cannot keep it (503)."""
    if not PAGE.match(page or ""):
        raise Refused(400, "bad_field", message="next is not a page of the players' site: a path such as "
                                                "/opendmtq/player.php?id=7.")
    now = int(time.time())
    # 32 random bytes in the letters an address keeps as they are: 43 of them, as the site makes its own.
    token = secrets.token_urlsafe(32)
    expires = now + LIFE
    try:
        with db() as con:
            # What ran out: gone, as the site does it.
            con.execute("DELETE FROM OneTimeLink WHERE expires < ?", (now,))
            # One statement: the site finds the whole link or none of it.
            con.execute("INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (?, ?, ?, ?)",
                        (hashlib.sha256(token.encode("ascii")).hexdigest(), account, page, expires))
    except DB_ERRORS as e:
        raise Refused(503, "links_unavailable", message=f"The link could not be kept in the server's database: {e}.")
    return "/opendmtq/login.php?once=" + token, expires
