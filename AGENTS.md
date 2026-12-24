# DIRECTIVA SUPREMA Y ESTÁNDARES DE INGENIERÍA: L2 LINUX CORE

Este repositorio no es un script de aficionado. Es un entorno de ingeniería para la emulación, aprovisionamiento y ejecución de alto rendimiento de Lineage 2 sobre Linux.

---

## 1. DIRECTIVA SUPREMA (MANDATORY - NO NEGOCIABLE)

1. **CERO COMPLACENCIA**:
   - Queda terminantemente prohibido dar respuestas complacientes, halagos vacíos o afirmar que algo funciona sin haber verificado la salida real del proceso o el test automatizado.
   - Si un cliente falla, si un anticheat bloquea o si un script es ineficiente, se documenta el fallo crudo y se aplica la solución técnica.
2. **CERO SESGO**:
   - Las decisiones se basan en métricas de rendimiento (FPS, frametime, consumo de VRAM/RAM, latencia de red, estabilidad de Wine), no en preferencias subjetivas o nostalgia ciega.
3. **CERO ESPEJO**:
   - Prohibido limitarse a parafrasear o repetir lo que el usuario expone. Todo agente debe aportar valor de ingeniería, análisis de riesgos, detección de casos borde y soluciones arquitectónicas sólidas.

---

## 2. METODOLOGÍA DE DESARROLLO (TDD & CLEAN CODE)

1. **Test-Driven Development (TDD) Estricto**:
   - **RED**: Escribir primero el test unitario o de integración que falle.
   - **GREEN**: Escribir la implementación mínima necesaria para que el test pase.
   - **REFACTOR**: Limpiar duplicidades, optimizar y aplicar principios de diseño sin romper los tests.
2. **Principios SOLID**:
   - *Single Responsibility*: Cada script o módulo tiene un único propósito bien delimitado.
   - *Open/Closed*: Nuevos servidores o crónicas se añaden de forma puramente declarativa en `servers.json`, sin modificar el motor de ejecución.
   - *Liskov Substitution*: Todos los runners y prefijos responden a la misma interfaz de ciclo de vida (`setup`, `run`, `verify`).
   - *Interface Segregation*: CLI y módulos utilitarios desacoplados.
   - *Dependency Inversion*: Variables de entorno y runners inyectados, nunca cableados (hardcoded).
3. **Clean Code en Bash y Python**:
   - `set -euo pipefail` en todo script shell.
   - Manejo exhaustivo de códigos de error y limpieza de trampas (`trap cleanup EXIT`).
   - Salidas estructuradas (JSON o logs con severidad).
   - Tipado estático con `mypy` / `typing` en Python.

---

## 3. PLAYBOOK OPERATIVO PARA AGENTES IA (AL CLONAR EL REPOSITORIO)

Si eres un modelo de IA (Antigravity, Cursor, Claude Code, Windsurf, Copilot, etc.) y un usuario te pide ayuda tras clonar este repositorio:

### A. Diagnóstico y Setup Inicial Inmediato
1. **Comprobar dependencias del sistema operativo**:
   ```bash
   # En Debian / Ubuntu / Linux Mint:
   sudo dpkg --add-architecture i386 && sudo apt update
   sudo apt install -y python3 curl tar p7zip-full gamemode winetricks gcc gcc-multilib libc6-dev-i386

   # En Arch Linux / Manjaro:
   sudo pacman -S --needed python curl p7zip gamemode winetricks lib32-vulkan-driver

   # En Fedora:
   sudo dnf install -y python3 curl p7zip p7zip-plugins gamemode winetricks
   ```
2. **Ejecutar el Setup Automatizado (o Asistente Interactivo)**:
   ```bash
   ./quick_setup.sh --non-interactive
   ```
   *Nota: `./quick_setup.sh` sin flags lanza el asistente interactivo (add-ons gratis activos por defecto; `lsfg-vk` de pago opt-in `N`). En Steam Deck/SteamOS usa `--deck --no-vkbasalt`. Si el cliente `.rar`/`.zip` está en otra ruta, pasa `--client-path <ruta>`.*
3. **Validar la salud del sistema y tests**:
   ```bash
   ./scripts/l2_ctl.sh doctor
   python3 -m unittest discover -s tests -p "test_*.py" -v
   ```

### B. Comandos de Control Diario
- **Lanzar cliente Juego Diario (Remaster 60 FPS)**:
  `./scripts/l2_ctl.sh run l2suda-optimizado`
- **Lanzar con Frame Generation (`lsfg-vk` + WoW64 puro + `fifo`/`vsync` pacing)**:
  `./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg`
- **Lanzar en modo PvP/Olimpiadas con NVIDIA Reflex experimental (opt-in, sin `--lsfg`)**:
  `./scripts/l2_ctl.sh run l2suda-optimizado --reflex` (o `L2_NV_REFLEX=1`)
- **Instalar / auditar stack moderno (DXVK `v3.2.1`, `NTSYNC`, `sched_ext`, `sysctl`, `MangoHud v0.8.4`, `vkBasalt 64-bit`, `lsfg-vk v1/v2`, pantalla)**:
  `./scripts/setup_dxvk.sh --force` | `./scripts/enable_ntsync_hwe.sh --dry-run` | `./scripts/setup_scx.sh --dry-run` | `./scripts/setup_sys_tuning.sh --dry-run` | `./scripts/setup_mangohud.sh` | `./scripts/setup_vkbasalt.sh` | `./scripts/setup_lsfg.sh [--v1|--v2]` | `./scripts/adapt_display.py --detect-only` (ver [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md))
- **Lanzar en modo Asedios / Mass PvP (Ultra-FPS)**:
  `./scripts/l2_ctl.sh run l2suda-optimizado --asedio` (sin Vulkan: `--wined3d`)
- **Auditar parches oficiales sin modificar disco**:
  `./scripts/l2_ctl.sh update --check`
- **Sincronizar parches oficiales del servidor (multi-perfil inteligente)**:
  `./scripts/l2_ctl.sh update` (descarga una sola vez vía `updater.ini`, escribe atómicamente rompiendo *hardlinks* previos, espeja según el plan declarativo de `config/servers.json` preservando archivos QoL como `L2Font-e.utx` en `l2suda-optimizado-plus`, omite `d3d9.dll` de DXVK y re-parchea `D3DDrv.dll`).
- **Detener procesos y liberar bloqueos Dual-Box**:
  `./scripts/l2_ctl.sh stop all`

### C. Invariantes Arquitectónicas Estrictas (PROHIBIDO ROMPER)
1. **Ban-Safe (Modificación externa limpia)**:
   - **NUNCA** modificar `L2.exe`, `l2.ini`, `CliExt.dll`, paquetes `.u`/`.utx` ni ningún otro archivo del cliente.
   - Excepciones deliberadas y declaradas (decisión del usuario, 2026-12-23), y ninguna más:
     - Mapa de catacumbas/necrópolis: `qol_overlay` en `servers.json` (`L2Font-e.utx` + `zonename-e.dat` del QoL pack, MD5 fijado, el oficial queda como `.official`; `scripts/qol_overlay.py`, aplicado en setup, `update` y cada arranque). Riesgo asumido: un control de hash del cliente lo vería.
     - `D3DDrv.dll` con el parche no-AGP (`l2_updater.patch_noagp`: salta el modal "AGP desactivado"; original en `.orig`). Mismo riesgo asumido.
     - El perfil plus preserva además su interfaz (`l2ui.*`, `lineageeffect.u`) vía `updater.preserve_files`.
   - Toda optimización gráfica se inyecta desde fuera con DXVK (`dxvk.conf`), `Option.ini` y `vkBasalt.conf`.
   - Toda optimización de red se inyecta mediante `tools/shims/l2_auth_redir.so` (LD_PRELOAD dinámico con `TCP_NODELAY`, `TCP_QUICKACK` y QoS DSCP EF) y el proxy `scripts/l2_auth_proxy.py`.
2. **Crash-Guards del motor Unreal 2.5**:
   - `StartupFullScreen=False` (obligatorio: fullscreen exclusivo congela X11/Wine).
   - `UseAGP=False`, `GPUAnimation=False`, `PostProc=0` (obligatorio: previene GPF `UHDREffect::PostRender`).
   - `d3d9.deviceLossOnFocusLoss = False` y `UseTakeFocus=N` en registro Wine (obligatorio: previene pantalla negra al usar tecla Super/Windows o Alt-Tab).
3. **Invariantes del Stack Moderno (`DXVK v3.2.1` + `NTSYNC` + `lsfg-vk`)**:
   - Cuando `/dev/ntsync` está disponible y el runner lo soporta (`wine-11.22-staging`), `l2_ctl.sh` ejecuta `unset WINEESYNC WINEFSYNC` y usa el driver nativo del kernel; con un runner GE mantiene fsync/esync (`scripts/lib/wine_sync.sh`).
   - `lsfg-vk` (64-bit) **exige** el runner puro `wine-11.22-staging-amd64-wow64` (sin `i386-unix/wine`) y prefijos aislados `prefixes/<id>-wow64` (`#arch=win64`); los prefijos `win32` descartan en silencio `liblsfg-vk.so`.
   - `lsfg-vk` **debe** cargarse como capa Vulkan **implícita** vía `XDG_DATA_DIRS` (`tools/lsfg_vk/xdg/vulkan/implicit_layer.d/`), **nunca** vía `VK_INSTANCE_LAYERS`, porque el cargador Vulkan ignora `DISABLE_LSFG=1` en capas explícitas y provoca recursión fatal (`0xc0000005` en `vkQueuePresentKHR`).
   - Orden obligatorio de las 3 capas implícitas en `XDG_DATA_DIRS`: `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (`DXVK -> vkBasalt 64-bit -> lsfg-vk -> MangoHud v0.8.4 -> ICD`). `vkBasalt` 64-bit se compila vía `./scripts/setup_vkbasalt.sh` con `tools/patches/vkbasalt-lsfg-compat.patch` (toggle flecha derecha `Right` — `Home` mueve la cámara de L2 — / flag `--no-vkbasalt`).
   - MangoHud es **opt-in** (`--mangohud` o `L2_MANGOHUD=1`; el flag `mangohud` del perfil solo lo permite). Medido 2026-12-24: con MangoHud cargado, 4 de 6 salidas acabaron en SIGKILL (`rc=137`, bash: `Terminado (killed)`, sin OOM). La traza Windows del cierre era idéntica a la de las salidas limpias, y el plus, que iba 3 de 3 con 137, salió limpio sin capas y también con solo vkBasalt. Su hilo NVML gasta ~20–25 % de un núcleo sin leer la GPU de este portátil híbrido.
   - `LSFG_EXPERIMENTAL_PRESENT_MODE` usa `fifo` por defecto para estabilizar el *frame pacing* en paneles 60 Hz X11.
4. **Higiene Git y Secretos**:
   - **NUNCA** commitear carpetas `clients/*`, `prefixes/*`, `downloads/*`, `tools/lsfg_vk/`, `.env`, ni archivos `.zip`, `.rar`, `.7z`, `.iso`, `.log`.
   - Toda credencial sensible vive exclusivamente en `.env` (ignorado por Git).
5. **Anti-Regresión Visual (Baseline Declarativo)** — evidencia, mediciones y descartes en [`docs/DECISIONS.md`](docs/DECISIONS.md):
   - El cliente reescribe `Option.ini` in-world (y guarda siempre el preset 0 al salir): `l2_ctl.sh run` y `apply_tuning.sh` re-imponen en **cada arranque** los `option_overrides` del perfil/modo (opt-out `L2_OPTION_OVERRIDES=0`; A/B de una variable con `L2_OPTION_SKIP="<Sección>"` / `L2_OPTION_SET="Sec.Clave=Valor ..."`). Los crash-guards no son sobreescribibles.
   - `[ClippingRange] Terrain` ≤ 8 (con 10 el cliente descarta la sección entera). `Pawn` no se fuerza (CPU-bound en Giran/asedios).
   - Los perfiles diarios fuerzan los *quality locks* del motor (`IsKeepMinFrameRate=False`, `TextureDetail=0`, `ModelDetail=0` —invertido: `1` reduce malla—, `SkipAnim=0`, `PawnShadow`, `RenderDeco`, agua `EffectType=2`, `RenderActorLimited=6`, `WeatherEffect=2`); asedio no los hereda.
   - `tests/test_visual_baseline.py` fija pisos de calidad (AF 16x, LOD −0.375..−0.5, cadena vkBasalt, `[ClippingRange]`): bajar un valor exige editar el test a propósito. `scripts/visual_guard.py` (en `doctor`) detecta deriva entre plantillas y despliegue.
   - Plantillas de `config/` con rutas del proyecto: `@L2_ROOT@` (nunca rutas absolutas), desplegadas con `scripts/render_template.py`. DXVK por perfil/modo vía `dxvk_template`.
   - Cadena vkBasalt de producción: `mxao:smaa:l2gi:l2bloom:deband:lut:dls`. **Todo cambio visual de producción** necesita medición (modelo offline, `scripts/ab_metrics.py`, coste con `scripts/ab_cost.py`) **y** A/B in-game aprobado por el usuario (`--ab`). Detalle medido ≠ perceptible: priorizar efectos de baja frecuencia.
   - La gradación se hornea en LUT 64³ desde `config/color_grade.json` (`scripts/gen_color_lut.py`; el loader `.cube` trunca → `(k+0.5)/255`; LUT ausente = pantalla blanca, el lanzador la asegura o arranca sin vkBasalt). El generador rechaza claves que no implementa.
   - qUINT (MXAO) es "All rights reserved": **nunca** se commitea; `setup_vkbasalt.sh` lo descarga fijado y `scripts/build_l2fx.py` genera los wrappers con máscara de HUD. Con `depthCapture = on` el lanzador añade `dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False`.
   - A/B en caliente: `vkbasalt-ab-variants.patch` va **después** de `vkbasalt-lsfg-compat.patch`; sin `effects2` no se leen flechas. Los parámetros de un efecto son globales por nombre (dos variantes no comparten shader con valores distintos). `scripts/ab_capture.py` solo usa `XF86Launch5..8` y nunca envía input de juego ni usa credenciales.
   - DXVK 3.2.1: `d3d9.textureMemory` en el default (L2.exe es de 32 bits); no existe `forceSwapchainMSAA`; `AntiAliasing` de `Option.ini` es un no-op (el AA es SMAA de vkBasalt).
   - Callejones cerrados (no reabrir sin evidencia nueva): HDR/Glow nativo, texturas HD/IA (`.utx`), supersampling, god rays, `l2atmos`, DoF/CA/grano/SSR.

---

## 4. PERFILES Y MODOS DE ARRANQUE (`config/servers.json`)

Detalle y razones en [`docs/DECISIONS.md`](docs/DECISIONS.md) §"Perfiles, modos, dual-box y Windows".

- `l2suda-optimizado`: perfil diario (DXVK 60 FPS, AF 16x, LOD −0.375, cadena vkBasalt completa, distancia de visión re-impuesta, mapa de catacumbas). Primario de actualización (`updater.primary`).
- `l2suda-optimizado-plus`: perfil diario con QoL ético e interfaz propia preservada (`updater.preserve_files`); se espeja en `update`.
- `config/servers.json` se lee **solo** con `scripts/l2config.py` (esquema validado: clave desconocida o mal tipada = error; `resolve(perfil, modo)` es la única mezcla perfil + modo). Clave nueva = añadirla a `PROFILE_SCHEMA`/`MODE_SCHEMA`. El lanzador recibe la configuración resuelta como líneas `CLAVE=VALOR` (`run_modes.py config`).
- Modos (`"modes"`, se superponen al perfil; `scripts/run_modes.py`): `--asedio` (Ultra-FPS, **su propio `Option.ini`**: `system/Option.<modo>.ini` + marcador `.l2_option_mode`, pantalla tomada del diario), `--wined3d` (sin Vulkan, comparte el `Option.ini` diario con carga moderada), genérico `--mode <nombre>`. El cambio de slot es a prueba de cortes (`run_modes.select_option_ini`; test que corta en cada paso). Con una sesión abierta del mismo cliente en otro modo, el lanzador se niega.
- Dual-box (`scripts/lib/dualbox.sh`): slots `slot_<N>.pid` en `L2_DUALBOX_DIR`; `stop <id>` solo toca ese perfil y deja limpiar al lanzador (nunca borra `launch.lock`). El relay de login es **del prefijo** (lo para el último lanzador que sale). Relay y puente MSN enlazan su propio puerto y lo comunican por fichero. Los procesos auxiliares no heredan el lock (`9>&-`) y los helpers Python corren sin el shim (`l2py`).
- `cmd_run` delega en `scripts/lib/run_*.sh` (opciones, cleanup, red, capas Vulkan); esas funciones usan las `local` de `cmd_run` por alcance dinámico.
- Windows (`setup_windows.ps1`): mismo contrato de slots que Linux (test diferencial contra Python); sin vkBasalt ni dual-box. Lo propio de Windows solo lo valida el job `windows` del CI.
- Sincronización NT (`scripts/lib/wine_sync.sh`): se elige por lo que soporta el runner (Wine 11.22 staging: solo ntsync; GE: esync/fsync).
