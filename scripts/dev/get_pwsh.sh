#!/usr/bin/env bash
# Downloads PowerShell 7 (official release tarball, pinned version and SHA-256, no root) so
# tests/test_windows_setup.py runs its behavioural tests on Linux. Windows-only behaviour (PowerShell 5.1,
# %ProgramFiles%, 8.3 paths, CRLF checkout) still needs the CI windows job.
# Usage: scripts/dev/get_pwsh.sh [dir]   then   PATH="<dir>:$PATH" python3 -m unittest tests.test_windows_setup
# To update: new version below and the sha256 GitHub lists for powershell-<ver>-linux-x64.tar.gz in that release.
set -euo pipefail

ver="7.7.1"
sha256="a65a8c81e51dbc4d4f492c737b0a0c635444107748bfb470b04819932dde79eb"

dest="${1:-${TMPDIR:-/tmp}/l2_pwsh}"
if [[ -x "${dest}/pwsh" ]]; then
    printf '%s\n' "${dest}"
    exit 0
fi
mkdir -p "${dest}"
tgz="$(mktemp "${dest}/.pwsh.XXXXXX.tgz")"
trap 'rm -f "${tgz}"' EXIT
curl -sSfL -o "${tgz}" \
    "https://github.com/PowerShell/PowerShell/releases/download/v${ver}/powershell-${ver}-linux-x64.tar.gz"
if ! printf '%s  %s\n' "${sha256}" "${tgz}" | sha256sum -c --status; then
    echo "SHA-256 inesperado para PowerShell ${ver}; no se extrae nada." >&2
    exit 1
fi
tar -xzf "${tgz}" -C "${dest}"
chmod +x "${dest}/pwsh"
"${dest}/pwsh" -NoProfile -Command '$PSVersionTable.PSVersion.ToString()' >&2
printf '%s\n' "${dest}"
