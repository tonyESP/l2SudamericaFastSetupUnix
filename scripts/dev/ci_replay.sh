#!/usr/bin/env bash
# Replays the Linux CI job (scripts/dev/ci_verify.sh: lint, shim build, unit tests) in a clean python:3.12
# container, from a copy of the working tree that includes uncommitted and untracked (not ignored) files. Catches
# what only shows up on a fresh machine: missing deps, files nobody added, paths that exist only here. Needs docker.
# Prints the unittest summary, or the end of the log if the job failed before it; exit 1 if it failed.
set -euo pipefail

repo="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
work="$(mktemp -d "${TMPDIR:-/tmp}/l2_ci_replay.XXXXXX")"
cleanup() { rm -rf "${work}"; }
trap cleanup EXIT

git -C "${repo}" ls-files -co --exclude-standard -z | (cd "${repo}" && tar --null -T - -cf -) | tar -xf - -C "${work}"
cp -a "${repo}/.git" "${work}/.git"

# chown at the end: files written as root inside the container must stay removable by the caller
rc=0
docker run --rm -v "${work}":/src -w /src python:3.12 bash -c "
  export DEBIAN_FRONTEND=noninteractive PIP_ROOT_USER_ACTION=ignore PIP_DISABLE_PIP_VERSION_CHECK=1
  # setup output goes to the log too: a failed apt-get or pip stops here and is what the log ends with
  { apt-get -qq update && apt-get -qq install -y --no-install-recommends gcc g++ spirv-headers shellcheck iproute2 procps \
      && git config --global --add safe.directory /src && pip -q install -r requirements-dev.txt \
      && scripts/dev/ci_verify.sh; } > /src/.ci_out 2>&1; rc=\$?
  chown -R $(id -u):$(id -g) /src
  exit \$rc" || rc=$?

if grep -qE '^Ran ' "${work}/.ci_out" 2>/dev/null; then
    grep -E '^(FAIL|ERROR):|^Ran |^OK|^FAILED|^TOTAL|Coverage failure' "${work}/.ci_out" || true
else
    echo "El job terminó antes del resumen de unittest (rc=${rc}); final del log:" >&2
    tail -n 40 "${work}/.ci_out" >&2 2>/dev/null || true
fi
exit "${rc}"
