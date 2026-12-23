# Guía de Fine-Tuning: Optimización Externa y Rendimiento para Lineage 2

Este documento detalla las optimizaciones **100% externas y ban-safe** recomendadas para maximizar la estabilidad, el *frame pacing* y la legibilidad de Lineage 2 Interlude (UE2.5) en Linux.

> [!IMPORTANT]
> **Política Ban-Safe**: NUNCA modifiques `L2.ini`, `L2.exe`, `CliExt.dll` ni paquetes `.utx` (salvo las dos excepciones declaradas en `AGENTS.md` §3.C.1: mapa de catacumbas y parche no-AGP de `D3DDrv.dll`). Toda optimización gráfica se aplica desde fuera mediante `dxvk.conf`, `Option.ini`, `vkBasalt.conf` y el stack moderno documentado en [`MODERN_STACK_GUIDE.md`](MODERN_STACK_GUIDE.md).

---

## 1. Configuración de DXVK `v3.2.1` (`dxvk.conf`)

DXVK traduce Direct3D 9 a Vulkan. `scripts/apply_tuning.sh` despliega automáticamente `config/dxvk.conf.template` (o `dxvk.siege.conf.template` en asedios) junto a `L2.exe` y en `drive_c/dxvk.conf`:

```ini
# Límite de FPS calibrado para paneles 60 Hz y mínimo input lag
d3d9.maxFrameRate = 60
d3d9.presentInterval = 0
d3d9.maxFrameLatency = 1

# Filtro anisotrópico forzado a x16 (en perfil diario) y LOD bias sutil
d3d9.samplerAnisotropy = 16
d3d9.samplerLodBias = -0.375

# Estabilidad de buffers y Alt-Tab en Wine/X11
d3d9.deferSurfaceCreation = True
d3d9.allowFse = False
d3d9.deviceLossOnFocusLoss = False

# Compilación paralela de pipelines (Graphics Pipeline Library en DXVK v3.2.1)
dxvk.enableGraphicsPipelineLibrary = Auto
dxvk.numCompilerThreads = 4
```

*Nota: `dxvk.enableAsync`, `dxvk.latencySleep` y `d3d9.cachedDynamicBuffers` están obsoletos/eliminados en DXVK `v3.2.1`, y `d3d9.cachedWriteOnlyBuffers = True` se evita porque fuerza memoria de sistema cacheada (regresión PCIe en GPU). Para sobrescribir el límite de FPS en tiempo de ejecución usa `DXVK_CONFIG="d3d9.maxFrameRate=30"` (no `DXVK_FRAME_RATE`).*

---

## 2. Sincronización NT, WoW64 y Frame Generation (`--lsfg`)

- **NTSYNC nativo**: con kernel Linux `>= 6.14` (`/dev/ntsync`), `scripts/l2_ctl.sh` desactiva automáticamente `WINEESYNC`/`WINEFSYNC` en `wine-11.22-staging`.
- **Frame Generation (`lsfg-vk v1.0.0`)**: opt-in con `./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg`, usando el runner puro `wine-11.22-staging-amd64-wow64`, capa implícita vía `XDG_DATA_DIRS` y `LSFG_EXPERIMENTAL_PRESENT_MODE=fifo`. Ver [`MODERN_STACK_GUIDE.md`](MODERN_STACK_GUIDE.md).

---

## 3. Crash-Guards de `Option.ini`

Antes de cada arranque, `scripts/l2_ctl.sh` ejecuta `scripts/patch_option_ini.py` de forma idempotente y atómica (preservando CRLF) para garantizar bajo `[Video]`:

```ini
UseAGP=False
GPUAnimation=False
PostProc=0
StartupFullScreen=False
```

Estos valores evitan el GPF `UHDREffect::PostRender` y el congelamiento de fullscreen exclusivo bajo X11/Wine.

---

## 4. Tipografía y Fuentes (Solución al "Bug de las Letras Borrosas o Cuadros")

El cliente de L2 depende estrictamente de la fuente **Tahoma** de Windows. Si el prefijo Wine no la encuentra, utiliza fuentes sustitutas de Linux que no respetan el espaciado de celdas del chat y los menús, provocando que el texto se corte.

* Solución automatizada: `scripts/provision_prefix.sh` inyecta automáticamente `corefonts` y `tahoma` en `windows/Fonts/`.
