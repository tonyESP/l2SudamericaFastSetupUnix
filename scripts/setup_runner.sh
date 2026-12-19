#!/usr/bin/env bash
# Helper to detect or download the default Kron4ek Wine Staging runner

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

RUNNER_VERSION="11.22"
RUNNER_DEFAULT_NAME="wine-${RUNNER_VERSION}-staging-amd64"
TARGET_DIR="${L2_RUNNERS_DIR}/${RUNNER_DEFAULT_NAME}"

find_active_runner() {
    # 1. Project local runner
    if [[ -x "${L2_RUNNERS_DIR}/current/bin/wine" ]]; then
        echo "${L2_RUNNERS_DIR}/current/bin/wine"
        return 0
    fi
    if [[ -x "${TARGET_DIR}/bin/wine" ]]; then
        echo "${TARGET_DIR}/bin/wine"
        return 0
    fi

    # 2. Lutris runner if installed
    local lutris_runner
    lutris_runner=$(find "${HOME}/.local/share/lutris/runners/wine" -name "wine" -type f -executable 2>/dev/null | head -n 1 || true)
    if [[ -n "${lutris_runner}" ]]; then
        echo "${lutris_runner}"
        return 0
    fi

    # 3. System wine
    if command -v wine >/dev/null 2>&1; then
        command -v wine
        return 0
    fi

    return 1
}

download_wine_runner() {
    local tarball_name="${RUNNER_DEFAULT_NAME}.tar.xz"
    local url="https://github.com/Kron4ek/Wine-Builds/releases/download/${RUNNER_VERSION}/${tarball_name}"
    local dest_archive="${L2_DOWNLOADS_DIR}/${tarball_name}"

    mkdir -p "${L2_DOWNLOADS_DIR}" "${L2_RUNNERS_DIR}"

    if [[ ! -f "${dest_archive}" ]]; then
        log_info "Descargando runner Kron4ek Wine Staging (${RUNNER_DEFAULT_NAME})..."
        curl -fSL "${url}" -o "${dest_archive}"
    fi

    log_info "Extrayendo en ${L2_RUNNERS_DIR}..."
    tar -xf "${dest_archive}" -C "${L2_RUNNERS_DIR}"

    if [[ ! -x "${TARGET_DIR}/bin/wine" ]]; then
        log_error "Extracción inesperada: no se encontró ${TARGET_DIR}/bin/wine"
        exit 1
    fi

    # Symlink current runner
    ln -sfn "${TARGET_DIR}" "${L2_RUNNERS_DIR}/current"
    log_success "Runner instalado y configurado en ${L2_RUNNERS_DIR}/current -> ${TARGET_DIR}"
}

if [[ "${1:-}" == "download" ]]; then
    download_wine_runner
else
    RUNNER_BIN=$(find_active_runner || true)
    if [[ -n "${RUNNER_BIN}" ]]; then
        log_success "Runner activo encontrado: ${RUNNER_BIN}"
    else
        log_warn "No se encontró ningún runner de Wine instalado."
        log_info "Ejecuta: ${0} download para descargar ${RUNNER_DEFAULT_NAME} automáticamente."
    fi
fi
