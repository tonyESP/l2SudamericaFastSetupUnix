#!/usr/bin/env bash
# ==============================================================================
# Lineage 2 Transatlantic Relay - VPS Provisioning Script (São Paulo)
# ==============================================================================
# Directiva de Ingeniería:
# Despliega WireGuard con BBR y enrutamiento optimizado (Split-Tunneling)
# exclusivamente para el tráfico de L2 Sudamérica (45.235.99.29).
# ==============================================================================
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "[-] Este script debe ejecutarse como root en el VPS (sudo ./setup_vps.sh)" >&2
    exit 1
fi

FORCE=0
if [[ "${1:-}" == "--force" ]]; then
    FORCE=1
fi

GAME_SERVER_IP="45.235.99.29"

if [[ -f /etc/wireguard/wg0.conf && "${FORCE}" == "0" ]]; then
    echo "[-] /etc/wireguard/wg0.conf ya existe. Usa --force si deseas regenerar claves y sobrescribirlo." >&2
    exit 1
fi

echo "[+] Paso 1: Instalando dependencias (wireguard, iptables)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq wireguard iptables curl

echo "[+] Paso 2: Optimizando kernel de red (BBR + IP Forwarding)..."
cat << 'EOF' > /etc/sysctl.d/99-l2-relay.conf
net.ipv4.ip_forward = 1
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_slow_start_after_idle = 0
EOF
sysctl -p /etc/sysctl.d/99-l2-relay.conf > /dev/null

echo "[+] Paso 3: Detectando interfaz de red y dirección IP pública..."
PRIMARY_IFACE=$(ip -4 route show default | awk '{print $5}' | head -n 1)
if [[ -z "${PRIMARY_IFACE}" ]]; then
    PRIMARY_IFACE=$(ip link show | grep -E "^[0-9]+: (eth|ens|enp)" | head -n 1 | awk -F': ' '{print $2}')
fi
if [[ ! "${PRIMARY_IFACE}" =~ ^[a-zA-Z0-9._-]+$ ]]; then
    echo "[-] Interfaz de red inválida o no detectada: '${PRIMARY_IFACE}'" >&2
    exit 1
fi
PUBLIC_IP=$(curl -4 -s --connect-timeout 5 https://api.ipify.org || curl -4 -s --connect-timeout 5 https://icanhazip.com || true)
PUBLIC_IP="${PUBLIC_IP//[[:space:]]/}"
if [[ ! "${PUBLIC_IP}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
    echo "[-] No se pudo detectar una IP pública IPv4 válida: '${PUBLIC_IP}'" >&2
    exit 1
fi

echo "    -> Interfaz primaria: ${PRIMARY_IFACE}"
echo "    -> IP pública detectada: ${PUBLIC_IP}"

echo "[+] Paso 4: Generando claves criptográficas de WireGuard..."
umask 077
mkdir -p /etc/wireguard
chmod 700 /etc/wireguard

SERVER_PRIVKEY=$(wg genkey)
SERVER_PUBKEY=$(echo "${SERVER_PRIVKEY}" | wg pubkey)

CLIENT_PRIVKEY=$(wg genkey)
CLIENT_PUBKEY=$(echo "${CLIENT_PRIVKEY}" | wg pubkey)
PRESHARED_KEY=$(wg genpsk)

echo "[+] Paso 5: Escribiendo configuración del servidor /etc/wireguard/wg0.conf..."
cat << EOF > /etc/wireguard/wg0.conf
[Interface]
Address = 10.66.66.1/24
ListenPort = 51820
PrivateKey = ${SERVER_PRIVKEY}
PostUp = iptables -A FORWARD -i wg0 -s 10.66.66.2/32 -d ${GAME_SERVER_IP}/32 -j ACCEPT; iptables -A FORWARD -o wg0 -d 10.66.66.2/32 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT; iptables -A FORWARD -i wg0 -j DROP; iptables -t nat -A POSTROUTING -s 10.66.66.2/32 -d ${GAME_SERVER_IP}/32 -o ${PRIMARY_IFACE} -j MASQUERADE
PostDown = iptables -D FORWARD -i wg0 -s 10.66.66.2/32 -d ${GAME_SERVER_IP}/32 -j ACCEPT; iptables -D FORWARD -o wg0 -d 10.66.66.2/32 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT; iptables -D FORWARD -i wg0 -j DROP; iptables -t nat -D POSTROUTING -s 10.66.66.2/32 -d ${GAME_SERVER_IP}/32 -o ${PRIMARY_IFACE} -j MASQUERADE

[Peer]
PublicKey = ${CLIENT_PUBKEY}
PresharedKey = ${PRESHARED_KEY}
AllowedIPs = 10.66.66.2/32
EOF

systemctl enable wg-quick@wg0 > /dev/null 2>&1 || true
systemctl restart wg-quick@wg0

echo "[+] Paso 6: Generando archivo de configuración del cliente..."
CLIENT_CONF="/root/wg-l2suda.conf"
cat << EOF > "${CLIENT_CONF}"
[Interface]
PrivateKey = ${CLIENT_PRIVKEY}
Address = 10.66.66.2/24

[Peer]
PublicKey = ${SERVER_PUBKEY}
PresharedKey = ${PRESHARED_KEY}
Endpoint = ${PUBLIC_IP}:51820
# Split-Tunnel: SOLO enruta el GameServer de L2 Sudamérica y el túnel
AllowedIPs = ${GAME_SERVER_IP}/32, 10.66.66.1/32
PersistentKeepalive = 25
EOF
chmod 600 "${CLIENT_CONF}"

echo ""
echo "=============================================================================="
echo " [OK] RELAY DE SÃO PAULO LISTO Y OPERATIVO"
echo "=============================================================================="
echo "La clave privada NO se imprime por stdout por seguridad."
echo "Descarga el archivo vía SCP a tu portátil y protege sus permisos:"
echo "  scp root@${PUBLIC_IP}:${CLIENT_CONF} <ruta_repo>/config/relay/wg-l2suda.conf"
echo "  chmod 600 <ruta_repo>/config/relay/wg-l2suda.conf"
echo "Después elimina la copia temporal en el VPS:"
echo "  shred -u ${CLIENT_CONF}"
echo "=============================================================================="
