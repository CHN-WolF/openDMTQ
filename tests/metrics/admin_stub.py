"""The admin service's figures for the metrics' tests (tests/metrics/run.sh): /opendmtq/admin/metrics answered by
opendmtq_tools.metrics.answer() on the run's SQLite file, as the admin service will answer it, so that the server's
one-PC scrape fetches them, signed with the internal key, and gives the whole server in one answer.

Usage: python3 admin_stub.py TOOLS_FOLDER DATABASE_FILE PORT
"""

import http.server
import os
import sqlite3
import sys

# The tools' package from the repository's folder given (no package of our own is installed).
sys.path.insert(0, sys.argv[1])
from opendmtq_tools import metrics  # noqa: E402 - after the path that holds it

DATABASE = sys.argv[2]


class Db:
    """The data layer's calls the figures use (the Python layer's Database offers the same), on the run's SQLite file."""

    dialect = "sqlite"

    def __init__(self):
        self.con = sqlite3.connect(DATABASE, timeout=5)

    def value(self, sql, params=(), default=None):
        row = self.con.execute(sql, params).fetchone()
        return row[0] if row else default

    def rows(self, sql, params=()):
        return self.con.execute(sql, params).fetchall()

    def execute(self, sql, params=()):
        cur = self.con.execute(sql, params)
        self.con.commit()
        return cur

    def size(self):
        return os.path.getsize(DATABASE)

    def schema_version(self):
        return self.value("SELECT MAX(version) FROM OdqSchema")


class Handler(http.server.BaseHTTPRequestHandler):
    """GET /opendmtq/admin/metrics: the answer of metrics.answer(); everything else 404."""

    def do_GET(self):
        if self.path.split("?")[0] != "/opendmtq/admin/metrics":
            self.send_error(404)
            return
        # The admin pages' own requests as the hook counts them (one each).
        metrics.http_request("metrics", "GET", 200, 0.001)
        status, headers, body = metrics.answer(self.client_address[0], self.headers, database=Db)
        data = body.encode("utf-8")
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        # Quiet: the run's own lines say what happened.
        pass


if __name__ == "__main__":
    metrics.signin("admin", "ok")
    http.server.ThreadingHTTPServer(("0.0.0.0", int(sys.argv[3])), Handler).serve_forever()
