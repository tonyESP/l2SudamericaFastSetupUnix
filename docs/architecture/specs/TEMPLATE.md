# Spec: <Título corto>

- **Estado**: `draft` | `active` | `implemented` | `discarded`
- **Fecha**: YYYY-MM-DD
- **Autor / agente**: <nombre>

*Cuándo escribir una spec*: cambios que alteren un contrato de [`../CONTRACTS.md`](../CONTRACTS.md), introduzcan un subsistema nuevo o toquen seguridad/concurrencia. Las specs **nuevas** viven en `docs/architecture/specs/`; las especificaciones heredadas (`docs/*_SPEC.md`) permanecen en su sitio por estabilidad de enlaces.

## 1. Problema y evidencia
- Qué falla o qué mejora se busca.
- Datos reales: logs, métricas (`perf_probe.py`, `ab_cost.py`, `bloom_model.py`, `gi_model.py`), traceback o test que lo reproduce.

## 2. Objetivo y no-objetivos
- **Objetivo**: cambio mínimo verificable.
- **No-objetivos**: qué queda explícitamente fuera para evitar *scope creep*.

## 3. Contratos afectados
- Referencia a las secciones de [`../CONTRACTS.md`](../CONTRACTS.md) o [`../INDEX.md`](../INDEX.md) que cambian.
- Compatibilidad hacia atrás (Linux, Windows, perfiles existentes, `servers.json`).

## 4. Seguridad y Ban-Safe
- ¿Toca archivos del cliente o añade excepciones a Ban-Safe? (Por defecto: NO).
- ¿Descarga binarios/scripts? (Fijar versión/commit + SHA-256).
- ¿Crea archivos temporales, sockets, locks o rutas en `/tmp`? (Permisos, limpieza y atomicidad).

## 5. Plan TDD (RED → GREEN → REFACTOR)
- Tests que deben fallar primero (núcleo puro / `tests/launcher_tree.py` / test diferencial Windows).
- Implementación mínima y archivos exactos a modificar.

## 6. Criterio de cierre y verificación
- Comandos exactos de verificación (suite, `bash -n`, ShellCheck, `mypy`, `L2_REQUIRE_FXC=1`, `ci_replay.sh`, juego real si aplica).
- Documentación que debe actualizarse en el mismo commit (`INDEX.md`, `CONTRACTS.md` o `docs/DECISIONS.md`).
