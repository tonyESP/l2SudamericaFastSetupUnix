#!/usr/bin/env bash
# Unattended Wine prefix provisioning script for Lineage 2

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

SERVER_ID=""
WOW64_MODE=0
for arg in "$@"; do
    case "${arg}" in
        --wow64) WOW64_MODE=1 ;;
        --help|-h)
            echo "Uso: $0 <server_id> [--wow64]"
            exit 0
            ;;
        -*)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
        *)
            [[ -z "${SERVER_ID}" ]] && SERVER_ID="${arg}"
            ;;
    esac
done

if [[ -z "${SERVER_ID}" ]]; then
    log_error "Uso: $0 <server_id> [--wow64]"
    log_info "Ejemplo: $0 l2suda-optimizado-plus --wow64"
    exit 1
fi

BASE_PREFIX_PATH="${L2_PREFIXES_DIR}/${SERVER_ID}"
if [[ "${WOW64_MODE}" == "1" ]]; then
    PREFIX_PATH="${BASE_PREFIX_PATH}-wow64"
    log_info "Aprovisionando prefijo Wine WoW64 (64-bit) aislado para: ${SERVER_ID}"
else
    PREFIX_PATH="${BASE_PREFIX_PATH}"
    log_info "Aprovisionando prefijo Wine aislado para: ${SERVER_ID}"
fi
log_info "Ruta de destino: ${PREFIX_PATH}"

# Ensure winetricks is available
WINETRICKS_BIN=""
if command -v winetricks >/dev/null 2>&1; then
    WINETRICKS_BIN=$(command -v winetricks)
else
    WINETRICKS_BIN="${L2_TOOLS_DIR}/winetricks"
    if [[ ! -f "${WINETRICKS_BIN}" ]]; then
        log_info "Descargando winetricks standalone..."
        curl -fSL "https://raw.githubusercontent.com/Winetricks/winetricks/master/src/winetricks" -o "${WINETRICKS_BIN}"
        chmod +x "${WINETRICKS_BIN}"
    fi
fi

# Locate Wine runner (honor servers.json declared runner before falling back to current/system)
DECLARED_RUNNER=$(python3 -c '
import json, sys
cfg_path, server_id = sys.argv[1], sys.argv[2]
try:
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    srv = data.get("servers", {}).get(server_id, {})
    print(srv.get("runner") or data.get("default_runner", ""))
except Exception:
    pass
' "${L2_CONFIG_DIR}/servers.json" "${SERVER_ID}")

RUNNER_BIN=""
if [[ "${WOW64_MODE}" == "1" ]]; then
    if [[ -x "${L2_RUNNERS_DIR}/wine-11.22-staging-amd64-wow64/bin/wine" ]]; then
        RUNNER_BIN="${L2_RUNNERS_DIR}/wine-11.22-staging-amd64-wow64/bin/wine"
    else
        log_error "No se encontró el runner WoW64 (wine-11.22-staging-amd64-wow64). Ejecuta: ${SCRIPT_DIR}/setup_lsfg.sh"
        exit 1
    fi
elif [[ -n "${DECLARED_RUNNER}" && -x "${L2_RUNNERS_DIR}/${DECLARED_RUNNER}/bin/wine" ]]; then
    RUNNER_BIN="${L2_RUNNERS_DIR}/${DECLARED_RUNNER}/bin/wine"
elif [[ -x "${L2_RUNNERS_DIR}/current/bin/wine" ]]; then
    RUNNER_BIN="${L2_RUNNERS_DIR}/current/bin/wine"
elif command -v wine >/dev/null 2>&1; then
    RUNNER_BIN=$(command -v wine)
else
    log_error "No se encontró Wine. Ejecuta primero: ${SCRIPT_DIR}/setup_runner.sh download"
    exit 1
fi

export WINE="${RUNNER_BIN}"
export WINESERVER="$(dirname "${RUNNER_BIN}")/wineserver"
export PATH="$(dirname "${RUNNER_BIN}"):${PATH}"
export WINEPREFIX="${PREFIX_PATH}"
if [[ "${WOW64_MODE}" == "1" ]]; then
    export WINEARCH="win64"
    log_info "Inicializando Wineprefix (WoW64 / win64 arch)..."
else
    export WINEARCH="win32"
    log_info "Inicializando Wineprefix (32-bit arch)..."
fi

"${WINE}" wineboot --init
"${WINESERVER}" -w

# Extract winetricks packages dynamically from config/servers.json (SOLID Open/Closed)
TRICKS_STR=$(python3 -c '
import json, sys
cfg_path, server_id = sys.argv[1], sys.argv[2]
try:
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    tricks = data.get("servers", {}).get(server_id, {}).get("winetricks", [])
    print(" ".join(tricks))
except Exception:
    pass
' "${L2_CONFIG_DIR}/servers.json" "${SERVER_ID}")

TRICKS=()
if [[ -n "${TRICKS_STR}" ]]; then
    read -r -a TRICKS <<< "${TRICKS_STR}"
fi

if [[ ${#TRICKS[@]} -eq 0 ]]; then
    TRICKS=(corefonts tahoma d3dx9 vcrun2008 msxml4)
fi

if [[ "${WOW64_MODE}" == "1" && -d "${BASE_PREFIX_PATH}/drive_c/windows" ]]; then
    log_info "Reutilizando fuentes y DLLs Win32 desde el prefijo base (${BASE_PREFIX_PATH})..."
    mkdir -p "${PREFIX_PATH}/drive_c/windows/Fonts" "${PREFIX_PATH}/drive_c/windows/syswow64"
    if [[ -d "${BASE_PREFIX_PATH}/drive_c/windows/Fonts" ]]; then
        cp -rn "${BASE_PREFIX_PATH}/drive_c/windows/Fonts/." "${PREFIX_PATH}/drive_c/windows/Fonts/" 2>/dev/null || true
    fi
    if [[ -d "${BASE_PREFIX_PATH}/drive_c/windows/system32" ]]; then
        for dll_pat in 'd3dx9_*.dll' 'msxml4*.dll' 'msvcr90.dll' 'msvcp90.dll' 'atl90.dll'; do
            for dll_f in "${BASE_PREFIX_PATH}/drive_c/windows/system32/"${dll_pat}; do
                if [[ -f "${dll_f}" ]]; then
                    cp -f "${dll_f}" "${PREFIX_PATH}/drive_c/windows/syswow64/" 2>/dev/null || true
                fi
            done
        done
    fi
else
    log_info "Instalando dependencias desatendidas: ${TRICKS[*]}..."
    "${WINETRICKS_BIN}" -q "${TRICKS[@]}" || {
        log_warn "Algunas dependencias opcionales reportaron advertencias, continuando..."
    }
fi

"${WINESERVER}" -w

# Disable Wine mouse acceleration for linear 1:1 camera rotation
if [[ -f "${PREFIX_PATH}/user.reg" ]]; then
    sed -i -E 's/^"MouseSpeed"=.*/"MouseSpeed"="0"/; s/^"MouseThreshold1"=.*/"MouseThreshold1"="0"/; s/^"MouseThreshold2"=.*/"MouseThreshold2"="0"/' "${PREFIX_PATH}/user.reg"
    log_info "Aceleración de ratón desactivada en user.reg (giro 1:1)."
fi

# Registry keys through `wine reg add`, not appended to user.reg: an appended section is skipped when the prefix
# already has one with that name (another X11 Driver setting), and the key never lands. `reg add` is idempotent.
if "${WINE}" reg add 'HKCU\Software\Wine\WineDbg' /v ShowCrashDialog /t REG_DWORD /d 0 /f >/dev/null 2>&1; then
    log_info "Ventanas emergentes de crash desactivadas en WineDbg."
else
    log_warn "No se pudo escribir ShowCrashDialog en el registro de Wine."
fi
if "${WINE}" reg add 'HKCU\Software\Wine\X11 Driver' /v UseTakeFocus /t REG_SZ /d N /f >/dev/null 2>&1; then
    log_info "UseTakeFocus=N configurado en X11 Driver (evita bloqueos de foco con GNOME/Super)."
else
    log_warn "No se pudo escribir UseTakeFocus=N: Alt-Tab o la tecla Super pueden dejar la pantalla en negro."
fi
"${WINESERVER}" -w

# Copy DXVK config template if available
if [[ -f "${L2_CONFIG_DIR}/dxvk.conf.template" ]]; then
    mkdir -p "${PREFIX_PATH}/drive_c"
    cp "${L2_CONFIG_DIR}/dxvk.conf.template" "${PREFIX_PATH}/drive_c/dxvk.conf"
    log_info "dxvk.conf inyectado en el prefijo."
fi

log_success "Prefijo ${SERVER_ID} aprovisionado correctamente en ${PREFIX_PATH}"
