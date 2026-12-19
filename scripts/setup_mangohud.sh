#!/usr/bin/env bash
# Automated isolated installer for official MangoHud v0.8.4 (no sudo required).
# Extracts into tools/mangohud/pkg/ and generates implicit Vulkan layer manifests
# under tools/mangohud/xdg/vulkan/implicit_layer.d/ to shadow older system packages.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

MANGOHUD_VERSION="0.8.4"
MANGOHUD_ARCHIVE="MangoHud-0.8.4.r0.g992103e.tar.gz"
MANGOHUD_URL="https://github.com/flightlessmango/MangoHud/releases/download/v${MANGOHUD_VERSION}/${MANGOHUD_ARCHIVE}"
DEST_ARCHIVE="${L2_DOWNLOADS_DIR}/${MANGOHUD_ARCHIVE}"
MANGOHUD_DIR="${L2_TOOLS_DIR}/mangohud"
MANGOHUD_PKG="${MANGOHUD_DIR}/pkg"
MANGOHUD_LIB64="${MANGOHUD_PKG}/usr/lib/mangohud/lib64/libMangoHud.so"
MANGOHUD_LIB32="${MANGOHUD_PKG}/usr/lib/mangohud/lib32/libMangoHud.so"
MANGOHUD_XDG_DIR="${MANGOHUD_DIR}/xdg/vulkan/implicit_layer.d"
MANGOHUD_JSON64="${MANGOHUD_XDG_DIR}/MangoHud.x86_64.json"
MANGOHUD_JSON32="${MANGOHUD_XDG_DIR}/MangoHud.x86.json"

MODE="install"
FORCE=0
for arg in "$@"; do
    case "${arg}" in
        --check|-c) MODE="check" ;;
        --force|-f) FORCE=1 ;;
        --help|-h)
            echo "Uso: $0 [--check | --force]"
            echo "  --check   Diagnostica el estado de MangoHud v${MANGOHUD_VERSION} local y sus manifiestos."
            echo "  --force   Re-descarga y reinstala MangoHud v${MANGOHUD_VERSION} en tools/mangohud/."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

report_status() {
    if [[ -f "${MANGOHUD_LIB64}" ]]; then
        log_success "MangoHud 64-bit encontrado: ${MANGOHUD_LIB64}"
    else
        log_warn "Falta librería 64-bit: ${MANGOHUD_LIB64}"
    fi
    if [[ -f "${MANGOHUD_LIB32}" ]]; then
        log_success "MangoHud 32-bit encontrado: ${MANGOHUD_LIB32}"
    else
        log_warn "Falta librería 32-bit: ${MANGOHUD_LIB32}"
    fi
    if [[ -f "${MANGOHUD_JSON64}" && -f "${MANGOHUD_JSON32}" ]]; then
        log_success "Manifiestos implícitos listos en: ${MANGOHUD_XDG_DIR}"
    else
        log_warn "Faltan manifiestos implícitos en: ${MANGOHUD_XDG_DIR}"
    fi
}

write_manifest() {
    local layer_name="$1"
    local lib_path="$2"
    local out_path="$3"
    mkdir -p "$(dirname "${out_path}")"
    python3 -c '
import json, sys
name, lib_path, out_path = sys.argv[1:4]
manifest = {
    "file_format_version": "1.0.0",
    "layer": {
        "name": name,
        "type": "GLOBAL",
        "api_version": "1.3.0",
        "library_path": lib_path,
        "implementation_version": "1",
        "description": "Vulkan Hud Overlay",
        "functions": {
            "vkNegotiateLoaderLayerInterfaceVersion": "vkNegotiateLoaderLayerInterfaceVersion"
        },
        "enable_environment": {"MANGOHUD": "1"},
        "disable_environment": {"DISABLE_MANGOHUD": "1"},
    },
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
' "${layer_name}" "${lib_path}" "${out_path}"
}

if [[ "${MODE}" == "check" ]]; then
    report_status
    exit 0
fi

mkdir -p "${L2_DOWNLOADS_DIR}" "${MANGOHUD_PKG}" "${MANGOHUD_XDG_DIR}"

if [[ ! -f "${MANGOHUD_LIB64}" || ! -f "${MANGOHUD_LIB32}" || "${FORCE}" == "1" ]]; then
    if [[ ! -f "${DEST_ARCHIVE}" || "${FORCE}" == "1" ]]; then
        log_info "Descargando MangoHud v${MANGOHUD_VERSION} (${MANGOHUD_ARCHIVE}) desde GitHub..."
        if command -v curl >/dev/null 2>&1; then
            curl -fSL "${MANGOHUD_URL}" -o "${DEST_ARCHIVE}"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "${DEST_ARCHIVE}" "${MANGOHUD_URL}"
        else
            log_error "Se requiere 'curl' o 'wget' para descargar MangoHud."
            exit 1
        fi
    fi

    log_info "Extrayendo MangoHud v${MANGOHUD_VERSION} de forma segura en ${MANGOHUD_PKG}..."
    TMP_DIR="$(mktemp -d)"
    trap 'rm -rf "${TMP_DIR}"' EXIT

    python3 -c '
import os, sys, tarfile
archive, dest = sys.argv[1], os.path.realpath(sys.argv[2])
with tarfile.open(archive, "r:*") as tf:
    for member in tf.getmembers():
        target = os.path.realpath(os.path.join(dest, member.name))
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError(f"Unsafe tar member rejected: {member.name}")
    tf.extractall(dest)
' "${DEST_ARCHIVE}" "${TMP_DIR}"

    # Support either top-level usr/ or MangoHud/usr/ or nested release tarball
    INNER_TAR="$(find "${TMP_DIR}" -maxdepth 3 -type f -name 'MangoHud-package.tar' | head -n 1 || true)"
    if [[ -n "${INNER_TAR}" ]]; then
        EXTRACT_SRC="$(mktemp -d)"
        trap 'rm -rf "${TMP_DIR}" "${EXTRACT_SRC}"' EXIT
        python3 -c '
import os, sys, tarfile
archive, dest = sys.argv[1], os.path.realpath(sys.argv[2])
with tarfile.open(archive, "r:*") as tf:
    for member in tf.getmembers():
        target = os.path.realpath(os.path.join(dest, member.name))
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError(f"Unsafe tar member rejected: {member.name}")
    tf.extractall(dest)
' "${INNER_TAR}" "${EXTRACT_SRC}"
        SRC_USR="$(find "${EXTRACT_SRC}" -maxdepth 3 -type d -name 'usr' | head -n 1 || true)"
    else
        SRC_USR="$(find "${TMP_DIR}" -maxdepth 3 -type d -name 'usr' | head -n 1 || true)"
    fi

    if [[ -z "${SRC_USR}" ]]; then
        log_error "Estructura inesperada en ${DEST_ARCHIVE}: no se encontró el directorio usr/."
        exit 1
    fi

    rm -rf "${MANGOHUD_PKG}/usr"
    cp -a "${SRC_USR}" "${MANGOHUD_PKG}/usr"
    log_success "MangoHud v${MANGOHUD_VERSION} extraído en ${MANGOHUD_PKG}"
else
    log_success "MangoHud v${MANGOHUD_VERSION} ya está instalado en ${MANGOHUD_PKG}"
fi

[[ -f "${MANGOHUD_LIB64}" ]] && write_manifest "VK_LAYER_MANGOHUD_overlay_x86_64" "${MANGOHUD_LIB64}" "${MANGOHUD_JSON64}"
[[ -f "${MANGOHUD_LIB32}" ]] && write_manifest "VK_LAYER_MANGOHUD_overlay_x86" "${MANGOHUD_LIB32}" "${MANGOHUD_JSON32}"

report_status
