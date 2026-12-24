#!/usr/bin/env bash
# shellcheck disable=SC2154  # reads cmd_run's locals (bash dynamic scope)
# Network side of `l2_ctl.sh run`: login relay + shim, opt-in MSN bridge, `ss` sampler. Called from cmd_run
# (bash dynamic scope: they read its locals such as proxy_host, _dualbox_dir, _prefix_name, runner_bin).

# run_shim_files: the network shim build(s) to preload, one per line (the $LIB pair when both exist); rc 1 if none
run_shim_files() {
    local so="${L2_PROJECT_ROOT}/tools/shims/l2_auth_redir.so"
    local s32="${L2_PROJECT_ROOT}/tools/shims/lib/i386-linux-gnu/l2_auth_redir.so"
    local s64="${L2_PROJECT_ROOT}/tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so"
    if [[ -f "${s32}" && -f "${s64}" ]]; then
        printf '%s\n' "${s32}" "${s64}"
    elif [[ -f "${so}" ]]; then
        printf '%s\n' "${so}"
    else
        return 1
    fi
}

# run_shim_preload: put the shim first in LD_PRELOAD (once: relay and MSN bridge both need it)
run_shim_preload() {
    [[ "${LD_PRELOAD:-}" == *"l2_auth_redir.so"* ]] && return 0
    local -a files
    mapfile -t files < <(run_shim_files)
    if (( ${#files[@]} == 2 )); then
        export LD_PRELOAD="${L2_PROJECT_ROOT}/tools/shims/\$LIB/l2_auth_redir.so${LD_PRELOAD:+:${LD_PRELOAD}}"
    else
        export LD_PRELOAD="${files[0]}${LD_PRELOAD:+:${LD_PRELOAD}}"
    fi
}

run_start_auth_relay() {
    if [[ -n "${proxy_host}" ]]; then
        if ! run_shim_files >/dev/null; then
            log_error "Falta shim de red: ${L2_PROJECT_ROOT}/tools/shims/l2_auth_redir.so"
            exit 1
        fi
        _L2_RELAY_PREFIX="${_prefix_name}"
        local listen_port
        if listen_port=$(dualbox_relay_port "${_dualbox_dir}" "${_prefix_name}"); then
            log_info "Auth relay compartido con la otra instancia del prefijo ${_prefix_name} (puerto ${listen_port})."
        else
            # The relay binds its own port (from 21060 on, or exactly L2_AUTH_PROXY_PORT) and reports it once
            # listening: choosing it here first raced anything taking the port in between.
            local _port_file="${_dualbox_dir}/relay_${_prefix_name}.$$.port" _port_tries=64 _wrc=0
            [[ -n "${L2_AUTH_PROXY_PORT:-}" ]] && _port_tries=1
            rm -f "${_port_file}"
            # 9>&-: a helper must not inherit launch.lock, or the lock stays taken for as long as it lives
            # not l2py: `func &` makes $! a subshell that kill would leave the relay orphaned behind
            env -u LD_PRELOAD python3 "${SCRIPT_DIR}/l2_auth_proxy.py" \
                --listen-port "${L2_AUTH_PROXY_PORT:-21060}" \
                --port-tries "${_port_tries}" \
                --port-file "${_port_file}" \
                --target-host "${proxy_host}" \
                --target-port "${proxy_port}" 9>&- &
            _L2_AUTH_PROXY_PID=$!
            wait_port_file "${_port_file}" "${_L2_AUTH_PROXY_PID}" 10 || _wrc=$?
            listen_port="${WAIT_PORTS}"
            if (( _wrc == 1 )); then
                log_error "l2_auth_proxy.py terminó sin escuchar (puerto ${L2_AUTH_PROXY_PORT:-21060}+ ocupado o error)."
                exit 1
            elif (( _wrc != 0 )); then
                rm -f "${_port_file}"
                log_error "l2_auth_proxy.py no escucha tras 10 s; se aborta (el cliente no podría entrar)."
                exit 1
            fi
            dualbox_relay_claim "${_dualbox_dir}" "${_prefix_name}" "${_L2_AUTH_PROXY_PID}" "${listen_port}"
        fi
        export L2_AUTH_PROXY_PORT="${listen_port}"
        export L2_AUTH_TARGET_PORT="${proxy_port}"
        run_shim_preload
        log_info "Auth relay activo en 127.0.0.1:${listen_port} -> ${proxy_host}:${proxy_port}"
    fi
}

run_start_msn_bridge() {
    local use_msn=0
    if [[ "${cli_msn}" == "1" || "${L2_MSN_BRIDGE:-0}" == "1" ]]; then
        use_msn=1
    fi
    if [[ "${use_msn}" == "1" && "${has_active_l2}" != "0" ]]; then
        # Dual-box: Wine 11.22's wineserver performs connect() and keeps the env of
        # the FIRST instance, so a 2nd bridge/port would never be used and the 1st
        # instance's cleanup would kill the bridge this client depends on.
        log_warn "--msn ignorado: ya hay otra instancia L2 activa (wineserver compartido). Lanza --msn solo en la primera instancia."
        use_msn=0
        export L2_MSN_BRIDGE=0
    fi
    if [[ "${use_msn}" == "1" ]]; then
        local -a msn_shim_files
        if ! mapfile -t msn_shim_files < <(run_shim_files) || (( ${#msn_shim_files[@]} == 0 )); then
            log_error "Falta shim de red para --msn: ${L2_PROJECT_ROOT}/tools/shims/l2_auth_redir.so"
            exit 1
        fi
        # Fail closed on a stale shim (built before the MSN/Passport hooks): it would
        # let nwindow.dll reach the real messenger/passport hosts.
        local msn_shim_abi="L2_SHIM_ABI=2"
        local msn_shim_f
        for msn_shim_f in "${msn_shim_files[@]}"; do
            if ! grep -aq "${msn_shim_abi}" "${msn_shim_f}" 2>/dev/null; then
                log_error "Shim desactualizado para --msn (falta ${msn_shim_abi}): ${msn_shim_f}"
                log_error "Recompila con ./quick_setup.sh --non-interactive. --msn abortado para no exponer Passport/MSN."
                exit 1
            fi
        done
        local msn_ca_info msn_ca_cert msn_ca_key msn_ca_reg msn_ca_sha1
        if ! msn_ca_info=$(l2py "${SCRIPT_DIR}/l2_msn_bridge.py" --prepare-ca-dir "${prefix_path}/l2_msn_ca"); then
            log_error "No se pudo generar la CA local MSNP8 (¿falta openssl?). --msn abortado."
            exit 1
        fi
        {
            read -r msn_ca_cert
            read -r msn_ca_key
            read -r msn_ca_reg
            read -r msn_ca_sha1
        } <<< "${msn_ca_info}"
        local msn_log="${L2_LOGS_DIR}/msn_bridge_${s_id}.log"
        # The bridge binds its own ports (from 18630 / 18643 on, or exactly L2_MSN_PORT / L2_MSN_PASSPORT_PORT)
        # and reports them once listening; they are exported below, before any Wine command.
        local msn_port_file="${_dualbox_dir}/msn_${s_id}.$$.port" msn_port_tries=64 msn_ports msn_port msn_passport_port _mrc=0
        [[ -n "${L2_MSN_PORT:-}" || -n "${L2_MSN_PASSPORT_PORT:-}" ]] && msn_port_tries=1
        rm -f "${msn_port_file}"
        env -u LD_PRELOAD python3 "${SCRIPT_DIR}/l2_msn_bridge.py" \
            --listen-host 127.0.0.1 \
            --listen-port "${L2_MSN_PORT:-18630}" \
            --passport-port "${L2_MSN_PASSPORT_PORT:-18643}" \
            --port-tries "${msn_port_tries}" \
            --port-file "${msn_port_file}" \
            --tls-cert "${msn_ca_cert}" \
            --tls-key "${msn_ca_key}" \
            --project-root "${L2_PROJECT_ROOT}" \
            --log-file "${msn_log}" 9>&- &
        _L2_MSN_BRIDGE_PID=$!
        wait_port_file "${msn_port_file}" "${_L2_MSN_BRIDGE_PID}" 10 || _mrc=$?
        msn_ports="${WAIT_PORTS}"
        if (( _mrc != 0 )); then
            rm -f "${msn_port_file}"
            log_error "l2_msn_bridge.py no escucha (puertos ${L2_MSN_PORT:-18630}/${L2_MSN_PASSPORT_PORT:-18643}+ ocupados o error). --msn abortado."
            exit 1
        fi
        read -r msn_port msn_passport_port <<< "${msn_ports}"
        # Export MSN env + LD_PRELOAD BEFORE any Wine command (including `reg import`),
        # because Wine 11.22's wineserver itself executes connect() for async Winsock sockets.
        export L2_MSN_BRIDGE=1
        export L2_MSN_PORT="${msn_port}"
        export L2_MSN_TARGET_PORT=1863
        export L2_MSN_PASSPORT_PORT="${msn_passport_port}"
        run_shim_preload
        local msn_ws="${runner_bin%/*}/wineserver"
        if [[ "${has_active_l2}" == "0" && -x "${msn_ws}" && -f "${prefix_path}/system.reg" ]]; then
            WINEPREFIX="${prefix_path}" "${msn_ws}" -k >/dev/null 2>&1 || true
            # Wait for the old wineserver to exit: a `reg import` racing a dying
            # server is silently lost (MSN then hangs on "Signing in...").
            WINEPREFIX="${prefix_path}" "${msn_ws}" -w >/dev/null 2>&1 || true
        fi
        if ! grep -qi "${msn_ca_sha1}" "${prefix_path}/system.reg" 2>/dev/null; then
            log_info "Registrando CA local MSNP8 Passport solo en prefijo aislado (${prefix_path})..."
            WINEPREFIX="${prefix_path}" WINEDEBUG=-all "${runner_bin}" reg import "${msn_ca_reg}" >/dev/null 2>&1 || true
            local msn_ca_key_path="HKLM\\Software\\Microsoft\\SystemCertificates\\Root\\Certificates\\${msn_ca_sha1}"
            if ! WINEPREFIX="${prefix_path}" WINEDEBUG=-all "${runner_bin}" reg query "${msn_ca_key_path}" >/dev/null 2>&1; then
                log_warn "La CA MSNP8 no quedo registrada; reintentando reg import..."
                WINEPREFIX="${prefix_path}" WINEDEBUG=-all "${runner_bin}" reg import "${msn_ca_reg}" >/dev/null 2>&1 || true
                if ! WINEPREFIX="${prefix_path}" WINEDEBUG=-all "${runner_bin}" reg query "${msn_ca_key_path}" >/dev/null 2>&1; then
                    log_error "CA MSNP8 ausente en ${prefix_path}: MSN se quedara en 'Signing in'. Importa a mano: WINEPREFIX=${prefix_path} wine reg import ${msn_ca_reg}"
                fi
            fi
        fi
        log_info "MSNP8 Bridge activo en 127.0.0.1:${msn_port} + Passport TLS 127.0.0.1:${msn_passport_port} (opt-in --msn, log: logs/msn_bridge_${s_id}.log)"
    else
        unset L2_MSN_BRIDGE L2_MSN_PORT L2_MSN_TARGET_PORT L2_MSN_PASSPORT_PORT
    fi
}

run_start_net_sampler() {
    if command -v ss >/dev/null 2>&1; then
        (
            _sleep_pid=""
            trap '[[ -n "${_sleep_pid}" ]] && kill "${_sleep_pid}" 2>/dev/null || true; exit 0' TERM INT
            while true; do
                sleep 30 &
                _sleep_pid=$!
                wait "${_sleep_pid}" 2>/dev/null || exit 0
                _sleep_pid=""
                snap=$(ss -tin state established '( dport = :7777 )' 2>/dev/null | grep -Ev '^(State|Recv-Q)' || true)
                if [[ -n "${snap}" ]]; then
                    (
                        if command -v flock >/dev/null 2>&1; then
                            flock -w 2 9 || exit 0
                        fi
                        {
                            printf '[%s] [%s]\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${_L2_RUN_SERVER_ID}"
                            printf '%s\n' "${snap}"
                        } >> "${_L2_NETLOG_FILE}"
                    ) 9>"${_L2_NETLOG_FILE}.lock"
                fi
            done
        ) &
        _L2_NETLOG_PID=$!
    fi
}
