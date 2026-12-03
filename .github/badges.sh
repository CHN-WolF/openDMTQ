#!/bin/sh
# Writes the README's badges into docs/images/badges/. GitHub shows images from other sites through a proxy that gives up
# after a few seconds, and a badge is then a broken picture; a file of the repository is served without it. Run it after
# the release's number is set in deploy/helm/opendmtq/Chart.yaml (.github/doc_versions.py says when it was not):
#
#   sh .github/badges.sh
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
dir=docs/images/badges
mkdir -p "$dir"

# The chart's version: the number a release raises first.
version=$(sed -n 's/^version:[[:space:]]*"\{0,1\}\([0-9A-Za-z.+-]*\)"\{0,1\}[[:space:]]*$/\1/p' deploy/helm/opendmtq/Chart.yaml | head -n 1)
[ -n "$version" ] || { echo "deploy/helm/opendmtq/Chart.yaml has no version" >&2; exit 1; }

# badge NAME SPEC: shields.io's badge SPEC (label-message-colour, a space as %20, "|" as %7C, "-" as --) to NAME.svg,
# whole or not at all.
badge() {
  new="$dir/$1.svg.new"
  curl -fsS --retry 3 --max-time 30 -o "$new" "https://img.shields.io/badge/$2.svg" || { rm -f "$new"; exit 1; }
  # An error page never takes a badge's place.
  grep -q '<svg' "$new" || { echo "shields.io sent no picture for $1" >&2; rm -f "$new"; exit 1; }
  mv "$new" "$dir/$1.svg"
}

badge release "release-v$(printf '%s' "$version" | sed 's/-/--/g')-ea7233"
badge license "license-MIT-2a78d6"
badge runs-on "server%20runs%20on-Windows%20%7C%20Linux%20%7C%20macOS-555"

# What the README says in the picture's place names the same release.
python3 .github/doc_versions.py --write
echo "$dir: release v$version"
