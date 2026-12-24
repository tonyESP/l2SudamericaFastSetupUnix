---
name: l2-context-maintenance
description: Auditar y optimizar la documentación de contexto para agentes de este repo (CLAUDE.md, AGENTS.md, docs/architecture/, PENDING_TASKS, DECISIONS, skills) — tamaños, datos duplicados o caducados, rutas muertas y enrutado — para que agentes y subagentes trabajen sin context rot. Usar tras un refactor grande, cuando un agente se perdió buscando algo, o cuando el usuario pida revisar la documentación.
---

# Mantenimiento de la documentación de contexto

Objetivo: un agente que nace con `CLAUDE.md` + `AGENTS.md` + su encargo llega al archivo justo, sin que le falte ni le sobre nada.

## Lo que ya vigilan los tests (no repetirlo a mano)
`python3 -m unittest tests.test_architecture_index`:
- todo script está en `docs/architecture/INDEX.md` y el índice no tiene entradas muertas;
- enlaces relativos y rutas entre comillas invertidas de los documentos para agentes existen (specs, roadmap y `DECISIONS.md` quedan fuera: nombran archivos futuros o pasados);
- presupuestos: `AGENTS.md` < 9000 B, `CLAUDE.md` < 4000 B, `docs/PENDING_TASKS.md` < 12000 B con "Hechas" de una línea.

Un archivo planeado se nombra sin forma de ruta existente: "un `check.sh` nuevo en `scripts/dev/`", nunca la ruta completa entre comillas invertidas (el test la daría por muerta).

## Auditoría manual (lo que un test no ve)
1. **Pesos**: `wc -c CLAUDE.md AGENTS.md docs/architecture/*.md docs/*.md .agents/skills/*/SKILL.md`. Lo que se carga siempre (Tier 0) solo lleva reglas y enrutado.
2. **Backlog**: `docs/PENDING_TASKS.md` solo con trabajo abierto. Lo cerrado → una línea en "Hechas"; su evidencia, literal, a `docs/DECISIONS.md` en su sección.
3. **Duplicados**: para cada regla crítica (orden de capas Vulkan, crash-guards, ban-safe, MangoHud opt-in), `git grep -n '<frase clave>' -- '*.md' .cursorrules`. Debe tener un solo hogar: el texto completo en un sitio y los demás enlazan.
4. **Datos caducados**: contrastar con el código las cifras y estados que envejecen (recuentos de líneas, versiones, "pendiente"/"hecho", IPs y puertos). Ante la duda, quitar la cifra o fecharla.
5. **Enrutado**: para la tarea más reciente, ¿la fila de `INDEX.md` §1 llevaba a lo necesario? Si un agente tuvo que buscar, añadir la fila o el enlace que faltaba.
6. **Skills**: la `description` es lo único que se carga siempre; debe decir cuándo usarla, en una o dos frases. El cuerpo, solo pasos que no estén ya en otro documento.

## Reglas de optimización
- Un dato vive en un solo sitio; los demás enlazan (copias = deriva).
- `AGENTS.md`: reglas no negociables, enrutado y flujo de una tarea. Nada de historia ni mediciones.
- `CONTRACTS.md`: interfaces vigentes. `DECISIONS.md`: por qué, con evidencia y fecha. Engram: memoria episódica.
- Preferir borrar a archivar: git conserva la historia.

## Cierre
Un commit con los cambios y la suite en verde. Línea en "Hechas" de `PENDING_TASKS.md` (T9) con lo encontrado.
