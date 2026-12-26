#!/usr/bin/env bash
# l2items side of `l2_ctl.sh run` and `l2_ctl.sh items` (docs/architecture/specs/l2items.md): passive capture of the
# player's own inventory and warehouse + local web. Called from cmd_run before Wine starts.

# run_start_items NO_ITEMS: start the session service unless disabled (--no-items or L2_ITEMS=0). It keeps one
# instance per user by itself (flock) and ends by itself after the last L2.exe, so dual-box clients share it and no
# cleanup has to stop it. Own session (setsid): Ctrl+C on this launcher, or its exit, does not reach it.
run_start_items() {
    local no_items="$1"
    if [[ "${no_items}" == "1" || "${L2_ITEMS:-1}" == "0" ]]; then
        return 0
    fi
    local port="${L2_ITEMS_PORT:-7781}"
    local log_dir="${L2_PROJECT_ROOT}/logs"
    mkdir -p "${log_dir}"
    if [[ ! -f "${L2_PROJECT_ROOT}/data/l2items/catalog.json" ]]; then
        log_warn "Objetos y recetas: falta el catálogo; ejecútalo una vez: ./scripts/l2_ctl.sh items catalog"
    fi
    local -a detach=()
    command -v setsid >/dev/null 2>&1 && detach=(setsid)
    PYTHONPATH="${SCRIPT_DIR}" "${detach[@]}" env -u LD_PRELOAD python3 -m l2items service --port "${port}" \
        </dev/null >>"${log_dir}/l2items.log" 2>&1 9>&- &
    log_info "Objetos y recetas: http://127.0.0.1:${port}/ (./scripts/l2_ctl.sh items)"
}

# items_cli ARGS...: the l2items CLI, without the network shim.
items_cli() {
    PYTHONPATH="${SCRIPT_DIR}" env -u LD_PRELOAD python3 -m l2items "$@"
}

# cmd_items [COMMAND] [ARGS...]: `l2_ctl.sh items`; with no command it opens the web.
cmd_items() {
    local sub="${1:-open}"
    [[ $# -gt 0 ]] && shift
    case "${sub}" in
        setup) "${SCRIPT_DIR}/setup_items_capture.sh" "$@" ;;
        *)     items_cli "${sub}" "$@" ;;
    esac
}
