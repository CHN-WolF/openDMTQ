#!/usr/bin/env bash
# The site's tests (tests/site/run.php) on SQLite and on real MySQL, MariaDB and PostgreSQL servers, the same servers the
# data layer's tests start (tests/data/run.sh --up: MariaDB 10.11 and 12.3, MySQL 8.4 and 9.7, PostgreSQL 14 and 19, each
# with an owner's least rights), in the data tests' PHP container on their network: on each database, the site's lists
# from the same rows are SQLite's (PAGE-300 to PAGE-303), and the site's changes hold (tests/site/changes.php).
#
# Usage: tests/site/run.sh [--backend NAME]... [--url URL --dialect NAME]
#   --backend NAME   sqlite, mariadb1011, mariadb123, mysql84, mysql97, pg14, pg19 (default: all of them)
#   --url URL        a server of your own (DATABASE_URL's form), --dialect what it is (mysql, mariadb, pgsql)
#   NAME_PREFIX, DATA_SUBNET, TAG, JOBS, KEEP   as tests/data/run.sh takes them (the servers are its)
#   OPENDMTQ_SITE_BEFORE   an earlier release's checkout (its server/ folder beside), for PAGE-301 on SQLite
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-local}
JOBS=${JOBS:-3}
NET=$NAME_PREFIX-data-net
IMAGE=$NAME_PREFIX-data-php:$TAG
ALL=(sqlite mariadb1011 mariadb123 mysql84 mysql97 pg14 pg19)
declare -A DIALECTS=(
  [sqlite]=sqlite [mariadb1011]=mariadb [mariadb123]=mariadb [mysql84]=mysql [mysql97]=mysql [pg14]=pgsql [pg19]=pgsql
)

backends=()
urls=()
url_dialects=()
while [ $# -gt 0 ]; do
  case "$1" in
    --backend) backends+=("$2"); shift 2 ;;
    --url) urls+=("$2"); url_dialects+=(""); shift 2 ;;
    --dialect) url_dialects[$((${#urls[@]} - 1))]=$2; shift 2 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
if [ ${#backends[@]} -eq 0 ] && [ ${#urls[@]} -eq 0 ]; then
  backends=("${ALL[@]}")
fi
for b in "${backends[@]}"; do
  [ -n "${DIALECTS[$b]:-}" ] || { echo "run.sh: no backend named $b (${ALL[*]})" >&2; exit 2; }
done

# The servers and the PHP image, as the data layer's tests start them (kept up for this run; KEEP decides about after).
servers=()
for b in "${backends[@]}"; do
  [ "$b" = sqlite ] || servers+=(--backend "$b")
done
# SQLite alone still needs the PHP image: the run starts no server then.
[ ${#servers[@]} -gt 0 ] || servers=(--backend sqlite)
up=$(NAME_PREFIX=$NAME_PREFIX TAG=$TAG DATA_SUBNET=${DATA_SUBNET:-} "$ROOT/tests/data/run.sh" --up "${servers[@]}")
declare -A URLS=()
while read -r name url; do
  [ -n "${name:-}" ] && URLS[$name]=$url
done <<<"$up"
# What this run leaves behind: the servers, the network and the image go unless KEEP=1 (as tests/data/run.sh does).
cleanup() {
  [ "${KEEP:-0}" = 1 ] && return 0
  for b in "${backends[@]}"; do
    [ "$b" = sqlite ] || docker rm -f -v "$NAME_PREFIX-data-$b" >/dev/null 2>&1 || true
  done
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker image rm "$IMAGE" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# An earlier release's tree, mounted beside the repository for PAGE-301.
before=()
if [ -n "${OPENDMTQ_SITE_BEFORE:-}" ]; then
  before=(-v "$(realpath "$OPENDMTQ_SITE_BEFORE"):/before:ro" -e OPENDMTQ_SITE_BEFORE=/before)
fi

LOGS=$(mktemp -d)
run_one() {
  local name=$1 url=$2 dialect=$3
  docker run --rm --network "$NET" -v "$ROOT:/repo:ro" -w /repo "${before[@]}" -e "OPENDMTQ_TEST_DATABASE_URL=$url" \
    -e "OPENDMTQ_TEST_DIALECT=$dialect" "$IMAGE" php tests/site/run.php >"$LOGS/$name.log" 2>&1 || true
}
names=()
for b in "${backends[@]}"; do
  run_one "$b" "${URLS[$b]:-}" "${DIALECTS[$b]}" &
  names+=("$b")
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 0.5; done
done
for i in "${!urls[@]}"; do
  run_one "server$i" "${urls[$i]}" "${url_dialects[$i]:-server}" &
  names+=("server$i")
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 0.5; done
done
wait

# Each backend's lines, then its counts; the exit status counts the failures (a backend that printed nothing failed).
failed=0
for n in "${names[@]}"; do
  echo "== $n"
  cat "$LOGS/$n.log"
  p=$(grep -c '^PASS ' "$LOGS/$n.log" || true)
  f=$(grep -c '^FAIL ' "$LOGS/$n.log" || true)
  [ "$p" -eq 0 ] && [ "$f" -eq 0 ] && f=1
  echo "== $n: $p passed, $f failed"
  failed=$((failed + f))
done
rm -rf "$LOGS"
echo "== all: $failed failed"
[ "$failed" -eq 0 ]
