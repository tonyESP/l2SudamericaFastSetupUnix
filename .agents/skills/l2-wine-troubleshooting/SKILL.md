---
name: l2-wine-troubleshooting
description: Diagnóstico y resolución de fallos de red (WSAAsyncSelect), renderizado (D3DDrv/d3d9), case-sensitivity y updaters de Lineage 2 bajo Wine en Linux.
---

# L2 Wine Troubleshooting & Engineering Runbook

Skill de referencia para diagnosticar y resolver bloqueos reales de clientes privados de Lineage 2 (Interlude / C6+) bajo Linux/Wine.

## 1. Login congelado o desconexión inmediata (`WSAAsyncSelect` + Anti-DDoS RTT)

### Síntoma
- Al pulsar **Log In**, el cliente no hace nada o muestra *"You have been disconnected from the server. Please login again."*
- Una conexión TCP directa desde Python (`45.235.99.29:2106`) sí recibe el paquete `Init` (186 bytes), pero `L2.exe` bajo Wine realiza **0 llamadas `recv()`**.

### Causa raíz
- `L2.exe` registra `WSAAsyncSelect(..., 0x507, FD_CONNECT)`, lanza `connect()` (`EINPROGRESS`) y **~48 ms después** llama a `WSAAsyncSelect(..., 0x508, FD_READ | FD_OOB | FD_CLOSE)`.
- Si el AuthServer remoto tarda >50 ms en completar el `SYN-ACK` (p. ej. ~1280 ms por mitigación anti-DDoS), Wine pierde la transición de `FD_CONNECT`/`FD_READ` y nunca invoca `recv()`.
- **Nota crítica**: Bloquear `connect()` con `poll()` y devolver `0` síncrono **rompe** la máquina de estados `WSAAsyncSelect` de Wine; Wine necesita recibir `EINPROGRESS` contra un socket local rápido.

### Solución integrada
1. Declarar en `config/servers.json`:
   ```json
   "auth_proxy": {
     "host": "l2.lineage2sudamerica.com",
     "port": 2106
   }
   ```
2. `scripts/l2_ctl.sh` arranca automáticamente `scripts/l2_auth_proxy.py` en `127.0.0.1:21060` e inyecta `LD_PRELOAD=tools/shims/l2_auth_redir.so`.
3. `connect()` hacia el puerto `2106` se redirige a `127.0.0.1:21060` (`EINPROGRESS` < 1 ms) y el proxy retransmite de forma transparente al servidor real.

## 2. Modal bloqueante *"AGP is deactivated"* en `D3DDrv.dll`

### Síntoma
- `UseAGP=False` en `system/Option.ini` no suprime el popup modal de DirectDraw AGP.

### Causa raíz y solución
- `D3DDrv.dll` comprueba capacidades hardware DirectDraw (`test DWORD PTR [ebx+0x41c4], 0x1000`) antes de consultar `Option.ini`.
- Lo aplica el código, no un binario: `l2_updater.patch_noagp` (en setup y en cada `update`; conserva `D3DDrv.dll.orig`). Salta la comprobación (`1001c437`: `eb 6f`) y anula `MessageBoxW` (`1001c4a2`: `31 c0 90 90 90 90`).

## 3. Proxies `system/d3d9.dll` y elección WineD3D vs DXVK

- Algunos clientes privados incluyen un `system/d3d9.dll` wrapper (p. ej. `d3d9_R21B.dll`) que provoca fallos de inicialización bajo Wine/DXVK (`dxvk::DxvkError`).
- Eliminar `system/d3d9.dll` conflictivo. Si DXVK sigue fallando con el binario del servidor, usar WineD3D (`WINEDLLOVERRIDES="dsetup=n,b"` sin override de `d3d9`) y runner `wine-11.22-staging-amd64` declarado en `config/servers.json` (`"runner": "wine-11.22-staging-amd64"`).

## 4. Updaters, Interfaces base (2.0 / 3.0) y Case-Sensitivity en `ext4`

- **Base completa antes del updater**: Muchos servidores distribuyen un cliente base con la interfaz (`Interface.u`, `interface.xdat`, `InterfaceTextures*.u`) que **no** está en `updater.ini`. Extraer primero el cliente base (p. ej. `l2Sudamerica_fafureon_30.rar` con `unrar` si `7z` da `Unsupported Method` en RAR5) y después sincronizar `updater.ini`.
- **Case-sensitivity en Linux**: Al aplicar `updater.ini` sobre un cliente ya extraído en `ext4`, resolver rutas de forma **case-insensitive** (`Engine.dll` vs `engine.dll`, `Npcgrp.dat` vs `npcgrp.dat`) para sobrescribir los archivos reales sin crear duplicados.
- **Symlink `l2.exe -> L2.exe`**: Mantener `L2.exe` como binario principal y `l2.exe` como enlace simbólico si el updater y `servers.json` difieren en mayúsculas.

## 5. General Protection Fault en `UD3DRenderDevice::GetVertexShader` / `USubSkeletalMeshInstance::Render`

### Síntoma
- Crash al renderizar personajes o NPCs con:
  `General protection fault! History: UD3DRenderDevice::GetVertexShader <- FD3DRenderInterface::SetVertexStreams <- USubSkeletalMeshInstance::Render`

### Causa raíz y solución
- Bajo **WineD3D**, activar `GPUAnimation=True` y/o `PostProc=3` en `system/Option.ini` provoca fallos al compilar/enlazar vertex shaders de skeletal meshes.
- Mantener en `system/Option.ini`:
  - `GPUAnimation=False`
  - `PostProc=0`
  - `AntiAliasing=0`

## 6. `Assertion failed: InPos<=Size` en `RidePacket` (`SkeletalMesh ... NULL`)

### Síntoma
- Crash en mundo abierto al aparecer otro jugador en montura custom:
  `Assertion failed: InPos<=Size [File:..\..\Core\Inc\FFileManagerWindows.h] [Line: 185] ... (Engine.SkeletalMesh LineageNpcs_LionManed_byNevesOma.NevesOma_ManedWyvern_m00 NULL) <- Function Name=RidePacket`

### Causa raíz y solución
- Un cliente vanilla (`Interlude.7z`) + `updater.ini` **no** incluye paquetes custom de monturas/NPCs que solo vienen dentro del cliente completo del servidor (p. ej. `l2Sudamerica_fafureon_30.rar`).
- Extraer siempre primero el archivo completo de Interface del servidor antes de ejecutar `scripts/l2_updater.py`.

## 7. Pérdida de foco / pantalla negra con Super o minimizar en Linux (`d3d9.deviceLossOnFocusLoss`)

### Síntoma
- El cliente está corriendo en modo ventana o sin bordes bajo Wine + DXVK.
- Al pulsar la tecla Super/Windows, hacer Alt-Tab o minimizar/restaurar, en algunas configuraciones la ventana puede quedarse sin foco o en negro.

### Causa raíz y solución vigente (invariante del proyecto)
1. La invariante vigente verificada en `config/dxvk.conf.template`, `config/dxvk.siege.conf.template`, `AGENTS.md` y `tests/test_tuning.py` es:
   ```ini
   d3d9.deviceLossOnFocusLoss = False
   ```
   combinada con `UseTakeFocus=N` en `[Software\\Wine\\X11 Driver]` dentro de `prefixes/*/user.reg` y `dxvk.allowFse = False`.
2. Esto evita falsas pérdidas de dispositivo D3D9 al usar Super/Alt-Tab en compositores X11 (Cinnamon/GNOME) con `StartupFullScreen=False`.
3. Si alguna versión específica de driver/compositor presenta pantalla negra al minimizar/desminimizar en ventana, prueba `d3d9.deviceLossOnFocusLoss = True` de forma aislada en ese perfil (no en las plantillas globales sin re-validar Alt-Tab/Super en vivo) y pulsa la flecha derecha (`Right`) si usas `vkBasalt` para forzar repintado del frame.

## 8. Gestión de cuelgues y limpieza de recursos dual-box (`stop` / `kill`)

Para terminar de forma segura instancias colgadas sin dejar sockets huérfanos ni locks de dual-box:
```bash
# Detener todas las instancias de L2 y procesos asociados limpiamente
./scripts/l2_ctl.sh stop all

# O detener un perfil específico
./scripts/l2_ctl.sh stop l2suda-optimizado
```
Qué hace (desde 2026-12-23, `scripts/lib/dualbox.sh`):
- Solo toca los lanzadores del perfil pedido (`slot_<N>.pid` = `PID PERFIL SLOT PREFIJO`).
- Cierra `L2.exe` (TERM, a los 5 s -9) y el wineserver del prefijo, y **deja que el lanzador limpie solo**: proxy, MSN, telemetría y prewarm. Solo si no sale lo fuerza.
- Suelta los relays `relay_<prefijo>.pid` que hayan quedado.
- **Nunca borra `launch.lock`**: un inode nuevo dejaría a dos lanzadores en la fase de arranque a la vez.
- Un PID reutilizado no cuenta como lanzador: se exige `l2_ctl.sh` en su línea de comandos.

### Dos clientes en un prefijo: el login de la segunda ventana
- **Síntoma**: con dual-box en el mismo prefijo, la segunda ventana no loguea, o se queda sin login al cerrar la primera.
- **Causa**: los dos `L2.exe` comparten wineserver, y en Wine 11.22 el wineserver hace el `connect()` de los sockets asíncronos con el entorno del **primer** cliente. El relay propio de la segunda instancia nunca se usaba.
- **Solución**: el relay es del prefijo. El segundo lanzador reutiliza el puerto del primero y el último que sale lo para.
- **Requisito**: los procesos auxiliares se lanzan con `9>&-`. Si heredan el fd de `launch.lock`, el candado queda tomado toda la partida.

### Sincronización NT: qué soporta cada runner (medido en sus binarios, 2026-12-23)
- `wine-11.22-staging` (Kron4ek): **solo ntsync** (`wineserver` abre `/dev/ntsync`). `WINEESYNC`/`WINEFSYNC` no hacen nada: no aparecen en su `ntdll.so`.
- `lutris-GE-Proton8`: **solo esync/fsync**, sin ntsync.
- `scripts/lib/wine_sync.sh` elige según el runner y lo dice en el log. Si ve `[WARN] Sincronización NT: en el wineserver (lenta)`, cargue `ntsync` (`./scripts/enable_ntsync_hwe.sh`) o use un runner que lo soporte.

## 9. Análisis Forense de Crashes (`logs/last_run_*.log` y `systemd-coredump`)

- **Logs rotados de bajo coste (0 FPS)**: `scripts/l2_ctl.sh` eleva `ulimit -Sn` al límite duro (`ulimit -Hn`, ej. `131072`), configura `DXVK_LOG_LEVEL=error` (`DXVK_LOG_PATH=logs/`) y `WINEDEBUG=-all,err+seh,err+virtual,err+vulkan,err+winediag`, guardando la salida de errores y código de salida en `logs/last_run_<perfil>.log` (con rotación a `logs/prev_run_<perfil>.log`).
- **Aislamiento de archivos runtime**: Antes de arrancar `L2.exe`, `l2_ctl.sh` rompe automáticamente cualquier *hardlink* (`nlink > 1`) sobre archivos escribibles (`Option.ini`, `WindowsInfo.ini`, `L2CompiledShader.bin`, `l2s_capas_test07.log`, `chatfilter.ini`, `user.ini`) para evitar corrupción en Dual-Box o al alternar perfiles.
- **Inspección de `SIGSEGV` en `ntdll.so`**: Si `L2.exe` genera un coredump de Linux, usar `coredumpctl list` y `coredumpctl info <PID>` junto con `objdump -d` sobre `ntdll.so` para distinguir carreras internas del runner (p. ej. `server_call_unlocked` en `wine-11.22-staging`) frente a excepciones de UE2.5 (`setup_raise_exception`) o fallos de Vulkan/DXVK.
- **Invariante de traps en Bash**: Las variables usadas por `cleanup_run()` en `trap cleanup_run EXIT` (`_L2_NETLOG_FILE`, `_L2_SLOT_PID_FILE`, `_L2_RUN_*`) deben ser globales, nunca `local` a `cmd_run()`, porque el trap `EXIT` se ejecuta tras salir del ámbito de la función.

## 10. Crash `Runaway loop detected` en `InventoryWnd` al craftear o actualizar inventario

### Síntoma
- *Critical Error* de UE2.5 al craftear en tiendas de enanas (*Dwarven Manufacture*) o recibir cambios de inventario:
  `InventoryWnd Transient.InventoryWnd0 (Function Interface.InventoryWnd.496:0144) Runaway loop detected (over 1000000 iterations)`
  `History: ... <- (InventoryWnd, Function Interface.InventoryWnd.OnEvent) <- NConsoleWnd::AddInventoryItem <- ItemListPacket`
- `logs/last_run_<perfil>.log` no muestra errores de DXVK/Vulkan/Wine (es un bug interno de UnrealScript de `Interface.u` 3.0 ante una caché de posiciones de mochila corrupta).

### Solución verificada
- Con el cliente cerrado, eliminar el archivo `.dat` más reciente del personaje en `clients/<perfil>/iwo/` (caché local *Inventory Window Order*; no borra ítems del personaje, solo reinicia el orden visual de la mochila). Al reloguear, Interface 3.0 regenera un `.dat` limpio (sin *hardlinks*) y el crafteo rápido vuelve a funcionar sin crashes.
