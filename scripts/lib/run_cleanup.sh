#!/usr/bin/env bash
# shellcheck disable=SC2154  # _L2_* globals are set by cmd_run
# Cleanup of a `l2_ctl.sh run` session (EXIT/INT/TERM traps): helpers, slot, relay, logs.

_break_runtime_hardlinks() {
    local sys_dir="${1:-}"
    [[ -d "${sys_dir}" ]] || return 0
    local fname fpath nlink tmp_f
    for fname in Option.ini WindowsInfo.ini L2CompiledShader.bin l2s_capas_test07.log chatfilter.ini user.ini; do
        fpath="${sys_dir}/${fname}"
        if [[ -f "${fpath}" ]]; then
            nlink=$(stat -c '%h' "${fpath}" 2>/dev/null || echo 1)
            if [[ "${nlink}" =~ ^[0-9]+$ ]] && (( nlink > 1 )); then
                tmp_f="${fpath}.unlnk.$$"
                if cp -p "${fpath}" "${tmp_f}" 2>/dev/null && mv -f "${tmp_f}" "${fpath}" 2>/dev/null; then
                    log_info "Aislado archivo runtime (hardlink roto): ${fname}"
                else
                    rm -f "${tmp_f}" 2>/dev/null || true
                fi
            fi
        fi
    done
}

cleanup_run() {
    if [[ "${_L2_CLEANUP_DONE:-0}" == "1" ]]; then
        return 0
    fi
    _L2_CLEANUP_DONE=1
    for _pid in "${_L2_MSN_BRIDGE_PID:-}" "${_L2_PREWARM_PID:-}" "${_L2_NETLOG_PID:-}"; do
        if [[ -n "${_pid}" ]] && kill -0 "${_pid}" 2>/dev/null; then
            kill "${_pid}" 2>/dev/null || true
            wait "${_pid}" 2>/dev/null || true
        fi
    done
    dualbox_release_slot "${_L2_SLOT_PID_FILE:-}"
    rm -f "${_L2_DUALBOX_DIR}"/*."$$".port  # a relay still starting when the launcher was stopped
    # The auth relay belongs to the Wine prefix: stopped only when no other launcher of the prefix is left.
    if [[ -n "${_L2_RELAY_PREFIX:-}" ]]; then
        if [[ "${_L2_IN_LAUNCH_LOCK:-0}" == "1" ]]; then
            dualbox_relay_release "${_L2_DUALBOX_DIR}" "${_L2_RELAY_PREFIX}"  # this shell already holds it
        else
            (
                if command -v flock >/dev/null 2>&1 && ! flock -w 5 8; then
                    log_warn "launch.lock sigue ocupado tras 5 s: se libera el relay sin él."
                fi
                dualbox_relay_release "${_L2_DUALBOX_DIR}" "${_L2_RELAY_PREFIX}"
            ) 8>"${_L2_DUALBOX_DIR}/launch.lock"
        fi
    fi
    if [[ -n "${_L2_AUTH_PROXY_PID:-}" ]] && kill -0 "${_L2_AUTH_PROXY_PID}" 2>/dev/null \
            && ! dualbox_relay_port "${_L2_DUALBOX_DIR}" "${_L2_RELAY_PREFIX:-}" >/dev/null; then
        kill "${_L2_AUTH_PROXY_PID}" 2>/dev/null || true  # started by us and not recorded as a shared relay
    fi
    if [[ -n "${_L2_NETLOG_FILE:-}" && -f "${_L2_NETLOG_FILE}" ]]; then
        (
            if command -v flock >/dev/null 2>&1; then
                flock -w 2 9 || { _record_session; exit 0; }
            fi
            _record_session  # before the trim, under the lock the sampler writes with
            tail -n 200 "${_L2_NETLOG_FILE}" > "${_L2_NETLOG_FILE}.tmp" 2>/dev/null && mv -f "${_L2_NETLOG_FILE}.tmp" "${_L2_NETLOG_FILE}" || true
        ) 9>"${_L2_NETLOG_FILE}.lock"
    else
        _record_session
    fi
}

# _record_session: the finished session (its run log + its network samples) into data/l2_stats.db
# (scripts/l2_stats.py, docs/L2_TELEMETRY_STATS_SPEC.md phase 1). Never fails the cleanup; opt-out L2_STATS=0.
_record_session() {
    [[ "${L2_STATS:-1}" == "1" && -n "${_L2_RUN_LOG:-}" && -f "${_L2_RUN_LOG}" ]] || return 0
    local out=""
    if out="$(timeout 30 env -u LD_PRELOAD python3 "${SCRIPT_DIR}/l2_stats.py" ingest --run-log "${_L2_RUN_LOG}" \
            --netlog "${_L2_NETLOG_FILE:-/dev/null}" 2>&1)"; then
        if [[ "${out}" == "ingested" ]]; then
            log_info "Sesión registrada en data/l2_stats.db (resumen: ./scripts/l2_ctl.sh stats)."
        fi
    else
        log_warn "No se pudo registrar la sesión en data/l2_stats.db: ${out##*$'\n'}"
    fi
}
