#!/usr/bin/env bash
# The data layer's tests (tests/data/php/run.php) on SQLite and on real MySQL, MariaDB and PostgreSQL servers in
# containers: the oldest version OpenDMTQ works with and the newest of each (MariaDB 10.11 and 12.3, MySQL 8.4 and 9.7,
# PostgreSQL 14 and 19). Each server is started with an account that has only the rights an owner's database account
# needs (SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES on MySQL and MariaDB; the
# database's owner, no superuser, on PostgreSQL), MariaDB with its binary log on (as MySQL has it by default, and as a
# MariaDB that replicates has it), so that what the layer does without triggers is what runs. The tests run in a PHP
# container on the servers' network.
#
# Usage: tests/data/run.sh [--backend NAME]... [--url URL --dialect NAME]... [--only NAME]... [--list]
#   --backend NAME   sqlite, mariadb1011, mariadb123, mysql84, mysql97, pg14, pg19 (default: all of them)
#   --url URL        a server of your own instead (DATABASE_URL's form, its password in it or in
#                    OPENDMTQ_TEST_DATABASE_PASSWORD), for a CI job's service; --dialect names what it is for the summary
#   --only NAME      only the test files tests/data/php/NAME.php (several allowed)
#   --list           the backends and the images they run, and nothing else
#   --up             starts the servers and prints their URLs, runs no test and leaves them up (as KEEP=1)
#   NAME_PREFIX      names the containers, the network and the image (default odq): <prefix>-data-<backend>
#   DATA_SUBNET      the network's addresses (default: Docker's choice), e.g. 192.168.208.0/24
#   TAG              the PHP image's tag (default local); NO_BUILD=1 uses the one already built
#   KEEP=1           leaves the servers, the network and the image up for the next run (which then reuses them)
#   JOBS             how many backends' tests run at once (default 3)
#   DATA_NETWORK     the network the PHP container joins instead of the servers' (host: a CI job's services on localhost)
#   PHP=local        the php on the PATH instead of the container (with pdo_mysql, pdo_pgsql and pdo_sqlite)
# Needs Docker. Every other suite under tests/data/ (tests/data/*.sh) runs after the PHP tests on each backend with
# OPENDMTQ_TEST_DATABASE_URL, OPENDMTQ_TEST_DIALECT and OPENDMTQ_TEST_PHP (the command that runs this PHP) set.
# Each network backend runs a second time as <prefix>-data-<backend>-tls, with the certificates of a test authority
# made for the run (tests/data/php/tls-make.php, in ${TMPDIR:-/tmp}/<prefix>-data-tls) at a fixed address of the
# network (.240 to .245), an account odq_x509 that requires a client certificate, for tests/data/php/tls.php. With --url,
# OPENDMTQ_TEST_TLS (such a folder), OPENDMTQ_TEST_TLS_URL, OPENDMTQ_TEST_TLS_ROOT_URL and OPENDMTQ_TEST_TLS_HOST_NAME
# from the environment are handed on, for a CI job's own.
set -euo pipefail

# The repository: two folders up from this script.
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
# Names: every container, the network and the image carry the prefix, so that two runs on one machine never meet.
NAME_PREFIX=${NAME_PREFIX:-odq}
NET=$NAME_PREFIX-data-net
TAG=${TAG:-local}
IMAGE=$NAME_PREFIX-data-php:$TAG
JOBS=${JOBS:-3}
# The test account's password: made up, the servers live only as long as the run (or KEEP's next runs).
PASSWORD=odq-data-test
# The administrator's password of each server, for setting the test account up.
ROOT_PASSWORD=odq-data-root
# InnoDB's asynchronous I/O without the kernel's AIO contexts: a machine shared with other servers runs out of them
# (fs.aio-max-nr; MySQL then fails to start with io_setup() EAGAIN). The same results, by threads.
INNODB_AIO=--innodb-use-native-aio=0

# Every backend: its image, what it is, and the server's own options. The oldest and the newest of each.
declare -A IMAGES=(
  [mariadb1011]=mariadb:10.11.19 [mariadb123]=mariadb:12.3.3
  [mysql84]=mysql:8.4.13 [mysql97]=mysql:9.7.4
  [pg14]=postgres:14.25 [pg19]=postgres:19.0
)
# The last number of each backend's TLS server's address on the network (its certificate names these addresses only).
declare -A TLS_HOSTS=([mariadb1011]=240 [mariadb123]=241 [mysql84]=242 [mysql97]=243 [pg14]=244 [pg19]=245)
declare -A DIALECTS=(
  [sqlite]=sqlite [mariadb1011]=mariadb [mariadb123]=mariadb [mysql84]=mysql [mysql97]=mysql [pg14]=pgsql [pg19]=pgsql
)
ALL=(sqlite mariadb1011 mariadb123 mysql84 mysql97 pg14 pg19)

backends=()
urls=()
url_dialects=()
only=()
list=0
up=0
# The command line: backends, own servers, test files.
while [ $# -gt 0 ]; do
  case "$1" in
    --backend) backends+=("$2"); shift 2 ;;
    --url) urls+=("$2"); url_dialects+=(""); shift 2 ;;
    --dialect) url_dialects[$((${#urls[@]} - 1))]=$2; shift 2 ;;
    --only) only+=("$2"); shift 2 ;;
    --list) list=1; shift ;;
    --up) up=1; shift ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
# No backend and no server named: all of them.
if [ ${#backends[@]} -eq 0 ] && [ ${#urls[@]} -eq 0 ]; then
  backends=("${ALL[@]}")
fi
# A name that is no backend stops the run before anything starts.
for b in "${backends[@]}"; do
  [ -n "${DIALECTS[$b]:-}" ] || { echo "run.sh: no backend named $b (${ALL[*]})" >&2; exit 2; }
done
if [ "$list" = 1 ]; then
  for b in "${ALL[@]}"; do echo "$b ${IMAGES[$b]:-built in}"; done
  exit 0
fi

# What this run started, so that the end removes exactly that (and nothing that was up before it, with KEEP).
started=()
made_net=0
# The TLS servers' files: kept as long as their servers (a kept run's servers read them again on a reload).
TLS_DIR=${TMPDIR:-/tmp}/$NAME_PREFIX-data-tls
made_tls=0
cleanup() {
  [ "${KEEP:-0}" = 1 ] && return 0
  # Each server with the unnamed volume its image keeps its data in (-v): nothing of the run is left on the machine.
  for c in "${started[@]}"; do docker rm -f -v "$c" >/dev/null 2>&1 || true; done
  [ "$made_net" = 1 ] && docker network rm "$NET" >/dev/null 2>&1 || true
  [ "$made_tls" = 1 ] && rm -rf "$TLS_DIR" || true
  [ "${NO_BUILD:-0}" = 1 ] || [ "${PHP:-}" = local ] || docker image rm "$IMAGE" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# The PHP the tests run in (none to build for the PATH's).
if [ "${NO_BUILD:-0}" != 1 ] && [ "${PHP:-}" != local ]; then
  docker build -q -t "$IMAGE" "$ROOT/tests/data/php" >/dev/null
fi
# The network, unless a kept run left it: with DATA_SUBNET, the addresses Docker hands out on its own kept to the lower
# half of the first 256, away from the TLS servers' fixed ones.
if ! docker network inspect "$NET" >/dev/null 2>&1; then
  # shellcheck source=tests/net.sh
  . "$ROOT/tests/net.sh"
  make_net "$NET" "${DATA_SUBNET:-}" "${DATA_SUBNET:+${DATA_SUBNET%.*/*}.0/25}"
  made_net=1
fi
# The first three numbers of the network's addresses, for the TLS servers' (a network of 256 addresses or more).
NET_BASE=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$NET" | cut -d. -f1-3)
tls_ip_of() { echo "$NET_BASE.${TLS_HOSTS[$1]}"; }

# Starts one server, unless it is running already (a kept run's): its container, with the test account's database.
start_server() {
  local b=$1 c=$NAME_PREFIX-data-$1
  if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null || true)" = true ]; then
    return 0
  fi
  # A stopped one of an earlier run goes with its data's unnamed volume.
  docker rm -f -v "$c" >/dev/null 2>&1 || true
  case "$b" in
    mariadb*)
      # The binary log on, as MySQL has it by default: an account without SUPER may then make no trigger.
      docker run -d --name "$c" --network "$NET" -e MARIADB_ROOT_PASSWORD=$ROOT_PASSWORD -e MARIADB_DATABASE=opendmtq \
        -e MARIADB_USER=opendmtq -e MARIADB_PASSWORD=$PASSWORD "${IMAGES[$b]}" --log-bin=odq-bin --server-id=1 $INNODB_AIO >/dev/null ;;
    mysql*)
      docker run -d --name "$c" --network "$NET" -e MYSQL_ROOT_PASSWORD=$ROOT_PASSWORD -e MYSQL_DATABASE=opendmtq \
        -e MYSQL_USER=opendmtq -e MYSQL_PASSWORD=$PASSWORD "${IMAGES[$b]}" $INNODB_AIO >/dev/null ;;
    pg*)
      docker run -d --name "$c" --network "$NET" -e POSTGRES_PASSWORD=$ROOT_PASSWORD "${IMAGES[$b]}" >/dev/null ;;
  esac
  started+=("$c")
}

# Waits for one server to take connections over TCP (the images' first start runs a server of their own without a
# network first), then gives the test account exactly the rights an owner's account needs, and a second, empty database.
prepare_server() {
  local b=$1 c=$NAME_PREFIX-data-$1 i
  for i in $(seq 1 180); do
    case "$b" in
      mariadb*) docker exec "$c" mariadb -h127.0.0.1 -uroot -p$ROOT_PASSWORD -e 'SELECT 1' >/dev/null 2>&1 && break ;;
      mysql*) docker exec "$c" mysql -h127.0.0.1 -uroot -p$ROOT_PASSWORD -e 'SELECT 1' >/dev/null 2>&1 && break ;;
      pg*) docker exec "$c" psql -h 127.0.0.1 -U postgres -c 'SELECT 1' >/dev/null 2>&1 && break ;;
    esac
    sleep 1
  done
  [ "$i" -lt 180 ] || { echo "run.sh: $b did not start" >&2; docker logs --tail 30 "$c" >&2; return 1; }
  case "$b" in
    mariadb*|mysql*)
      local client=mysql
      [ "${b#mariadb}" != "$b" ] && client=mariadb
      # The image's account has every right on its database: only the ones DESIGN.md names are left (probe A.12).
      docker exec -i "$c" "$client" -h127.0.0.1 -uroot -p$ROOT_PASSWORD >/dev/null 2>&1 <<SQL
CREATE DATABASE IF NOT EXISTS opendmtq_b CHARACTER SET utf8mb4;
REVOKE ALL PRIVILEGES ON opendmtq.* FROM 'opendmtq'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON opendmtq.* TO 'opendmtq'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON opendmtq_b.* TO 'opendmtq'@'%';
FLUSH PRIVILEGES;
SQL
      ;;
    pg*)
      # The account owns its two databases and is no superuser (it makes citext, which PostgreSQL trusts to an owner).
      docker exec -i "$c" psql -q -h 127.0.0.1 -U postgres >/dev/null 2>&1 <<SQL
DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'opendmtq') THEN
  CREATE ROLE opendmtq LOGIN PASSWORD '$PASSWORD'; END IF; END \$\$;
SQL
      for d in opendmtq opendmtq_b; do
        docker exec "$c" psql -q -h 127.0.0.1 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$d'" | grep -q 1 \
          || docker exec "$c" psql -q -h 127.0.0.1 -U postgres -c "CREATE DATABASE $d OWNER opendmtq" >/dev/null
      done
      ;;
  esac
}

# The URL the tests take for a backend (the account's password in it, percent-encoded as DATABASE_URL takes it).
url_of() {
  local b=$1 c=$NAME_PREFIX-data-$1
  case "$b" in
    # SQLite: none, so that each test makes a file in a folder of its own.
    sqlite) echo "" ;;
    mariadb*) echo "mariadb://opendmtq:$PASSWORD@$c:3306/opendmtq" ;;
    mysql*) echo "mysql://opendmtq:$PASSWORD@$c:3306/opendmtq" ;;
    pg*) echo "postgres://opendmtq:$PASSWORD@$c:5432/opendmtq" ;;
  esac
}

# The server's administrator, for the few checks that change the server itself (made read-only, then back): the root of
# the run's own MySQL and MariaDB containers; none for SQLite, PostgreSQL or a server of your own (--url).
root_url_of() {
  local b=$1 c=$NAME_PREFIX-data-$1
  case "$b" in
    mariadb*) echo "mariadb://root:$ROOT_PASSWORD@$c:3306/opendmtq" ;;
    mysql*) echo "mysql://root:$ROOT_PASSWORD@$c:3306/opendmtq" ;;
    *) echo "" ;;
  esac
}

# One backend's TLS server, unless it runs already: the test authority's certificate and key, the authority that
# signs the clients' (MySQL and MariaDB check a client's certificate against it; PostgreSQL too, and its rules come
# from the folder's pg_hba.conf), at the backend's fixed address.
start_tls_server() {
  local b=$1 c=$NAME_PREFIX-data-$1-tls
  if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null || true)" = true ]; then
    return 0
  fi
  docker rm -f -v "$c" >/dev/null 2>&1 || true
  local run=(docker run -d --name "$c" --network "$NET" --ip "$(tls_ip_of "$b")" -v "$TLS_DIR:/tls:ro")
  case "$b" in
    mariadb*)
      "${run[@]}" -e MARIADB_ROOT_PASSWORD=$ROOT_PASSWORD -e MARIADB_DATABASE=opendmtq "${IMAGES[$b]}" $INNODB_AIO \
        --ssl-ca=/tls/ca.pem --ssl-cert=/tls/server.pem --ssl-key=/tls/server.key >/dev/null ;;
    mysql*)
      "${run[@]}" -e MYSQL_ROOT_PASSWORD=$ROOT_PASSWORD -e MYSQL_DATABASE=opendmtq "${IMAGES[$b]}" $INNODB_AIO \
        --ssl-ca=/tls/ca.pem --ssl-cert=/tls/server.pem --ssl-key=/tls/server.key >/dev/null ;;
    pg*)
      "${run[@]}" -e POSTGRES_PASSWORD=$ROOT_PASSWORD "${IMAGES[$b]}" -c ssl=on -c ssl_cert_file=/tls/server.pem \
        -c ssl_key_file=/tls/server.key -c ssl_ca_file=/tls/ca.pem -c hba_file=/tls/pg_hba.conf >/dev/null ;;
  esac
  started+=("$c")
}

# Waits for one TLS server, then makes its account odq_x509: MySQL's and MariaDB's with the test account's password and
# REQUIRE X509 (a client certificate the server's authority signed), PostgreSQL's signed in by its certificate alone
# (pg_hba.conf), the owner of its database.
prepare_tls_server() {
  local b=$1 c=$NAME_PREFIX-data-$1-tls i
  # MariaDB's client from 11.4 checks a server's certificate by default: the test authority is no system's.
  local client=(mysql -h127.0.0.1 -uroot "-p$ROOT_PASSWORD")
  [ "${b#mariadb}" != "$b" ] && client=(mariadb -h127.0.0.1 -uroot "-p$ROOT_PASSWORD" --skip-ssl-verify-server-cert)
  for i in $(seq 1 180); do
    case "$b" in
      mariadb*|mysql*) docker exec "$c" "${client[@]}" -e 'SELECT 1' >/dev/null 2>&1 && break ;;
      pg*) docker exec "$c" psql -h 127.0.0.1 -U postgres -c 'SELECT 1' >/dev/null 2>&1 && break ;;
    esac
    sleep 1
  done
  [ "$i" -lt 180 ] || { echo "run.sh: $b's TLS server did not start" >&2; docker logs --tail 30 "$c" >&2; return 1; }
  case "$b" in
    mariadb*|mysql*)
      docker exec -i "$c" "${client[@]}" >/dev/null 2>&1 <<SQL
CREATE USER IF NOT EXISTS 'odq_x509'@'%' IDENTIFIED BY '$PASSWORD' REQUIRE X509;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON opendmtq.* TO 'odq_x509'@'%';
FLUSH PRIVILEGES;
SQL
      ;;
    pg*)
      docker exec -i "$c" psql -q -h 127.0.0.1 -U postgres >/dev/null 2>&1 <<SQL
DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'odq_x509') THEN
  CREATE ROLE odq_x509 LOGIN; END IF; END \$\$;
SQL
      docker exec "$c" psql -q -h 127.0.0.1 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'opendmtq'" | grep -q 1 \
        || docker exec "$c" psql -q -h 127.0.0.1 -U postgres -c "CREATE DATABASE opendmtq OWNER odq_x509" >/dev/null
      ;;
  esac
}

# The TLS servers' URLs: odq_x509 at the server's address (the only name its certificate holds), and its administrator.
tls_url_of() {
  local b=$1 ip
  ip=$(tls_ip_of "$b")
  case "$b" in
    mariadb*) echo "mariadb://odq_x509:$PASSWORD@$ip:3306/opendmtq" ;;
    mysql*) echo "mysql://odq_x509:$PASSWORD@$ip:3306/opendmtq" ;;
    pg*) echo "postgres://odq_x509@$ip:5432/opendmtq" ;;
  esac
}
tls_root_url_of() {
  local b=$1 ip
  ip=$(tls_ip_of "$b")
  case "$b" in
    mariadb*) echo "mariadb://root:$ROOT_PASSWORD@$ip:3306/opendmtq" ;;
    mysql*) echo "mysql://root:$ROOT_PASSWORD@$ip:3306/opendmtq" ;;
    pg*) echo "postgres://postgres:$ROOT_PASSWORD@$ip:5432/opendmtq" ;;
  esac
}

# The network backends of this run (the TLS servers are theirs).
network_backends=()
for b in "${backends[@]}"; do [ "$b" = sqlite ] || network_backends+=("$b"); done
# The test authority and its certificates, made once for the run (a kept run's servers keep reading them), by PHP's
# openssl in the PHP image (as root there: the servers' key goes to their group, 999).
if [ ${#network_backends[@]} -gt 0 ] && [ ! -f "$TLS_DIR/ca.pem" ]; then
  mkdir -p "$TLS_DIR"
  made_tls=1
  ips=()
  for b in "${!TLS_HOSTS[@]}"; do ips+=("$(tls_ip_of "$b")"); done
  docker run --rm -v "$ROOT:/repo:ro" -v "$TLS_DIR:/tls" php:8.3-cli php /repo/tests/data/php/tls-make.php /tls "${ips[@]}" >/dev/null
fi

# The servers start together (each takes 10 to 60 s), then each is made ready.
for b in "${network_backends[@]}"; do
  start_server "$b"
  start_tls_server "$b"
done
for b in "${network_backends[@]}"; do
  prepare_server "$b"
  prepare_tls_server "$b"
done
# Only the servers: their URLs, as the tests take them, and everything left up.
if [ "$up" = 1 ]; then
  KEEP=1
  for b in "${backends[@]}"; do echo "$b $(url_of "$b")"; done | grep -v '^sqlite $' || true
  for b in "${network_backends[@]}"; do echo "$b-tls $(tls_url_of "$b") (OPENDMTQ_TEST_TLS=$TLS_DIR)"; done
  exit 0
fi

# One backend's tests: the PHP tests, then every other suite under tests/data, each line kept in the backend's log.
LOGS=$(mktemp -d)
run_one() {
  local name=$1 url=$2 dialect=$3 log=$LOGS/$1.log
  local root
  root=$(root_url_of "$name")
  # The TLS server's files and URLs: the run's own backend's, a --url server's from the environment, SQLite's none.
  local tls_dir="" tls_url="" tls_root="" tls_name=""
  if [ -n "${TLS_HOSTS[$name]:-}" ]; then
    tls_dir=$TLS_DIR
    tls_url=$(tls_url_of "$name")
    tls_root=$(tls_root_url_of "$name")
    tls_name=$NAME_PREFIX-data-$name-tls
  elif [ "$name" != sqlite ]; then
    tls_dir=${OPENDMTQ_TEST_TLS:-}
    tls_url=${OPENDMTQ_TEST_TLS_URL:-}
    tls_root=${OPENDMTQ_TEST_TLS_ROOT_URL:-}
    tls_name=${OPENDMTQ_TEST_TLS_HOST_NAME:-}
  fi
  # In the container the folder is /tls, written there too (the ended certificate's swap).
  local mount=()
  [ -n "$tls_dir" ] && mount=(-v "$tls_dir:/tls")
  local php=(docker run --rm --network "${DATA_NETWORK:-$NET}" -v "$ROOT:/repo:ro" "${mount[@]}" -w /repo
             -e "OPENDMTQ_TEST_DATABASE_URL=$url" -e "OPENDMTQ_TEST_DATABASE_PASSWORD=${OPENDMTQ_TEST_DATABASE_PASSWORD:-}"
             -e "OPENDMTQ_TEST_DIALECT=$dialect" -e "OPENDMTQ_TEST_ROOT_URL=$root" -e "OPENDMTQ_TEST_TLS=${tls_dir:+/tls}"
             -e "OPENDMTQ_TEST_TLS_URL=$tls_url" -e "OPENDMTQ_TEST_TLS_ROOT_URL=$tls_root" -e "OPENDMTQ_TEST_TLS_HOST_NAME=$tls_name"
             -e "OPENDMTQ_TEST_ONLY=${only[*]:-}" "$IMAGE")
  # The PATH's php: the same variables in its environment, the repository as the working folder.
  if [ "${PHP:-}" = local ]; then
    php=(env "OPENDMTQ_TEST_DATABASE_URL=$url" "OPENDMTQ_TEST_DATABASE_PASSWORD=${OPENDMTQ_TEST_DATABASE_PASSWORD:-}"
         "OPENDMTQ_TEST_DIALECT=$dialect" "OPENDMTQ_TEST_ROOT_URL=$root" "OPENDMTQ_TEST_TLS=$tls_dir"
         "OPENDMTQ_TEST_TLS_URL=$tls_url" "OPENDMTQ_TEST_TLS_ROOT_URL=$tls_root" "OPENDMTQ_TEST_TLS_HOST_NAME=$tls_name"
         "OPENDMTQ_TEST_ONLY=${only[*]:-}")
  fi
  {
    echo "== $name ($dialect)"
    (cd "$ROOT" && "${php[@]}" php tests/data/php/run.php) || true
    for suite in "$ROOT"/tests/data/*.sh; do
      [ "$(basename "$suite")" = run.sh ] && continue
      [ -n "${only[*]:-}" ] && continue
      OPENDMTQ_TEST_DATABASE_URL=$url OPENDMTQ_TEST_DIALECT=$dialect OPENDMTQ_TEST_PHP="${php[*]} php" "$suite" || true
    done
  } >"$log" 2>&1
}

# Every backend's tests, JOBS at a time (the machine may be shared).
pids=()
names=()
for b in "${backends[@]}"; do
  run_one "$b" "$(url_of "$b")" "${DIALECTS[$b]}" &
  pids+=($!)
  names+=("$b")
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 0.5; done
done
for i in "${!urls[@]}"; do
  run_one "server$i" "${urls[$i]}" "${url_dialects[$i]:-server}" &
  pids+=($!)
  names+=("server$i")
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 0.5; done
done
wait

# The summary: each backend's log, then its count of passed and failed checks; the exit status counts the failures.
failed=0
for n in "${names[@]}"; do
  cat "$LOGS/$n.log"
  p=$(grep -c '^PASS ' "$LOGS/$n.log" || true)
  f=$(grep -c '^FAIL ' "$LOGS/$n.log" || true)
  # A backend whose tests printed nothing at all failed to run: that is a failure too.
  [ "$p" -eq 0 ] && [ "$f" -eq 0 ] && f=1
  echo "== $n: $p passed, $f failed"
  failed=$((failed + f))
done
rm -rf "$LOGS"
echo "== all: $failed failed"
[ "$failed" -eq 0 ]
