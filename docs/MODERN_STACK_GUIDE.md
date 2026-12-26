# Guía Reproducible del Stack Moderno L2 Linux Core (DXVK 3.2.1 + NTSYNC + `lsfg-vk` WoW64)

Guía técnica completa para reproducir **exactamente** en cualquier equipo Linux las optimizaciones externas 100% *ban-safe* aplicadas al entorno de Lineage 2 Interlude (Sudamérica).

---

## Resumen del Stack

| Capa | Tecnología | Rol | Estado |
|---|---|---|---|
| Traducción D3D9 → Vulkan | **DXVK `v3.2.1`** (32-bit) | Estabilidad D3D9, `VK_EXT_present_timing`, sin `openvr_api_dxvk.dll` | Por defecto en perfiles Vulkan |
| Sincronización NT en Kernel | **`NTSYNC` (`/dev/ntsync`)** + Wine `11.22` | Elimina round-trips IPC de `wineserver` en UE 2.5 CPU-bound | Automático con kernel `>= 6.14` |
| Frame Generation (opt-in) | **`lsfg-vk` `v1.0.0` / `v2.0.0`** + **Wine `11.22` Pure WoW64** | Duplica fluidez visual en zonas CPU-bound (Giran, Asedios) con `fifo`/`vsync` pacing | Bajo demanda (`--lsfg` / `L2_LSFG=1`) |
| CPU Scheduler (`sched_ext`) | **`scx_bpfland` / `scx_lavd`** (kernel `>= 6.12`) | Mejora `1% / 0.1% lows` en Giran y Asedios | Opcional (`./scripts/setup_scx.sh`) |
| Perfil Sysctl TCP/VM | **`BBR + FQ + slow_start_after_idle=0 + max_map_count`** | Evita reset de ventana TCP y amplia mapas de memoria | Opcional y reversible (`./scripts/setup_sys_tuning.sh`) |
| Baja latencia DXVK (opt-in) | **`VK_NV_low_latency2` (`--reflex` / `L2_NV_REFLEX=1`)** | A/B experimental para PvP/Olimpiadas **sin `--lsfg`** | Desactivado por defecto |

> Todas las piezas operan **fuera** del cliente: nunca se modifican `L2.exe`, `l2.ini`, `.utx` ni `CliExt.dll`.

---

## 1. DXVK `v3.2.1` (sin `openvr_api_dxvk.dll`)

### Por qué
- Incorpora `VK_EXT_present_timing` (mejor *frame pacing* en modo ventana/VRR) y correcciones para motores Direct3D 9 legacy.
- `scripts/setup_dxvk.sh` deja de copiar `openvr_api_dxvk.dll` (y borra copias previas), eliminando los avisos `Unable to read VR Path Registry` en los logs.
- Las plantillas `config/dxvk.conf.template` y `config/dxvk.siege.conf.template` están alineadas con `v3.2.1`.

### Cómo reproducir en otro equipo
```bash
./scripts/setup_dxvk.sh --force
```
Para desplegar de forma atómica (rompiendo posibles *hardlinks* compartidos entre perfiles) `tools/dxvk_32/d3d9.dll` y `dxgi.dll`:
- `scripts/l2_ctl.sh run <perfil>` actualiza automáticamente el `system/` del perfil al arrancar si difiere.
- Si deseas pre-desplegar en todos los perfiles DXVK:
  ```bash
  for p in l2suda-optimizado l2suda-optimizado-plus; do
    cp -f tools/dxvk_32/d3d9.dll "clients/$p/system/d3d9.dll.tmp" && mv -f "clients/$p/system/d3d9.dll.tmp" "clients/$p/system/d3d9.dll"
    cp -f tools/dxvk_32/dxgi.dll "clients/$p/system/dxgi.dll.tmp" && mv -f "clients/$p/system/dxgi.dll.tmp" "clients/$p/system/dxgi.dll"
  done
  ```

### Verificación
```bash
./scripts/l2_ctl.sh doctor | grep DXVK
# Esperado: DXVK 32-bit: v3.2.1
```

---

## 2. `NTSYNC` Nativo en Kernel (`>= 6.14`) + Wine `11.22`

### Por qué importa
El runner `wine-11.22-staging` soporta `/dev/ntsync` de serie en `wineserver` (ya no necesita los parches `esync`/`fsync`). En kernels anteriores (`6.8`, por defecto en Linux Mint 22.x sin HWE), `/dev/ntsync` no existe y Wine cae a sincronización IPC más lenta.

### Reproducción según distribución

#### Ubuntu 24.04 / Linux Mint 22.x (`noble`)
```bash
# 1. Diagnóstico en solo lectura (kernel actual, candidato HWE y estado DKMS)
./scripts/enable_ntsync_hwe.sh --dry-run

# 2. Instalar kernel HWE (linux-generic-hwe-24.04), configurar /etc/modules-load.d/ntsync.conf
#    y validar que DKMS compiló el módulo NVIDIA antes de reiniciar
./scripts/enable_ntsync_hwe.sh --apply

# 3. Reiniciar (manteniendo el kernel anterior 6.8 como respaldo en GRUB)
```
Notas técnicas de `scripts/enable_ntsync_hwe.sh`:
- Tolera errores de repositorios APT de terceros (ej. claves GPG externas caducadas como Spotify) emitiendo `[WARN]` y continuando con los repositorios oficiales de Ubuntu.
- Filtra `Status == "install ok installed"` y elimina el prefijo `unsigned-` en `linux-image-*-generic` para cruzar con exactitud el nombre de kernel contra `dkms status`.

#### Arch Linux / Manjaro / Fedora / SteamOS
1. Asegúrate de arrancar un kernel `>= 6.14`.
2. Activa la carga automática del módulo:
   ```bash
   echo ntsync | sudo tee /etc/modules-load.d/ntsync.conf
   sudo modprobe ntsync
   ```

### Comportamiento en `scripts/l2_ctl.sh`
El método sale de lo que el runner soporta de verdad (`scripts/lib/wine_sync.sh`, leído de sus binarios; medido 2026-12-23: `wine-11.22-staging` solo trae ntsync, `lutris-GE-Proton8` solo esync/fsync):
- Siempre hace `unset WINEESYNC WINEFSYNC` (no heredar variables antiguas de `scripts/env.sh`) y exporta solo la que aplique.
- `/dev/ntsync` disponible y runner con ntsync → `[INFO] Sincronización NT: NTSYNC nativo (/dev/ntsync).`
- Runner GE → fsync/esync aunque exista `/dev/ntsync`.
- Nada aplicable → `[WARN]` con la causa (sincronización lenta en el wineserver).

### Verificación real
```bash
ls -la /dev/ntsync
# Esperado: crw-rw-rw- ... /dev/ntsync

./scripts/l2_ctl.sh doctor | grep NTSYNC
# Esperado: NTSYNC (/dev/ntsync): Activo (sincronización NT nativa en kernel)

# Con L2 ejecutándose, confirmar descriptores reales en wineserver:
ls -la /proc/$(pgrep -f wineserver | head -n1)/fd | grep ntsync | head -n 5
```

---

## 3. Frame Generation (`lsfg-vk` `v1.0.0`) vía Wine `11.22` Pure WoW64

### Dos invariantes críticas aprendidas en vivo

1. **Pure WoW64 es obligatorio para `L2.exe` (32-bit)**:
   - Un prefijo `#arch=win32` con Wine multilib (`wine-11.22-staging-amd64`) carga `i386-unix/winevulkan.so` y Vulkan 32-bit, que **ignora en silencio** `liblsfg-vk.so` (ELF 64-bit).
   - La variante **`wine-11.22-staging-amd64-wow64`** (solo `i386-windows`, `x86_64-unix`, `x86_64-windows`, **sin** `i386-unix/wine`) ejecuta `L2.exe` + DXVK 32-bit sobre el cargador Vulkan de 64 bits (`x86_64-unix/winevulkan.so`), permitiendo que `liblsfg-vk.so` enganche nativamente.
   - El modo `--lsfg` usa un prefijo aislado `prefixes/<server_id>-wow64` (`#arch=win64`) para no tocar jamás los prefijos `win32` diarios.

2. **Debe cargarse SIEMPRE como capa implícita vía `XDG_DATA_DIRS` (NUNCA `VK_INSTANCE_LAYERS`)**:
   - Al crear el swapchain de `L2.exe`, `lsfg-vk` `v1.0.0` crea un dispositivo Vulkan interno de cómputo (sin `VK_KHR_swapchain`) protegido con `setenv("DISABLE_LSFG", "1", 1)` (`src/context.cpp:97`).
   - El cargador Vulkan **ignora `disable_environment` en capas explícitas** (`VK_INSTANCE_LAYERS`). Si se fuerza así, `lsfg-vk` se engancha recursivamente a sí mismo → `(no function pointer for vkCreateSwapchainKHR)` → crash `0xc0000005` en `vkQueuePresentKHR`.
   - Por eso `scripts/setup_lsfg.sh` instala el manifiesto en `tools/lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LS_frame_generation.json` y `scripts/l2_ctl.sh` exporta **únicamente** `XDG_DATA_DIRS="${L2_TOOLS_DIR}/lsfg_vk/xdg:..."`.

### Reproducción paso a paso en cualquier equipo

1. **Instalar `lsfg-vk` + manifiesto implícito + runner WoW64 puro**:
   ```bash
   ./scripts/setup_lsfg.sh
   ```
   *(Crea `tools/lsfg_vk/` —ignorado por Git— y descarga `wine-11.22-staging-amd64-wow64` en `tools/runners/`).*

2. **Obtener `Lossless.dll` legal desde Steam**:
   - En Steam, clic derecho en **Lossless Scaling** → **Propiedades…** → **Compatibilidad** → marcar **Forzar el uso de una herramienta específica de compatibilidad de Steam Play** (cualquier Proton).
   - Instalar (~100 MB). No hace falta ejecutar la aplicación.
   - `scripts/setup_lsfg.sh` y `scripts/l2_ctl.sh` detectan `Lossless.dll` automáticamente en:
     1. `$LSFG_DLL_PATH`
     2. `tools/lsfg_vk/Lossless.dll`
     3. Todas las bibliotecas declaradas en `libraryfolders.vdf` de Steam (nativo y Flatpak)
     4. Rutas estándar (`~/.local/share/Steam/...`, `~/.steam/steam/...`, `/mnt/*/SteamLibrary/...`)

3. **Aprovisionar prefijo WoW64 (opcional; si no existe, `l2_ctl.sh --lsfg` lo crea solo)**:
   ```bash
   ./scripts/provision_prefix.sh l2suda-optimizado-plus --wow64
   ./scripts/provision_prefix.sh l2suda-optimizado --wow64
   ```
   *(Reutiliza fuentes y DLLs Win32 del prefijo base `win32` si existe, y aplica `MouseSpeed=0`, `ShowCrashDialog=0` y `UseTakeFocus=N`).*

4. **Lanzar con Frame Generation (`fifo` por defecto)**:
   ```bash
   ./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg
   ```

### Variables de entorno y tuning

| Variable | Por defecto | Efecto |
|---|---|---|
| `LSFG_EXPERIMENTAL_PRESENT_MODE` | **`fifo`** | Usa VSync como metrónomo en salida de `lsfg-vk` (o `--lsfg-present mailbox`/`immediate`). Elimina el *diente de sierra* (`6.5 ms ↔ 26.8 ms`) en paneles 60 Hz bajo X11. |
| `LSFG_PROCESS` | `L2.exe` | Limita la capa implícita solo a `L2.exe` (evita inyección/extracción de shaders en `explorer.exe`). |
| `LSFG_MULTIPLIER` | `2` | Multiplicador de frames (`--lsfg-mult N`, rango `2..4`). |
| `LSFG_FLOW_SCALE` | `0.85` | Resolución del flujo óptico (bajar a `0.70–0.75` en portátiles / T1200 4 GB VRAM). |
| `LSFG_PERFORMANCE_MODE` | `1` | Modo rendimiento (menor coste GPU en portátiles). |
| `LSFG_LEGACY` | `1` | Lee configuración desde variables de entorno en lugar de `~/.config/lsfg-vk/conf.toml`. |
| `LSFG_DLL_PATH` | *(auto)* | Ruta manual a `Lossless.dll`. |
| `L2_LSFG` | `0` | Poner `L2_LSFG=1` equivale a pasar `--lsfg`. |
| `DXVK_CONFIG` | *(sin override)* | Opcional (`DXVK_CONFIG="d3d9.maxFrameRate=30"`) para limitar la base a 30 FPS con `--lsfg` en panel de 60 Hz (`DXVK_FRAME_RATE` fue eliminado en DXVK 3.0+). |

### Cuándo usar `--lsfg` y cuándo NO
- **Sí compensa**: Giran abarrotado (~26 FPS → ~52–60 FPS visuales), asedios masivos, o monitores externos **120–144 Hz**.
- **No compensa**: PvP/Olimpiadas competitivas o farmeo donde ya sostienes **60 FPS nativos** (añade ~16 ms de latencia con `fifo` y puede generar artefactos menores en texto/HUD).

### Verificación real en vivo
```bash
# Estado general + detección Lossless.dll + runner WoW64
./scripts/l2_ctl.sh doctor
./scripts/setup_lsfg.sh --check

# Con el juego abierto: confirmar que liblsfg-vk.so está mapeado y el swapchain activo
grep -i "Swapchain context created" logs/last_run_l2suda-optimizado-plus.log
grep lsfg /proc/$(pgrep -f 'L2\.exe' | head -n1)/maps
```

---

## 4. Checklist Rápido en un Equipo Nuevo (De Cero a 100%)

```bash
git clone git@github.com:tonyESP/l2SudamericaFastSetupUnix.git L2 && cd L2
./quick_setup.sh                            # Asistente interactivo (adapt_display, MangoHud, vkBasalt; lsfg-vk opt-in)
# o desatendido (sin add-ons de pago):
./quick_setup.sh --non-interactive
# o Steam Deck / SteamOS:
./quick_setup.sh --deck --no-vkbasalt
./scripts/enable_ntsync_hwe.sh --apply      # Ubuntu 24.04 / Mint 22.x -> reiniciar y validar
./scripts/setup_mangohud.sh                 # MangoHud v0.8.4 local (gratis, sin sudo)
./scripts/setup_vkbasalt.sh                 # vkBasalt 64-bit + reshade-shaders + SweetFX (gratis)
./scripts/setup_lsfg.sh                     # Solo si tienes Lossless Scaling comprado en Steam
./scripts/l2_ctl.sh doctor                  # Todo en verde (NVIDIA / AMD / Intel / SteamOS)
python3 -m unittest discover -s tests -p "test_*.py" -v
```

### Notas adicionales conocidas
- **`vkBasalt` con `deband` SPIR-V nativo**: `config/vkBasalt.conf.template` usa `effects = mxao:smaa:l2gi:l2bloom:deband:lut:dls` (`debandAvgdiff = 1.2`, `debandMaxdiff = 5.0`, `debandMiddiff = 1.1`, `debandRange = 14.0`, `debandIterations = 3`) para eliminar el *banding* de 8 bits en cielos/niebla **antes** de la LUT de color y el afilado `dls` sin suavizar texto de UI. La gradación (antes `tonemap`+`vibrance`+`curves`) se hornea en una LUT 64³ (`scripts/gen_color_lut.py` ← `config/color_grade.json`, regenerada por `l2_ctl.sh run`/`apply_tuning.sh`): una sola cuantización de 8 bits en vez de tres. A/B contra la cadena anterior: `L2_VKBASALT_CONF=tools/vkbasalt/vkBasalt.phaseA.conf ./scripts/l2_ctl.sh run <id>`.
- **Soporte dual `lsfg-vk` (`--v1` / `--v2`)**: `./scripts/setup_lsfg.sh --v2` instala `lsfg-vk v2.0.0` (pipeline *bindless*, ~70% menos VRAM, `allow_fp16`, `conf.toml`, `lsfg-vk-cli`, manifiesto `DISABLE_LSFGVK=1`), y `--v1` restaura `v1.0.0` de forma atómica sin manifiestos duplicados. **Nota importante**: `v2.0.0` exige la rama beta **`lsfg-vk`** de *Lossless Scaling* en Steam (el DLL de la rama estable falla con `Unable to find base shader 'mipmaps' in DLL`); si tu Steam sigue en la rama estable, mantén `--v1`.
  - Con `v2.0.0` activo, `scripts/l2_ctl.sh` genera automáticamente `tools/lsfg_vk/conf.toml`, exporta `LSFGVK_CONFIG`, `LSFGVK_PROFILE=L2` y `LSFGVK_DLL_PATH`, y permite ajustar FP16 con `L2_LSFG_FP16=0|1`.
- **`sched_ext` (`scx_bpfland` / `scx_lavd`) y `sysctl` reversible**:
  ```bash
  ./scripts/setup_scx.sh --dry-run                 # Diagnóstico de /sys/kernel/sched_ext
  ./scripts/setup_scx.sh --install                 # Instala scx_lavd y scx_bpfland (pacman / dnf / cargo)
  ./scripts/setup_scx.sh --start bpfland           # Activa scx_bpfland vía systemd (o --start lavd)
  ./scripts/setup_scx.sh --stop                    # Rollback instantáneo a EEVDF

  ./scripts/setup_sys_tuning.sh --dry-run          # Diff live vs objetivo (incluye kernel.split_lock_mitigate=0 en Intel/x86)
  ./scripts/setup_sys_tuning.sh --apply            # Persiste /etc/sysctl.d/99-l2-gaming.conf
  ./scripts/setup_sys_tuning.sh --revert           # Revierte cambios del host
  sudo usermod -aG gamemode "$USER"                # Permite a GameMode cambiar governor a performance (reiniciar sesión)
  ```
- **RAM Page-Cache Pre-Warm sin contención SATA y telemetría CSV bajo demanda**:
  - `./scripts/l2_ctl.sh prewarm [server_id]` precarga todos los assets del cliente en la Page-Cache de RAM *antes* de lanzar L2 (persistente en disco, sin riesgo de `tmpfs` volátil). Durante `run`, el pre-warm automático se difiere `${L2_PREWARM_DELAY:-15}` segundos para no competir con la carga inicial de `L2.exe`.
  - MangoHud está **desactivado por defecto** desde 2026-12-24 (con él cargado, la mayoría de las salidas acababan en SIGKILL `rc=137`; ver [`DECISIONS.md`](DECISIONS.md) §Estabilidad). Para medir: `--mangohud` o `L2_MANGOHUD=1`. Guarda CSV de frametimes en `logs/` **bajo demanda** pulsando **`Shift_L+F2`** (HUD: `Shift_R+F12`).
- **NVIDIA Reflex experimental (`--reflex` / `L2_NV_REFLEX=1`)**: añade `dxvk.enableNvLowLatency2=True` en `DXVK_CONFIG` únicamente en lanzamientos **sin `--lsfg`** para pruebas A/B en PvP/Olimpiadas (se omite con aviso si `--lsfg` está activo).
- **MangoHud `v0.8.4` + `vkBasalt` 64-bit + orden obligatorio de 3 capas implícitas en `XDG_DATA_DIRS`**: `scripts/l2_ctl.sh` antepone `tools/mangohud/xdg`, luego `tools/lsfg_vk/xdg` y finalmente `tools/vkbasalt/xdg64` (en `--lsfg`) o `tools/vkbasalt/xdg32` (en 32-bit), dejando `XDG_DATA_DIRS="vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:..."`. Esto garantiza la cadena exacta `DXVK -> vkBasalt 64-bit -> lsfg-vk -> MangoHud v0.8.4 -> ICD`: `vkBasalt` procesa solo los frames reales (no los interpolados), MangoHud mide los FPS generados (post-LSFG) y desplaza al paquete del sistema (`0.6.9.1`).
- **`vkBasalt` 64-bit compatible con `lsfg-vk`**: `./scripts/setup_vkbasalt.sh` compila `vkBasalt v0.3.2.10` en 64 bits con [`tools/patches/vkbasalt-lsfg-compat.patch`](../tools/patches/vkbasalt-lsfg-compat.patch) (omite `VK_KHR_swapchain_mutable_format` en dispositivos compute-only sin `VK_KHR_swapchain`, respeta `VkPhysicalDeviceFeatures2` y cambia `imageUsage =` a `|=`). Se puede desactivar en caliente con la **flecha derecha** (`Right`) o en lanzamiento con **`--no-vkbasalt`** / `L2_VKBASALT=0`.
- **Verificación del guard `DISABLE_LSFG=1`**:
  ```bash
  DISABLE_LSFG=1 XDG_DATA_DIRS="$PWD/tools/lsfg_vk/xdg:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}" \
    vulkaninfo --summary >/dev/null && echo "GUARD_OK"
  ```

---

## 5. Compartir Pantalla en Discord sin Crashes (Linux X11 + PRIME Intel/NVIDIA)

### Causa raíz verificada (`coredumpctl`)
En portátiles híbridos Intel iGPU + NVIDIA PRIME (4 GB VRAM) bajo X11, los coredumps de **Discord Flatpak** (`--ozone-platform=x11`) muestran un fallo idéntico al compartir pantalla:
- **Por qué cae Discord**: `SIGTRAP` dentro de `/app/discord/modules/discord_voice/discord_voice.node` (aborto fatal de Chromium/Electron al intentar capturar/codificar por hardware con `OpenH264`/DMA-BUF un pixmap que reside en la otra GPU NVIDIA).
- **Por qué a veces cae también `L2.exe`**: capturar la **ventana concreta** (`XComposite`) puede forzar recreaciones del swapchain Vulkan (`VK_ERROR_OUT_OF_DATE_KHR`, error `-1000001004`) y aumentar la presión sobre los **4 GB de VRAM** (especialmente con `--lsfg` v1.0.0 activo), pudiendo provocar un `SIGSEGV` en `L2.exe`.

### Checklist antes de compartir pantalla
1. **Ajustes dentro de Discord** *(evita la mayoría de los `SIGTRAP` en X11 + PRIME)*:
   - **Ajustes → Avanzado → Aceleración de hardware**: **DESACTIVAR**.
   - **Ajustes → Voz y vídeo → Códec de vídeo**: **DESACTIVAR** *Aceleración de hardware* y *Códec de vídeo H.264 / OpenH264* (para que la CPU codifique por software en VP8/VP9).
2. **Capturar pantalla completa, NO la ventana de L2**:
   - Elige siempre **"Pantallas → Pantalla 1"** (escritorio entero) en lugar de **"Aplicaciones → L2.exe"**.
   - Así se lee el framebuffer ya compuesto por el escritorio sin tocar ni reiniciar el swapchain Vulkan de `L2.exe`.
3. **Presupuesto de VRAM en GPUs de 4 GB (ej. T1200)**:
   - Para streamear con máximo margen, lanza **sin `--lsfg`** (con `scx_lavd` ya sostiene 60 FPS nativos) o actualiza a **`lsfg-vk v2.0.0`** (~70% menos VRAM).
4. **Si Discord oficial (Flatpak) sigue fallando**:
   - Limpiar módulos de voz potencialmente corruptos:
     ```bash
     pkill -9 -f Discord || true
     rm -rf ~/.var/app/com.discordapp.Discord/config/discord/modules/
     ```
   - Alternativa recomendada en Linux: **Vesktop** (no usa `discord_voice.node`, usa Electron/WebRTC moderno y comparte audio de pantalla en Linux):
     ```bash
     flatpak install flathub dev.vencord.Vesktop
     ```
