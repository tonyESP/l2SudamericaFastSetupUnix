# L2 Sudamérica (Interlude) en Linux — Informe de Ingeniería

Este documento registra el diagnóstico completo, las optimizaciones gráficas, de red y dual-box, y la arquitectura final que ejecuta **L2 Sudamérica (Interlude x10)** de forma reproducible bajo Linux/Wine desde [`scripts/l2_ctl.sh`](../scripts/l2_ctl.sh).

## 1. Perfiles de Cliente y Cadena de Montaje

Dos perfiles declarativos en [`config/servers.json`](../config/servers.json) y [`config/downloads.json`](../config/downloads.json), más modos de arranque sobre el mismo cliente:

1. **`l2suda-optimizado` (Perfil Diario)**:
   - DXVK `v3.2.1` 32-bit (`d3d9.dll`, `dxgi.dll`, GPL `Auto`, `numCompilerThreads = 4`, `maxFrameRate = 60`, `presentInterval = 0`, `maxFrameLatency = 1`, `allowFse = False`, `deviceLossOnFocusLoss = False`, `samplerAnisotropy = 16`, `samplerLodBias = -0.375`; sin `d3d9.cachedWriteOnlyBuffers = True`).
   - `vkBasalt` 32-bit en swapchain Vulkan (`effects = mxao:smaa:l2gi:l2bloom:deband:lut:dls`, gradación en LUT 64³ desde `config/color_grade.json`, `dlsSharpness = 0.30`, toggle en vivo **flecha derecha** (`Right`)).
   - `Option.ini`: `Gamma=1.000000`, `PostProc=0`, `GPUAnimation=False`, `AntiAliasing=0`, `L2WaterEffect.EffectType=2`, `[ClippingRange]` re-impuesto en cada arranque (`Terrain=8`, máximo del motor; `Actor/StaticMesh/StaticMeshLod=8`).
   - Primario del updater oficial (`updater.primary: true`).
2. **`l2suda-optimizado-plus` (Perfil Diario + QoL Ético)**:
   - Igual que el diario (DXVK + vkBasalt), preservando `preserve_files` (mapas de Catacumbas/Necrópolis en `L2Font-e.utx` y mejoras de visibilidad). Espejado en `update`; comparte el resto del cliente por enlaces duros.
   - Admite `--lsfg` (`lsfg-vk` implícito + Wine 11.22 WoW64 puro + `LSFG_EXPERIMENTAL_PRESENT_MODE=fifo`).

Modos (`"modes"` en `servers.json`, `scripts/run_modes.py`):

- **`--asedio` (Asedio / Mass PvP Ultra-FPS)**: DXVK puro (`vkbasalt: false`, `dxvk.siege.conf.template`: `samplerAnisotropy = 4`, `samplerLodBias = 0.0`) y su propio `Option.ini` (`Option.siege.ini.template`: `ModelDetail=1`, `SkipAnim=1`, `PawnShadow=False`, `RenderDeco=False`, `WeatherEffect=0`, `RenderActorLimited=2`, `L2WaterEffect.IsUseEffect=False`, `Pawn=3.0`, música/voz `.ogg` a `0.0`, sin textos flotantes `HP+/MP+/CP+/EXP+`). Al cambiar de modo, el `Option.ini` activo se guarda como `system/Option.<modo>.ini`.
- **`--wined3d` (Respaldo sin Vulkan)**: WineD3D clásico; fuerza `d3d9=b;dxgi=b`. El parche no-AGP de `D3DDrv.dll` (`l2_updater.patch_noagp`, aplicado en setup y en cada `update`) suprime el modal bloqueante de AGP desactivado.

### Hallazgos Críticos de Estabilidad (Verificados)
- `PostProc=3` (HDR nativo UE2.5) provoca GPF en `FD3DRenderInterface::SetPixelShaderConstant <- UHDREffect::PostRender`.
- `GPUAnimation=True` provoca crashes al cambiar de zona/ciudad.
- **Profundidad**: las primeras pruebas con `DisplayDepth.fx` daban un buffer vacío, pero desde el 2026-12-21 `depthCapture = on` captura el Z correcto (verificado in-game) y MXAO y `l2gi` dependen de él ([`DECISIONS.md`](DECISIONS.md), Fase C2).
- `FakeHDR.fx` + `casSharpness=0.72` + `LOD bias -0.5` + `deband` posterior generan trama/moiré sobre DXT 2006.
- **`l2_ctl.sh` Crash-Guard**: antes de cada lanzamiento fuerza `UseAGP=False`, `GPUAnimation=False`, `PostProc=0` y `StartupFullScreen=False` preservando saltos CRLF en `Option.ini`.

---

## 2. Solución al Bloqueo de Login (`WSAAsyncSelect`) y Red Transatlántica

### Diagnóstico de Login y Latencia Real (`45.235.99.29`)
- Ojo: `45.235.99.29` es solo el **servidor de login** (`:2106`). La partida va a otra máquina, `172.233.14.135:7777` (Linode/Akamai São Paulo, `minrtt` ~225–230 ms desde España, medido 2026-12-24; ver `docs/DECISIONS.md` §Red).
- `l2.lineage2sudamerica.com` (`45.235.99.29`, Argentina) tiene un suelo físico (`minrtt` BBR medido en vivo con `ss -tin`) de **~270.5 ms** y un SYN-proxy anti-DDoS en el puerto `2106`.
- Wine sobrescribía `WSAAsyncSelect(FD_CONNECT)` con `FD_READ` antes de recibir el `SYN-ACK`, bloqueando el login.
- Además, las capturas en vivo sobre el puerto `7777` mostraron **`ato:40`** (Delayed ACK de Linux de hasta 40 ms), que penalizaba el encadenado rápido de paquetes de *target* (`Action` → `MyTargetSelected`) y *skills*.

### Implementación Por Socket (`LD_PRELOAD` + Proxy)
- **Shim C 32/64-bit (`tools/shims/l2_auth_redir.c`)**:
  - Redirige puerto `2106` a `127.0.0.1:L2_AUTH_PROXY_PORT` (`21060`, `21061`... en dual-box).
  - Por cada socket `AF_INET` `SOCK_STREAM` (preservando `errno` de `EINPROGRESS` y sin tocar `sysctl` globales): aplica `TCP_NODELAY=1` (blindado en `setsockopt()`), `TCP_THIN_LINEAR_TIMEOUTS=1`, `IP_TOS=0xb8` (DSCP EF / Wi-Fi WMM Voz `AC_VO`) y rastrea hasta **1024 FDs** en un bitset atómico (`uint64_t[16]`) para re-armar **`TCP_QUICKACK=1`** tras cada `recv`/`recvfrom`/`recvmsg` (ignorando sockets UDP/IPC). Todos los símbolos `orig_*` se resuelven en un constructor (`__attribute__((constructor))`).
- **Relay TCP (`scripts/l2_auth_proxy.py`)**: multiplexado con `selectors.DefaultSelector()`, límite `max_connections=64`, `idle_timeout=300.0`, `SO_KEEPALIVE`, half-close `SHUT_WR` y los mismos flags TCP de baja latencia.
- **Telemetría persistente**: `l2_ctl.sh` muestrea cada 30 s `ss -tin state established '( dport = :7777 )'` hacia `net_telemetry.log` (recortado a 200 líneas al salir).

---

## 3. Dual-Box, Ergonomía e Instalador Reproducible

- **Pinning de CPU y Dual-Box**: cada lanzador toma el primer slot libre; los slots impares van a los hilos primarios (`0..7`) y los pares a los SMT (`8..15`); el auth relay enlaza su propio puerto (desde `21060`) y lo comunica al lanzador; omisión de `ram_prewarm` redundante y **silenciado automático de audio** en las ventanas adicionales (`winepulse.drv=d;winealsa.drv=d`).
- **UI/Barras/Crests**: diario y asedio son el mismo cliente, así que comparten `WindowsInfo.ini`, `iwo/*` y `crest/*`; solo `Option.ini` es propio de cada modo.
- **Ratón lineal 1:1**: `scripts/provision_prefix.sh` desactiva aceleración (`MouseSpeed=0`, `MouseThreshold1=0`, `MouseThreshold2=0` en `user.reg`).
- **Lanzadores e Icono**: icono extraído de `L2.exe` en [`config/l2-icon.png`](../config/l2-icon.png) y accesos `.desktop` en `config/` para diario y asedios.
- **Plantillas Git**: [`config/dxvk.conf.template`](../config/dxvk.conf.template), [`config/dxvk.siege.conf.template`](../config/dxvk.siege.conf.template), [`config/Option.optimized.ini.template`](../config/Option.optimized.ini.template), [`config/Option.siege.ini.template`](../config/Option.siege.ini.template) y [`config/vkBasalt.conf.template`](../config/vkBasalt.conf.template), inyectadas dinámicamente con [`scripts/apply_tuning.sh`](../scripts/apply_tuning.sh).

## 4. Ejecución y Verificación

```bash
# Ejecutar tests automatizados
python3 -m unittest discover -s tests -p "test_*.py" -v

# Lanzar L2 Sudamérica (Diario / QoL+LSFG / Asedio / Sin Vulkan)
./scripts/l2_ctl.sh run l2suda-optimizado
./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg
./scripts/l2_ctl.sh run l2suda-optimizado --asedio
./scripts/l2_ctl.sh run l2suda-optimizado --wined3d
```
