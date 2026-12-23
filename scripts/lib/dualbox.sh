#!/usr/bin/env bash
# Dual-box bookkeeping shared by `l2_ctl.sh run` and `l2_ctl.sh stop`.
#
# Every running launcher owns one slot file in L2_DUALBOX_DIR: "slot_<N>.pid" holding "PID PROFILE OPTION_SLOT".
# The profile lets `stop <id>` touch only that client's launchers; the option slot lets a second launcher of the
# same client refuse a mode whose Option.ini would be swapped under the first one. launch.lock serialises the
# launch phase and is never deleted (a new inode would let two launchers run that phase at once).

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

# dualbox_read_slot FILE: prints "PID PROFILE OPTION_SLOT" (older files hold only the PID).
dualbox_read_slot() {
    local pid="" profile="" slot=""
    read -r pid profile slot < "${1}" 2>/dev/null || true
    printf '%s %s %s\n' "${pid}" "${profile}" "${slot}"
}

# dualbox_write_slot FILE PROFILE OPTION_SLOT: claims FILE for the current shell.
dualbox_write_slot() {
    printf '%s %s %s\n' "$$" "${2}" "${3}" > "${1}"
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
        read -r pid p s < <(dualbox_read_slot "${f}")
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
