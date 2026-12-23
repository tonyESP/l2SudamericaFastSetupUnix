#!/usr/bin/env bash
# Questions about one game client that several commands ask (run, apply_tuning).

# client_in_use CLIENT_DIR: true while an L2.exe of that client runs (Unix path or Wine's z:\ form).
client_in_use() {
    local dir="${1,,}" pid cmd win
    win="z:${dir//\//\\}"
    command -v pgrep >/dev/null 2>&1 || return 1
    for pid in $(pgrep -fi 'L2\.exe' 2>/dev/null); do
        cmd=$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null) || continue
        cmd="${cmd,,}"
        if [[ "${cmd}" == *"${dir}/system/l2.exe"* || "${cmd}" == *"${win}\\system\\l2.exe"* ]]; then
            return 0
        fi
    done
    return 1
}
