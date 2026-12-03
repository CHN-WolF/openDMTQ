"""Whether a change touches anything but the guides, for CI (ci.yml's changes job): prints code=true or code=false.

    python3 .github/changes.py <base commit> <head commit>      what the commits between them change
    python3 .github/changes.py - < <paths, one a line>          those paths

A change to the guides alone (README.md, CONTRIBUTING.md, docs/ and the other pages of words below) runs CI's test job,
whose repository checks read them, and skips the heavy jobs, whose builds, programs and tests read none of them. Anything
else is code: a path outside the guides, a guide a heavy job's test reads all the same, no paths at all, or a base that
cannot be told (a new branch, a release's tag, a history written again). Then everything runs. So it does where CI did not
pass on the base of a push (its run failed, or a newer push stopped it): what that commit changed is untested.
"""

import fnmatch
import json
import os
import subprocess
import sys
import urllib.request

# The pages of words for people: none of them is built into anything, served, or read by the heavy jobs' checks.
GUIDES = (
    "README.md",
    "CONTRIBUTING.md",
    "docs/*",
    "arm32/README.md",
    "client/README.md",
    ".github/CODE_OF_CONDUCT.md",
    ".github/SECURITY.md",
    ".github/pull_request_template.md",
    ".github/ISSUE_TEMPLATE/*",
)
# Guides a heavy job reads all the same: the PC client's unit tests hold the launcher's defaults to this one's table.
READ = ("docs/windows-player.md",)


def is_guide(path):
    """A path of the guides alone (fnmatch's * goes into folders too)."""
    return path not in READ and any(fnmatch.fnmatchcase(path, pattern) for pattern in GUIDES)


def changed(base, head):
    """The paths the commits from base to head change, or None when that cannot be told."""
    # No base (a release's tag, a run started by hand) or the zeros of a branch pushed for the first time.
    if not base or not base.strip("0"):
        return None
    try:
        result = subprocess.run(["git", "diff", "--name-only", base, head], capture_output=True, text=True)
    except OSError:
        # No git here to ask.
        return None
    return result.stdout.splitlines() if result.returncode == 0 else None


def passed(base):
    """True when CI passed on the commit base, or where nobody can be asked (no GitHub token: a run on one's own computer).
    False when it did not, or GitHub did not say."""
    token, repo = os.environ.get("GH_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo or os.environ.get("GITHUB_EVENT_NAME") != "push":
        return True
    ask = urllib.request.Request(
        f"{os.environ.get('GITHUB_API_URL') or 'https://api.github.com'}/repos/{repo}/actions/workflows/ci.yml/runs"
        f"?head_sha={base}&status=success&per_page=1",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "changes.py"})
    try:
        with urllib.request.urlopen(ask, timeout=20) as r:
            return int(json.load(r)["total_count"]) > 0
    except (OSError, ValueError, KeyError, TypeError) as e:
        # Everything runs then: a slower run, never an untested commit.
        print(f"changes: GitHub did not say whether CI passed on {base}: {e}", file=sys.stderr)
        return False


def code(paths):
    """True unless every path is one of the guides; no paths is code too (nothing to go by)."""
    return not paths or not all(is_guide(p) for p in paths)


def main():
    if sys.argv[1:] == ["-"]:
        paths = [line.strip() for line in sys.stdin if line.strip()]
    elif len(sys.argv) == 3:
        paths = changed(sys.argv[1], sys.argv[2])
        if paths and not code(paths) and not passed(sys.argv[1]):
            print(f"changes: the guides alone, but CI has not passed on {sys.argv[1]}: everything runs", file=sys.stderr)
            paths = None
    else:
        sys.exit(__doc__)
    print(f"code={'true' if code(paths) else 'false'}")


if __name__ == "__main__":
    main()
