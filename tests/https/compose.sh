#!/usr/bin/env bash
# The server's HTTPS with a certificate of the owner's (DB-MSA decision 16) on a Docker Compose server, as its owner goes
# through it with the command line: ./opendmtq https check, the refusals of https use (each reason of the server's own
# check), https use, what https and up say then, up again after the files changed by hand, and https own. The
# certificates are made up (tests/site/https-make.php: an authority of the owner's, one between, a chain and its key for
# play.example.org, an ended one, one for another name, a key under a password, another authority); the check is the
# server's own (server/edge/check.php in the server's image) and the edge the real one (server/edge/start.sh). On a folder
# of this tree with the pages' stand-in game files, under a compose project of its own.
#
# Usage: tests/https/compose.sh     (PORT, default 18781, the server's one port; NAME_PREFIX names the compose project;
#                                     KEEP=1 leaves what is left)
# Needs Docker with Compose, curl and openssl; builds this tree's images under the project's own names.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PORT=${PORT:-18781}
# The compose project: its containers, network and images carry this name, and nothing else's.
PROJECT=${NAME_PREFIX:-odq}-https
PASSWORD=compose-pass
# The address the made-up chain is for, as phones would use it (made up: nothing resolves it, the checks name it).
NAME=play.example.org
HOST=$NAME:$PORT
WORK=$(mktemp -d)
SRV=$WORK/OpenDMTQ
CERTS=$WORK/certs
failures=0

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds.
expect() {
  local name=$1
  shift
  if "$@"; then pass "$name"; else fail "$name"; fi
}
# The HTTP status of an address (000 when nothing answers); more curl options after it.
code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$@" || true; }
# answers <address>: waits until the address answers 200 (two minutes at most).
answers() {
  for _ in $(seq 1 120); do
    [ "$(code "$1")" = 200 ] && return 0
    sleep 1
  done
  return 1
}
# The server's command line, in the server's folder, as its owner runs it; never changing Windows' firewall on a WSL
# machine (OPENDMTQ_NO_FIREWALL).
cli() { (cd "$SRV" && OPENDMTQ_NO_FIREWALL=1 ./opendmtq "$@"); }

cleanup() {
  (cd "$SRV" 2>/dev/null && COMPOSE_PROJECT_NAME=$PROJECT docker compose --profile tools down -v --remove-orphans >/dev/null 2>&1) || true
  # What the containers wrote belongs to their user: removed from inside an image (the edge's, which stays here).
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh nginxinc/nginx-unprivileged:1.27.5-alpine -c 'rm -rf /w/* /w/.[!.]*' \
    >/dev/null 2>&1 || true
  docker image rm "$PROJECT-server:local" "$PROJECT-tools:local" >/dev/null 2>&1 || true
  rm -rf "$WORK" 2>/dev/null || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

# This tree as a folder of its own, as a clone or a release's zip unpacks (without data/ and the scratch folders).
copy_tree() {
  mkdir -p "$SRV"
  tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env -cf - . | tar -x -C "$SRV"
}

# The SHA-256 fingerprint of the certificate the edge answers HTTPS with for the server's name, as openssl writes one.
presented() {
  openssl s_client -connect "127.0.0.1:$PORT" -servername "$NAME" </dev/null 2>/dev/null \
    | openssl x509 -noout -fingerprint -sha256 2>/dev/null | sed 's/.*=//'
}
# The SHA-256 fingerprint of the first certificate in a PEM file.
fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256 | sed 's/.*=//'; }
# The health page over HTTPS at the server's name, by a client that trusts the authority in $1 alone: its status.
trusted() { code --cacert "$1" --resolve "$NAME:$PORT:127.0.0.1" "https://$NAME:$PORT/opendmtq/health.php"; }
# What /ca.crt hands out, on the plain door.
handed() { curl -s -m 10 "http://127.0.0.1:$PORT/ca.crt"; }
# says <log> <words>: the log has the words (a fixed string).
says() { grep -qF -- "$2" "$1"; }
# refused <case> <words> <https use's arguments...>: https use refuses with the words, exit 1; the edge answers as before.
refused() {
  local name=$1 words=$2 before
  shift 2
  before=$(presented)
  if cli https use "$@" > "$WORK/refused.log" 2>&1; then
    fail "$name (taken)"
    return
  fi
  expect "$name" says "$WORK/refused.log" "$words"
  expect "  and the edge answers as before" test "$(presented)" = "$before"
}

# 1. A server set up and running with its own certificate, and the owner's made-up certificates.
copy_tree
printf 'COMPOSE_PROJECT_NAME=%s\nPUBLIC_HOST=%s\nLISTEN_PORT=%s\nADMIN_PASSWORD=%s\n' "$PROJECT" "$HOST" "$PORT" "$PASSWORD" \
  > "$SRV/.env"
mkdir -p "$SRV/data/content" "$CERTS"
docker build -q -t "$PROJECT-server:local" "$SRV/server" >/dev/null
docker run --rm -u "$(id -u):$(id -g)" -v "$SRV/data/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php \
  "$PROJECT-server:local" /ui/make_content.php /content >/dev/null
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$CERTS:/m" -v "$ROOT/tests/site:/t:ro" --entrypoint php \
  "$PROJECT-server:local" /t/https-make.php /m >/dev/null
cli up > "$WORK/up.log" 2>&1 || true
expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
own=$(fingerprint "$SRV/data/https/serve/server.crt")
expect "HTTPS answers with the server's own certificate" test "$(presented)" = "$own"
cli https > "$WORK/https-own.log" 2>&1 || true
sed 's/^/    /' "$WORK/https-own.log"
expect "https says the server's own" says "$WORK/https-own.log" "On, with this server's own certificate authority"
expect "  and what /ca.crt hands out, with its fingerprint" says "$WORK/https-own.log" \
  "This server's own authority: O=OpenDMTQ, CN=OpenDMTQ $NAME, SHA-256 $(fingerprint "$SRV/data/https/ca.crt")"

# 2. A check that keeps nothing.
cli https check "$CERTS/good.pem" "$CERTS/good.key" --ca "$CERTS/ca.pem" > "$WORK/check.log" 2>&1 || true
sed 's/^/    /' "$WORK/check.log"
expect "https check says the owner's chain can be used, what it is" says "$WORK/check.log" \
  "This certificate can be used: O=OpenDMTQ tests, CN=$NAME, issued by O=OpenDMTQ tests, CN=OpenDMTQ test authority between, for 127.0.0.1, localhost, edge, $NAME"
expect "  and keeps nothing" test ! -e "$SRV/data/https/serve/owner" -a ! -e "$SRV/data/https/serve/.owner-new"

# 3. Every reason the server's check refuses one, in words naming the owner's files; nothing changed.
refused "an ended certificate is refused" "This certificate cannot be used: it has ended: the certificate ended at" \
  "$CERTS/expired.pem" "$CERTS/expired.key" --ca "$CERTS/ca.pem"
refused "a key of no certificate here is refused" "$CERTS/stranger.key is not the key of the certificate in $CERTS/good.pem" \
  "$CERTS/good.pem" "$CERTS/stranger.key" --ca "$CERTS/ca.pem"
refused "a key under a password is refused" \
  "the key in $CERTS/locked.key is encrypted, and the server's HTTPS takes a key without a password" \
  "$CERTS/good.pem" "$CERTS/locked.key" --ca "$CERTS/ca.pem"
refused "another server's names are refused" \
  "its names do not cover the server's address, $NAME (it names another.example.org)" \
  "$CERTS/other.pem" "$CERTS/other.key" --ca "$CERTS/ca.pem"
refused "a chain without its authority between is refused" \
  "the chain in $CERTS/alone.pem does not end at the authority in $CERTS/ca.pem" \
  "$CERTS/alone.pem" "$CERTS/good.key" --ca "$CERTS/ca.pem"
refused "a chain another authority did not sign is refused" \
  "the chain in $CERTS/good.pem does not end at the authority in $CERTS/stranger-ca.pem" \
  "$CERTS/good.pem" "$CERTS/good.key" --ca "$CERTS/stranger-ca.pem"
refused "a chain of the owner's authority given as a public one is refused" \
  "does not end at an authority the server trusts (an authority of the owner's is given with --ca)" \
  "$CERTS/good.pem" "$CERTS/good.key"
refused "a key where the chain goes is refused" "$CERTS/good.key holds no certificate" \
  "$CERTS/good.key" "$CERTS/good.key" --ca "$CERTS/ca.pem"
expect "nothing of the owner's is in data/https/serve" test ! -e "$SRV/data/https/serve/owner" -a ! -e "$SRV/data/https/serve/.owner-new"

# 4. The owner's certificate in use: the edge answers with it, a client that trusts the owner's authority reaches the
# server, /ca.crt hands out that authority, https and up say so.
cli https use "$CERTS/good.pem" "$CERTS/good.key" --ca "$CERTS/ca.pem" > "$WORK/use.log" 2>&1 || true
sed 's/^/    /' "$WORK/use.log"
expect "https use says HTTPS answers with the owner's certificate" says "$WORK/use.log" \
  "HTTPS answers with the owner's certificate now; /ca.crt hands out the owner's authority."
expect "the edge answers HTTPS with the owner's certificate" test "$(presented)" = "$(fingerprint "$CERTS/good.pem")"
expect "a client that trusts the owner's authority alone reaches the server over HTTPS" test "$(trusted "$CERTS/ca.pem")" = 200
expect "one that trusts the server's own alone does not" test "$(trusted "$SRV/data/https/ca.crt")" != 200
expect "/ca.crt hands out the owner's authority" test "$(handed)" = "$(cat "$CERTS/ca.pem")"
expect "the key is the data owner's alone" test "$(stat -c %a "$SRV/data/https/serve/owner/server.key")" = 600
cli https > "$WORK/https-owner.log" 2>&1 || true
sed 's/^/    /' "$WORK/https-owner.log"
expect "https names the owner's certificate" says "$WORK/https-owner.log" "On, with the owner's certificate"
expect "  its names" says "$WORK/https-owner.log" "127.0.0.1, localhost, edge, $NAME"
expect "  its fingerprint" says "$WORK/https-owner.log" "SHA-256 $(fingerprint "$CERTS/good.pem")"
expect "  and the owner's authority /ca.crt hands out" says "$WORK/https-owner.log" \
  "The owner's authority: O=OpenDMTQ tests, CN=OpenDMTQ test owner authority"
cli up > "$WORK/up-owner.log" 2>&1 || true
sed 's/^/    /' "$WORK/up-owner.log"
expect "up holds HTTPS to the owner's authority and names the owner's certificate" says "$WORK/up-owner.log" \
  "HTTPS on the same port: https://$HOST/ (the owner's certificate: O=OpenDMTQ tests, CN=$NAME"
expect "  and says its end within 30 days" says "$WORK/up-owner.log" \
  "the owner's certificate the server answers HTTPS with ends on"
expect "  the edge answering with it still" test "$(presented)" = "$(fingerprint "$CERTS/good.pem")"

# 5. A refusal while it is in use changes nothing.
refused "an ended certificate is refused while the owner's is in use" "it has ended" \
  "$CERTS/expired.pem" "$CERTS/expired.key" --ca "$CERTS/ca.pem"

# 6. Files changed by hand since their check: up checks them again, says why they cannot be used, and the edge answers
# with the server's own; https says the owner's are not in use, and why.
cp "$CERTS/other.pem" "$SRV/data/https/serve/owner/server.crt"
cp "$CERTS/other.key" "$SRV/data/https/serve/owner/server.key"
cli up > "$WORK/up-changed.log" 2>&1 || true
sed 's/^/    /' "$WORK/up-changed.log"
expect "up says the owner's certificate cannot be used, and why" says "$WORK/up-changed.log" \
  "cannot be used: its names do not cover the server's address, $NAME (it names another.example.org); HTTPS answers with the server's own"
expect "the edge answers with the server's own again" test "$(presented)" = "$own"
expect "/ca.crt hands out the server's own authority again" test "$(handed)" = "$(cat "$SRV/data/https/ca.crt")"
cli https > "$WORK/https-changed.log" 2>&1 || true
sed 's/^/    /' "$WORK/https-changed.log"
expect "https says the owner's are not in use, and why" says "$WORK/https-changed.log" \
  "not in use: its names do not cover the server's address, $NAME"

# 7. The owner's again, then the server's own: the owner's folder gone, its key with it.
cli https use "$CERTS/good.pem" "$CERTS/good.key" --ca "$CERTS/ca.pem" > "$WORK/use2.log" 2>&1 || true
expect "https use takes the place of the changed files" test "$(presented)" = "$(fingerprint "$CERTS/good.pem")"
cli https own > "$WORK/own.log" 2>&1 || true
sed 's/^/    /' "$WORK/own.log"
expect "https own says the server's own certificate again" says "$WORK/own.log" \
  "HTTPS answers with the server's own certificate again; /ca.crt hands out its authority, SHA-256 $(fingerprint "$SRV/data/https/ca.crt")."
expect "the edge answers with the server's own" test "$(presented)" = "$own"
expect "the owner's folder is gone, its key with it" test ! -e "$SRV/data/https/serve/owner"
expect "/ca.crt hands out the server's own authority" test "$(handed)" = "$(cat "$SRV/data/https/ca.crt")"
cli https own > "$WORK/own2.log" 2>&1 || true
expect "https own again says so and starts nothing" says "$WORK/own2.log" "HTTPS answers with the server's own certificate already."

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) the owner's certificate on Docker Compose: $failures failure(s)"
exit $((failures > 0))
