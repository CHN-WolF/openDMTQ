"""The server's HTTPS certificate on a host install and the Windows bundle (DB-MSA decision 16): the same commands as
Docker Compose's (cli/opendmtq_cli/https.py), in the same words. These installs answer on plain HTTP alone (no edge, and
no HTTPS door of Apache's), so `https` says that, as the admin pages' HTTPS group does, and `https check`, `https use`
and `https own` say there is no HTTPS here to take a certificate.

    ./opendmtq https [check | use | own]     (OpenDMTQ.exe https ... on Windows)
"""

from .paths import CLI, DATA
# After .paths, which puts the command line's modules on the path.
from opendmtq_cli import https, look
from .output import die, ok, say, warn


class HostHttps(https.Place):
    """A host install's HTTPS: none (it answers on plain HTTP alone); the terminal's lines are the program's own."""

    cli = CLI
    has_https = False

    def data(self):
        return DATA

    def address(self):
        # Never asked: nothing here is checked against an address.
        return ""

    def ok(self, msg):
        ok(msg)

    def warn(self, msg):
        warn(msg)

    def say(self, msg=""):
        say(msg)

    def rows(self, pairs):
        for line in look.rows(pairs):
            say(line)

    def die(self, msg):
        die(msg)


def run(name, args):
    """One of the HTTPS commands (https.add_commands' names) on this install."""
    return https.dispatch(https.Https(HostHttps()), name, args)
