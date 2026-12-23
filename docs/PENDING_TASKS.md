# Tareas pendientes — L2 Linux Core

Registro vivo de trabajo pendiente. Creado **2026-12-22**. Cada tarea lleva su evidencia, el primer paso concreto y el criterio de "hecho".
Al cerrar una tarea: moverla a "Hechas" con fecha y commit, y documentar el resultado en `AGENTS.md` si cambia un invariante.

Orden recomendado: **P0 → P1 → P2**. Dentro de cada prioridad, de arriba abajo.

---

## ▶ Próxima sesión

- **Primero: bugs del review externo (2026-12-23), verificados en el código; van antes del lote 4.** Cada uno con su test primero:
  1. **Puerto del relay y del MSN** (`l2_ctl.sh`, bloque `proxy_host`): se elige con `ss -tln` y se lanza con ese puerto fijo, así que hay carrera entre comprobar y usar. Si `bind()` da `EADDRINUSE`, el arranque aborta en vez de probar el siguiente; si `ss` no ve el puerto en 2 s y el proceso sigue vivo, se continúa igual. Arreglo: que `l2_auth_proxy.py` enlace (puerto 0 o avance en `EADDRINUSE`) y escriba el puerto real tras `listen()` en un fichero que el lanzador espera.
  2. **`flock -w 5` bajo `set -e`** (`cleanup_run`, `cmd_stop`): `command -v flock && flock -w 5 8` es lo último de la lista `&&`. Si vence el plazo, la subshell aborta sin soltar el relay, y en `stop` corta el comando. Arreglo: `flock -w 5 8 || log_warn …` y seguir.
  3. **Solo dos slots** (`l2_ctl.sh`, `slot_1`/`slot_2`): una 3.ª instancia sobrescribe `slot_2.pid` y deja a la 2.ª invisible para `stop` y para el relay compartido. Arreglo: primer hueco libre (o `slot_$$`), y el pinning de CPU por índice de slot.
  4. **`stop` usa un único wineserver** (el primero de una lista fija) para todos los prefijos, incluidos `*-wow64` y otros runners. `wineserver -k` puede fallar por versión distinta, y el error se silencia. Arreglo: el wineserver del runner de cada prefijo (resolución compartida con `cmd_run`).
  5. **`test_orchestrator.test_doctor_command_success`** exige literalmente "Vulkan 1.3": falla con drivers 1.4, y también con `vulkaninfo` sin GPU accesible (SSH, contenedor). Esto último lo provocó el `doctor` honesto del lote 2. Arreglo: aceptar `Vulkan 1.[3-9]` o el mensaje "no informa".
  6. **Windows**: `Set-Screen` no toca `StartupResolutionX/Y`, que `adapt_display.py` sí actualiza. `Write-BytesAtomic` usa `<archivo>.tmp` fijo y `-Run` no toma mutex: dos accesos directos pulsados a la vez pueden pisarse. Arreglo: tmp con GUID y un `System.Threading.Mutex` con nombre alrededor del cambio de slot.
  7. **`scripts/dev`**:
     - `ci_replay.sh` no pasa ShellCheck ni compila el shim, como sí hace el CI, y el `grep` oculta la traza si unittest revienta antes del resumen; arreglo: replicar el job entero y mostrar la cola del log si falla.
     - `get_pwsh.sh` no verifica hash; arreglo: versión fijada con su SHA-256.
  8. **Quitar `tests/test_dev_scripts.py::test_documented`**: comprueba que la documentación menciona dos scripts, no comportamiento (meta-tooling sin valor, como señala el revisor).
  - No se reproduce: el revisor vio `tcp_slow_start_after_idle=1`, pero aquí está a 0. Su entorno no era este equipo, lo que explica también el `EADDRINUSE` en 21060 y `vulkaninfo` sin GPU.
  - Rumbo: tras estos bugs, del lote 4 se hacen los pasos que reducen bugs (1–4 y `fxc` en CI); el resto, solo si no retrasa la vuelta a **T1** (cuello de CPU en Giran).

- **Review duro 2026-12-23: lote 4 (arquitectura), pendiente.** Lotes 1–3 hechos (ver "Hechas"). Informe completo en Engram (`review/2026-12-23-hard-review`, #847). Orden acordado, cada paso con TDD y verificación según la skill `l2-dev-verification`:
  1. **Ampliar el harness** (`tests/launcher_tree.py`) para comprobar el entorno real que recibe wine y sustituir los tests que hacen grep del código: orden de capas `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg`, LSFG nunca en `VK_INSTANCE_LAYERS`, `DXVK_CONFIG` con depth, `WINEDLLOVERRIDES` de `--wined3d`.
  2. **`scripts/l2config.py`**: esquema de `servers.json` validado (claves conocidas, tipos, rutas de plantillas), valores por defecto y `extends`, y **una sola** resolución perfil+modo. Hoy la mezcla está en 4 sitios (`run_modes.config_lines`, `patch_option_ini.load_server_overrides`, `apply_tuning.sh`, `setup_windows.ps1`).
  3. **Protocolo `CLAVE=VALOR`** en vez del `read` posicional de 18 líneas en `cmd_run` (`run_modes.py config`).
  4. **Partir `cmd_run`** (~875 líneas) en `scripts/lib/run_*.sh`: `free_port`, `wait_listen`, `shim_preload`, `install_if_changed`, capas Vulkan, red y telemetría. Arregla de paso los SC2337.
  5. `render_template.py` y `lsfg_conf.py`; placeholder neutro `@L2_ROOT@` en vez de `/mnt/disk4u/L2` en las plantillas.
  6. **CI**: mypy y compilación de shaders con `fxc` (hoy los tests de shaders se saltan siempre en CI).
  7. AGENTS.md reducido a invariantes, con las decisiones y mediciones en `docs/DECISIONS.md`; renombrar o quitar la opción `nvidia_af_16x` (su nombre ya no describe lo que hace).
  - Al terminar: prueba con el juego real (pedir al usuario que lo cierre antes).
- **Restos menores del review**: texel de bloom/GI (abajo, sesión visual). En Windows faltan dual-box y la cadena de efectos (vkBasalt solo existe en Linux), y no se ha comprobado a mano en un PC de jugador el acceso directo y `-ErrorBox` (el CI no puede abrir ventanas).

- **God rays `l2rays` descartados con capturas reales** (`SHADER_ROADMAP.md` §6.4): 9 escenas (luna, amanecer, día con flare), siempre velo o halo y ningún haz; el cielo ya trae rayos pintados y el flare `Sun01` se dibuja encima de todo. Idea derivada, más barata: gradación nocturna (caras iluminadas por la luna en frío, antorchas en cálido).
- Alternativas: **T1** (FPS en Giran) o **T4b** (relays huérfanos).
- **Margen de calidad restante** (evaluado 2026-12-23): el postprocesado está cerca de su techo (lo limitan los assets de 2004: texturas, mallas, luz plana; más detalle medido ≠ perceptible, como con `l2ws`). Orden recomendado:
  1. **T1 fluidez**: mediana 42–53 FPS y caídas a ~1 FPS; hoy es la mayor pérdida de calidad percibida.
  2. **A/B de pop-in** — **hecho en ciudad (2026-12-23), abierto en campo**: plaza de Giran con zoom máximo, 8/8/8/8 (`captures/popin/A*`) frente a 8/6/4/6 fijado con `L2_OPTION_SET` (`B*`): sin diferencia visible (edificios, tiendas, adornos y árboles del fondo en ambas); toda la plaza cae dentro de `StaticMesh=4`. El override no aporta en ciudad ni cuesta FPS. Falta una vista larga de campo abierto, donde 4 frente a 8 sí podría notarse. A/B de una sola variable: `L2_OPTION_SKIP="<Sección>"` / `L2_OPTION_SET="Sec.Clave=Valor ..."` (`L2_OPTION_OVERRIDES=0` quita también `IsKeepMinFrameRate`, que acerca la niebla: no sirve para esto).
  3. Las dos gradaciones de abajo como pulido; después, quizá contraste local (riesgo de halos, puede no notarse).
  - Cerrado: texturas HD/IA (`.utx`), supersampling (UI de píxel fijo), HDR/glow nativo, `l2atmos`, god rays, DoF/CA/grano/SSR.
- **Texel de la pirámide en `l2bloom`/`l2gi`** (review 2026-12-23, efecto pequeño, pendiente de sesión visual): los niveles usan `BUFFER_HEIGHT/N` entero (1008 px: /32 → 31, /128 → 7) pero `L2B_TEXEL(div) = PX*div` (`config/l2fx/l2_bloom.fx`) supone mitades exactas: en Down5 el texel real es 1/7, no 1/7.875 (~12 %), halo algo desplazado en el nivel más ancho; en `l2_gi.fx` el tap bilineal "2x2 en la esquina" deja de caer en esquina con niveles impares (acotado). Arreglo: texel desde el tamaño real `int(BUFFER_*/div)`, como ya hace `L2G_TSIZE`; validar con `bloom_model.py`/`gi_model.py` y A/B ↓ antes de promover.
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

### T4. GPF al salir del juego en Giran
- 2026-12-23: dos salidas seguidas con `rc=137` (SIGKILL); en la segunda el cliente escribió `Option.ini` 1 s antes, así que algo mata el proceso tras el guardado normal. No quedaron relays huérfanos. La tercera salida del día (14:17, sesión `--ab`) fue limpia, `rc=0`: el fallo no es sistemático.
- **Estado**: solo silenciado (`ShowCrashDialog=0` en `user.reg`), no corregido. Diagnóstico previo: destrucción de muchos actores/mallas dinámicas al cerrar en ciudades densas (Engram, "Diagnosed Giran Exit GPF").
- **Primer paso**: reproducir saliendo en Giran con `WINEDEBUG=+seh` y guardar la traza. Comprobar si salir desde una zona vacía (o tras `/unstuck`) lo evita. Valorar si afecta a la persistencia de `Option.ini`/UI (el cliente guarda al salir).
- **Hecho cuando**: se entiende la causa y, o bien hay mitigación ban-safe, o se documenta que es inocuo (no pierde configuración).

### T4b. Relays `l2_auth_proxy` huérfanos — **casi hecho (2026-12-23, `a67588e`)**
- Hoy el relay es del prefijo (`relay_<prefijo>.pid`): lo para el último lanzador que sale, y `stop` suelta los que queden de lanzadores forzados (test `TestSharedRelay`). Queda abierto: relays de antes de este cambio, sin fichero, siguen siendo invisibles para `stop`.
- **Evidencia (2026-12-22)**: tras salidas forzadas (rc=137) quedaron 9 relays en 21060–21068 y `l2_ctl.sh stop all` no los veía; el siguiente login se quedaba colgado (cuenta aún "online"). Se mataron a mano por PID.
- **Primer paso (TDD)**: test de que `stop all` detecta y termina relays sin `L2.exe` asociado; `trap` en `l2_ctl.sh run` que mate su relay al salir el cliente con cualquier código.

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

- **Review duro, lote 1** (2026-12-23, `cf4d561`): cambio de slot de `Option.ini` a prueba de cortes, `apply_tuning`/`quick_setup` respetan el modo, `stop` solo toca su perfil y deja limpiar al lanzador, una señal durante la preparación termina sin arrancar el juego, dual-box con su propio directorio en los tests.
- **Mapa de catacumbas en el diario** (2026-12-23, `8e9b606`): `qol_overlay` declarativo con MD5 fijado (decisión del usuario; excepción ban-safe declarada).
- **Review duro, lote 2** (2026-12-23, `a67588e`): relay de login por prefijo y lock no heredado por procesos auxiliares, `--asedio` hereda la pantalla, `--wined3d` con carga moderada, sincronización según lo que soporta el runner (Wine 11.22 staging: solo ntsync; GE: solo esync/fsync), cadenas A/B en sanitize y LUT, `visual_guard` con modo y overlay, documentación al día.
- **Review duro, lote 3** (2026-12-23, `f3caee8`…`4dd4893`): instalador de Windows con slots por modo (mismo contrato que Linux, test diferencial), errores visibles, reinstalación que conserva ajustes, `-RemoveDxvk`, Program Files/VirtualStore, copia en `%LOCALAPPDATA%`; CI con acciones fijadas por SHA y una anotación por test fallido.

- **T0** (2026-12-22): trabajo de Fase D, A/B en caliente y bucle de capturas commiteado.
- **T3 parcial** (2026-12-22): `l2gi` en producción (`6e883b0`), `scripts/ab_cost.py` (`951a1ab`, `965561b`), Giran CPU-bound documentado (`b33c7e0`).
