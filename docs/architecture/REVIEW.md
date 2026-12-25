# Guía de Code Review Multi-Agente — L2 Linux Core

Cómo revisar cambios de forma rigurosa entre agentes (Claude Code ↔ Antigravity) sin caer en complacencia ni en *scope creep*.
Basado en *Google Engineering Practices — Code Review Guidelines*: el revisor protege diseño, contratos, seguridad, concurrencia y tests; el estilo mecánico se delega a `mypy`, `shellcheck`, `bash -n` y `unittest`.

---

## 1. Flujo multi-agente

1. **Separación autor / revisor**: un agente implementa con TDD; el otro revisa en **solo lectura** y con contexto fresco (evita sesgo de confirmación).
2. **Lectura mínima y precisa**: cargar primero el slice afectado según [`INDEX.md`](INDEX.md), [`CONTRACTS.md`](CONTRACTS.md) y [`STANDARDS.md`](STANDARDS.md) antes de opinar.
3. **Verificación empírica obligatoria**: ningún hallazgo ni "todo OK" se afirma sin ejecutar el comando o leer el código/log real.
4. **Cero *rubber-stamp***: si todo está bien, decir exactamente qué se verificó y qué quedó sin probar (p. ej. Windows PS 5.1 o juego real).

### Encargo a un subagente
Subagentes del proyecto, ya definidos con su rol y herramientas: `l2-reviewer` (revisión de solo lectura con esta guía, `.claude/agents/l2-reviewer.md`) y `l2-verifier` (verificación con la skill `l2-dev-verification`, `.claude/agents/l2-verifier.md`). Para otros encargos, un subagente genérico con esta plantilla.

Un subagente nace con `CLAUDE.md` + `AGENTS.md` y nada más: el encargo le da lo que no puede deducir, y nada que ya esté en esos dos archivos. Plantilla:
- **Objetivo y "hecho cuando"**: una frase cada uno (si viene del backlog, el id: `T8, viñeta 3`).
- **Dónde mirar**: la fila de `INDEX.md` §1 y los archivos exactos. Lo ya investigado en la sesión (rutas, causas descartadas, comandos que fallan) se le pasa: no debe re-descubrirlo.
- **Límites**: rama o worktree propio si hay riesgo; si el usuario está jugando, nada que toque el lanzador en sitio ni procesos ajenos; sin `push` ni commits en `main` salvo que se pida.
- **Qué devolver**: qué cambió (archivos y commit), qué se verificó con qué comando y qué quedó sin probar.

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
- [ ] Respeta Ban-Safe (sin tocar `L2.exe`, `l2.ini`, `CliExt.dll` ni añadir excepciones fuera de `qol_overlay`, `D3DDrv.dll` no-AGP y la lectura pasiva de inventario/almacén propios; ningún opcode nuevo en su lista blanca sin decisión del usuario).
- [ ] Mantiene crash-guards UE2.5, orden `XDG_DATA_DIRS` Vulkan, `lsfg-vk` implícito, MangoHud opt-in y privacidad MSN (`0xCE`).
- [ ] Si cambia un contrato de [`CONTRACTS.md`](CONTRACTS.md), actualiza spec y tests diferenciales en el mismo commit.
- [ ] Si se crea o borra un script, actualiza [`INDEX.md`](INDEX.md) (`tests/test_architecture_index.py`).

### B. Prevalencia Python y arquitectura
- [ ] ¿Se eligió **Python** para lógica nueva de datos, parsing, red o validación en lugar de hacer crecer Bash?
- [ ] ¿Separa núcleo puro (excepciones de dominio, sin `sys.exit()` ni `print()`) de CLI delgado?
- [ ] ¿Reutiliza utilidades existentes (`l2config.py`, `l2paths.py`, `render_template.py`, `vkbasalt_conf.py`, `listen_port.py`) en vez de duplicarlas?
- [ ] Sin sobre-ingeniería: sin capas vacías, sin herencia innecesaria ni abstracciones de un solo uso.

### C. Seguridad
- [ ] Toda descarga ejecutable/binaria nueva fija versión/commit y verifica SHA-256 (sin ramas móviles como `master` o `slim`).
- [ ] Extracciones `tar` en Python 3.12+ usan `filter="data"` (PEP 706) y validan *tar-slip* (`os.path.commonpath`); cero `eval`, `exec`, `pickle`, `shell=True`.
- [ ] Rutas temporales/runtime con permisos `0700` (o `${XDG_RUNTIME_DIR}`), claves privadas en `0600` y sin colisión fija en `/tmp`.
- [ ] `LD_PRELOAD` acotado; helpers Python ejecutados sin shim (`l2py`; daemons en background con `env -u LD_PRELOAD python3 ... 9>&- &`).

### D. Concurrencia, señales y recursos
- [ ] Sin TOCTOU en puertos, archivos o locks (enlazar y reportar; temporales únicos con `mkstemp`/GUID + `os.replace`).
- [ ] Traps de `INT`/`TERM` efectivos (no diferidos dentro de `$(...)`), variables de `cleanup_run` globales (`_L2_*`) y helpers sin heredar `launch.lock` (`9>&-`).
- [ ] Timeout de `flock` manejado explícitamente bajo `set -e`.
- [ ] Archivos abiertos con `with open(...)` (no añadir `ResourceWarning`).

### E. Verificación y pruebas
- [ ] Test TDD de comportamiento (núcleo puro o `tests/launcher_tree.py`), no `grep` sobre código fuente.
- [ ] Tests herméticos (sin red, GPU obligatoria ni D-Bus).
- [ ] Ejecutados según el cambio: suite `unittest`, `bash -n` uno a uno, `shellcheck`, `python3 -m mypy`, `L2_REQUIRE_FXC=1`, `get_pwsh.sh` (Windows), `ci_replay.sh` y juego real si se tocó lanzador/red/capas.
- [ ] Commit limpio: asunto corto y directo, sin prefijos `feat:`/`fix:` ni `Co-Authored-By`.

---

El backlog priorizado (incluida la deuda de seguridad y modularización) vive en una sola fuente de verdad: [`../PENDING_TASKS.md`](../PENDING_TASKS.md).
