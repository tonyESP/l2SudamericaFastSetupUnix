# Estándares de Ingeniería — L2 Linux Core

Reglas aplicables a todo cambio nuevo en Python, Bash, PowerShell, seguridad y testing.
Para saber qué archivo tocar o qué contrato aplica, consulta [`INDEX.md`](INDEX.md) y [`CONTRACTS.md`](CONTRACTS.md).

---

## 0. Prevalencia tecnológica (Python-first)

Cada lenguaje se usa donde aporta más fiabilidad, con **Python 3.12** como opción por defecto para toda lógica nueva.

| Tecnología | Cuándo usarla | Límite explícito |
|---|---|---|
| **Python 3.12** | Opción principal para datos, parsing (JSON/INI/TOML/SQLite), validación, red, ficheros atómicos, generación de configs, modelos y tests. | Ver niveles de dependencia en §1 (runtime core solo stdlib; excepción actual: Pillow en modelos/A-B). |
| **Bash** | Orquestación mínima de procesos, `export` de entorno para Wine/Vulkan y pegamento de setup del SO. | Umbral **para lógica nueva**: si una funcionalidad nueva supera ~100 líneas o requiere lógica/datos no triviales, escribirla en Python (14 de 28 `.sh` existentes ya superan 100 líneas por historia). |
| **C** | Exclusivamente intercepción `LD_PRELOAD` de sockets (`tools/shims/l2_auth_redir.c`). | Compilado con flags de endurecimiento y ABI versionada (`L2_SHIM_ABI=2`). |
| **PowerShell 5.1+** | Exclusivamente instalador/lanzador nativo en Windows (`setup_windows.ps1`). | Solo ASCII, sin módulos frágiles y con paridad diferencial frente a Python. |
| **ReShadeFX / HLSL** | Exclusivamente shaders de post-procesado (`config/l2fx/`). | Validados con `fxc` en CI (`L2_REQUIRE_FXC=1`). |

---

## 1. Python (Especificación, Clean Code y Clean Architecture)

### Dependencias por nivel (regla vs estado real)
- **Runtime `3.12` — núcleo stdlib-only**: `l2config.py`, `run_modes.py`, `render_template.py`, `patch_option_ini.py`, `adapt_display.py`, `l2paths.py`, `qol_overlay.py`, `l2_updater.py`, `l2_auth_proxy.py`, `listen_port.py`, `l2_msn_bridge.py`, `l2_stats.py`, `visual_guard.py`, `lsfg_conf.py`, `build_l2fx.py`, `vkbasalt_conf.py`, `perf_probe.py`, `ab_cost.py`, `l2_leak_probe.py`, paquete `l2items/` (incluido su frontend: JS sin build ni dependencias).
- **Scripts que hoy usan Pillow (`PIL.Image`)**:
  - Import de módulo (herramientas offline de imagen): `bloom_model.py`, `gi_model.py`, `atmos_model.py`, `depth_probe.py`.
  - Import local (solo en subcomandos de imagen): `ab_capture.py` (capturas PNG) y `gen_color_lut.py` (`render_png`/`ab-pngs`; **sí se invoca en runtime `--ab`** desde `scripts/lib/run_layers.sh`).
- **Dependencias de desarrollo**: fijadas con `==` en `requirements-dev.txt` y verificadas por `tests/test_dependencies.py`. No introducir nuevas dependencias de terceros en el núcleo runtime sin decisión explícita.

### Tipado estático (`mypy.ini`)
- `mypy.ini` cubre **`scripts/`** (excluye `tests/`) y activa `check_untyped_defs = True`, `no_implicit_optional = True`, `warn_unused_ignores = True`, `warn_redundant_casts = True` (**no** activa `disallow_untyped_defs`).
- Se ejecuta en CI antes de `unittest`. Toda función pública nueva lleva anotaciones de tipo completas.
- Preferir genéricos nativos (`list[...]`, `dict[...]`, `tuple[...]`, `X | Y` — PEP 585/604) en código nuevo y `TypedDict` (PEP 589) para dicts con forma fija en vez de `dict[str, Any]`.

### Arquitectura: Núcleo Funcional Puro + Borde Imperativo
Clean Architecture en este CLI de sistemas se traduce en separar:
1. **Núcleo puro y determinista**: funciones como `validate`, `resolve`, `parse`, `render` o cálculos de modelo que reciben datos/rutas por parámetro, no leen estado global oculto, no imprimen y **no llaman a `sys.exit()` ni `raise SystemExit`**. Ante error, lanzan excepciones de dominio (`ValueError`, `ConfigError`, `UnknownProfile`, `UnknownMode`).
2. **Borde imperativo (CLI)**: `main(argv: list[str]) -> int` con `argparse`, captura de excepciones de dominio, salida legible (`stderr` para errores) y código de salida explícito. Prohibido `except Exception: pass` silencioso en fronteras de error.

### Guías de decisión rápida en Python
- **`Protocol` (PEP 544) vs `ABC`**: preferir `Protocol` para contratos estructurales ligeros o tests; reservar `ABC` solo cuando varios plugins comparten lógica base real.
- **`__enter__` / `__exit__`**: usar context managers (`with`) para archivos, conexiones SQLite, sockets y temporales (objetivo: cero `ResourceWarning`).
- **Value Objects**: `@dataclass(frozen=True)` con campos realmente inmutables (escalares o `tuple`) para datos de dominio; `@dataclass` mutable solo para acumuladores/reportes (`Report`).
- **Dispatch declarativo (*Open/Closed*)**: nuevos perfiles, modos, `qol_overlay` y `option_overrides` viven en `config/servers.json` y se validan en `scripts/l2config.py`; prohibido añadir `if profile == "..."` en el motor.
- **Inyección de dependencias por parámetros**: funciones que tocan disco aceptan `root`, `servers_json` o `out_dir` para testearse en `tempfile.TemporaryDirectory()`.

### Escritura atómica (API real y deuda CWE-377)
- **Usar únicamente las utilidades existentes**:
  - `l2paths.atomic_write_bytes(target: str, data: bytes, mode: int = 0o644) -> None` para binarios (`bytes`).
  - `render_template.write_atomic(path: str, text: str, mode: Optional[int] = None) -> None` para texto UTF-8 (`str`).
  - `l2paths.atomic_mirror_file(src: str, dst: str, allow_hardlink: bool = True) -> None` para espejos de archivos.
- **No** crear copias nuevas de `_write_atomic`. Deuda conocida (registrada en `docs/PENDING_TASKS.md`): aún existen implementaciones duplicadas y 4 sitios Python que usan temporales predecibles `.tmp.<pid>` (`gen_color_lut.py`, `l2_msn_bridge.py`, `run_modes.py`, `adapt_display.py`, más inline en `setup_lsfg.sh`), violando CWE-377.

### Deuda de empaquetado: `sys.path.insert` (*split-brain*)
- Los módulos bajo `scripts/` **no** son aún un paquete instalado; muchos usan `sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))` para importarse entre hermanos tanto ejecutados como script (`python3 scripts/foo.py`) como vía `import scripts.foo`.
- **No se considera un patrón aprobado**, sino deuda de empaquetado: genera *split-brain* de módulos (`scripts.l2config.ConfigError is qol_overlay.l2config.ConfigError == False`), `run_modes.py` y `gi_model.py` lo omiten (fallan con `ModuleNotFoundError` si se importan como `scripts.*`), y `visual_guard.py` inserta dentro de funciones duplicando entradas en `sys.path`.
- Mientras no exista un layout de paquete unificado, evitar insertar dentro de funciones y documentar cualquier nuevo import cruzado.

### Patrones prohibidos (anti-bloat)
- Carpetas artificiales tipo `domain/application/infrastructure/repositories` o interfaces abstractas con una sola implementación.
- Clases wrapper sin estado cuando basta una función de módulo.
- `eval`, `exec`, `pickle` o `subprocess(..., shell=True)`.
- `tarfile.extractall(...)` sin `filter="data"` (PEP 706 en Python 3.12+).
- Duplicar lectores que ya existen (`l2config.py`, `vkbasalt_conf.py`, `render_template.py`, `l2paths.py`).

---

## 2. Bash

- **Modo estricto**: `set -euo pipefail` en todo script ejecutable. Los módulos en `scripts/lib/*.sh` se cargan con `source`: **no** llevan bit ejecutable (`+x`) ni `set -euo pipefail` propio.
- **Linting**: `bash -n` archivo por archivo (`bash -n a.sh b.sh` solo revisa el primero) y `shellcheck --severity=error` (sin introducir nuevos warnings en los archivos tocados).
- **Frontera Bash ↔ Python**: Bash orquesta procesos, locks y variables de entorno. Parseo JSON/INI, validación de esquemas, generación de configs estructuradas y aritmética viven en Python. La comunicación usa `CLAVE=VALOR` o JSON, nunca líneas posicionales.
- **Librerías (`scripts/lib/*.sh`) y traps**: en código nuevo pasar argumentos explícitos en lugar de ampliar el *dynamic scoping* de `cmd_run`. Las variables leídas por `cleanup_run` desde `trap EXIT` deben ser **globales** (`_L2_*`), nunca `local` a `cmd_run` (ya no existen al dispararse `EXIT` tras un `return` o subshell). Los procesos auxiliares lanzados dentro de un lock deben cerrar el descriptor (`9>&-`).
- **`l2py` vs daemons en segundo plano**: los helpers Python síncronos corren sin shim mediante `l2py`. **Nunca** lanzar un daemon con `l2py ... &`: crea un subshell y `kill $!` deja al proceso Python huérfano. Para daemons usar `env -u LD_PRELOAD python3 ... 9>&- &` directamente (como en `scripts/lib/run_net.sh`).

---

## 3. PowerShell (`setup_windows.ps1`)

- **Alcance actual**: Windows solo soporta `l2suda-optimizado` y el modo `--asedio` (sin `l2suda-optimizado-plus`, `--wined3d`, `vkBasalt` ni dual-box).
- **Solo ASCII** en `setup_windows.ps1` y `setup_windows.cmd` (Windows PowerShell 5.1 interpreta scripts sin BOM como ANSI). `setup_windows.cmd` conserva CRLF.
- **Sin dependencias de módulos frágiles**: SHA-256 con .NET directo (no `Get-FileHash`), `System32\tar.exe` antes de `tar` en `PATH`.
- **Concurrencia y testabilidad**: temporales con GUID, `Threading.Mutex` nombrado por cliente en `-Run`, dot-source guard (`$MyInvocation.InvocationName -eq '.'`).
- **Tests diferenciales**: `TestBehaviour` (128 estados de slots en `tests/test_windows_setup.py`) **se salta** en `ci_verify.sh` Linux si no está `pwsh`; se ejecuta en el job `windows` del CI o en local con `PATH="$(scripts/dev/get_pwsh.sh):$PATH"`.
- **Compatible con Windows real**: no asumir Hz válidos (`0`/`1` en VM → `ConvertTo-DisplayMode`), no modificar `SystemRoot` en tests, no abrir ventanas modales salvo `-ErrorBox`.

---

## 4. Seguridad y Ban-Safe

- **Descargas ejecutables/binarias**: toda herramienta o archivo nuevo descargado de Internet debe fijar versión o commit y verificar SHA-256 antes de ejecutar o extraer. En Python 3.12+, extraer `tar` con `filter="data"` (PEP 706) y validar destinos con `os.path.commonpath` ante cualquier extractor propio (*tar-slip*, CWE-22).
- **Rutas en `/tmp` y estado runtime**: preferir `${XDG_RUNTIME_DIR}` (modo `0700` del usuario); en fallback `/tmp`, crear con `0700` y validar propietario y que no sea symlink. Claves privadas en `0600` y directorios de CA en `0700`.
- **Shim C (`tools/shims/l2_auth_redir.c`)**: compilar con `-shared -fPIC -O2 -Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now -Wl,--strip-all -ldl` (más `-m32` para 32-bit; sin `-O2`, `-D_FORTIFY_SOURCE=2 -Werror` falla en glibc). Comportamiento *fail-closed* para hosts MSN/Passport y ABI versionada (`L2_SHIM_ABI=2`).
- **Secretos e higiene Git**: credenciales únicamente en `.env` (ignorado). Nunca commitear `clients/`, `prefixes/`, `downloads/`, `tools/lsfg_vk/`, `data/`, ni archivos comprimidos o `.log`.
- **Ban-Safe**: nunca tocar `L2.exe`, `l2.ini`, `CliExt.dll` ni paquetes UI. Nunca automatizar login, movimiento o input de juego. Las únicas 3 excepciones declaradas viven en [`AGENTS.md`](../../AGENTS.md) §4.1, con su evidencia en [`../DECISIONS.md`](../DECISIONS.md).

---

## 5. Testing, TDD y CI

- **TDD estricto**: ciclo RED → GREEN → REFACTOR para toda corrección o funcionalidad nueva.
- **Preferir tests de comportamiento**: probar el núcleo puro en Python y el lanzador real con `tests/launcher_tree.py` (entorno aislado con `wine`, `wineserver`, `pgrep` y `gamemoderun` falsos). No añadir tests que hagan `grep` sobre código fuente (`tests/launcher_source.py` existe solo para tests heredados).
- **Tests herméticos**: sin red externa, sin GPU obligatoria y sin depender de D-Bus ni de una partida abierta del usuario.
- **Cobertura y mutación (decisión del usuario, 2026-12-25: las dos, sí o sí)**:
  - **Cobertura**: el CI ejecuta la suite una sola vez bajo `coverage` (`scripts/dev/coverage.sh`, `.coveragerc`: ramas, todo `scripts/`, también los scripts que los tests lanzan como subprocesos) y falla por debajo de `fail_under`. El suelo solo sube; nunca se baja para que pase un cambio.
  - **Mutación**: `scripts/dev/mutation.py` (cosmic-ray, en una copia temporal) sobre la lógica pura. Se ejecuta bajo demanda al tocar un módulo de `DEFAULT_MODULES`, no en el CI (cuesta minutos por módulo). Cada mutante vivo es un test que falta o un mutante equivalente: el primero se mata con un test de comportamiento; el segundo se deja y no se fuerza con tests frágiles.
  - Cobertura alta no basta: `craft.py` tenía el 100 % de líneas y sobrevivían el 32 % de sus mutantes.
- **CI unificado**: `scripts/dev/ci_verify.sh` es la única definición del job Linux (ejecutado por `.github/workflows/ci.yml` y `scripts/dev/ci_replay.sh`), con `L2_REQUIRE_FXC=1` para que un salto en tests de shaders falle el build.
- **Higiene de commits**: asuntos cortos e imperativos, sin prefijos `feat:`/`fix:` ni líneas `Co-Authored-By`.

---

## 6. Referencias clásicas de ingeniería

Lecturas base realmente reflejadas en las convenciones de este repositorio:

- **Python**: PEP 8 (estilo), PEP 20 (*The Zen of Python*), PEP 484 y PEP 544 (`Protocol`), PEP 557 (`dataclasses`), PEP 585/604 (anotaciones nativas), PEP 589 (`TypedDict`), PEP 706 (`tarfile` `filter="data"`), Gary Bernhardt (*Boundaries: Functional Core, Imperative Shell*), Alexis King (*Parse, don't validate*).
- **Shell**: *ShellCheck Wiki* (`https://www.shellcheck.net/wiki/`).
- **PowerShell**: *PowerShell Practice and Style Guide* (PoshCode).
- **C y Seguridad**: OpenSSF *Compiler Options Hardening Guide for C and C++* (`https://best.openssf.org/Compiler-Hardening-Guides/Compiler-Options-Hardening-Guide-for-C-and-C++.html`), CWE-22 (*Path Traversal* / *tar-slip*), CWE-367 (*TOCTOU*), CWE-377 (*Insecure Temporary File*).
- **Arquitectura y Code Review**: *Google Engineering Practices — Code Review Guidelines* (`https://google.github.io/eng-practices/`), Michael Nygard (*Documenting Architecture Decisions*).
