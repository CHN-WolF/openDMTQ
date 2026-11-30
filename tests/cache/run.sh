#!/usr/bin/env bash
# The cache's tests (DESIGN.md 12.1's cache job): the PHP layer (server/game/src/data/resp.php, cache.php) and the Python
# one (tools/opendmtq_tools/data/cache.py) against real stores in containers: the oldest and the newest of each the server
# works with (Valkey 7.2 and 8.1, Redis 7.2 and 8), each with TLS from a test authority of this run's own, an ACL user
# limited to the cache's prefixes, a store that asks for a client certificate, one whose certificate has ended, and each
# store taken away (stopped: a dropped address; paused: it accepts and never answers) and brought back. Python runs on
# Ubuntu 24.04's redis-py (4.3.4, the tools image's) and on the newest (8.2.0, the Windows zip's), PHP on the server
# image's PHP 8.3, under Apache too (persistent sockets: a cached request sends only its own commands).
#
# Usage: tests/cache/run.sh [--store NAME]... [--only php|python|apache|away]...
#   --store NAME   valkey72, valkey81, redis72, redis8 (default: all four)
#   --only PART    only these parts (default: all)
#   NAME_PREFIX    names the containers, the network and the images (default odq): <prefix>-cache-<name>
#   CACHE_SUBNET   the network's addresses (default: Docker's choice), e.g. 192.168.206.0/24
#   TAG            the Python images' tag (default local); NO_BUILD=1 uses the ones already built
#   KEEP=1         leaves the stores and the network up after the run (the next run starts them anew)
#   OUT            the folder for the test authority, the stores' ACL file and the run folder (default: a new
#                  temporary folder, removed after the run unless KEEP=1)
# Needs Docker.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
NET=$NAME_PREFIX-cache-net
TAG=${TAG:-local}
# The stores' images: the oldest and the newest of each the server works with (DESIGN.md 7.3).
declare -A IMAGES=([valkey72]=valkey/valkey:7.2 [valkey81]=valkey/valkey:8.1 [redis72]=redis:7.2 [redis8]=redis:8)
declare -A SERVERS=([valkey72]=valkey-server [valkey81]=valkey-server [redis72]=redis-server [redis8]=redis-server)
ALL=(valkey72 valkey81 redis72 redis8)
# The made-up administrator of every store, for the checks that look at what the cache wrote.
ADMIN_PASSWORD=odq-cache-admin

stores=()
only=()
while [ $# -gt 0 ]; do
  case "$1" in
    --store) stores+=("$2"); shift 2 ;;
    --only) only+=("$2"); shift 2 ;;
    *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ ${#stores[@]} -gt 0 ] || stores=("${ALL[@]}")
for s in "${stores[@]}"; do
  [ -n "${IMAGES[$s]:-}" ] || { echo "run.sh: no such store: $s" >&2; exit 2; }
done
# True when a part is to run.
wants() {
  [ ${#only[@]} -eq 0 ] && return 0
  local o
  for o in "${only[@]}"; do [ "$o" = "$1" ] && return 0; done
  return 1
}

# The run's own folder: the test authority, the ACL file, the stores' list, the run folder of the away marker.
made_out=0
if [ -z "${OUT:-}" ]; then
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/opendmtq-cache-test.XXXXXX")
  made_out=1
fi
# Open to the stores, which run as their image's user (999) with this folder as their certificates' (/tls): mktemp's
# folder is its maker's alone, and a runner that is not root (CI's) leaves them unable to read a certificate.
chmod 0755 "$OUT"
mkdir -p "$OUT/run"
chmod 0777 "$OUT/run"

# Every container of this run, by name, for the clean-up.
containers=()
# Removes folders the test's containers wrote into. Their files belong to the containers' users, which an
# unprivileged runner (CI's, and .github/ci_local.py's) cannot remove: what the plain rm leaves is removed
# through a container, as root, in the image the run already has. True when nothing of them is left.
wipe() {
  rm -rf "$@" 2>/dev/null && return 0
  local p
  for p in "$@"; do
    # Only what is still there: the plain rm took whatever the runner owns.
    [ -e "$p" ] || continue
    docker run --rm -v "$(dirname "$p"):/w" php:8.3-cli rm -rf "/w/$(basename "$p")" >/dev/null 2>&1 || true
  done
  for p in "$@"; do
    # Something left after both is a real refusal: say so to the caller.
    [ ! -e "$p" ] || return 1
  done
}
cleanup() {
  if [ "${KEEP:-0}" = 1 ]; then
    echo "-- kept: ${containers[*]:-} on $NET, $OUT"
    return
  fi
  [ ${#containers[@]} -gt 0 ] && docker rm -f -v "${containers[@]}" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  if [ "$made_out" = 1 ]; then wipe "$OUT" || true; fi
}
trap cleanup EXIT

# A clean start: this run's containers and network from an earlier kept run go first.
for c in $(docker ps -aq --filter "name=^$NAME_PREFIX-cache-"); do docker rm -f -v "$c" >/dev/null; done
docker network rm "$NET" >/dev/null 2>&1 || true
if [ -n "${CACHE_SUBNET:-}" ]; then
  docker network create --subnet "$CACHE_SUBNET" "$NET" >/dev/null
else
  docker network create "$NET" >/dev/null
fi
# Fixed addresses inside the network's range, so that the stores' certificate can name them.
SUBNET=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$NET")
BASE=$(echo "$SUBNET" | cut -d/ -f1 | awk -F. '{print $1"."$2"."$3}')
declare -A IPS=([valkey72]=$BASE.11 [valkey81]=$BASE.12 [redis72]=$BASE.13 [redis8]=$BASE.14 [mtls]=$BASE.15
  [expired]=$BASE.16 [apache]=$BASE.20)

# The test authority and certificates: every store's container name and address are in the certificate, the alias
# <prefix>-cache-alias (another name of valkey81) is not, so that connecting by it is a wrong name.
names=()
for s in "${ALL[@]}" mtls expired; do names+=("$NAME_PREFIX-cache-$s" "${IPS[$s]}"); done
docker run --rm -v "$ROOT:/r:ro" -v "$OUT:/out" php:8.3-cli php /r/tests/cache/tls-make.php /out "${names[@]}"

# A store: plain on 6379, TLS on 6380 (a client certificate taken when given, unless asked for: mtls), the run's ACL
# users, nothing kept on disk.
start_store() {
  local name=$1 image=$2 server=$3 ip=$4 auth=$5 cert=$6 alias=${7:-}
  local more=()
  [ -n "$alias" ] && more=(--network-alias "$alias")
  docker run -d --name "$NAME_PREFIX-cache-$name" --network "$NET" --ip "$ip" "${more[@]}" --user 999:999 \
    -v "$OUT:/tls:ro" --entrypoint "$server" "$image" --port 6379 --tls-port 6380 --tls-cert-file "/tls/$cert" \
    --tls-key-file /tls/server.key --tls-ca-cert-file /tls/ca.pem --tls-auth-clients "$auth" --aclfile /tls/users.acl \
    --save '' --appendonly no >/dev/null
  containers+=("$NAME_PREFIX-cache-$name")
}
for s in "${stores[@]}"; do
  alias=""
  [ "$s" = valkey81 ] && alias="$NAME_PREFIX-cache-alias"
  start_store "$s" "${IMAGES[$s]}" "${SERVERS[$s]}" "${IPS[$s]}" optional server.pem "$alias"
done
# A store that asks every client for a certificate, and one whose certificate has ended (both Valkey 8.1).
start_store mtls valkey/valkey:8.1 valkey-server "${IPS[mtls]}" yes server.pem
start_store expired valkey/valkey:8.1 valkey-server "${IPS[expired]}" optional server-expired.pem

# Each store answering (its version for the list), by its own command line as the administrator.
cli_of() { case "$1" in valkey*|mtls|expired) echo valkey-cli ;; *) echo redis-cli ;; esac; }
version_of() {
  local name=$1 cli
  cli=$(cli_of "$name")
  for _ in $(seq 1 50); do
    if v=$(docker exec "$NAME_PREFIX-cache-$name" "$cli" -p 6379 --user admin --pass "$ADMIN_PASSWORD" --no-auth-warning \
         INFO server 2>/dev/null | tr -d '\r' | grep -E '^(valkey_version|redis_version):' | sort | tail -1 | cut -d: -f2); then
      [ -n "$v" ] && { echo "$v"; return 0; }
    fi
    sleep 0.2
  done
  echo "run.sh: $name did not answer" >&2
  return 1
}
# The stores' list the tests read: name, its server and version, address, ports, and what is special about it.
{
  echo '['
  first=1
  for s in "${stores[@]}" mtls expired; do
    v=$(version_of "$s")
    kind=redis
    case "$s" in valkey*|mtls|expired) kind=valkey ;; esac
    [ $first = 1 ] || echo ','
    first=0
    printf '{"name": "%s", "server": "%s", "version": "%s", "host": "%s", "ip": "%s", "port": 6379, "tls_port": 6380, "container": "%s", "alias": "%s"}' \
      "$s" "$kind" "$v" "$NAME_PREFIX-cache-$s" "${IPS[$s]}" "$NAME_PREFIX-cache-$s" \
      "$([ "$s" = valkey81 ] && echo "$NAME_PREFIX-cache-alias" || true)"
  done
  echo ']'
} > "$OUT/stores.json"
echo "-- stores: $(tr -d '\n' < "$OUT/stores.json")"

failed=0
# PHP: the server image's PHP 8.3 on the command line, the repository read only.
php_run() {
  docker run --rm --network "$NET" -v "$ROOT:/r:ro" -v "$OUT:/out" -e OPENDMTQ_TEST_CACHE=/out/stores.json \
    -e OPENDMTQ_TEST_TLS=/out -e OPENDMTQ_RUN=/out/run -e "STORE=${STORE:-}" -w /r php:8.3-cli php "$@"
}
# Python: the tools image's redis-py (Ubuntu 24.04's 4.3.4) and the newest (8.2.0, hash-pinned, the Windows zip's).
py_images=()
if wants python || wants away; then
  for flavour in noble py312; do
    image=$NAME_PREFIX-cache-$flavour:$TAG
    if [ "${NO_BUILD:-0}" != 1 ]; then
      docker build -q -t "$image" -f "$ROOT/tests/cache/py/$flavour.Dockerfile" "$ROOT/tests/cache/py" >/dev/null
    fi
    py_images+=("$image")
  done
fi
py_run() {
  local image=$1
  shift
  docker run --rm --network "$NET" -v "$ROOT/tools:/t:ro" -v "$ROOT/server/schema:/server/schema:ro" \
    -v "$ROOT/server/game:/server/game:ro" -v "$OUT:/out" \
    -e OPENDMTQ_TEST_CACHE=/out/stores.json -e OPENDMTQ_TEST_TLS=/out -e PYTHONDONTWRITEBYTECODE=1 \
    -e "OPENDMTQ_TEST_CACHE_PHASE=${PHASE:-}" -e "OPENDMTQ_TEST_CACHE_STORE=${STORE:-}" -w /t "$image" \
    python3 -m unittest "$@"
}

if wants php; then
  echo "-- PHP: settings, the RESP client and the cache on every store"
  php_run tests/cache/php/run.php || failed=1
fi
if wants python; then
  for image in "${py_images[@]}"; do
    echo "-- Python ($image): settings and the cache on every store"
    py_run "$image" tests.test_cache || failed=1
  done
fi

if wants apache; then
  # Apache's processes keep their sockets: a cached request sends its GET and SET only, AUTH and SELECT once a socket.
  echo "-- Apache: persistent sockets"
  docker run -d --name "$NAME_PREFIX-cache-apache" --network "$NET" --ip "${IPS[apache]}" -v "$ROOT:/r:ro" \
    -v "$ROOT/tests/cache/www:/var/www/html:ro" -e OPENDMTQ_RUN=/tmp/run \
    -e "CACHE_URL=redis://odq@$NAME_PREFIX-cache-${stores[0]}:6379/3?prefix=odqt:" -e CACHE_PASSWORD=odq-cache-test \
    php:8.3-apache >/dev/null
  containers+=("$NAME_PREFIX-cache-apache")
  for _ in $(seq 1 50); do
    docker exec "$NAME_PREFIX-cache-apache" php -r 'exit(@file_get_contents("http://127.0.0.1/reuse.php") === false ? 1 : 0);' \
      && break
    sleep 0.2
  done
  STORE=${stores[0]} php_run tests/cache/php/apache.php reset || failed=1
  docker exec "$NAME_PREFIX-cache-apache" ab -q -n 400 -c 8 "http://127.0.0.1/reuse.php" > "$OUT/ab.txt" 2>&1 || failed=1
  # The test reads ab's words where its container has the run's folder.
  STORE=${stores[0]} php_run tests/cache/php/apache.php check /out/ab.txt || failed=1
fi

if wants away; then
  # Each store taken away and brought back: stopped (its address drops: the connect's time limit), then paused (it
  # accepts and never answers: the reads' time limit).
  for s in "${stores[@]}"; do
    c=$NAME_PREFIX-cache-$s
    echo "-- away and back: $s"
    STORE=$s php_run tests/cache/php/away.php before || failed=1
    docker stop -t 1 "$c" >/dev/null
    STORE=$s php_run tests/cache/php/away.php gone || failed=1
    for image in "${py_images[@]}"; do PHASE=gone STORE=$s py_run "$image" tests.test_cache.AwayPhase || failed=1; done
    docker start "$c" >/dev/null
    version_of "$s" >/dev/null
    STORE=$s php_run tests/cache/php/away.php back || failed=1
    for image in "${py_images[@]}"; do PHASE=back STORE=$s py_run "$image" tests.test_cache.AwayPhase || failed=1; done
    docker pause "$c" >/dev/null
    STORE=$s php_run tests/cache/php/away.php paused || failed=1
    for image in "${py_images[@]}"; do PHASE=paused STORE=$s py_run "$image" tests.test_cache.AwayPhase || failed=1; done
    docker unpause "$c" >/dev/null
    STORE=$s php_run tests/cache/php/away.php back || failed=1
  done
fi

if [ "$failed" = 0 ]; then echo "-- cache tests: all passed"; else echo "-- cache tests: FAILED"; fi
exit "$failed"
