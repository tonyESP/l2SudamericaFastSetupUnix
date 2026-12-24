# Guía de Code Review Multi-Agente — L2 Linux Core

Cómo revisar cambios de forma rigurosa entre agentes (Claude Code ↔ Antigravity) sin caer en complacencia ni en *scope creep*.
Basado en *Google Engineering Practices — Code Review Guidelines*: el revisor protege diseño, contratos, seguridad, concurrencia y tests; el estilo mecánico se delega a `mypy`, `shellcheck`, `bash -n` y `unittest`.

---

## 1. Flujo multi-agente

1. **Separación autor / revisor**: un agente implementa con TDD; el otro revisa en **solo lectura** y con contexto fresco (evita sesgo de confirmación).
2. **Lectura mínima y precisa**: cargar primero el slice afectado según [`INDEX.md`](INDEX.md), [`CONTRACTS.md`](CONTRACTS.md) y [`STANDARDS.md`](STANDARDS.md) antes de opinar.
3. **Verificación empírica obligatoria**: ningún hallazgo ni "todo OK" se afirma sin ejecutar el comando o leer el código/log real.
4. **Cero *rubber-stamp***: si todo está bien, decir exactamente qué se verificó y qué quedó sin probar (p. ej. Windows PS 5.1 o juego real).

---

## 2. Niveles de severidad

| Nivel | Criterio | Acción |
|---|---|---|
| `Blocker` | Fallo de seguridad, corrupción de archivos/slots, violación Ban-Safe, rotura de contrato, tests rojos. | No mergear hasta corregir y cubrir con test. |
| `Alto` | Bug funcional, carrera TOCTOU/lock/señales, fuga de procesos o FDs, fallo silencioso. | Corregir antes de pasar a la siguiente tarea. |
| `Medio` | Deuda arquitectónica nueva (lógica >100 líneas en Bash que debería ser Python, duplicar utilidades existentes, saltarse `l2config.py`). | Corregir si cae en el diff; si es previa, anotar para cuando se toque ese archivo. |
| `Menor` | Legibilidad, comentarios, `ResourceWarning` o pequeños refinamientos sin riesgo funcional. | No bloquea; limpiar con regla del Boy Scout. |

---

## 3. Checklist ejecutable de revisión

### A. Contratos e invariantes
- [ ] Respeta Ban-Safe (sin tocar `L2.exe`, `l2.ini`, `CliExt.dll` ni añadir excepciones fuera de `qol_overlay` y `D3DDrv.dll` no-AGP).
- [ ] Mantiene crash-guards UE2.5, orden `XDG_DATA_DIRS` Vulkan, `lsfg-vk` implícito, MangoHud opt-in y privacidad MSN (`0xCE`).
- [ ] Si cambia un contrato de [`CONTRACTS.md`](CONTRACTS.md), actualiza spec y tests diferenciales en el mismo commit.
- [ ] Si se crea o borra un script, actualiza [`INDEX.md`](INDEX.md) (`tests/test_architecture_index.py`).

### B. Prevalencia Python y arquitectura
- [ ] ¿Se eligió **Python (stdlib)** para lógica nueva de datos, parsing, red o validación en lugar de hacer crecer Bash?
- [ ] ¿Separa núcleo puro (excepciones de dominio, sin `sys.exit()` ni `print()`) de CLI delgado?
- [ ] ¿Reutiliza utilidades existentes (`l2config.py`, `l2paths.py`, `render_template.py`, `vkbasalt_conf.py`, `listen_port.py`) en vez de duplicarlas?
- [ ] Sin sobre-ingeniería: sin capas vacías, sin herencia innecesaria ni abstracciones de un solo uso.

### C. Seguridad
- [ ] Toda descarga ejecutable/binaria nueva fija versión/commit y verifica SHA-256 (sin ramas móviles como `master`).
- [ ] Extracciones `tar` protegidas contra *tar-slip* (`os.path.commonpath`); cero `eval`, `exec`, `pickle`, `shell=True`.
- [ ] Rutas temporales/runtime con permisos `0700` (o `${XDG_RUNTIME_DIR}`), claves privadas en `0600` y sin colisión fija en `/tmp`.
- [ ] `LD_PRELOAD` acotado; helpers Python ejecutados sin shim (`l2py`).

### D. Concurrencia, señales y recursos
- [ ] Sin TOCTOU en puertos, archivos o locks (enlazar y reportar; temporales únicos con `mkstemp`/GUID + `os.replace`).
- [ ] Traps de `INT`/`TERM` efectivos (no diferidos dentro de `$(...)`), helpers sin heredar `launch.lock` (`9>&-`).
- [ ] Timeout de `flock` manejado explícitamente bajo `set -e`.
- [ ] Archivos abiertos con `with open(...)` (no añadir `ResourceWarning`).

### E. Verificación y pruebas
- [ ] Test TDD de comportamiento (núcleo puro o `tests/launcher_tree.py`), no `grep` sobre código fuente.
- [ ] Tests herméticos (sin red, GPU obligatoria ni D-Bus).
- [ ] Ejecutados según el cambio: suite `unittest`, `bash -n` uno a uno, `shellcheck`, `mypy`, `ci_replay.sh` y juego real si se tocó lanzador/red/capas.
- [ ] Commit limpio: asunto corto y directo, sin prefijos `feat:`/`fix:` ni `Co-Authored-By`.

---

## 4. Dónde aportar más valor ahora (priorización pragmática)

Para evitar que el proyecto derive hacia refactor infinito, cada sesión y cada review prioriza por impacto real:

1. **Prioridad 1 — Experiencia en partida (T1)**: diagnóstico y mejora del hilo principal CPU-bound en Giran (`scripts/perf_probe.py`, A/B medidos en `docs/PENDING_TASKS.md`). Un refactor limpio no da FPS; los datos sí.
2. **Prioridad 2 — Seguridad de alto retorno**: fijar SHA-256 en las descargas de setup pendientes (`provision_prefix.sh`, `setup_runner.sh`, `setup_mangohud.sh`, `setup_lsfg.sh`, `setup_scx.sh`) y mover el default de `dualbox_dir` a `${XDG_RUNTIME_DIR}` con verificación de propietario en fallback `/tmp`.
3. **Prioridad 3 — Deuda puntual (solo al tocar esos archivos)**: cerrar las 2 lecturas directas de `servers.json` restantes en `scripts/l2_ctl.sh` (`cmd_list`/`cmd_stop`), consolidar las copias de `_write_atomic` en `scripts/l2paths.py` y acotar `LD_PRELOAD` a la invocación de Wine.
