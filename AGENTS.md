# L2 LINUX CORE — DIRECTIVA E INVARIANTES

Entorno de ingeniería para ejecutar y mantener **Lineage 2 Interlude (L2 Sudamérica)** en Linux (Wine + DXVK) y Windows.
Este archivo es el **Tier 0** (siempre cargado): contiene solo reglas no negociables y el enrutado al contexto preciso.

---

## 1. Directiva suprema (no negociable)

1. **Cero complacencia**: prohibido afirmar que algo funciona sin verificar la salida real del proceso o test. Si algo falla, documentar el fallo crudo y aplicar la solución técnica.
2. **Cero sesgo**: decisiones guiadas por métricas (FPS, frametime, VRAM/RAM, latencia, estabilidad de Wine), no por nostalgia ni suposiciones.
3. **Cero espejo**: aportar análisis crítico, detección de riesgos y casos borde en lugar de parafrasear al usuario.
4. **TDD y Clean Code**: ciclo estricto RED → GREEN → REFACTOR, SOLID, `set -euo pipefail` en Bash y `mypy` + Python 3.12 (ver niveles de dependencia en [`docs/architecture/STANDARDS.md`](docs/architecture/STANDARDS.md)).

---

## 2. Enrutado de contexto (lee solo lo que toca tu tarea)

| Contexto | Fuente de verdad |
|---|---|
| Dónde está cada script y qué tests ejecutar | [`docs/architecture/INDEX.md`](docs/architecture/INDEX.md) |
| Estándares Python, Bash, PowerShell, seguridad y TDD | [`docs/architecture/STANDARDS.md`](docs/architecture/STANDARDS.md) |
| Contratos entre subsistemas (`servers.json`, slots, dual-box, Vulkan, MSN, stats) | [`docs/architecture/CONTRACTS.md`](docs/architecture/CONTRACTS.md) |
| Por qué se tomó cada decisión, mediciones y descartes | [`docs/DECISIONS.md`](docs/DECISIONS.md) |
| Plantilla SDD para cambios no triviales | [`docs/architecture/specs/TEMPLATE.md`](docs/architecture/specs/TEMPLATE.md) |
| Guía de code review multi-agente | [`docs/architecture/REVIEW.md`](docs/architecture/REVIEW.md) |
| Stack moderno (DXVK, NTSYNC, `sched_ext`, `--lsfg`) | [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md) |
| Runbooks / skills operativas | `.agents/skills/` (symlink `.claude/skills -> ../.agents/skills`) |
| Memoria episódica entre sesiones | Engram MCP (`mem_context` / `mem_search`) antes de re-investigar |
| Roadmap de shaders / tareas pendientes | [`docs/SHADER_ROADMAP.md`](docs/SHADER_ROADMAP.md) · [`docs/PENDING_TASKS.md`](docs/PENDING_TASKS.md) |

### Flujo de una tarea (también para subagentes)
1. **Qué hacer**: el encargo recibido o [`docs/PENDING_TASKS.md`](docs/PENDING_TASKS.md) (solo trabajo abierto, por prioridad). Antes de investigar, `mem_search` en Engram.
2. **Qué leer**: la fila de [`INDEX.md`](docs/architecture/INDEX.md) §1 para tu tarea y solo las secciones que enlaza. No cargues documentos enteros "por si acaso"; [`DECISIONS.md`](docs/DECISIONS.md) se consulta con `grep`, viñeta a viñeta.
3. **Cómo hacerlo**: TDD y verificación según la skill `l2-dev-verification` (incluye cómo trabajar si el usuario está jugando).
4. **Cómo cerrarlo, en el mismo commit**: código + test + el documento que cambia — `INDEX.md` si creas o borras un script, `CONTRACTS.md` si cambia una interfaz, `DECISIONS.md` con la evidencia, una línea en "Hechas" de `PENDING_TASKS.md`. Cada dato vive en un solo sitio; los demás enlazan.

---

## 3. Comandos base

- Setup: `./quick_setup.sh` (desatendido: `--non-interactive`; Steam Deck: `--deck --no-vkbasalt`).
- Entorno de desarrollo (una vez por checkout): `git config core.hooksPath scripts/dev/git-hooks` (hooks compartidos) y `scripts/dev/setup_venv.sh` (`.venv` con el mypy y Pillow fijados del CI). No saltar los hooks con `--no-verify` sin permiso del usuario.
- Salud y verificación: `scripts/dev/check.py` (bucle rápido sobre lo cambiado) | `./scripts/l2_ctl.sh doctor` | `python3 -m mypy` | `python3 -m unittest discover -s tests -p "test_*.py"` | `scripts/dev/ci_replay.sh` | Windows en Linux: `PATH="$(scripts/dev/get_pwsh.sh):$PATH" python3 -m unittest tests.test_windows_setup`.
- Juego: `./scripts/l2_ctl.sh run l2suda-optimizado` | Plus + Frame Gen: `--lsfg` | Asedio: `--asedio` | Sin Vulkan: `--wined3d` | Métricas: `--mangohud` | Parches: `update [--check]` | Stats: `stats` | Parar: `stop all`.

---

## 4. Invariantes inviolables

1. **Ban-Safe (externo)**: nunca modificar `L2.exe`, `l2.ini`, `CliExt.dll` ni paquetes UI/scripts. Nunca automatizar login, movimiento o input de juego. Excepciones declaradas (decisiones del usuario, 2026-12-23 y 2026-12-25):
   - Mapa de catacumbas: `qol_overlay` en `config/servers.json` (`L2Font-e.utx` + `zonename-e.dat`, MD5 fijado, respaldo `.official`; `scripts/qol_overlay.py`).
   - Parche no-AGP de `D3DDrv.dll` (`l2_updater.patch_noagp`, respaldo `.orig`).
   - Lectura pasiva del tráfico propio del GameServer (`scripts/l2items/`, `scripts/research/gs_*_probe.py`): solo lectura, nunca se envía ni reenvía nada; solo inventario, almacén y libro de recetas propios y el nombre del personaje propio (lista blanca cerrada con test en `l2items/protocol.py`, ampliarla lo decide el usuario); capturas y datos del personaje (nombre, cantidades, inventario) nunca en git. Ver [`docs/research/GS_NET_CAPTURE.md`](docs/research/GS_NET_CAPTURE.md).
   - El perfil `l2suda-optimizado-plus` preserva además su interfaz (`updater.preserve_files`).
2. **Crash-guards UE2.5**: `StartupFullScreen=False`, `UseAGP=False`, `GPUAnimation=False`, `PostProc=0`, `d3d9.deviceLossOnFocusLoss = False` y `UseTakeFocus=N` en registro Wine. No sobreescribibles.
3. **Stack moderno y capas Vulkan**:
   - Sincronización NT elegida según soporte real del runner (`scripts/lib/wine_sync.sh`: Wine 11.22 staging usa `/dev/ntsync`; GE mantiene `fsync`/`esync`).
   - `lsfg-vk` exige runner `wine-11.22-staging-amd64-wow64`, prefijo `<id>-wow64` y carga **implícita** vía `XDG_DATA_DIRS` (nunca `VK_INSTANCE_LAYERS`: rompe `DISABLE_LSFG=1`). `LSFG_EXPERIMENTAL_PRESENT_MODE=fifo` por defecto.
   - Orden obligatorio en `XDG_DATA_DIRS`: `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (`DXVK -> vkBasalt -> lsfg-vk -> MangoHud -> ICD`).
   - MangoHud es **opt-in** (`--mangohud` / `L2_MANGOHUD=1`): cargado, la mayoría de las salidas acaban en `rc=137` y gasta ~20–25 % de núcleo en NVML (`DECISIONS.md` §Estabilidad).
4. **Higiene Git y secretos**: nunca commitear `clients/`, `prefixes/`, `downloads/`, `tools/lsfg_vk/`, `data/`, `.env`, archivos comprimidos ni `.log`. Credenciales solo en `.env`. Commits cortos, sin prefijos `feat:`/`fix:` ni `Co-Authored-By`.
5. **Baseline visual y shaders**:
   - Re-imposición en cada arranque de `option_overrides` (`[ClippingRange] Terrain <= 8`, `Pawn` libre, quality locks diarios; asedio no los hereda). `tests/test_visual_baseline.py` y `scripts/visual_guard.py` protegen pisos de calidad.
   - Cadena `vkBasalt`: `mxao:smaa:l2gi:l2bloom:deband:lut:dls` (toggle `Right`; LUT 64³ asegurada antes de arrancar; qUINT nunca en Git; con `depthCapture = on` se desactivan `enableUnifiedImageLayouts` y `enableMemoryDefrag`).
   - Todo cambio visual de producción exige medición offline + coste (`ab_cost.py`) + A/B in-game aprobado (`--ab`). Callejones cerrados: HDR/Glow nativo, texturas HD/IA, supersampling, god rays, `l2atmos`, DoF/CA/grano/SSR.
6. **Perfiles, dual-box, plantillas y Windows**:
   - `config/servers.json` se lee mediante `scripts/l2config.py` (protocolo `CLAVE=VALOR` hacia el lanzador; `rows` para recorrer todos los perfiles). Ningún otro `json.load()` de ese archivo.
   - `--asedio` tiene `Option.ini` propio por slot (`.l2_option_mode`); `--wined3d` comparte el diario con carga moderada.
   - Relay de login compartido por prefijo Wine; `launch.lock` nunca se borra y los helpers lo cierran (`9>&-`). Helpers Python síncronos corren sin el shim (`l2py`; daemons `&` usan `env -u LD_PRELOAD python3 ... 9>&- &`).
   - Plantillas con `@L2_ROOT@` vía `scripts/render_template.py`. `setup_windows.ps1` mantiene paridad de slots con Linux (`l2suda-optimizado` y `--asedio`).
