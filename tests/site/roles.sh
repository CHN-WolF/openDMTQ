#!/usr/bin/env bash
# The server image's parts (ROLE, DESIGN.md 6.1) on SQLite with the stand-in game files (tests/ui/make_content.php): each
# part answers its own paths and 404 for another part's (the router never sends one), every part its health and
# readiness, all and api the whole server as before, and a ROLE that names no part stops the start (SVC-001 to SVC-012).
# Then readiness says why not, each in its own words, and stays ready with the cache alone away (SVC-013 to SVC-020).
#
# A network database for the cases that need one: the data layer's tests' MariaDB 10.11 (tests/data/run.sh --up), kept
# up after the run as that script keeps it (KEEP).
#
# Usage: tests/site/roles.sh
#   NAME_PREFIX (default odq), TAG (default local), PORT (default 18811), NO_BUILD=1 for the image already built
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-local}
PORT=${PORT:-18811}
IMAGE=opendmtq-server:$TAG
NAME=$NAME_PREFIX-roles
DATA=$(mktemp -d)
failed=0

# What the containers wrote belongs to their user: removed from inside the image.
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run --rm -u 0 -v "$DATA:/d" --entrypoint sh "$IMAGE" -c 'rm -rf /d/* /d/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$DATA" 2>/dev/null || true
}
trap cleanup EXIT

[ -n "${NO_BUILD:-}" ] || docker build -q -t "$IMAGE" "$ROOT/server" >/dev/null
# The image as these checks run it: the server's own, with the two PDO drivers the network databases need added when the
# image has none yet (DESIGN.md 11.1: the server image gets pdo_mysql and pdo_pgsql).
if ! docker run --rm --entrypoint php "$IMAGE" -m | grep -q '^pdo_pgsql$'; then
  docker build -q -t "$IMAGE-drivers" - >/dev/null <<DOCKERFILE
FROM $IMAGE
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libpq-dev libpq5 \
    && docker-php-ext-install pdo_mysql pdo_pgsql && apt-get purge -y --auto-remove libpq-dev \
    && apt-get install -y --no-install-recommends libpq5 && rm -rf /var/lib/apt/lists/*
USER www-data
DOCKERFILE
  IMAGE=$IMAGE-drivers
fi
# The network database, on the data tests' network, which this check's containers join.
DB_URL=$(NAME_PREFIX=$NAME_PREFIX TAG=$TAG "$ROOT/tests/data/run.sh" --up --backend mariadb1011 | awk '$1 == "mariadb1011" { print $2 }')
DB_NET=$NAME_PREFIX-data-net
DB_SERVER=$NAME_PREFIX-data-mariadb1011
mkdir -p "$DATA/content" "$DATA/state" "$DATA/apk" "$DATA/custom/thumbs" "$DATA/https"
chmod -R a+rwX "$DATA"
docker run --rm -u 33:33 -v "$DATA/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php "$IMAGE" /ui/make_content.php /content >/dev/null
# A song's file for the assets, a jacket for the site's /thumbs, and the server's own authority for /ca.crt (made up: any
# PEM-shaped file serves).
printf 'song' > "$DATA/content/web/DMQ/Songs/fixture1.mp3"
printf 'jpeg' > "$DATA/custom/thumbs/fixture1.jpg"
printf -- '-----BEGIN CERTIFICATE-----\nMA==\n-----END CERTIFICATE-----\n' > "$DATA/https/ca.crt"

# One check: PASS or FAIL, with what was seen.
expect() {
  if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: wanted $2, got $3"; failed=1; fi
}
# The status a path answers on this part (GET; Accept as a browser's page asks, so that a page's 404 is the site's own).
code() {
  curl -s -o /dev/null -m 10 -H 'Accept: text/html' -w '%{http_code}' "http://127.0.0.1:$PORT$1" || true
}
# Starts the server as one part ($1), with one more setting of the environment ($2, NAME=value) if given, on the same
# folders each time, and waits for its health.
start() {
  local extra=()
  [ -z "${2:-}" ] || extra=(-e "$2")
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" -u 33:33 --read-only --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 \
    --network "$DB_NET" -e PUBLIC_HOST="127.0.0.1:$PORT" -e ROLE="$1" "${extra[@]}" -v "$DATA/content:/srv/content:ro" -v "$DATA/state:/data" \
    -v "$DATA/apk:/srv/apk:ro" -v "$DATA/custom:/srv/custom:ro" -v "$DATA/https:/srv/https:ro" -p "127.0.0.1:$PORT:8080" \
    "$IMAGE" >/dev/null
  for _ in $(seq 1 60); do
    [ "$(code /opendmtq/health)" = 200 ] && return 0
    sleep 0.5
  done
  echo "FAIL ROLE=$1 did not come up:"; docker logs --tail 20 "$NAME"; failed=1
}

# Every part's paths, and which part answers each (a status other than 404 there; 404 on every other part).
declare -A OWNER=(
  [/DMQ/rpc]=game [/inspection/status.json]=game [/score]=game
  [/DMQ/Songs/fixture1.mp3]=assets [/viewImg/eye/fixture1.png]=assets [/patch/phone_new/1.003.005/android/patch_new.csv.lz4]=assets
  [/]=site [/opendmtq/]=site [/opendmtq/login.php]=site [/opendmtq/style.css]=site [/apk]=site [/windows]=site
  [/thumbs/fixture1.jpg]=site [/ca.crt]=site [/favicon.ico]=site [/robots.txt]=site
  [/live/state]=live [/opendmtq/live-media.php/1/index.m3u8]=live
)
# On the part that owns it, what it answers here: a page, a file, a redirect to the sign-in, a refusal (never 404).
declare -A OWNED=(
  [/DMQ/rpc]=200 [/inspection/status.json]=200 [/score]=302
  [/DMQ/Songs/fixture1.mp3]=200 [/viewImg/eye/fixture1.png]=200 [/patch/phone_new/1.003.005/android/patch_new.csv.lz4]=200
  [/]=302 [/opendmtq/]=302 [/opendmtq/login.php]=200 [/opendmtq/style.css]=200 [/apk]=302 [/windows]=302
  [/thumbs/fixture1.jpg]=200 [/ca.crt]=200 [/favicon.ico]=200 [/robots.txt]=200
  [/live/state]=200 [/opendmtq/live-media.php/1/index.m3u8]=403
)

n=1
for part in all game site live assets api; do
  start "$part"
  for path in "${!OWNER[@]}"; do
    owner=${OWNER[$path]}
    if [ "$part" = all ] || [ "$part" = api ] || [ "$part" = "$owner" ]; then want=${OWNED[$path]}; else want=404; fi
    expect "SVC-00$n ROLE=$part: $path" "$want" "$(code "$path")"
  done
  # Every part: its health, its readiness, and the health check the image and the admin pages read.
  expect "SVC-00$n ROLE=$part: /opendmtq/health" 200 "$(code /opendmtq/health)"
  expect "SVC-00$n ROLE=$part: /opendmtq/ready" 200 "$(code /opendmtq/ready)"
  expect "SVC-00$n ROLE=$part: /opendmtq/health.php" 200 "$(code /opendmtq/health.php)"
  # Its figures for a monitor (when the image has the page that gives them, portal/metrics.php): answered, never 404.
  if docker exec "$NAME" test -f /opt/opendmtq/portal/metrics.php; then
    got=$(code /opendmtq/metrics)
    expect "SVC-010 ROLE=$part: /opendmtq/metrics answers" yes "$([ "$got" != 404 ] && [ "$got" != 000 ] && echo yes || echo "no ($got)")"
  fi
  n=$((n + 1))
done

# A ROLE that names no part: the start stops, saying which parts there are.
docker rm -f "$NAME" >/dev/null 2>&1 || true
said=$(docker run --rm -e PUBLIC_HOST=127.0.0.1 -e ROLE=everything "$IMAGE" 2>&1 || true)
case "$said" in
  *"names no part of the server: all, game, site, live or assets"*) echo "PASS SVC-007 ROLE=everything stops the start, in words" ;;
  *) echo "FAIL SVC-007 ROLE=everything: $said"; failed=1 ;;
esac
# The health check keeps the names its readers know: api for the whole server, a part's own name alone.
start all
expect "SVC-008 health.php says api for the whole server" '"role": "api",' "$(curl -s "http://127.0.0.1:$PORT/opendmtq/health.php" | grep -o '"role": "[a-z]*",')"
expect "SVC-008 readiness says the whole server is all" '"role":"all"' "$(curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -o '"role":"[a-z]*"')"
start site
expect "SVC-008 health.php says a part's own name" '"role": "site",' "$(curl -s "http://127.0.0.1:$PORT/opendmtq/health.php" | grep -o '"role": "[a-z]*",')"
# The SQLite keeper on SQLite only, and not on the assets (which never open the database): its process, by the line of its
# code no other has (the pattern written so that this look's own command line does not match it).
keepers() {
  docker exec "$NAME" sh -c 'grep -l "sleep(8640[0])" /proc/[0-9]*/cmdline 2>/dev/null | wc -l'
}
expect "SVC-009 the SQLite keeper runs beside the site" 1 "$(keepers)"
start site "DATABASE_URL=$DB_URL"
expect "SVC-009 and not on a network database" 0 "$(keepers)"
start assets
expect "SVC-009 nor beside the assets" 0 "$(keepers)"

# Readiness says why not, each in its own words (and its health stays 200: nothing is restarted for it).
why() {
  curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -o '"why":"[a-z_]*"' || echo none
}
start all
# A database newer than this code, then one behind it (written as the database's own file is, by the server's user).
docker exec -i "$NAME" php <<'PHP'
<?php (new PDO('sqlite:/data/dmtq.db3'))->exec("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (99, '9.9.9: made up', 0, '')");
PHP
expect "SVC-013 a database a newer release prepared: not ready" '"why":"schema_ahead"' "$(why)"
expect "SVC-013 and its health answers" 200 "$(code /opendmtq/health)"
docker exec -i "$NAME" php <<'PHP'
<?php (new PDO('sqlite:/data/dmtq.db3'))->exec('DELETE FROM OdqSchema');
PHP
expect "SVC-014 a database the migrations have not prepared: not ready" '"why":"schema_behind"' "$(why)"
docker restart "$NAME" >/dev/null
for _ in $(seq 1 60); do [ "$(code /opendmtq/health)" = 200 ] && break; sleep 0.5; done
expect "SVC-014 the next start prepares it: ready" none "$(why)"
# The client data gone (the game cannot start), the live view's window not writable, the database's folder read-only.
start all
docker exec -u 0 "$NAME" chmod 0555 /data/live
expect "SVC-015 the live view's window not writable: not ready" '"why":"live_folder"' "$(why)"
docker exec -u 0 "$NAME" chmod 0755 /data/live
start game "OPENDMTQ_CONTENT=/nowhere"
expect "SVC-016 no client data on the game: not ready" '"why":"game_data"' "$(why)"
start site
docker exec -u 0 "$NAME" chmod 0555 /data
expect "SVC-017 a database this part cannot write: not ready" '"why":"read_only"' "$(why)"
docker exec -u 0 "$NAME" chmod 0777 /data
docker exec -u 0 "$NAME" mv /data/dmtq.db3 /data/away.db3
expect "SVC-018 no database: not ready" '"why":"database"' "$(why)"
docker exec -u 0 "$NAME" mv /data/away.db3 /data/dmtq.db3
# A network database: ready on it; then its server stops answering (paused), and the probe says so within its 2 seconds;
# then it answers again.
start site "DATABASE_URL=$DB_URL"
expect "SVC-019 on a network database: ready" none "$(why)"
docker pause "$DB_SERVER" >/dev/null
expect "SVC-019 a database server that does not answer: not ready" '"why":"database"' "$(why)"
docker unpause "$DB_SERVER" >/dev/null
expect "SVC-019 and ready again once it answers" none "$(why)"
# The cache alone away: said beside the answer, and the part stays ready (DESIGN.md 7.4).
start site "CACHE_URL=redis://192.0.2.1:6379/0"
expect "SVC-020 a cache that does not answer: still ready" none "$(why)"
expect "SVC-020 and the cache's state beside it" yes "$(curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -Eq '"cache":"(down|none)"' && echo yes || echo no)"

[ "$failed" -eq 0 ] && echo "PASS the server's parts" || echo "FAIL the server's parts"
exit "$failed"
