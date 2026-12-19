#!/usr/bin/env bash
# Automates isolated installation and verification of lsfg-vk (Vulkan Frame Generation layer)
# for Lineage 2 under Wine 11.22 (new WoW64 x86_64) + DXVK.
# NOTE: Requires a legally obtained Lossless.dll from Steam's Lossless Scaling app.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

LSFG_VERSION="1.0.0"
LSFG_ARCHIVE="lsfg-vk_noui.zip"
LSFG_URL="https://github.com/PancakeTAS/lsfg-vk/releases/download/v${LSFG_VERSION}/${LSFG_ARCHIVE}"
DEST_ARCHIVE="${L2_DOWNLOADS_DIR}/lsfg-vk-${LSFG_VERSION}-noui.zip"
LSFG_DIR="${L2_TOOLS_DIR}/lsfg_vk"
LSFG_LIB_DIR="${LSFG_DIR}/lib"
LSFG_LIB="${LSFG_LIB_DIR}/liblsfg-vk.so"
LSFG_LAYER_DIR="${LSFG_DIR}/layer.d"
LSFG_LAYER_JSON="${LSFG_LAYER_DIR}/VkLayer_LS_frame_generation.json"

MODE="install"
FORCE=0
for arg in "$@"; do
    case "${arg}" in
        --check|-c) MODE="check" ;;
        --force|-f) FORCE=1 ;;
        --help|-h)
            echo "Uso: $0 [--check | --force]"
            echo "  --check   Solo diagnostica el estado de liblsfg-vk.so, capa Vulkan y Lossless.dll."
            echo "  --force   Re-descarga y reinstala lsfg-vk v${LSFG_VERSION} en tools/lsfg_vk/."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

find_lossless_dll() {
    local candidate vdf lib_path
    if [[ -n "${LSFG_DLL_PATH:-}" && -f "${LSFG_DLL_PATH}" ]]; then
        printf '%s\n' "${LSFG_DLL_PATH}"
        return 0
    fi
    if [[ -f "${LSFG_DIR}/Lossless.dll" ]]; then
        printf '%s\n' "${LSFG_DIR}/Lossless.dll"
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

report_status() {
    if [[ -f "${LSFG_LIB}" ]]; then
        log_success "Capa encontrada: ${LSFG_LIB}"
    else
        log_warn "Falta librería: ${LSFG_LIB}"
    fi

    if [[ -f "${LSFG_LAYER_JSON}" ]]; then
        log_success "Manifiesto Vulkan: ${LSFG_LAYER_JSON}"
    else
        log_warn "Falta manifiesto Vulkan: ${LSFG_LAYER_JSON}"
    fi

    local dll_path=""
    if dll_path=$(find_lossless_dll); then
        log_success "Lossless.dll detectada: ${dll_path}"
    else
        log_warn "Lossless.dll no encontrada."
        log_info "Instala 'Lossless Scaling' en Steam o copia tu Lossless.dll legal a: ${LSFG_DIR}/Lossless.dll"
    fi
}

if [[ "${MODE}" == "check" ]]; then
    report_status
    exit 0
fi

mkdir -p "${L2_DOWNLOADS_DIR}" "${LSFG_LIB_DIR}" "${LSFG_LAYER_DIR}"

if [[ -f "${LSFG_LIB}" && -f "${LSFG_LAYER_JSON}" && "${FORCE}" == "0" ]]; then
    log_success "lsfg-vk ya está instalado en ${LSFG_DIR}"
    report_status
    exit 0
fi

if [[ ! -f "${DEST_ARCHIVE}" || "${FORCE}" == "1" ]]; then
    log_info "Descargando lsfg-vk v${LSFG_VERSION} (${LSFG_ARCHIVE}) desde GitHub..."
    if command -v curl >/dev/null 2>&1; then
        curl -fSL "${LSFG_URL}" -o "${DEST_ARCHIVE}"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "${DEST_ARCHIVE}" "${LSFG_URL}"
    else
        log_error "Se requiere 'curl' o 'wget' para descargar lsfg-vk."
        exit 1
    fi
fi

log_info "Extrayendo liblsfg-vk.so..."
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

python3 -c '
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "r") as zf:
    zf.extractall(sys.argv[2])
' "${DEST_ARCHIVE}" "${TMP_DIR}"

FOUND_SO="$(find "${TMP_DIR}" -type f -name "liblsfg-vk*.so*" | head -n 1 || true)"
if [[ -z "${FOUND_SO}" ]]; then
    log_error "No se encontró liblsfg-vk.so dentro de ${DEST_ARCHIVE}."
    find "${TMP_DIR}" -maxdepth 4 | sed 's/^/  /'
    exit 1
fi

cp -f "${FOUND_SO}" "${LSFG_LIB}"
chmod 755 "${LSFG_LIB}"

cat > "${LSFG_LAYER_JSON}" <<EOF
{
  "file_format_version": "1.0.0",
  "layer": {
    "name": "VK_LAYER_LS_frame_generation",
    "type": "GLOBAL",
    "api_version": "1.4.313",
    "library_path": "${LSFG_LIB}",
    "implementation_version": "1",
    "description": "Lossless Scaling frame generation layer",
    "functions": {
      "vkGetInstanceProcAddr": "layer_vkGetInstanceProcAddr",
      "vkGetDeviceProcAddr": "layer_vkGetDeviceProcAddr"
    },
    "disable_environment": {
      "DISABLE_LSFG": "1"
    }
  }
}
EOF

log_success "lsfg-vk v${LSFG_VERSION} instalado correctamente en ${LSFG_DIR}"
report_status
