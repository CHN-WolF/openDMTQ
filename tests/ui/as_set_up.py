"""The admin pages of a server whose setup is done, for the pages' tests' look at the setup's last step as it ends
(tests/ui/run.sh's resets stage): each step said done, with the game's Android app to build from, as a server that has
imported the game's files, made an account and built its app has them. The stand-in game files hold no client the
patcher would take, so the steps' own looks would say the first one is not done. Nothing else differs: the same app,
its pages and their checks.

    gunicorn --pythonpath tests/ui as_set_up:app
"""

from opendmtq_tools import admin
from opendmtq_tools.admin import setup

# Every step done, as the setup's pages and the status page ask it (setup.steps_done).
setup.steps_done = lambda: {"files": True, "address": True, "players": True, "app": True}
# The client in data/apk/base, as an import leaves the original there.
setup.has_base_apk = lambda: True
setup.base_client = lambda: {"name": "client.apk", "info": {"kind": "original", "version": "1.3.4", "hosts": [], "known": True}}
# What gunicorn serves.
app = admin.app
