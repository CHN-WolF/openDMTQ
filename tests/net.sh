# shellcheck shell=bash
# The network of a test that gives its containers fixed addresses (docker run --ip). Sourced by the test scripts.

# make_net NAME [SUBNET [IP_RANGE]]: makes the network NAME with a range of its own: SUBNET (Docker's own addresses kept to
# IP_RANGE, when given), else the range Docker itself would hand out. Docker before 29 (GitHub's runners have one) takes
# --ip only on a network whose range was named when it was made, so the range Docker picked is read and named.
make_net() {
  local name=$1 subnet=${2:-} range=${3:-} try picked
  if [ -n "$subnet" ]; then
    docker network create --subnet "$subnet" ${range:+--ip-range "$range"} "$name" >/dev/null
    return
  fi
  for try in 1 2 3 4 5; do
    docker network create "$name" >/dev/null || return 1
    # The first range (IPv4; a Docker set to IPv6 too gives a second one).
    picked=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$name")
    docker network rm "$name" >/dev/null || return 1
    # Another run may have taken the range in between: then Docker's next one.
    docker network create --subnet "$picked" "$name" >/dev/null 2>&1 && return 0
    sleep "$try"
  done
  echo "make_net: no range left for the network $name" >&2
  return 1
}
