#!/usr/bin/env bash
# The Linux CI job (lint, shim build, unit tests), run by .github/workflows/ci.yml and by ci_replay.sh so the two
# cannot drift. Expects python deps from requirements-dev.txt plus gcc, shellcheck and iproute2. Run from anywhere.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
shell_files=(quick_setup.sh scripts/*.sh scripts/lib/*.sh scripts/dev/*.sh tools/relay/setup_vps.sh)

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

python3 -m unittest discover -s tests -p "test_*.py" -v
