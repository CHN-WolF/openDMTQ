#!/usr/bin/env bash
# The owner's own certificate for the server's HTTPS (DB-MSA decision 16), with made-up certificates
# (tests/site/https-make.php):
#
#   SRV-300  server/edge/check.php passes a whole chain of the owner's whose key matches and whose names cover the address,
#            and says what it is (subject, issuer, names, fingerprint, end); refuses, each in its own word, a file of no
#            certificate, a key that is not the certificate's or is locked, names that do not cover the address, an ended
#            or not yet begun certificate, a chain that is not whole or does not end at the authority; marks the files it
#            passed (their hashes) and unmarks them when they no longer pass
#   SRV-301  the edge (server/edge/start.sh, in the image Docker Compose runs it in) answers HTTPS with the owner's
#            certificate when its files are the ones checked, and says so (edge-owner, the authority for /ca.crt); with
#            files changed after their check, none, or a pair nginx refuses, with the server's own, saying why
#   SRV-302  the site's /ca.crt hands out the owner's authority while the edge uses the owner's certificate, nothing for a
#            public one, the server's own otherwise; the launcher's preset takes the same, and HTTPS counts as working
#
# Usage: tests/site/https.sh   NAME_PREFIX (default odq), TAG (default local), NO_BUILD=1 for the image already built
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-local}
IMAGE=opendmtq-server:$TAG
EDGE_IMAGE=nginxinc/nginx-unprivileged:1.27.5-alpine
NET=$NAME_PREFIX-https
EDGE=$NAME_PREFIX-https-edge
SITE=$NAME_PREFIX-https-site
DATA=$(mktemp -d)
failed=0

cleanup() {
  docker rm -f "$EDGE" "$SITE" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker run --rm -u 0 -v "$DATA:/d" --entrypoint sh "$IMAGE" -c 'rm -rf /d/* /d/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$DATA" 2>/dev/null || true
}
trap cleanup EXIT

[ -n "${NO_BUILD:-}" ] || docker build -q -t "$IMAGE" "$ROOT/server" >/dev/null
docker network create "$NET" >/dev/null
mkdir -p "$DATA/certs" "$DATA/serve/owner" "$DATA/public" "$DATA/content" "$DATA/state"
chmod -R a+rwX "$DATA"
docker run --rm -u 33:33 -v "$DATA/certs:/c" -v "$ROOT/tests/site:/t:ro" --entrypoint php "$IMAGE" /t/https-make.php /c >/dev/null

expect() {
  if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: wanted $2, got $3"; failed=1; fi
}
# check.php in the server image on the made-up files: its answer's ok and why ("ok" when it passes).
check() {
  docker run --rm -u 33:33 -v "$DATA:/d" -v "$ROOT/server/edge:/e:ro" --entrypoint php "$IMAGE" /e/check.php "$@" 2>/dev/null \
    | php_field
}
# The answer's why, or "ok" (read by the server image's PHP: the host needs none).
php_field() {
  docker run --rm -i --entrypoint php "$IMAGE" -r '$a = json_decode(stream_get_contents(STDIN), true); echo is_array($a) ? ($a["ok"] ? "ok" : $a["why"]) : "none";'
}

# ---------------------------------------------------------------------------------------------- SRV-300 the check
C=/d/certs
expect "SRV-300 a whole chain of the owner's, its key, its names covering the address" ok \
  "$(check --cert $C/good.pem --key $C/good.key --ca $C/ca.pem --host 127.0.0.1:8791)"
expect "SRV-300 a name of it, with the port the address has" ok "$(check --cert $C/good.pem --key $C/good.key --ca $C/ca.pem --host play.example.org:8791)"
expect "SRV-300 an address its names do not cover" names "$(check --cert $C/good.pem --key $C/good.key --ca $C/ca.pem --host 192.168.1.10:8791)"
expect "SRV-300 a certificate of another server's names" names "$(check --cert $C/other.pem --key $C/other.key --ca $C/ca.pem --host 127.0.0.1)"
expect "SRV-300 an ended certificate" expired "$(check --cert $C/expired.pem --key $C/expired.key --ca $C/ca.pem --host 127.0.0.1)"
expect "SRV-300 one not begun yet" not_yet "$(check --cert $C/good.pem --key $C/good.key --ca $C/ca.pem --host 127.0.0.1 --now 1000000000)"
expect "SRV-300 a chain without the authority between" chain "$(check --cert $C/alone.pem --key $C/good.key --ca $C/ca.pem --host 127.0.0.1)"
expect "SRV-300 a chain that does not end at the authority given" chain "$(check --cert $C/good.pem --key $C/good.key --ca $C/stranger-ca.pem --host 127.0.0.1)"
expect "SRV-300 an authority of the owner's that the system does not trust, not given" chain "$(check --cert $C/good.pem --key $C/good.key --host 127.0.0.1)"
expect "SRV-300 a key that is not the certificate's" key_mismatch "$(check --cert $C/good.pem --key $C/stranger.key --ca $C/ca.pem --host 127.0.0.1)"
expect "SRV-300 a key under a password" key_encrypted "$(check --cert $C/good.pem --key $C/locked.key --ca $C/ca.pem --host 127.0.0.1)"
expect "SRV-300 a file of no certificate" not_certificate "$(check --cert $C/good.key --key $C/good.key --ca $C/ca.pem --host 127.0.0.1)"
# What it says of the certificate it passed.
said=$(docker run --rm -u 33:33 -v "$DATA:/d" -v "$ROOT/server/edge:/e:ro" --entrypoint php "$IMAGE" /e/check.php \
  --cert $C/good.pem --key $C/good.key --ca $C/ca.pem --host 127.0.0.1)
fp=$(docker run --rm -v "$DATA:/d" --entrypoint sh "$IMAGE" -c 'openssl x509 -in /d/certs/good.pem -noout -fingerprint -sha256 | cut -d= -f2')
expect "SRV-300 it says its fingerprint, as OpenSSL has it" "$fp" "$(echo "$said" | sed -n 's/.*"fingerprint":"\([^"]*\)".*/\1/p')"
expect "SRV-300 its names" '"names":["IP Address:127.0.0.1","DNS:localhost","DNS:edge","DNS:play.example.org"]' "$(echo "$said" | grep -o '"names":\[[^]]*\]')"
expect "SRV-300 its subject and that the authority is the owner's" yes "$(echo "$said" | grep -q '"subject":"O=OpenDMTQ tests, CN=play.example.org"' && echo "$said" | grep -q '"authority":"owner"' && echo yes || echo no)"
# The mark the edge goes by: written for the files it passed, gone when they no longer pass.
cp "$DATA/certs/good.pem" "$DATA/serve/owner/server.crt"
cp "$DATA/certs/good.key" "$DATA/serve/owner/server.key"
cp "$DATA/certs/ca.pem" "$DATA/serve/owner/ca.crt"
chmod -R a+rwX "$DATA/serve"
mark() {
  check --cert /d/serve/owner/server.crt --key /d/serve/owner/server.key --ca /d/serve/owner/ca.crt --host "$1" --mark /d/serve/owner
}
expect "SRV-300 the files passed are marked" ok "$(mark 127.0.0.1)"
expect "SRV-300 with their hashes" "$(cd "$DATA/serve/owner" && sha256sum server.crt | cut -d' ' -f1)" "$(awk '$1 == "cert" { print $2 }' "$DATA/serve/owner/owner.ok")"
expect "SRV-300 a check they fail takes the mark away" names "$(mark 192.168.1.10)"
expect "SRV-300 (mark gone)" gone "$([ -e "$DATA/serve/owner/owner.ok" ] || [ -e "$DATA/serve/owner/owner.json" ] && echo there || echo gone)"
expect "SRV-300 marked again" ok "$(mark 127.0.0.1)"

# ---------------------------------------------------------------------------------------------- SRV-301 the edge
cp "$DATA/certs/own.pem" "$DATA/serve/server.crt"
cp "$DATA/certs/own.key" "$DATA/serve/server.key"
# Open to the edge's user what this runner wrote; the marks the check wrote as that user are its own already, and a
# runner that is not root (CI's) may not change them.
find "$DATA/serve" "$DATA/public" -user "$(id -u)" -exec chmod a+rwX {} +
# Starts the edge as Docker Compose does (its own start script, the server's folders), and waits for its port.
edge() {
  docker rm -f "$EDGE" >/dev/null 2>&1 || true
  docker run -d --name "$EDGE" --network "$NET" --network-alias edge -u 33:33 --read-only --tmpfs /tmp:mode=1777 \
    -v "$ROOT/server/edge:/etc/opendmtq/edge:ro" -v "$DATA/public:/etc/opendmtq/state" -v "$DATA/serve:/etc/opendmtq/https:ro" \
    --entrypoint /bin/sh "$EDGE_IMAGE" /etc/opendmtq/edge/start.sh >/dev/null
}
# The certificate the edge answers HTTPS with, by its SHA-256 fingerprint as OpenSSL writes it (asked again while the
# edge is still starting).
presented() {
  docker run --rm --network "$NET" --entrypoint sh "$IMAGE" -c 'for i in $(seq 1 20); do
      fp=$(openssl s_client -connect edge:8790 -servername play.example.org </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2)
      [ -n "$fp" ] && { echo "$fp"; exit 0; }
      sleep 0.5
    done'
}
own_fp=$(docker run --rm -v "$DATA:/d" --entrypoint sh "$IMAGE" -c 'openssl x509 -in /d/certs/own.pem -noout -fingerprint -sha256 | cut -d= -f2')
edge
expect "SRV-301 the owner's certificate, checked, is the one the edge answers with" "$fp" "$(presented)"
expect "SRV-301 and the edge says so for the server (edge-owner)" yes "$(grep -q "$fp" "$DATA/public/edge-owner" 2>/dev/null && echo yes || echo no)"
expect "SRV-301 with the owner's authority for /ca.crt" "$(sha256sum < "$DATA/certs/ca.pem")" "$(sha256sum < "$DATA/public/owner-ca.crt" 2>/dev/null || echo none)"
# A file changed after its check: the server's own, and the edge says why.
cp "$DATA/certs/other.pem" "$DATA/serve/owner/server.crt"
edge
expect "SRV-301 the owner's files changed after their check: the server's own certificate" "$own_fp" "$(presented)"
expect "SRV-301 said in the edge's log" yes "$(docker logs "$EDGE" 2>&1 | grep -q 'not as its check passed it' && echo yes || echo no)"
expect "SRV-301 and nothing says the owner's is in use" gone "$([ -e "$DATA/public/edge-owner" ] || [ -e "$DATA/public/owner-ca.crt" ] && echo there || echo gone)"
# Marked, but a pair nginx refuses (a mark written by hand for a key of another certificate): the server's own.
cp "$DATA/certs/good.pem" "$DATA/serve/owner/server.crt"
cp "$DATA/certs/stranger.key" "$DATA/serve/owner/server.key"
# Written anew: the mark there is the check's (the edge's user), which a runner that is not root may not write over.
rm -f "$DATA/serve/owner/owner.ok"
printf 'cert %s\nkey %s\nca %s\n' "$(sha256sum < "$DATA/serve/owner/server.crt" | cut -d' ' -f1)" \
  "$(sha256sum < "$DATA/serve/owner/server.key" | cut -d' ' -f1)" "$(sha256sum < "$DATA/serve/owner/ca.crt" | cut -d' ' -f1)" > "$DATA/serve/owner/owner.ok"
edge
expect "SRV-301 a pair nginx refuses: the server's own certificate" "$own_fp" "$(presented)"
expect "SRV-301 said in the edge's log" yes "$(docker logs "$EDGE" 2>&1 | grep -q 'cannot be used' && echo yes || echo no)"
# No owner's certificate at all: the server's own, as before.
rm -rf "$DATA/serve/owner"
edge
expect "SRV-301 no owner's certificate: the server's own" "$own_fp" "$(presented)"
docker rm -f "$EDGE" >/dev/null

# ---------------------------------------------------------------------------------------------- SRV-302 /ca.crt
cp "$DATA/certs/own.pem" "$DATA/public/ca.crt"
docker run --rm -u 33:33 -v "$DATA/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php "$IMAGE" /ui/make_content.php /content >/dev/null
docker run -d --name "$SITE" --network "$NET" -u 33:33 --read-only --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 \
  -e PUBLIC_HOST=127.0.0.1:8791 -v "$DATA/content:/srv/content:ro" -v "$DATA/state:/data" -v "$DATA/public:/srv/https:ro" \
  "$IMAGE" >/dev/null
for _ in $(seq 1 60); do
  docker exec "$SITE" php -r 'exit(@file_get_contents("http://127.0.0.1:8080/opendmtq/health") === false ? 1 : 0);' 2>/dev/null && break
  sleep 0.5
done
# What /ca.crt hands out, by its hash ("404" for nothing), and the launcher's preset's authority (server_ca()).
ca_served() {
  docker exec "$SITE" php -r '$t = @file_get_contents("http://127.0.0.1:8080/ca.crt"); echo $t === false ? "404" : hash("sha256", $t);'
}
ca_preset() {
  docker exec "$SITE" php -r 'require "/opt/opendmtq/portal/lib.php"; echo hash("sha256", server_ca());'
}
https_flag() {
  docker exec "$SITE" php -r 'echo json_decode(file_get_contents("http://127.0.0.1:8080/opendmtq/health.php"), true)["https"] ? "yes" : "no";'
}
own_hash=$(sha256sum < "$DATA/certs/own.pem" | cut -d' ' -f1)
owner_hash=$(sha256sum < "$DATA/certs/ca.pem" | cut -d' ' -f1)
expect "SRV-302 the server's own certificate in use: its authority at /ca.crt" "$own_hash" "$(ca_served)"
echo '{"ok": true}' > "$DATA/public/edge-owner"
cp "$DATA/certs/ca.pem" "$DATA/public/owner-ca.crt"
expect "SRV-302 the owner's, of an authority of theirs: that authority at /ca.crt" "$owner_hash" "$(ca_served)"
# (The preset takes the PEM text without the newline at its end.)
expect "SRV-302 and in the launcher's preset" "$(docker exec "$SITE" php -r 'echo hash("sha256", trim(file_get_contents("/srv/https/owner-ca.crt")));')" "$(ca_preset)"
rm -f "$DATA/public/owner-ca.crt"
expect "SRV-302 the owner's, of a public authority: nothing at /ca.crt" 404 "$(ca_served)"
expect "SRV-302 and none in the launcher's preset" "$(printf '' | sha256sum | cut -d' ' -f1)" "$(ca_preset)"
rm -f "$DATA/public/ca.crt"
expect "SRV-302 HTTPS counts as working with the owner's certificate alone" yes "$(https_flag)"
rm -f "$DATA/public/edge-owner"
expect "SRV-302 and not with neither" no "$(https_flag)"

[ "$failed" -eq 0 ] && echo "PASS the owner's HTTPS" || echo "FAIL the owner's HTTPS"
exit "$failed"
