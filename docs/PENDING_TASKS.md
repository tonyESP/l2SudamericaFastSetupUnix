# Tareas pendientes — L2 Linux Core

Registro vivo de trabajo pendiente. Creado **2026-12-22**. Cada tarea lleva su evidencia, el primer paso concreto y el criterio de "hecho".
Al cerrar una tarea: moverla a "Hechas" con fecha y commit, y documentar el resultado en `AGENTS.md` si cambia un invariante.

Orden recomendado: **P0 → P1 → P2**. Dentro de cada prioridad, de arriba abajo.

---

## P0 — Higiene (minutos)

### T0. Commitear el trabajo de la sesión 2026-12-22
- **Estado**: todo en el árbol de trabajo, nada commiteado.
- **Incluye**:
  - Fase D: `config/l2fx/`, `config/vkBasalt.worldsharp.conf.template`, `scripts/build_fxc.sh`, `scripts/fxc/`, `tests/test_world_sharpen.py`.
  - A/B en caliente: `tools/patches/vkbasalt-ab-variants.patch`, `config/vkBasalt.ab.conf.template`, `--ab` en `scripts/l2_ctl.sh`, `scripts/setup_vkbasalt.sh` (parches en orden, sello, build 32-bit), `scripts/apply_tuning.sh`, `tests/test_vkbasalt_variants.py`.
  - Bucle de capturas: `scripts/ab_capture.py`, `tests/test_ab_capture.py`, `.gitignore` (`captures/`).
  - Docs: `docs/SHADER_ROADMAP.md`, `docs/PENDING_TASKS.md`, `AGENTS.md`, `CLAUDE.md`.
- **Hecho cuando**: la suite pasa (`python3 -m unittest discover -s tests -p "test_*.py"`) y está commiteado en commits temáticos (Fase D / A/B / bucle / docs). Revisar antes que no entra nada de `clients/`, `prefixes/`, `captures/`, `tools/lsfg_vk/` ni `.env`.

---

## P1 — Rendimiento (problema medido)

### T1. Diagnosticar por qué el FPS cae muy por debajo del límite de 60
- **Evidencia**: CSV de MangoHud del 2026-12-21, con frames > 200 FPS excluidos (menús y cargas):

  | Sesión | FPS mediana | < 45 FPS | < 30 FPS | 0.1 % mín |
  |---|---|---|---|---|
  | 18:32 | 53 | 31 % | 6 % | ~1 FPS |
  | 18:59 | 44 | 52 % | 12 % | ~1 FPS |
  | 22:09 | 42 | 60 % | 24 % | ~1 FPS |

  - No es *thermal throttling*: `cpu_mhz` es 4495 tanto con < 35 FPS como con ≥ 57 FPS (sesión de las 22:09). Temperatura de CPU: mediana 74–75 °C, picos de 91 °C.
  - Carga de CPU media del 11 % sobre 16 hilos, compatible con un motor limitado por un hilo (UE2.5).
  - El juego corre en la NVIDIA T1200 (`nvidia-smi`: `L2.exe`, 1.1 GB de VRAM).
- **Puntos ciegos**:
  - MangoHud 32-bit registra `gpu_load = 0` y `cpu_power = 0`: no lee NVML en el portátil híbrido.
  - Los minutos registrados pueden incluir cargas de zona o el cliente en segundo plano: hay que medir por escena.
- **Primer paso**:
  1. Muestreador en paralelo `nvidia-smi --query-gpu=utilization.gpu,clocks.gr,power.draw,pstate --format=csv -lms 500` sincronizado con el CSV de MangoHud (tiempo absoluto), lanzado opcionalmente desde `l2_ctl.sh`.
  2. Muestrear el hilo principal de `L2.exe` (`top -H -p` o `/proc/<pid>/task/*/stat`) para ver si está al 100 %.
  3. Medir por escena (Giran lleno, campo abierto, asedio) en 3 configuraciones con los modos A/B (efectos ON, OFF y sin MXAO): el bucle `scripts/ab_capture.py` ya alterna modos sin tocar el juego.
- **Sospechosos que contrastar**:
  - `RenderActorLimited=6` (≥ 6 → 10 000 actores, desensamblado de `engine.dll`), forzado por calidad en los perfiles diarios: en Giran es CPU puro. Probar 4–5 (300–400 actores) en A/B.
  - Coste de la cadena vkBasalt (MXAO): GPU 23 % OFF → 39–40 % ON en la plaza de Giran.
  - `Pawn`, sombras (`PawnShadow=True`) y `WeatherEffect=2` en zonas concurridas.
  - Afinidad y planificador: *CPU pinning* a 8 hilos, `scx` y la frecuencia por núcleo del hilo principal (P-core).
- **Hecho cuando**: sabemos qué limita en cada escena tipo (CPU hilo principal / GPU / E/S), con datos, y hay una propuesta medida que suba el FPS mediano en Giran sin perder calidad visible.

### T2. Eliminar los tirones (0.1 % mín ≈ 1 FPS)
- **Evidencia**: las tres sesiones largas del 2026-12-21 tienen el 0.1 % en ~1 FPS (frames de ~1 s). En capturas del 2026-12-22 MangoHud mostró "1 % 1 FPS" tras teleport.
- **Hipótesis**: carga de zona y texturas desde disco (SSD SATA; `prewarm` se difiere 15 s), compilación de pipelines DXVK (state cache), recolección de basura del motor. Posible efecto de nuestras propias capturas (`XGetImage`, ~0.4 s) a verificar.
- **Primer paso**: alinear los picos de `frametime` del CSV con el log del cliente y con eventos (teleport, entrada a ciudad). Activar `DXVK_LOG_LEVEL=info` en una sesión para ver compilaciones de pipelines. Comparar con y sin `./scripts/l2_ctl.sh prewarm` previo.
- **Hecho cuando**: cada tipo de tirón está identificado y los evitables están mitigados (medido con el 0.1 % mín).

---

## P1 — Gráficos (ya planificado)

### T3. Hoja de ruta de shaders propios
- Plan completo en [`SHADER_ROADMAP.md`](SHADER_ROADMAP.md) §8:
  1. Primera tanda real del bucle `ab_capture.py`.
  2. Medir `1−d` en el borde del pop-in.
  3. `scripts/ab_metrics.py`.
  4. `l2_atmos.fx`.
  5. `l2_bloom.fx`.
  6. Glamarye Fake GI.
- **Dependencia**: conviene hacer **T1 antes**: cada efecto nuevo gasta del mismo presupuesto de frame.
- Sub-tarea: comprobar el posible fallo del umbral de cielo de `l2ws` (`0.9999` → `d >= 1.0`).

---

## P2 — Estabilidad

### T4. GPF al salir del juego en Giran
- **Estado**: solo silenciado (`ShowCrashDialog=0` en `user.reg`), no corregido. Diagnóstico previo: destrucción de muchos actores/mallas dinámicas al cerrar en ciudades densas (Engram, "Diagnosed Giran Exit GPF").
- **Primer paso**: reproducir saliendo en Giran con `WINEDEBUG=+seh` y guardar la traza. Comprobar si salir desde una zona vacía (o tras `/unstuck`) lo evita. Valorar si afecta a la persistencia de `Option.ini`/UI (el cliente guarda al salir).
- **Hecho cuando**: se entiende la causa y, o bien hay mitigación ban-safe, o se documenta que es inocuo (no pierde configuración).

---

## P2 — Red

### T5. Revalidar el relay de São Paulo y la telemetría de red
- **Contexto**: relay WireGuard con *split-tunneling* hacia São Paulo (España → Argentina de 262 ms a ~150–170 ms, Engram 2026-11-18); shim `l2_auth_redir.so` (`TCP_NODELAY`, `QUICKACK`, DSCP EF); `docs/ROUTING_RELAY_GUIDE.md`.
- **Primer paso**: comprobar con `ss -tin` en partida que la ruta y el RTT actuales siguen siendo los esperados. Revisar si conviene elegir la ruta automáticamente (relay sí/no según RTT medido al arrancar).
- **Hecho cuando**: hay una medición actual documentada y una decisión sobre la selección automática de ruta.

---

## P2 — Proyectos a medias

### T6. Motor de estadísticas PvE/PvP (fair-play)
- **Spec**: [`L2_TELEMETRY_STATS_SPEC.md`](L2_TELEMETRY_STATS_SPEC.md).
- **Estado**: no verificado cuánto está implementado.
- **Primer paso**: inventario spec ↔ código ↔ tests y lista de huecos.

### T7. Plugins del puente MSN
- **Spec**: [`MSN_BRIDGE_SPEC.md`](MSN_BRIDGE_SPEC.md) §6–7. Bloqueado por dos **decisiones del usuario**:
  1. backend de IA: Gemini API, Ollama local o API compatible con OpenAI;
  2. mensajería: bot de Discord, bot de Telegram o ambos.
- Pendiente técnico conocido: migrar el certificado Passport de CA raíz a hoja `CA:FALSE` (verificar antes que wininet de Wine lo acepta).
- Recordatorio de privacidad: todo texto de `ChatWnd` viaja en claro al GameServer (`0xCE`).

---

## Notas transversales

- **Ban-safe siempre**: nunca automatizar login ni movimiento del personaje, ni enviar input de juego. El bucle de capturas solo usa teclas de reserva `XF86Launch5..8`. Las credenciales nunca van en el chat (solo en `.env`).
- **Backups de librerías**: `setup_vkbasalt.sh` solo guarda una versión anterior (`<lib>.prev`). La vkBasalt 32-bit upstream original (2026-11-15) ya no tiene copia; se reconstruye desde `tools/vkbasalt/src` (git HEAD).
- **Medición**: detalle medido ≠ perceptible (lección de la Fase D). Para decidir, A/B in-game del usuario más métricas perceptuales (T3).

## Hechas

_(vacío)_
