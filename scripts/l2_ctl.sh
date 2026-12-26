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
# shellcheck source=lib/run_args.sh
source "${SCRIPT_DIR}/lib/run_args.sh"
# shellcheck source=lib/run_cleanup.sh
source "${SCRIPT_DIR}/lib/run_cleanup.sh"
# shellcheck source=lib/run_net.sh
source "${SCRIPT_DIR}/lib/run_net.sh"
# shellcheck source=lib/run_layers.sh
source "${SCRIPT_DIR}/lib/run_layers.sh"
# shellcheck source=lib/run_items.sh
source "${SCRIPT_DIR}/lib/run_items.sh"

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
    local rows _rc=0
    rows=$(l2py "${SCRIPT_DIR}/l2config.py" --servers-json "${L2_CONFIG_DIR}/servers.json" \
        rows chronicle rates.exp client_dir executable prefix_dir) || _rc=$?
    if (( _rc != 0 )); then
        log_error "config/servers.json no es válido (errores arriba; ./scripts/l2config.py validate)."
        return 1
    fi
    printf '%-24s %-14s %-10s %-11s %s\n' "ID" "CRONICA" "RATES" "CLIENTE" "PREFIJO"
    printf '%s\n' "--------------------------------------------------------------------------"
    # icon and text apart: printf pads by bytes, and an emoji is 3 bytes but 2 columns
    local s_id chronicle rates client_dir exe prefix_dir c_icon c_text p_icon p_text
    while IFS=$'\x1f' read -r s_id chronicle rates client_dir exe prefix_dir; do
        [[ -n "${s_id}" ]] || continue
        c_icon="❌" c_text="Falta"
        if [[ -f "${L2_PROJECT_ROOT}/${client_dir}/${exe}" || -f "${L2_PROJECT_ROOT}/${client_dir}/system/l2.exe" ]]; then
            c_icon="✅" c_text="OK"
        fi
        p_icon="❌" p_text="No inic."
        if [[ -n "${prefix_dir}" && -f "${L2_PROJECT_ROOT}/${prefix_dir}/system.reg" ]]; then
            p_icon="✅" p_text="Listo"
        fi
        printf '%-24s %-14s %-10s %s %-8s %s %s\n' "${s_id}" "${chronicle:-N/A}" "${rates:-N/A}" \
            "${c_icon}" "${c_text}" "${p_icon}" "${p_text}"
    done <<< "${rows}"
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
        local vk_summary
        vk_summary=$(vulkaninfo --summary 2>/dev/null || true)
        gpu_name=$(grep -m1 "deviceName" <<< "${vk_summary}" | sed 's/.*deviceName[[:space:]]*=[[:space:]]*//' || true)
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
        local vk_summary
        vk_summary=$(vulkaninfo --summary 2>/dev/null || true)
        vk_ver=$(grep -m1 "Vulkan Instance Version" <<< "${vk_summary}" | awk '{print $NF}' || true)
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
        if grep -qw gamemode <<< "$(id -nG 2>/dev/null)" || ( [[ -n "${cur_user}" ]] && getent group gamemode 2>/dev/null | awk -F: -v u="${cur_user}" '{n=split($4,a,","); for(i=1;i<=n;i++) if(a[i]==u) found=1} END{exit !found}' ); then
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
        printf '    %s\n' "${vg_out//$'\n'/$'\n'    }"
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

    # l2items: catálogo y permiso de captura
    echo -n "Objetos y recetas (l2items): "
    if [[ ! -f "${L2_PROJECT_ROOT}/data/l2items/catalog.json" ]]; then
        echo -e "${C_YELLOW}Sin catálogo (./scripts/l2_ctl.sh items catalog)${C_RESET}"
    elif "${SCRIPT_DIR}/setup_items_capture.sh" --check >/dev/null 2>&1; then
        echo -e "${C_GREEN}Catálogo y captura listos${C_RESET}"
    else
        echo -e "${C_YELLOW}Catálogo listo; captura sin permiso (./scripts/l2_ctl.sh items setup)${C_RESET}"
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
    local cli_no_items=0
    local cli_ab=0
    local cli_mangohud=0
    local cli_mode=""
    run_parse_args "$@"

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
    local opt_nv_cache="" opt_gamemode="" opt_cpu_pinning="" opt_tcp_nodelay="" opt_ram_prewarm="" opt_vkbasalt="" opt_lsfg=""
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
            nvidia_shader_cache) opt_nv_cache="${_cfg_val}" ;;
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
    _L2_RUN_LOG=""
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

        run_start_auth_relay

        run_start_msn_bridge
        _L2_IN_LAUNCH_LOCK=0
    } 9>"${_dualbox_dir}/launch.lock"

    run_start_net_sampler

    run_start_items "${cli_no_items}"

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
    # NVIDIA driver shader cache on disk (GL and Vulkan drivers honour __GL_SHADER_DISK_CACHE*); AF 16x only for
    # WineD3D: under DXVK anisotropic filtering comes from dxvk.conf (d3d9.samplerAnisotropy)
    if [[ "${opt_nv_cache}" == "1" ]]; then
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

    run_setup_vulkan_layers

    local run_log="${L2_LOGS_DIR}/last_run_${s_id}.log"
    _L2_RUN_LOG="${run_log}"  # cleanup_run records the session from it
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

    # The l2items service ends by itself after the last game; `stop all` ends it now.
    if [[ "${target}" == "all" ]]; then
        items_cli stop || true
    fi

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
    # wineserver of its own runner (the profile's, else default_runner, as the launcher resolves it).
    # A broken servers.json must not stop `stop` from closing the games: it only skips this step.
    local cfg_rows=""
    if ! cfg_rows=$(l2py "${SCRIPT_DIR}/l2config.py" --servers-json "${L2_CONFIG_DIR}/servers.json" \
            rows prefix_dir runner); then
        log_warn "servers.json no es válido: no se detienen los wineserver de sus prefijos (./scripts/l2config.py validate)."
        cfg_rows=""
    fi
    local s_id p_rel p_dir p_runner ws_bin
    while IFS=$'\x1f' read -r s_id p_rel p_runner; do
        [[ -n "${s_id}" && -n "${p_rel}" ]] || continue
        [[ "${target}" == "all" || "${target}" == "${s_id}" ]] || continue
        for p_dir in "${L2_PROJECT_ROOT}/${p_rel}" "${L2_PROJECT_ROOT}/${p_rel}-wow64"; do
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
    done <<< "${cfg_rows}"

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
    echo "Uso: $0 {list|doctor|prewarm [server_id]|download <args>|update [id|all] [--check]|setup <server_id>|run <server_id> [--asedio|--wined3d|--mode M] [--lsfg] [--no-vkbasalt] [--mangohud] [--reflex] [--msn] [--ab] [--no-items]|stop [server_id|all]|stats [--limit N]|items [open|inv|craft|status|catalog|setup|stop]}"
    echo ""
    echo "Comandos:"
    echo "  list                     Lista los servidores y el estado de clientes y prefijos"
    echo "  doctor                   Verifica hardware, controladores y dependencias de ejecución"
    echo "  prewarm [server_id]      Precarga assets del cliente en RAM Page-Cache antes de lanzar"
    echo "  download <args>          Gestiona la descarga y extracción de clientes (download_clients.sh)"
    echo "  update [id|all] [--check] Sincroniza parches oficiales, espeja perfiles preservando QoL y re-parchea D3DDrv.dll"
    echo "  setup <server_id>        Aprovisiona de forma desatendida el prefijo Wine y aplica el fine-tuning"
    echo "  run <server_id> [--lsfg] Lanza el juego con aceleración NVIDIA y DXVK (opcional: --lsfg [--lsfg-mult N] [--no-vkbasalt] [--mangohud] [--reflex] [--msn] [--ab] [--no-items])"
    echo "                           Modos: --asedio (máximos FPS, Option.ini propio), --wined3d (sin Vulkan)"
    echo "  stop [server_id|all]     Detiene limpiamente las instancias de L2 y libera bloqueos dual-box"
    echo "  stats [--limit N]        Sesiones registradas al cerrar el juego: duración, RTT, salidas con fallo"
    echo "  items [comando]          Inventario, almacén y recetas (web local http://127.0.0.1:7781): open | inv [pj] | craft \"receta\" -n N [--exitos] | status | catalog | setup | stop"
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
    stats)     shift; l2py "${SCRIPT_DIR}/l2_stats.py" summary "$@" ;;
    items)     shift; cmd_items "$@" ;;
    *)         usage ;;
esac
