#!/usr/bin/env bash
# Downloads PowerShell 7 (official release tarball, no root) so tests/test_windows_setup.py runs its behavioural
# tests on Linux. Windows-only behaviour (PowerShell 5.1, %ProgramFiles%, 8.3 paths, CRLF checkout) still needs the
# CI windows job. Usage: scripts/dev/get_pwsh.sh [dir]   then   PATH="<dir>:$PATH" python3 -m unittest tests.test_windows_setup
set -euo pipefail

dest="${1:-${TMPDIR:-/tmp}/l2_pwsh}"
if [[ -x "${dest}/pwsh" ]]; then
    printf '%s\n' "${dest}"
    exit 0
fi
ver="$(curl -sSI https://github.com/PowerShell/PowerShell/releases/latest | tr -d '\r' \
       | sed -n 's#^[Ll]ocation: .*/tag/v\(.*\)$#\1#p')"
[[ -n "${ver}" ]] || { echo "No se pudo averiguar la última versión de PowerShell" >&2; exit 1; }
mkdir -p "${dest}"
curl -sSL -o "${dest}/pwsh.tgz" \
    "https://github.com/PowerShell/PowerShell/releases/download/v${ver}/powershell-${ver}-linux-x64.tar.gz"
tar -xzf "${dest}/pwsh.tgz" -C "${dest}"
rm -f "${dest}/pwsh.tgz"
chmod +x "${dest}/pwsh"
"${dest}/pwsh" -NoProfile -Command '$PSVersionTable.PSVersion.ToString()' >&2
printf '%s\n' "${dest}"
