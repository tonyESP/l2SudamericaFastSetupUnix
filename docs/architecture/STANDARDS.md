# Estándares de Ingeniería — L2 Linux Core

Reglas aplicables a todo cambio nuevo en Python, Bash, PowerShell, seguridad y testing.
Para saber qué archivo tocar o qué contrato aplica, consulta [`INDEX.md`](INDEX.md) y [`CONTRACTS.md`](CONTRACTS.md).

---

## 0. Prevalencia tecnológica (Python-first)

El proyecto aplica la regla práctica del *Google Shell Style Guide*: cada lenguaje se usa donde aporta más fiabilidad, con **Python 3.12 (stdlib)** como opción por defecto para toda lógica nueva.

| Tecnología | Cuándo usarla | Límite explícito |
|---|---|---|
| **Python 3.12 (stdlib)** | Opción principal para datos, parsing (JSON/INI/TOML), validación, red, ficheros atómicos, generación de configs, modelos y tests. | Sin dependencias de terceros en runtime (`requirements-dev.txt` solo dev/CI). |
| **Bash** | Orquestación mínima de procesos, `export` de entorno para Wine/Vulkan y pegamento de setup del SO. | Si un script supera ~100 líneas o requiere lógica/datos no triviales, migrar esa parte a Python. |
| **C** | Exclusivamente intercepción `LD_PRELOAD` de sockets (`tools/shims/l2_auth_redir.c`). | Compilado con flags de endurecimiento y ABI versionada. |
| **PowerShell 5.1+** | Exclusivamente instalador/lanzador nativo en Windows (`setup_windows.ps1`). | Solo ASCII, sin módulos frágiles y con paridad diferencial frente a Python. |
| **ReShadeFX / HLSL** | Exclusivamente shaders de post-procesado (`config/l2fx/`). | Validados con `fxc` en CI (`L2_REQUIRE_FXC=1`). |

---

## 1. Python (Especificación, Clean Code y Clean Architecture)

### Entorno y tipado
- **Runtime**: Python `3.12` (CI). Las herramientas bajo `scripts/` usan **únicamente biblioteca estándar** en ejecución.
- **Dependencias de desarrollo**: solo para tests y análisis estático, declaradas con versión exacta (`==`) en `requirements-dev.txt` y verificadas por `tests/test_dependencies.py`.
- **Tipado estático obligatorio**: `mypy.ini` cubre `scripts/` (`check_untyped_defs`, `no_implicit_optional`, `warn_unused_ignores`, `warn_redundant_casts`) y se ejecuta en CI antes de `unittest`. Toda función pública nueva lleva anotaciones de tipo completas.

### Arquitectura: Núcleo Funcional Puro + Borde Imperativo
Este repositorio es una colección de herramientas CLI y de sistemas, no una aplicación web por capas. Clean Architecture aquí se traduce en separar:
1. **Núcleo puro y determinista**: funciones como `validate`, `resolve`, `parse`, `render` o cálculos de modelo que reciben datos/rutas por parámetro, no leen estado global oculto, no imprimen y no llaman a `sys.exit()`. Ante error, lanzan excepciones de dominio (`ValueError`, `ConfigError`, `UnknownProfile`, `UnknownMode`).
2. **Borde imperativo (CLI)**: `main(argv: List[str]) -> int` con `argparse`, captura de excepciones de dominio, salida legible (`stderr` para errores) y código de salida explícito.

### Patrones aprobados en este repositorio
- **Value Objects / Reportes inmutables**: `@dataclass(frozen=True)` para planes y especificaciones (`Overlay`), y `@dataclass` para resúmenes de operación (`Report`).
- **Dispatch declarativo (Open/Closed)**: nuevos perfiles, modos, `qol_overlay` y `option_overrides` viven en `config/servers.json` y se validan en `scripts/l2config.py`; prohibido añadir `if profile == "..."` en el motor.
- **Inyección de dependencias por parámetros**: funciones que tocan disco aceptan `root`, `servers_json` o `out_dir` para poder testearse en `tempfile.TemporaryDirectory()`.
- **Escritura atómica unificada**: usar `mkstemp` en el mismo directorio + `os.replace` y limpieza del temporal en error (`scripts/l2paths.py` para helpers de cliente/archivos o `scripts/render_template.py` para plantillas). **No** crear una nueva copia de `_write_atomic`.
- **Gestión explícita de recursos**: abrir siempre archivos con `with open(...)` (objetivo: cero `ResourceWarning`).
- **Importación dual (script o módulo)**: si un módulo de `scripts/` importa a un hermano (ej. `listen_port`, `l2config`, `l2paths`), añadir `sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))` antes del import para que funcione tanto ejecutado directamente como vía `import scripts.<mod>`.

### Patrones prohibidos (anti-bloat)
- Carpetas artificiales tipo `domain/application/infrastructure/repositories` o interfaces abstractas con una sola implementación.
- Clases wrapper sin estado cuando basta una función de módulo.
- `eval`, `exec`, `pickle` o `subprocess(..., shell=True)`.
- Duplicar lectores que ya existen (`l2config.py`, `vkbasalt_conf.py`, `render_template.py`, `l2paths.py`).

---

## 2. Bash

- **Modo estricto**: `set -euo pipefail` en todo script ejecutable.
- **Linting**: `bash -n` archivo por archivo (`bash -n a.sh b.sh` solo revisa el primero) y `shellcheck --severity=error` (sin introducir nuevos warnings en los archivos tocados).
- **Frontera Bash ↔ Python**: Bash orquesta procesos, locks y variables de entorno. Parseo JSON/INI, validación de esquemas, generación de configs estructuradas y aritmética viven en Python. La comunicación entre ambos usa `CLAVE=VALOR` o JSON, nunca líneas posicionales.
- **Librerías (`scripts/lib/*.sh`)**: en código nuevo pasar argumentos explícitos en lugar de ampliar el *dynamic scoping* de `cmd_run`. Los procesos auxiliares lanzados dentro de un lock deben cerrar el descriptor (`9>&-`).
- **Alcance de `LD_PRELOAD`**: los helpers Python corren siempre sin el shim de red (`l2py`). Evitar depender del shim en utilidades del sistema.

---

## 3. PowerShell (`setup_windows.ps1`)

- **Solo ASCII** en `setup_windows.ps1` y `setup_windows.cmd` (Windows PowerShell 5.1 interpreta scripts sin BOM como ANSI). `setup_windows.cmd` conserva CRLF.
- **Sin dependencias de módulos frágiles**: SHA-256 con .NET directo (no `Get-FileHash`), `System32\tar.exe` antes de `tar` en `PATH`.
- **Concurrencia y testabilidad**: temporales con GUID, `Threading.Mutex` nombrado por cliente en `-Run`, dot-source guard (`$MyInvocation.InvocationName -eq '.'`), y tests diferenciales contra Python en `tests/test_windows_setup.py`.
- **Compatible con Windows real**: no asumir Hz válidos (`0`/`1` en VM → `ConvertTo-DisplayMode`), no modificar `SystemRoot` en tests, no abrir ventanas modales salvo `-ErrorBox`.

---

## 4. Seguridad y Ban-Safe

- **Descargas ejecutables/binarias**: toda herramienta o archivo nuevo descargado de Internet debe fijar versión o commit y verificar SHA-256 antes de ejecutar o extraer. Proteger extracciones `tar` contra *tar-slip* (`os.path.commonpath`).
- **Rutas en `/tmp` y estado runtime**: preferir `${XDG_RUNTIME_DIR}` (modo `0700` del usuario); en fallback `/tmp`, crear con `0700` y validar propietario y que no sea symlink. Claves privadas en `0600` y directorios de CA en `0700`.
- **Shim C (`tools/shims/l2_auth_redir.c`)**: compilar con `-Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wl,-z,relro,-z,now`. Comportamiento *fail-closed* para hosts MSN/Passport y ABI versionada (`L2_SHIM_ABI`).
- **Secretos e higiene Git**: credenciales únicamente en `.env` (ignorado). Nunca commitear `clients/`, `prefixes/`, `downloads/`, `tools/lsfg_vk/`, ni archivos comprimidos o `.log`.
- **Ban-Safe**: nunca tocar `L2.exe`, `l2.ini`, `CliExt.dll` ni paquetes UI. Nunca automatizar login, movimiento o input de juego. Las únicas 2 excepciones declaradas viven en [`CONTRACTS.md`](CONTRACTS.md) y [`../DECISIONS.md`](../DECISIONS.md).

---

## 5. Testing, TDD y CI

- **TDD estricto**: ciclo RED → GREEN → REFACTOR para toda corrección o funcionalidad nueva.
- **Preferir tests de comportamiento**: probar el núcleo puro en Python y el lanzador real con `tests/launcher_tree.py` (entorno aislado con `wine`, `wineserver`, `pgrep` y `gamemoderun` falsos). No añadir tests que hagan `grep` sobre código fuente (`tests/launcher_source.py` existe solo para tests heredados).
- **Tests herméticos**: sin red externa, sin GPU obligatoria y sin depender de D-Bus ni de una partida abierta del usuario.
- **CI unificado**: `scripts/dev/ci_verify.sh` es la única definición del job Linux (ejecutado por `.github/workflows/ci.yml` y `scripts/dev/ci_replay.sh`), con `L2_REQUIRE_FXC=1` para que un salto en tests de shaders falle el build.
- **Higiene de commits**: asuntos cortos e imperativos, sin prefijos `feat:`/`fix:` ni líneas `Co-Authored-By`.

---

## 6. Referencias clásicas de ingeniería

Lecturas base detrás de los estándares y patrones de este repositorio (aplicar con criterio pragmático, nunca como ceremonia):

- **Python**: PEP 8 (estilo), PEP 20 (*The Zen of Python*), PEP 484 y PEP 544 (`Protocol`, preferir composición sobre herencia), PEP 557 (`dataclasses`), Gary Bernhardt (*Boundaries: Functional Core, Imperative Shell*), Alexis King (*Parse, don't validate*), Harry Percival & Bob Gregory (*Architecture Patterns with Python*).
- **Bash / Shell**: *Google Shell Style Guide* (`https://google.github.io/styleguide/shellguide.html`), *ShellCheck Wiki* (`https://www.shellcheck.net/wiki/`).
- **PowerShell**: *PowerShell Practice and Style Guide* (PoshCode).
- **C y Seguridad**: OpenSSF *Compiler Options Hardening Guide for C and C++* (`https://best.openssf.org/Compiler-Hardening-Guides/Compiler-Options-Hardening-Guide-for-C-and-C++.html`), CWE-22 (*Path Traversal* / *tar-slip*), CWE-367 (*TOCTOU*), CWE-377 (*Insecure Temporary File*).
- **Arquitectura y Code Review**: *Google Engineering Practices — Code Review Guidelines* (`https://google.github.io/eng-practices/`), Michael Nygard (*Documenting Architecture Decisions*).
