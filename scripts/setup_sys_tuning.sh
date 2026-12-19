#!/usr/bin/env bash
# Reversible host sysctl tuning profile for Lineage 2 (BBR + FQ + no idle CWND reset + max_map_count).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

SYSCTL_FILE="/etc/sysctl.d/99-l2-gaming.conf"
MODE="dry-run"

for arg in "$@"; do
    case "${arg}" in
        --dry-run|--check|-n) MODE="dry-run" ;;
        --apply)              MODE="apply" ;;
        --revert)             MODE="revert" ;;
        --help|-h)
            echo "Uso: $0 [--dry-run | --apply | --revert]"
            echo "  --dry-run   Compara los valores sysctl actuales vs el perfil objetivo (por defecto)."
            echo "  --apply     Escribe ${SYSCTL_FILE} y recarga sysctl."
            echo "  --revert    Elimina ${SYSCTL_FILE} y recarga los valores por defecto del sistema."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg}"
            exit 1
            ;;
    esac
done

TARGET_LINES=(
    "net.core.default_qdisc = fq"
    "net.ipv4.tcp_congestion_control = bbr"
    "net.ipv4.tcp_slow_start_after_idle = 0"
    "net.ipv4.tcp_mtu_probing = 1"
    "net.ipv4.tcp_fastopen = 3"
    "vm.max_map_count = 1048576"
)
if [[ -e /proc/sys/kernel/split_lock_mitigate ]]; then
    TARGET_LINES+=("kernel.split_lock_mitigate = 0")
fi

show_diff() {
    echo -e "${C_CYAN}=== PERFIL SYSCTL L2 GAMING (${SYSCTL_FILE}) ===${C_RESET}\n"
    local line key target proc_path current
    for line in "${TARGET_LINES[@]}"; do
        key="${line%% = *}"
        target="${line#* = }"
        proc_path="/proc/sys/${key//./\/}"
        if [[ -r "${proc_path}" ]]; then
            current="$(cat "${proc_path}" 2>/dev/null || echo 'N/A')"
        else
            current="$(sysctl -n "${key}" 2>/dev/null || echo 'N/A')"
        fi
        if [[ "${current}" == "${target}" ]]; then
            printf "  [OK]     %s = %s\n" "${key}" "${current}"
        else
            printf "  [CAMBIO] %s = %s  (actual: %s)\n" "${key}" "${target}" "${current}"
        fi
    done
    echo ""
}

case "${MODE}" in
    dry-run)
        show_diff
        log_info "Modo DRY-RUN (ningún cambio aplicado). Ejecuta '$0 --apply' para persistir en ${SYSCTL_FILE}."
        exit 0
        ;;
    apply)
        show_diff
        log_info "Escribiendo ${SYSCTL_FILE}..."
        {
            echo "# Managed by L2 Linux Core (scripts/setup_sys_tuning.sh)"
            echo "# Revert with: ./scripts/setup_sys_tuning.sh --revert"
            for line in "${TARGET_LINES[@]}"; do
                echo "${line}"
            done
        } | sudo tee "${SYSCTL_FILE}" >/dev/null
        sudo sysctl -p "${SYSCTL_FILE}"
        log_success "Perfil sysctl aplicado y verificado:"
        show_diff
        ;;
    revert)
        if [[ -f "${SYSCTL_FILE}" ]]; then
            log_info "Eliminando ${SYSCTL_FILE}..."
            sudo rm -f "${SYSCTL_FILE}"
            sudo sysctl --system >/dev/null 2>&1 || true
            log_success "Perfil sysctl revertido."
        else
            log_info "No existe ${SYSCTL_FILE}; nada que revertir."
        fi
        show_diff
        ;;
esac
