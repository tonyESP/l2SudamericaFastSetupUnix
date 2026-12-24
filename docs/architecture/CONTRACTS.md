# Contratos entre Subsistemas — L2 Linux Core

Interfaces de frontera donde un cambio unilateral rompe otro módulo o plataforma.
Ante un cambio en cualquiera de estos contratos, actualiza primero esta especificación y su test diferencial.

---

## 1. Esquema `config/servers.json` (`scripts/l2config.py`)

- **Único lector/validador**: `l2config.load()` valida claves conocidas, tipos y rutas (`TOP_SCHEMA`, `PROFILE_SCHEMA`, `MODE_SCHEMA`). Una clave desconocida o mal tipada lanza `ConfigError`.
- **Única resolución**: `l2config.resolve(data, profile, mode)` aplica en orden: `DEFAULTS` → perfil → `modes[mode]`, y deriva:
  - `option_slot`: el nombre del modo si declara `option_template`; en caso contrario `"diario"`.
  - `mode_dxvk_template`: `dxvk_template` del modo (o del perfil si el modo no lo declara) cuando hay modo; `""` sin modo.
- **Rutas de plantilla**: `option_template` y `dxvk_template` deben ser nombres simples dentro de `config/`, nunca rutas con `/` ni `\`.
- **Paridad Windows**: `setup_windows.ps1` no ejecuta Python, pero `tests/test_windows_setup.py` verifica que sus perfiles, slots, crash-guards y mezcla de `option_overrides` coinciden con `l2config.py` y `patch_option_ini.py`.

## 2. Protocolo lanzador ↔ `run_modes.py config`

- Salida de `run_modes.py config <servers.json> <profile> <mode|"">`: una línea `CLAVE=VALOR` por cada campo en `CONFIG_FIELDS`, en orden.
- Invariantes:
  - Ningún valor puede contener `\n` ni `\r` (`ValueError`).
  - Los booleanos se serializan como `1`/`0`.
  - `scripts/l2_ctl.sh` rechaza cualquier clave desconocida y exige recibir el conjunto exacto de campos (`executable` y `option_slot` no vacíos).
- Códigos de salida: `0` OK, `1` esquema/valor inválido, `2` perfil desconocido, `3` modo desconocido.

## 3. Slots crash-safe de `Option.ini` (`run_modes.py` ↔ `setup_windows.ps1`)

- Cada modo con `option_template` propio conserva su archivo en `system/Option.<slot>.ini`; el slot activo vive en `system/Option.ini` y su nombre en `system/.l2_option_mode` (por defecto `diario`).
- Orden obligatorio de transición (a prueba de cortes en cualquier paso):
  1. Mover `Option.ini` activo → `Option.<activo>.ini` (o copiar si no hay archivo destino ni plantilla).
  2. Escribir atómicamente `.l2_option_mode` con `<nuevo_slot>\n`.
  3. Mover `Option.<nuevo_slot>.ini` (o escribir desde plantilla) → `Option.ini`.
- Recuperación: si `Option.ini` no existe pero `Option.<activo>.ini` sí, se restaura antes de decidir (`recovered`).
- Contrato idéntico en Linux y Windows, verificado por test diferencial en 128 estados (`tests/test_windows_setup.py`).
- Prohibido cambiar de slot si existe una sesión `L2.exe` abierta del mismo cliente en otro modo.

## 4. Concurrencia dual-box y relays locales (`scripts/lib/dualbox.sh`, `scripts/listen_port.py`)

- Directorio de coordinación: `L2_DUALBOX_DIR` (por defecto `/tmp/l2_dualbox_${UID}`).
- `launch.lock`: serializa la fase de arranque y la liberación del relay. **Nunca** se borra (un inode nuevo rompería la exclusión mutua). Todo proceso auxiliar lanzado dentro del lock cierra el descriptor (`9>&-`).
- `slot_<N>.pid`: primer entero libre `N >= 1`, contenido exacto: `PID PERFIL OPTION_SLOT PREFIJO`. Un PID solo cuenta como vivo si `kill -0` pasa y `/proc/<pid>/cmdline` contiene `l2_ctl.sh`. El *CPU pinning* sigue la paridad de `N`.
- `relay_<PREFIJO>.pid`: contenido `PID PUERTO`. El relay de login pertenece al prefijo Wine (el `wineserver` de Wine 11.22 conecta con el entorno del primer cliente). Lo detiene el último lanzador del prefijo que sale (o `stop` tras un cierre forzado).
- Enlace de puerto (`scripts/listen_port.py`): cada relay (`l2_auth_proxy.py`, `l2_msn_bridge.py`) enlaza su propio puerto libre (desde base + 64 intentos, o puerto fijo si se pasa por variable de entorno) y escribe atómicamente `<prefijo>.$$.port` o `msn_<id>.$$.port` tras `listen()`. `wait_port_file` corre en la shell del lanzador (nunca en `$(...)`) para atender `SIGTERM` de inmediato; `cleanup_run` borra `*.$$.port`.

## 5. Shim de red C y puente MSN (`tools/shims/l2_auth_redir.c`, `scripts/l2_msn_bridge.py`)

- ABI del shim: marcador `.rodata` `L2_SHIM_ABI=2`. `run_start_msn_bridge` falla cerrado si falta este marcador (impide exponer credenciales Passport/MSN a Internet).
- Variables de control: `L2_TCP_NODELAY`, `L2_AUTH_TARGET_PORT`, `L2_AUTH_PROXY_PORT`, `L2_AUTH_TARGET_IP`, `L2_MSN_BRIDGE`, `L2_MSN_TARGET_PORT`, `L2_MSN_PORT`, `L2_MSN_PASSPORT_PORT`.
- Sinkholes locales para MSN/Passport: `messenger.hotmail.com` → `198.18.0.1`, `nexus.passport.com` → `198.18.0.2`. Resoluciones IPv6/no-IPv4 fallan cerradas (`EAI_NONAME` / `HOST_NOT_FOUND`).
- Privacidad MSNP8: `nwindow.dll` reenvía todo texto de `ChatWnd` en claro al GameServer (`0xCE`). El plano Switchboard permanece cerrado; solo se permiten superficies cero-`0xCE` (estado en `MsnTree` y toasts `AlarmWnd`).
- Certificados locales de la CA MSNP8: directorio `0700`, clave privada `0600`.

## 6. Capas Vulkan implícitas, `vkBasalt` y profundidad (`scripts/lib/run_layers.sh`)

- **Orden obligatorio en `XDG_DATA_DIRS`** (de izquierda a derecha, más cerca de DXVK → más cerca del ICD):
  `vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...` (32-bit sin LSFG: `vkbasalt/xdg32:mangohud/xdg:...`).
- **`lsfg-vk`**: solo como capa **implícita** vía `XDG_DATA_DIRS` sobre `wine-11.22-staging-amd64-wow64` y prefijo `<id>-wow64`. Nunca en `VK_INSTANCE_LAYERS` (rompe `DISABLE_LSFG=1` y causa recursión fatal).
- **MangoHud**: opt-in explícito (`--mangohud` o `L2_MANGOHUD=1`). El flag `mangohud` del perfil solo lo habilita.
- **Cadena `vkBasalt` y profundidad**: `build_l2fx.py sanitize` y `gen_color_lut.py ensure/ab-pngs` inspeccionan **todas** las cadenas (`effects`, `effects2`...). Un `.cube` ausente causa pantalla blanca; si falla `ensure`, `vkBasalt` se desactiva para la sesión. Cuando alguna cadena activa usa `depthCapture = on`, el lanzador añade `dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False` a `DXVK_CONFIG`.
- **Salida de `build_l2fx.py sanitize`**: solo la ruta en `stdout`; los errores van a `stderr` (no capturar con `2>&1`).
- **A/B en caliente**: `scripts/ab_capture.py` y `scripts/ab_cost.py` solo envían `XF86Launch5..8` y nunca input de juego ni credenciales.

## 7. Plantillas de configuración (`scripts/render_template.py`)

- Toda plantilla de `config/` que necesite la ruta del repositorio usa únicamente el marcador `@L2_ROOT@`.
- Cualquier otro marcador que case `@L2_[A-Z0-9_]+@` es error.
- Escritura atómica en destino con modo opcional (`--mode 755` para `.desktop`).
- `scripts/visual_guard.py` compara el archivo desplegado contra `render_template.render(plantilla, root)` para detectar deriva.
