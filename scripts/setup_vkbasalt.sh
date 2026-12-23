#!/usr/bin/env bash
# Builds and installs patched 64-bit vkBasalt v0.3.2.10 (compatible with lsfg-vk's
# compute-only internal Vulkan device) and generates implicit Vulkan layer manifests
# under tools/vkbasalt/xdg64 and tools/vkbasalt/xdg32.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

VKBASALT_TAG="v0.3.2.10"
VKBASALT_REPO="https://github.com/DadSchoorse/vkBasalt.git"
VKBASALT_DIR="${L2_TOOLS_DIR}/vkbasalt"
VKBASALT_SRC="${VKBASALT_DIR}/src"
VKBASALT_BUILD64="${VKBASALT_SRC}/builddir.64"
VKBASALT_BUILD32="${VKBASALT_SRC}/builddir.32"
VKBASALT_INSTALL="${VKBASALT_DIR}/install"
VKBASALT_LIB64="${VKBASALT_INSTALL}/lib64/libvkbasalt.so"
VKBASALT_LIB32="${VKBASALT_INSTALL}/lib32/libvkbasalt.so"
VKBASALT_XDG64_DIR="${VKBASALT_DIR}/xdg64/vulkan/implicit_layer.d"
VKBASALT_XDG64_JSON="${VKBASALT_XDG64_DIR}/vkBasalt.x86_64.json"
VKBASALT_XDG32_DIR="${VKBASALT_DIR}/xdg32/vulkan/implicit_layer.d"
VKBASALT_XDG32_JSON="${VKBASALT_XDG32_DIR}/vkBasalt.x86.json"
VKBASALT_CONF="${VKBASALT_DIR}/vkBasalt.conf"
RESHADE_SHADERS_DIR="${VKBASALT_DIR}/reshade-shaders"
RESHADE_SHADERS_REPO="https://github.com/crosire/reshade-shaders.git"
RESHADE_SHADERS_BRANCH="slim"
SWEETFX_DIR="${VKBASALT_DIR}/sweetfx"
SWEETFX_REPO="https://github.com/CeeJayDK/SweetFX.git"
SWEETFX_BRANCH="master"
# qUINT (MXAO) is "All rights reserved": downloaded here at a pinned commit, never committed to the repo.
# scripts/build_l2fx.py derives tools/vkbasalt/l2fx/ (HUD-masked copy + L2 wrapper) on this machine.
QUINT_REPO="https://github.com/martymcmodding/qUINT.git"
QUINT_COMMIT="98fed77b26669202027f575a6d8f590426c21ebd"
QUINT_DIR="${VKBASALT_DIR}/qUINT"
L2FX_DIR="${VKBASALT_DIR}/l2fx"
COMPAT_PATCH="${L2_TOOLS_DIR}/patches/vkbasalt-lsfg-compat.patch"
# A/B en caliente: effects2/effects3 + variantKeyN (flechas). Se aplica DESPUÉS del parche de compatibilidad.
VARIANTS_PATCH="${L2_TOOLS_DIR}/patches/vkbasalt-ab-variants.patch"
VKBASALT_PATCHES=("${COMPAT_PATCH}" "${VARIANTS_PATCH}")

MODE="install"
FORCE=0
for arg in "$@"; do
    case "${arg}" in
        --check|-c) MODE="check" ;;
        --force|-f) FORCE=1 ;;
        --help|-h)
            echo "Uso: $0 [--check | --force]"
            echo "  --check   Diagnostica el estado de vkBasalt 32/64-bit y sus manifiestos implícitos."
            echo "  --force   Recompila libvkbasalt.so 64/32-bit y regenera los manifiestos implícitos."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

report_status() {
    if [[ -f "${VKBASALT_LIB64}" ]]; then
        log_success "vkBasalt 64-bit encontrado: ${VKBASALT_LIB64}"
    else
        log_warn "Falta librería 64-bit: ${VKBASALT_LIB64}"
    fi
    if [[ -f "${VKBASALT_XDG64_JSON}" ]]; then
        log_success "Manifiesto implícito 64-bit: ${VKBASALT_XDG64_JSON}"
    else
        log_warn "Falta manifiesto implícito 64-bit: ${VKBASALT_XDG64_JSON}"
    fi
    if [[ -f "${VKBASALT_LIB32}" ]]; then
        log_success "vkBasalt 32-bit encontrado: ${VKBASALT_LIB32}"
    else
        log_warn "Falta librería 32-bit: ${VKBASALT_LIB32}"
    fi
    if [[ -f "${VKBASALT_XDG32_JSON}" ]]; then
        log_success "Manifiesto implícito 32-bit: ${VKBASALT_XDG32_JSON}"
    else
        log_warn "Falta manifiesto implícito 32-bit: ${VKBASALT_XDG32_JSON}"
    fi
    if [[ -d "${RESHADE_SHADERS_DIR}/Shaders" ]]; then
        log_success "Shaders ReShade encontrados: ${RESHADE_SHADERS_DIR}"
    else
        log_warn "Faltan shaders ReShade: ${RESHADE_SHADERS_DIR} (ejecuta ./scripts/setup_vkbasalt.sh)"
    fi
    if [[ -d "${SWEETFX_DIR}/Shaders/SweetFX" ]]; then
        log_success "Shaders SweetFX encontrados: ${SWEETFX_DIR}"
    else
        log_warn "Faltan shaders SweetFX: ${SWEETFX_DIR} (ejecuta ./scripts/setup_vkbasalt.sh)"
    fi
}

write_manifest() {
    local lib_path="$1"
    local out_path="$2"
    mkdir -p "$(dirname "${out_path}")"
    python3 -c '
import json, sys
lib_path, out_path = sys.argv[1:3]
manifest = {
    "file_format_version": "1.0.0",
    "layer": {
        "name": "VK_LAYER_VKBASALT_post_processing",
        "type": "GLOBAL",
        "library_path": lib_path,
        "api_version": "1.3.223",
        "implementation_version": "1",
        "description": "a post processing layer",
        "functions": {
            "vkGetInstanceProcAddr": "vkBasalt_GetInstanceProcAddr",
            "vkGetDeviceProcAddr": "vkBasalt_GetDeviceProcAddr",
        },
        "enable_environment": {"ENABLE_VKBASALT": "1"},
        "disable_environment": {"DISABLE_VKBASALT": "1"},
    },
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")
' "${lib_path}" "${out_path}"
}

if [[ "${MODE}" == "check" ]]; then
    report_status
    exit 0
fi

for req in meson ninja g++ glslangValidator patch python3 git; do
    if ! command -v "${req}" >/dev/null 2>&1; then
        log_error "Falta herramienta requerida para compilar vkBasalt 64-bit: ${req}"
        if [[ -f /etc/os-release ]] && grep -qiE 'steamos|steamdeck|bazzite|immutable' /etc/os-release; then
            log_info "Sistema inmutable detectado (p. ej. SteamOS/Steam Deck):"
            log_info "  1) Compila dentro de distrobox (Ubuntu/Arch) montando esta carpeta, o"
            log_info "  2) Lanza el juego sin post-procesado usando '--no-vkbasalt' (o L2_VKBASALT=0)."
        else
            log_info "Instala dependencias (Ubuntu/Mint: sudo apt install -y meson ninja-build g++ glslang-tools patch git) o usa '--no-vkbasalt'."
        fi
        exit 1
    fi
done

if [[ ! -f "${COMPAT_PATCH}" ]]; then
    log_error "No se encontró el parche de compatibilidad: ${COMPAT_PATCH}"
    exit 1
fi

mkdir -p "${VKBASALT_DIR}" "${VKBASALT_INSTALL}/lib64"

if [[ ! -d "${VKBASALT_SRC}" ]]; then
    log_info "Clonando vkBasalt ${VKBASALT_TAG} en ${VKBASALT_SRC}..."
    git clone --depth 1 --branch "${VKBASALT_TAG}" "${VKBASALT_REPO}" "${VKBASALT_SRC}"
fi

if [[ ! -d "${RESHADE_SHADERS_DIR}/Shaders" ]]; then
    log_info "Descargando reshade-shaders (${RESHADE_SHADERS_BRANCH})..."
    rm -rf "${RESHADE_SHADERS_DIR}"
    git clone --depth 1 --branch "${RESHADE_SHADERS_BRANCH}" "${RESHADE_SHADERS_REPO}" "${RESHADE_SHADERS_DIR}"
fi

if [[ ! -d "${SWEETFX_DIR}/Shaders/SweetFX" ]]; then
    log_info "Descargando SweetFX (${SWEETFX_BRANCH})..."
    rm -rf "${SWEETFX_DIR}"
    git clone --depth 1 --branch "${SWEETFX_BRANCH}" "${SWEETFX_REPO}" "${SWEETFX_DIR}"
fi

if [[ "$(git -C "${QUINT_DIR}" rev-parse HEAD 2>/dev/null || true)" != "${QUINT_COMMIT}" ]]; then
    log_info "Descargando qUINT (MXAO) @ ${QUINT_COMMIT:0:8}..."
    rm -rf "${QUINT_DIR}"
    git init -q "${QUINT_DIR}"
    git -C "${QUINT_DIR}" fetch -q --depth 1 "${QUINT_REPO}" "${QUINT_COMMIT}"
    git -C "${QUINT_DIR}" checkout -q FETCH_HEAD
fi
if l2fx_status=$(python3 "${SCRIPT_DIR}/build_l2fx.py" ensure --quint-dir "${QUINT_DIR}" --out "${L2FX_DIR}"); then
    log_success "Efectos de profundidad L2 (MXAO con máscara de HUD): ${l2fx_status}"
else
    log_warn "No se pudo construir tools/vkbasalt/l2fx; el lanzador omitirá MXAO."
fi

# Stamp of the patch set: a library built from other patches (or upstream) is rebuilt automatically.
PATCH_STAMP="$(cat "${VKBASALT_PATCHES[@]}" | sha256sum | cut -c1-64)"

# A source tree patched with an older version of a patch neither reverse- nor forward-applies the new one:
# go back to the pristine upstream tag first, then apply the current set.
SRC_STAMP_FILE="${VKBASALT_SRC}/.l2-patches-sha256"
if [[ "$(cat "${SRC_STAMP_FILE}" 2>/dev/null || true)" != "${PATCH_STAMP}" ]]; then
    log_info "El set de parches cambió: restaurando las fuentes de vkBasalt ${VKBASALT_TAG} antes de parchear..."
    git -C "${VKBASALT_SRC}" reset -q --hard
    git -C "${VKBASALT_SRC}" clean -q -fdx
fi

# Apply patches idempotently and in order (variants patch depends on the compat patch)
for vkb_patch in "${VKBASALT_PATCHES[@]}"; do
    if patch -d "${VKBASALT_SRC}" -p1 -R --dry-run -s < "${vkb_patch}" >/dev/null 2>&1; then
        log_info "Parche $(basename "${vkb_patch}") ya estaba aplicado."
    else
        log_info "Aplicando parche $(basename "${vkb_patch}")..."
        patch -d "${VKBASALT_SRC}" -p1 --forward < "${vkb_patch}"
    fi
done
printf '%s\n' "${PATCH_STAMP}" > "${SRC_STAMP_FILE}"
needs_build() {
    local lib="$1"
    [[ "${FORCE}" == "1" || ! -f "${lib}" || "$(cat "${lib}.patches-sha256" 2>/dev/null || true)" != "${PATCH_STAMP}" ]]
}

TMP_SHIM_DIR=""
cleanup_shim() {
    [[ -n "${TMP_SHIM_DIR}" && -d "${TMP_SHIM_DIR}" ]] && rm -rf "${TMP_SHIM_DIR}"
    return 0
}
trap cleanup_shim EXIT

# install_lib <built .so> <destination>: atomic copy, previous build kept as <destination>.prev for rollback
install_lib() {
    local built="$1" dst="$2"
    mkdir -p "$(dirname "${dst}")"
    if [[ -f "${dst}" ]]; then
        cp -f "${dst}" "${dst}.prev"
    fi
    cp -f "${built}" "${dst}.tmp.$$"
    chmod 755 "${dst}.tmp.$$"
    mv -f "${dst}.tmp.$$" "${dst}"
    printf '%s\n' "${PATCH_STAMP}" > "${dst}.patches-sha256"
}

if needs_build "${VKBASALT_LIB64}"; then
    EXTRA_PKG_CONFIG=""
    if ! pkg-config --exists x11 2>/dev/null; then
        X11_SO64=""
        for cand in /usr/lib/x86_64-linux-gnu/libX11.so.6 /usr/lib64/libX11.so.6 /usr/lib/libX11.so.6; do
            if [[ -e "${cand}" ]]; then
                X11_SO64="${cand}"
                break
            fi
        done
        if [[ -z "${X11_SO64}" || ! -f /usr/include/X11/Xlib.h ]]; then
            log_error "No se encontraron cabeceras/librería libX11 de 64 bits (instala libx11-dev)."
            exit 1
        fi
        log_info "pkg-config x11 ausente (entorno multilib); creando shim temporal enlazando ${X11_SO64}..."
        TMP_SHIM_DIR="$(mktemp -d)"
        ln -sf "${X11_SO64}" "${TMP_SHIM_DIR}/libX11.so"
        cat > "${TMP_SHIM_DIR}/x11.pc" <<EOF
prefix=/usr
exec_prefix=\${prefix}
libdir=${TMP_SHIM_DIR}
includedir=/usr/include

Name: X11
Description: X Library (local multilib shim)
Version: 1.8.0
Libs: -L\${libdir} -Wl,--as-needed -lX11
Cflags: -I\${includedir}
EOF
        EXTRA_PKG_CONFIG="${TMP_SHIM_DIR}"
    fi

    # Always configure from scratch: a previous build dir may point at a deleted temporary X11 shim
    rm -rf "${VKBASALT_BUILD64}"
    log_info "Configurando y compilando vkBasalt 64-bit..."
    PKG_CONFIG_PATH="${EXTRA_PKG_CONFIG}${PKG_CONFIG_PATH:+:${PKG_CONFIG_PATH}}" \
        meson setup "${VKBASALT_BUILD64}" "${VKBASALT_SRC}" \
        --buildtype=release \
        --prefix="${VKBASALT_INSTALL}" \
        --libdir=lib64 \
        -Dwith_so=true \
        -Dwith_json=false \
        -Dappend_libdir_vkbasalt=false
    ninja -C "${VKBASALT_BUILD64}"
    install_lib "${VKBASALT_BUILD64}/src/libvkbasalt.so" "${VKBASALT_LIB64}"
    log_success "libvkbasalt.so 64-bit instalado en ${VKBASALT_LIB64}"
else
    log_success "libvkbasalt.so 64-bit ya instalado y al día en ${VKBASALT_LIB64}"
fi

# 32-bit layer: the daily profiles (win32 prefix, no --lsfg) load this one.
if needs_build "${VKBASALT_LIB32}"; then
    X11_PC32=""
    for cand in /usr/lib/i386-linux-gnu/pkgconfig /usr/lib32/pkgconfig; do
        if [[ -f "${cand}/x11.pc" ]]; then
            X11_PC32="${cand}"
            break
        fi
    done
    if [[ -z "${X11_PC32}" ]] || ! echo 'int main(void){return 0;}' | gcc -m32 -x c - -o /dev/null 2>/dev/null; then
        log_warn "No se puede compilar vkBasalt 32-bit (instala gcc-multilib g++-multilib libx11-dev:i386); se mantiene ${VKBASALT_LIB32}."
    else
        rm -rf "${VKBASALT_BUILD32}"
        log_info "Configurando y compilando vkBasalt 32-bit (-m32)..."
        # PKG_CONFIG_LIBDIR replaces the default search path: keep /usr/share/pkgconfig (xproto, kbproto...)
        if CFLAGS="-m32" CXXFLAGS="-m32" LDFLAGS="-m32" ASFLAGS="--32" PKG_CONFIG_LIBDIR="${X11_PC32}:/usr/share/pkgconfig" \
            meson setup "${VKBASALT_BUILD32}" "${VKBASALT_SRC}" \
            --buildtype=release \
            --prefix="${VKBASALT_INSTALL}" \
            --libdir=lib32 \
            -Dwith_so=true \
            -Dwith_json=false \
            -Dappend_libdir_vkbasalt=false \
            && ninja -C "${VKBASALT_BUILD32}"; then
            install_lib "${VKBASALT_BUILD32}/src/libvkbasalt.so" "${VKBASALT_LIB32}"
            log_success "libvkbasalt.so 32-bit instalado en ${VKBASALT_LIB32} (anterior en ${VKBASALT_LIB32}.prev)"
        else
            log_warn "Falló la compilación 32-bit (ver ${VKBASALT_BUILD32}/meson-logs); se mantiene ${VKBASALT_LIB32}."
        fi
    fi
else
    log_success "libvkbasalt.so 32-bit ya instalado y al día en ${VKBASALT_LIB32}"
fi

write_manifest "${VKBASALT_LIB64}" "${VKBASALT_XDG64_JSON}"
if [[ -f "${VKBASALT_LIB32}" ]]; then
    write_manifest "${VKBASALT_LIB32}" "${VKBASALT_XDG32_JSON}"
fi

if [[ ! -f "${VKBASALT_CONF}" && -f "${L2_CONFIG_DIR}/vkBasalt.conf.template" ]]; then
    python3 -c '
import sys
src, dst, root = sys.argv[1:4]
with open(src, "r", encoding="utf-8") as f:
    text = f.read()
with open(dst, "w", encoding="utf-8") as f:
    f.write(text.replace("/mnt/disk4u/L2", root))
' "${L2_CONFIG_DIR}/vkBasalt.conf.template" "${VKBASALT_CONF}" "${L2_PROJECT_ROOT}"
    log_success "vkBasalt.conf generado desde plantilla en ${VKBASALT_CONF}"
fi

report_status
