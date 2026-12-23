#!/usr/bin/env bash
# Replays the Linux CI job (tests) in a clean python:3.12 container, from a copy of the working tree that includes
# uncommitted and untracked (not ignored) files. Catches what only shows up on a fresh machine: missing deps, files
# nobody added, paths that exist only here. Needs docker. Prints the unittest summary; exit 1 if it failed.
set -euo pipefail

repo="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
work="$(mktemp -d "${TMPDIR:-/tmp}/l2_ci_replay.XXXXXX")"
cleanup() { rm -rf "${work}"; }
trap cleanup EXIT

git -C "${repo}" ls-files -co --exclude-standard -z | (cd "${repo}" && tar --null -T - -cf -) | tar -xf - -C "${work}"
cp -a "${repo}/.git" "${work}/.git"

# chown at the end: files written as root inside the container must stay removable by the caller
docker run --rm -v "${work}":/src -w /src python:3.12 bash -c "
  set -e
  apt-get -qq update >/dev/null && apt-get -qq install -y iproute2 gcc procps >/dev/null
  git config --global --add safe.directory /src
  pip -q install -r requirements-dev.txt
  python -m unittest discover -s tests -p 'test_*.py' > /src/.ci_out 2>&1 || true
  chown -R $(id -u):$(id -g) /src"

grep -E '^(FAIL|ERROR):|^Ran |^OK|^FAILED' "${work}/.ci_out" || true
grep -q '^OK' "${work}/.ci_out"
