#!/usr/bin/env bash
# The game server's own code on one backend against SQLite (tests/game/backends.php: DB-120 to DB-135), as
# tests/data/run.sh runs every suite here: on the database OPENDMTQ_TEST_DATABASE_URL names (OPENDMTQ_TEST_DIALECT says
# which), with the PHP OPENDMTQ_TEST_PHP names (the data tests' image, the repository its working folder). Without them:
# the PHP on the PATH, SQLite against itself.
#
# Usage: tests/data/game.sh
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
if [ -n "${OPENDMTQ_TEST_PHP:-}" ]; then
  # run.sh's command: the PHP container on the servers' network, the repository at /repo, its working folder.
  # shellcheck disable=SC2086  # the command is words, as run.sh made it
  $OPENDMTQ_TEST_PHP tests/game/backends.php
else
  cd "$ROOT" && php tests/game/backends.php
fi
