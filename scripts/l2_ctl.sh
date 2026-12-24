#!/usr/bin/env bash
# Main Orchestration CLI for Lineage 2 Linux Engineering Project

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"
source "${SCRIPT_DIR}/lib/lsfg_common.sh"
source "${SCRIPT_DIR}/lib/dualbox.sh"
source "${SCRIPT_DIR}/lib/client.sh"
# shellcheck source=lib/wine_sync.sh
source "${SCRIPT_DIR}/lib/wine_sync.sh"

# l2py ARGS...: our Python helpers, never under the network shim. LD_PRELOAD is exported for wine half-way
# through cmd_run: a helper run after that would load the shim, and a shim that cannot be preloaded makes ld.so
# write to stderr, which corrupted values captured with 2>&1.
l2py() {
    env -u LD_PRELOAD python3 "$@"
}

# resolve_wine_bin RUNNER_NAME: the wine binary of a profile's runner (falls back to runners/current, then PATH).
resolve_wine_bin() {
    local runner_name="${1:-}"
    if [[ -n "${runner_name}" && -x "${L2_RUNNERS_DIR}/${runner_name}/bin/wine" ]]; then
        printf '%s\n' "${L2_RUNNERS_DIR}/${runner_name}/bin/wine"
    elif [[ -x "${L2_RUNNERS_DIR}/current/bin/wine" ]]; then
        printf '%s\n' "${L2_RUNNERS_DIR}/current/bin/wine"
    else
        command -v wine
    fi
}

# prefix_wineserver PREFIX_DIR RUNNER_NAME: the wineserver that serves PREFIX_DIR. A "-wow64" prefix is always run
# by the pure WoW64 runner (--lsfg); any other by its profile's runner. A wineserver of another Wine version
# cannot talk to it (`-k` fails with a protocol mismatch).
prefix_wineserver() {
    local wine_bin
    if [[ "$1" == *-wow64 ]]; then
        wine_bin="${L2_RUNNERS_DIR}/wine-11.22-staging-amd64-wow64/bin/wine"
    else
        wine_bin=$(resolve_wine_bin "${2:-}") || return 1
    fi
    [[ -x "${wine_bin%/*}/wineserver" ]] || return 1
    printf '%s\n' "${wine_bin%/*}/wineserver"
}

# wait_port_file FILE PID SECONDS: sets WAIT_PORTS to the ports a relay wrote to FILE once listening
# (listen_port.py) and removes FILE. Fails with 1 if PID exits first, 2 if SECONDS pass without the file.
# Runs in the caller's shell, never in $(...): bash defers a trapped signal until a command substitution ends.
wait_port_file() {
    local file="$1" pid="$2" ticks=$(( $3 * 20 ))
    WAIT_PORTS=""
    while (( ticks > 0 )); do
        if [[ -s "${file}" ]]; then
            WAIT_PORTS=$(<"${file}")
            rm -f "${file}"
            return 0
        fi
        kill -0 "${pid}" 2>/dev/null || return 1
        sleep 0.05
        ticks=$((ticks - 1))
    done
    return 2
}

cmd_list() {
    echo -e "${C_CYAN}=== SERVIDORES CONFIGURADOS EN EL BANCO DE PRUEBAS ===${C_RESET}\n"
    python3 -c '
import json, os, sys

config_path, project_root = sys.argv[1:3]
with open(config_path, "r", encoding="utf-8") as f:
    data = json.load(f)

h_id, h_chronicle, h_rates, h_client, h_prefix = "ID", "CRONICA", "RATES", "CLIENTE", "PREFIJO"
print(f"{h_id:<24} {h_chronicle:<14} {h_rates:<10} {h_client:<10} {h_prefix:<10}")
print("-" * 74)

for s_id, s in data["servers"].items():
    prefix_path = os.path.join(project_root, s["prefix_dir"])
    exe_rel = s.get("executable", "system/L2.exe")
    exe_path = os.path.join(project_root, s["client_dir"], exe_rel)
    exe_alt = os.path.join(project_root, s["client_dir"], "system", "l2.exe")

    client_status = "✅ OK" if (os.path.isfile(exe_path) or os.path.isfile(exe_alt)) else "❌ Falta"
    prefix_status = "✅ Listo" if os.path.isdir(prefix_path) and os.path.isfile(os.path.join(prefix_path, "system.reg")) else "❌ No inic."
    rates = s["rates"].get("exp", "N/A")
    chronicle = s.get("chronicle", "N/A")

    print(f"{s_id:<24} {chronicle:<14} {rates:<10} {client_status:<10} {prefix_status:<10}")
' "${L2_CONFIG_DIR}/servers.json" "${L2_PROJECT_ROOT}"
    echo ""
}

cmd_doctor() {
    echo -e "${C_CYAN}=== DIAGNÓSTICO DE INGENIERÍA DEL SISTEMA ===${C_RESET}\n"
    
    # OS & Kernel
    echo -n "Sistema Operativo: "
    grep PRETTY_NAME /etc/os-release | cut -d= -f2 | tr -d '"'
    echo -n "Kernel: "
    uname -r

    # GPU (NVIDIA / AMD / Intel / SteamOS)
    echo -n "GPU: "
    local os_id_str=""
    if [[ -f /etc/os-release ]]; then
        os_id_str=$(grep -E '^(ID|ID_LIKE|PRETTY_NAME)=' /etc/os-release | tr '[:upper:]' '[:lower:]' || true)
    fi
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi --query-gpu=name,driver_version --format=csv,noheader >/dev/null 2>&1; then
        nvidia-smi --query-gpu=name,driver_version --format=csv,noheader | head -n 1
    elif command -v vulkaninfo >/dev/null 2>&1; then
        local gpu_name
        gpu_name=$(vulkaninfo --summary 2>/dev/null | grep -m1 "deviceName" | sed 's/.*deviceName[[:space:]]*=[[:space:]]*//' || true)
        if [[ -n "${gpu_name}" ]]; then
            echo -e "${C_GREEN}${gpu_name}${C_RESET}"
        else
            echo -e "${C_YELLOW}No detectada vía Vulkan${C_RESET}"
        fi
    elif command -v lspci >/dev/null 2>&1; then
        local pci_gpu
        pci_gpu=$(lspci 2>/dev/null | grep -iE 'vga|3d controller' | head -n 1 | sed 's/^[^:]*:[^:]*: //' || true)
        echo "${pci_gpu:-No detectada}"
    else
        echo -e "${C_YELLOW}No detectada${C_RESET}"
    fi
    if [[ "${os_id_str}" == *steamos* || "${os_id_str}" == *steamdeck* ]]; then
        echo -e "  ${C_CYAN}[SteamOS / Steam Deck detectado]${C_RESET} Usa '--deck' en quick_setup.sh y distrobox si deseas compilar shims/vkBasalt."
    fi

    # Vulkan
    echo -n "Soporte Vulkan: "
    if command -v vulkaninfo >/dev/null 2>&1; then
        local vk_ver
        vk_ver=$(vulkaninfo --summary 2>/dev/null | grep -m1 "Vulkan Instance Version" | awk '{print $NF}' || true)
        # DXVK 3.2.1 necesita Vulkan 1.3; no se inventa la versión si vulkaninfo no la da
        if [[ -z "${vk_ver}" ]]; then
            echo -e "${C_YELLOW}vulkaninfo no informa versión (¿sin driver Vulkan o sin GPU accesible?)${C_RESET}"
        elif [[ "${vk_ver}" =~ ^1\.([3-9]|[1-9][0-9])(\.|$) ]]; then
            echo -e "${C_GREEN}Disponible (Vulkan ${vk_ver})${C_RESET}"
        else
            echo -e "${C_RED}Vulkan ${vk_ver}: DXVK 3.2.1 exige 1.3 o superior (usa --wined3d o actualiza el driver)${C_RESET}"
        fi
    else
        echo -e "${C_YELLOW}vulkaninfo no encontrado${C_RESET}"
    fi

    # DXVK 32-bit
    echo -n "DXVK 32-bit: "
    if [[ -f "${L2_TOOLS_DIR}/dxvk_32/d3d9.dll" ]]; then
        local dxvk_ver
        dxvk_ver=$(strings "${L2_TOOLS_DIR}/dxvk_32/d3d9.dll" 2>/dev/null | grep -E '^v?[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true)
        if [[ -n "${dxvk_ver}" ]]; then
            echo -e "${C_GREEN}v${dxvk_ver#v}${C_RESET}"
        else
            echo -e "${C_GREEN}Instalado${C_RESET}"
        fi
    else
        echo -e "${C_YELLOW}No instalado (ejecuta ./scripts/setup_dxvk.sh)${C_RESET}"
    fi

    # NTSYNC
    echo -n "NTSYNC (/dev/ntsync): "
    if [[ -r /dev/ntsync && -w /dev/ntsync ]]; then
        echo -e "${C_GREEN}Activo (sincronización NT nativa en kernel)${C_RESET}"
    else
        echo -e "${C_YELLOW}No disponible (ejecuta ./scripts/enable_ntsync_hwe.sh)${C_RESET}"
    fi

    # sched_ext (eBPF CPU Scheduler)
    echo -n "sched_ext (CPU Scheduler): "
    if [[ -r /sys/kernel/sched_ext/state ]]; then
        local scx_state scx_ops=""
        scx_state=$(cat /sys/kernel/sched_ext/state 2>/dev/null || echo "unknown")
        [[ -r /sys/kernel/sched_ext/root/ops ]] && scx_ops=$(cat /sys/kernel/sched_ext/root/ops 2>/dev/null || true)
        if [[ "${scx_state}" == "enabled" ]]; then
            echo -e "${C_GREEN}Activo (${scx_ops:-enabled})${C_RESET}"
        else
            echo -e "${C_YELLOW}Disponible pero inactivo (EEVDF; usa ./scripts/setup_scx.sh)${C_RESET}"
        fi
    else
        echo -e "${C_YELLOW}No soportado por este kernel${C_RESET}"
    fi

    # Tuning TCP / Sysctl
    echo -n "Tuning TCP/Sysctl: "
    local tcp_cc tcp_idle vm_maps slm_val="" slm_note=""
    if [[ -r /proc/sys/net/ipv4/tcp_congestion_control ]]; then
        tcp_cc=$(cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null || echo "?")
    else
        tcp_cc=$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null || echo "?")
    fi
    if [[ -r /proc/sys/net/ipv4/tcp_slow_start_after_idle ]]; then
        tcp_idle=$(cat /proc/sys/net/ipv4/tcp_slow_start_after_idle 2>/dev/null || echo "?")
    else
        tcp_idle=$(sysctl -n net.ipv4.tcp_slow_start_after_idle 2>/dev/null || echo "?")
    fi
    if [[ -r /proc/sys/vm/max_map_count ]]; then
        vm_maps=$(cat /proc/sys/vm/max_map_count 2>/dev/null || echo "?")
    else
        vm_maps=$(sysctl -n vm.max_map_count 2>/dev/null || echo "?")
    fi
    if [[ -r /proc/sys/kernel/split_lock_mitigate ]]; then
        slm_val=$(cat /proc/sys/kernel/split_lock_mitigate 2>/dev/null || echo "?")
        slm_note=", split_lock_mitigate=${slm_val}"
    fi
    if [[ "${tcp_cc}" == "bbr" && "${tcp_idle}" == "0" && ( -z "${slm_val}" || "${slm_val}" == "0" ) ]]; then
        echo -e "${C_GREEN}cc=${tcp_cc}, slow_start_after_idle=${tcp_idle}, vm.max_map_count=${vm_maps}${slm_note}${C_RESET}"
    else
        echo -e "${C_YELLOW}cc=${tcp_cc}, slow_start_after_idle=${tcp_idle}, vm.max_map_count=${vm_maps}${slm_note} (ejecuta ./scripts/setup_sys_tuning.sh --apply)${C_RESET}"
    fi

    # GameMode group permissions (needed for CPU governor=performance + split_lock_mitigate)
    echo -n "GameMode (permisos): "
    if command -v gamemoded >/dev/null 2>&1; then
        local cur_user="${USER:-$(id -un 2>/dev/null || echo '')}"
        if id -nG 2>/dev/null | grep -qw gamemode || ( [[ -n "${cur_user}" ]] && getent group gamemode 2>/dev/null | awk -F: -v u="${cur_user}" '{n=split($4,a,","); for(i=1;i<=n;i++) if(a[i]==u) found=1} END{exit !found}' ); then
            echo -e "${C_GREEN}OK (usuario en grupo gamemode)${C_RESET}"
        else
            echo -e "${C_YELLOW}Usuario '${cur_user}' fuera del grupo 'gamemode' (ejecuta: sudo usermod -aG gamemode \"${cur_user}\" && reinicia sesión)${C_RESET}"
        fi
    else
        echo -e "${C_YELLOW}gamemoded no instalado${C_RESET}"
    fi

    # Frame Generation (lsfg-vk v1/v2)
    echo -n "Frame Generation (lsfg-vk): "
    local lsfg_so=""
    if [[ -f "${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk-layer.so" ]]; then
        lsfg_so="${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk-layer.so"
    elif [[ -f "${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk.so" ]]; then
        lsfg_so="${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk.so"
    fi
    local lsfg_ver="1.0.0"
    if [[ -f "${L2_TOOLS_DIR}/lsfg_vk/VERSION" ]]; then
        lsfg_ver=$(tr -d '[:space:]' < "${L2_TOOLS_DIR}/lsfg_vk/VERSION")
    fi
    local wow64_bin="${L2_RUNNERS_DIR}/wine-11.22-staging-amd64-wow64/bin/wine"
    local lossless_dll=""
    lossless_dll=$(find_lossless_dll || true)
    if [[ -n "${lsfg_so}" && -x "${wow64_bin}" && -n "${lossless_dll}" ]]; then
        echo -e "${C_GREEN}Listo v${lsfg_ver} (WoW64 + capa + Lossless.dll: ${lossless_dll})${C_RESET}"
    elif [[ -n "${lsfg_so}" && ! -x "${wow64_bin}" ]]; then
        echo -e "${C_YELLOW}Falta runner WoW64 (ejecuta ./scripts/setup_lsfg.sh)${C_RESET}"
    elif [[ -n "${lsfg_so}" ]]; then
        echo -e "${C_YELLOW}Capa v${lsfg_ver} instalada (falta Lossless.dll de Steam: Lossless Scaling)${C_RESET}"
    else
        echo -e "${C_YELLOW}No instalado (ejecuta ./scripts/setup_lsfg.sh)${C_RESET}"
    fi

    # vkBasalt (32-bit + 64-bit WoW64)
    echo -n "vkBasalt: "
    local vb32="${L2_TOOLS_DIR}/vkbasalt/install/lib32/libvkbasalt.so"
    local vb64="${L2_TOOLS_DIR}/vkbasalt/install/lib64/libvkbasalt.so"
    if [[ -f "${vb32}" && -f "${vb64}" ]]; then
        echo -e "${C_GREEN}32-bit + 64-bit WoW64${C_RESET}"
    elif [[ -f "${vb32}" ]]; then
        echo -e "${C_YELLOW}Solo 32-bit (ejecuta ./scripts/setup_vkbasalt.sh para WoW64 --lsfg)${C_RESET}"
    elif [[ -f "${vb64}" ]]; then
        echo -e "${C_GREEN}Solo 64-bit WoW64${C_RESET}"
    else
        echo -e "${C_YELLOW}No instalado (ejecuta ./scripts/setup_vkbasalt.sh)${C_RESET}"
    fi

    # Baseline visual (guard anti-regresión: dxvk.conf / vkBasalt.conf / Option.ini overrides)
    echo -n "Baseline visual: "
    local vg_out
    if vg_out=$(l2py "${SCRIPT_DIR}/visual_guard.py" --root "${L2_PROJECT_ROOT}" 2>&1); then
        echo -e "${C_GREEN}Intacto${C_RESET}"
    else
        echo -e "${C_YELLOW}Deriva detectada${C_RESET}"
        sed 's/^/    /' <<< "${vg_out}"
    fi

    # MangoHud
    echo -n "MangoHud: "
    if [[ -f "${L2_TOOLS_DIR}/mangohud/pkg/usr/lib/mangohud/lib64/libMangoHud.so" && -f "${L2_TOOLS_DIR}/mangohud/xdg/vulkan/implicit_layer.d/MangoHud.x86_64.json" ]]; then
        echo -e "${C_GREEN}v0.8.4 (local xdg)${C_RESET}"
    elif command -v mangohud >/dev/null 2>&1; then
        local mh_ver
        mh_ver=$(mangohud --version 2>/dev/null | head -n 1 || echo "sistema")
        echo -e "${C_YELLOW}Sistema (${mh_ver}; ejecuta ./scripts/setup_mangohud.sh para v0.8.4 local)${C_RESET}"
    else
        echo -e "${C_YELLOW}No instalado (ejecuta ./scripts/setup_mangohud.sh)${C_RESET}"
    fi

    # Runner
    echo -n "Runner Wine activo: "
    local runner
    runner=$("${SCRIPT_DIR}/setup_runner.sh" 2>/dev/null | grep "Runner activo" || true)
    if [[ -n "${runner}" ]]; then
        echo -e "${C_GREEN}${runner}${C_RESET}"
    else
        echo -e "${C_YELLOW}Ninguno (ejecuta './scripts/setup_runner.sh download')${C_RESET}"
    fi

    # Espacio en disco
    echo -n "Espacio disponible en proyecto: "
    df -h "${L2_PROJECT_ROOT}" | awk 'NR==2 {print $4}'
    echo ""
}

cmd_setup() {
    local s_id="${1:-}"
    if [[ -z "${s_id}" ]]; then
        log_error "Debes especificar un ID de servidor."
        cmd_list
        exit 1
    fi

    "${SCRIPT_DIR}/provision_prefix.sh" "${s_id}"
    "${SCRIPT_DIR}/apply_tuning.sh" "${s_id}"
    log_success "Entorno para '${s_id}' completamente preparado."
}

# True if an L2.exe of exactly this client directory is running (Unix path or Wine's Z:\ form, any case)
cmd_run() {
    local s_id="${1:-}"
    if [[ -z "${s_id}" ]]; then
        log_error "Debes especificar un ID de servidor a ejecutar."
        cmd_list
        exit 1
    fi
    shift

    local cli_lsfg=0
    local cli_lsfg_mult=""
    local cli_lsfg_present=""
    local cli_no_vkbasalt=0
    local cli_reflex=0
    local cli_msn=0
    local cli_ab=0
    local cli_mangohud=0
    local cli_mode=""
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

    # Perfil + modo (servers.json "modes": --asedio, --wined3d) resueltos por run_modes.py -> l2config.py, como
    # líneas CLAVE=VALOR (CONFIG_FIELDS): un campo desconocido o ausente aborta en vez de desplazar los demás
    local cfg_kv _cfg_rc=0
    cfg_kv=$(l2py "${SCRIPT_DIR}/run_modes.py" config "${L2_CONFIG_DIR}/servers.json" "${s_id}" "${cli_mode}") || _cfg_rc=$?
    if (( _cfg_rc == 1 )); then
        log_error "config/servers.json no es válido (errores arriba; ./scripts/l2config.py validate)."
        exit 1
    elif (( _cfg_rc == 2 )); then
        log_error "Perfil no encontrado en servers.json: ${s_id}"
        exit 1
    elif (( _cfg_rc != 0 )); then
        log_error "Modo de arranque no válido: '${cli_mode}'."
        exit 1
    fi

    local exe_rel="" runner_name="" proxy_host="" proxy_port="" opt_dxvk="" opt_mangohud="" opt_esync="" opt_fsync=""
    local opt_af16x="" opt_gamemode="" opt_cpu_pinning="" opt_tcp_nodelay="" opt_ram_prewarm="" opt_vkbasalt="" opt_lsfg=""
    local mode_option_slot="" mode_option_template="" mode_dxvk_template=""
    local _cfg_key _cfg_val _cfg_n=0
    while IFS='=' read -r _cfg_key _cfg_val; do
        [[ -z "${_cfg_key}" ]] && continue
        case "${_cfg_key}" in
            executable) exe_rel="${_cfg_val}" ;;
            runner) runner_name="${_cfg_val}" ;;
            proxy_host) proxy_host="${_cfg_val}" ;;
            proxy_port) proxy_port="${_cfg_val}" ;;
            dxvk) opt_dxvk="${_cfg_val}" ;;
            mangohud) opt_mangohud="${_cfg_val}" ;;
            wine_esync) opt_esync="${_cfg_val}" ;;
            wine_fsync) opt_fsync="${_cfg_val}" ;;
            nvidia_af_16x) opt_af16x="${_cfg_val}" ;;
            gamemode) opt_gamemode="${_cfg_val}" ;;
            cpu_pinning) opt_cpu_pinning="${_cfg_val}" ;;
            tcp_nodelay) opt_tcp_nodelay="${_cfg_val}" ;;
            ram_prewarm) opt_ram_prewarm="${_cfg_val}" ;;
            vkbasalt) opt_vkbasalt="${_cfg_val}" ;;
            lsfg) opt_lsfg="${_cfg_val}" ;;
            option_slot) mode_option_slot="${_cfg_val}" ;;
            option_template) mode_option_template="${_cfg_val}" ;;
            dxvk_template) mode_dxvk_template="${_cfg_val}" ;;
            *)
                log_error "run_modes.py config devolvió un campo desconocido: '${_cfg_key}'"
                exit 1
                ;;
        esac
        _cfg_n=$((_cfg_n + 1))
    done <<< "${cfg_kv}"
    if (( _cfg_n != 18 )) || [[ -z "${exe_rel}" || -z "${mode_option_slot}" ]]; then
        log_error "run_modes.py config devolvió ${_cfg_n} de 18 campos: lanzador y run_modes.py desincronizados."
        exit 1
    fi
    if [[ -n "${cli_mode}" ]]; then
        log_info "Modo de arranque: ${cli_mode}"
    fi

    local client_dir="${L2_CLIENTS_DIR}/${s_id}"
    local client_system_dir="${client_dir}/system"
    local l2_exe="${client_dir}/${exe_rel}"
    local prefix_path="${L2_PREFIXES_DIR}/${s_id}"

    if [[ ! -f "${l2_exe}" ]]; then
        log_error "No se encuentra el ejecutable: ${l2_exe}"
        log_info "Descomprime el cliente del juego dentro de: ${client_dir}/"
        exit 1
    fi

    local runner_bin
    if ! runner_bin=$(resolve_wine_bin "${runner_name}"); then
        log_error "No se encontró runner de Wine."
        exit 1
    fi

    local use_lsfg=0
    local lsfg_ver="1.0.0"
    local lsfg_lossless_dll=""
    if [[ "${opt_lsfg}" == "1" || "${cli_lsfg}" == "1" || "${L2_LSFG:-0}" == "1" ]]; then
        local lsfg_so=""
        local lsfg_manifest=""
        if [[ -f "${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk-layer.so" && -f "${L2_TOOLS_DIR}/lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json" ]]; then
            lsfg_so="${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk-layer.so"
            lsfg_manifest="${L2_TOOLS_DIR}/lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json"
            lsfg_ver="2.0.0"
        elif [[ -f "${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk.so" && -f "${L2_TOOLS_DIR}/lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LS_frame_generation.json" ]]; then
            lsfg_so="${L2_TOOLS_DIR}/lsfg_vk/lib/liblsfg-vk.so"
            lsfg_manifest="${L2_TOOLS_DIR}/lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LS_frame_generation.json"
            lsfg_ver="1.0.0"
        fi
        if [[ -f "${L2_TOOLS_DIR}/lsfg_vk/VERSION" ]]; then
            lsfg_ver=$(tr -d '[:space:]' < "${L2_TOOLS_DIR}/lsfg_vk/VERSION")
        fi
        local wow64_runner="${L2_RUNNERS_DIR}/wine-11.22-staging-amd64-wow64/bin/wine"
        if [[ "${opt_dxvk}" != "1" ]]; then
            log_warn "Frame Generation (lsfg-vk) requiere backend DXVK; se omite en este perfil."
        elif [[ -z "${lsfg_so}" || -z "${lsfg_manifest}" ]]; then
            log_warn "Frame Generation solicitado pero falta lsfg-vk (ejecuta ./scripts/setup_lsfg.sh); continuando sin LSFG."
        elif [[ ! -x "${wow64_runner}" ]]; then
            log_warn "Frame Generation solicitado pero falta runner WoW64 wine-11.22-staging-amd64-wow64 (ejecuta ./scripts/setup_lsfg.sh); continuando sin LSFG."
        elif ! lsfg_lossless_dll=$(find_lossless_dll); then
            log_warn "Frame Generation solicitado pero falta Lossless.dll (instala 'Lossless Scaling' en Steam o cópiala a tools/lsfg_vk/Lossless.dll); continuando sin LSFG."
        else
            use_lsfg=1
            runner_bin="${wow64_runner}"
            prefix_path="${L2_PREFIXES_DIR}/${s_id}-wow64"
            if [[ ! -f "${prefix_path}/system.reg" ]]; then
                log_info "Aprovisionando prefijo WoW64 aislado para '${s_id}' (${prefix_path})..."
                "${SCRIPT_DIR}/provision_prefix.sh" "${s_id}" --wow64
            fi
        fi
    fi

    _L2_RUN_SERVER_ID="${s_id}"
    _L2_AUTH_PROXY_PID=""
    _L2_RELAY_PREFIX=""
    _L2_MSN_BRIDGE_PID=""
    _L2_PREWARM_PID=""
    _L2_NETLOG_PID=""
    _L2_NETLOG_FILE="${L2_PROJECT_ROOT}/net_telemetry.log"
    _L2_SLOT_PID_FILE=""
    _L2_CLEANUP_DONE=0
    local _dualbox_dir _prefix_name
    _dualbox_dir="$(dualbox_dir)"
    _prefix_name="$(basename "${prefix_path}")"
    _L2_DUALBOX_DIR="${_dualbox_dir}"
    mkdir -p "${_dualbox_dir}" "${L2_LOGS_DIR}" "${DXVK_STATE_CACHE_PATH}"
    local _instance_slot=1

    # Raise open file descriptor soft limit to hard limit (prevents FD exhaustion in Wine/DXVK/Vulkan)
    local hard_nofile
    hard_nofile=$(ulimit -Hn 2>/dev/null || true)
    if [[ "${hard_nofile}" =~ ^[0-9]+$ ]] && (( hard_nofile > 1024 )); then
        ulimit -Sn "${hard_nofile}" 2>/dev/null || true
    fi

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
                    flock -w 2 9 || exit 0
                fi
                tail -n 200 "${_L2_NETLOG_FILE}" > "${_L2_NETLOG_FILE}.tmp" 2>/dev/null && mv -f "${_L2_NETLOG_FILE}.tmp" "${_L2_NETLOG_FILE}" || true
            ) 9>"${_L2_NETLOG_FILE}.lock"
        fi
    }
    # A signal must end the launcher: without the exit, bash resumes after the handler and launches the game
    # with the auth relay already stopped.
    trap cleanup_run EXIT
    trap 'cleanup_run; exit 130' INT
    trap 'cleanup_run; exit 143' TERM

    local has_active_l2=0
    {
        if command -v flock >/dev/null 2>&1; then
            flock -w 5 9 || true
        fi
        _L2_IN_LAUNCH_LOCK=1
        _instance_slot=$(dualbox_free_slot "${_dualbox_dir}")
        _L2_SLOT_PID_FILE="${_dualbox_dir}/slot_${_instance_slot}.pid"
        if dualbox_others_alive "${_dualbox_dir}"; then
            has_active_l2=1
        elif command -v pgrep >/dev/null 2>&1 && pgrep -fi '[/\\]L2\.exe([[:space:]]|$)' >/dev/null 2>&1; then
            has_active_l2=1
        fi
        # Option.ini propio por modo (run_modes.py), dentro del lock: lo que se ajusta en asedio no pasa al diario
        # ni al revés, y nunca se cambia el Option.ini de un cliente que otra sesión está usando.
        local _active_slot _other_slot
        _active_slot=$(l2py "${SCRIPT_DIR}/run_modes.py" active "${client_system_dir}")
        if _other_slot=$(dualbox_mode_conflict "${_dualbox_dir}" "${s_id}" "${mode_option_slot}"); then
            log_error "Hay otra sesión de ${s_id} abierta en modo '${_other_slot}'; ciérrala antes de usar el modo '${mode_option_slot}'."
            exit 1
        fi
        if [[ "${_active_slot}" != "${mode_option_slot}" ]] && client_in_use "${client_dir}"; then
            log_error "Hay otra sesión de ${s_id} abierta en modo '${_active_slot}'; ciérrala antes de usar el modo '${mode_option_slot}'."
            exit 1
        fi
        dualbox_write_slot "${_L2_SLOT_PID_FILE}" "${s_id}" "${mode_option_slot}" "${_prefix_name}"
        local -a _slot_tpl=()
        if [[ -n "${mode_option_template}" ]]; then
            _slot_tpl=(--template "${L2_CONFIG_DIR}/${mode_option_template}")
        fi
        local _slot_res
        _slot_res=$(l2py "${SCRIPT_DIR}/run_modes.py" option "${client_system_dir}" "${mode_option_slot}" "${_slot_tpl[@]}")
        if [[ "${_slot_res}" != "unchanged" ]]; then
            log_info "Option.ini del modo '${mode_option_slot}' activo (${_slot_res})."
        fi
        # La pantalla es la misma en todos los modos: el Option.ini del modo toma la del diario (adapt_display)
        if [[ "${mode_option_slot}" != "diario" && -f "${client_system_dir}/Option.diario.ini" ]]; then
            l2py "${SCRIPT_DIR}/adapt_display.py" --option-ini "${client_system_dir}/Option.ini" \
                --like-option-ini "${client_system_dir}/Option.diario.ini" \
                || log_warn "No se pudo copiar la pantalla del diario al Option.ini del modo '${mode_option_slot}'."
        fi

        if [[ -n "${proxy_host}" ]]; then
            local shim_so="${L2_PROJECT_ROOT}/tools/shims/l2_auth_redir.so"
            local shim_32="${L2_PROJECT_ROOT}/tools/shims/lib/i386-linux-gnu/l2_auth_redir.so"
            local shim_64="${L2_PROJECT_ROOT}/tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so"
            if [[ ! -f "${shim_so}" && ! ( -f "${shim_32}" && -f "${shim_64}" ) ]]; then
                log_error "Falta shim de red: ${shim_so}"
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
            if [[ -f "${shim_32}" && -f "${shim_64}" ]]; then
                export LD_PRELOAD="${L2_PROJECT_ROOT}/tools/shims/\$LIB/l2_auth_redir.so${LD_PRELOAD:+:${LD_PRELOAD}}"
            else
                export LD_PRELOAD="${shim_so}${LD_PRELOAD:+:${LD_PRELOAD}}"
            fi
            log_info "Auth relay activo en 127.0.0.1:${listen_port} -> ${proxy_host}:${proxy_port}"
        fi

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
            local msn_shim_so="${L2_PROJECT_ROOT}/tools/shims/l2_auth_redir.so"
            local msn_shim_32="${L2_PROJECT_ROOT}/tools/shims/lib/i386-linux-gnu/l2_auth_redir.so"
            local msn_shim_64="${L2_PROJECT_ROOT}/tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so"
            if [[ ! -f "${msn_shim_so}" && ! ( -f "${msn_shim_32}" && -f "${msn_shim_64}" ) ]]; then
                log_error "Falta shim de red para --msn: ${msn_shim_so}"
                exit 1
            fi
            # Fail closed on a stale shim (built before the MSN/Passport hooks): it would
            # let nwindow.dll reach the real messenger/passport hosts.
            local msn_shim_abi="L2_SHIM_ABI=2"
            local -a msn_shim_files=("${msn_shim_so}")
            if [[ -f "${msn_shim_32}" && -f "${msn_shim_64}" ]]; then
                msn_shim_files=("${msn_shim_32}" "${msn_shim_64}")
            fi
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
            if [[ "${LD_PRELOAD:-}" != *"l2_auth_redir.so"* ]]; then
                if [[ -f "${msn_shim_32}" && -f "${msn_shim_64}" ]]; then
                    export LD_PRELOAD="${L2_PROJECT_ROOT}/tools/shims/\$LIB/l2_auth_redir.so${LD_PRELOAD:+:${LD_PRELOAD}}"
                else
                    export LD_PRELOAD="${msn_shim_so}${LD_PRELOAD:+:${LD_PRELOAD}}"
                fi
            fi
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
        _L2_IN_LAUNCH_LOCK=0
    } 9>"${_dualbox_dir}/launch.lock"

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

    if [[ "${opt_ram_prewarm}" == "1" ]]; then
        if [[ "${has_active_l2}" == "1" ]]; then
            log_info "RAM Page-Cache ya caliente por instancia activa."
        else
            local prewarm_delay="${L2_PREWARM_DELAY:-15}"
            (
                # Every step runs in the background and is waited for: bash defers a trap until a foreground
                # child ends, which kept the launcher hung at exit until a cold read of the assets finished.
                _pw_job=""
                trap '[[ -n "${_pw_job}" ]] && { pkill -P "${_pw_job}" 2>/dev/null; kill "${_pw_job}" 2>/dev/null; }; exit 0' TERM INT
                if [[ "${prewarm_delay}" =~ ^[0-9]+$ ]] && (( prewarm_delay > 0 )); then
                    sleep "${prewarm_delay}" &
                    _pw_job=$!
                    wait "${_pw_job}" 2>/dev/null || exit 0
                fi
                for d in animations systextures textures staticmeshes maps; do
                    if [[ -d "${client_dir}/${d}" ]]; then
                        find "${client_dir}/${d}" -type f -exec cat {} + > /dev/null 2>&1 &
                        _pw_job=$!
                        wait "${_pw_job}" 2>/dev/null || true
                    fi
                done
            ) &
            _L2_PREWARM_PID=$!
            renice -n 19 -p "${_L2_PREWARM_PID}" >/dev/null 2>&1 || true
            ionice -c 3 -p "${_L2_PREWARM_PID}" >/dev/null 2>&1 || true
            log_info "RAM Page-Cache Pre-Warm diferido (${prewarm_delay}s) en segundo plano (usa './scripts/l2_ctl.sh prewarm ${s_id}' antes de jugar para 0 contención)."
        fi
    fi

    _break_runtime_hardlinks "${client_system_dir}"

    # QoL declarado (qol_overlay en servers.json: mapa de catacumbas); el updater oficial de Windows lo pisaría
    local qol_out
    if qol_out=$(l2py "${SCRIPT_DIR}/qol_overlay.py" apply "${s_id}" 2>&1); then
        [[ -n "${qol_out}" ]] && log_info "${qol_out}"
    else
        log_warn "QoL de ${s_id} incompleto: ${qol_out}"
    fi

    if [[ -f "${client_system_dir}/Option.ini" ]]; then
        # Crash-guards siempre. Además, re-impone el baseline visual declarado (option_overrides en
        # servers.json): el cliente reescribe Option.ini in-world (sliders de Opciones) y degradaba
        # [ClippingRange] en silencio. Opt-out: L2_OPTION_OVERRIDES=0.
        if [[ "${L2_OPTION_OVERRIDES:-1}" == "0" ]]; then
            l2py "${SCRIPT_DIR}/patch_option_ini.py" "${client_system_dir}/Option.ini"
            log_warn "L2_OPTION_OVERRIDES=0: baseline visual de Option.ini NO re-impuesto."
        else
            # A/B de una sola variable (separadas por espacios): L2_OPTION_SKIP="ClippingRange" deja esa
            # sección al cliente; L2_OPTION_SET="Video.RenderActorLimited=5" cambia una clave. Crash-guards intocables.
            local -a _opt_ab=()
            local _sec _kv
            # shellcheck disable=SC2086
            for _sec in ${L2_OPTION_SKIP:-}; do _opt_ab+=(--skip-section "${_sec}"); done
            # shellcheck disable=SC2086
            for _kv in ${L2_OPTION_SET:-}; do _opt_ab+=(--set "${_kv}"); done
            l2py "${SCRIPT_DIR}/patch_option_ini.py" "${client_system_dir}/Option.ini" \
                --servers-json "${L2_CONFIG_DIR}/servers.json" --server "${s_id}" --mode "${cli_mode}" "${_opt_ab[@]}"
        fi
    fi

    export WINE="${runner_bin}"
    export WINEPREFIX="${prefix_path}"
    export DXVK_CONFIG_FILE="${client_system_dir}/dxvk.conf"
    if [[ -n "${mode_dxvk_template}" ]]; then
        # dxvk.conf propio del modo, desplegado desde su plantilla en cada arranque
        # con el límite de FPS del dxvk.conf diario, que adapt_display ajustó a la pantalla
        local _mode_dxvk="${client_system_dir}/dxvk.${cli_mode}.conf"
        cp -f "${L2_CONFIG_DIR}/${mode_dxvk_template}" "${_mode_dxvk}.tmp.$$"
        if [[ -f "${client_system_dir}/dxvk.conf" ]]; then
            l2py "${SCRIPT_DIR}/adapt_display.py" --dxvk-conf "${_mode_dxvk}.tmp.$$" \
                --like-dxvk-conf "${client_system_dir}/dxvk.conf" || true
        fi
        if cmp -s "${_mode_dxvk}.tmp.$$" "${_mode_dxvk}"; then
            rm -f "${_mode_dxvk}.tmp.$$"
        else
            mv -f "${_mode_dxvk}.tmp.$$" "${_mode_dxvk}"
        fi
        export DXVK_CONFIG_FILE="${_mode_dxvk}"
    fi
    export DXVK_LOG_LEVEL="${DXVK_LOG_LEVEL:-error}"
    export DXVK_LOG_PATH="${L2_LOGS_DIR}"
    export WINEDEBUG="${WINEDEBUG:--all,err+seh,err+virtual,err+vulkan,err+winediag}"
    export PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-60}"
    if [[ "${opt_dxvk}" != "1" ]]; then
        # WineD3D ya hace su propio hilo de comandos (CSMT); el de NVIDIA encima es fuente conocida de cuelgues
        export __GL_THREADED_OPTIMIZATIONS="${__GL_THREADED_OPTIMIZATIONS:-0}"
    fi

    if [[ "${opt_tcp_nodelay}" == "1" ]]; then
        export L2_TCP_NODELAY=1
        log_info "Red TCP: TCP_NODELAY + QUICKACK + Thin-Stream + Wi-Fi QoS (DSCP EF) activos por socket."
    fi
    # Sincronización NT según lo que el runner soporta de verdad (scripts/lib/wine_sync.sh)
    local _sync_dev=0 _sync_caps _sync
    [[ -r /dev/ntsync && -w /dev/ntsync ]] && _sync_dev=1
    _sync_caps="$(wine_sync_caps "${runner_bin}")"
    _sync="$(wine_sync_choose "${_sync_caps}" "${_sync_dev}" "${opt_esync}" "${opt_fsync}")"
    unset WINEESYNC WINEFSYNC
    case "${_sync}" in
        ntsync) log_info "Sincronización NT: NTSYNC nativo (/dev/ntsync)." ;;
        fsync)  export WINEFSYNC=1; log_info "Sincronización NT: fsync (el runner no usa /dev/ntsync)." ;;
        esync)  export WINEESYNC=1 STAGING_SHARED_MEMORY=1; log_info "Sincronización NT: esync." ;;
        *)
            if [[ "${_sync_dev}" == "0" && " ${_sync_caps} " == *" ntsync "* ]]; then
                log_warn "Sincronización NT: en el wineserver (lenta); /dev/ntsync no disponible: ./scripts/enable_ntsync_hwe.sh"
            else
                log_warn "Sincronización NT: en el wineserver (lenta); el runner no soporta ntsync/esync/fsync activos."
            fi
            ;;
    esac
    if [[ "${opt_af16x}" == "1" ]]; then
        export __GL_SHADER_DISK_CACHE=1
        export __GL_SHADER_DISK_CACHE_SKIP_CLEANUP=1
        export __GL_SHADER_DISK_CACHE_PATH="${L2_TOOLS_DIR}/dxvk_cache"
        if [[ "${opt_dxvk}" != "1" ]]; then
            export __GL_Aniso=16
        fi
    fi

    if [[ "${opt_dxvk}" == "1" && -f "${L2_TOOLS_DIR}/dxvk_32/d3d9.dll" ]]; then
        if [[ ! -f "${client_system_dir}/d3d9.dll" ]] || ! cmp -s "${L2_TOOLS_DIR}/dxvk_32/d3d9.dll" "${client_system_dir}/d3d9.dll"; then
            cp -f "${L2_TOOLS_DIR}/dxvk_32/d3d9.dll" "${client_system_dir}/d3d9.dll.tmp.$$"
            chmod 644 "${client_system_dir}/d3d9.dll.tmp.$$"
            mv -f "${client_system_dir}/d3d9.dll.tmp.$$" "${client_system_dir}/d3d9.dll"
        fi
        if [[ -f "${L2_TOOLS_DIR}/dxvk_32/dxgi.dll" ]]; then
            if [[ ! -f "${client_system_dir}/dxgi.dll" ]] || ! cmp -s "${L2_TOOLS_DIR}/dxvk_32/dxgi.dll" "${client_system_dir}/dxgi.dll"; then
                cp -f "${L2_TOOLS_DIR}/dxvk_32/dxgi.dll" "${client_system_dir}/dxgi.dll.tmp.$$"
                chmod 644 "${client_system_dir}/dxgi.dll.tmp.$$"
                mv -f "${client_system_dir}/dxgi.dll.tmp.$$" "${client_system_dir}/dxgi.dll"
            fi
        fi
        export DXVK_STATE_CACHE_PATH="${L2_TOOLS_DIR}/dxvk_cache"
        export WINEDLLOVERRIDES="d3d9=n,b;dxgi=n,b${WINEDLLOVERRIDES:+;${WINEDLLOVERRIDES}}"
        log_info "Backend gráfico: DXVK (Vulkan) + State Cache activo."
    elif [[ "${opt_dxvk}" != "1" ]]; then
        # El cliente tiene el d3d9.dll de DXVK en system/: forzar las DLL propias de Wine
        export WINEDLLOVERRIDES="d3d9=b;dxgi=b${WINEDLLOVERRIDES:+;${WINEDLLOVERRIDES}}"
        log_info "Backend gráfico: WineD3D (OpenGL), sin DXVK."
    fi

    if [[ "${cli_reflex}" == "1" || "${L2_NV_REFLEX:-0}" == "1" ]]; then
        if [[ "${opt_dxvk}" != "1" ]]; then
            log_warn "--reflex requiere backend DXVK; se omite en este perfil."
        elif [[ "${use_lsfg}" == "1" ]]; then
            log_warn "--reflex omitido con --lsfg para preservar el frame pacing fifo."
        else
            export DXVK_CONFIG="${DXVK_CONFIG:+${DXVK_CONFIG};}dxvk.enableNvLowLatency2=True"
            log_info "NVIDIA Reflex (dxvk.enableNvLowLatency2=True) activo (modo experimental sin --lsfg)."
        fi
    fi

    if [[ "${has_active_l2}" == "1" ]]; then
        export WINEDLLOVERRIDES="winepulse.drv=d;winealsa.drv=d${WINEDLLOVERRIDES:+;${WINEDLLOVERRIDES}}"
        log_info "Audio Dual-Box: instancia adicional silenciada automáticamente (0 CPU de audio)."
    fi

    local -a launch_prefix=()
    if [[ "${opt_cpu_pinning}" == "1" ]] && command -v lscpu >/dev/null 2>&1; then
        local phys_cpus phys_count cpu_slot="primarios"
        # By slot parity, not by "another game is running": when slot 1 frees up while slot 2 still plays, the next
        # launcher takes slot 1 and must not land on slot 2's threads.
        if (( _instance_slot % 2 == 0 )); then
            phys_cpus=$(lscpu -p=CPU,CORE | grep -v '^#' | awk -F, 'seen[$2]++ == 1 {printf "%s%s", (c++?",":""), $1}')
            cpu_slot="secundarios (dual-box SMT)"
        fi
        if [[ -z "${phys_cpus:-}" ]]; then
            phys_cpus=$(lscpu -p=CPU,CORE | grep -v '^#' | awk -F, '!seen[$2]++ {printf "%s%s", (c++?",":""), $1}')
            cpu_slot="primarios"
        fi
        phys_count=$(awk -F, '{print NF}' <<< "${phys_cpus}")
        if [[ -n "${phys_cpus}" && "${phys_count}" -gt 0 ]]; then
            export WINE_CPU_TOPOLOGY="${phys_count}:${phys_cpus}"
            launch_prefix+=(taskset -c "${phys_cpus}")
            log_info "CPU Pinning: ${phys_count} hilos ${cpu_slot} (${phys_cpus})."
        fi
    fi

    if [[ "${opt_gamemode}" == "1" ]] && command -v gamemoderun >/dev/null 2>&1; then
        launch_prefix+=(gamemoderun)
        log_info "GameMode activo (CPU performance + GPU high-perf)."
    fi

    # Mandatory 3-layer implicit Vulkan chain via XDG_DATA_DIRS (prepend bottom-to-top):
    #   1. mangohud/xdg  -> prepended first (outermost, closest to ICD)
    #   2. lsfg_vk/xdg   -> prepended second (middle)
    #   3. vkbasalt/xdg* -> prepended last (innermost, closest to DXVK)
    # Final XDG_DATA_DIRS: vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...
    # Runtime chain: DXVK -> vkBasalt 64-bit -> lsfg-vk -> MangoHud v0.8.4 -> ICD
    # MangoHud is opt-in (--mangohud / L2_MANGOHUD=1) on top of the profile's "mangohud" flag: loaded, 4 of 6 exits
    # ended in SIGKILL (rc=137, wineserver killing a process slow to exit) and none without it (2026-12-24), and
    # its NVML thread burns ~20-25 % of a core without reading this hybrid laptop's GPU. Turn it on to measure.
    if [[ "${opt_mangohud}" == "1" && "${cli_mangohud}" != "1" && "${L2_MANGOHUD:-0}" != "1" ]]; then
        log_info "MangoHud desactivado (para medir FPS: --mangohud o L2_MANGOHUD=1)."
    elif [[ "${opt_mangohud}" == "1" ]]; then
        local default_mh_cfg="position=top-right,fps,fps_metrics=0.01,frametime,frame_timing=1,cpu_stats,gpu_stats,font_size=18,background_alpha=0.45,toggle_hud=Shift_R+F12,output_folder=${L2_LOGS_DIR},toggle_logging=Shift_L+F2,log_interval=0"
        if [[ "${opt_dxvk}" == "1" && -d "${L2_TOOLS_DIR}/mangohud/xdg/vulkan/implicit_layer.d" ]]; then
            export XDG_DATA_DIRS="${L2_TOOLS_DIR}/mangohud/xdg:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
            export MANGOHUD=1
            export MANGOHUD_CONFIG="${MANGOHUD_CONFIG:-${default_mh_cfg}}"
            if [[ "${use_lsfg}" == "1" ]]; then
                log_info "Telemetría MangoHud v0.8.4 64-bit activa (WoW64, HUD: Shift_R+F12, CSV: Shift_L+F2 -> logs/)."
            else
                log_info "Telemetría MangoHud v0.8.4 32-bit activa (HUD: Shift_R+F12, CSV: Shift_L+F2 -> logs/)."
            fi
        elif [[ "${opt_dxvk}" == "1" && -d "${L2_TOOLS_DIR}/mangohud/layer.d" ]]; then
            export VK_ADD_LAYER_PATH="${L2_TOOLS_DIR}/mangohud/layer.d${VK_ADD_LAYER_PATH:+:${VK_ADD_LAYER_PATH}}"
            export MANGOHUD=1
            export MANGOHUD_CONFIG="${MANGOHUD_CONFIG:-${default_mh_cfg}}"
            log_info "Telemetría MangoHud activa (HUD: Shift_R+F12, CSV: Shift_L+F2 -> logs/)."
        elif [[ "${opt_dxvk}" == "1" ]]; then
            export DXVK_HUD="${DXVK_HUD:-fps,frametimes,gpuload,scale=0.85,opacity=0.8}"
            log_info "Telemetría DXVK HUD activa (fps, frametimes, gpuload)."
        elif command -v mangohud >/dev/null 2>&1; then
            export MANGOHUD_CONFIG="${MANGOHUD_CONFIG:-${default_mh_cfg}}"
            launch_prefix+=(mangohud --dlsym)
            log_info "Telemetría MangoHud activa (HUD: Shift_R+F12, CSV: Shift_L+F2 -> logs/)."
        fi
    fi

    if [[ "${use_lsfg}" == "1" ]]; then
        export XDG_DATA_DIRS="${L2_TOOLS_DIR}/lsfg_vk/xdg:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
        local lsfg_mult="${cli_lsfg_mult:-${LSFG_MULTIPLIER:-2}}"
        local lsfg_flow="${LSFG_FLOW_SCALE:-0.85}"
        local lsfg_perf="${LSFG_PERFORMANCE_MODE:-1}"
        local lsfg_proc="${LSFG_PROCESS:-L2.exe}"
        local lsfg_present="${cli_lsfg_present:-${LSFG_EXPERIMENTAL_PRESENT_MODE:-fifo}}"
        if [[ "${lsfg_ver}" == 2.* ]]; then
            local lsfg_fp16="${L2_LSFG_FP16:-1}"
            local lsfg_conf="${L2_TOOLS_DIR}/lsfg_vk/conf.toml"
            local lsfg_pacing="vsync"
            [[ "${lsfg_present}" == "immediate" || "${lsfg_present}" == "mailbox" ]] && lsfg_pacing="none"
            python3 -c '
import json, os, sys
out, proc, mult, flow, perf, fp16, pacing = sys.argv[1:8]
tmp = f"{out}.tmp.{os.getpid()}"
perf_b = "true" if perf in ("1", "true", "True") else "false"
fp16_b = "true" if fp16 in ("1", "true", "True") else "false"
with open(tmp, "w", encoding="utf-8") as f:
    f.write("version = 2\n\n")
    f.write("[global]\n")
    f.write(f"allow_fp16 = {fp16_b}\n\n")
    f.write("[[profile]]\n")
    f.write("name = \"L2\"\n")
    f.write(f"active_in = [{json.dumps(proc)}]\n")
    f.write(f"multiplier = {int(mult)}\n")
    f.write(f"flow_scale = {float(flow):.2f}\n")
    f.write(f"performance_mode = {perf_b}\n")
    f.write(f"pacing_mode = {json.dumps(pacing)}\n")
os.replace(tmp, out)
' "${lsfg_conf}" "${lsfg_proc}" "${lsfg_mult}" "${lsfg_flow}" "${lsfg_perf}" "${lsfg_fp16}" "${lsfg_pacing}"
            export LSFGVK_CONFIG="${lsfg_conf}"
            export LSFGVK_PROFILE="L2"
            export LSFGVK_DLL_PATH="${lsfg_lossless_dll}"
            log_info "Frame Generation (lsfg-vk v${lsfg_ver} x${lsfg_mult} bindless WoW64, proc=${lsfg_proc}, flow=${lsfg_flow}, perf=${lsfg_perf}, fp16=${lsfg_fp16}, pacing=${lsfg_pacing}) activo."
        else
            export LSFG_LEGACY=1
            export LSFG_PROCESS="${lsfg_proc}"
            export LSFG_DLL_PATH="${lsfg_lossless_dll}"
            export LSFG_MULTIPLIER="${lsfg_mult}"
            export LSFG_FLOW_SCALE="${lsfg_flow}"
            export LSFG_PERFORMANCE_MODE="${lsfg_perf}"
            export LSFG_EXPERIMENTAL_PRESENT_MODE="${lsfg_present}"
            log_info "Frame Generation (lsfg-vk x${LSFG_MULTIPLIER} vía capa implícita WoW64 64-bit, proc=${LSFG_PROCESS}, flow=${LSFG_FLOW_SCALE}, perf=${LSFG_PERFORMANCE_MODE}, present=${LSFG_EXPERIMENTAL_PRESENT_MODE}) activo."
        fi
    fi

    local effective_vkbasalt="${opt_vkbasalt}"
    if [[ "${cli_no_vkbasalt}" == "1" || "${L2_VKBASALT:-1}" == "0" ]]; then
        effective_vkbasalt=0
    fi
    # A/B: L2_VKBASALT_CONF=<ruta> usa otra configuración vkBasalt solo para esta sesión
    local vkb_conf="${L2_VKBASALT_CONF:-${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf}"
    # --ab: variantes en caliente con flechas (Up=producción, Down=producción con MXAO de 24 muestras, Left=sonda de profundidad l2dp, Right=off)
    if [[ "${cli_ab}" == "1" ]]; then
        vkb_conf="${L2_TOOLS_DIR}/vkbasalt/vkBasalt.ab.conf"
        # Las LUT candidatas se leen de PNG (config/l2fx/l2_lut.fxh): vkBasalt revienta si falta la textura,
        # así que se generan antes; si alguna falla, la sesión arranca con la config de producción.
        # Solo las l2lut_<nombre> que alguna cadena usa (effects, effects2...).
        local ab_status
        if ab_status=$(l2py "${SCRIPT_DIR}/gen_color_lut.py" ab-pngs --vkbasalt-conf "${vkb_conf}" \
                --grades-dir "${L2_CONFIG_DIR}" --out-dir "${L2_TOOLS_DIR}/vkbasalt/reshade-shaders/Textures" 2>&1); then
            log_info "LUT A/B: ${ab_status}"
        else
            log_warn "LUT A/B no disponible (${ab_status}); arrancando sin --ab."
            vkb_conf="${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf"
        fi
        log_info "Modo A/B: ${vkb_conf}"
    fi
    # Ruta absoluta: la capa lee VKBASALT_CONFIG_FILE desde el cwd de Wine, no desde el del lanzador
    vkb_conf="$(realpath -m -- "${vkb_conf}")"
    local vkb_chain=""
    local vkb_toggle="Home"
    if [[ "${effective_vkbasalt}" == "1" ]]; then
        if [[ ! -f "${vkb_conf}" ]]; then
            log_warn "vkBasalt.conf no encontrado (${vkb_conf}); continuando sin vkBasalt (./scripts/apply_tuning.sh <id>)."
            effective_vkbasalt=0
        else
            # La LUT de color debe existir y coincidir con el grade: un .cube ausente = pantalla blanca.
            # A/B: L2_COLOR_GRADE=<json> usa otro grade solo en esta sesión; nunca puede reescribir la LUT
            # compartida por defecto (requiere un L2_VKBASALT_CONF con su propio lutFile).
            local lut_status
            local grade_json="${L2_COLOR_GRADE:-${L2_CONFIG_DIR}/color_grade.json}"
            local -a lut_guard=()
            if [[ -n "${L2_COLOR_GRADE:-}" ]]; then
                lut_guard=(--forbid-lut "${L2_TOOLS_DIR}/vkbasalt/luts/l2_remaster.cube")
                log_info "Grade de color alternativo para esta sesión: ${grade_json}"
            fi
            if lut_status=$(l2py "${SCRIPT_DIR}/gen_color_lut.py" ensure --vkbasalt-conf "${vkb_conf}" \
                    --grade "${grade_json}" "${lut_guard[@]}" 2>&1); then
                log_info "LUT de color vkBasalt: ${lut_status}"
            else
                log_error "LUT de color vkBasalt inválida (${lut_status}); continuando sin vkBasalt para evitar pantalla blanca."
                effective_vkbasalt=0
            fi
            # Efectos con profundidad (MXAO): qUINT se descarga en setup_vkbasalt.sh (licencia "All rights
            # reserved", nunca en el repo) y build_l2fx.py genera tools/vkbasalt/l2fx con la máscara de HUD.
            # vkBasalt aborta con un .fx ausente: sanitize quita esos efectos en una config de sesión.
            local l2fx_status vkb_session_conf
            if l2fx_status=$(l2py "${SCRIPT_DIR}/build_l2fx.py" ensure --quint-dir "${L2_TOOLS_DIR}/vkbasalt/qUINT" \
                    --out "${L2_TOOLS_DIR}/vkbasalt/l2fx" 2>&1); then
                log_info "Efectos de profundidad L2: ${l2fx_status}"
            else
                log_warn "Efectos de profundidad L2 no disponibles (${l2fx_status}); ejecuta ./scripts/setup_vkbasalt.sh."
            fi
            # stdout only: it is a path (errors go to the log as they are)
            if vkb_session_conf=$(l2py "${SCRIPT_DIR}/build_l2fx.py" sanitize --vkbasalt-conf "${vkb_conf}" \
                    --out "${L2_TOOLS_DIR}/vkbasalt/session-${s_id}.conf"); then
                if [[ "${vkb_session_conf}" != "${vkb_conf}" ]]; then
                    log_warn "vkBasalt: efectos con .fx ausente omitidos en esta sesión (${vkb_session_conf})."
                    vkb_conf="${vkb_session_conf}"
                fi
            else
                log_error "Config vkBasalt ilegible (${vkb_conf}); continuando sin vkBasalt."
                effective_vkbasalt=0
            fi
            # DXVK 3.2.1 deja el depth en VK_IMAGE_LAYOUT_GENERAL (unified layouts) y vkBasalt asume
            # DEPTH_STENCIL_ATTACHMENT_OPTIMAL; el defrag podría reubicar la imagen de depth bajo vkBasalt.
            if [[ "${effective_vkbasalt}" == "1" ]] && l2py "${SCRIPT_DIR}/build_l2fx.py" uses-depth --vkbasalt-conf "${vkb_conf}"; then
                export DXVK_CONFIG="${DXVK_CONFIG:+${DXVK_CONFIG};}dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False"
                log_info "Captura de profundidad vkBasalt activa (DXVK sin unified image layouts ni defrag)."
            fi
            vkb_chain=$(sed -n 's/^[[:space:]]*effects[[:space:]]*=[[:space:]]*//p' "${vkb_conf}" | head -n1)
            vkb_toggle=$(sed -n 's/^[[:space:]]*toggleKey[[:space:]]*=[[:space:]]*//p' "${vkb_conf}" | head -n1)
            vkb_toggle="${vkb_toggle:-Home}"  # default de vkBasalt si la config no lo declara
            # A/B en caliente (vkbasalt-ab-variants.patch): effectsN se elige con variantKeyN (Up/Down/Left por defecto)
            local vkb_n vkb_key vkb_defaults=(Up Down Left)
            for vkb_n in 2 3 4 5 6 7 8 9; do
                grep -qE "^[[:space:]]*effects${vkb_n}[[:space:]]*=" "${vkb_conf}" || break
                if [[ "${vkb_n}" == "2" ]]; then
                    vkb_key=$(sed -n 's/^[[:space:]]*variantKey1[[:space:]]*=[[:space:]]*//p' "${vkb_conf}" | head -n1)
                    vkb_toggle="${vkb_toggle}; A/B 1=${vkb_key:-Up}"
                fi
                vkb_key=$(sed -n "s/^[[:space:]]*variantKey${vkb_n}[[:space:]]*=[[:space:]]*//p" "${vkb_conf}" | head -n1)
                vkb_toggle="${vkb_toggle} ${vkb_n}=${vkb_key:-${vkb_defaults[vkb_n-1]:-?}}"
            done
        fi
    fi
    if [[ "${effective_vkbasalt}" == "1" ]]; then
        if [[ "${use_lsfg}" == "1" ]]; then
            local vb64_so="${L2_TOOLS_DIR}/vkbasalt/install/lib64/libvkbasalt.so"
            local vb64_json="${L2_TOOLS_DIR}/vkbasalt/xdg64/vulkan/implicit_layer.d/vkBasalt.x86_64.json"
            if [[ -f "${vb64_so}" && -f "${vb64_json}" ]]; then
                export ENABLE_VKBASALT=1
                export VKBASALT_CONFIG_FILE="${vkb_conf}"
                export XDG_DATA_DIRS="${L2_TOOLS_DIR}/vkbasalt/xdg64:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
                log_info "vkBasalt 64-bit activo (WoW64, pre-LSFG: ${vkb_chain}, toggle: ${vkb_toggle})."
            else
                log_warn "vkBasalt 64-bit no encontrado (ejecuta ./scripts/setup_vkbasalt.sh); continuando sin vkBasalt."
            fi
        elif [[ -f "${L2_TOOLS_DIR}/vkbasalt/xdg32/vulkan/implicit_layer.d/vkBasalt.x86.json" && -f "${L2_TOOLS_DIR}/vkbasalt/install/lib32/libvkbasalt.so" ]]; then
            export ENABLE_VKBASALT=1
            export VKBASALT_CONFIG_FILE="${vkb_conf}"
            export XDG_DATA_DIRS="${L2_TOOLS_DIR}/vkbasalt/xdg32:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
            log_info "vkBasalt 32-bit activo (capa implícita: ${vkb_chain}, toggle: ${vkb_toggle})."
        elif [[ -f "${L2_TOOLS_DIR}/vkbasalt/install/lib32/libvkbasalt.so" ]]; then
            export ENABLE_VKBASALT=1
            export VKBASALT_CONFIG_FILE="${vkb_conf}"
            export VK_ADD_LAYER_PATH="${L2_TOOLS_DIR}/vkbasalt/layer.d${VK_ADD_LAYER_PATH:+:${VK_ADD_LAYER_PATH}}"
            export VK_INSTANCE_LAYERS="VK_LAYER_VKBASALT_post_processing${VK_INSTANCE_LAYERS:+:${VK_INSTANCE_LAYERS}}"
            log_info "vkBasalt 32-bit activo (${vkb_chain}, toggle: ${vkb_toggle})."
        fi
    elif [[ "${opt_vkbasalt}" == "1" ]]; then
        log_info "vkBasalt desactivado por usuario (--no-vkbasalt / L2_VKBASALT=0)."
    fi

    local run_log="${L2_LOGS_DIR}/last_run_${s_id}.log"
    local prev_log="${L2_LOGS_DIR}/prev_run_${s_id}.log"
    [[ -f "${run_log}" ]] && mv -f "${run_log}" "${prev_log}" 2>/dev/null || true
    {
        printf '=== L2 Launch [%s] ===\n' "$(date '+%Y-%m-%d %H:%M:%S')"
        printf 'Profile: %s | Slot: %s | Runner: %s | ulimit -n: %s\n' "${s_id}" "${_instance_slot}" "${WINE}" "$(ulimit -Sn 2>/dev/null || echo '?')"
        printf 'DXVK_LOG_LEVEL=%s | WINEDEBUG=%s\n' "${DXVK_LOG_LEVEL}" "${WINEDEBUG}"
    } > "${run_log}"

    log_info "Iniciando Lineage 2 [${s_id}] (ulimit -n=$(ulimit -Sn), log de fallos: logs/last_run_${s_id}.log)..."
    cd "${client_system_dir}"
    local l2_rc=0
    set +e
    "${launch_prefix[@]}" "${WINE}" "${l2_exe}" 2>>"${run_log}"
    l2_rc=$?
    set -e
    printf '=== L2 Exit [%s] rc=%d ===\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${l2_rc}" >> "${run_log}"
    return "${l2_rc}"
}

cmd_prewarm() {
    local s_id="${1:-l2suda-optimizado-plus}"
    if [[ ! "${s_id}" =~ ^[a-zA-Z0-9._-]+$ || "${s_id}" == "." || "${s_id}" == ".." ]]; then
        log_error "ID de servidor inválido: ${s_id}"
        exit 1
    fi
    local client_dir="${L2_CLIENTS_DIR}/${s_id}"
    if [[ ! -d "${client_dir}" ]]; then
        log_error "No existe el cliente '${client_dir}'."
        exit 1
    fi

    local -a dirs=(animations systextures textures staticmeshes maps)
    local -a existing_dirs=()
    local d
    for d in "${dirs[@]}"; do
        [[ -d "${client_dir}/${d}" ]] && existing_dirs+=("${client_dir}/${d}")
    done
    if [[ ${#existing_dirs[@]} -eq 0 ]]; then
        log_warn "No se encontraron carpetas de assets para precargar en ${client_dir}."
        return 0
    fi

    local total_sz
    total_sz=$(du -shc "${existing_dirs[@]}" 2>/dev/null | tail -n 1 | awk '{print $1}' || echo "?")
    local t0 t1 elapsed
    t0=$(date +%s)
    log_info "Precargando ${total_sz} de '${s_id}' en RAM Page-Cache (persistente en disco, 0 riesgo de pérdida)..."
    for d in "${existing_dirs[@]}"; do
        log_info "  -> $(basename "${d}")/"
        find "${d}" -type f -exec cat {} + > /dev/null 2>&1 || true
    done
    t1=$(date +%s)
    elapsed=$((t1 - t0))
    log_success "Cliente '${s_id}' (${total_sz}) residente en RAM Page-Cache en ${elapsed}s."
}

cmd_download() {
    "${SCRIPT_DIR}/download_clients.sh" "$@"
}

cmd_update() {
    local target_id="l2suda-optimizado"
    local check_flag=""

    for arg in "$@"; do
        case "${arg}" in
            --check|-n|--dry-run)
                check_flag="--check"
                ;;
            all)
                target_id="l2suda-optimizado"
                ;;
            -*)
                log_error "Opción no reconocida para update: ${arg}"
                exit 1
                ;;
            *)
                target_id="${arg}"
                ;;
        esac
    done

    local target_dir="${L2_CLIENTS_DIR}/${target_id}"
    if [[ ! -d "${target_dir}" ]]; then
        log_error "No existe el cliente '${target_dir}'."
        exit 1
    fi

    local -a updater_args=(
        --config "${L2_CONFIG_DIR}/servers.json"
        --project-root "${L2_PROJECT_ROOT}"
        --server-id "${target_id}"
    )
    if [[ -n "${check_flag}" ]]; then
        updater_args+=("${check_flag}")
        log_info "Auditando parches disponibles para '${target_id}' (modo solo lectura)..."
    else
        log_info "Sincronizando parches oficiales para '${target_id}' (plan declarativo en servers.json)..."
    fi

    local upd_rc=0
    l2py "${SCRIPT_DIR}/l2_updater.py" "${updater_args[@]}" || upd_rc=$?
    if [[ -z "${check_flag}" ]]; then
        local q_id
        while IFS= read -r q_id; do
            [[ -d "${L2_CLIENTS_DIR}/${q_id}" ]] || continue
            l2py "${SCRIPT_DIR}/qol_overlay.py" apply "${q_id}" || log_warn "QoL de ${q_id} incompleto (falta el pack en downloads/)."
        done < <(l2py "${SCRIPT_DIR}/run_modes.py" profiles "${L2_CONFIG_DIR}/servers.json")
    fi
    return "${upd_rc}"
}

cmd_stop() {
    local target="${1:-all}"
    [[ -z "${target}" ]] && target="all"
    local dualbox_dir
    dualbox_dir="$(dualbox_dir)"
    local killed_any=false

    log_info "Comprobando procesos activos de Lineage 2 (objetivo: ${target})..."

    # Launchers of the target: they are left to clean up by themselves (auth relay, MSN bridge, telemetry,
    # prewarm) once their game exits. Killing them first orphaned all of that.
    local -a launchers=() launcher_files=()
    local slot_f spid sprofile _sslot
    for slot_f in "${dualbox_dir}"/slot_*.pid; do
        [[ -f "${slot_f}" ]] || continue
        read -r spid sprofile _sslot < <(dualbox_read_slot "${slot_f}")
        if ! dualbox_launcher_alive "${spid}"; then
            rm -f "${slot_f}"  # stale: its launcher is gone
            continue
        fi
        if [[ "${target}" == "all" || "${sprofile}" == "${target}" ]]; then
            launchers+=("${spid}")
            launcher_files+=("${slot_f}")
        fi
    done

    local pids pid
    if [[ "${target}" == "all" ]]; then
        pids=$(pgrep -fi '[/\\]L2\.exe([[:space:]]|$)' 2>/dev/null || true)
    else
        pids=$(pgrep -fi "clients/${target}/.*L2\\.exe([[:space:]]|$)" 2>/dev/null || true)
    fi
    for pid in ${pids}; do
        [[ "${pid}" == "$$" || "${pid}" == "${PPID:-0}" ]] && continue
        log_info "Terminando proceso L2 (PID ${pid})..."
        kill -15 "${pid}" 2>/dev/null || true
        killed_any=true
    done
    for pid in ${pids}; do
        [[ "${pid}" == "$$" || "${pid}" == "${PPID:-0}" ]] && continue
        if ! dualbox_wait_gone "${pid}" 5; then
            log_warn "L2 (PID ${pid}) no respondió a SIGTERM; forzando cierre."
            kill -9 "${pid}" 2>/dev/null || true
        fi
    done

    # Stop MSN bridges of THIS project (they can outlive their launcher shell).
    local bridge_pattern="${SCRIPT_DIR}/l2_msn_bridge\\.py"
    if [[ -n "${target}" && "${target}" != "all" ]]; then
        bridge_pattern="${bridge_pattern}.*msn_bridge_${target}\\.log"
    fi
    local bpid
    for bpid in $(pgrep -f "${bridge_pattern}" 2>/dev/null || true); do
        [[ "${bpid}" == "$$" ]] && continue
        log_info "Deteniendo puente MSN (PID ${bpid})..."
        kill -15 "${bpid}" 2>/dev/null || true
        killed_any=true
    done

    # Shutdown only L2-managed wineservers scoped strictly by WINEPREFIX (never global pkill), each with the
    # wineserver of its own runner. Lines: "PREFIX_DIR RUNNER" (runner may be empty).
    local p_dir p_runner ws_bin
    while read -r p_dir p_runner; do
        [[ -n "${p_dir}" ]] || continue
        for p_dir in "${p_dir}" "${p_dir}-wow64"; do
            [[ -d "${p_dir}" && -f "${p_dir}/system.reg" ]] || continue
            if ! ws_bin=$(prefix_wineserver "${p_dir}" "${p_runner}"); then
                log_warn "No hay wineserver para el prefijo $(basename "${p_dir}") (runner '${p_runner:-current}')."
                continue
            fi
            # -k also fails when no server runs for the prefix, which is the usual case: not reported
            if WINEPREFIX="${p_dir}" "${ws_bin}" -k >/dev/null 2>&1; then
                log_info "wineserver detenido limpiamente para prefijo: $(basename "${p_dir}")"
                killed_any=true
            fi
        done
    done < <(python3 -c '
import json, os, sys
cfg_path, root, prefixes, target = sys.argv[1:5]
with open(cfg_path, "r", encoding="utf-8") as f:
    servers = json.load(f).get("servers", {})
if target == "all":
    for s in servers.values():
        if s.get("prefix_dir"):
            print(os.path.join(root, s["prefix_dir"]), s.get("runner", ""))
else:
    print(os.path.join(prefixes, target), servers.get(target, {}).get("runner", ""))
' "${L2_CONFIG_DIR}/servers.json" "${L2_PROJECT_ROOT}" "${L2_PREFIXES_DIR}" "${target}" 2>/dev/null || true)

    local i
    for i in "${!launchers[@]}"; do
        pid="${launchers[$i]}"
        killed_any=true
        if dualbox_wait_gone "${pid}" 5; then
            continue
        fi
        # Its game is gone, so a TERM now reaches the trap at once and runs the launcher's own cleanup.
        log_info "Deteniendo lanzador (PID ${pid})..."
        kill -15 "${pid}" 2>/dev/null || true
        if ! dualbox_wait_gone "${pid}" 5; then
            log_warn "El lanzador (PID ${pid}) no terminó; cerrando sus procesos auxiliares y forzando."
            pkill -15 -P "${pid}" 2>/dev/null || true
            kill -9 "${pid}" 2>/dev/null || true
            local _fpid _rest
            read -r _fpid _rest < <(dualbox_read_slot "${launcher_files[$i]}")
            [[ "${_fpid}" == "${pid}" ]] && rm -f "${launcher_files[$i]}"
        fi
    done

    # Relays left behind by launchers that had to be forced (the last launcher of a prefix normally stops it)
    local relay_f relay_prefix
    for relay_f in "${dualbox_dir}"/relay_*.pid; do
        [[ -f "${relay_f}" ]] || continue
        relay_prefix="${relay_f##*/relay_}"
        relay_prefix="${relay_prefix%.pid}"
        if [[ "${target}" == "all" || "${relay_prefix}" == "${target}" || "${relay_prefix}" == "${target}-wow64" ]]; then
            (
                if command -v flock >/dev/null 2>&1 && ! flock -w 5 8; then
                    log_warn "launch.lock sigue ocupado tras 5 s: se libera el relay sin él."
                fi
                dualbox_relay_release "${dualbox_dir}" "${relay_prefix}"
            ) 8>"${dualbox_dir}/launch.lock"
        fi
    done

    if [[ "${killed_any}" == "true" ]]; then
        log_success "Instancias de Lineage 2 y recursos asociados detenidos correctamente."
    else
        log_info "No hay instancias activas de Lineage 2 para detener."
    fi
}

usage() {
    echo "Uso: $0 {list|doctor|prewarm [server_id]|download <args>|update [id|all] [--check]|setup <server_id>|run <server_id> [--asedio|--wined3d|--mode M] [--lsfg] [--no-vkbasalt] [--mangohud] [--reflex] [--msn] [--ab]|stop [server_id|all]}"
    echo ""
    echo "Comandos:"
    echo "  list                     Lista los servidores y el estado de clientes y prefijos"
    echo "  doctor                   Verifica hardware, controladores y dependencias de ejecución"
    echo "  prewarm [server_id]      Precarga assets del cliente en RAM Page-Cache antes de lanzar"
    echo "  download <args>          Gestiona la descarga y extracción de clientes (download_clients.sh)"
    echo "  update [id|all] [--check] Sincroniza parches oficiales, espeja perfiles preservando QoL y re-parchea D3DDrv.dll"
    echo "  setup <server_id>        Aprovisiona de forma desatendida el prefijo Wine y aplica el fine-tuning"
    echo "  run <server_id> [--lsfg] Lanza el juego con aceleración NVIDIA y DXVK (opcional: --lsfg [--lsfg-mult N] [--no-vkbasalt] [--mangohud] [--reflex] [--msn] [--ab])"
    echo "                           Modos: --asedio (máximos FPS, Option.ini propio), --wined3d (sin Vulkan)"
    echo "  stop [server_id|all]     Detiene limpiamente las instancias de L2 y libera bloqueos dual-box"
    echo ""
}

case "${1:-}" in
    list)      cmd_list ;;
    doctor)    cmd_doctor ;;
    prewarm)   shift; cmd_prewarm "$@" ;;
    download)  shift; cmd_download "$@" ;;
    update)    shift; cmd_update "$@" ;;
    setup)     shift; cmd_setup "$@" ;;
    run)       shift; cmd_run "$@" ;;
    stop|kill) shift; cmd_stop "$@" ;;
    *)         usage ;;
esac
