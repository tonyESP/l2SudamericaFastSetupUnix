---
name: l2-graphics-tuning
description: Perfil gráfico seguro de máxima calidad en modo ventana para Lineage 2 (DXVK + vkBasalt en producción, WineD3D como respaldo --wined3d) y configuración de teclas F1-F12 en portátiles Linux.
---

# L2 Graphics & Input Tuning (DXVK + vkBasalt / Linux)

Guía de configuración estable para obtener máxima nitidez y distancia de dibujado en Lineage 2 Interlude sin provocar crashes de shaders ni bloqueos de teclado en portátil. Producción: DXVK + vkBasalt (sección 3). WineD3D solo como respaldo (`--wined3d`). Fuente de verdad de valores: `config/servers.json` (`option_overrides`), `config/vkBasalt.conf.template`, `config/color_grade.json` y `tests/test_visual_baseline.py`; esta guía no repite cifras que cambian.

## 1. Perfil seguro de máxima calidad en `system/Option.ini`

Con cualquier backend (DXVK o el respaldo WineD3D) se pueden subir al máximo texturas, modelos y distancia de dibujado, pero **hay que evitar** las opciones de shader/postprocesado que rompen `D3DDrv.dll`:

- **Seguras al máximo**:
  - `TextureDetail=0` (máxima resolución de texturas)
  - `ModelDetail=0` (máximo detalle de modelos)
  - `[ClippingRange]` `Terrain=8` (máximo del motor: con 10 el cliente descarta la sección entera), `Actor/StaticMesh/StaticMeshLod=8`
  - `UseTrilinear=True`, `UseSpecular=True`
- **Modo ventana 1080p**:
  - `StartupFullScreen=False`
  - `GamePlayViewportX=1920`, `GamePlayViewportY=1008` (o resolución útil sin tapar barra)
- **Obligatorias para estabilidad (evitar GPF)**:
  - `UseAGP=False` (complementado con `D3DDrv.dll.noagp`)
  - `GPUAnimation=False` (evita crash en `UD3DRenderDevice::GetVertexShader`)
  - `PostProc=0`
  - `AntiAliasing=0`

## 2. Teclas de función `F1`–`F12` en portátiles (HP ZBook / Action Keys)

### Síntoma
- El juego no detecta `F1`, `F2`, `F3`... directamente porque el teclado envía teclas multimedia (`Brillo`, `Volumen`, etc.) salvo que se pulse `Fn`.

### Solución
1. **Atajo rápido (`Fn Lock`)**: probar `Fn + Shift` o `Fn + Esc` según modelo de portátil.
2. **Solución permanente (BIOS)**: en HP ZBook Fury G8 entrar en BIOS (`F10`) -> `Advanced` -> `Built-In Device Options` -> desactivar **`Action Keys Mode`** (`Disabled`). Con esto `F1`–`F12` funcionan directos en L2 y las teclas multimedia pasan a usar `Fn`.

## 3. Perfil Avanzado DXVK + vkBasalt + MangoHud (Ban-Safe)

Para llevar el cliente más allá de WineD3D sin tocar `l2.ini` (cifrado RSA) ni paquetes `.utx` (salvo la excepción declarada `qol_overlay` en `servers.json`: mapa de catacumbas `L2Font-e.utx` + `zonename-e.dat` con MD5 fijado, y `D3DDrv.dll` no-AGP):

- **DXVK (`dxvk.conf`)**:
  - `d3d9.maxFrameRate` = Hz del panel (60–144, lo ajusta `scripts/adapt_display.py`; `--asedio` hereda el mismo límite).
  - Ritmo de presentación y latencia: ver `config/dxvk.conf.template` (`dxvk.latencySleep` ya no existe en DXVK 3.x; Reflex experimental con `--reflex`).
  - `dxvk.allowFse = False`, `d3d9.deviceLossOnFocusLoss = False` (mantiene el dispositivo D3D9 activo y evita pantallas negras irrecuperables al pulsar la tecla Windows/Super o hacer Alt-Tab; complementado con `UseTakeFocus=N` en Wine X11 Driver).
  - `d3d9.samplerAnisotropy = 16`, `d3d9.samplerLodBias = -0.375`, `d3d9.clampNegativeLodBias = False`, `d3d9.seamlessCubes = True`, `dxvk.numCompilerThreads = 4` (evita *shimmer*/trama en DXT de 2006 y contención de hilos en dual-box).
- **Sistema y Red (`l2_ctl.sh`, `l2_auth_redir.so`, `l2_auth_proxy.py`)**:
  - Perfil diario `l2suda-optimizado` (DXVK + cadena vkBasalt, `AF=16x`) y modos de arranque sobre el mismo cliente (`servers.json` `modes`, `scripts/run_modes.py`):
    1. `--wined3d`: respaldo sin Vulkan (WineD3D, carga moderada: `RenderActorLimited=4`, `WeatherEffect=1`, agua `EffectType=1`).
    2. `--asedio`: días de asedio / Mass PvP Ultra-FPS (`vkbasalt=false`, DXVK `AF=4x`/`LOD=0.0`, `ModelDetail=1`, `SkipAnim=1`, `PawnShadow=False`, `RenderDeco=False`, `WeatherEffect=0`, `RenderActorLimited=2`, `L2WaterEffect.IsUseEffect=False`, `Pawn=3.0`, `[Audio]` sin música/voz `.ogg`, `[Damage]` sin `HP+/MP+/CP+/EXP+`).
  - **Ergonomía Dual-Box y Escritorio**:
    - `--asedio` tiene su propio `Option.ini` (`system/Option.<modo>.ini` + `.l2_option_mode`); `WindowsInfo.ini`, `iwo/*` y `crest/*` se comparten porque es el mismo cliente.
    - Silenciado automático de audio en las instancias adicionales (`winepulse.drv=d;winealsa.drv=d` cuando `has_active_l2=1`).
    - Las dos instancias de un mismo prefijo comparten un único auth relay (el wineserver conecta con el entorno de la primera); lo para el último lanzador que sale.
    - Aceleración de ratón Wine desactivada (`MouseSpeed=0`, `MouseThreshold1=0`, `MouseThreshold2=0` en `prefixes/*/user.reg`) para giro de cámara lineal 1:1.
    - Lanzadores `.desktop` e icono [l2-icon.png](../../config/l2-icon.png) en `config/` (`l2suda-optimizado.desktop`; `l2suda-asedio.desktop` lanza `--asedio`).
  - Pinning Dual-Box automático (`taskset` + `WINE_CPU_TOPOLOGY`): slots impares en hilos primarios (`0..7`) y pares en hilos SMT (`8..15`) (cada lanzador toma el primer slot libre), un auth relay por prefijo (enlaza desde `21060` y avanza si el puerto está ocupado; lo comunica por fichero), omisión de `ram_prewarm` redundante si ya hay `L2.exe` activo, `gamemoderun` y `MangoHud` **opt-in** (`--mangohud` / `L2_MANGOHUD=1`; cargado provocó `rc=137` en 5 de 7 salidas).
  - Red por socket sin privilegios (`L2_TCP_NODELAY=1`, en 32 y 64 bits con `$LIB`): `TCP_NODELAY` blindado en `setsockopt`, `TCP_QUICKACK`, `TCP_THIN_LINEAR_TIMEOUTS`, `TCP_THIN_DUPACK` e `IP_TOS=0xb8` (DSCP EF / Wi-Fi WMM Voz `AC_VO`) tanto en `l2_auth_redir.so` como en `l2_auth_proxy.py`.
- **Post-procesado Vulkan 32-bit (`vkBasalt` en `l2suda-optimizado`)**:
  - **Perfil anterior (backup `vkBasalt.conf.bak-remaster`)**: `effects = deband:smaa:vibrance:curves:cas` (`Vibrance=0.38`, `Contrast=0.45`, `casSharpness=0.65`).
  - **Perfil Remaster actual (`l2suda-optimizado`)**: `effects = mxao:smaa:l2gi:l2bloom:deband:lut:dls` (gradación de `config/color_grade.json` —balance de blancos, gamut map, tonemap, vibrance, curvas— horneada en LUT 64³ por `scripts/gen_color_lut.py`, emparejada con `Gamma=1.000000` neutro en `Option.ini`; `l2gi`/`l2bloom` son shaders propios en `config/l2fx/`; valores exactos en las plantillas; toggle en vivo con la flecha derecha `Right`).
  - **Motor UE2.5 (`clients/l2suda-optimizado/system/Option.ini`, backup `Option.ini.bak-pre-grad`)**: `Gamma=1.000000`, `PostProc=0`, `L2WaterEffect.EffectType=2`, `[ClippingRange]` re-impuesto en cada arranque (`Terrain=8`, `Actor=8`, `StaticMesh=8`, `StaticMeshLod=8`; `Pawn` queda al slider in-game).
  - Mantener `AntiAliasing=0`, `UseAGP=False`, `GPUAnimation=False` y `PostProc=0` en `Option.ini` (con `GPUAnimation=True` crashea en Gatekeeper/ciudad; `PostProc>0`, especialmente `PostProc=3` / HDR, provoca GPF en `FD3DRenderInterface::SetPixelShaderConstant <- UHDREffect::PostRender`; `AntiAliasing>0` puede bloquear `depthCapture` en Vulkan/DXVK). `l2_ctl.sh` sanea automáticamente `UseAGP=False`, `GPUAnimation=False` y `PostProc=0` antes de cada arranque.

