#!/usr/bin/env bash
# shellcheck disable=SC2034  # sets cmd_run's cli_* locals (bash dynamic scope)
# `l2_ctl.sh run` options. Sets the cli_* locals that cmd_run declares (bash dynamic scope).
run_parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --asedio)
                cli_mode="asedio"
                ;;
            --wined3d)
                cli_mode="wined3d"
                ;;
            --mode)
                if [[ $# -lt 2 ]]; then
                    log_error "--mode requiere un nombre (modes en config/servers.json)."
                    exit 1
                fi
                shift
                cli_mode="$1"
                ;;
            --mode=*)
                cli_mode="${1#--mode=}"
                ;;
            --ab)
                cli_ab=1
                ;;
            --no-vkbasalt)
                cli_no_vkbasalt=1
                ;;
            --mangohud)
                cli_mangohud=1
                ;;
            --reflex)
                cli_reflex=1
                ;;
            --msn)
                cli_msn=1
                ;;
            --no-items)
                cli_no_items=1
                ;;
            --lsfg)
                cli_lsfg=1
                ;;
            --lsfg-mult)
                if [[ $# -lt 2 ]]; then
                    log_error "--lsfg-mult requiere un valor entero (2..4)."
                    exit 1
                fi
                shift
                cli_lsfg=1
                cli_lsfg_mult="$1"
                ;;
            --lsfg-mult=*)
                cli_lsfg=1
                cli_lsfg_mult="${1#--lsfg-mult=}"
                ;;
            --lsfg-present)
                if [[ $# -lt 2 ]]; then
                    log_error "--lsfg-present requiere uno de: fifo, mailbox, immediate."
                    exit 1
                fi
                shift
                cli_lsfg=1
                cli_lsfg_present="$1"
                ;;
            --lsfg-present=*)
                cli_lsfg=1
                cli_lsfg_present="${1#--lsfg-present=}"
                ;;
            *)
                log_warn "Opción adicional ignorada para run: $1"
                ;;
        esac
        shift || true
    done
    if [[ -n "${cli_lsfg_mult}" && ! "${cli_lsfg_mult}" =~ ^[2-4]$ ]]; then
        log_error "Multiplicador --lsfg-mult inválido: '${cli_lsfg_mult}' (usa 2, 3 o 4)."
        exit 1
    fi
    if [[ -n "${cli_lsfg_present}" && ! "${cli_lsfg_present}" =~ ^(fifo|mailbox|immediate)$ ]]; then
        log_error "Modo --lsfg-present inválido: '${cli_lsfg_present}' (usa fifo, mailbox o immediate)."
        exit 1
    fi
}
