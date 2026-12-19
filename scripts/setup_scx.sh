#!/usr/bin/env bash
# Helper to diagnose, install, start, and stop sched_ext eBPF CPU schedulers
# (scx_lavd / scx_bpfland) for smoother 1% / 0.1% lows in CPU-bound UE2.5 towns/sieges.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

MODE="dry-run"
SCHED_CHOICE="bpfland"
SERVICE_NAME="scx-l2.service"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run|--check|-n) MODE="dry-run" ;;
        --install)            MODE="install" ;;
        --start)
            MODE="start"
            if [[ $# -ge 2 && "$2" != -* ]]; then
                shift
                SCHED_CHOICE="$1"
            fi
            ;;
        --stop)               MODE="stop" ;;
        --help|-h)
            echo "Uso: $0 [--dry-run | --install | --start [lavd|bpfland] | --stop]"
            echo "  --dry-run          Diagnostica soporte sched_ext y binarios instalados (por defecto)."
            echo "  --install          Instala scx_lavd y scx_bpfland (pacman / dnf / cargo)."
            echo "  --start [sched]    Activa scx_bpfland (default) o scx_lavd vía systemd (${SERVICE_NAME})."
            echo "  --stop             Detiene y deshabilita ${SERVICE_NAME}, volviendo al scheduler EEVDF del kernel."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: $1"
            exit 1
            ;;
    esac
    shift
done

if [[ "${SCHED_CHOICE}" != "bpfland" && "${SCHED_CHOICE}" != "lavd" ]]; then
    log_error "Scheduler inválido: '${SCHED_CHOICE}' (usa 'bpfland' o 'lavd')."
    exit 1
fi

find_scx_bin() {
    local name="$1"
    for cand in "/usr/local/bin/${name}" "/usr/bin/${name}" "/usr/sbin/${name}"; do
        if [[ -x "${cand}" ]]; then
            echo "${cand}"
            return 0
        fi
    done
    if command -v "${name}" >/dev/null 2>&1; then
        command -v "${name}"
        return 0
    fi
    if [[ -x "${HOME}/.cargo/bin/${name}" ]]; then
        echo "${HOME}/.cargo/bin/${name}"
        return 0
    fi
    return 1
}

ensure_modern_rust() {
    export PATH="${HOME}/.cargo/bin:${PATH}"
    local need_rustup=0
    if ! command -v rustc >/dev/null 2>&1 || ! command -v cargo >/dev/null 2>&1; then
        need_rustup=1
    else
        local rustc_ver
        rustc_ver="$(rustc --version 2>/dev/null || true)"
        if ! python3 -c '
import re, sys
m = re.search(r"rustc\s+(\d+)\.(\d+)(?:\.(\d+))?", sys.argv[1])
if not m:
    sys.exit(1)
ver = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
sys.exit(0 if ver >= (1, 91, 0) else 1)
' "${rustc_ver}"; then
            log_warn "rustc detectado es demasiado antiguo (${rustc_ver:-desconocido}; scx >= 1.1.5 requiere >= 1.91.0)."
            need_rustup=1
        fi
    fi

    if [[ "${need_rustup}" == "1" ]]; then
        if command -v rustup >/dev/null 2>&1; then
            log_info "Actualizando toolchain Rust stable vía rustup..."
            rustup toolchain install stable
            rustup default stable
        else
            log_info "Instalando Rust stable moderno vía rustup en ${HOME}/.cargo/bin..."
            curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --default-toolchain stable
        fi
        export PATH="${HOME}/.cargo/bin:${PATH}"
    fi
    log_info "Toolchain activo: $(rustc --version) / $(cargo --version)"
}

show_status() {
    echo -e "${C_CYAN}=== DIAGNÓSTICO SCHED_EXT (CPU SCHEDULER) ===${C_RESET}\n"
    echo "Kernel actual: $(uname -r)"
    if [[ -r /sys/kernel/sched_ext/state ]]; then
        local scx_state scx_ops=""
        scx_state="$(cat /sys/kernel/sched_ext/state 2>/dev/null || echo 'unknown')"
        [[ -r /sys/kernel/sched_ext/root/ops ]] && scx_ops="$(cat /sys/kernel/sched_ext/root/ops 2>/dev/null || true)"
        if [[ "${scx_state}" == "enabled" ]]; then
            log_success "sched_ext activo: state=${scx_state}${scx_ops:+ (ops=${scx_ops})}"
        else
            log_info "sched_ext soportado por kernel: state=${scx_state} (fallback EEVDF)"
        fi
    else
        log_warn "/sys/kernel/sched_ext no está disponible (requiere Linux >= 6.12 con CONFIG_SCHED_CLASS_EXT=y)."
    fi

    local b_lavd b_bpf
    if b_lavd=$(find_scx_bin scx_lavd); then
        log_success "scx_lavd encontrado: ${b_lavd}"
    else
        log_warn "scx_lavd no instalado."
    fi
    if b_bpf=$(find_scx_bin scx_bpfland); then
        log_success "scx_bpfland encontrado: ${b_bpf}"
    else
        log_warn "scx_bpfland no instalado."
    fi

    echo ""
    if command -v pacman >/dev/null 2>&1; then
        echo "Comando sugerido (Arch / CachyOS / SteamOS): sudo pacman -S --needed scx-scheds"
    elif command -v dnf >/dev/null 2>&1; then
        echo "Comando sugerido (Fedora): sudo dnf install -y scx-scheds"
    else
        echo "Comando sugerido (Ubuntu / Mint / Debian): $0 --install"
        echo "  (Instala deps BPF + clang-20/19 + rustup y compila scx_lavd + scx_bpfland desde monorepo sched-ext/scx para kernel $(uname -r))"
    fi
}

case "${MODE}" in
    dry-run)
        show_status
        echo ""
        log_info "Modo DRY-RUN (sin cambios en el sistema). Para activar tras instalar:"
        echo "  $0 --start bpfland    # Recomendado en Intel híbrido / desktop mixto"
        echo "  $0 --start lavd       # Alternativa estilo SteamOS (virtual deadlines)"
        echo "  $0 --stop             # Rollback instantáneo a EEVDF"
        exit 0
        ;;
    install)
        if [[ ! -d /sys/kernel/sched_ext ]]; then
            log_error "Este kernel ($(uname -r)) no expone /sys/kernel/sched_ext."
            exit 1
        fi
        if command -v pacman >/dev/null 2>&1; then
            log_info "Instalando scx-scheds vía pacman..."
            sudo pacman -S --needed scx-scheds
        elif command -v dnf >/dev/null 2>&1; then
            log_info "Instalando scx-scheds vía dnf..."
            sudo dnf install -y scx-scheds
        elif command -v apt-get >/dev/null 2>&1; then
            log_info "Instalando dependencias de compilación BPF/Rust..."
            sudo apt-get update || log_warn "apt-get update reportó avisos en repos de terceros; continuando..."
            sudo apt-get install -y libbpf-dev libelf-dev zlib1g-dev pkg-config build-essential curl git
            sudo apt-get install -y clang-20 llvm-20 || sudo apt-get install -y clang-19 llvm-19
            ensure_modern_rust
            mkdir -p "${HOME}/.cargo/bin"

            BPF_CLANG_BIN="$(command -v clang-20 || command -v clang-19 || true)"
            BPF_STRIP_BIN="$(command -v llvm-strip-20 || command -v llvm-strip-19 || command -v llvm-strip || true)"
            if [[ -z "${BPF_CLANG_BIN}" ]]; then
                log_error "Se requiere clang-20 o clang-19 para compilar BPF __arena en Linux $(uname -r)."
                exit 1
            fi

            _SCX_BUILD_TMP="$(mktemp -d)"
            trap 'rm -rf "${_SCX_BUILD_TMP:-}"' EXIT
            mkdir -p "${_SCX_BUILD_TMP}/bin"
            ln -sf "${BPF_CLANG_BIN}" "${_SCX_BUILD_TMP}/bin/clang"
            [[ -n "${BPF_STRIP_BIN}" ]] && ln -sf "${BPF_STRIP_BIN}" "${_SCX_BUILD_TMP}/bin/llvm-strip"
            export PATH="${_SCX_BUILD_TMP}/bin:${PATH}"
            export BPF_CLANG="${BPF_CLANG_BIN}"
            export CLANG="${BPF_CLANG_BIN}"

            log_info "Compilando scx_lavd y scx_bpfland desde monorepo sched-ext/scx con ${BPF_CLANG_BIN}..."
            git clone --depth 1 https://github.com/sched-ext/scx.git "${_SCX_BUILD_TMP}/scx"
            (
                cd "${_SCX_BUILD_TMP}/scx"
                cargo build --release -p scx_lavd -p scx_bpfland
            )
            for bin in scx_lavd scx_bpfland; do
                if [[ -x "${_SCX_BUILD_TMP}/scx/target/release/${bin}" ]]; then
                    install -m 755 "${_SCX_BUILD_TMP}/scx/target/release/${bin}" "${HOME}/.cargo/bin/${bin}"
                    sudo install -m 755 "${_SCX_BUILD_TMP}/scx/target/release/${bin}" "/usr/local/bin/${bin}"
                fi
            done
        else
            log_error "Gestor de paquetes no soportado automáticamente. Instala 'scx-scheds' o usa 'cargo install scx_lavd scx_bpfland'."
            exit 1
        fi
        log_success "Instalación de sched_ext completada."
        show_status
        ;;
    start)
        if [[ ! -d /sys/kernel/sched_ext ]]; then
            log_error "Este kernel ($(uname -r)) no soporta /sys/kernel/sched_ext."
            exit 1
        fi
        target_bin="$(find_scx_bin "scx_${SCHED_CHOICE}" || true)"
        if [[ -z "${target_bin}" ]]; then
            log_error "No se encontró scx_${SCHED_CHOICE}. Ejecuta primero: $0 --install"
            exit 1
        fi
        exec_args="${target_bin}"
        if [[ "${SCHED_CHOICE}" == "lavd" ]]; then
            exec_args="${target_bin} --performance"
        fi
        log_info "Configurando ${SERVICE_NAME} -> ${exec_args}"
        sudo tee "${SERVICE_FILE}" >/dev/null <<EOF
[Unit]
Description=L2 Linux Core sched_ext scheduler (${SCHED_CHOICE})
After=multi-user.target

[Service]
Type=simple
ExecStart=${exec_args}
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF
        sudo systemctl daemon-reload
        sudo systemctl enable "${SERVICE_NAME}"
        sudo systemctl restart "${SERVICE_NAME}"
        sleep 1
        scx_state="$(cat /sys/kernel/sched_ext/state 2>/dev/null || echo 'unknown')"
        scx_ops="$(cat /sys/kernel/sched_ext/root/ops 2>/dev/null || echo '')"
        if [[ "${scx_state}" == "enabled" && "${scx_ops}" == *"${SCHED_CHOICE}"* ]]; then
            log_success "sched_ext activo: state=${scx_state} (ops=${scx_ops})"
        elif [[ "${scx_state}" == "enabled" ]]; then
            log_error "sched_ext activo pero con otro scheduler: ops=${scx_ops} (esperado: *${SCHED_CHOICE}*)."
            exit 1
        else
            log_error "sched_ext no quedó activo (state=${scx_state}). Revisa: journalctl -u ${SERVICE_NAME} -n 30"
            exit 1
        fi
        ;;
    stop)
        if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files "${SERVICE_NAME}" >/dev/null 2>&1; then
            sudo systemctl disable --now "${SERVICE_NAME}" 2>/dev/null || true
            sudo rm -f "${SERVICE_FILE}"
            sudo systemctl daemon-reload
        fi
        sudo pkill -TERM -x scx_lavd 2>/dev/null || true
        sudo pkill -TERM -x scx_bpfland 2>/dev/null || true
        sleep 0.5
        scx_state="$(cat /sys/kernel/sched_ext/state 2>/dev/null || echo 'unknown')"
        log_success "sched_ext detenido (state=${scx_state}, kernel de vuelta en EEVDF)."
        ;;
esac
