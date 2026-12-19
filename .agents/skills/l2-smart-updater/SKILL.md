---
name: l2-smart-updater
description: Protocolo de ingeniería para auditar, descargar y replicar parches oficiales de Lineage 2 Sudamérica (updater.ini) de forma atómica, deduplicada y multi-perfil, preservando archivos QoL, DXVK y parches no-AGP.
---

# L2 Smart Multi-Profile Updater Runbook

Skill operativa para sincronizar parches oficiales de **Lineage 2 Sudamérica** (`http://l2updates.com/sudamerica/updater/updater.ini`) sobre múltiples perfiles Linux (`l2suda-optimizado`, `l2suda-asedio`, `l2suda-optimizado-plus`, `l2sudamerica-interlude`) sin romper DXVK, sin perder mejoras éticas QoL y sin contaminar sandboxes aislados.

---

## 1. Flujo Operativo Estándar

### Paso 1: Verificar que no hay instancias de `L2.exe` abiertas
```bash
pgrep -af "L2\.exe|wineserver" || echo "Libre para actualizar"
```
Si hay alguna instancia abierta, cerrarla limpiamente antes de tocar DLLs o paquetes `.utx`/`.ukx`:
```bash
./scripts/l2_ctl.sh stop all
```

### Paso 2: Auditoría en modo solo lectura (`--check`)
Comprueba qué archivos cambiaron en el servidor, cuánto ocupan y qué archivos QoL quedarán protegidos **sin escribir un solo byte en disco**:
```bash
./scripts/l2_ctl.sh update --check
```

### Paso 3: Aplicar la actualización multi-perfil
Descarga los archivos modificados **una sola vez** en el perfil primario (`l2suda-optimizado`), valida MD5 y replica atómicamente mediante *hardlinks* a los perfiles espejo declarados en `config/servers.json`:
```bash
./scripts/l2_ctl.sh update
```

### Paso 4: Verificación post-actualización (Cero Complacencia)
```bash
# Confirmar 0 archivos pendientes en primario y todos los espejos
./scripts/l2_ctl.sh update --check

# Ejecutar la suite completa de tests (config, updater, prefijos Wine, integridad PE32)
python3 -m unittest discover -s tests -p "test_*.py" -v
```

---

## 2. Arquitectura Declarativa (`config/servers.json`)

Cada perfil en `config/servers.json` declara su bloque `"updater"` (Principio Open/Closed):

```json
"updater": {
  "primary": true,
  "mirror_with_primary": false,
  "preserve_files": []
}
```

| Perfil | Rol en `update` | Archivos protegidos (`preserve_files`) |
|---|---|---|
| `l2suda-optimizado` | Primario (descarga desde `updater.ini`) | Ninguno (cliente oficial limpio + DXVK) |
| `l2suda-asedio` | Espejo automático (`mirror_with_primary: true`) | Ninguno |
| `l2suda-optimizado-plus` | Espejo automático (`mirror_with_primary: true`) | `systextures\L2Font-e.utx`, `system\zonename-e.dat`, `system\lineageeffect.u`, `system\l2ui.dll`, `system\l2ui.u` |
| `l2sudamerica-interlude` | Espejo automático (`mirror_with_primary: true`) | Ninguno |
| `l2suda-clan-mod` | Sandbox aislado (`mirror_with_primary: false`) | `systextures\L2Font-e.utx`, `system\skillgrp.dat`, `system\systemmsg-e.dat` |

- Para actualizar un perfil aislado explícitamente (respetando sus `preserve_files`):
  ```bash
  ./scripts/l2_ctl.sh update l2suda-clan-mod
  ```

---

## 3. Invariantes de Ingeniería (Prohibido Romper)

1. **Escrituras atómicas obligatorias (`_atomic_write_bytes` + `os.replace`)**:
   - Varios clientes se aprovisionan con enlaces duros (`cp -al`).
   - **Nunca** escribir sobre un destino con `open(target, "wb")` in-place: mutaría silenciosamente el inodo compartido de otros perfiles (como `l2suda-clan-mod`).
   - Tanto las descargas como el parche binario de `D3DDrv.dll` (`patch_noagp`) deben escribir en archivo temporal del mismo directorio y reemplazar atómicamente con `os.replace()`, rompiendo cualquier enlace duro previo.
2. **Deduplicación segura en espejos (`_atomic_mirror_file`)**:
   - Los assets de solo lectura (`.ukx`, `.utx`, `.unr`, `.usx`, `.dat`, `Engine.dll`) se espejan con `os.link(src, tmp)` + `os.replace(tmp, dst)` en el mismo sistema de archivos (0 GiB duplicados; *fallback* automático a `shutil.copy2` si cambia de dispositivo).
   - `system\D3DDrv.dll` y `D3DDrv.dll.orig` se copian sin *hardlink* (`allow_hardlink=False`) para mantener independiente el parche no-AGP por perfil.
3. **Protección de DXVK y parche no-AGP**:
   - `system\d3d9.dll` se omite siempre por defecto (`skip_d3d9=True`) para no sobrescribir DXVK 32-bit.
   - Si el servidor actualiza `system\D3DDrv.dll`, `l2_updater.py` guarda `.orig` y reaplica automáticamente los parches en `JMP_OFFSET = 0x1C437` y `MSG_OFFSET = 0x1C4A2`. Si los bytes originales cambiaran en un futuro parche del motor, el script emite `[WARN]` sin corromper la DLL.
4. **Resolución *case-insensitive* en Linux `ext4`**:
   - `updater.ini` usa casing de Windows (`system\Engine.dll`, `system\Npcgrp.dat`) mientras que clientes extraídos pueden tener `engine.dll` o `npcgrp.dat`. `resolve_case_insensitive()` localiza el archivo real en disco para evitar duplicados fantasma.
5. **Caché de MD5 por inodo y comprobación previa de tamaño**:
   - `_file_md5()` cachea por `(st_dev, st_ino, st_size, st_mtime_ns)` y compara `expected_size` antes de leer, evitando re-hashear gigabytes compartidos entre perfiles espejo.

---

## 4. Higiene de Prefijos Wine Relacionada (`user.reg`)

Al validar la suite de tests tras actualizar, recordar que en **WINE REGISTRY Version 2** (`prefixes/*/user.reg`) las cabeceras de sección **requieren doble barra invertida** (`[Software\\Wine\\X11 Driver]` y `[Software\\Wine\\WineDbg]`).
- Una sola barra (`[Software\Wine\X11 Driver]`) hace que Wine desescape `\W` y `\X` al cerrar la sesión y reescriba la clave corrupta `[SoftwareWineX11 Driver]`, desactivando silenciosamente `UseTakeFocus=N` y `ShowCrashDialog=0`.
- `tests/test_prefixes.py` valida automáticamente el formato correcto con doble barra en todos los prefijos.
