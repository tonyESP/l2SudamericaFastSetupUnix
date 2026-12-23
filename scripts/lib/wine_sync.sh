#!/usr/bin/env bash
# NT synchronisation actually available to a Wine runner, read from its binaries rather than assumed.
#
# Measured 2026-12-23: wine-11.22-staging opens /dev/ntsync from wineserver and has no esync/fsync code at all
# (WINEESYNC/WINEFSYNC are no-ops there); lutris-GE-Proton8 has esync/fsync but no ntsync. Unsetting
# WINEESYNC/WINEFSYNC because /dev/ntsync exists left GE on the slow server-side path while the log said NTSYNC.

# wine_sync_caps WINE_BIN: prints the supported methods among "ntsync esync fsync" (space separated, maybe empty).
wine_sync_caps() {
    local wine_bin="$1" root found=() ntdll
    root="$(dirname "$(dirname "$(readlink -f "${wine_bin}")")")"
    if [[ -f "${root}/bin/wineserver" ]] && grep -q -a 'ntsync' "${root}/bin/wineserver" 2>/dev/null; then
        found+=(ntsync)
    fi
    ntdll="$(find "${root}" -path '*-unix/ntdll.so' -print -quit 2>/dev/null)"
    if [[ -n "${ntdll}" ]]; then
        grep -q -a 'WINEESYNC' "${ntdll}" 2>/dev/null && found+=(esync)
        grep -q -a 'WINEFSYNC' "${ntdll}" 2>/dev/null && found+=(fsync)
    fi
    printf '%s\n' "${found[*]}"
}

# wine_sync_choose CAPS NTSYNC_DEV(0|1) WANT_ESYNC(0|1) WANT_FSYNC(0|1): prints the method that will be used:
# ntsync, fsync, esync or server.
wine_sync_choose() {
    local caps=" $1 " dev="$2" want_esync="$3" want_fsync="$4"
    if [[ "${dev}" == "1" && "${caps}" == *" ntsync "* ]]; then
        printf 'ntsync\n'
    elif [[ "${want_fsync}" == "1" && "${caps}" == *" fsync "* ]]; then
        printf 'fsync\n'
    elif [[ "${want_esync}" == "1" && "${caps}" == *" esync "* ]]; then
        printf 'esync\n'
    else
        printf 'server\n'
    fi
}
