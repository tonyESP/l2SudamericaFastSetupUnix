# L2 Linux Core — Lineage 2 Interlude (Sudamérica) Reproducible Setup

[![CI](https://github.com/tonyESP/l2SudamericaFastSetupUnix/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/tonyESP/l2SudamericaFastSetupUnix/actions/workflows/ci.yml)

Repositorio de ingeniería para aprovisionar, optimizar y ejecutar **Lineage 2 Interlude (C6)** con acabado **Remaster 2026**, soporte nativo para **Dual-Box** (2 cuentas simultáneas en ventana) y perfil dedicado **Ultra-FPS para Asedios**, de forma 100% *ban-safe* (sin modificar `.utx`, `l2.ini`, `L2.exe` ni `CliExt.dll`).

---

## ⚡ Instalación y Optimización en 1 Click (Para ti o un colega)

### En Linux (Ubuntu / Mint / Debian / Arch / Fedora / SteamOS)

#### 1. Dependencias del sistema (1 solo comando según tu distribución)
El entorno utiliza herramientas estándar de Linux y **Python 3 nativo** (solo módulos estándar de la biblioteca base; no requiere `pip` ni entornos virtuales `venv`):

- **Ubuntu / Linux Mint / Debian**:
  ```bash
  sudo dpkg --add-architecture i386 && sudo apt update
  sudo apt install -y python3 curl tar p7zip-full gamemode winetricks
  ```
- **Arch Linux / Manjaro**:
  ```bash
  sudo pacman -S --needed python curl p7zip gamemode winetricks lib32-vulkan-driver
  ```
- **Fedora**:
  ```bash
  sudo dnf install -y python3 curl p7zip p7zip-plugins gamemode winetricks
  ```

#### 2. Clonar y Lanzar Instalador 1-Click
```bash
git clone git@github.com:tonyESP/l2SudamericaFastSetupUnix.git L2
cd L2
./quick_setup.sh
```
*(O haz doble click sobre el archivo **`Instalar-L2-Sudamerica.desktop`** desde tu gestor de archivos).*

**¿Qué hace automáticamente `./quick_setup.sh`?**
1. **Asistente interactivo** (saltable con `--non-interactive` o flags `--deck`, `--with-lsfg`, `--no-vkbasalt`, `--no-mangohud`, `--no-adapt-display`): pregunta qué add-ons quieres. Los gratuitos (`adapt_display`, `MangoHud v0.8.4`, `vkBasalt`) vienen activos por defecto; **Frame Generation (`lsfg-vk`)** viene en **`N`** y avisa claramente que requiere tener comprado *Lossless Scaling* ("el patito") en Steam.
2. Detecta OS/GPU (**NVIDIA, AMD/RADV, Intel Mesa y SteamOS / Steam Deck**) y comprueba multiarch (`i386`) y dependencias.
3. Verifica/compila shims de red (`l2_auth_redir.so`, avisando de `distrobox` en SteamOS inmutable).
4. Descarga e instala **Wine 11.22 Staging (Kron4ek)**, **DXVK `v3.2.1` 32-bit**, y los add-ons elegidos (`MangoHud v0.8.4`, `vkBasalt 64-bit` + shaders `reshade-shaders`/`sweetfx`, `lsfg-vk`).
5. Extrae el cliente, crea el perfil `l2suda-asedio` con enlaces duros (0 GB duplicados), aprovisiona prefijos Wine, inyecta tuning y adapta resolución/Hz automáticamente con `scripts/adapt_display.py`.
6. Instala accesos directos `.desktop` en el Menú de Aplicaciones y Escritorio.

### Compatibilidad: Linux Desktop / Steam Deck (SteamOS) / Windows 10/11

| Entorno | Comando recomendado | Notas clave |
|---|---|---|
| **Linux Desktop (NVIDIA / AMD / Intel)** | `./quick_setup.sh` | PRIME offload solo se exporta en GPUs NVIDIA (`scripts/env.sh`). `setup_mangohud.sh` y `setup_vkbasalt.sh` descargan binarios y shaders automáticamente. |
| **Steam Deck (SteamOS)** | `./quick_setup.sh --deck --no-vkbasalt` | Ajusta `1280×800` sin bordes automáticamente. Rootfs inmutable: si quieres `l2_auth_redir.so` o `vkBasalt 64-bit`, compílalos en `distrobox`. Usa Steam Input para F1–F12. |
| **Windows 10/11** | `setup_windows.cmd` | Selector de perfil + resolución/Hz (`1080p60`, `1440p144`, `1280×800`, custom) con backup automático. Add-ons gratis (DXVK + ReShade Vulkan) vs pago opcional (Lossless Scaling). |

### En Windows 10/11
Si tu colega juega en Windows, solo necesita clonar y ejecutar:
```cmd
setup_windows.cmd
```
Le permitirá inyectar en 1 click el perfil Remaster Diario o el perfil Asedios Ultra-FPS con su respaldo automático de `Option.ini`.

---

## 1. Los 5 Perfiles Disponibles (`config/servers.json`)

| Perfil (`server_id`) | Uso recomendado | Pila gráfica y ajustes clave |
|---|---|---|
| `l2sudamerica-interlude` | Fallback seguro / compatibilidad | WineD3D clásico (sin DXVK ni vkBasalt). Espejado en `update`. |
| `l2suda-optimizado` | **Juego diario ("Bonito")** | DXVK `v3.2.1` (`AF 16x`, `LOD -0.375`) + `vkBasalt` (`mxao:smaa:deband:lut:dls`) + `Pawn=6.0`, `StaticMesh=8.0`. Primario de `update`. |
| `l2suda-optimizado-plus` | **Juego diario + QoL Ético** | DXVK `v3.2.1` + `vkBasalt` (32/64-bit) + `preserve_files` (mapas de Catacumbas/Necrópolis en `L2Font-e.utx` y mejoras de visibilidad). Ideal para `--lsfg`. Espejado en `update`. |
| `l2suda-asedio` | **Asedios y Mass PvP (0 bajones)** | DXVK puro (`vkbasalt=false`, `AF 4x`, `LOD 0.0`) + CPU baja carga (`Pawn=3.0`, `SkipAnim=1`, `ModelDetail=1`, sin sombras de PJ/hierba/agua/música `.ogg`/números de cura). Espejado en `update`. |
| `l2suda-clan-mod` | Laboratorio / Sandbox aislado | Interfaz custom aislada (`mirror_with_primary: false`, solo se actualiza con `update l2suda-clan-mod`). |

Todos los perfiles arrancan con **lanzador blindado** (`scripts/l2_ctl.sh`): antes de abrir `L2.exe` fuerza automáticamente `UseAGP=False`, `GPUAnimation=False`, `PostProc=0` (evita GPF en `UHDREffect::PostRender` y `GetVertexShader`) y `StartupFullScreen=False` (evita pantallazos negros por FSE).

---

## 2. Arquitectura y Optimizaciones Implementadas

### A. Gráficos externos (DXVK `v3.2.1` + vkBasalt 32-bit + `lsfg-vk` WoW64 + UE2.5)
- **DXVK `v3.2.1` (`config/dxvk.conf.template` / `dxvk.siege.conf.template`)**: `d3d9.maxFrameRate = 60`, `presentInterval = 0`, `maxFrameLatency = 1`, `allowFse = False`, `deviceLossOnFocusLoss = False`, `enableGraphicsPipelineLibrary = Auto` y `numCompilerThreads = 4`. Sin `openvr_api_dxvk.dll`, claves obsoletas ni `d3d9.cachedWriteOnlyBuffers = True`.
- **Sincronización NT nativa (`NTSYNC`)**: `scripts/l2_ctl.sh` detecta `/dev/ntsync` (kernel `>= 6.14`, activable en Ubuntu/Mint vía `./scripts/enable_ntsync_hwe.sh`) y hace `unset WINEESYNC WINEFSYNC` para usar el driver nativo de `wine-11.22-staging`.
- **Frame Generation opt-in (`--lsfg`)**: `lsfg-vk` `v1.0.0` / `v2.0.0` (`./scripts/setup_lsfg.sh [--v1|--v2]`) cargado como **capa implícita** vía `XDG_DATA_DIRS` sobre el runner puro **`wine-11.22-staging-amd64-wow64`** (`prefixes/<perfil>-wow64`), con `LSFG_EXPERIMENTAL_PRESENT_MODE=fifo` / `pacing_mode=vsync` por defecto para eliminar *judder* en paneles 60 Hz X11. Guía completa: [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md).
- **`sched_ext` y `sysctl` reversible (Linux `>= 6.12`)**: `./scripts/setup_scx.sh` instala/activa `scx_lavd` o `scx_bpfland` (compilados con `clang-20/19` + `rustup` en Ubuntu/Mint) para mejorar `1% lows` en Giran/Asedios, y `./scripts/setup_sys_tuning.sh` aplica `/etc/sysctl.d/99-l2-gaming.conf` (`fq`, `bbr`, `tcp_slow_start_after_idle=0`, `tcp_mtu_probing=1`, `tcp_fastopen=3`, `vm.max_map_count=1048576` y `kernel.split_lock_mitigate=0`).
- **RAM Page-Cache Pre-Warm y Reflex opt-in**: `./scripts/l2_ctl.sh prewarm [server_id]` precarga los assets en RAM antes de abrir L2 (`run` difiere el pre-warm automático `${L2_PREWARM_DELAY:-15}` s para no competir en SSD SATA). `--reflex` (`L2_NV_REFLEX=1`) activa `dxvk.enableNvLowLatency2=True` experimental solo sin `--lsfg`.
- **vkBasalt (`config/vkBasalt.conf.template`, 32-bit y 64-bit WoW64)**: cadena `mxao:smaa:deband:lut:dls` (con `deband` SPIR-V suave antes de la LUT para eliminar *banding* de 8 bits en cielos/niebla sin suavizar texto de UI); la gradación `Gamma 0.96`/`Exposure 0.04`/`Saturation 0.08`/`Vibrance 0.34`/`Contrast 0.32` vive en `config/color_grade.json` y se hornea en una LUT 64³ (`scripts/gen_color_lut.py`); afilado `dlsSharpness = 0.30`/`dlsDenoise = 0.20`, `smaaThreshold = 0.10` (tecla **flecha derecha** (`Right`) para activar/desactivar en vivo; `Home` mueve la cámara de L2 o **`--no-vkbasalt`** al lanzar). `./scripts/setup_vkbasalt.sh` compila la versión 64-bit parcheada (`tools/patches/vkbasalt-lsfg-compat.patch`) para encadenarse antes de `lsfg-vk` en modo `--lsfg` (`vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...`).
- **MangoHud**: `fps,fps_metrics=0.01,frametime,frame_timing=1,cpu_stats,gpu_stats` (HUD: **`Shift_R+F12`**, grabación CSV bajo demanda en `logs/`: **`Shift_L+F2`**).
- **Compartir pantalla en Discord (X11 + PRIME)**: desactiva aceleración hardware/OpenH264 en Discord y comparte **"Pantalla 1"** (o usa **Vesktop**) para evitar `SIGTRAP` en `discord_voice.node` y recreaciones del swapchain de L2. Ver sección 5 de [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md).

### B. Ergonomía Dual-Box (2 cuentas simultáneas en ventana)
Al lanzar una segunda ventana con `./scripts/l2_ctl.sh run <perfil>`, `l2_ctl.sh` detecta la instancia activa (`pgrep`) y automáticamente:
1. **Reparte hilos de CPU**: 1.ª instancia en núcleos físicos primarios (`0..7`), 2.ª instancia en hilos SMT (`8..15`).
2. **Aísla el Auth Relay**: si el puerto `21060` está ocupado, abre `21061`, `21062`... para que cerrar una cuenta no desconecte la otra.
3. **Silencia el audio de la 2.ª ventana**: desactiva `winepulse.drv` y `winealsa.drv` (`WINEDLLOVERRIDES`) en la 2.ª cuenta para ahorrar CPU y evitar audio duplicado.
4. **Omite `ram_prewarm` redundante** si ya hay una instancia leyendo los paquetes.
5. **Sincroniza Interfaz, Barras y Emblemas**: copia bidireccionalmente con `cp -pu` los archivos más recientes de `system/WindowsInfo.ini`, `iwo/*` y `crest/*` entre `l2suda-optimizado` y `l2suda-asedio`, manteniendo separados `Option.ini` y `dxvk.conf`.
6. **Ratón lineal 1:1**: `scripts/provision_prefix.sh` desactiva la aceleración en `user.reg` (`MouseSpeed=0`, `MouseThreshold1=0`, `MouseThreshold2=0`) para evitar giros bruscos de cámara.

### C. Red transatlántica de baja latencia por socket (sin `sudo` / sin tocar el sistema)
- **`scripts/l2_auth_proxy.py` + `tools/shims/l2_auth_redir.c`** (32 y 64 bits vía `$LIB`):
  - Resuelve el bloqueo de login en Wine (`WSAAsyncSelect` + SYN-proxy anti-DDoS).
  - Por cada socket `AF_INET` de L2 (sin tocar `sysctl` globales): aplica `TCP_NODELAY` blindado en `setsockopt()`, **`TCP_QUICKACK` continuo** re-armado en `recv`/`recvfrom`/`recvmsg` (elimina el *Delayed ACK* de 40 ms), `TCP_THIN_LINEAR_TIMEOUTS` (retransmisión rápida sin espera exponencial) e **`IP_TOS = 0xb8`** (DSCP EF / prioridad Wi-Fi WMM Voz `AC_VO`).
  - Muestreo automático cada 30 s en `net_telemetry.log` (`ss -tin` puerto `:7777`, recortado a 200 líneas al salir).

---

## 3. Reproducibilidad tras Formatear o Clonar en Linux

> **Nota sobre `.gitignore`**: El repositorio en GitHub guarda toda la lógica, plantillas, shims C, tests y lanzadores (`scripts/`, `config/`, `tools/shims/l2_auth_redir.*`, `docs/`, `tests/`), pero **excluye** por tamaño/credenciales `clients/`, `prefixes/`, `downloads/`, `tools/runners/`, `tools/dxvk_32/`, `tools/vkbasalt/`, `tools/mangohud/`, `tools/dxvk_cache/`, `.env`, `*.local.json` y `*.log`.

### Paso 1: Dependencias del sistema (Ubuntu / Linux Mint / Debian)
```bash
sudo dpkg --add-architecture i386
sudo apt update
sudo apt install -y git curl p7zip-full unrar python3 python3-pil \
  gcc gcc-multilib libc6-dev-i386 gamemode winetricks iproute2
```

### Paso 2: Clonar, compilar shims y verificar el entorno
```bash
git clone git@github.com:tonyESP/l2SudamericaFastSetupUnix.git L2 && cd L2

# Recompilar shims 64-bit y 32-bit
mkdir -p tools/shims/lib/x86_64-linux-gnu tools/shims/lib/i386-linux-gnu
gcc -shared -fPIC -O2 -Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now -Wl,--strip-all tools/shims/l2_auth_redir.c -o tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so -ldl
gcc -m32 -shared -fPIC -O2 -Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now -Wl,--strip-all tools/shims/l2_auth_redir.c -o tools/shims/lib/i386-linux-gnu/l2_auth_redir.so -ldl
cp -f tools/shims/lib/x86_64-linux-gnu/l2_auth_redir.so tools/shims/l2_auth_redir.so

# Verificar hardware, Vulkan y tests automatizados
./scripts/l2_ctl.sh doctor
python3 -m unittest discover -s tests -p "test_*.py" -v
```

### Paso 3: Colocar cliente y herramientas binarias
1. **Cliente**: descomprime tu cliente L2 Sudamérica dentro de `clients/l2suda-optimizado/` (y opcionalmente una copia en `clients/l2suda-asedio/` y `clients/l2sudamerica-interlude/`). Elimina `system/d3d9.dll` original si trae `d3d9_R21B.dll` para que lo gestione DXVK/Wine.
2. **Wine Runner**: instala `wine-11.22-staging-amd64` en `tools/runners/wine-11.22-staging-amd64/` (o usa el `wine` del sistema).
3. **DXVK 32-bit + vkBasalt + MangoHud**:
   - Copia `d3d9.dll` y `dxgi.dll` (32-bit de DXVK) en `tools/dxvk_32/`.
   - Compila `libvkbasalt.so` (32-bit) en `tools/vkbasalt/install/lib32/`, su `layer.d` en `tools/vkbasalt/layer.d/` y coloca `reshade-shaders` + `sweetfx` en `tools/vkbasalt/`.
   - Opcional: capa 32-bit de MangoHud en `tools/mangohud/layer.d/`.

### Paso 4: Aprovisionar prefijos, aplicar plantillas y lanzar
```bash
# Crear prefijos Wine 32-bit (winetricks + ratón lineal 1:1)
./scripts/l2_ctl.sh setup l2suda-optimizado
./scripts/l2_ctl.sh setup l2suda-asedio

# Inyectar dxvk.conf, Option.ini y vkBasalt.conf adaptados a tu ruta (--force aplica la plantilla aunque ya exista Option.ini)
./scripts/apply_tuning.sh l2suda-optimizado --force
./scripts/apply_tuning.sh l2suda-asedio --force

# Instalar lanzadores en el menú de aplicaciones (adapta rutas automáticamente a tu carpeta)
for f in config/l2suda-*.desktop; do sed "s|/mnt/disk4u/L2|$(pwd)|g" "$f" > ~/.local/share/applications/"$(basename "$f")"; done

# Auditar si hay parches oficiales disponibles sin tocar archivos locales
./scripts/l2_ctl.sh update --check

# Actualizar parches oficiales del servidor (descarga 1 vez, espeja con hardlinks a asedio/plus/interlude preservando QoL y DXVK)
./scripts/l2_ctl.sh update

# Arrancar
./scripts/l2_ctl.sh run l2suda-optimizado

# Opcional: Stack Moderno (DXVK v3.2.1 + NTSYNC + Frame Generation opt-in)
./scripts/setup_dxvk.sh --force          # Actualiza DXVK a v3.2.1 (sin openvr_api_dxvk.dll)
./scripts/enable_ntsync_hwe.sh --apply   # Kernel HWE >= 6.14 en Ubuntu 24.04 / Mint 22.x (requiere reinicio)
./scripts/setup_lsfg.sh                  # Instala lsfg-vk v1.0.0 implícito + Wine 11.22 WoW64 puro (requiere Lossless Scaling en Steam)
./scripts/setup_mangohud.sh              # Instala MangoHud v0.8.4 local en tools/mangohud/xdg (gratis, sin sudo)
./scripts/setup_vkbasalt.sh              # Compila vkBasalt 64-bit + descarga reshade-shaders y SweetFX (gratis, toggle flecha derecha)
./scripts/adapt_display.py --detect-only # Muestra resolución/Hz detectada para Option.ini y dxvk.conf
./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg   # Remaster (vkBasalt 64-bit) + Frame Gen x2 (fifo)

# Detener limpiamente instancias y liberar bloqueos dual-box en caso de cuelgue
./scripts/l2_ctl.sh stop all
```

---

## 4. Guía Rápida para un Colega en Windows 10/11

En Windows no hacen falta `l2_ctl.sh`, Wine, `l2_auth_redir.so` ni `l2_auth_proxy.py`, pero tu colega puede aprovechar **directamente** todo el tuning gráfico y de asedios:

1. **Perfil Diario vs Perfil Asedio (`Option.ini`)**:
   - **Juego normal**: copia [`config/Option.optimized.ini.template`](config/Option.optimized.ini.template) como `system\Option.ini` (distancia ampliada `Pawn=6.0`, `StaticMesh=8.0`, `L2WaterEffect` alto, `Gamma=1.0`, `PostProc=0`). Haz copia previa de su `Option.ini` si quiere conservar teclas/resolución.
   - **Asedios / Mass PvP (máximos FPS)**: copia [`config/Option.siege.ini.template`](config/Option.siege.ini.template) como `system\Option.ini` (quita sombras de PJ, vegetación, reflejos de agua, `SkipAnim=1`, `ModelDetail=1` y números flotantes de curas). *(Nota: edita `GamePlayViewportX/Y` en `[Video]` si su monitor no es `1920x1080`)*.
2. **Opcional — DXVK en Windows (mejor frame-pacing en UE2.5)**:
   - Descarga DXVK (`x32\d3d9.dll` y `dxgi.dll`) y ponlos junto a `L2.exe` en `system\` (verificando antes que el anticheat/updater del servidor no sobrescriba `d3d9.dll`), acompañado de [`config/dxvk.conf.template`](config/dxvk.conf.template) renombrado a `dxvk.conf` (o [`config/dxvk.siege.conf.template`](config/dxvk.siege.conf.template) en asedios).
3. **Opcional — ReShade en Windows**:
   - > [!WARNING]
     > **Evita colisión de `d3d9.dll`**: tanto DXVK (32-bit) como ReShade para Direct3D 9 generan un `d3d9.dll` en `system\`. Si usas **DXVK**, instala ReShade seleccionando **Vulkan** (no Direct3D 9) para que encadene sobre DXVK; si NO usas DXVK, instálalo como **Direct3D 9**.
   - Replica los mismos efectos y valores de [`config/vkBasalt.conf.template`](config/vkBasalt.conf.template):
     - Activa en este orden: **SMAA** → **Tonemap** (`Gamma=0.96`, `Exposure=0.04`, `Saturation=0.08`, `Defog=0.0`) → **Vibrance** (`0.34`) → **Curves** (`Contrast=0.32`) → **CAS** (`Sharpness=0.45`).
     - Evita `FakeHDR` y `Deband` para no generar trama sobre las texturas de 2006.

---

## 5. Relay de Baja Latencia (España ⟷ Brasil ⟷ Argentina)

Para jugadores en Europa que deseen recortar la latencia de ~262 ms (ruta estándar vía Miami) a ~150-170 ms (vía enlace directo transatlántico):
- **Guía completa de despliegue paso a paso**: [`docs/ROUTING_RELAY_GUIDE.md`](docs/ROUTING_RELAY_GUIDE.md)
- **Aprovisionador del VPS en São Paulo**: [`tools/relay/setup_vps.sh`](tools/relay/setup_vps.sh)
- **Controlador local de túnel Split-Tunneling**:
  ```bash
  # Auditar entorno y medir ping al VPS
  ./scripts/relay_ctl.sh doctor
  ./scripts/relay_ctl.sh test <IP_DEL_VPS>

  # Activar / Desactivar ruta optimizada (Split-Tunnel: solo L2)
  ./scripts/relay_ctl.sh up
  ./scripts/relay_ctl.sh down
  ```

---

## 6. Documentación Relacionada y Tests

- Stack moderno reproducible (DXVK `v3.2.1` + `NTSYNC` + `lsfg-vk` WoW64 `fifo`): [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md)
- Guía de optimización de enrutamiento y relay: [`docs/ROUTING_RELAY_GUIDE.md`](docs/ROUTING_RELAY_GUIDE.md)
- Informe técnico detallado de diagnóstico: [`docs/L2_SUDAMERICA_LINUX.md`](docs/L2_SUDAMERICA_LINUX.md)
- Arquitectura y reglas del proyecto: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`AGENTS.md`](AGENTS.md)
- Guía de tuning y troubleshooting: [`.agents/skills/l2-graphics-tuning/SKILL.md`](.agents/skills/l2-graphics-tuning/SKILL.md)
- Guía y skill del updater inteligente multi-perfil: [`.agents/skills/l2-smart-updater/SKILL.md`](.agents/skills/l2-smart-updater/SKILL.md)
- Especificación de telemetría y estadísticas Fair-Play (PvE + PvP): [`docs/L2_TELEMETRY_STATS_SPEC.md`](docs/L2_TELEMETRY_STATS_SPEC.md)
- Suite de tests (`unittest`):
  ```bash
  python3 -m unittest discover -s tests -p "test_*.py" -v
  ```
