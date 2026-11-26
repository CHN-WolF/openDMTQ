#!/bin/sh
# Starts the edge proxy. With a certificate (data/https/serve, made by ./opendmtq up) it also ends
# HTTPS; without one it passes everything to the server's plain door, so the game keeps working.
#
# The owner's own certificate (DB-MSA decision 16), in data/https/serve/owner (server.crt: the chain, the certificate
# first; server.key; ca.crt: the owner's authority, when it is one of their own): used in place of the server's own only as
# checked (server/edge/check.php, which the admin pages and ./opendmtq run when they take it, writes owner.ok there with
# the hashes of exactly the files it passed), and only when nginx takes it. Otherwise the server's own, saying why: the
# public port never goes for a certificate of the owner's that changed since its check or that nginx refuses.
set -eu
here=/etc/opendmtq/edge
serve=/etc/opendmtq/https
owner=$serve/owner
state=/etc/opendmtq/state

# Whether the owner's files are exactly the ones their check passed: each one's SHA-256 against its line in owner.ok (the
# authority's "-" when there is none, and then no ca.crt either).
owner_checked() {
    [ -r "$owner/owner.ok" ] || return 1
    for f in cert key ca; do
        case $f in cert) file=$owner/server.crt ;; key) file=$owner/server.key ;; ca) file=$owner/ca.crt ;; esac
        want=$(awk -v f="$f" '$1 == f { print $2 }' "$owner/owner.ok")
        if [ "$want" = - ]; then
            [ ! -e "$file" ] || return 1
        else
            [ -r "$file" ] && [ "$(sha256sum "$file" | cut -d' ' -f1)" = "$want" ] || return 1
        fi
    done
}

# What the server says of the certificate in use (state is data/https/public, which it reads as /srv/https): the owner's
# with its description (edge-owner) and its authority for /ca.crt when it has one of its own (owner-ca.crt), or neither.
owner_said() {
    if [ "$1" = yes ]; then
        cp "$owner/owner.json" "$state/edge-owner.new" && mv "$state/edge-owner.new" "$state/edge-owner"
        if [ -r "$owner/ca.crt" ]; then
            cp "$owner/ca.crt" "$state/owner-ca.crt.new" && mv "$state/owner-ca.crt.new" "$state/owner-ca.crt"
        else
            rm -f "$state/owner-ca.crt"
        fi
    else
        rm -f "$state/edge-owner" "$state/owner-ca.crt"
    fi
}

if [ -r "$owner/server.crt" ] && [ -r "$owner/server.key" ]; then
    if owner_checked; then
        # nginx's configuration with the owner's pair in the place of the server's own (the only difference), written where
        # this container may write.
        sed "s#$serve/server\\.#$owner/server.#g" "$here/nginx.conf" > /tmp/nginx-owner.conf
        if nginx -t -q -c /tmp/nginx-owner.conf; then
            rm -f "$state/edge-plain" 2>/dev/null || true
            owner_said yes 2>/dev/null || echo "edge: cannot write data/https/public: /ca.crt goes on handing out the server's own authority" >&2
            echo "edge: HTTPS with the owner's certificate in data/https/serve/owner" >&2
            exec nginx -c /tmp/nginx-owner.conf -g "daemon off;"
        fi
        echo "edge: the owner's certificate in data/https/serve/owner cannot be used (see above); the server's own instead" >&2
    else
        echo "edge: the owner's certificate in data/https/serve/owner is not as its check passed it (./opendmtq checks it when it takes it); the server's own instead" >&2
    fi
fi
owner_said no 2>/dev/null || true

if [ -r "$serve/server.crt" ] && [ -r "$serve/server.key" ]; then
    # nginx refuses to start with a certificate it cannot use (a key that belongs to another one,
    # after a renewal cut off half-way; an empty file after a full disk), and the public port, the
    # game's plain HTTP included, would be gone with it. Test first; nginx prints why it refuses.
    if nginx -t -q -c "$here/nginx.conf"; then
        # The server sends the admin pages' plain visits to HTTPS only while this marker is absent.
        rm -f "$state/edge-plain" 2>/dev/null || true
        exec nginx -c "$here/nginx.conf" -g "daemon off;"
    fi
    echo "edge: the certificate in data/https/serve cannot be used (see above), plain HTTP only; ./opendmtq up makes a new one" >&2
else
    echo "edge: no certificate in data/https/serve, plain HTTP only (./opendmtq up makes one)" >&2
fi
# No HTTPS door: the server must not send the admin pages' plain visits there (it reads this as /srv/https/edge-plain).
touch "$state/edge-plain" 2>/dev/null || echo "edge: cannot write data/https/public/edge-plain: the server will keep sending browsers to an HTTPS door that is not there" >&2
exec nginx -c "$here/plain.conf" -g "daemon off;"
