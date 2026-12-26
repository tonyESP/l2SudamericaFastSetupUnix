#!/usr/bin/env bash
# The Linux CI job (lint, shim build, unit tests), run by .github/workflows/ci.yml and by ci_replay.sh so the two
# cannot drift. Expects python deps from requirements-dev.txt plus gcc, g++, spirv-headers, git, shellcheck and
# iproute2, and network access to GitHub (scripts/dev/ci_fxc.sh fetches the shader compiler sources). Run from anywhere.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
shell_files=(quick_setup.sh scripts/*.sh scripts/lib/*.sh scripts/dev/*.sh)

echo "::group::Bash syntax check"
# one call per file: `bash -n a.sh b.sh` only parses a.sh (b.sh is an argument to it)
for f in "${shell_files[@]}"; do
    bash -n "${f}"
done
echo "::endgroup::"

echo "::group::ShellCheck (errors)"
shellcheck --severity=error "${shell_files[@]}"
echo "::endgroup::"

echo "::group::Compile hardened network shim (64-bit)"
mkdir -p tools/shims/lib/x86_64-linux-gnu
gcc -shared -fPIC -O2 -Wall -Wextra -Werror \
    -fstack-protector-strong -D_FORTIFY_SOURCE=2 \
    -Wl,-z,relro,-z,now -Wl,--strip-all \
    tools/shims/l2_auth_redir.c \
    -o tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so -ldl
echo "::endgroup::"

echo "::group::Static types (mypy.ini: scripts/)"
python3 -m mypy
echo "::endgroup::"

echo "::group::Build the offline shader compiler (fxc)"
scripts/dev/ci_fxc.sh
echo "::endgroup::"

# the shader tests fail instead of skipping if fxc is missing (tests/fxc_support.py)
export L2_REQUIRE_FXC=1
# the suite runs once, under coverage (.coveragerc): it fails on a test failure or below the coverage floor
scripts/dev/coverage.sh -- -v
