"""Monitoring's counts of a crowd (tests/game/protocol.sh with CROWD set): the game's calls, sign-ins and saves the crowd
made, read off /opendmtq/metrics before it and after it, each exactly what the crowd did, counted right across Apache's
processes (GAME-303). A scrape with no figures (the page did not answer) fails it.

Usage: python3 tests/game/crowd_counts.py <scrape before> <scrape after> <phones> <plays each>
"""

import re
import sys


def series(path):
    """Every series of a Prometheus text scrape, by its name and labels, as numbers."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^(opendmtq_[a-z_]+(?:\{[^}]*\})?) ([0-9.e+-]+)$", line.strip())
            if m:
                out[m.group(1)] = float(m.group(2))
    return out


def main():
    before, after = series(sys.argv[1]), series(sys.argv[2])
    phones, plays = int(sys.argv[3]), int(sys.argv[4])
    # What the crowd did, by the series that count it: a sign-in at each door per phone, a start and a save per play; each
    # save counted once by the first outcome that applies (each phone's plays are first plays of their charts: a new best,
    # record) and its reward once more (paid), none unpaid.
    want = {
        'opendmtq_signins_total{door="platform",outcome="ok"}': phones,
        'opendmtq_signins_total{door="game",outcome="ok"}': phones,
        'opendmtq_game_calls_total{kind="login",outcome="ok"}': phones,
        'opendmtq_game_calls_total{kind="start",outcome="ok"}': phones * plays,
        'opendmtq_game_calls_total{kind="save",outcome="ok"}': phones * plays,
        'opendmtq_game_call_duration_seconds_count{kind="save"}': phones * plays,
        'opendmtq_saves_total{outcome="record"}': phones * plays,
        'opendmtq_saves_total{outcome="stored"}': 0,
        'opendmtq_saves_total{outcome="unpaid"}': 0,
        'opendmtq_saves_total{outcome="paid"}': phones * plays,
    }
    wrong = {k: after.get(k, 0) - before.get(k, 0) for k, n in want.items() if after.get(k, 0) - before.get(k, 0) != n}
    ok = not wrong and bool(after)
    print(("PASS " if ok else "FAIL ") + "GAME-303 monitoring counts the crowd's sign-ins, calls and saves exactly"
          + ("" if ok else f" | {wrong or 'no scrape'}"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
