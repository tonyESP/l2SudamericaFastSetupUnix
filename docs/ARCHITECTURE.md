# Arquitectura del Sistema de Ejecución y Automatización de L2

Este documento describe la arquitectura de software, aislamiento y ejecución desatendida desarrollada para ejecutar los perfiles declarativos de **Lineage 2 Interlude (Sudamérica)** sobre Linux: dos clientes (`l2suda-optimizado`, `l2suda-optimizado-plus`) y modos de arranque que se superponen a ellos (`--asedio`, `--wined3d`; `modes` en `servers.json`). Para el detalle del stack moderno (`DXVK v3.2.1` + `NTSYNC` + `lsfg-vk` WoW64), consulta [`MODERN_STACK_GUIDE.md`](MODERN_STACK_GUIDE.md).

---

## 1. Diagrama de Aislamiento y Componentes

Para permitir perfiles gráficos, QoL y pruebas de sandbox sin conflictos de configuración, DLLs o archivos de registro, se aplica un modelo de **prefijos Wine aislados por perfil**:

```text
<raíz del repo>/
│
├── config/
│   ├── servers.json              <── Perfiles (2 clientes), modos de arranque, qol_overlay y updater
│   ├── downloads.json            <── Paridad 1:1 con servers.json (orígenes/mirrors)
│   ├── dxvk*.conf.template       <── Plantillas DXVK v3.2.1 (diario y asedio)
│   ├── Option*.ini.template      <── Plantillas UE2.5 (diario y asedio)
│   └── vkBasalt.conf.template    <── Cadena de post-procesado 32-bit y 64-bit WoW64
│
├── scripts/
│   ├── l2_ctl.sh                 <── CLI central (setup, run, stop, update, doctor)
│   ├── env.sh                    <── Variables de GPU NVIDIA y paths globales
│   ├── patch_option_ini.py       <── Crash-guard atómico e idempotente de Option.ini
│   ├── provision_prefix.sh       <── Generador desatendido de Wineprefix (win32 / --wow64)
│   ├── setup_runner.sh           <── Descarga e instala Kron4ek wine-11.22-staging-amd64
│   ├── setup_dxvk.sh             <── Descarga y despliega DXVK v3.2.1 32-bit
│   ├── setup_lsfg.sh             <── Instala lsfg-vk v1.0.0/v2.0.0 implícito + runner WoW64 puro
│   ├── setup_scx.sh              <── Instala/activa sched_ext (scx_lavd / scx_bpfland, clang-20 + rustup)
│   ├── setup_sys_tuning.sh       <── Perfil sysctl reversible (BBR/FQ/TCP/VM + split_lock_mitigate=0)
│   ├── setup_vkbasalt.sh         <── Compila vkBasalt 64-bit parcheado + clona shaders + xdg32/xdg64
│   ├── setup_mangohud.sh         <── Instala MangoHud v0.8.4 local (sin sudo) + manifiestos xdg
│   ├── adapt_display.py          <── Ajusta Option.ini/dxvk.conf a resolución/Hz (--borderless en Deck)
│   ├── enable_ntsync_hwe.sh      <── Helper para kernel HWE >= 6.14 (/dev/ntsync)
│   ├── l2_updater.py             <── Updater inteligente atómico y multi-perfil
│   ├── l2_auth_proxy.py          <── Relay TCP (límite 64 conns, sin timeout de inactividad por defecto)
│   ├── run_modes.py              <── Modos de arranque y slots de Option.ini por modo
│   ├── qol_overlay.py            <── Mapa de catacumbas declarado (MD5 fijado, oficial en .official)
│   ├── lib/lsfg_common.sh        <── Descubrimiento compartido de Lossless.dll
│   ├── lib/dualbox.sh            <── Slots dual-box, relay por prefijo, launch.lock
│   ├── lib/wine_sync.sh          <── ntsync/esync/fsync según lo que soporta el runner
│   └── apply_tuning.sh           <── Inyector de plantillas externas (ban-safe)
│
├── tools/
│   ├── runners/                  <── Kron4ek wine-11.22-staging-amd64 y *-wow64
│   ├── dxvk_32/                  <── d3d9.dll y dxgi.dll (DXVK v3.2.1)
│   ├── mangohud/xdg/             <── Capa implícita MangoHud v0.8.4 (prioridad sobre sistema)
│   ├── lsfg_vk/xdg/              <── Capa implícita lsfg-vk v1.0.0 (gitignored)
│   ├── patches/                  <── Parches de texto versionados (vkbasalt-lsfg-compat.patch)
│   └── shims/                    <── l2_auth_redir.c (binarios .so locales, gitignored)
│
├── prefixes/                     <── Prefijos Wine aislados (<id> y <id>-wow64)
└── clients/                      <── Clientes (l2suda-optimizado, l2suda-optimizado-plus)
```

---

## 2. Pipeline Gráfico y Aceleración por Hardware

El equipo cuenta con una arquitectura híbrida Intel TigerLake + NVIDIA T1200 Laptop GPU. Para garantizar que el cliente corra sobre la GPU dedicada sin requerir intervención manual:

```bash
# Variables inyectadas automáticamente por scripts/env.sh:
# (Solo se exportan en hosts NVIDIA o con L2_FORCE_NVIDIA=1; seguro en AMD RADV / Intel Mesa / SteamOS)
export __NV_PRIME_RENDER_OFFLOAD=1
export __VK_LAYER_NV_optimus=NVIDIA_only
export DXVK_LOG_LEVEL=error
export DXVK_STATE_CACHE=1
export DXVK_STATE_CACHE_PATH="${L2_PROJECT_ROOT}/tools/dxvk_cache"
```

1. **DirectX 9**: El ejecutable original `L2.exe` emite llamadas Direct3D 9.
2. **DXVK `v3.2.1`**: Intercepta `d3d9.dll` y compila shaders y estados a Vulkan (`Graphics Pipeline Library`).
3. **Capas implícitas (`XDG_DATA_DIRS`)**: el orden obligatorio es `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (`DXVK -> vkBasalt 64-bit -> lsfg-vk -> MangoHud v0.8.4 -> ICD`), anteponiendo `mangohud/xdg`, luego `lsfg_vk/xdg` y por último `vkbasalt/xdg64` (o `vkbasalt/xdg32` en 32-bit) en `scripts/l2_ctl.sh`. `vkBasalt` usa `tools/patches/vkbasalt-lsfg-compat.patch` para no romper el dispositivo compute-only de `lsfg-vk` (toggle en vivo con la flecha derecha `Right` o `--no-vkbasalt`).
4. **Sincronización NT**: `l2_ctl.sh` elige según lo que el runner soporta de verdad (`scripts/lib/wine_sync.sh`, leído de sus binarios): `/dev/ntsync` con `wine-11.22-staging` (que no trae esync/fsync), fsync/esync con runners GE. Si nada aplica, lo avisa (sincronización lenta en el wineserver).

---

## 3. Principio de Aprovisionamiento Desatendido

```bash
./scripts/l2_ctl.sh setup <server_id>
```

Pasos ejecutados de forma automática:
1. Comprueba el runner declarado en `config/servers.json` (`wine-11.22-staging-amd64`), con fallback a `current` o `wine` del sistema.
2. Inicializa el `WINEPREFIX` en `prefixes/<server_id>` (el prefijo WoW64 para `--lsfg`, `prefixes/<server_id>-wow64`, lo crea `./scripts/provision_prefix.sh <server_id> --wow64`).
3. Instala silenciosamente `corefonts`, `tahoma`, `d3dx9`, `vcrun2008`, `msxml4` (o, en el prefijo WoW64, los reutiliza desde el prefijo base).
4. Aplica ratón lineal 1:1, escribe `UseTakeFocus=N` y desactiva los diálogos de crash con `wine reg add`, e inyecta `dxvk.conf`.
