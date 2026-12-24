---
name: l2-provisioning
description: Procedimiento de ingeniería para aprovisionar, verificar y optimizar clientes de Lineage 2 bajo Linux con Kron4ek Wine Staging y DXVK.
---

# L2 Provisioning & Benchmark Runbook

Este runbook describe el protocolo técnico estándar para desplegar un nuevo cliente de Lineage 2 en el banco de pruebas.

## 1. Verificación de Requisitos Previos (Healthcheck)
1. Ejecutar `./scripts/l2_ctl.sh doctor` para comprobar GPU/Vulkan 1.3 y salud del entorno.
2. Comprobar el runner declarado en `config/servers.json` (por defecto Kron4ek `wine-11.22-staging-amd64`; para Frame Generation `--lsfg`, `wine-11.22-staging-amd64-wow64`).

## 2. Declaración del Servidor
Añadir la entrada correspondiente en `config/servers.json` y validarla con `python3 scripts/l2config.py validate` (`l2config.py` es el único lector con esquema validado):
- `id`: Identificador canónico (kebab-case, debe coincidir con la clave).
- `chronicle`: Versión exacta del cliente.
- `client_dir` y `prefix_dir` (dentro de `clients/` y `prefixes/`).
- `winetricks`: Array de dependencias (`corefonts`, `tahoma`, `d3dx9`, `vcrun2008`, `msxml4`).

## 3. Aprovisionamiento Desatendido del Prefijo
Ejecutar:
```bash
./scripts/l2_ctl.sh setup <server_id>
# Para Frame Generation (lsfg-vk, prefijo aislado #arch=win64):
./scripts/provision_prefix.sh <server_id> --wow64
```
El procedimiento:
- Crea un `WINEPREFIX` aislado (base o `--wow64` para `lsfg-vk`).
- Instala las DLLs de DirectX 9 y runtimes de C++ requeridos.
- Despliega `dxvk.conf`, `vkBasalt.conf` y LUT mediante `scripts/apply_tuning.sh` / `render_template.py`.
- Configura `Option.ini` en **modo ventana** (`StartupFullScreen=False`, obligatorio para evitar cuelgues de X11/Wine) con la resolución útil del panel (`scripts/adapt_display.py`).

## 4. Validación mediante Tests Automatizados
Ejecutar la suite de tests en `tests/`:
```bash
python3 -m unittest discover -s tests -p "test_*.py"
```
Verificar que todos los tests unitarios e integrados pasan antes de autorizar la ejecución.
