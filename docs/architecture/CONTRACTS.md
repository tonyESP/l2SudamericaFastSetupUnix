# Contratos entre Subsistemas — L2 Linux Core

Interfaces de frontera donde un cambio unilateral rompe otro módulo o plataforma.
Ante un cambio en cualquiera de estos contratos, actualiza primero esta especificación y su test diferencial.

---

## 1. Esquema `config/servers.json` (`scripts/l2config.py`)

- **Único lector/validador (regla vs deuda)**: `l2config.load()` valida claves conocidas, tipos y rutas (`TOP_SCHEMA`, `PROFILE_SCHEMA`, `MODE_SCHEMA`). Una clave desconocida o mal tipada lanza `ConfigError`. **Validaciones adicionales**: `id == key`, `option_template` y `dxvk_template` deben ser nombres simples que existan en `config/`, `client_dir` debe quedar bajo `clients/` y `prefix_dir` bajo `prefixes/`.
  - Sin excepciones: `l2_ctl.sh` recorre los perfiles (`list`, `stop`) con `l2config.py rows <campo>...` (una línea por perfil: id + campos resueltos separados por `\x1f`, que `read` no colapsa; un campo del esquema ausente sale vacío, uno fuera del esquema es rc 4). `tests/test_ctl_small_commands.py` falla si vuelve un `json.load` a `l2_ctl.sh`.
- **Única resolución**: `l2config.resolve(data, profile, mode)` aplica en orden: `DEFAULTS` → perfil → `modes[mode]`, y deriva:
  - `option_slot`: el nombre del modo si declara `option_template`; en caso contrario `"diario"`.
  - `mode_dxvk_template`: `dxvk_template` del modo (o del perfil si el modo no lo declara) cuando hay modo; `""` sin modo.
- **Paridad Windows**: `setup_windows.ps1` solo cubre `l2suda-optimizado` y `--asedio` (sin `plus` ni `wined3d`). No ejecuta Python, pero `tests/test_windows_setup.py` verifica que sus perfiles, slots, crash-guards y mezcla de `option_overrides` coinciden con `l2config.py` y `patch_option_ini.py`.

## 2. Protocolo lanzador ↔ `run_modes.py config`

- Salida de `run_modes.py config <servers.json> <profile> <mode|"">`: una línea `CLAVE=VALOR` por cada campo en `CONFIG_FIELDS`, en orden.
- Renombres de campo en la serialización respecto al JSON: `auth_proxy.{host,port}` → `proxy_{host,port}`, `mode_dxvk_template` → `dxvk_template`.
- Invariantes:
  - Ningún valor puede contener `\n` ni `\r` (`ValueError`).
  - Los booleanos se serializan como `1`/`0`.
  - `scripts/l2_ctl.sh` parsea con `case`, rechaza cualquier clave desconocida y comprueba un conteo literal exacto (`(( _cfg_n != 18 ))`, `executable` y `option_slot` no vacíos). Añadir o quitar un campo exige editar `CONFIG_FIELDS` y el `case`/literal `18` de `l2_ctl.sh` en el mismo commit.
- Códigos de salida: `0` OK, `1` esquema/valor inválido, `2` perfil desconocido, `3` modo desconocido.

## 3. Slots crash-safe de `Option.ini` (`run_modes.py` ↔ `setup_windows.ps1`)

- Cada modo con `option_template` propio conserva su archivo en `system/Option.<slot>.ini`; el slot activo vive en `system/Option.ini` y su nombre en `system/.l2_option_mode` (por defecto `diario`).
- Validación de nombre de slot: regex `^[a-z0-9_-]+$` (máximo 64 bytes en Python, `{1,32}` en PowerShell).
- Orden obligatorio de transición (a prueba de cortes en cualquier paso):
  1. Mover `Option.ini` activo → `Option.<activo>.ini` (o copiar si no hay archivo destino ni plantilla).
  2. Escribir atómicamente `.l2_option_mode` con `<nuevo_slot>\n`.
  3. Mover `Option.<nuevo_slot>.ini` (o escribir desde plantilla) → `Option.ini`.
- Valores de retorno de `select_option_ini` / `Select-OptionSlot`: `switched | unchanged | recovered | seeded`.
- Recuperación: si `Option.ini` no existe pero `Option.<activo>.ini` sí, se restaura antes de decidir (`recovered`).
- Contrato idéntico en Linux y Windows, verificado por test diferencial en 128 estados (`tests/test_windows_setup.py`; requiere `pwsh` en Linux o job `windows` en CI).
- Prohibido cambiar de slot si existe una sesión `L2.exe` abierta del mismo cliente en otro modo.
- **Guardrails de `Option.ini` (UE2.5)**:
  - `ModelDetail=0` está **invertido** (`1` reduce detalle de malla).
  - `[ClippingRange] Terrain` ≤ 8 (con `10` el cliente descarta la sección entera); `Pawn` no se fuerza (CPU-bound en Giran/asedios).
  - Variables de A/B en caliente sobre overrides: `L2_OPTION_OVERRIDES=0` (opt-out total), `L2_OPTION_SKIP="<Sección>"`, `L2_OPTION_SET="Sec.Clave=Valor ..."`. Los crash-guards (`StartupFullScreen=False`, `UseAGP=False`, `GPUAnimation=False`, `PostProc=0`) no son sobreescribibles.

## 4. Concurrencia dual-box y relays locales (`scripts/lib/dualbox.sh`, `scripts/lib/run_net.sh`, `scripts/listen_port.py`)

- Directorio de coordinación: `L2_DUALBOX_DIR` (por defecto `/tmp/l2_dualbox_${UID}`). *Deuda*: migrar default a `${XDG_RUNTIME_DIR}` o crear con `0700` + verificación de propietario (registrado en `docs/PENDING_TASKS.md`).
- `launch.lock`: serializa la fase de arranque y la liberación del relay. **Nunca** se borra (un inode nuevo rompería la exclusión mutua). Todo proceso auxiliar lanzado dentro del lock cierra el descriptor (`9>&-`).
- `slot_<N>.pid`: primer entero libre `N >= 1`, contenido exacto: `PID PERFIL OPTION_SLOT PREFIJO`. Un PID solo cuenta como vivo si `kill -0` pasa y `/proc/<pid>/cmdline` contiene `l2_ctl.sh`. El *CPU pinning* sigue la paridad de `N`.
- `relay_<PREFIJO>.pid`: contenido `PID PUERTO`. El relay de login pertenece al prefijo Wine (el `wineserver` de Wine 11.22 conecta con el entorno del primer cliente). Lo detiene el último lanzador del prefijo que sale (o `stop` tras un cierre forzado).
- Enlace de puerto (`scripts/listen_port.py`): cada relay (`l2_auth_proxy.py`, `l2_msn_bridge.py`) se lanza con `env -u LD_PRELOAD python3 ... 9>&- &` (no `l2py`, para no crear un subshell que deje huérfano al daemon), enlaza su propio puerto libre (base + 64 intentos, o puerto fijo si se pasa por variable de entorno) y escribe atómicamente `relay_<PREFIJO>.$$.port` o `msn_<id>.$$.port` tras `listen()`. `wait_port_file` (en `scripts/l2_ctl.sh`, llamado desde `scripts/lib/run_net.sh`) corre en la shell del lanzador (nunca en `$(...)`) para atender `SIGTERM` de inmediato; `cleanup_run` borra `*.$$.port`.

## 5. Shim de red C y puente MSN (`tools/shims/l2_auth_redir.c`, `scripts/l2_msn_bridge.py`)

- ABI del shim: marcador `.rodata` `L2_SHIM_ABI=2`. `run_start_msn_bridge` falla cerrado si falta este marcador (impide exponer credenciales Passport/MSN a Internet).
- Variables de control: `L2_TCP_NODELAY`, `L2_AUTH_TARGET_PORT`, `L2_AUTH_PROXY_PORT`, `L2_AUTH_TARGET_IP`, `L2_MSN_BRIDGE`, `L2_MSN_TARGET_PORT`, `L2_MSN_PORT`, `L2_MSN_PASSPORT_PORT`.
- Sinkholes locales para MSN/Passport: `messenger.hotmail.com` → `198.18.0.1`, `nexus.passport.com` → `198.18.0.2:443` (**requiere `L2_MSN_BRIDGE=1` y `L2_MSN_PASSPORT_PORT > 0`**). Resoluciones IPv6/no-IPv4 fallan cerradas (`EAI_NONAME` / `HOST_NOT_FOUND`).
- Límite del shim: `TRACKED_FD_LIMIT = 1024` (solo afecta al seguimiento de `rearm_quickack`, no a la intercepción de `connect()`).
- Dual-box y `--msn`: si `has_active_l2 != 0`, `run_start_msn_bridge` ignora `--msn` y fuerza `L2_MSN_BRIDGE=0` (el `wineserver` compartido conserva el entorno de la primera instancia).
- Privacidad MSNP8: `nwindow.dll` reenvía todo texto de `ChatWnd` en claro al GameServer (`0xCE`). El plano Switchboard permanece cerrado; solo se permiten superficies cero-`0xCE` (estado en `MsnTree` y toasts `AlarmWnd`).
- Certificados locales de la CA MSNP8: directorio `0700`, clave privada `0600`.

## 6. Capas Vulkan implícitas, `vkBasalt` y profundidad (`scripts/lib/run_layers.sh`)

- **Orden obligatorio en `XDG_DATA_DIRS`** (de izquierda a derecha, más cerca de DXVK → más cerca del ICD):
  `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (32-bit sin LSFG: `vkbasalt/xdg32:mangohud/xdg:...`).
- **`lsfg-vk`**: solo como capa **implícita** vía `XDG_DATA_DIRS` sobre `wine-11.22-staging-amd64-wow64` y prefijo `<id>-wow64`. Nunca en `VK_INSTANCE_LAYERS` (rompe `DISABLE_LSFG=1` y causa recursión fatal).
- **MangoHud**: opt-in explícito (`--mangohud` o `L2_MANGOHUD=1`). El flag `mangohud` del perfil solo lo habilita.
- **Cadena `vkBasalt` y profundidad**: `depthCapture` es una clave global del `.conf` (`sanitize` la pasa a `off` solo si ninguna cadena conserva efectos ReShade no integrados). `build_l2fx.py sanitize` y `gen_color_lut.py ensure/ab-pngs` inspeccionan **todas** las cadenas (`effects`, `effects2`...). Un `.cube` ausente causa pantalla blanca; si falla `ensure`, `vkBasalt` se desactiva para la sesión. Cuando alguna cadena activa usa `depthCapture = on`, el lanzador añade `dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False` a `DXVK_CONFIG`.
- **Parches y peculiaridades de `vkBasalt` / DXVK 3.2.1**:
  - `tools/patches/vkbasalt-ab-variants.patch` debe aplicarse **después** de `vkbasalt-lsfg-compat.patch`; sin `effects2` no se leen flechas.
  - Los uniforms/parámetros son globales por nombre: dos variantes no pueden compartir el mismo shader con valores distintos.
  - Toggle en vivo: flecha derecha `Right` (`Home` mueve la cámara de L2).
  - El loader `.cube` de `vkBasalt` trunca (`(unsigned char) 255*x`) → `gen_color_lut.py` escribe `(k+0.5)/255`.
  - DXVK 3.2.1: `d3d9.textureMemory` se mantiene en el default (`L2.exe` es de 32 bits); no existen `d3d9.forceSwapchainMSAA` ni `dxvk.latencySleep`; `AntiAliasing` en `Option.ini` es un no-op (el AA real es SMAA de `vkBasalt`).
- **Salida de `build_l2fx.py sanitize`**: solo la ruta en `stdout`; los errores van a `stderr` (no capturar con `2>&1`).
- **A/B en caliente**: `scripts/ab_capture.py` y `scripts/ab_cost.py` solo envían `XF86Launch5..8` y nunca input de juego ni credenciales.

## 7. Plantillas de configuración (`scripts/render_template.py`)

- Toda plantilla de `config/` que necesite la ruta del repositorio usa únicamente el marcador `@L2_ROOT@`.
- Cualquier otro marcador que case `@L2_[A-Z0-9_]+@` es error.
- Escritura atómica en destino con modo opcional (`--mode 755` para `.desktop`).
- `scripts/visual_guard.py` compara el archivo desplegado contra `render_template.render(plantilla, root)` para detectar deriva.

## 8. Estadísticas de sesión (`scripts/l2_stats.py`, `data/l2_stats.db`)

- Al cerrar cada sesión, `cleanup_run` (`scripts/lib/run_cleanup.sh`) llama a `_record_session`, que ejecuta `l2_stats.py ingest --run-log <logs/last_run_<id>.log> --netlog <net_telemetry.log>` **antes** de recortar `net_telemetry.log` a 200 líneas (dentro del mismo `flock` que usa el muestreador).
- Base SQLite en modo WAL: `data/l2_stats.db` (ignorada por Git). Tablas: `sessions` (índice único `(profile, started_at)` → ingesta idempotente: `ingested | already | no-run`), `net_samples` y `crash_traces`.
- Solo lee logs propios del lanzador (nunca archivos del cliente). Nunca hace fallar el cleanup (`timeout 30`). Opt-out: `L2_STATS=0`.
- Consulta: `./scripts/l2_ctl.sh stats` (`l2_stats.py summary [--limit N]`).
