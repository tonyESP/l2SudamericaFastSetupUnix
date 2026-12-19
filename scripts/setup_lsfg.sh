#!/usr/bin/env bash
# Automates isolated installation and verification of lsfg-vk (Vulkan Frame Generation layer)
# for Lineage 2 under Wine 11.22 (new WoW64 x86_64) + DXVK.
# Supports dual versions:
#   --v1   lsfg-vk v1.0.0 (GitHub PancakeTAS/lsfg-vk, Lossless.dll legacy env mode)
#   --v2   lsfg-vk v2.0.0 (builds.lsfg-vk.dev, bindless pipeline, FP16, conf.toml, lsfg-vk-cli)
# NOTE: Requires a legally obtained Lossless.dll from Steam's Lossless Scaling app.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"
source "${SCRIPT_DIR}/lib/lsfg_common.sh"

LSFG_DIR="${L2_TOOLS_DIR}/lsfg_vk"
LSFG_LIB_DIR="${LSFG_DIR}/lib"
LSFG_BIN_DIR="${LSFG_DIR}/bin"
LSFG_VERSION_FILE="${LSFG_DIR}/VERSION"
LSFG_LAYER_DIR="${LSFG_DIR}/xdg/vulkan/implicit_layer.d"
LSFG_V1_LIB="${LSFG_LIB_DIR}/liblsfg-vk.so"
LSFG_V1_JSON="${LSFG_LAYER_DIR}/VkLayer_LS_frame_generation.json"
LSFG_V2_LIB="${LSFG_LIB_DIR}/liblsfg-vk-layer.so"
LSFG_V2_LIB32="${LSFG_LIB_DIR}/liblsfg-vk-layer.x86.so"
LSFG_V2_JSON="${LSFG_LAYER_DIR}/VkLayer_LSFGVK_frame_generation.json"
LSFG_V2_CLI="${LSFG_BIN_DIR}/lsfg-vk-cli"
LSFG_V2_CONF="${LSFG_DIR}/conf.toml"

LSFG_V1_VERSION="1.0.0"
LSFG_V1_ARCHIVE="lsfg-vk_noui.zip"
LSFG_V1_URL="https://github.com/PancakeTAS/lsfg-vk/releases/download/v${LSFG_V1_VERSION}/${LSFG_V1_ARCHIVE}"
LSFG_V1_DEST="${L2_DOWNLOADS_DIR}/lsfg-vk-${LSFG_V1_VERSION}-noui.zip"

LSFG_V2_VERSION="2.0.0"
LSFG_V2_ARCHIVE="lsfg-vk-${LSFG_V2_VERSION}.tar.xz"
LSFG_V2_URL="https://builds.lsfg-vk.dev/${LSFG_V2_ARCHIVE}"
LSFG_V2_DEST="${L2_DOWNLOADS_DIR}/${LSFG_V2_ARCHIVE}"

WOW64_RUNNER_NAME="wine-11.22-staging-amd64-wow64"
WOW64_ARCHIVE="${WOW64_RUNNER_NAME}.tar.xz"
WOW64_URL="https://github.com/Kron4ek/Wine-Builds/releases/download/11.22/${WOW64_ARCHIVE}"
WOW64_DEST_ARCHIVE="${L2_DOWNLOADS_DIR}/${WOW64_ARCHIVE}"
WOW64_RUNNER_DIR="${L2_RUNNERS_DIR}/${WOW64_RUNNER_NAME}"

MODE="install"
FORCE=0
TARGET_VER=""
for arg in "$@"; do
    case "${arg}" in
        --check|-c) MODE="check" ;;
        --force|-f) FORCE=1 ;;
        --v1)       TARGET_VER="1" ;;
        --v2)       TARGET_VER="2" ;;
        --help|-h)
            echo "Uso: $0 [--v1 | --v2] [--check | --force]"
            echo "  --v1      Instala/restaura lsfg-vk v${LSFG_V1_VERSION} (GitHub, modo legacy)."
            echo "  --v2      Instala lsfg-vk v${LSFG_V2_VERSION} (builds.lsfg-vk.dev, bindless + FP16 + lsfg-vk-cli)."
            echo "  --check   Solo diagnostica el estado de liblsfg-vk*.so, capa Vulkan y Lossless.dll."
            echo "  --force   Reinstala la versión seleccionada en tools/lsfg_vk/ (sin re-descargar Wine si ya existe)."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

get_installed_version() {
    if [[ -f "${LSFG_VERSION_FILE}" ]]; then
        tr -d '[:space:]' < "${LSFG_VERSION_FILE}"
    elif [[ -f "${LSFG_V2_LIB}" ]]; then
        echo "${LSFG_V2_VERSION}"
    elif [[ -f "${LSFG_V1_LIB}" ]]; then
        echo "${LSFG_V1_VERSION}"
    else
        echo ""
    fi
}

download_file() {
    local url="$1"
    local dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fSL "${url}" -o "${dest}"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "${dest}" "${url}"
    else
        log_error "Se requiere 'curl' o 'wget' para descargar ${url}."
        exit 1
    fi
}

report_status() {
    local inst_ver
    inst_ver="$(get_installed_version)"
    if [[ -n "${inst_ver}" ]]; then
        log_info "Versión lsfg-vk activa: v${inst_ver}"
    fi

    if [[ -f "${LSFG_V2_LIB}" ]]; then
        log_success "Capa v2 encontrada: ${LSFG_V2_LIB}"
    elif [[ -f "${LSFG_V1_LIB}" ]]; then
        log_success "Capa encontrada: ${LSFG_V1_LIB}"
    else
        log_warn "Falta librería: ${LSFG_V1_LIB} o ${LSFG_V2_LIB}"
    fi

    if [[ -x "${LSFG_V2_CLI}" ]]; then
        log_success "CLI v2 encontrado: ${LSFG_V2_CLI}"
    fi

    if [[ -f "${LSFG_V2_JSON}" ]]; then
        log_success "Manifiesto Vulkan v2: ${LSFG_V2_JSON}"
    elif [[ -f "${LSFG_V1_JSON}" ]]; then
        log_success "Manifiesto Vulkan: ${LSFG_V1_JSON}"
    else
        log_warn "Falta manifiesto Vulkan en: ${LSFG_LAYER_DIR}"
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

install_v1() {
    if [[ -f "${LSFG_V1_LIB}" && -f "${LSFG_V1_JSON}" && ! -f "${LSFG_V2_JSON}" && "${FORCE}" != "1" ]]; then
        log_success "lsfg-vk v${LSFG_V1_VERSION} ya está instalado en ${LSFG_DIR}"
        return 0
    fi

    if [[ ! -f "${LSFG_V1_DEST}" || ( "${FORCE}" == "1" && ! -s "${LSFG_V1_DEST}" ) ]]; then
        log_info "Descargando lsfg-vk v${LSFG_V1_VERSION} (${LSFG_V1_ARCHIVE}) desde GitHub..."
        download_file "${LSFG_V1_URL}" "${LSFG_V1_DEST}"
    fi

    log_info "Extrayendo lsfg-vk v${LSFG_V1_VERSION} (liblsfg-vk.so)..."
    local tmp_dir
    tmp_dir="$(mktemp -d)"
    _LSFG_TMP_DIR="${tmp_dir}"
    trap 'rm -rf "${_LSFG_TMP_DIR:-}"' EXIT RETURN

    python3 -c '
import os, sys, zipfile
archive, dest = sys.argv[1], os.path.realpath(sys.argv[2])
with zipfile.ZipFile(archive, "r") as zf:
    for info in zf.infolist():
        target = os.path.realpath(os.path.join(dest, info.filename))
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError(f"Unsafe zip member rejected: {info.filename}")
    zf.extractall(dest)
' "${LSFG_V1_DEST}" "${tmp_dir}"

    local found_so
    found_so="$(find "${tmp_dir}" -type f -name "liblsfg-vk*.so*" | head -n 1 || true)"
    if [[ -z "${found_so}" ]]; then
        log_error "No se encontró liblsfg-vk.so dentro de ${LSFG_V1_DEST}."
        exit 1
    fi

    # Atomic switch: clear any stale v2 manifests/binaries to prevent double layer loading
    rm -f "${LSFG_LAYER_DIR}"/VkLayer_LSFGVK_frame_generation*.json \
          "${LSFG_V2_LIB}" "${LSFG_V2_LIB32}" "${LSFG_V2_CLI}" "${LSFG_BIN_DIR}/lsfg-vk-ui"
    rm -rf "${LSFG_DIR}/layer.d"

    cp -f "${found_so}" "${LSFG_V1_LIB}.tmp.$$"
    chmod 755 "${LSFG_V1_LIB}.tmp.$$"
    mv -f "${LSFG_V1_LIB}.tmp.$$" "${LSFG_V1_LIB}"

    python3 -c '
import json, os, sys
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
tmp_path = f"{out_path}.tmp.{os.getpid()}"
with open(tmp_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
os.replace(tmp_path, out_path)
' "${LSFG_V1_LIB}" "${LSFG_V1_JSON}"
    printf '%s\n' "${LSFG_V1_VERSION}" > "${LSFG_VERSION_FILE}"
    log_success "lsfg-vk v${LSFG_V1_VERSION} instalado correctamente en ${LSFG_DIR}"
}

install_v2() {
    if [[ -f "${LSFG_V2_LIB}" && -f "${LSFG_V2_JSON}" && ! -f "${LSFG_V1_JSON}" && "${FORCE}" != "1" ]]; then
        log_success "lsfg-vk v${LSFG_V2_VERSION} ya está instalado en ${LSFG_DIR}"
        return 0
    fi

    if [[ ! -f "${LSFG_V2_DEST}" || ( "${FORCE}" == "1" && ! -s "${LSFG_V2_DEST}" ) ]]; then
        log_info "Descargando lsfg-vk v${LSFG_V2_VERSION} (${LSFG_V2_ARCHIVE}) desde builds.lsfg-vk.dev..."
        download_file "${LSFG_V2_URL}" "${LSFG_V2_DEST}"
    fi

    log_info "Extrayendo lsfg-vk v${LSFG_V2_VERSION} (bindless + FP16 + lsfg-vk-cli)..."
    mkdir -p "${LSFG_BIN_DIR}"
    local tmp_dir
    tmp_dir="$(mktemp -d)"
    _LSFG_TMP_DIR="${tmp_dir}"
    trap 'rm -rf "${_LSFG_TMP_DIR:-}"' EXIT RETURN

    python3 -c '
import os, sys, tarfile
archive, dest = sys.argv[1], os.path.realpath(sys.argv[2])
with tarfile.open(archive, "r:*") as tf:
    for member in tf.getmembers():
        if member.isdev() or member.isfifo():
            raise ValueError(f"Unsafe tar member type rejected: {member.name}")
        target = os.path.realpath(os.path.join(dest, member.name))
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError(f"Unsafe tar path traversal rejected: {member.name}")
        if member.issym() or member.islnk():
            link_target = os.path.realpath(os.path.join(os.path.dirname(target), member.linkname))
            if os.path.commonpath([dest, link_target]) != dest:
                raise ValueError(f"Unsafe tar symlink rejected: {member.name} -> {member.linkname}")
    tf.extractall(dest)
' "${LSFG_V2_DEST}" "${tmp_dir}"

    local found_so64 found_so32 found_cli found_ui found_json64
    found_so64="$(find "${tmp_dir}" -type f -name "liblsfg-vk-layer.so" | head -n 1 || true)"
    found_so32="$(find "${tmp_dir}" -type f -name "liblsfg-vk-layer.x86.so" | head -n 1 || true)"
    found_cli="$(find "${tmp_dir}" -type f -name "lsfg-vk-cli" | head -n 1 || true)"
    found_ui="$(find "${tmp_dir}" -type f -name "lsfg-vk-ui" | head -n 1 || true)"
    found_json64="$(find "${tmp_dir}" -type f -name "VkLayer_LSFGVK_frame_generation.json" | head -n 1 || true)"
    if [[ -z "${found_so64}" || -z "${found_json64}" ]]; then
        log_error "Archivo v2 inesperado: falta liblsfg-vk-layer.so o VkLayer_LSFGVK_frame_generation.json."
        exit 1
    fi

    # Atomic switch: clear any stale v1 manifests/libraries to prevent double layer loading
    rm -f "${LSFG_V1_JSON}" "${LSFG_V1_LIB}" "${LSFG_LAYER_DIR}/VkLayer_LSFGVK_frame_generation.x86.json"
    rm -rf "${LSFG_DIR}/layer.d"

    cp -f "${found_so64}" "${LSFG_V2_LIB}.tmp.$$"
    chmod 755 "${LSFG_V2_LIB}.tmp.$$"
    mv -f "${LSFG_V2_LIB}.tmp.$$" "${LSFG_V2_LIB}"
    if [[ -n "${found_so32}" ]]; then
        cp -f "${found_so32}" "${LSFG_V2_LIB32}.tmp.$$"
        chmod 755 "${LSFG_V2_LIB32}.tmp.$$"
        mv -f "${LSFG_V2_LIB32}.tmp.$$" "${LSFG_V2_LIB32}"
    fi
    if [[ -n "${found_cli}" ]]; then
        cp -f "${found_cli}" "${LSFG_V2_CLI}.tmp.$$"
        chmod 755 "${LSFG_V2_CLI}.tmp.$$"
        mv -f "${LSFG_V2_CLI}.tmp.$$" "${LSFG_V2_CLI}"
    fi
    if [[ -n "${found_ui}" ]]; then
        cp -f "${found_ui}" "${LSFG_BIN_DIR}/lsfg-vk-ui.tmp.$$"
        chmod 755 "${LSFG_BIN_DIR}/lsfg-vk-ui.tmp.$$"
        mv -f "${LSFG_BIN_DIR}/lsfg-vk-ui.tmp.$$" "${LSFG_BIN_DIR}/lsfg-vk-ui"
    fi

    # Rewrite manifest with exact absolute library_path and preserve upstream disable_environment (DISABLE_LSFGVK=1)
    python3 -c '
import json, os, sys
src_json, lib_path, out_path = sys.argv[1:4]
with open(src_json, "r", encoding="utf-8") as f:
    manifest = json.load(f)
layer = manifest["layer"]
layer["library_path"] = lib_path
layer.setdefault("disable_environment", {"DISABLE_LSFGVK": "1"})
tmp_path = f"{out_path}.tmp.{os.getpid()}"
with open(tmp_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
os.replace(tmp_path, out_path)
' "${found_json64}" "${LSFG_V2_LIB}" "${LSFG_V2_JSON}"

    # Write default conf.toml (version = 2) atomically if absent
    if [[ ! -f "${LSFG_V2_CONF}" || "${FORCE}" == "1" ]]; then
        cat > "${LSFG_V2_CONF}.tmp.$$" <<'EOF'
version = 2

[global]
allow_fp16 = true

[[profile]]
name = "L2"
active_in = ["L2.exe"]
multiplier = 2
flow_scale = 0.85
performance_mode = true
pacing_mode = "vsync"
EOF
        mv -f "${LSFG_V2_CONF}.tmp.$$" "${LSFG_V2_CONF}"
    fi

    printf '%s\n' "${LSFG_V2_VERSION}" > "${LSFG_VERSION_FILE}"
    log_success "lsfg-vk v${LSFG_V2_VERSION} instalado correctamente en ${LSFG_DIR}"
}

if [[ "${MODE}" == "check" ]]; then
    report_status
    exit 0
fi

# Resolve target version: explicit flag > currently installed > safe default v1
if [[ -z "${TARGET_VER}" ]]; then
    cur_ver="$(get_installed_version)"
    if [[ "${cur_ver}" == 2.* ]]; then
        TARGET_VER="2"
    else
        TARGET_VER="1"
    fi
fi

mkdir -p "${L2_DOWNLOADS_DIR}" "${LSFG_LIB_DIR}" "${LSFG_LAYER_DIR}" "${L2_RUNNERS_DIR}"

if [[ "${TARGET_VER}" == "2" ]]; then
    install_v2
else
    install_v1
fi

if [[ ! -x "${WOW64_RUNNER_DIR}/bin/wine" ]]; then
    if [[ ! -f "${WOW64_DEST_ARCHIVE}" ]]; then
        log_info "Descargando runner Wine 11.22 WoW64 (${WOW64_ARCHIVE}) desde GitHub..."
        download_file "${WOW64_URL}" "${WOW64_DEST_ARCHIVE}"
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
