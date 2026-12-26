#!/usr/bin/env bash
# Project venv (.venv, ignored by git) with the pinned dev dependencies of requirements-dev.txt: the same mypy and
# Pillow the CI installs. The pre-commit hook uses its mypy (scripts/dev/precommit.py). Re-run to update.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
python3 -m venv "${root}/.venv"
"${root}/.venv/bin/pip" install -q --disable-pip-version-check -r "${root}/requirements-dev.txt" \
    -r "${root}/requirements-mutation.txt"
"${root}/.venv/bin/python" -m mypy --version
