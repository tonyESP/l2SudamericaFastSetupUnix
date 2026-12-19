#!/usr/bin/env bash
# Automates isolated installation and verification of lsfg-vk (Vulkan Frame Generation layer)
# for Lineage 2 under Wine 11.22 (new WoW64 x86_64) + DXVK.
# NOTE: Requires a legally obtained Lossless.dll from Steam's Lossless Scaling app.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"
source "${SCRIPT_DIR}/lib/lsfg_common.sh"

LSFG_VERSION="1.0.0"
LSFG_ARCHIVE="lsfg-vk_noui.zip"
LSFG_URL="https://github.com/PancakeTAS/lsfg-vk/releases/download/v${LSFG_VERSION}/${LSFG_ARCHIVE}"
DEST_ARCHIVE="${L2_DOWNLOADS_DIR}/lsfg-vk-${LSFG_VERSION}-noui.zip"
LSFG_DIR="${L2_TOOLS_DIR}/lsfg_vk"
LSFG_LIB_DIR="${LSFG_DIR}/lib"
LSFG_LIB="${LSFG_LIB_DIR}/liblsfg-vk.so"
LSFG_LAYER_DIR="${LSFG_DIR}/xdg/vulkan/implicit_layer.d"
LSFG_LAYER_JSON="${LSFG_LAYER_DIR}/VkLayer_LS_frame_generation.json"
WOW64_RUNNER_NAME="wine-11.22-staging-amd64-wow64"
WOW64_ARCHIVE="${WOW64_RUNNER_NAME}.tar.xz"
WOW64_URL="https://github.com/Kron4ek/Wine-Builds/releases/download/11.22/${WOW64_ARCHIVE}"
WOW64_DEST_ARCHIVE="${L2_DOWNLOADS_DIR}/${WOW64_ARCHIVE}"
WOW64_RUNNER_DIR="${L2_RUNNERS_DIR}/${WOW64_RUNNER_NAME}"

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

    if [[ -x "${WOW64_RUNNER_DIR}/bin/wine" ]]; then
        log_success "Runner WoW64 encontrado: ${WOW64_RUNNER_DIR}/bin/wine"
    else
        log_warn "Falta runner WoW64: ${WOW64_RUNNER_DIR}/bin/wine (ejecuta ./scripts/setup_lsfg.sh)"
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

mkdir -p "${L2_DOWNLOADS_DIR}" "${LSFG_LIB_DIR}" "${LSFG_LAYER_DIR}" "${L2_RUNNERS_DIR}"

if [[ ! -f "${LSFG_LIB}" || ! -f "${LSFG_LAYER_JSON}" || "${FORCE}" == "1" ]]; then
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
import os, sys, zipfile
archive, dest = sys.argv[1], os.path.realpath(sys.argv[2])
with zipfile.ZipFile(archive, "r") as zf:
    for info in zf.infolist():
        target = os.path.realpath(os.path.join(dest, info.filename))
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError(f"Unsafe zip member rejected: {info.filename}")
    zf.extractall(dest)
' "${DEST_ARCHIVE}" "${TMP_DIR}"

    FOUND_SO="$(find "${TMP_DIR}" -type f -name "liblsfg-vk*.so*" | head -n 1 || true)"
    if [[ -z "${FOUND_SO}" ]]; then
        log_error "No se encontró liblsfg-vk.so dentro de ${DEST_ARCHIVE}."
        find "${TMP_DIR}" -maxdepth 4 | sed 's/^/  /'
        exit 1
    fi

    cp -f "${FOUND_SO}" "${LSFG_LIB}"
    chmod 755 "${LSFG_LIB}"
    rm -rf "${LSFG_DIR}/layer.d"

    python3 -c '
import json, sys
lib_path, out_path = sys.argv[1:3]
manifest = {
    "file_format_version": "1.0.0",
    "layer": {
        "name": "VK_LAYER_LS_frame_generation",
        "type": "GLOBAL",
        "api_version": "1.4.313",
        "library_path": lib_path,
        "implementation_version": "1",
        "description": "Lossless Scaling frame generation layer",
        "functions": {
            "vkGetInstanceProcAddr": "layer_vkGetInstanceProcAddr",
            "vkGetDeviceProcAddr": "layer_vkGetDeviceProcAddr",
        },
        "disable_environment": {"DISABLE_LSFG": "1"},
    },
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
' "${LSFG_LIB}" "${LSFG_LAYER_JSON}"
    log_success "lsfg-vk v${LSFG_VERSION} instalado correctamente en ${LSFG_DIR}"
else
    log_success "lsfg-vk ya está instalado en ${LSFG_DIR}"
fi

if [[ ! -x "${WOW64_RUNNER_DIR}/bin/wine" || "${FORCE}" == "1" ]]; then
    if [[ ! -f "${WOW64_DEST_ARCHIVE}" || "${FORCE}" == "1" ]]; then
        log_info "Descargando runner Wine 11.22 WoW64 (${WOW64_ARCHIVE}) desde GitHub..."
        if command -v curl >/dev/null 2>&1; then
            curl -fSL "${WOW64_URL}" -o "${WOW64_DEST_ARCHIVE}"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "${WOW64_DEST_ARCHIVE}" "${WOW64_URL}"
        else
            log_error "Se requiere 'curl' o 'wget' para descargar el runner WoW64."
            exit 1
        fi
    fi

    log_info "Extrayendo ${WOW64_RUNNER_NAME} en ${L2_RUNNERS_DIR}..."
    tar -xf "${WOW64_DEST_ARCHIVE}" -C "${L2_RUNNERS_DIR}"
    if [[ ! -x "${WOW64_RUNNER_DIR}/bin/wine" ]]; then
        log_error "Extracción inesperada: no se encontró ${WOW64_RUNNER_DIR}/bin/wine"
        exit 1
    fi
    if [[ -e "${WOW64_RUNNER_DIR}/lib/wine/i386-unix/wine" ]]; then
        log_warn "El runner extraído contiene lib/wine/i386-unix/wine; verifica que sea WoW64 puro."
    fi
    log_success "Runner WoW64 instalado en ${WOW64_RUNNER_DIR}"
else
    log_success "Runner WoW64 ya está instalado en ${WOW64_RUNNER_DIR}"
fi

report_status
