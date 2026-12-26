#!/usr/bin/env bash
# Capture permission for l2items (docs/architecture/specs/l2items.md §4): dumpcap with cap_net_raw for the
# "wireshark" group, once, with sudo. Only dumpcap gets the capability; Python and tcpdump never do.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

MODE="dry-run"
for arg in "$@"; do
    case "${arg}" in
        --dry-run|-n) MODE="dry-run" ;;
        --check)      MODE="check" ;;
        --apply)      MODE="apply" ;;
        --help|-h)
            echo "Uso: $0 [--dry-run | --check | --apply]"
            echo "  --dry-run   Muestra lo que haría (por defecto)."
            echo "  --check     Sale con 0 si dumpcap ya puede capturar como este usuario."
            echo "  --apply     Instala wireshark-common, da cap_net_raw a dumpcap (grupo wireshark) y te añade al grupo."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

user="$(id -un)"
if [[ ! "${user}" =~ ^[a-z_][a-z0-9_.-]*$ ]]; then
    log_error "Nombre de usuario inesperado: ${user}"
    exit 1
fi
dumpcap_bin="${L2_DUMPCAP-$(command -v dumpcap || true)}"  # L2_DUMPCAP: test seam (empty = not installed)
has_cap=0
if [[ -n "${dumpcap_bin}" ]] && command -v getcap >/dev/null 2>&1 \
        && getcap "${dumpcap_bin}" 2>/dev/null | grep -q "cap_net_raw"; then
    has_cap=1
fi
in_group=0
id -nG "${user}" 2>/dev/null | tr ' ' '\n' | grep -qx wireshark && in_group=1
active_group=0
id -nG 2>/dev/null | tr ' ' '\n' | grep -qx wireshark && active_group=1

report() {
    echo "dumpcap:             ${dumpcap_bin:-no instalado}"
    echo "cap_net_raw:         $([[ ${has_cap} == 1 ]] && echo sí || echo no)"
    echo "grupo wireshark:     $([[ ${in_group} == 1 ]] && echo sí || echo no)$([[ ${in_group} == 1 && ${active_group} == 0 ]] && echo ' (aún no activo en esta sesión: el servicio usa sg hasta el próximo inicio de sesión)')"
}

if [[ "${MODE}" == "check" ]]; then
    report
    # a member whose session predates the group still captures: the service switches with `sg`
    [[ ${has_cap} == 1 && ( ${active_group} == 1 || ( ${in_group} == 1 && -n "$(command -v sg)" ) ) ]]
    exit $?
fi

steps=()
preseed="echo 'wireshark-common wireshark-common/install-setuid boolean true' | sudo debconf-set-selections"
if [[ -z "${dumpcap_bin}" ]]; then
    if ! command -v apt-get >/dev/null 2>&1; then
        log_error "Sin apt-get: instala el paquete de dumpcap de tu distribución (wireshark-cli / wireshark-common)"
        log_error "y da cap_net_raw solo a dumpcap para el grupo wireshark. Luego: $0 --check"
        exit 1
    fi
    steps+=("${preseed}" "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y wireshark-common")
elif [[ ${has_cap} == 0 ]]; then
    steps+=("${preseed}" "sudo DEBIAN_FRONTEND=noninteractive dpkg-reconfigure wireshark-common")
fi
[[ ${in_group} == 0 ]] && steps+=("sudo usermod -aG wireshark ${user}")

report
if (( ${#steps[@]} == 0 )); then
    log_info "Nada que hacer: dumpcap ya tiene permiso."
    exit 0
fi
echo "Pasos:"
printf '  %s\n' "${steps[@]}"
if [[ "${MODE}" == "dry-run" ]]; then
    echo "(simulación: repite con --apply para ejecutarlos; pedirá sudo)"
    exit 0
fi
for step in "${steps[@]}"; do
    log_info "${step}"
    bash -c "${step}"
done
log_info "Hecho. Cierra sesión y vuelve a entrar (grupo wireshark); comprueba con: $0 --check"
