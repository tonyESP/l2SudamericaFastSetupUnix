#!/usr/bin/env bash
# The unit suite under coverage (.coveragerc): report per file and fail below its fail_under floor.
#   scripts/dev/coverage.sh          whole suite, text report
#   scripts/dev/coverage.sh --html   also htmlcov/index.html (ignored by git)
# Extra unittest arguments go after --, e.g. scripts/dev/coverage.sh -- -v. Uses the project .venv when it exists
# (and puts it first in PATH so subprocess python3 is measured too); the CI runs it with its own python3.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${root}"
html=0
if [[ "${1:-}" == "--html" ]]; then
    html=1
    shift
fi
[[ "${1:-}" == "--" ]] && shift
if [[ -x "${root}/.venv/bin/python" ]]; then
    export PATH="${root}/.venv/bin:${PATH}"
fi
python3 -m coverage erase
python3 -m coverage run -m unittest discover -s tests -p "test_*.py" "$@"
python3 -m coverage combine -q
if (( html )); then
    python3 -m coverage html -q --fail-under=0
    echo "[coverage] htmlcov/index.html"
fi
python3 -m coverage report
