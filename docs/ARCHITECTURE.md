# Arquitectura del Sistema de Ejecución y Automatización de L2

Este documento describe la arquitectura de software, aislamiento y ejecución desatendida desarrollada para ejecutar los perfiles declarativos de **Lineage 2 Interlude (Sudamérica)** sobre Linux: dos clientes (`l2suda-optimizado`, `l2suda-optimizado-plus`) y modos de arranque que se superponen a ellos (`--asedio`, `--wined3d`; `modes` en `servers.json`). Para el detalle del stack moderno (`DXVK v3.2.1` + `NTSYNC` + `lsfg-vk` WoW64), consulta [`MODERN_STACK_GUIDE.md`](MODERN_STACK_GUIDE.md).

---

## 1. Mapa de Aislamiento y Componentes

El inventario completo y verificado por test (`tests/test_architecture_index.py`) vive en [`docs/architecture/`](architecture/INDEX.md):
- **Mapa de módulos y enrutado por tarea**: [`architecture/INDEX.md`](architecture/INDEX.md)
- **Estándares de ingeniería (Python, Bash, PowerShell, seguridad, TDD)**: [`architecture/STANDARDS.md`](architecture/STANDARDS.md)
- **Contratos entre subsistemas**: [`architecture/CONTRACTS.md`](architecture/CONTRACTS.md)
- **Guía de code review multi-agente**: [`architecture/REVIEW.md`](architecture/REVIEW.md)
- **Registro de decisiones y mediciones**: [`DECISIONS.md`](DECISIONS.md)
- **Plantilla SDD para cambios futuros**: [`architecture/specs/TEMPLATE.md`](architecture/specs/TEMPLATE.md)

```text
<raíz del repo>/
├── config/       <── servers.json, downloads.json, plantillas (@L2_ROOT@) y shaders config/l2fx/
├── scripts/      <── Orquestación (l2_ctl.sh, lib/*.sh), utilidades Python y scripts/dev/ (CI)
├── tools/        <── runners/, dxvk_32/, mangohud/, lsfg_vk/, patches/ y shims/ (l2_auth_redir.c)
├── prefixes/     <── Prefijos Wine aislados (<id> y <id>-wow64)
├── clients/      <── Clientes (l2suda-optimizado, l2suda-optimizado-plus)
└── docs/         <── architecture/ (SDD), DECISIONS.md, guías y especificaciones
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
