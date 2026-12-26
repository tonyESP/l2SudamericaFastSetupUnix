# Índice de Arquitectura — L2 Linux Core

Mapa único del repositorio para cargar **solo el contexto necesario** en cada tarea.
`tests/test_architecture_index.py` verifica que todo script del árbol (`scripts/`, más extras declarados) esté listado aquí como token exacto entre backticks y que no queden entradas ni enlaces relativos muertos.

## 1. Enrutado rápido por tarea

*La columna "Tests clave" lista los puntos de entrada principales, no la lista exhaustiva.*

| Si tu tarea toca... | Lee primero | Tests clave |
|---|---|---|
| Perfiles, modos (`--asedio`, `--wined3d`), plantillas o `Option.ini` | [`CONTRACTS.md`](CONTRACTS.md) §1–3, §7 | `test_l2config.py`, `test_run_modes.py`, `test_run_modes_launcher.py`, `test_render_template.py`, `test_option_ab.py` |
| Lanzador, dual-box, `stop`, señales o sync NT | [`CONTRACTS.md`](CONTRACTS.md) §4, §6 | `test_launcher_lifecycle.py`, `test_launcher_layers.py`, `test_wine_sync.py`, `test_orchestrator.py` |
| Red, auth relay, shim C o puente MSN | [`CONTRACTS.md`](CONTRACTS.md) §4–5, [`../MSN_BRIDGE_SPEC.md`](../MSN_BRIDGE_SPEC.md) | `test_auth_proxy.py`, `test_listen_port.py`, `test_msn_bridge.py`, `test_leak_probe.py` |
| Inventario, almacén y recetas (`scripts/l2items/`, web local) | [`specs/l2items.md`](specs/l2items.md), [`CONTRACTS.md`](CONTRACTS.md) §9 | `test_l2items_*.py` (núcleo, web, servicio, lanzador); a ojo: `scripts/dev/l2items_ui_check.py` |
| Telemetría y estadísticas de sesión (`data/l2_stats.db`) | [`CONTRACTS.md`](CONTRACTS.md) §8, [`../L2_TELEMETRY_STATS_SPEC.md`](../L2_TELEMETRY_STATS_SPEC.md) | `test_stats_core.py` |
| Gráficos, shaders, LUT, `vkBasalt` o A/B | [`CONTRACTS.md`](CONTRACTS.md) §6, [`../SHADER_ROADMAP.md`](../SHADER_ROADMAP.md), [`../DECISIONS.md`](../DECISIONS.md) | `test_visual_baseline.py`, `test_l2fx.py`, `test_color_lut.py`, `test_bloom.py`, `test_gi.py`, `test_world_sharpen.py`, `test_vkbasalt_variants.py` |
| Actualizador oficial, `qol_overlay` o descargas | [`STANDARDS.md`](STANDARDS.md) §4, [`../DECISIONS.md`](../DECISIONS.md) | `test_updater.py`, `test_qol_overlay.py`, `test_downloader.py` |
| Instalador Windows (`setup_windows.ps1`) | [`CONTRACTS.md`](CONTRACTS.md) §1, §3, [`STANDARDS.md`](STANDARDS.md) §3 | `test_windows_setup.py` |
| CI, verificación, `mypy` o compilación offline `fxc` | [`STANDARDS.md`](STANDARDS.md) §5, skill `l2-dev-verification` | `test_dependencies.py`, `test_dev_scripts.py`, `test_fxc_support.py` |
| Code review / auditoría multi-agente | [`REVIEW.md`](REVIEW.md), [`STANDARDS.md`](STANDARDS.md), [`CONTRACTS.md`](CONTRACTS.md); subagentes `l2-reviewer` y `l2-verifier` (`.claude/agents/`) | `test_architecture_index.py` |
| Documentación para agentes, backlog, decisiones o encargo a subagentes | `AGENTS.md` §2 (flujo de una tarea), [`REVIEW.md`](REVIEW.md) §1 (encargo), [`../PENDING_TASKS.md`](../PENDING_TASKS.md) (T9), skill `l2-context-maintenance` | `test_architecture_index.py` |
| Nueva feature o refactor no trivial | [`STANDARDS.md`](STANDARDS.md), [`specs/TEMPLATE.md`](specs/TEMPLATE.md) | `test_architecture_index.py` |

## 2. Mapa de subsistemas

### 2.1 Configuración, plantillas y modos

| Archivo | Responsabilidad única |
|---|---|
| `config/servers.json` | Fuente declarativa de perfiles, modos, `qol_overlay`, `updater` y `option_overrides`. |
| `scripts/l2config.py` | Único lector y validador de esquema de `servers.json`; `resolve(data, profile, mode)`. |
| `scripts/run_modes.py` | Serialización `CLAVE=VALOR` para el lanzador y cambio crash-safe de slots de `Option.ini`. |
| `scripts/render_template.py` | Renderizado atómico de `@L2_ROOT@` (rechaza marcadores `@L2_*@` desconocidos). |
| `scripts/patch_option_ini.py` | Crash-guards UE2.5, `option_overrides` del perfil/modo y overrides A/B de una variable. |
| `scripts/adapt_display.py` | Resolución/Hz y `d3d9.maxFrameRate` (detección `xrandr` y herencia `--like-*`). |

### 2.2 Orquestación, aprovisionamiento y ciclo de vida

| Archivo | Responsabilidad única |
|---|---|
| `quick_setup.sh` | Setup inicial interactivo o desatendido (`--non-interactive`, `--deck`, `--client-path`). |
| `scripts/l2_ctl.sh` | CLI principal (`list`, `doctor`, `prewarm`, `download`, `update`, `setup`, `run`, `stats`, `items`, `stop`). |
| `scripts/env.sh` | Rutas base del proyecto y variables de offload NVIDIA en hosts híbridos. |
| `scripts/apply_tuning.sh` | Despliegue atómico de plantillas DXVK/vkBasalt, `Option.ini` diario, LUT y `qol_overlay`. |
| `scripts/provision_prefix.sh` | Creación de prefijos Wine aislados (base y `--wow64`), winetricks y claves de registro. |
| `scripts/lib/run_args.sh` | Parseo y validación de flags CLI de `l2_ctl.sh run`. |
| `scripts/lib/run_cleanup.sh` | Limpieza en traps (`EXIT`/`INT`/`TERM`), ingesta de estadísticas, archivos `*.port`, slot y ruptura de hardlinks. |
| `scripts/lib/run_net.sh` | Precarga del shim, arranque del auth relay por prefijo, puente MSN y muestreador `ss`. |
| `scripts/lib/run_layers.sh` | Capas Vulkan implícitas (`MangoHud` opt-in, `lsfg-vk`, `vkBasalt`), LUT, `l2fx` y depth. |
| `scripts/lib/dualbox.sh` | Contabilidad de slots (`slot_<N>.pid`), conflicto de modo y relay compartido por prefijo. |
| `scripts/lib/client.sh` | Consulta `client_in_use` para detectar sesiones `L2.exe` abiertas de un cliente. |
| `scripts/lib/run_items.sh` | Arranque del servicio `l2items` antes de Wine (`--no-items`, `L2_ITEMS=0`) y subcomando `items`. |
| `scripts/lib/wine_sync.sh` | Detección real de `ntsync`/`fsync`/`esync` en los binarios del runner Wine. |
| `scripts/lib/lsfg_common.sh` | Descubrimiento compartido de `Lossless.dll` (Steam o copia local). |
| `scripts/setup_runner.sh` | Descarga e instalación del runner Kron4ek Wine Staging por defecto. |
| `scripts/setup_dxvk.sh` | Descarga verificada por SHA-256 e instalación de DXVK `v3.2.1` (32-bit). |
| `scripts/setup_mangohud.sh` | Instalación local sin root de MangoHud `v0.8.4` y manifiestos XDG. |
| `scripts/setup_vkbasalt.sh` | Descarga de qUINT fijado, parches y compilación de `vkBasalt` 32/64-bit. |
| `scripts/setup_lsfg.sh` | Instalación de `lsfg-vk` v1/v2 como capa implícita y runner WoW64 puro. |
| `scripts/setup_scx.sh` | Instalación/activación opcional de planificadores `sched_ext` (`scx_lavd`/`scx_bpfland`). |
| `scripts/setup_sys_tuning.sh` | Perfil `sysctl` reversible (BBR/TCP/VM y `split_lock_mitigate`). |
| `scripts/setup_items_capture.sh` | Permiso de captura de `l2items`: `cap_net_raw` solo para `dumpcap` (grupo `wireshark`); `--dry-run`/`--check`/`--apply`. |
| `scripts/enable_ntsync_hwe.sh` | Asistente para habilitar `/dev/ntsync` mediante kernel HWE. |

### 2.3 Red, proxy, shim C y puente MSN

| Archivo | Responsabilidad única |
|---|---|
| `tools/shims/l2_auth_redir.c` | Shim `LD_PRELOAD` (`TCP_NODELAY`, `QUICKACK`, DSCP EF, redirección auth/MSN, ABI v2). |
| `scripts/l2_auth_proxy.py` | Relay TCP local (`127.0.0.1`) hacia el AuthServer para evitar bugs de `WSAAsyncSelect`. |
| `scripts/listen_port.py` | Enlace de puerto libre sin carrera TOCTOU y escritura atómica del fichero `.port`. |
| `scripts/l2_msn_bridge.py` | Puente MSNP8/Passport local con Switchboard cerrado (privacidad Opcode `0xCE`). *Deuda: módulo dios (ver §3.1 y `docs/PENDING_TASKS.md`).* |
| `scripts/l2_leak_probe.py` | Verificador empírico de correlación para auditar fugas del puente MSN. |
| `scripts/research/gs_handshake_probe.py` | Diagnóstico (excepción de `AGENTS.md` §4.1): ¿el handshake del GameServer es el estándar de Interlude? Ver [`docs/research/GS_NET_CAPTURE.md`](../research/GS_NET_CAPTURE.md). |
| `scripts/research/gs_inventory_probe.py` | Diagnóstico (misma excepción) sobre una captura guardada: CLI fina sobre `l2items.protocol` (misma lista blanca); informe de opcodes, tamaños de entrada y huecos. |

### 2.4 Gráficos, shaders, telemetría y A/B

| Archivo | Responsabilidad única |
|---|---|
| `config/l2fx/` | Shaders ReShade FX propios y helpers (la lista viva es el propio directorio). |
| `scripts/build_l2fx.py` | Wrappers con máscara de HUD para qUINT, `sanitize` de todas las cadenas y detección de depth. |
| `scripts/build_fxc.sh` | Compila el compilador offline `tools/vkbasalt/fxc/fxc` desde `scripts/fxc/fxc.cpp`. |
| `scripts/fxc/fxc.cpp` | Fuente C++ del wrapper mínimo sobre `reshadefx` para compilar shaders offline en tests y CI. |
| `scripts/gen_color_lut.py` | Hornea `config/color_grade.json` a LUT `.cube` 64³ y tiras PNG A/B con sello SHA-256. |
| `scripts/vkbasalt_conf.py` | Lector compartido de `vkBasalt.conf` para todas las cadenas (`effects`, `effects2`...). |
| `scripts/visual_guard.py` | Auditoría read-only de deriva entre plantillas, LUT, `Option.ini`, `qol_overlay` y despliegue. |
| `scripts/lsfg_conf.py` | Generación validada y atómica de `conf.toml` para `lsfg-vk` v2. |
| `scripts/bloom_model.py` | Modelo offline de `l2bloom` (pirámide entera y vistas previas; usa Pillow). |
| `scripts/gi_model.py` | Modelo offline de `l2gi` (gather bilateral por log-profundidad; usa Pillow). |
| `scripts/atmos_model.py` | Modelo offline de `l2atmos` (herramienta de evaluación atmosférica; usa Pillow). |
| `scripts/depth_probe.py` | Análisis de capturas de `l2_depth_probe.fx` para verificar Z y máscaras (usa Pillow). |
| `scripts/ab_capture.py` | Bucle de captura A/B vía `XGetImage` usando solo teclas `XF86Launch5..8`. |
| `scripts/ab_cost.py` | Medición emparejada de coste GPU (ms/frame) entre variantes `--ab` con `nvidia-smi`. |
| `scripts/perf_probe.py` | Muestreador externo de `nvidia-smi` y CPU por hilo para clasificar cuellos de FPS. |
| `scripts/l2_stats.py` | Ingesta idempotente y consulta resumen de sesiones, muestras `ss -tin` y trazas de crash en `data/l2_stats.db` (SQLite WAL). |

### 2.4b Inventario, almacén y recetas (`scripts/l2items/`, [`specs/l2items.md`](specs/l2items.md))

Paquete stdlib-only; `PYTHONPATH=scripts python3 -m l2items <comando>` (`./scripts/l2_ctl.sh items`). Núcleo puro arriba, borde abajo.

| Archivo | Responsabilidad única |
|---|---|
| `scripts/l2items/pcap.py` | Lector de pcap clásico en streaming (fichero o tubería) → segmentos TCP IPv4. |
| `scripts/l2items/tcpflow.py` | Reensamblado de un sentido TCP (retransmisiones, desorden acotado, hueco = flujo perdido). |
| `scripts/l2items/protocol.py` | Cifrado de juego Interlude, troceo y **lista blanca** `PARSED_OPCODES` (qué lee y por qué: [`specs/l2items.md`](specs/l2items.md) §4) → eventos. |
| `scripts/l2items/tracker.py` | Estado por conexión (personaje, inventario al día, almacén, libro de recetas) → fotos con escritura espaciada, sesiones y deltas de botín, o `FlowLost`. |
| `scripts/l2items/craft.py` | Calculadora: N intentos/éxitos, intermedios con reserva compartida, máximo fabricable. |
| `scripts/l2items/catalog.py` | Catálogo compacto de objetos y recetas desde origen fijado (commit + SHA-256) y overrides locales. |
| `scripts/l2items/views.py` | Modelos JSON comunes a la web y la CLI. |
| `scripts/l2items/demo.py` | Datos inventados (catálogo y dos personajes) para ver y probar sin el juego. |
| `scripts/l2items/store.py` | SQLite WAL `data/l2items.db`: personajes, fotos con historial acotado, libro de recetas, sesiones y botín por minuto, estado de la captura. |
| `scripts/l2items/watch.py` | Objetos y recetas vigilados (`data/l2items/watch.json`), progreso de cada objetivo y `DropWatcher`, que detecta cuándo cae uno y cuánto falta (toasts del contacto «Botín» del puente MSN). |
| `scripts/l2items/web.py` | Web local (loopback, `Host`, `Sec-Fetch-Site`, CSP), base en solo lectura y única escritura `POST /api/watch` cerrada contra CSRF; `App.handle`/`App.write` son la API sin HTTP. |
| `scripts/l2items/service.py` | Proceso de sesión: `dumpcap` → tracker → store + hilo web; instancia única y fin automático tras el último `L2.exe`. |
| `scripts/l2items/__main__.py` | CLI: `service`, `serve`, `open`, `stop`, `demo`, `replay`, `catalog`, `status`, `inv`, `craft`, `watch`. |
| `scripts/l2items/__init__.py` | Documento del paquete (reglas de la excepción ban-safe). |
| `scripts/l2items/static/` | Frontend sin build (`index.html`, `app.js` módulo ES, `app.css`); `data-testid` y `body[data-ready]` para pruebas. |

### 2.5 Updater, QoL y descarga de clientes

| Archivo | Responsabilidad única |
|---|---|
| `scripts/l2_updater.py` | Sincronización MD5 desde `updater.ini`, espejo multi-perfil y parche no-AGP de `D3DDrv.dll`. |
| `scripts/qol_overlay.py` | Aplicación/verificación por MD5 del mapa de catacumbas (respaldo `.official`). |
| `scripts/l2paths.py` | Utilidades compartidas: rutas seguras, resolución case-insensitive, MD5 y escritura atómica. |
| `scripts/download_clients.sh` | Descarga y staging de clientes desde `config/downloads.json`; verifica SHA-256 cuando está declarado (actualmente vacío en las 4 entradas). |

### 2.6 Windows y verificación / CI

| Archivo | Responsabilidad única |
|---|---|
| `setup_windows.ps1` | Instalador y lanzador Windows (DXVK verificado, slots por modo, mutex, `VirtualStore`). |
| `setup_windows.cmd` | Wrapper CRLF que invoca `setup_windows.ps1` con `-ExecutionPolicy Bypass`. |
| `scripts/dev/ci_verify.sh` | Job completo de CI Linux (`bash -n`, ShellCheck, shim 64-bit, `mypy`, `fxc`, unittest). |
| `scripts/dev/ci_replay.sh` | Ejecuta `scripts/dev/ci_verify.sh` en un contenedor `python:3.12` limpio (requiere checkout principal, no worktree). |
| `scripts/dev/coverage.sh` | La suite bajo cobertura (`.coveragerc`: ramas, `scripts/` entero, subprocesos); falla por debajo de `fail_under`. El CI ejecuta la suite solo por aquí. `--html` deja `htmlcov/`. |
| `scripts/dev/mutation.py` | Pruebas de mutación con cosmic-ray sobre una copia temporal (nunca toca el árbol): módulos de lógica pura por defecto, `-j`, `--list`, `--diffs`, `--max-survival`. Bajo demanda, fuera del CI. |
| `scripts/dev/ci_fxc.sh` | Descarga fuentes fijadas por commit y compila `fxc` para CI. |
| `scripts/dev/precommit.py` | Hooks de git compartidos (`scripts/dev/git-hooks/`): rutas prohibidas, estilo de commit y chequeos rápidos de lo cambiado. |
| `scripts/dev/claude_guard.py` | Guarda `PreToolUse` de Claude Code (`.claude/settings.json`): nada de escrituras en `clients/`/`prefixes/`; con `L2.exe` abierto, nada de editar en sitio el lanzador. |
| `scripts/dev/check.py` | Bucle rápido: chequeos estáticos y solo los tests que nombran o importan lo cambiado (`--list`, `--files`). No sustituye a la suite ni a `ci_replay.sh` antes del push. |
| `scripts/dev/setup_venv.sh` | Crea `.venv` (ignorado por git) con `requirements-dev.txt`; el pre-commit usa su mypy. |
| `scripts/dev/browser_check.py` | "Ojos y manos" de agentes en páginas locales: Firefox headless por WebDriver BiDi (stdlib), solo loopback, pasos `go`/`click`/`type`/`wait`/`wait_js`/`assert`/`shot`, falla con errores de JS. |
| `scripts/dev/l2items_ui_check.py` | Recorrido extremo a extremo de la web de `l2items` sobre la demo, con aserciones y capturas (fuera del CI: necesita Firefox). |
| `scripts/dev/get_pwsh.sh` | Descarga PowerShell 7 fijado por versión y SHA-256 para probar Windows en Linux. |

## 3. Patrones implementados (y deuda conocida)

Separamos patrones arquitectónicos reales de idioms/utilidades compartidas para reutilizar lo que funciona y no maquillar la deuda.

### 3.1 Patrones arquitectónicos

| Patrón | Dónde vive | Por qué se usa aquí / estado |
|---|---|---|
| Configuración declarativa (*Open/Closed*) | `config/servers.json`, `scripts/l2config.py` (`PROFILE_SCHEMA`, `MODE_SCHEMA`, `resolve`) | Añadir perfiles o modos sin ramificar el motor (`if profile == ...`). |
| Validación de esquema en frontera + excepciones de dominio | `scripts/l2config.py` (`ConfigError`, `UnknownProfile`, `UnknownMode`), `scripts/l2paths.py` (`validate_rel_path`) | Rechazar typos, tipos inválidos y *path traversal* en un único punto. |
| *Parse, Don't Validate* (ejemplo real) | `scripts/qol_overlay.py` (`parse -> Overlay`) | Transforma un dict crudo en un objeto tipado validado antes de operar. |
| *Functional Core / Imperative Shell* | `scripts/l2config.py`, `scripts/render_template.py`, `scripts/lsfg_conf.py`, `scripts/qol_overlay.py`, `scripts/l2_stats.py`, `scripts/l2items/` | Lógica pura y determinista testeable sin Wine, GPU ni sistema real. |
| *Plugin / Strategy* (ABC) + *Dependency Inversion* | `scripts/l2_msn_bridge.py` (`MsnContactPlugin`, `SystemLinuxPlugin`, `AiWikiPlugin`, `LootSlotPlugin`, `LootAlertPlugin`, `ProbePlugin`; `TelemetryProvider`/`HostTelemetryProvider`; `AiChatClient`/`GeminiAiClient`) | Contactos y proveedores sustituibles en tests sin red ni hardware real. **Deuda conocida**: `l2_msn_bridge.py` es un módulo dios con `handle_message` sin cablear, `AiWikiPlugin` inactivo en producción, ABCs con una sola implementación y métricas tipadas como strings (registrado en `docs/PENDING_TASKS.md`). |
| Máquina de estados crash-safe (swap con marcador) | `scripts/run_modes.py` (`select_option_ini`) ↔ `setup_windows.ps1` (`Select-OptionSlot`) | Un corte en cualquier paso deja estado recuperable; validada en 128 estados. |
| Proxy local, interceptor y *bind-then-report* | `scripts/l2_auth_proxy.py`, `tools/shims/l2_auth_redir.c`, `scripts/listen_port.py` | Evitar bugs de `WSAAsyncSelect` y carreras TOCTOU al asignar puertos. |

### 3.2 Idioms y utilidades compartidas

| Utilidad / Idiom | Dónde vive | Nota de uso |
|---|---|---|
| Value Objects inmutables vs DTOs mutables | Inmutables: `MsnGroup`, `MsnContact` (`l2_msn_bridge.py`), `Step` (`ab_capture.py`), `Run` (`l2_stats.py`). Shallow-frozen (dict mutable): `Overlay` (`qol_overlay.py`). Mutables: `Report` (`qol_overlay.py`), `MirrorSpec` (`l2_updater.py`). | Usar `@dataclass(frozen=True)` con campos inmutables (ej. `tuple`/escalares) cuando el objeto represente un valor de dominio. |
| Escritura atómica y renderizado de plantillas | `scripts/l2paths.py` (`atomic_write_bytes`, `atomic_mirror_file`), `scripts/render_template.py` (`render`, `write_atomic`) | Evitar archivos truncados y romper *hardlinks* compartidos. **Deuda**: aún coexisten copias locales de `_write_atomic`/`.tmp.<pid>` (ver `STANDARDS.md` §1 y `PENDING_TASKS.md`). |
| Harness hermético y decorador de compuerta | `tests/launcher_tree.py`, `tests/fxc_support.py` (`needs_fxc`) | Probar el lanzador real sin tocar partidas abiertas y convertir saltos en fallos con `L2_REQUIRE_FXC=1`. |

## 4. Git vs Engram (dónde vive el conocimiento)

- **Git (`docs/architecture/`, `docs/DECISIONS.md`)**: verdad vigente, contratos, estándares, mapa del código y decisiones cerradas con su evidencia. Cambia en el mismo commit que el código.
- **Engram (MCP)**: memoria episódica entre sesiones (hipótesis abiertas, notas de partidas, preferencias del usuario, resúmenes de sesión). Consultar antes de re-investigar; consolidar aquí lo que se convierta en regla permanente.
