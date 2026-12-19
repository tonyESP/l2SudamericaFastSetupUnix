#!/usr/bin/env bash
# Safe helper to enable native Linux NTSYNC (/dev/ntsync) via Ubuntu 24.04 HWE kernel
# on Linux Mint 22.x / Ubuntu 24.04 (noble) hosts, verifying NVIDIA DKMS rebuild.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

MODE="dry-run"
for arg in "$@"; do
    case "${arg}" in
        --dry-run|-n) MODE="dry-run" ;;
        --apply)      MODE="apply" ;;
        --help|-h)
            echo "Uso: $0 [--dry-run | --apply]"
            echo "  --dry-run   Diagnostica compatibilidad HWE/NTSYNC/DKMS sin modificar el sistema (por defecto)."
            echo "  --apply     Instala linux-generic-hwe-24.04, habilita el módulo ntsync y valida DKMS NVIDIA."
            exit 0
            ;;
        *)
            log_error "Opción no reconocida: ${arg} (usa --dry-run o --apply)"
            exit 1
            ;;
    esac
done

echo -e "${C_CYAN}=== DIAGNÓSTICO NTSYNC / KERNEL HWE ===${C_RESET}\n"

OS_NAME="$(grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null | cut -d= -f2 | tr -d '"' || echo 'Desconocido')"
UBUNTU_CODENAME="$(grep '^UBUNTU_CODENAME=' /etc/os-release 2>/dev/null | cut -d= -f2 | tr -d '"' || true)"
[[ -z "${UBUNTU_CODENAME}" ]] && UBUNTU_CODENAME="$(grep '^VERSION_CODENAME=' /etc/os-release 2>/dev/null | cut -d= -f2 | tr -d '"' || echo 'Desconocido')"
CURRENT_KERNEL="$(uname -r)"

echo "Sistema Operativo: ${OS_NAME} (base: ${UBUNTU_CODENAME})"
echo "Kernel actual:     ${CURRENT_KERNEL}"

if [[ -r /dev/ntsync ]]; then
    log_success "NTSYNC ya está activo (/dev/ntsync disponible)."
    if [[ "${MODE}" == "dry-run" ]]; then
        echo "No es necesario cambiar de kernel."
    fi
else
    log_warn "/dev/ntsync no existe en el kernel actual (${CURRENT_KERNEL})."
fi

echo ""
echo "Paquete objetivo:  linux-generic-hwe-24.04"
if command -v apt-cache >/dev/null 2>&1; then
    apt-cache policy linux-generic-hwe-24.04 2>/dev/null | sed 's/^/  /' || true
fi

echo ""
echo "Estado actual de DKMS (dkms status):"
if command -v dkms >/dev/null 2>&1; then
    dkms status 2>/dev/null | sed 's/^/  /' || echo "  (sin módulos DKMS registrados)"
else
    echo "  (comando dkms no disponible)"
fi

if [[ "${UBUNTU_CODENAME}" != "noble" ]]; then
    log_warn "Este helper está validado para Ubuntu 24.04 / Linux Mint 22.x (noble). Detectado: ${UBUNTU_CODENAME}."
    if [[ "${MODE}" == "apply" ]]; then
        log_error "Abortando --apply por seguridad en base no verificada."
        exit 1
    fi
fi

if [[ "${MODE}" == "dry-run" ]]; then
    echo ""
    log_info "Modo DRY-RUN (ningún cambio realizado). Al ejecutar con --apply se realizará:"
    echo "  1. sudo apt-get update && sudo apt-get install -y linux-generic-hwe-24.04"
    echo "  2. echo 'ntsync' | sudo tee /etc/modules-load.d/ntsync.conf"
    echo "  3. sudo modprobe ntsync || true (se activará completamente al reiniciar)"
    echo "  4. Validación de 'dkms status' para confirmar compilación del módulo nvidia en el kernel HWE"
    echo "  5. Recordatorio: conserva el kernel ${CURRENT_KERNEL} como entrada de respaldo en GRUB."
    exit 0
fi

log_info "Instalando kernel HWE (linux-generic-hwe-24.04)..."
if ! sudo apt-get update; then
    log_warn "apt-get update reportó errores en algún repositorio de terceros (ej. clave GPG externa); continuando con los repos oficiales de Ubuntu..."
fi
sudo apt-get install -y linux-generic-hwe-24.04

log_info "Configurando carga automática del módulo ntsync..."
echo "ntsync" | sudo tee /etc/modules-load.d/ntsync.conf >/dev/null
sudo modprobe ntsync 2>/dev/null || true

NEW_KERNEL="$(dpkg-query -W -f='${Status}\t${Package}\n' 'linux-image-*-generic' 2>/dev/null | awk '$1=="install" && $3=="installed" {print $4}' | sed -E 's/^linux-image-(unsigned-)?//' | sort -Vu | tail -n 1 || true)"
echo ""
log_info "Validando compilación DKMS para el nuevo kernel (${NEW_KERNEL:-desconocido})..."
DKMS_OUT="$(dkms status 2>/dev/null || true)"
echo "${DKMS_OUT}" | sed 's/^/  /'

if [[ -n "${NEW_KERNEL}" ]] && echo "${DKMS_OUT}" | grep -qE "nvidia.*, ${NEW_KERNEL}.*installed"; then
    log_success "Módulo NVIDIA DKMS compilado correctamente para ${NEW_KERNEL}."
    log_success "Listo para reiniciar. Mantén el kernel ${CURRENT_KERNEL} como fallback en GRUB si lo necesitas."
else
    log_error "No se detectó el módulo NVIDIA DKMS instalado para ${NEW_KERNEL:-el nuevo kernel}."
    log_error "NO reinicies a ciegas: revisa /var/lib/dkms/nvidia/*/build/make.log o ejecuta 'sudo dkms autoinstall -k ${NEW_KERNEL}'."
    exit 1
fi
