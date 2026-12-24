#!/usr/bin/env bash
# shellcheck disable=SC2154,SC2034  # reads and sets cmd_run's locals (bash dynamic scope)
# Implicit Vulkan layers of `l2_ctl.sh run` (MangoHud, lsfg-vk, vkBasalt) in the mandatory order. Called from
# cmd_run: reads its locals (opt_*, cli_*, use_lsfg, lsfg_ver...) and may append to its launch_prefix.

run_setup_vulkan_layers() {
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
}
