#!/usr/bin/env bash
# The Server page's Settings card against real servers: the admin service as a host install has it (its .env, its run
# folder, data/ beside them), a MariaDB, a PostgreSQL and a Valkey of the run's own with TLS from a test authority made
# for it (tests/data/php/tls-make.php: the servers' certificate, a client certificate for the account that requires one,
# an encrypted key, another authority), and tests/settings/flows.py taking the card through its pages and its API: tests,
# the refusals' words, moves from SQLite to MariaDB to PostgreSQL and back to SQLite with every row there, a change of how
# the same database is reached, a cache used, tested, emptied and stopped, the figures' and logs' settings. A restart the
# pages ask for (run/restart.request) is made as the host program makes it: the admin service started again with .env's
# settings in its environment.
#
# At the moments flows.py asks for (the first setup's other database while the server is on its file; on PostgreSQL with
# every certificate's row; with Valkey in use), tests/settings/look.js looks in a browser: the pages' measurers at three
# sizes in both languages on the setup's step and its sheet, or on the card's overview, the details and every step of the
# changes, walked with real values against these servers (not sent), the names' column, one main button, the move's form,
# the fingerprints' breaks; its lines count as the flows'.
#
# Usage: tests/settings/run.sh   (NAME_PREFIX, SUBNET (a /24), TAG; KEEP=1 leaves everything up; NO_BUILD=1 uses the images
#                                 already tagged; SHOTS=folder keeps the looks' pictures; NO_LOOK=1 looks at nothing;
#                                 BROWSER_IMAGE as tests/ui/run.sh's)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
HERE=$ROOT/tests/settings
NAME_PREFIX=${NAME_PREFIX:-odq-settings}
SUBNET=${SUBNET:-192.168.230.0/24}
TAG=${TAG:-settings}
NET=$NAME_PREFIX-net
# The /24's first three numbers: every container has an address of its own in it.
BASE=${SUBNET%.*}
MARIADB_IP=$BASE.11
POSTGRES_IP=$BASE.12
VALKEY_IP=$BASE.13
ADMIN_IP=$BASE.20
ADMIN=$NAME_PREFIX-admin
MARIADB=$NAME_PREFIX-mariadb
POSTGRES=$NAME_PREFIX-postgres
VALKEY=$NAME_PREFIX-valkey
TOOLS=$NAME_PREFIX-tools:$TAG
MARIADB_IMAGE=${MARIADB_IMAGE:-mariadb:12.3.3}
POSTGRES_IMAGE=${POSTGRES_IMAGE:-postgres:19.0}
VALKEY_IMAGE=${VALKEY_IMAGE:-valkey/valkey:8.1}
# The pages' suite's browser (tests/ui/run.sh).
BROWSER_IMAGE=${BROWSER_IMAGE:-zenika/alpine-chrome:with-puppeteer}
# Made-up passwords, the run's own.
PASSWORD=settings-pass-1
ROOT_PASSWORD=settings-root-1
CACHE_PASSWORD=cache-pass-1
OWNER_PASSWORD=owner-pass-1
WORK=$(mktemp -d)
INSTALL=$WORK/install
WATCH_PID=

cleanup() {
  if [ -n "$WATCH_PID" ]; then kill "$WATCH_PID" 2>/dev/null || true; fi
  docker rm -f -v "$ADMIN" "$MARIADB" "$POSTGRES" "$VALKEY" "$NAME_PREFIX-driver" "$NAME_PREFIX-browser" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  # What the containers wrote is their users': removed from inside an image.
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh "$TOOLS" -c 'rm -rf /w/* /w/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$WORK" 2>/dev/null || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

if [ -z "${NO_BUILD:-}" ]; then
  # From the repository's root: the image takes the server's migrations' runner and schema too (tools/Dockerfile).
  docker build -q -t "$NAME_PREFIX-toolsbase:$TAG" -f "$ROOT/tools/Dockerfile" "$ROOT" >/dev/null
  docker build -q -t "$TOOLS" --build-arg "BASE=$NAME_PREFIX-toolsbase:$TAG" -f "$HERE/tools.Dockerfile" "$HERE" >/dev/null
fi

docker network create --subnet "$SUBNET" "$NET" >/dev/null
# The install as a host install lays it out: .env and the run folder at its root, data/ beside them.
mkdir -p "$INSTALL/run" "$INSTALL/data/state" "$INSTALL/data/backups" "$INSTALL/data/custom" "$INSTALL/data/apk/out" "$WORK/tls" \
  "$WORK/look"
printf 'PUBLIC_HOST=192.168.1.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD=%s\n' "$OWNER_PASSWORD" > "$INSTALL/.env"
chmod -R a+rwX "$WORK"

# The test authority and its certificates, the servers' addresses their names.
docker run --rm -v "$ROOT:/repo:ro" -v "$WORK/tls:/tls" php:8.3-cli php /repo/tests/data/php/tls-make.php /tls \
  "$MARIADB_IP" "$POSTGRES_IP" "$VALKEY_IP" >/dev/null

# The servers, each with TLS on the test authority's certificate (MariaDB and PostgreSQL take a plain connection too).
docker run -d --name "$MARIADB" --network "$NET" --ip "$MARIADB_IP" --cpus 1 --memory 768m -v "$WORK/tls:/tls:ro" \
  -e MARIADB_ROOT_PASSWORD=$ROOT_PASSWORD -e MARIADB_DATABASE=opendmtq -e MARIADB_USER=opendmtq -e MARIADB_PASSWORD=$PASSWORD \
  "$MARIADB_IMAGE" --innodb-use-native-aio=0 --ssl-ca=/tls/ca.pem --ssl-cert=/tls/server.pem --ssl-key=/tls/server.key >/dev/null
docker run -d --name "$POSTGRES" --network "$NET" --ip "$POSTGRES_IP" --cpus 1 --memory 512m -v "$WORK/tls:/tls:ro" \
  -e POSTGRES_PASSWORD=$ROOT_PASSWORD "$POSTGRES_IMAGE" -c ssl=on -c ssl_cert_file=/tls/server.pem \
  -c ssl_key_file=/tls/server.key -c ssl_ca_file=/tls/ca.pem -c hba_file=/tls/pg_hba.conf >/dev/null
# Valkey: plain on 6379 and TLS on 6380, a password for its default user, and an ACL user limited to the server's keys.
docker run -d --name "$VALKEY" --network "$NET" --ip "$VALKEY_IP" --cpus 1 --memory 256m -v "$WORK/tls:/tls:ro" \
  "$VALKEY_IMAGE" valkey-server --port 6379 --tls-port 6380 --tls-cert-file /tls/server.pem --tls-key-file /tls/server.key \
  --tls-ca-cert-file /tls/ca.pem --tls-auth-clients no --requirepass "$CACHE_PASSWORD" --save "" --appendonly no >/dev/null

# Each ready, with its accounts: opendmtq by password; odq_x509 by a client certificate the authority signed (MariaDB's
# REQUIRE X509, PostgreSQL's cert rule); a database holding another program's table, for the refusal of it.
for _ in $(seq 1 120); do
  docker exec "$MARIADB" mariadb -h127.0.0.1 -uroot -p$ROOT_PASSWORD --skip-ssl-verify-server-cert -e 'SELECT 1' >/dev/null 2>&1 && break
  sleep 1
done
docker exec -i "$MARIADB" mariadb -h127.0.0.1 -uroot -p$ROOT_PASSWORD --skip-ssl-verify-server-cert >/dev/null <<SQL
CREATE DATABASE IF NOT EXISTS odq_x509;
CREATE DATABASE IF NOT EXISTS odq_other;
CREATE TABLE IF NOT EXISTS odq_other.invoices (id INT PRIMARY KEY);
CREATE USER IF NOT EXISTS 'odq_x509'@'%' IDENTIFIED BY '$PASSWORD' REQUIRE X509;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON odq_x509.* TO 'odq_x509'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON odq_other.* TO 'opendmtq'@'%';
FLUSH PRIVILEGES;
SQL
for _ in $(seq 1 120); do
  docker exec "$POSTGRES" psql -h 127.0.0.1 -U postgres -c 'SELECT 1' >/dev/null 2>&1 && break
  sleep 1
done
docker exec -i "$POSTGRES" psql -q -h 127.0.0.1 -U postgres >/dev/null <<SQL
CREATE ROLE opendmtq LOGIN PASSWORD '$PASSWORD';
CREATE DATABASE opendmtq OWNER opendmtq;
CREATE ROLE odq_x509 LOGIN;
CREATE DATABASE odq_x509 OWNER odq_x509;
SQL
for _ in $(seq 1 60); do
  docker exec "$VALKEY" valkey-cli -a "$CACHE_PASSWORD" --no-auth-warning ping 2>/dev/null | grep -q PONG && break
  sleep 1
done
docker exec "$VALKEY" valkey-cli -a "$CACHE_PASSWORD" --no-auth-warning ACL SETUSER odq on ">$CACHE_PASSWORD" "~opendmtq:*" \
  +@all -@dangerous +info +select >/dev/null

# The server's database as its first start makes it (the migrations' runner, on SQLite), and a few players in it.
docker run --rm -u 33:33 -v "$INSTALL/data:/install/data" -v "$ROOT/server:/server:ro" -v "$HERE:/settings:ro" \
  -v "$ROOT/tools:/t:ro" -e PYTHONPATH=/t --entrypoint sh "$TOOLS" -c \
  'php /server/game/bin/setup-db.php /install/data/state/dmtq.db3 --migrate-only >/dev/null && python3 /settings/flows.py seed /install/data/state/dmtq.db3'

# The admin service as the host program starts it: .env's settings in its environment, this install's folders named.
start_admin() {
  local env=() key value
  # .env read as the admin service's user, as the host program and its admin service are one user: the pages write it
  # readable by its owner alone (it holds passwords), which a runner of another user (CI's is not root) may not read.
  while IFS='=' read -r key value; do
    case "$key" in
      DATABASE_*|CACHE_*|METRICS*|LOG_FORMAT|LOG_LEVEL) [ -n "$value" ] && env+=(-e "$key=$value") ;;
    esac
  done < <(docker run --rm -u 33:33 -v "$INSTALL:/install:ro" --entrypoint cat "$TOOLS" /install/.env)
  docker rm -f "$ADMIN" >/dev/null 2>&1 || true
  docker run -d --name "$ADMIN" --network "$NET" --ip "$ADMIN_IP" --cpus 2 --memory 1g -u 33:33 --read-only \
    --tmpfs /tmp:mode=1777 -e OPENDMTQ_HOST_INSTALL=yes -e OPENDMTQ_ENV_FILE=/install/.env -e OPENDMTQ_RUN=/install/run \
    -e OPENDMTQ_ROOT=/install -e OPENDMTQ_STATE=/install/data/state -e OPENDMTQ_DB=/install/data/state/dmtq.db3 \
    -e OPENDMTQ_BACKUPS=/install/data/backups -e OPENDMTQ_CUSTOM=/install/data/custom -e OPENDMTQ_APK=/install/data/apk \
    -e OPENDMTQ_LOGS=/install/data/state/logs -e PUBLIC_HOST=192.168.1.10:8791 -e ADMIN_PASSWORD=$OWNER_PASSWORD \
    -e SERVER_URL=http://127.0.0.1:9 -e PYTHONPATH=/t -e PYTHONDONTWRITEBYTECODE=1 -e TZ=Asia/Seoul "${env[@]}" \
    -v "$INSTALL:/install" -v "$WORK/tls:/certs:ro" -v "$ROOT/tools:/t:ro" -v "$ROOT/server:/server:ro" \
    --entrypoint gunicorn "$TOOLS" --chdir /t -w 1 --threads 4 -b 0.0.0.0:8000 opendmtq_tools.admin:app >/dev/null
}
start_admin
# A look flows.py asks for (look/NAME.request, its words the look's options): the browser on the same network, the card's
# lines in look/NAME.txt, then look/NAME.done.
look() {
  local name=$1 options=$2 shots=${SHOTS:-$WORK/look}
  mkdir -p "$shots" && chmod a+rwx "$shots"
  # shellcheck disable=SC2086  # the options are words on purpose.
  docker run --rm --name "$NAME_PREFIX-browser" --network "$NET" --cpus 2 --memory 2g -e ADMIN="http://$ADMIN_IP:8000" \
    -e PASSWORD=$OWNER_PASSWORD -e OUT=/out -e UI=/ui -e PORTAL=/portal -e MARIADB=$MARIADB_IP -e DB_PASSWORD=$PASSWORD \
    -v "$ROOT/tests/ui:/ui:ro" \
    -v "$ROOT/server/portal:/portal:ro" -v "$HERE:/usr/src/app/settings:ro" -v "$shots:/out" \
    --entrypoint node "$BROWSER_IMAGE" settings/look.js "$name" $options > "$WORK/look/$name.txt" 2>&1 || true
  touch "$WORK/look/$name.done"
}
# The host program's part: a restart the pages ask for starts the admin service again with .env as it is then; and the
# looks.
(
  while true; do
    if [ -f "$INSTALL/run/restart.request" ]; then
      rm -f "$INSTALL/run/restart.request"
      start_admin
    fi
    for request in "$WORK"/look/*.request; do
      [ -e "$request" ] || continue
      name=$(basename "$request" .request)
      options=$(cat "$request")
      rm -f "$request"
      look "$name" "$options"
    done
    sleep 1
  done
) &
WATCH_PID=$!

# The flows, from a container on the same network.
status=0
# The looks' folder for it, unless NO_LOOK.
looks=()
if [ -z "${NO_LOOK:-}" ]; then
  looks=(-v "$WORK/look:/look")
fi
docker run --rm --name "$NAME_PREFIX-driver" --network "$NET" -v "$HERE:/settings:ro" -v "$WORK/tls:/certs:ro" -v "$INSTALL:/install:ro" \
  "${looks[@]}" \
  -e ADMIN="http://$ADMIN_IP:8000" -e OWNER_PASSWORD=$OWNER_PASSWORD -e PASSWORD=$PASSWORD -e CACHE_PASSWORD=$CACHE_PASSWORD \
  -e MARIADB=$MARIADB_IP -e POSTGRES=$POSTGRES_IP -e VALKEY=$VALKEY_IP -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python3 "$TOOLS" -I /settings/flows.py run || status=$?
if [ "$status" -ne 0 ]; then
  echo "--- the admin service's last lines"
  docker logs --tail 40 "$ADMIN" 2>&1 | cut -c1-240
fi
exit "$status"
