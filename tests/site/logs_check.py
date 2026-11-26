#!/usr/bin/env python3
"""The server's log lines as tests/site/roles.sh reads them (MON-054 to MON-057): standard input, a container's lines.

    logs_check.py json                every line one JSON object with time, level, part, logger and message: "yes", or
                                      the first line that is not
    logs_check.py find KEY=VALUE...   the first JSON line whose fields have those values (a value read as JSON when it
                                      reads so: status=200, else as text), as its JSON; nothing when none has
    logs_check.py combined PATH       "yes" when a line is a request to PATH in Apache's combined format, else "no"
"""

import json
import re
import sys

# The fields every JSON line has, as the admin service's own lines have them.
FIELDS = ("time", "level", "part", "logger", "message")


def records(lines):
    """The JSON objects among lines, in order (a line that is no JSON object left out)."""
    out = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def main(argv):
    lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
    if argv[:1] == ["json"]:
        for line in lines:
            try:
                value = json.loads(line)
            except ValueError:
                value = None
            if not isinstance(value, dict) or any(f not in value for f in FIELDS):
                print(f"not a JSON line: {line[:160]}")
                return 0
        print("yes" if lines else "no lines")
        return 0
    if argv[:1] == ["find"]:
        wanted = {}
        for pair in argv[1:]:
            key, value = pair.split("=", 1)
            try:
                wanted[key] = json.loads(value)
            except ValueError:
                wanted[key] = value
        for record in records(lines):
            if all(record.get(k) == v for k, v in wanted.items()):
                print(json.dumps(record, ensure_ascii=False))
                break
        return 0
    if argv[:1] == ["combined"] and len(argv) == 2:
        # Apache's combined format: address, two dashes or names, the time, the request's line, status, bytes, referrer,
        # agent.
        pattern = re.compile(r'^\S+ \S+ \S+ \[[^\]]+\] "[A-Z]+ ' + re.escape(argv[1]) + r'(?:\?\S*)? HTTP/[0-9.]+" [0-9]{3} \S+ "[^"]*" "')
        print("yes" if any(pattern.match(line) for line in lines) else "no")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
