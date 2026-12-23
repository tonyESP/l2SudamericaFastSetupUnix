#!/usr/bin/env bash
# Dual-box bookkeeping shared by `l2_ctl.sh run` and `l2_ctl.sh stop`.
#
# Every running launcher owns one slot file in L2_DUALBOX_DIR, the lowest free "slot_<N>.pid", holding
# "PID PROFILE OPTION_SLOT PREFIX" (PREFIX = basename of its Wine prefix).
# The profile lets `stop <id>` touch only that client's launchers; the option slot lets a second launcher of the
# same client refuse a mode whose Option.ini would be swapped under the first one. launch.lock serialises the
# launch phase and is never deleted (a new inode would let two launchers run that phase at once).
#
# Clients sharing a Wine prefix share one wineserver, and Wine 11.22's wineserver performs connect() for async
# sockets with the environment of the first client: a second client's own auth relay would never be used. So the
# relay belongs to the prefix ("relay_<PREFIX>.pid" = "PID PORT"): the first launcher starts it, the others reuse
# it, and the last one to leave stops it.

dualbox_dir() {
    printf '%s\n' "${L2_DUALBOX_DIR:-/tmp/l2_dualbox_${UID}}"
}

# dualbox_launcher_alive PID: true only for a live l2_ctl.sh process (a stale file's PID may have been reused).
dualbox_launcher_alive() {
    local pid="${1:-}" cmd
    [[ "${pid}" =~ ^[0-9]+$ ]] || return 1
    kill -0 "${pid}" 2>/dev/null || return 1
    cmd=$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null) || return 1
    [[ "${cmd}" == *l2_ctl.sh* ]]
}

# dualbox_read_slot FILE: prints "PID PROFILE OPTION_SLOT PREFIX" (older files hold only the PID).
dualbox_read_slot() {
    local pid="" profile="" slot="" prefix=""
    read -r pid profile slot prefix < "${1}" 2>/dev/null || true
    printf '%s %s %s %s\n' "${pid}" "${profile}" "${slot}" "${prefix}"
}

# dualbox_free_slot DIR: prints the lowest N whose slot_<N>.pid has no live launcher. Call it holding launch.lock.
dualbox_free_slot() {
    local dir="$1" n=1 pid _rest
    while [[ -f "${dir}/slot_${n}.pid" ]]; do
        read -r pid _rest < <(dualbox_read_slot "${dir}/slot_${n}.pid")
        dualbox_launcher_alive "${pid}" || break
        n=$((n + 1))
    done
    printf '%s\n' "${n}"
}

# dualbox_others_alive DIR: true while a live launcher other than this shell holds a slot.
dualbox_others_alive() {
    local f pid _rest
    for f in "$1"/slot_*.pid; do
        [[ -f "${f}" ]] || continue
        read -r pid _rest < <(dualbox_read_slot "${f}")
        [[ "${pid}" == "$$" ]] && continue
        dualbox_launcher_alive "${pid}" && return 0
    done
    return 1
}

# dualbox_write_slot FILE PROFILE OPTION_SLOT PREFIX: claims FILE for the current shell.
dualbox_write_slot() {
    printf '%s %s %s %s\n' "$$" "${2}" "${3}" "${4:-}" > "${1}"
}

# dualbox_release_slot FILE: removes FILE only if it still belongs to the current shell.
dualbox_release_slot() {
    local file="${1:-}" pid _rest
    [[ -n "${file}" && -f "${file}" ]] || return 0
    read -r pid _rest < "${file}" 2>/dev/null || return 0
    [[ "${pid}" == "$$" ]] && rm -f "${file}"
    return 0
}

# dualbox_mode_conflict DIR PROFILE OPTION_SLOT: prints the option slot of a live launcher of PROFILE that uses
# another one, and succeeds; fails when there is none.
dualbox_mode_conflict() {
    local dir="$1" profile="$2" slot="$3" f pid p s
    for f in "${dir}"/slot_*.pid; do
        [[ -f "${f}" ]] || continue
        read -r pid p s _ < <(dualbox_read_slot "${f}")
        [[ "${pid}" == "$$" ]] && continue
        if [[ "${p}" == "${profile}" && -n "${s}" && "${s}" != "${slot}" ]] && dualbox_launcher_alive "${pid}"; then
            printf '%s\n' "${s}"
            return 0
        fi
    done
    return 1
}

# dualbox_wait_gone PID SECONDS: waits for PID to exit; fails if it is still alive afterwards.
dualbox_wait_gone() {
    local pid="$1" ticks=$(( ${2} * 10 ))
    while (( ticks > 0 )); do
        kill -0 "${pid}" 2>/dev/null || return 0
        sleep 0.1
        ticks=$((ticks - 1))
    done
    ! kill -0 "${pid}" 2>/dev/null
}

# dualbox_prefix_shared DIR PREFIX: true while another live launcher uses the Wine prefix PREFIX.
dualbox_prefix_shared() {
    local dir="$1" prefix="$2" f pid pre
    for f in "${dir}"/slot_*.pid; do
        [[ -f "${f}" ]] || continue
        read -r pid _ _ pre < <(dualbox_read_slot "${f}")
        [[ "${pid}" == "$$" ]] && continue
        if [[ "${pre}" == "${prefix}" ]] && dualbox_launcher_alive "${pid}"; then
            return 0
        fi
    done
    return 1
}

# dualbox_relay_port DIR PREFIX: prints the port of the prefix's live auth relay, and succeeds; fails if none.
dualbox_relay_port() {
    local file="$1/relay_$2.pid" pid port cmd
    [[ -f "${file}" ]] || return 1
    read -r pid port < "${file}" 2>/dev/null || return 1
    [[ "${pid}" =~ ^[0-9]+$ && "${port}" =~ ^[0-9]+$ ]] || return 1
    kill -0 "${pid}" 2>/dev/null || return 1
    cmd=$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null) || return 1
    [[ "${cmd}" == *l2_auth_proxy.py* ]] || return 1
    printf '%s\n' "${port}"
}

# dualbox_relay_claim DIR PREFIX PID PORT: records the prefix's relay.
dualbox_relay_claim() {
    printf '%s %s\n' "$3" "$4" > "$1/relay_$2.pid"
}

# dualbox_relay_release DIR PREFIX: stops the prefix's relay unless another live launcher still uses the prefix.
# Call it holding launch.lock, so a launcher starting meanwhile cannot pick up a relay that is being stopped.
dualbox_relay_release() {
    local dir="$1" prefix="$2" file pid _port
    file="${dir}/relay_${prefix}.pid"
    [[ -f "${file}" ]] || return 0
    dualbox_prefix_shared "${dir}" "${prefix}" && return 0
    read -r pid _port < "${file}" 2>/dev/null || true
    if [[ "${pid}" =~ ^[0-9]+$ ]] && dualbox_relay_port "${dir}" "${prefix}" >/dev/null; then
        kill "${pid}" 2>/dev/null || true
    fi
    rm -f "${file}"
}
