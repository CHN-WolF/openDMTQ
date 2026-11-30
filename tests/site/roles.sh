#!/usr/bin/env bash
# The server image's parts (ROLE, DESIGN.md 6.1) on SQLite with the stand-in game files (tests/ui/make_content.php): each
# part answers its own paths and 404 for another part's (the router never sends one), every part its health and
# readiness, all and api the whole server as before, and a ROLE that names no part stops the start (SVC-001 to SVC-012).
# Then readiness says why not, each in its own words, and stays ready with the cache alone away (SVC-013 to SVC-021).
# Then the server's figures: each request counted once, by PHP or by Apache's log, the sign-ins at their doors, the
# refusals before any work, a database failure among the errors, and an asset replica's health check that asks no
# database (SVC-022 to SVC-028).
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
  docker rm -f "$NAME" "$NAME-cache" >/dev/null 2>&1 || true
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
# The stand-in game files and a song's file for the assets, in one run as the image's user (www-data, uid 33): the folders
# make_content.php makes are that user's, which a runner of another user (CI's) may not write in.
docker run --rm -u 33:33 -v "$DATA/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint sh "$IMAGE" -c \
  'php /ui/make_content.php /content >/dev/null && printf song > /content/web/DMQ/Songs/fixture1.mp3'
# A jacket for the site's /thumbs, and the server's own authority for /ca.crt (made up: any PEM-shaped file serves), in
# folders the runner made.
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
# Starts the server as one part ($1), with more settings of the environment after it (NAME=value each) if given, on the
# same folders each time, and waits for its health.
start() {
  local extra=() setting
  for setting in "${@:2}"; do extra+=(-e "$setting"); done
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  # Docker may hold the port of the container just removed for a moment: a few tries, a second apart.
  local try
  for try in 1 2 3 4 5; do
    docker run -d --name "$NAME" -u 33:33 --read-only --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 \
      --network "$DB_NET" -e PUBLIC_HOST="127.0.0.1:$PORT" -e ROLE="$1" "${extra[@]}" -v "$DATA/content:/srv/content:ro" -v "$DATA/state:/data" \
      -v "$DATA/apk:/srv/apk:ro" -v "$DATA/custom:/srv/custom:ro" -v "$DATA/https:/srv/https:ro" -p "127.0.0.1:$PORT:8080" \
      "$IMAGE" >/dev/null && break
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    [ "$try" -lt 5 ] && sleep 1
  done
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
# The cache alone away: said beside the answer with its reason, and the part stays ready (DESIGN.md 7.4); none without
# one; ok with a store that answers (a Valkey of the cache tests' versions on the data network, removed after).
start site "CACHE_URL=redis://192.0.2.1:6379/0"
expect "SVC-020 a cache that does not answer: still ready" none "$(why)"
expect "SVC-020 and the cache's state beside it, with its reason" yes \
  "$(curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -Eq '"cache":"down","cache_why":"[a-z_]+"' && echo yes || echo no)"
start site
expect "SVC-020 no cache: none" yes "$(curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -q '"cache":"none"' && echo yes || echo no)"
docker rm -f "$NAME-cache" >/dev/null 2>&1 || true
docker run -d --name "$NAME-cache" --network "$DB_NET" valkey/valkey:8.1 >/dev/null
for _ in $(seq 1 40); do docker exec "$NAME-cache" valkey-cli ping 2>/dev/null | grep -q PONG && break; sleep 0.25; done
start site "CACHE_URL=redis://$NAME-cache:6379/0"
expect "SVC-021 a cache that answers: ok, and ready" yes \
  "$(curl -s "http://127.0.0.1:$PORT/opendmtq/ready" | grep -q '"ready":true,.*"cache":"ok"' && echo yes || echo no)"
docker rm -f "$NAME-cache" >/dev/null 2>&1 || true
# The site as Docker Compose and the chart run it, with the admin pages passed on (ADMIN_URL: the admin service's address,
# which nothing need answer here): a scrape from the local network (the stack's gateway, as this PC's curl reaches the
# container) still reads the figures, the visitor's address for the admin pages being set on their own paths alone; one a
# proxy passed on (its header) is still refused.
start site "ADMIN_URL=http://192.0.2.1:8000"
expect "SVC-029 behind the admin pages' door, the figures answer a scrape from the local network" 200 "$(code /opendmtq/metrics)"
expect "SVC-029 and refuse one a proxy passed on" 403 \
  "$(curl -s -o /dev/null -m 10 -H 'X-Real-IP: 192.0.2.9' -w '%{http_code}' "http://127.0.0.1:$PORT/opendmtq/metrics" || true)"

# The figures (DESIGN.md 8), read as the server PC reads them (loopback, inside the container), each after a moment for
# Apache's log reader, which writes its sums four times a second: one sample by its whole name, 0 when it is not there.
fig() {
  sleep 1.2
  docker exec "$NAME" php -r 'echo @file_get_contents("http://127.0.0.1:8080/opendmtq/metrics");' \
    | awk -v k="$1" '$1 == k { v = $2 } END { print v + 0 }'
}
# A sign-in on the site's page with an ID and a password (curl's own answer left out).
signin() {
  curl -s -o /dev/null -m 10 --data-urlencode "user=$1" --data-urlencode "password=$2" "http://127.0.0.1:$PORT/opendmtq/login.php"
}
# The same through the PC client's request.
launcher() {
  curl -s -o /dev/null -m 10 --data-urlencode "user=$1" --data-urlencode "password=$2" "http://127.0.0.1:$PORT/opendmtq/client.php?signin"
}
start all
# An account to sign in with, in the site's own form of a password (a made-up one, 1,000 rounds to keep it quick).
docker exec -i "$NAME" php <<'PHP'
<?php $salt = bin2hex(random_bytes(8));
$pass = 'pbkdf2_sha256$1000$' . $salt . '$' . hash_pbkdf2('sha256', 'pass-figures', hex2bin($salt), 1000, 64);
(new PDO('sqlite:/data/dmtq.db3'))->prepare('INSERT INTO SiteUser (name, pass, note, admin, created_at, off, guid) VALUES (?, ?, ?, 0, ?, 0, NULL)')
    ->execute(['figures', $pass, '', time()]);
PHP
page='opendmtq_http_requests_total{part="site",route="site_page",method="GET",code="200"}'
before=$(fig "$page")
for _ in 1 2 3 4 5; do code /opendmtq/login.php >/dev/null; done
expect "SVC-022 five looks at a page: five requests (PHP counts them, Apache's log adds only their bytes)" 5 "$(( $(fig "$page") - before ))"
file='opendmtq_http_requests_total{part="assets",route="songs_file",method="GET",code="200"}'
bytes='opendmtq_http_response_bytes_total{part="assets",route="songs_file"}'
before=$(fig "$file")
before_b=$(fig "$bytes")
for _ in 1 2 3; do code /DMQ/Songs/fixture1.mp3 >/dev/null; done
expect "SVC-023 a file Apache serves itself: counted from its log" 3 "$(( $(fig "$file") - before ))"
expect "SVC-023 with its bytes (three of 4)" 12 "$(( $(fig "$bytes") - before_b ))"
s_ok='opendmtq_signins_total{door="site",outcome="ok"}'
s_wrong='opendmtq_signins_total{door="site",outcome="wrong"}'
l_ok='opendmtq_signins_total{door="launcher",outcome="ok"}'
l_wrong='opendmtq_signins_total{door="launcher",outcome="wrong"}'
b1=$(fig "$s_ok"); b2=$(fig "$s_wrong"); b3=$(fig "$l_ok"); b4=$(fig "$l_wrong")
signin figures wrong-one
signin figures pass-figures
launcher figures wrong-one
launcher figures pass-figures
expect "SVC-024 a wrong password at the site's door" 1 "$(( $(fig "$s_wrong") - b2 ))"
expect "SVC-024 a right one" 1 "$(( $(fig "$s_ok") - b1 ))"
expect "SVC-024 the PC client's wrong one, at the launcher's door" 1 "$(( $(fig "$l_wrong") - b4 ))"
expect "SVC-024 and its right one" 1 "$(( $(fig "$l_ok") - b3 ))"
cross='opendmtq_refusals_total{why="cross_site"}'
b1=$(fig "$cross"); b2=$(fig "$s_wrong")
curl -s -o /dev/null -m 10 -H 'Sec-Fetch-Site: cross-site' --data-urlencode user=figures --data-urlencode password=wrong-one \
  "http://127.0.0.1:$PORT/opendmtq/login.php"
curl -s -o /dev/null -m 10 -H 'Sec-Fetch-Site: cross-site' "http://127.0.0.1:$PORT/opendmtq/client.php?about"
expect "SVC-025 a sign-in form and a PC client's request from another site: two refusals" 2 "$(( $(fig "$cross") - b1 ))"
expect "SVC-025 and no sign-in counted" 0 "$(( $(fig "$s_wrong") - b2 ))"
# Two wrong passwords from this address so far (SVC-024): eight more reach the limit of ten, and the ninth is throttled.
thr='opendmtq_signins_total{door="site",outcome="throttled"}'
rthr='opendmtq_refusals_total{why="throttle"}'
b1=$(fig "$thr"); b2=$(fig "$rthr")
for _ in $(seq 1 9); do signin figures wrong-one; done
expect "SVC-026 past the limit on wrong passwords: one sign-in throttled at the site's door" 1 "$(( $(fig "$thr") - b1 ))"
expect "SVC-026 and a refusal before any work" 1 "$(( $(fig "$rthr") - b2 ))"
# The database's file unreadable for one look at a page: the site's line in the log, and the error counted.
dberr='opendmtq_errors_total{part="site",kind="database"}'
b1=$(fig "$dberr")
mode=$(docker exec "$NAME" stat -c %a /data/dmtq.db3)
docker exec -u 0 "$NAME" chmod 000 /data/dmtq.db3
code /opendmtq/login.php >/dev/null
docker exec -u 0 "$NAME" chmod "$mode" /data/dmtq.db3
expect "SVC-027 a database failure the site writes to its log: counted among the errors" yes \
  "$([ "$(( $(fig "$dberr") - b1 ))" -ge 1 ] && echo yes || echo no)"
expect "SVC-027 and its line in the log as before" yes \
  "$(docker logs "$NAME" 2>&1 | grep -q 'opendmtq: the site cannot reach its database: ' && echo yes || echo no)"
# An asset replica given a database it can never reach: its health check answers without asking it.
start assets "DATABASE_URL=mysql://opendmtq:none@192.0.2.1:3306/opendmtq"
for _ in 1 2 3; do code /opendmtq/health.php >/dev/null; done
expect "SVC-028 an asset replica's health check asks no database" 0 \
  "$(docker logs "$NAME" 2>&1 | grep -c 'cannot reach its database' || true)"

# The server's logs (DESIGN.md 8.3): LOG_FORMAT and LOG_LEVEL as the environment says them, or the admin pages' setting in
# the database where it says none, from the part's start (MON-054 to MON-057), read by tests/site/logs_check.py.
logs_check() { python3 "$ROOT/tests/site/logs_check.py" "$@"; }
# The part's standard output and its standard error since its start, each alone.
out_of() { docker logs "$NAME" 2>/dev/null; }
# shellcheck disable=SC2069  # Its standard error alone: the errors into the pipe, the output to nothing.
err_of() { docker logs "$NAME" 2>&1 >/dev/null; }
# A page with a query, a referrer and an agent that holds a quote and Korean, then one more with the database's file
# unreadable (the site's own line in the log), then a moment for the logs' readers.
some_lines() {
  curl -s -o /dev/null -m 10 -A 'Agent "q" 한글' -H 'Referer: http://192.168.1.10:8791/opendmtq/' \
    "http://127.0.0.1:$PORT/opendmtq/login.php?from=logs" || true
  local mode
  mode=$(docker exec "$NAME" stat -c %a /data/dmtq.db3)
  docker exec -u 0 "$NAME" chmod 000 /data/dmtq.db3
  code /opendmtq/login.php >/dev/null
  docker exec -u 0 "$NAME" chmod "$mode" /data/dmtq.db3
  sleep 1
}
# A setting as the admin pages keep it (ServerState: its key, its JSON text): through the running part's own PHP, or a
# container of the image's own while none runs.
KEEP_SETTING='$d = new PDO("sqlite:/data/dmtq.db3");
  $d->prepare("INSERT OR REPLACE INTO ServerState (name, value, changed_at) VALUES (?, ?, ?)")->execute([$argv[1], $argv[2], time()]);'
pages_set() {
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null || true)" = true ]; then
    docker exec "$NAME" php -r "$KEEP_SETTING" "$1" "$2"
  else
    docker run --rm -u 33:33 -v "$DATA/state:/data" --entrypoint php "$IMAGE" -r "$KEEP_SETTING" "$1" "$2"
  fi
}
# Nothing set: the lines as always, the requests in Apache's combined format on standard output, PHP's on standard error.
start site
some_lines
expect "MON-055 nothing set: the requests in Apache's combined lines" yes "$(out_of | logs_check combined /opendmtq/login.php)"
expect "MON-055 and the site's own line on standard error, as PHP writes it" yes \
  "$(err_of | grep -q '^\[[0-9][0-9]-[A-Za-z]*-[0-9]* [0-9:]* [^]]*\] opendmtq: the site cannot reach its database' && echo yes || echo no)"
# LOG_FORMAT=json: every line on standard output a JSON object (the start's own too), none on standard error; a request's
# with its fields, the site's own line as a warning of PHP's, the health checks left out as the admin pages' copy has it.
start site LOG_FORMAT=json
some_lines
expect "MON-054 json: every line a JSON object with its time, level, part, logger and message" yes "$(out_of | logs_check json)"
expect "MON-054 and nothing on standard error" 0 "$(err_of | grep -c . || true)"
req=$(out_of | logs_check find logger=access path=/opendmtq/login.php query=from=logs)
expect "MON-054 a request's line, with its fields" "200 GET site site_page http://192.168.1.10:8791/opendmtq/ Agent \"q\" 한글" \
  "$(printf '%s' "$req" | python3 -c 'import json, sys; r = json.load(sys.stdin); print(r["status"], r["method"], r["part"], r["route"], r["referrer"], r["agent"])' 2>/dev/null || true)"
expect "MON-054 the site's own line, a warning of PHP's" yes \
  "$(out_of | logs_check find logger=php level=warning | grep -q 'the site cannot reach its database' && echo yes || echo no)"
expect "MON-054 the health checks left out" "" "$(out_of | logs_check find logger=access path=/opendmtq/health)"
# LOG_LEVEL: warning, the problems only (a page answered 200 has no line, the site's own line stays); debug, everything
# (the health checks too).
start site LOG_FORMAT=json LOG_LEVEL=warning
some_lines
expect "MON-056 warning: a page answered 200 has no line" "" "$(out_of | logs_check find logger=access path=/opendmtq/login.php)"
expect "MON-056 and the site's own line stays" yes \
  "$(out_of | logs_check find logger=php level=warning | grep -q 'the site cannot reach its database' && echo yes || echo no)"
start site LOG_FORMAT=json LOG_LEVEL=debug
code /opendmtq/login.php >/dev/null
sleep 1
expect "MON-056 debug: the health checks too" yes "$(out_of | logs_check find logger=access path=/opendmtq/health | grep -q . && echo yes || echo no)"
# The admin pages' json with nothing in the environment: JSON lines from the part's start; their change back to text
# holds within ten seconds (the start's watcher writes Apache's logging again and has it restart gracefully).
docker rm -f "$NAME" >/dev/null 2>&1 || true
pages_set LOG_FORMAT '"json"'
start site
code /opendmtq/login.php >/dev/null
sleep 1
expect "MON-057 the pages' json: a request's line JSON from the start" yes \
  "$(out_of | logs_check find logger=access path=/opendmtq/login.php | grep -q . && echo yes || echo no)"
pages_set LOG_FORMAT '"text"'
back=no
for _ in $(seq 1 25); do
  code /opendmtq/login.php >/dev/null
  if [ "$(out_of | logs_check combined /opendmtq/login.php)" = yes ]; then back=yes; break; fi
  sleep 1
done
expect "MON-057 and the lines as always within ten seconds of the pages' change back" yes "$back"
expect "MON-057 the part kept answering through it" 200 "$(code /opendmtq/health)"
docker rm -f "$NAME" >/dev/null 2>&1 || true
pages_set LOG_FORMAT '"text"'

[ "$failed" -eq 0 ] && echo "PASS the server's parts" || echo "FAIL the server's parts"
exit "$failed"
