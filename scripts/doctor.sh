#!/usr/bin/env bash
# Verifies local tool versions match docs/plan/02 §4 (make doctor). Owner: VK.
set -u
fail=0

check() { # name actual expected-prefix
  if [[ -n "$2" && "$2" == "$3"* ]]; then
    printf "  ok    %-14s %s\n" "$1" "$2"
  else
    printf "  FAIL  %-14s %s (expected %s*)\n" "$1" "${2:-missing}" "$3"
    fail=1
  fi
}

echo "Checking tool versions (docs/plan/02 §4):"
check uv "$(uv --version 2>/dev/null | awk '{print $2}')" "0.13.10"
check node "$(node --version 2>/dev/null)" "v$(cat .nvmrc)"
check npm "$(npm --version 2>/dev/null)" "11."
check compose "$(docker compose version --short 2>/dev/null)" ""

docker_major="$(docker version --format '{{.Server.Version}}' 2>/dev/null | cut -d. -f1)"
if [[ -z "$docker_major" || "$docker_major" -lt 28 ]]; then
  echo "  FAIL  docker engine must be >= 28 (found: ${docker_major:-none})"
  fail=1
else
  echo "  ok    docker         engine major $docker_major"
fi
exit "$fail"
