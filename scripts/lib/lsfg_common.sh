#!/usr/bin/env bash
# Shared helper for locating a legally installed Lossless.dll (Steam native, Flatpak, or local).

find_lossless_dll() {
    local local_dir="${1:-${L2_TOOLS_DIR}/lsfg_vk}"
    local candidate vdf lib_path
    if [[ -n "${LSFG_DLL_PATH:-}" && -f "${LSFG_DLL_PATH}" ]]; then
        printf '%s\n' "${LSFG_DLL_PATH}"
        return 0
    fi
    if [[ -f "${local_dir}/Lossless.dll" ]]; then
        printf '%s\n' "${local_dir}/Lossless.dll"
        return 0
    fi
    for vdf in \
        "${HOME}/.local/share/Steam/steamapps/libraryfolders.vdf" \
        "${HOME}/.steam/steam/steamapps/libraryfolders.vdf" \
        "${HOME}/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/libraryfolders.vdf"; do
        if [[ -f "${vdf}" ]]; then
            while IFS= read -r lib_path; do
                candidate="${lib_path}/steamapps/common/Lossless Scaling/Lossless.dll"
                if [[ -n "${lib_path}" && -f "${candidate}" ]]; then
                    printf '%s\n' "${candidate}"
                    return 0
                fi
            done < <(python3 -c '
import re, sys
with open(sys.argv[1], "r", encoding="utf-8", errors="ignore") as f:
    for m in re.findall(r"\"path\"\s+\"([^\"]+)\"", f.read()):
        print(m.replace("\\\\", "\\"))
' "${vdf}" 2>/dev/null || true)
        fi
    done
    for candidate in \
        "${HOME}/.local/share/Steam/steamapps/common/Lossless Scaling/Lossless.dll" \
        "${HOME}/.steam/steam/steamapps/common/Lossless Scaling/Lossless.dll" \
        /mnt/*/SteamLibrary/steamapps/common/"Lossless Scaling"/Lossless.dll; do
        if [[ -f "${candidate}" ]]; then
            printf '%s\n' "${candidate}"
            return 0
        fi
    done
    return 1
}
