#!/usr/bin/env bash
# Injects fine-tuning configuration into a Lineage 2 client system directory

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

SERVER_ID=""
FORCE_TUNING=0
for arg in "$@"; do
    case "${arg}" in
        --force|-f) FORCE_TUNING=1 ;;
        *) [[ -z "${SERVER_ID}" ]] && SERVER_ID="${arg}" ;;
    esac
done

if [[ -z "${SERVER_ID}" ]]; then
    log_error "Uso: $0 <server_id> [--force]"
    exit 1
fi

CLIENT_SYSTEM_DIR="${L2_CLIENTS_DIR}/${SERVER_ID}/system"

if [[ ! -d "${CLIENT_SYSTEM_DIR}" ]]; then
    log_warn "El directorio '${CLIENT_SYSTEM_DIR}' aún no existe."
    log_info "Crea la carpeta o descomprime el cliente antes de aplicar el tuning."
    mkdir -p "${CLIENT_SYSTEM_DIR}"
fi

log_info "Aplicando fine-tuning a: ${SERVER_ID}..."

DXVK_TEMPLATE="${L2_CONFIG_DIR}/dxvk.conf.template"
OPT_TEMPLATE="${L2_CONFIG_DIR}/Option.ini.template"
case "${SERVER_ID}" in
    l2suda-asedio)
        [[ -f "${L2_CONFIG_DIR}/dxvk.siege.conf.template" ]] && DXVK_TEMPLATE="${L2_CONFIG_DIR}/dxvk.siege.conf.template"
        [[ -f "${L2_CONFIG_DIR}/Option.siege.ini.template" ]] && OPT_TEMPLATE="${L2_CONFIG_DIR}/Option.siege.ini.template"
        ;;
    l2suda-optimizado|l2suda-optimizado-plus|l2suda-clan-mod)
        [[ -f "${L2_CONFIG_DIR}/Option.optimized.ini.template" ]] && OPT_TEMPLATE="${L2_CONFIG_DIR}/Option.optimized.ini.template"
        ;;
esac

# 1. Inyectar dxvk.conf de forma atómica
cp -f "${DXVK_TEMPLATE}" "${CLIENT_SYSTEM_DIR}/dxvk.conf.tmp.$$"
mv -f "${CLIENT_SYSTEM_DIR}/dxvk.conf.tmp.$$" "${CLIENT_SYSTEM_DIR}/dxvk.conf"
log_success "dxvk.conf ($(basename "${DXVK_TEMPLATE}")) inyectado en ${CLIENT_SYSTEM_DIR}/dxvk.conf"

# 2. Inyectar Option.ini (nuevo o con --force respaldando el anterior) y asegurar crash-guards
if [[ ! -f "${CLIENT_SYSTEM_DIR}/Option.ini" || "${FORCE_TUNING}" == "1" ]]; then
    if [[ -f "${CLIENT_SYSTEM_DIR}/Option.ini" ]]; then
        cp -p "${CLIENT_SYSTEM_DIR}/Option.ini" "${CLIENT_SYSTEM_DIR}/Option.ini.bak-pre-tuning"
    fi
    cp -f "${OPT_TEMPLATE}" "${CLIENT_SYSTEM_DIR}/Option.ini.tmp.$$"
    mv -f "${CLIENT_SYSTEM_DIR}/Option.ini.tmp.$$" "${CLIENT_SYSTEM_DIR}/Option.ini"
    log_success "Option.ini ($(basename "${OPT_TEMPLATE}")) inyectado."
else
    log_info "Option.ini existente detectado; se mantiene para no sobrescribir keybindings (usa --force para reemplazar)."
fi

python3 "${SCRIPT_DIR}/patch_option_ini.py" "${CLIENT_SYSTEM_DIR}/Option.ini"
log_success "Crash-guards UE2.5 (UseAGP, GPUAnimation, PostProc, StartupFullScreen) verificados en Option.ini."

# 3. Inyectar vkBasalt.conf adaptado al directorio actual (sin depender de /mnt/disk4u/L2)
if [[ -f "${L2_CONFIG_DIR}/vkBasalt.conf.template" && -d "${L2_TOOLS_DIR}/vkbasalt" ]]; then
    python3 -c '
import sys
src, dst, root = sys.argv[1:4]
with open(src, "r", encoding="utf-8") as f:
    text = f.read()
with open(dst, "w", encoding="utf-8") as f:
    f.write(text.replace("/mnt/disk4u/L2", root))
' "${L2_CONFIG_DIR}/vkBasalt.conf.template" "${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf" "${L2_PROJECT_ROOT}"
    log_success "vkBasalt.conf actualizado en ${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf"
fi
