#!/usr/bin/env bash
# Environment and common variables for Lineage 2 Linux project

set -euo pipefail

export L2_PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export L2_CLIENTS_DIR="${L2_PROJECT_ROOT}/clients"
export L2_PREFIXES_DIR="${L2_PROJECT_ROOT}/prefixes"
export L2_TOOLS_DIR="${L2_PROJECT_ROOT}/tools"
export L2_RUNNERS_DIR="${L2_TOOLS_DIR}/runners"
export L2_DOWNLOADS_DIR="${L2_PROJECT_ROOT}/downloads"
export L2_CONFIG_DIR="${L2_PROJECT_ROOT}/config"
export L2_LOGS_DIR="${L2_PROJECT_ROOT}/logs"

# Tools bin directory in PATH
export PATH="${L2_TOOLS_DIR}/bin:${PATH}"

# Load local non-committed credentials if present
if [[ -f "${L2_PROJECT_ROOT}/.env" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "${L2_PROJECT_ROOT}/.env"
    set +a
fi

# Display settings for X11 / Wayland / Gamescope
export DISPLAY="${DISPLAY:-:0}"
if [[ -n "${XAUTHORITY:-}" ]]; then
    export XAUTHORITY
elif [[ -f "${HOME:-/tmp}/.Xauthority" ]]; then
    export XAUTHORITY="${HOME}/.Xauthority"
fi

# NVIDIA Prime Render Offload — enabled only on NVIDIA hosts (safe for AMD/Intel/SteamOS)
if [[ "${L2_FORCE_NVIDIA:-0}" == "1" || -e /dev/nvidia0 || -d /proc/driver/nvidia ]] || command -v nvidia-smi >/dev/null 2>&1; then
    export __NV_PRIME_RENDER_OFFLOAD=1
    export __VK_LAYER_NV_optimus=NVIDIA_only
fi

# Wine DLL overrides for custom server loaders (dsetup.dll)
export WINEDLLOVERRIDES="dsetup=n,b${WINEDLLOVERRIDES:+;${WINEDLLOVERRIDES}}"

# DXVK optimizations (error-only logging: 0 FPS cost, full crash visibility)
export DXVK_LOG_LEVEL="${DXVK_LOG_LEVEL:-error}"
export DXVK_LOG_PATH="${DXVK_LOG_PATH:-${L2_LOGS_DIR}}"
export DXVK_STATE_CACHE=1
export DXVK_STATE_CACHE_PATH="${L2_TOOLS_DIR}/dxvk_cache"

# Wine low-latency audio buffer (PipeWire/PulseAudio) — overridable per profile/env
export PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-60}"

# Helper colors
C_RESET='\033[0m'
C_RED='\033[0;31m'
C_GREEN='\033[0;32m'
C_YELLOW='\033[0;33m'
C_BLUE='\033[0;34m'
C_CYAN='\033[0;36m'

log_info()    { echo -e "${C_CYAN}[INFO]${C_RESET} $*"; }
log_success() { echo -e "${C_GREEN}[SUCCESS]${C_RESET} $*"; }
log_warn()    { echo -e "${C_YELLOW}[WARN]${C_RESET} $*"; }
log_error()   { echo -e "${C_RED}[ERROR]${C_RESET} $*" >&2; }
