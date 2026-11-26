#!/usr/bin/env bash
# The figures' tests (DESIGN.md 12.1's monitoring part): the PHP side without Apache (tests/metrics/php/unit.php), then
# under Apache as the server runs it (mod_php under prefork, as www-data, the run folder's files, Apache's log piped to the
# reader): N requests from many processes counted exactly, read by promtool, through a graceful restart, every figure of
# DESIGN.md 8.4 there, none of a player's name, id or address in a label, who may read them, METRICS off on the pages,
# the admin service's figures merged on one PC, what Apache passes to the admin service left to it, no file left behind.
# The Python side's own tests are tools/tests/test_metrics.py (the tools' unit tests).
#
# Usage: tests/metrics/run.sh [--only unit|apache]...
#   NAME_PREFIX     names the containers, the network and the image (default odq): <prefix>-metrics-<name>
#   METRICS_SUBNET  the network's addresses (default: Docker's choice), e.g. 192.168.206.128/25
#   REQUESTS        the load's requests (default 20000), at CONCURRENCY at once (default 64)
#   KEEP=1          leaves the containers and the network up after the run
#   OUT             the run's folder (default: a new temporary folder, removed after the run unless KEEP=1)
# Needs Docker.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
NET=$NAME_PREFIX-metrics-net
REQUESTS=${REQUESTS:-20000}
CONCURRENCY=${CONCURRENCY:-64}
only=()
while [ $# -gt 0 ]; do
  case "$1" in
    --only) only+=("$2"); shift 2 ;;
    *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
wants() {
  [ ${#only[@]} -eq 0 ] && return 0
  local o
  for o in "${only[@]}"; do [ "$o" = "$1" ] && return 0; done
  return 1
}

made_out=0
if [ -z "${OUT:-}" ]; then
  OUT=$(mktemp -d "${TMPDIR:-/tmp}/opendmtq-metrics-test.XXXXXX")
  made_out=1
fi
containers=()
# Removes folders the test's containers wrote into. Their files belong to www-data or root, which an unprivileged runner
# (CI's, and .github/ci_local.py's) cannot remove: what the plain rm leaves is removed through a container, as root, in
# the image the run already has. True when nothing of them is left.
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
  [ ${#containers[@]} -gt 0 ] && docker rm -f "${containers[@]}" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  if [ "$made_out" = 1 ]; then wipe "$OUT" || true; fi
}
trap cleanup EXIT
failed=0

if wants unit; then
  echo "-- PHP: the figures without Apache"
  mkdir -p "$OUT/unit"
  docker run --rm -v "$ROOT:/r:ro" -v "$OUT/unit:/out" -e OPENDMTQ_TEST_OUT=/out -w /r php:8.3-cli \
    php tests/metrics/php/unit.php || failed=1
fi

if wants apache; then
  for c in $(docker ps -aq --filter "name=^$NAME_PREFIX-metrics-"); do docker rm -f "$c" >/dev/null; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  if [ -n "${METRICS_SUBNET:-}" ]; then
    docker network create --subnet "$METRICS_SUBNET" "$NET" >/dev/null
  else
    docker network create "$NET" >/dev/null
  fi
  # Addresses inside the network's range, from its own first address.
  SUBNET=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$NET")
  first=$(echo "$SUBNET" | cut -d/ -f1)
  prefix3=$(echo "$first" | cut -d. -f1-3)
  last=$(echo "$first" | cut -d. -f4)
  APACHE_IP=$prefix3.$((last + 20))
  ADMIN_IP=$prefix3.$((last + 21))
  # The run's database (made as a server's start makes it) and Apache's run folder, both www-data's (uid 33).
  wipe "$OUT/data" "$OUT/run"
  mkdir -p "$OUT/data" "$OUT/run/run"
  # The test's container (www-data) writes its notes into the run's folder too.
  chmod 0777 "$OUT"
  chmod -R 0777 "$OUT/data" "$OUT/run"
  docker run --rm -u 33:33 -v "$ROOT:/r:ro" -v "$OUT/data:/data" php:8.3-cli \
    php /r/server/game/bin/setup-db.php /data/dmtq.db3 --migrate-only >/dev/null
  # The admin service's figures, as one PC's admin service gives them (Python 3.12, the tools' metrics module, which
  # needs nothing beyond Python's own library).
  py_image=python:3.12-slim
  docker run -d --name "$NAME_PREFIX-metrics-admin" --network "$NET" --ip "$ADMIN_IP" -u 33:33 \
    -v "$ROOT/tools:/t:ro" -v "$ROOT/server/schema:/server/schema:ro" -v "$ROOT/tests/metrics:/tm:ro" -v "$OUT/data:/data" \
    -e OPENDMTQ_VERSION=0.12.0-test -e PYTHONDONTWRITEBYTECODE=1 "$py_image" \
    python3 /tm/admin_stub.py /t /data/dmtq.db3 8000 >/dev/null
  containers+=("$NAME_PREFIX-metrics-admin")
  # Apache as the server image runs it: www-data, an unprivileged port, the run folder for its own files.
  docker run -d --name "$NAME_PREFIX-metrics-apache" --network "$NET" --ip "$APACHE_IP" -u 33:33 \
    -v "$ROOT:/r:ro" -v "$OUT/data:/data" -v "$OUT/run:/var/opendmtq" \
    -v "$ROOT/tests/metrics/apache/site.conf:/etc/apache2/sites-enabled/000-default.conf:ro" \
    -v "$ROOT/tests/metrics/apache/ports.conf:/etc/apache2/ports.conf:ro" \
    -e APACHE_RUN_DIR=/var/opendmtq/run -e APACHE_LOCK_DIR=/var/opendmtq/run -e APACHE_PID_FILE=/var/opendmtq/run/apache2.pid \
    -e APACHE_LOG_DIR=/var/opendmtq/run -e OPENDMTQ_RUN=/var/opendmtq/run -e DATABASE_URL=sqlite:/data/dmtq.db3 \
    -e OPENDMTQ_VERSION=0.12.0-test -e "ADMIN_URL=http://$ADMIN_IP:8000" php:8.3-apache >/dev/null
  containers+=("$NAME_PREFIX-metrics-apache")
  for _ in $(seq 1 100); do
    docker exec "$NAME_PREFIX-metrics-apache" php -r 'exit(@file_get_contents("http://127.0.0.1:8080/DMQ/rpc") === false ? 1 : 0);' \
      2>/dev/null && break
    sleep 0.2
  done
  # The test's own container: an address of the local network, never the server PC's.
  phase() {
    docker run --rm --network "$NET" -u 33:33 -v "$ROOT:/r:ro" -v "$OUT:/out" -e "OPENDMTQ_TEST_APACHE=http://$APACHE_IP:8080" \
      -w /r php:8.3-cli php tests/metrics/php/apache.php "$@" || failed=1
  }
  load() {
    docker exec "$NAME_PREFIX-metrics-apache" ab -q -n "$1" -c "$2" "http://127.0.0.1:8080/DMQ/rpc" > "$OUT/ab-$3.txt" 2>&1 || failed=1
    grep -E 'Complete requests|Failed requests|Requests per second' "$OUT/ab-$3.txt" | tr -s ' ' | tr '\n' ';'
    echo
  }
  echo "-- Apache: $REQUESTS requests at $CONCURRENCY at once"
  phase warm
  load "$REQUESTS" "$CONCURRENCY" exact
  phase exact "$REQUESTS"
  # promtool reads the scrape as Prometheus would (MON-021).
  if docker run --rm -i --entrypoint promtool prom/prometheus:latest check metrics < "$OUT/scrape.txt" > "$OUT/promtool.txt" 2>&1; then
    echo "PASS [promtool] MON-021 promtool check metrics reads the scrape without a complaint ($(wc -l < "$OUT/scrape.txt") lines)"
  else
    echo "FAIL [promtool] MON-021 promtool check metrics | $(head -5 "$OUT/promtool.txt" | tr '\n' ' ')"
    failed=1
  fi
  echo "-- Apache: the same through a graceful restart"
  docker exec "$NAME_PREFIX-metrics-apache" ab -q -n "$REQUESTS" -c 32 "http://127.0.0.1:8080/DMQ/rpc" > "$OUT/ab-graceful.txt" 2>&1 &
  ab_pid=$!
  sleep 1
  docker exec "$NAME_PREFIX-metrics-apache" apache2ctl -k graceful
  wait "$ab_pid" || failed=1
  grep -E 'Complete requests|Failed requests' "$OUT/ab-graceful.txt" | tr -s ' ' | tr '\n' ';'
  echo
  phase exact "$REQUESTS"
  echo "-- who may read them"
  phase access
  # From the server PC itself (loopback, inside Apache's container) while METRICS_FROM=local.
  code=$(docker exec "$NAME_PREFIX-metrics-apache" php -r '@file_get_contents("http://127.0.0.1:8080/opendmtq/metrics", false,
    stream_context_create(["http" => ["ignore_errors" => true]])); echo explode(" ", $http_response_header[0])[1];')
  if [ "$code" = 200 ]; then echo "PASS [apache] MON-025 local: the server PC itself reads them"; else
    echo "FAIL [apache] MON-025 local: the server PC itself reads them | $code"; failed=1; fi
  phase lan
  echo "-- METRICS off on the pages"
  phase off
  load 300 8 off
  phase off-check
  phase on
  echo "-- no person in the figures, one PC's whole server, what the admin service counts, the files"
  phase private
  phase merge
  if docker run --rm -i --entrypoint promtool prom/prometheus:latest check metrics < "$OUT/scrape-merged.txt" > "$OUT/promtool-merged.txt" 2>&1; then
    echo "PASS [promtool] MON-021 promtool reads the merged answer too"
  else
    echo "FAIL [promtool] MON-021 promtool reads the merged answer | $(head -5 "$OUT/promtool-merged.txt" | tr '\n' ' ')"
    failed=1
  fi
  phase proxied
  phase files
  # What Apache and PHP said meanwhile: no warning of the figures' code in its log.
  if docker logs "$NAME_PREFIX-metrics-apache" 2>&1 | grep -E 'PHP (Warning|Notice|Fatal|Deprecated)' > "$OUT/php-warnings.txt"; then
    echo "FAIL [apache] MON-020 PHP warned in Apache's log | $(head -3 "$OUT/php-warnings.txt" | tr '\n' ' ')"
    failed=1
  else
    echo "PASS [apache] MON-020 PHP warned about nothing in Apache's log"
  fi
fi

if [ "$failed" = 0 ]; then echo "-- metrics tests: all passed"; else echo "-- metrics tests: FAILED"; fi
exit "$failed"
