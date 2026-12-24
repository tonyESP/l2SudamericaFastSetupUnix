# Tareas pendientes — L2 Linux Core

Registro vivo de trabajo pendiente. Creado **2026-12-22**. Cada tarea lleva su evidencia, el primer paso concreto y el criterio de "hecho".
Al cerrar una tarea: moverla a "Hechas" con fecha y commit, y documentar el resultado en `AGENTS.md` si cambia un invariante.

Orden recomendado: **P0 → P1 → P2**. Dentro de cada prioridad, de arriba abajo.

---

## ▶ Próxima sesión

- **Siguiente: T1** (A/B de `RenderActorLimited=5` en Giran con `perf_probe`; MangoHud ahora con `--mangohud`). T4 resuelto 2026-12-24 (ver Hechas).
- **Después: lote 4**, pasos 2 → 3 → 4 (reducen bugs; `fxc` en CI ya está hecho); después mypy (6) y, al cerrar, el 7; el resto, solo si no retrasa la vuelta a **T1** (cuello de CPU en Giran). Los bugs del review externo están hechos (ver "Hechas").

- **Review duro 2026-12-23: lote 4 (arquitectura), pendiente.** Lotes 1–3 hechos (ver "Hechas"). Informe completo en Engram (`review/2026-12-23-hard-review`, #847). Orden acordado, cada paso con TDD y verificación según la skill `l2-dev-verification`:
  1. ~~**Ampliar el harness**~~ **hecho 2026-12-24 (`3d72c23`)**: `tests/test_launcher_layers.py` comprueba en el entorno real de wine el orden de capas, LSFG fuera de `VK_INSTANCE_LAYERS`, runner/prefijo WoW64 y `DXVK_CONFIG` con depth (`--wined3d` ya lo cubría `test_run_modes_launcher`); fuera los tests de grep. Encontró un bug real: la ruta de la config de sesión de vkBasalt se capturaba con `2>&1` y cualquier aviso de `ld.so` (shim no precargable) la corrompía y tumbaba el lanzador; los helpers Python corren ahora sin `LD_PRELOAD` (`l2py`).
  2. ~~**`scripts/l2config.py`**~~ **hecho 2026-12-24**: único lector de `servers.json`, con esquema (claves desconocidas = error con la lista de válidas, tipos, plantillas como nombre de archivo existente en `config/`, `client_dir`/`prefix_dir` dentro de su carpeta), valores por defecto y una sola `resolve(perfil, modo)` (con `option_slot` y `mode_dxvk_template` derivados). Lo usan `run_modes`, `patch_option_ini`, `apply_tuning.sh`, `provision_prefix.sh` (antes tragaba errores con `except: pass`), `qol_overlay`, `l2_updater` y `visual_guard` (y por él `doctor`). Windows lo cubre con los tests diferenciales que ya existían. **`extends` aplazado**: PowerShell tendría que implementarlo también y con 2 perfiles no compensa. Plan original: esquema de `servers.json` validado (claves conocidas, tipos, rutas de plantillas), valores por defecto y `extends`, y **una sola** resolución perfil+modo. Hoy la mezcla está en 4 sitios (`run_modes.config_lines`, `patch_option_ini.load_server_overrides`, `apply_tuning.sh`, `setup_windows.ps1`).
  3. ~~**Protocolo `CLAVE=VALOR`**~~ **hecho 2026-12-24**: `run_modes.py config` imprime `CLAVE=VALOR` con todos los `CONFIG_FIELDS` en orden (rechaza valores con salto de línea) y `cmd_run` los lee con un `case`: un campo desconocido o ausente aborta antes de wine (tests del harness con un `run_modes.py` falso). Antes, un campo de menos desplazaba todos los siguientes.
  4. ~~**Partir `cmd_run`**~~ **hecho 2026-12-24**: de 926 a ~415 líneas. `scripts/lib/run_args.sh` (opciones), `run_cleanup.sh` (`cleanup_run`), `run_net.sh` (relay + shim deduplicado en `run_shim_files`/`run_shim_preload`, puente MSN, muestreo `ss`) y `run_layers.sh` (MangoHud, lsfg-vk, vkBasalt). Las funciones leen las `local` de `cmd_run` por alcance dinámico de bash. Los 3 SC2337 (`cmd | grep -q` con pipefail, en `doctor`; el de gamemode podía dar un falso negativo) están arreglados, y ShellCheck da 0 avisos en el lanzador. Los tests que buscan texto leen `tests/launcher_source.py` (lanzador + libs).
  5. ~~`render_template.py` y `lsfg_conf.py`~~ **hecho 2026-12-24**: las plantillas (`vkBasalt*.conf.template`, `.desktop`) llevan `@L2_ROOT@`. Las renderiza `scripts/render_template.py`, con escritura atómica y error ante un `@L2_...@` desconocido; sustituye a los 4 renderizadores inline (`apply_tuning` ×2, `setup_vkbasalt`, `quick_setup`) y lo usa `visual_guard`. El `conf.toml` de lsfg-vk v2 sale de `scripts/lsfg_conf.py`, que valida multiplicador 2..4, flow 0.25..1 y pacing. De paso, ShellCheck queda limpio en `quick_setup.sh` (otra carrera `| grep -q` con pipefail en la comprobación de i386).
  6. **CI**: ~~mypy~~ **hecho 2026-12-24**: `mypy.ini` (archivos `scripts/`, `check_untyped_defs`, `warn_unused_ignores`), `mypy==2.5.0` en `requirements-dev.txt` y paso en `ci_verify.sh` antes de los tests. Estaba en 0 errores sin Pillow; con los tipos de Pillow salieron 11, arreglados: `Image.Resampling.*`, `TypedDict` para las teclas de `ab_capture`/`ab_cost`, `load()` opcional, y 5 `# type: ignore` sobrantes eliminados. ~~Compilación de shaders con `fxc`~~ **hecho 2026-12-24 (`3ab127a`, `5215748`)**: `scripts/dev/ci_fxc.sh` baja vkBasalt fijado (`v0.3.2.10` = `4f97f09`) y compila `fxc`; con `L2_REQUIRE_FXC=1` un `fxc` ausente es un fallo, no un salto (`tests/fxc_support.py`, `@needs_fxc`). En contenedor: 549/50 saltados → 561/36. En máquina limpia hace falta `spirv-headers`. Pendiente: verlo en el CI de GitHub tras el próximo push.
  - `ci_replay.sh` no funciona desde un worktree de git (copia `.git`, que allí es un fichero puntero): lanzarlo desde el checkout principal.
  7. ~~AGENTS.md reducido a invariantes~~ **hecho 2026-12-24**: de 28 KB a 14 KB. Las 32 viñetas de historia y mediciones (anti-regresión visual, perfiles/modos/dual-box/Windows) están literalmente en `docs/DECISIONS.md` (comprobado línea a línea), y AGENTS.md conserva las reglas con enlace. `nvidia_af_16x` → `nvidia_shader_cache`: lo que hace es la caché de shaders en disco del driver NVIDIA (GL y Vulkan); AF 16x solo con WineD3D, porque con DXVK lo fija `d3d9.samplerAnisotropy`.
  - Al terminar: prueba con el juego real (pedir al usuario que lo cierre antes).
- **Restos menores del review**: en Windows faltan dual-box y la cadena de efectos (vkBasalt solo existe en Linux), y no se ha comprobado a mano en un PC de jugador el acceso directo y `-ErrorBox` (el CI no puede abrir ventanas).

- **God rays `l2rays` descartados con capturas reales** (`SHADER_ROADMAP.md` §6.4): 9 escenas (luna, amanecer, día con flare), siempre velo o halo y ningún haz; el cielo ya trae rayos pintados y el flare `Sun01` se dibuja encima de todo. Idea derivada, más barata: gradación nocturna (caras iluminadas por la luna en frío, antorchas en cálido).
- Alternativa: **T1** (FPS en Giran).
- **Margen de calidad restante** (evaluado 2026-12-23): el postprocesado está cerca de su techo (lo limitan los assets de 2004: texturas, mallas, luz plana; más detalle medido ≠ perceptible, como con `l2ws`). Orden recomendado:
  1. **T1 fluidez**: mediana 42–53 FPS y caídas a ~1 FPS; hoy es la mayor pérdida de calidad percibida.
  2. **A/B de pop-in** — **hecho en ciudad (2026-12-23), abierto en campo**: plaza de Giran con zoom máximo, 8/8/8/8 (`captures/popin/A*`) frente a 8/6/4/6 fijado con `L2_OPTION_SET` (`B*`): sin diferencia visible (edificios, tiendas, adornos y árboles del fondo en ambas); toda la plaza cae dentro de `StaticMesh=4`. El override no aporta en ciudad ni cuesta FPS. Falta una vista larga de campo abierto, donde 4 frente a 8 sí podría notarse. A/B de una sola variable: `L2_OPTION_SKIP="<Sección>"` / `L2_OPTION_SET="Sec.Clave=Valor ..."` (`L2_OPTION_OVERRIDES=0` quita también `IsKeepMinFrameRate`, que acerca la niebla: no sirve para esto).
  3. Las dos gradaciones de abajo como pulido; después, quizá contraste local (riesgo de halos, puede no notarse).
  - Cerrado: texturas HD/IA (`.utx`), supersampling (UI de píxel fijo), HDR/glow nativo, `l2atmos`, god rays, DoF/CA/grano/SSR.
- **Gastar el margen de GPU en calidad** (2026-12-23; la GPU va al ~40 % con toda la cadena): MXAO 8 → 24 muestras **medido y descartado**: +0.27 ± 0.09 ms (`captures/cost/2026-12-23_135622_mxaohq.json`) para −0.2..−0.6 % de grano en zonas estáticas (`captures/ab/2026-12-23_140924_grano-mxao`; qUINT ya filtra su salida); la luz percibida en las farolas era `l2bloom`/`l2gi`. Queda como herramienta en `--ab` ↓. Lección: medir el grano en recortes estáticos (anuncios, árboles animados y el personaje contaminan la métrica). Siguientes candidatos, mismo método (A/B ↓ + `ab_cost.py`): `l2gi` con más muestras/radio, SMAA en su preset más alto, `MXAO_SMOOTHNORMALS` (pensado para juegos de pocos polígonos; macro, necesita su propio wrapper).
- **Opciones de gradación para el futuro** (pedidas 2026-12-23, ninguna empezada; cada una con modelo offline + vista previa + `--ab` + criterio de rechazo, como `l2gi`):
  - **Luz principal cálida / relleno frío**: de día, caras al sol en cálido y sombras con tono de cielo frío; de noche, caras iluminadas por la luna en frío y antorchas en cálido (normales por depth, como MXAO).
  - **Variante cálida sin bloom que queme los brillos**: calidez sin `l2bloom`, protegiendo las altas luces (blancos, cielo, piel al sol, metal) para que no se saturen ni se recorten. Medir el % de píxeles recortados y el detalle en altas luces frente a producción (mismas métricas que la auditoría del gamut map).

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
- **Herramienta (2026-12-23)**: `scripts/perf_probe.py record` (en otra terminal; espera a `L2.exe`, para solo cuando el juego se cierra) muestrea cada 0.5 s `nvidia-smi` (uso, reloj SM, W, pstate), el % de un núcleo de **cada hilo** de `L2.exe` (desde `/proc`, pasivo y externo a Wine), el MHz del núcleo donde corre el hilo más ocupado y los bytes leídos de disco → `logs/perf_*.jsonl`. `perf_probe.py analyze` lo cruza con el CSV de MangoHud por hora real (el registro de MangoHud se activa con `Shift_L+F2`) y clasifica cada segundo: `tope` (≥ 57 FPS), `tiron` (frame ≥ 250 ms), `gpu` (≥ 90 %), `cpu-hilo` (un hilo ≥ 90 %: el nombre dice si es el hilo del juego o `dxvk-cs`), `otro`. Probado con tests y un proceso falso; **aún sin sesión real**. Ojo: un hilo de Wine que hace *spin* esperando también marca ~100 %.
- **Primer paso**:
  1. Muestreador en paralelo `nvidia-smi --query-gpu=utilization.gpu,clocks.gr,power.draw,pstate --format=csv -lms 500` sincronizado con el CSV de MangoHud (tiempo absoluto), lanzado opcionalmente desde `l2_ctl.sh`.
  2. Muestrear el hilo principal de `L2.exe` (`top -H -p` o `/proc/<pid>/task/*/stat`) para ver si está al 100 %.
  3. Medir por escena (Giran lleno, campo abierto, asedio) en 3 configuraciones con los modos A/B (efectos ON, OFF y sin MXAO): el bucle `scripts/ab_capture.py` ya alterna modos sin tocar el juego.
- **Sospechosos que contrastar**:
  - `RenderActorLimited=6` (≥ 6 → 10 000 actores, desensamblado de `engine.dll`), forzado por calidad en los perfiles diarios: en Giran es CPU puro. Probar 4–5 (300–400 actores) en A/B.
  - Coste de la cadena vkBasalt (MXAO): GPU 23 % OFF → 39–40 % ON en la plaza de Giran.
  - `Pawn`, sombras (`PawnShadow=True`) y `WeatherEffect=2` en zonas concurridas.
  - Afinidad y planificador: *CPU pinning* a 8 hilos, `scx` y la frecuencia por núcleo del hilo principal (P-core).
- **Primera sesión medida (2026-12-23, 47 min con foco, `logs/perf_2026-12-23_12-41-08.jsonl`)**: 71 % del tiempo a 60 FPS (tope); 24 % `cpu-hilo` a 47 FPS de mediana, **siempre Giran**: hilo principal de `L2.exe` al 99 %, GPU 39 %, núcleo a ~4.5 GHz (sin throttling). El hilo cede la CPU ~250 veces/s (≈5 por frame): es cálculo real, no *spin*. En zonas tranquilas el hilo más ocupado es `dxvk-frame` (~40 %, el limitador). `mangohud-nvidia` gasta ~20–25 % de un núcleo (otro hilo, no frena al principal). Siguiente: A/B `L2_OPTION_SET="Video.RenderActorLimited=5"` en Giran con `perf_probe`.
- **Hecho cuando**: sabemos qué limita en cada escena tipo (CPU hilo principal / GPU / E/S), con datos, y hay una propuesta medida que suba el FPS mediano en Giran sin perder calidad visible.

### T2. Eliminar los tirones (0.1 % mín ≈ 1 FPS)
- **Evidencia**: las tres sesiones largas del 2026-12-21 tienen el 0.1 % en ~1 FPS (frames de ~1 s). En capturas del 2026-12-22 MangoHud mostró "1 % 1 FPS" tras teleport.
- **Hipótesis**: carga de zona y texturas desde disco (SSD SATA; `prewarm` se difiere 15 s), compilación de pipelines DXVK (state cache), recolección de basura del motor. Posible efecto de nuestras propias capturas (`XGetImage`, ~0.4 s) a verificar.
- **Medido 2026-12-23 (`perf_probe`)**: sin foco L2 se limita a 1 FPS a propósito (frames de 1000 ms): buena parte del "0.1 % ≈ 1 FPS" histórico era alt-tab; `perf_probe` ya excluye los segundos sin foco. Tirones reales con foco: en Giran 277–342 ms con el hilo principal ocupado y `dxvk-cs` bajando (el motor calcula sin enviar frames); 1–4 s en teleports/cargas. **Ninguno con lectura de disco** (todo desde caché de RAM) ni con hilos de compilación de shaders.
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
- **Estado 2026-12-22**: hechos 1, 3 (métricas), 5 (`l2bloom`, en producción) y 6 (`l2gi` propio en vez de Glamarye, en producción). `l2atmos` (4) y `l2ws` perdieron su A/B (herramientas). God rays descartados con capturas reales (§6.4).
- Pendiente: medir el coste de `l2bloom` por separado con `ab_cost.py`.
- **Dependencia**: la GPU tiene margen (cadena completa 5.7 ms de 16.7 ms en campo); en Giran el límite es la CPU (T1), no los shaders.

---

## P2 — Estabilidad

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
- **Estado (2026-12-24)**: fase 1 en parte. **Hecho**: `scripts/l2_stats.py` registra cada sesión en `data/l2_stats.db` (SQLite WAL, ignorado por git): duración, `rc`, RTT medio/p95/mínimo, retransmisiones, pico de `Recv-Q`, muestras crudas de `ss -tin` (`net_samples`) y, si la salida no fue limpia, una traza con firma (`SIGKILL`, `SIGSEGV`, primera línea `:err:`) y extracto. Lo llama `cleanup_run` antes del recorte a 200 líneas y dentro del mismo `flock` que el muestreador; nunca hace fallar el cleanup (opt-out `L2_STATS=0`). Resumen: `./scripts/l2_ctl.sh stats`. Probado con los 4 logs reales de hoy (sesiones de 52, 3, 3 y 1 min, RTT 230–247 ms).
- **Falta de la fase 1**: CSV de MangoHud (solo existe con `Shift_L+F2` y MangoHud es opt-in), diff de inventario `iwo/*.dat` y prueba con una sesión real que se registre sola. **Decisión del usuario** antes del inventario y de las fases PvE/PvP: ¿descifrar en solo lectura los `.dat` Ver413 (`itemname-e`, `npcname-e`, `iwo`) entra en ban-safe?
- Límite conocido: dos clientes del **mismo** perfil a la vez comparten `last_run_<id>.log` (el segundo rota el del primero) y las muestras de red se asignan por perfil y ventana de tiempo, así que en ese caso se cuentan en ambas sesiones.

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

- **T4b, relays `l2_auth_proxy` huérfanos** (2026-12-23, `a67588e`; cerrado 2026-12-24): el relay es del prefijo (`relay_<prefijo>.pid`), lo para el último lanzador que sale y `stop` suelta los de lanzadores forzados (`TestSharedRelay`). Lo que quedaba abierto (relays de antes del cambio, sin fichero) ya no puede repetirse: el 2026-12-24 no queda ninguno vivo y todo relay nuevo tiene fichero.
- **T4, SIGKILL (`rc=137`) al salir** (2026-12-24): era MangoHud. Con él cargado, 4 de 6 salidas acabaron en 137. Bash decía `Terminado (killed)` y no hubo OOM. La traza `WINEDEBUG=+timestamp,+seh,+process` del cierre de Windows era idéntica línea por línea en las salidas limpias y en las de 137. El perfil plus (3 de 3 con 137) salió limpio sin capas y también con solo vkBasalt. Mitigación: MangoHud opt-in (`--mangohud` / `L2_MANGOHUD=1`; test `test_launcher_layers`). Falta la prueba inversa (plus con solo MangoHud → 137): si vuelve a aparecer un 137 sin MangoHud, reabrir. Mecanismo probable, sin comprobar en el código de Wine: wineserver mata con SIGKILL un proceso que tarda en salir, con el hilo NVML de MangoHud colgado al cerrar.
- **Texel de la pirámide en `l2bloom`** (2026-12-24, `fc7f0cb`): `L2B_TEXEL` desde el tamaño entero real del nivel (Down5 a 1008 px: 1/7, no 1/7.875), tests que evalúan las macros a 5 resoluciones (`tests/hlsl_expr.py`). `l2_gi.fx` no cambia (ya usaba `L2G_TSIZE`; ajustar el tap a la esquina desplazaría hasta 1 texel). Los modelos offline usaban otra rejilla (PIL `reduce` redondea hacia arriba) y `resize(BOX)` en float borraba una luz aislada: ahora `pyramid()`/`box_resize` con los tamaños del shader. Diferencia del modelo en capturas reales: bloom máx. 8/255 junto a luces, HUD bit-exacto. Sin A/B in-game (arreglo de corrección; mirar antorchas en la próxima partida).
- **Bugs del review externo** (2026-12-23, `69d39ca`…`ef0f8f6`), cada uno con su test primero:
  - `flock -w 5` bajo `set -e` ya no aborta `stop` ni el cleanup: avisa y suelta el relay.
  - Primer slot libre en vez de pisar `slot_2.pid`; *pinning* por paridad del slot.
  - `stop` usa el wineserver del runner de cada prefijo; `run` y `stop` comparten la resolución del runner.
  - Test de `doctor` acepta Vulkan ≥ 1.3 o `vulkaninfo` sin GPU; fuera `test_documented`.
  - El relay y el puente MSN enlazan su propio puerto y lo comunican por fichero (`scripts/listen_port.py`, sin `ss` ni carrera); un relay que no escucha en 10 s aborta el arranque.
  - `scripts/dev/ci_verify.sh` es el job de Linux, compartido por CI y `ci_replay.sh`. De paso: `bash -n` con varios archivos solo analizaba el primero, así que el CI nunca comprobó `scripts/`. `get_pwsh.sh` queda fijado a 7.7.1 con su SHA-256.
  - Windows: `StartupResolutionX/Y`, tmp con GUID y mutex con nombre en `-Run`.
- **Review duro, lote 1** (2026-12-23, `cf4d561`): cambio de slot de `Option.ini` a prueba de cortes, `apply_tuning`/`quick_setup` respetan el modo, `stop` solo toca su perfil y deja limpiar al lanzador, una señal durante la preparación termina sin arrancar el juego, dual-box con su propio directorio en los tests.
- **Mapa de catacumbas en el diario** (2026-12-23, `8e9b606`): `qol_overlay` declarativo con MD5 fijado (decisión del usuario; excepción ban-safe declarada).
- **Review duro, lote 2** (2026-12-23, `a67588e`): relay de login por prefijo y lock no heredado por procesos auxiliares, `--asedio` hereda la pantalla, `--wined3d` con carga moderada, sincronización según lo que soporta el runner (Wine 11.22 staging: solo ntsync; GE: solo esync/fsync), cadenas A/B en sanitize y LUT, `visual_guard` con modo y overlay, documentación al día.
- **Review duro, lote 3** (2026-12-23, `f3caee8`…`4dd4893`): instalador de Windows con slots por modo (mismo contrato que Linux, test diferencial), errores visibles, reinstalación que conserva ajustes, `-RemoveDxvk`, Program Files/VirtualStore, copia en `%LOCALAPPDATA%`; CI con acciones fijadas por SHA y una anotación por test fallido.

- **T0** (2026-12-22): trabajo de Fase D, A/B en caliente y bucle de capturas commiteado.
- **T3 parcial** (2026-12-22): `l2gi` en producción (`6e883b0`), `scripts/ab_cost.py` (`951a1ab`, `965561b`), Giran CPU-bound documentado (`b33c7e0`).
