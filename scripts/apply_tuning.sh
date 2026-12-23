#!/usr/bin/env bash
# Injects fine-tuning configuration into a Lineage 2 client system directory

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"
source "${SCRIPT_DIR}/lib/client.sh"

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

# Validar el perfil ANTES de cualquier escritura (option_overrides/dxvk_template son declarativos por perfil)
if ! python3 -c '
import json, sys
sys.exit(0 if sys.argv[2] in json.load(open(sys.argv[1], encoding="utf-8")).get("servers", {}) else 1)
' "${L2_CONFIG_DIR}/servers.json" "${SERVER_ID}"; then
    log_error "Perfil desconocido en config/servers.json: ${SERVER_ID}"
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
# Plantilla DXVK declarativa por perfil (servers.json: dxvk_template); la misma fuente la audita visual_guard.py
DXVK_TEMPLATE_NAME=$(python3 -c '
import json, sys
srv = json.load(open(sys.argv[1], encoding="utf-8")).get("servers", {}).get(sys.argv[2], {})
print(srv.get("dxvk_template", "dxvk.conf.template"))
' "${L2_CONFIG_DIR}/servers.json" "${SERVER_ID}")
if [[ "${DXVK_TEMPLATE_NAME}" == */* || ! -f "${L2_CONFIG_DIR}/${DXVK_TEMPLATE_NAME}" ]]; then
    log_error "dxvk_template inválido para ${SERVER_ID}: ${DXVK_TEMPLATE_NAME}"
    exit 1
fi
DXVK_TEMPLATE="${L2_CONFIG_DIR}/${DXVK_TEMPLATE_NAME}"
# Plantilla del Option.ini diario, declarada por perfil (servers.json: option_template)
OPT_TEMPLATE_NAME=$(python3 "${SCRIPT_DIR}/run_modes.py" get "${L2_CONFIG_DIR}/servers.json" "${SERVER_ID}" "" option_template)
OPT_TEMPLATE="${L2_CONFIG_DIR}/${OPT_TEMPLATE_NAME:-Option.optimized.ini.template}"
if [[ "${OPT_TEMPLATE_NAME}" == */* || ! -f "${OPT_TEMPLATE}" ]]; then
    log_error "option_template inválido para ${SERVER_ID}: ${OPT_TEMPLATE_NAME}"
    exit 1
fi

# 1. Inyectar dxvk.conf de forma atómica
cp -f "${DXVK_TEMPLATE}" "${CLIENT_SYSTEM_DIR}/dxvk.conf.tmp.$$"
mv -f "${CLIENT_SYSTEM_DIR}/dxvk.conf.tmp.$$" "${CLIENT_SYSTEM_DIR}/dxvk.conf"
log_success "dxvk.conf ($(basename "${DXVK_TEMPLATE}")) inyectado en ${CLIENT_SYSTEM_DIR}/dxvk.conf"

# 2. Option.ini del modo diario (el de --asedio vive en Option.asedio.ini y no se toca): nunca con el juego abierto,
#    porque el cliente lo reescribe al salir; --force lo reinicia desde la plantilla con copia fechada.
CLIENT_DIR="$(dirname "${CLIENT_SYSTEM_DIR}")"
if client_in_use "${CLIENT_DIR}"; then
    log_error "${SERVER_ID} está abierto: ciérralo antes de aplicar el tuning (el cliente reescribe Option.ini al salir)."
    exit 1
fi
slot_res=$(python3 "${SCRIPT_DIR}/run_modes.py" option "${CLIENT_SYSTEM_DIR}" diario --template "${OPT_TEMPLATE}")
if [[ "${slot_res}" != "unchanged" ]]; then
    log_info "Option.ini del modo diario activo (${slot_res}); el del modo asedio queda en Option.asedio.ini."
fi
if [[ "${FORCE_TUNING}" == "1" && -f "${CLIENT_SYSTEM_DIR}/Option.ini" ]]; then
    backup="${CLIENT_SYSTEM_DIR}/Option.ini.bak-$(date '+%Y%m%d-%H%M%S')"
    cp -p "${CLIENT_SYSTEM_DIR}/Option.ini" "${backup}"
    cp -f "${OPT_TEMPLATE}" "${CLIENT_SYSTEM_DIR}/Option.ini.tmp.$$"
    mv -f "${CLIENT_SYSTEM_DIR}/Option.ini.tmp.$$" "${CLIENT_SYSTEM_DIR}/Option.ini"
    log_success "Option.ini reiniciado desde $(basename "${OPT_TEMPLATE}") (copia: $(basename "${backup}"))."
elif [[ "${slot_res}" == "seeded" ]]; then
    log_success "Option.ini ($(basename "${OPT_TEMPLATE}")) inyectado."
else
    log_info "Option.ini existente: se conservan tus ajustes (usa --force para reiniciarlo desde la plantilla)."
fi

python3 "${SCRIPT_DIR}/patch_option_ini.py" "${CLIENT_SYSTEM_DIR}/Option.ini" \
    --servers-json "${L2_CONFIG_DIR}/servers.json" --server "${SERVER_ID}"
log_success "Crash-guards UE2.5 + option_overrides del perfil verificados en Option.ini."

# 2b. QoL declarado del perfil (qol_overlay: mapa de catacumbas), verificado por MD5
if ! python3 "${SCRIPT_DIR}/qol_overlay.py" apply "${SERVER_ID}"; then
    log_warn "QoL de ${SERVER_ID} incompleto: falta el pack en downloads/ (o un cliente con el archivo exacto)."
fi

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
    # Configs A/B (no tocan producción):
    #   worldsharp: dls -> l2ws        L2_VKBASALT_CONF=tools/vkbasalt/vkBasalt.worldsharp.conf
    #   ab: variantes en caliente con flechas (vkbasalt-ab-variants.patch)  L2_VKBASALT_CONF=tools/vkbasalt/vkBasalt.ab.conf
    for ab_name in worldsharp ab; do
        [[ -f "${L2_CONFIG_DIR}/vkBasalt.${ab_name}.conf.template" ]] || continue
        python3 -c '
import sys
src, dst, root = sys.argv[1:4]
with open(src, "r", encoding="utf-8") as f:
    text = f.read()
with open(dst, "w", encoding="utf-8") as f:
    f.write(text.replace("/mnt/disk4u/L2", root))
' "${L2_CONFIG_DIR}/vkBasalt.${ab_name}.conf.template" "${L2_TOOLS_DIR}/vkbasalt/vkBasalt.${ab_name}.conf" "${L2_PROJECT_ROOT}"
        log_success "Config A/B vkBasalt.${ab_name}.conf actualizada (L2_VKBASALT_CONF=${L2_TOOLS_DIR}/vkbasalt/vkBasalt.${ab_name}.conf)"
    done
    # LUT de color (tonemap+vibrance+curves horneados): sin el .cube vkBasalt pinta la pantalla en blanco
    if lut_status=$(python3 "${SCRIPT_DIR}/gen_color_lut.py" ensure --vkbasalt-conf "${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf" \
            --grade "${L2_CONFIG_DIR}/color_grade.json"); then
        log_success "LUT de color vkBasalt ${lut_status}"
    else
        log_error "No se pudo generar la LUT de color (config/color_grade.json); usa --no-vkbasalt hasta corregirlo."
        exit 1
    fi
fi
