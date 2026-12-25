# Tareas pendientes — L2 Linux Core

Solo trabajo **abierto**, por prioridad (P0 → P1 → P2; dentro de cada una, de arriba abajo). Cada tarea: evidencia, primer paso y criterio de "hecho".
Al cerrar una tarea, en el mismo commit: una línea en "Hechas" (fecha + commit), la evidencia en [`DECISIONS.md`](DECISIONS.md) y, si cambia una regla o interfaz, [`AGENTS.md`](../AGENTS.md) / [`architecture/CONTRACTS.md`](architecture/CONTRACTS.md). El detalle de lo ya hecho está en git y en Engram, no aquí.

---

## ▶ Estado y siguiente (2026-12-25)

- Lote 4 del review completo, con prueba en partida real. T1, T4, T4b y T5 cerrados (ver Hechas y `DECISIONS.md`). T9 completo (pasos 1–5): guardas de documentación, hooks de git, guarda de Claude Code (comprobada en vivo tras reiniciar), `.venv` con el mypy del CI, subagentes `l2-reviewer`/`l2-verifier` y `scripts/dev/check.py`.
- **Siguiente sin juego**: T8 (seguridad y deuda), revisada con los subagentes nuevos; después T10 (repo para IA al estado del arte). T9 sigue como mantenimiento continuo (skill `l2-context-maintenance`). **Con juego**: T2 (tirones en campo) y el pop-in en campo abierto (T3).
- **Decidido 2026-12-25**: T6 sin descifrar nada del cliente (inventario por `iwo/` + catálogo público); T7 solo notificaciones desde nuestro backend, con Gemini por `.env`. Falta diseñar ambos.

---

## P0 — Contexto para agentes

### T9. Documentación y enrutado para agentes (mantenimiento continuo)
- **Objetivo**: que cualquier agente o subagente, que nace solo con `CLAUDE.md` + `AGENTS.md` + su encargo, llegue al archivo justo sin cargar de más (evitar *context rot*).
- **Reglas** (comprobadas por `tests/test_architecture_index.py`): `AGENTS.md` < 9 KB y `CLAUDE.md` < 4 KB (Tier 0); este archivo < 12 KB y "Hechas" de una línea por entrada; un dato vive en un solo sitio y los demás enlazan.
- **Al terminar cualquier tarea**: si un agente tuvo que buscar algo que el índice no le dio, añadir la fila o el enlace que faltaba.
- **Plan (2026-12-25), en orden**:
  1. ~~Mantenimiento automático~~ **hecho 2026-12-25**: test que falle ante rutas muertas (`scripts/…`, `tests/…`, `docs/…`) en cualquier documento para agentes; skill `l2-context-maintenance` con la auditoría periódica (tamaños, duplicados, datos caducados).
  2. ~~Hook de pre-commit en git~~ **hecho 2026-12-25**, común a todos los agentes: rutas prohibidas, estilo del mensaje, chequeos rápidos de lo cambiado y guardas de documentación.
  3. ~~Barreras de Claude Code~~ **hechas 2026-12-25** (`.claude/settings.json`): escritura en `clients/`/`prefixes/` bloqueada; edición en sitio del lanzador bloqueada con `L2.exe` abierto.
  4. ~~Subagentes del proyecto~~ **hecho 2026-12-25** (`.claude/agents/`): revisor de solo lectura (`REVIEW.md`) y verificador (`l2-dev-verification`).
  5. ~~Bucle rápido sobre lo cambiado~~ **hecho 2026-12-25**: `scripts/dev/check.py`; elige los tests por su propio código (no por `INDEX.md`, que podría desfasarse).

---

## P1 — Rendimiento

### T2. Tirones (0.1 % mín ≈ 1 FPS)
- **Evidencia**: medición con foco del 2026-12-23 (`DECISIONS.md` §Rendimiento): en Giran 277–342 ms con el hilo principal ocupado; 1–4 s en teleports y cargas; ningún tirón con lectura de disco ni compilación de shaders. Giran 2026-12-24: tirones solo en los 15 s de carga.
- **Hipótesis restantes**: carga de zona en teleport, recolección de basura del motor, nuestras propias capturas (`XGetImage`, ~0.4 s).
- **Primer paso**: una sesión de farmeo en campo con `perf_probe record` + `--mangohud` (CSV con `Shift_L+F2`); alinear picos de frametime con teleports y entradas a ciudad. Comparar con y sin `./scripts/l2_ctl.sh prewarm`.
- **Hecho cuando**: cada tipo de tirón está identificado y los evitables mitigados (medido con el 0.1 % mín).

---

## P1 — Seguridad y deuda técnica

### T8. Hallazgos de la revisión SDD (2026-12-24)
- **Descargas sin fijar / sin SHA-256**: fijar versión o commit y verificar SHA-256 en `provision_prefix.sh`, `setup_runner.sh`, `setup_mangohud.sh`, `setup_lsfg.sh`, `setup_scx.sh` y `setup_vkbasalt.sh` (ramas móviles `slim` / `master`); rellenar `sha256` en `config/downloads.json` (vacío en las 4 entradas).
- **Directorio dual-box en `/tmp`**: default de `L2_DUALBOX_DIR` a `${XDG_RUNTIME_DIR}` (fallback `/tmp` con `0700`, propietario verificado y sin symlink).
- **Escritura atómica (CWE-377)**: sustituir los temporales predecibles `.tmp.<pid>` (`gen_color_lut.py`, `l2_msn_bridge.py`, `run_modes.py`, `adapt_display.py`, inline en `setup_lsfg.sh`) por `l2paths.atomic_write_bytes` / `render_template.write_atomic`.
- **`LD_PRELOAD` y empaquetado**: limitar el shim a la invocación de Wine en vez de exportarlo; quitar `sys.path.insert` dentro de funciones (`visual_guard.py`, `_lut_issue`); planificar un layout de `scripts/` sin *split-brain*.
- **`scripts/l2_msn_bridge.py`** (módulo dios): modularizar cuando se retome T7.
- **Primer paso**: las dos primeras viñetas (pequeñas, con test cada una). **Hecho cuando**: no quedan viñetas.

---

### T10. Repo para IA: del "bien configurado" al estado del arte (tras T8)
Hueco detectado el 2026-12-25 al cerrar T9. Cada paso termina con test o evidencia, como el resto.
1. **Una sola memoria**: Engram es la fuente de verdad; `MEMORY.md` de Claude Code queda solo con preferencias de estilo que remiten a Engram. Hecho cuando AGENTS.md lo diga y no haya datos duplicados entre ambas.
2. **Respuesta al editar**: hook `PostToolUse` (`Edit|Write`) que pase `bash -n` + ShellCheck al `.sh` recién editado y avise sin bloquear. Hecho con test del script y prueba en vivo.
3. **Permisos preaprobados**: lectura y verificación habituales (`git status/diff/log`, `check.py`, suite, `grep`) en `.claude/settings.json`; nada que escriba fuera del repo. Hecho con la lista revisada contra el historial (`/fewer-permission-prompts`).
4. **Estrenar los subagentes** en T8: `l2-reviewer` revisa los commits de T8 y `l2-verifier` los verifica; ajustar sus definiciones con lo que falle o sobre.
5. **Evals de agentes**: 5–10 tareas típicas del repo (añadir flag al lanzador, perfil en `servers.json`, fallo de ShellCheck, cambio de contrato...) con criterio de éxito comprobable, ejecutables por un subagente limpio. Medir antes/después de cada cambio de documentación de contexto. Hecho cuando haya línea base registrada en `DECISIONS.md`.

---

## P1 — Gráficos

### T3. Shaders propios y calidad visual
- Plan y estado en [`SHADER_ROADMAP.md`](SHADER_ROADMAP.md) §8. En producción: `l2bloom`, `l2gi`, gradación con LUT. Descartados: ver `DECISIONS.md`.
- **Pendiente**:
  - Pop-in en **campo abierto** (en ciudad no hay diferencia; `DECISIONS.md` §Anti-regresión visual).
  - Medir el coste de `l2bloom` por separado con `ab_cost.py`.
  - Mirar las antorchas tras el arreglo del texel de `l2bloom` (sin A/B in-game todavía).
- **Ideas sin empezar** (cada una con modelo offline + vista previa + `--ab` + criterio de rechazo, como `l2gi`):
  - Luz principal cálida / relleno frío (de noche: luna fría, antorchas cálidas; normales por depth).
  - Variante cálida sin `l2bloom` que proteja las altas luces (medir % de píxeles recortados).
  - Candidatos para el margen de GPU (~60 % libre en Giran): `l2gi` con más muestras/radio, SMAA en su preset más alto, `MXAO_SMOOTHNORMALS`.

---

## P2 — Proyectos a medias

### T6. Motor de estadísticas PvE/PvP (fair-play)
- **Spec**: [`L2_TELEMETRY_STATS_SPEC.md`](L2_TELEMETRY_STATS_SPEC.md). Contrato de lo hecho: [`architecture/CONTRACTS.md`](architecture/CONTRACTS.md) §8.
- **Hecho**: fase 1 de sesiones, red y fallos (`scripts/l2_stats.py`, `./scripts/l2_ctl.sh stats`), probada con una partida real.
- **Decisión (2026-12-25)**: 100 % ban-safe, ningún `.dat` Ver413 se descifra. Objetivo nuevo del usuario: lista de objetos por personaje, también del almacén, como base de proyectos de progresión del personaje.
- **Falta**: utilidad de inventario y recetas (propuesta en [`research/GS_NET_CAPTURE.md`](research/GS_NET_CAPTURE.md)) + catálogo Interlude público. CSV de MangoHud (opt-in).
- **Límite conocido**: dos clientes del **mismo** perfil a la vez comparten `last_run_<id>.log` y sus muestras de red se cuentan en ambas sesiones.

### T7. Plugins del puente MSN
- **Spec**: [`MSN_BRIDGE_SPEC.md`](MSN_BRIDGE_SPEC.md) §6. **Decisión (2026-12-25)**: el MSN del juego queda solo para notificaciones y avisos que manda nuestro backend (canales sin `0xCE`); nada de chat ni de reenviar mensajes de terceros. IA: Gemini (clave en `.env`), sin IA local; sus respuestas, ancladas en datos (catálogo de T6), no de memoria del modelo.
- **Falta**: lista de notificaciones que valen la pena y si Discord/Telegram entran como fuente de avisos.
- Pendiente técnico: certificado Passport de CA raíz a hoja `CA:FALSE` (verificar antes que wininet de Wine lo acepta). Privacidad: todo texto de `ChatWnd` viaja en claro al GameServer (`0xCE`).

### Restos menores
- Windows sin dual-box ni cadena de efectos (vkBasalt solo existe en Linux); acceso directo y `-ErrorBox` sin probar a mano en un PC de jugador.
- `ci_replay.sh` no funciona desde un worktree de git: lanzarlo desde el checkout principal.

---

## Notas transversales

- **Ban-safe siempre**: nunca automatizar login, movimiento ni input de juego; el bucle de capturas solo usa `XF86Launch5..8`. Credenciales solo en `.env`.
- **Backups de librerías**: `setup_vkbasalt.sh` solo guarda una versión anterior (`<lib>.prev`); la vkBasalt 32-bit upstream original se reconstruye desde `tools/vkbasalt/src`.
- **Medición**: detalle medido ≠ perceptible. Para decidir, A/B in-game del usuario más métricas.

---

## Hechas

- 2026-12-25 · T6: lectura pasiva de inventario y almacén propios del GameServer en `main`, tercera excepción ban-safe (`DECISIONS.md` §Estadísticas).
- 2026-12-25 · T8: `list`/`stop` de `l2_ctl.sh` leen `servers.json` con `l2config.py rows`; sin `json.load` propio (`DECISIONS.md` §Perfiles).
- 2026-12-25 · T9 pasos 2–5: hooks de git, guarda de Claude Code, `.venv` con el mypy del CI, subagentes `l2-reviewer`/`l2-verifier`, `scripts/dev/check.py`.
- 2026-12-24 · T9 primera pasada: backlog solo con lo abierto, evidencia a `DECISIONS.md`, encargo de subagentes en `REVIEW.md`, presupuestos de tamaño con test.
- 2026-12-24 · `7531294` · T5: relay de São Paulo eliminado; el servidor de juego ya está en São Paulo (`DECISIONS.md` §Red).
- 2026-12-24 · `441fdf8` · T1: FPS en Giran, compromiso aceptado; límite del hilo principal, no de la GPU (`DECISIONS.md` §Rendimiento).
- 2026-12-24 · `bc5044a` · T6 fase 1 (sesiones, red, fallos) y T4b (relays huérfanos) cerrada.
- 2026-12-24 · `6b04784`…`1427412` · Lote 4 del review: `l2config.py`, protocolo `CLAVE=VALOR`, `cmd_run` partido en `scripts/lib/run_*.sh`, `render_template.py`/`lsfg_conf.py`, `fxc` y mypy en CI, AGENTS.md reducido; probado en partida real.
- 2026-12-24 · `fb52ebd` · T4: `rc=137` al salir era MangoHud; ahora opt-in (`DECISIONS.md` §Estabilidad).
- 2026-12-24 · `fc7f0cb` · Texel de la pirámide de `l2bloom` (`DECISIONS.md` §Anti-regresión visual).
- 2026-12-24 · `3d72c23` · Harness del lanzador con capas Vulkan reales.
- 2026-12-23 · `69d39ca`…`ef0f8f6` · Bugs del review externo (flock bajo `set -e`, slots, wineserver por runner, puertos por fichero, `ci_verify.sh` único).
- 2026-12-23 · `cf4d561`, `a67588e`, `f3caee8`…`4dd4893` · Review duro, lotes 1–3 (slots crash-safe, relay por prefijo, sync según runner, instalador de Windows con slots).
- 2026-12-23 · `8e9b606` · Mapa de catacumbas en el diario (`qol_overlay`, excepción ban-safe declarada).
- 2026-12-22 · `6e883b0`, `951a1ab`, `965561b` · `l2gi` en producción y `scripts/ab_cost.py`; Fase D y A/B en caliente.
