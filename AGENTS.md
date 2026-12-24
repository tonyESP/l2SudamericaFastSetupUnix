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
5. **Anti-Regresión Visual (Baseline Declarativo)**:
   - El cliente reescribe `Option.ini` in-world (los sliders de Opciones no representan rangos extendidos) y degradaba `[ClippingRange]` en silencio (10/8/8/8 → 8/6/4/6). Por eso `l2_ctl.sh run` y `apply_tuning.sh` re-imponen en **cada arranque** los `option_overrides` del perfil en `config/servers.json` (opt-out: `L2_OPTION_OVERRIDES=0`). Los crash-guards no son sobreescribibles.
   - Verificado 2026-12-21 en partida real: con `Terrain=10` el cliente descarta toda la sección in-world y vuelve a 8/6/4/6 (aunque no se abra Opciones); valores dentro de rango (p.ej. asedio `StaticMesh=6`, `Actor=3.5`) sobreviven. `Terrain` no debe superar 8. Verificado 2026-12-21 (salida limpia, Opciones sin abrir): el cliente **siempre** guarda al salir el preset 0 de la UI (`Terrain/Actor/StaticMesh/StaticMeshLod` = 8/6/4/6, tabla en `nwindow.dll` `execSetTerrainClippingRange`), así que 8/8/8/8 solo existe al arrancar gracias a la re-imposición. A/B de pop-in 2026-12-23 en la plaza de Giran (8/8/8/8 frente a 8/6/4/6 fijado con `L2_OPTION_SET`): sin diferencia visible, toda la plaza cae dentro de `StaticMesh=4`; pendiente una vista larga de campo abierto. Para A/B de una sola variable usar `L2_OPTION_SKIP="<Sección>"` / `L2_OPTION_SET="Sec.Clave=Valor ..."` (los crash-guards siguen intocables); `L2_OPTION_OVERRIDES=0` quita también `IsKeepMinFrameRate=False` (niebla más cercana) y mezcla variables.
   - `Pawn` (distancia de personajes) **no** se fuerza: es CPU-bound en Giran/asedios y queda al slider in-game.
   - `tests/test_visual_baseline.py` fija pisos de calidad (AF 16x, LOD entre -0.375 y -0.5, cadena vkBasalt, `[ClippingRange]`); bajar un valor exige editar el test a propósito. `scripts/visual_guard.py` (también en `doctor`) detecta deriva entre plantillas y archivos desplegados.
   - Las plantillas de `config/` con rutas del proyecto usan `@L2_ROOT@` (nunca una ruta absoluta) y se despliegan con `scripts/render_template.py`.
   - Plantilla DXVK por perfil declarativa vía `dxvk_template` en `servers.json` (asedio: `dxvk.siege.conf.template`).
   - Verificado 2026-12-21: `AntiAliasing=2` en `Option.ini` es un no-op bajo DXVK (sin MSAA, sin crash); el AA real es SMAA de vkBasalt.
   - Desensamblado de `engine.dll` (2026-12-21): `RenderActorLimited` 1→50, 2→100, 3→200, 4→300, 5→400, ≥6→10000 actores; `WeatherEffect` 0/½/×1/×2 partículas. Perfiles diarios fuerzan `RenderActorLimited=6`, `WeatherEffect=2` vía `option_overrides [Video]`; asedio se mantiene en 2/0 (test).
   - DXVK 3.2.1 **no** tiene `d3d9.forceSwapchainMSAA` (verificado en el binario) ni forzado de alpha-to-coverage. `d3d9.textureMemory` se deja en el default (100): `0` no aporta calidad y arriesga agotar el espacio de direcciones del `L2.exe` de 32 bits. `smaaThreshold=0.10` (0.05 suavizaba el texto de la UI).
   - Fase B (2026-12-21): `tonemap:vibrance:curves` horneados en LUT 64³ (`scripts/gen_color_lut.py`, fuente `config/color_grade.json`). El loader `.cube` de vkBasalt **trunca** (`(unsigned char) 255*x`) → se escribe `(k+0.5)/255`; LUT ausente = pantalla blanca → `l2_ctl.sh run` la asegura y si falla arranca sin vkBasalt. 33³ daba 2.9/255 de error en sombras; 64³ ≤ 1.4/255. Un pase de dither al final es inútil (cada pase vkBasalt ya escribe 8 bits). A/B: `L2_VKBASALT_CONF=<ruta>`.
   - Calidez (2026-12-21, aprobada in-game): `white_balance` en `config/color_grade.json` (`temp 0.8`, protección `0.55..0.80`) se aplica antes del tonemap como ganancias en luz lineal que conservan la luma. Los tonos con canal máx ≥ 0.80 (texto de UI, nombres cian, telas blancas) quedan intactos: con la protección por defecto 0.85..1.0, el texto gris de los carteles viraba a amarillo. `temp 0.5` era indistinguible de producción (calidez ON/OFF ×1.15 vs ×1.13); con 0.8 sube a ×1.31. Descartado: SMAA SweetFX con predicación por depth (umbral 0.05, blend lineal), porque endurecía todo el texto (contraste de bordes del chat ×1.67 vs ×1.25) y los carteles escriben depth.
   - Gamut map (2026-12-22, **aprobado in-game**, A/B ← frente a ↑): auditoría de 7 escenas (OFF vs producción) → la cadena recortaba por canal (12 % de píxeles de mundo, 29 % al atardecer, −30 % de detalle de nubes) y sobresaturaba el follaje (S 0.71 vs 0.51). `gamut_map {knee 0.8}` en `config/color_grade.json` comprime solo croma hacia la luma propia con hombro suave (tono y luma conservados, blancos/grises intactos; una versión que comprimía el canal máx oscurecía el blanco puro 255→236 y se descartó). Con `gamut_map` los pasos intermedios no se recortan. Coste: rojos/magentas puros de UI bajan (HP 247→196–208), el usuario no lo percibe. La LUT 64³ no sigue la curvatura en dos esquinas (amarillos casi blancos, azules casi negros): 99.96 % de píxeles reales ≤ 1.5/255, peor 7.3/255 (test acotado). Donde el juego ya trae el cielo recortado (14 % aun con OFF) ninguna gradación lo recupera. Después ganó también `photo` (Gardens of Eva, afueras de Giran, templo): producción = gamut + `Vibrance 0.22`/`Saturation 0.04` (antes 0.34/0.08; saturación −0.03..0.05 en follaje/agua/cielo sin perder brillo; solo pierde algo de dorado al atardecer). `prev` (era gamut) queda como herramienta A/B; LUT candidatas en PNG vía `config/l2fx/l2_lut.fxh` (el `lut` nativo admite un único `lutFile`; textura ausente = vkBasalt revienta, el lanzador las genera antes). Atmósfera `l2atmos` perdió su A/B (duplicaba la niebla nativa y lavaba monumentos): herramienta. Las flechas también mueven la cámara de L2 (cambian la variante) y con la ventana sin foco L2 baja a 1 FPS (la capa no ve las teclas de `ab_capture.py`).
   - Bloom `l2bloom` (2026-12-22, **aprobado in-game** en el templo de Goddard; en producción tras SMAA): halo solo alrededor de fuentes de luz reales (fuego, faroles, magia, luces festivas). Medido en dos rondas: +6..7/255 cálido junto a las antorchas, 0 en suelo, HUD y nombres; la GPU da ~1.5× el modelo offline (`scripts/bloom_model.py`, misma forma). Reglas que salieron de vistas previas con capturas reales: emisión por medias de bloques 4×4 (nombres/carteles escriben depth y con emisión por píxel tenían halos de neón), umbral pseudo-HDR 6 (sRGB ≈ 240), color de la fuente visible y energía del pseudo-HDR, fuentes neutras al 20 % (piel quemada (255,255,218) = color del núcleo de una llama; el fuego se distingue por el naranja que lo rodea), cielo al 15 % (un atardecer velaba todo), HUD bit-exacto. Sin fuego no hace nada (Gardens of Eva, plaza de Giran: 0 píxeles en el modelo). (Durante su A/B, ↓ era producción sin bloom; hoy `--ab` usa ↓ para MXAO de 24 muestras.) Coste en ms pendiente de medir (MangoHud demasiado ruidoso).
   - Fake GI `l2gi` (2026-12-22, **aprobado in-game** y en producción tras SMAA, antes de `l2bloom`; medido en campo: sombra sobre césped +5/+3 niveles, oliva y translúcida, césped al sol intacto; lago: agua intacta; templo de Einhasad: sin daño; +0.83 ± 0.07 ms de GPU (`scripts/ab_cost.py`: cadena sin GI +2.99 ms sobre OFF 1.90 ms, total 5.71 ms/frame en la T1200); durante su A/B ↓ era producción sin `l2gi`): luz indirecta en pantalla con *gather* bilateral por log-profundidad (shader propio, no Glamarye: su desenfoque plano teñía personajes con el fondo lejano). Sangrado de color multiplicativo acotado entre croma propio y del entorno (un tinte relativo a la media volvía magenta los objetos grises sobre césped), relleno solo en sombras profundas con el tono propio. HUD y cielo bit-exactos. Modelo `scripts/gi_model.py <capturas>`; detalles en `docs/SHADER_ROADMAP.md` §6.3.
   - Fase C1 (2026-12-21): los perfiles diarios re-imponen además los *quality locks* del motor (desensamblado `engine.dll`/`nwindow.dll`): `[Video] IsKeepMinFrameRate=False` (`True` = modo baja calidad global: −2 mips, fuerza ModelDetail/SkipAnim, sin sombras de pawn, niebla cercana), `TextureDetail=0` (resolución completa), `ModelDetail=0` (**invertido**: `1` *reduce* malla), `SkipAnim=0`, `PawnShadow=True`, `RenderDeco=True` y `[L2WaterEffect] IsUseEffect=True, EffectType=2` (reflejo completo). Asedio no los hereda. vkBasalt: `debandAvgdiff/Middiff` 1.2/1.1 (mismo debanding, más detalle de baja amplitud; no bajar de 1.0) y `dlsSharpness=0.30` (0.40 re-afilaba los escalones que SMAA acaba de suavizar).
   - A/B de grade: `L2_COLOR_GRADE=<json>` junto con un `L2_VKBASALT_CONF` cuyo `lutFile` sea propio; `gen_color_lut.py ensure --forbid-lut` impide reescribir la LUT compartida `tools/vkbasalt/luts/l2_remaster.cube`. El generador rechaza claves de grade que no implementa (antes las ignoraba en silencio).
   - Fase C2 (2026-12-21): oclusión ambiental **MXAO** (qUINT) al inicio de la cadena vkBasalt con `depthCapture = on`. Verificado in-game: el depth capturado es el correcto (Z estándar, ni invertido ni al revés). qUINT es "All rights reserved": **nunca** se commitea; `setup_vkbasalt.sh` lo descarga fijado a `98fed77b` y `scripts/build_l2fx.py` genera `tools/vkbasalt/l2fx/` con la máscara de HUD (las ventanas del HUD de L2 limpian el depth a 0 exacto → se tratan como cielo, sin halos). El lanzador añade `dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False` a `DXVK_CONFIG` solo si la config usa depth, y `build_l2fx.py sanitize` quita efectos cuyo `.fx` falte (vkBasalt aborta con ellos). Calidad de muestreo `MXAO_GLOBAL_SAMPLE_QUALITY_PRESET=1` (8 muestras). A/B 2026-12-23 frente a 24: −0.2..−0.6 % de grano y ≤0.18/255 de diferencia en zonas estáticas (qUINT ya filtra su salida) por +0.27 ± 0.09 ms → no se promueve; la luz que se percibió en las farolas era `l2bloom`/`l2gi`, iguales en ambas. La variante A/B usa el wrapper `l2_mxao_ab.fx`, que renombra ese uniform porque vkBasalt fija los uniforms por nombre en todos los efectos y no pasa claves como macros. Parámetros A2c aprobados: `MXAO_SSAO_AMOUNT=1.2`, `MXAO_SAMPLE_RADIUS=3.0`, `MXAO_FADE_DEPTH_END=0.6` (~1.5 ms toda la cadena). Los carteles de tienda y nombres flotantes **sí** escriben depth. Toggle vkBasalt: flecha derecha (`Home` mueve la cámara). La ventana Opciones muestra `WeatherEffect=2` como "None": OK/Apply lo baja durante la sesión.
   - Fase D (2026-12-22, **A/B in-game hecho**: `l2ws` mide +5..28 % de detalle a media/larga distancia, HUD idéntico, mismo coste GPU, pero el usuario **no percibe diferencia** con `dls`; producción sigue con `dls` y `l2ws` se conserva como herramienta; ver [`docs/SHADER_ROADMAP.md`](docs/SHADER_ROADMAP.md)): nitidez solo sobre el mundo `l2ws` (`config/l2fx/l2_world_sharpen.fx`, shader propio, sí se commitea) como sustituto de `dls`. Máscara por depth sobre el 3×3 completo (HUD = depth 0 y cielo = depth 1 intactos), fuerza 0.30 cerca → 0.60 lejos, *clamp* al rango 3×3 (sin halos), solo luma, umbral de ruido 1.5/255. Config A/B `config/vkBasalt.worldsharp.conf.template` (idéntica a producción salvo `dls→l2ws`; test anti-deriva), desplegada por `apply_tuning.sh`: `L2_VKBASALT_CONF=tools/vkbasalt/vkBasalt.worldsharp.conf ./scripts/l2_ctl.sh run l2suda-optimizado`; `L2WS_DEBUG = 1` pinta la máscara. Compilación offline con el reshadefx de vkBasalt: `./scripts/build_fxc.sh` → `tools/vkbasalt/fxc/fxc` (el test la usa si existe). Texturas HD/IA y supersampling descartados (exigen tocar `.utx`/hook en `L2.exe`, o encogen la UI de píxel fijo).
   - A/B en caliente (2026-12-22): `tools/patches/vkbasalt-ab-variants.patch` (se aplica **después** de `vkbasalt-lsfg-compat.patch`) construye sobre el mismo swapchain las cadenas `effects`, `effects2`, `effects3`… y las alterna con `variantKeyN` (por defecto `Up`/`Down`/`Left`; `Right` sigue apagando todo). Sin `effects2` no se reservan imágenes ni se leen flechas (producción intacta). Config `config/vkBasalt.ab.conf.template` (hoy: 1=producción, 2=producción con MXAO de 24 muestras `mxaoab`, 3=sonda de profundidad `l2dp`; `ab_capture.py`/`ab_cost.py` detectan el perfil del `L2.exe` en marcha para leer su log): `./scripts/l2_ctl.sh run l2suda-optimizado --ab` (equivale a `L2_VKBASALT_CONF=tools/vkbasalt/vkBasalt.ab.conf`). Con la config de producción solo funciona `Right`: las demás flechas no se leen a propósito. Las flechas se leen globalmente (también al escribir en el chat). Los parámetros de un efecto son globales por nombre: dos variantes no pueden usar el mismo shader con valores distintos. `setup_vkbasalt.sh` recompila **también la capa 32-bit** (la que cargan los perfiles diarios) y guarda un sello del set de parches en `<lib>.patches-sha256` (rebuild automático si cambia, anterior en `<lib>.prev`). Verificado in-game en 32-bit (2026-12-22, >30 min estable). `toggleKey`/`variantKeyN` aceptan listas `:` (`Up:XF86Launch5`): la segunda tecla (`XF86Launch5..8`, ignorada por L2) la usa `scripts/ab_capture.py`, bucle automático que alterna modos y captura la ventana con `XGetImage` en `captures/ab/` (git-ignored) **sin enviar input de juego ni usar credenciales** (nunca automatizar login ni movimiento: riesgo de ban).
   - Hoja de ruta de shaders propios (2026-12-22): [`docs/SHADER_ROADMAP.md`](docs/SHADER_ROADMAP.md) recoge capacidades reales de vkBasalt (texturas **persistentes** entre frames, RGBA16F, mips; sin compute, sin `source="key"`, una sola `technique` por archivo), la trampa de `ReShade.fxh` (`RESHADE_DEPTH_INPUT_IS_REVERSED 1` por defecto: nuestro Z es estándar), licencias usables, y el plan: medir `1−d` en el borde del pop-in → `scripts/ab_metrics.py` (SSIM + S-CIELAB ΔE00) → `l2_atmos.fx` (perspectiva aérea que oculta el pop-in) → `l2_bloom.fx` (máscara HUD) → Glamarye Fake GI. Lección: detalle medido ≠ perceptible; priorizar efectos de baja frecuencia.
   - HDR/Glow nativo es un callejón cerrado (requiere `env.int` y está bloqueado en la sección `.l2shdc` del servidor); `user.ini` está cifrado (Ver413).

---

## 4. PERFILES Y MODOS DE ARRANQUE (`config/servers.json`)

- `l2suda-optimizado`: Perfil diario con DXVK (`d3d9.maxFrameRate=60`, `AF 16x`, `LOD -0.375`), vkBasalt (`mxao:smaa:l2gi:l2bloom:deband:lut:dls`; gradación horneada en LUT 64³ desde `config/color_grade.json`), y rango de visión expandido re-impuesto en cada arranque (`option_overrides`: `Terrain=8` (máximo del motor), `Actor/StaticMesh/StaticMeshLod=8`). Mapa de catacumbas (`qol_overlay`). Primario de actualización (`updater.primary: true`).
- `l2suda-optimizado-plus`: Perfil diario con QoL ético (mapas de Catacumbas/Necrópolis en `L2Font-e.utx` y mejoras de visibilidad) + `vkBasalt` 32/64-bit (pre-LSFG en `--lsfg`). Se espeja automáticamente en `update` preservando `preserve_files`.
- `config/servers.json` se lee **solo** con `scripts/l2config.py` (`load` valida el esquema: una clave desconocida o mal tipada es un error, no se ignora; `resolve(perfil, modo)` es la única mezcla perfil + modo; CLI `l2config.py validate | check <id> | get <id> <campo> [--mode M]`). Clave nueva en `servers.json` = añadirla a `PROFILE_SCHEMA`/`MODE_SCHEMA`.
- Modos (`"modes"`, se superponen al perfil; `scripts/run_modes.py`, 2026-12-23: los perfiles `l2suda-asedio`, `l2sudamerica-interlude` y `l2suda-clan-mod` eran copias completas del cliente, ~40 GB, y solo se usaba el diario):
  - `--asedio`: Ultra-FPS para Mass PvP sin vkBasalt, sombras ni post-procesado (`Option.siege.ini.template`: `Pawn=3.0`, `SkipAnim=1`, `ModelDetail=1`; `dxvk.siege.conf.template`). Tiene **su propio `Option.ini`**: al cambiar de modo el activo se guarda como `system/Option.<modo>.ini` (`diario`/`asedio`, marcador `system/.l2_option_mode`) y entra el del otro modo, así los ajustes in-game de un modo no pasan al otro. Con una sesión abierta del mismo cliente en el otro modo, el lanzador se niega. El dxvk.conf del modo se despliega en cada arranque como `system/dxvk.asedio.conf`. La pantalla es común: el `Option.ini` del modo toma viewport/resolución/Hz de `Option.diario.ini` y el `dxvk.asedio.conf` el `d3d9.maxFrameRate` del `dxvk.conf` diario (`adapt_display.py --like-option-ini/--like-dxvk-conf`).
  - `--wined3d`: respaldo sin Vulkan (WineD3D/OpenGL; fuerza `d3d9=b;dxgi=b` porque `system/` lleva el `d3d9.dll` de DXVK). Comparte el `Option.ini` diario pero con carga moderada (`RenderActorLimited=4`, `WeatherEffect=1`, agua `EffectType=1`; misma distancia de visión) y `__GL_THREADED_OPTIMIZATIONS=0` por defecto (WineD3D ya tiene su hilo CSMT).
  - Genérico: `--mode <nombre>`. Claves permitidas: `run_modes.MODE_KEYS` (test).
  - El cambio de slot es a prueba de cortes (`run_modes.select_option_ini`: Option.ini → `Option.<activo>.ini`, marcador, `Option.<nuevo>.ini` → Option.ini; test que mata el cambio en cada paso). `apply_tuning.sh`/`quick_setup.sh` devuelven primero el slot al diario, se niegan con el cliente abierto y `--force` guarda copia fechada (`Option.ini.bak-<fecha>`).
- Dual-box (`scripts/lib/dualbox.sh`): cada lanzador guarda en el primer hueco libre `slot_<N>.pid` = `PID PERFIL SLOT PREFIJO` en `L2_DUALBOX_DIR` (por defecto `/tmp/l2_dualbox_$UID`; los tests usan uno propio). Un segundo lanzador del mismo cliente en otro modo se niega; un PID reutilizado no cuenta (se exige `l2_ctl.sh` en su cmdline). `stop <id>` solo toca ese perfil: cierra L2.exe y su wineserver y deja que el lanzador limpie (proxy, MSN, telemetría, prewarm); nunca borra `launch.lock`. Una señal durante la preparación termina el lanzador (no arranca el juego con el proxy ya parado). El auth relay es del **prefijo** (`relay_<prefijo>.pid` = `PID PUERTO`): dos clientes de un prefijo comparten wineserver y este conecta con el entorno del primero, así que el segundo reutiliza el relay y lo para el último lanzador que sale (bajo `launch.lock`; los procesos auxiliares se lanzan con `9>&-` para no heredar el lock). El relay y el puente MSN enlazan su propio puerto (`scripts/listen_port.py`: avanzan si está ocupado; `L2_AUTH_PROXY_PORT`/`L2_MSN_PORT` explícitos lo fijan) y lo escriben en un fichero tras `listen()`, que el lanzador espera (sin `ss`, sin carrera). El *pinning* de CPU va por paridad del slot. `stop` para cada prefijo con el wineserver de su runner (`-wow64` → runner WoW64).
- Windows (`setup_windows.ps1`, `setup_windows.cmd`): mismo contrato de slots que Linux (`Option.<modo>.ini` + `.l2_option_mode`, mismo orden a prueba de cortes; test diferencial contra `run_modes.select_option_ini`), `dxvk.asedio.conf` vía `DXVK_CONFIG_FILE`. La reinstalación conserva los ajustes del jugador (sello `.l2_windows_setup`), `-RemoveDxvk` solo borra el `d3d9.dll` cuyo SHA-256 es el de DXVK, el acceso directo ejecuta una copia en `%LOCALAPPDATA%\L2Sudamerica` con `-ErrorBox`, y los errores de `-Run` van a `run.log`. `-Run` toma un mutex con nombre por cliente durante el cambio de slot y el parcheo (dos accesos directos a la vez). TDD en Linux con `scripts/dev/get_pwsh.sh`; lo propio de Windows (PowerShell 5.1, `%ProgramFiles%`, rutas 8.3) solo lo valida el job `windows` del CI (skill `l2-dev-verification`).
- Sincronización NT (`scripts/lib/wine_sync.sh`): se elige por lo que el runner soporta, leído de sus binarios (medido 2026-12-23: `wine-11.22-staging` solo ntsync, sin esync/fsync; GE-Proton8 solo esync/fsync).

