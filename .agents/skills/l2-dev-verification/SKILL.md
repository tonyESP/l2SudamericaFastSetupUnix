---
name: l2-dev-verification
description: Cómo verificar un cambio en este repo antes de commitear — suite y harness del lanzador, ShellCheck, CI en contenedor limpio, TDD del instalador de Windows con pwsh en Linux, lectura de fallos del CI sin gh, prueba con el juego real sin credenciales, webs locales vistas con Firefox headless (l2items) y cómo trabajar mientras el usuario juega.
---

# Verificación de cambios en L2 Linux Core

Procedimiento que se usó en el review duro del 2026-12-23 (lotes 1–3). Orden: tests → ShellCheck → CI en contenedor → push → CI de GitHub → juego real si se tocó el lanzador.

**Barreras automáticas (2026-12-25)**:
- Hooks de git (`git config core.hooksPath scripts/dev/git-hooks`, lógica en `scripts/dev/precommit.py`): rechazan rutas prohibidas y mensajes con `feat:`/`Co-Authored-By`, y pasan `bash -n`, ShellCheck, mypy, la guarda de documentación y `l2config validate` sobre lo cambiado. Si falta una herramienta la saltan con aviso. Nunca `--no-verify` sin permiso del usuario.
- Guarda de Claude Code (`scripts/dev/claude_guard.py`, `.claude/settings.json`): deniega escrituras en `clients/`/`prefixes/` y, con `L2.exe` abierto, la edición en sitio del lanzador. Si deniega algo legítimo, corrige la guarda con su test; no la esquives.
- **`ci_replay.sh` antes de cada push, siempre**: los tests locales ven archivos que solo existen en tu disco (restos ignorados por git). El 2026-12-25 un test de rutas pasó en local y falló en el CI por un binario antiguo fuera de git.
- Bucle rápido mientras desarrollas: `scripts/dev/check.py` (chequeos estáticos + tests que nombran lo cambiado; `--list` para ver el plan). Al cerrar, la suite completa.
- Herramientas locales: ShellCheck del sistema; mypy y Pillow del CI en `.venv` (`scripts/dev/setup_venv.sh`), que el pre-commit usa solo. A mano: `.venv/bin/python -m mypy`.

## 1. Suite local

```bash
python3 -m mypy
python3 -m unittest discover -s tests -p "test_*.py"        # un par de minutos
python3 -m unittest tests.test_launcher_lifecycle -v         # uno concreto
L2_REQUIRE_FXC=1 python3 -m unittest tests.test_l2fx -v      # sin saltos silenciosos de shaders
scripts/dev/coverage.sh [--html]                             # la suite bajo cobertura, como el CI (~3,5 min)
.venv/bin/python scripts/dev/mutation.py [-j 6] [módulo…]    # mutación bajo demanda (copia temporal)
```

- **Mutación** al tocar un módulo de `mutation.DEFAULT_MODULES`: `--list` muestra qué tests usa cada módulo; `--diffs` enseña cada mutante vivo. Mata con tests los que revelen un hueco real y deja los equivalentes (`frozen=True`, cantidades que nunca son negativas…). Se puede ejecutar mientras el usuario juega: nunca toca el árbol.

- **Módulo nuevo sin registrar**: `tests/test_dependencies.py` falla con archivos sin seguimiento y `tests/test_architecture_index.py` exige indexarlo en `docs/architecture/INDEX.md`. Hay que hacer `git add -N <archivo>` antes de pasar la suite.
- **Harness del lanzador** (`tests/launcher_tree.py`). Monta un árbol desechable del proyecto con:
  - un wine falso que guarda su entorno y los slots;
  - un wineserver falso;
  - un `pgrep` falso en `tools/bin` que solo ve procesos del árbol;
  - su propio `L2_DUALBOX_DIR`.

  Nunca ve ni toca una partida real. Para probar un cambio de `l2_ctl.sh run/stop`, escribe un test aquí en vez de buscar texto en el código con grep.
- **Lanzador en segundo plano**: manda su salida a un **fichero**, nunca a una tubería (ver `start_run` en `tests/test_launcher_lifecycle.py`). Un relay compartido sobrevive al lanzador y mantiene la tubería abierta, y `communicate()` se queda colgado.
- **Procesos huérfanos tras un test colgado**: `pgrep -af /tmp/l2run_`. Mata solo esos y borra `/tmp/l2run_*`.

## 2. Shell

```bash
for f in scripts/*.sh scripts/lib/*.sh scripts/dev/*.sh quick_setup.sh; do bash -n "$f"; done   # uno a uno
shellcheck -S error  scripts/*.sh scripts/lib/*.sh quick_setup.sh      # lo que exige el CI
shellcheck -S warning <archivos tocados>                               # no añadir avisos nuevos
```

- **`bash -n` con varios archivos solo analiza el primero** (los demás son sus argumentos). Hasta 2026-12-23 el CI solo comprobaba `quick_setup.sh`.
- **ShellCheck tiene que existir**: si no está en el PATH, `shellcheck … | grep -c` da 0 igual. Comprueba `shellcheck --version` antes (sin paquete del sistema: `pip install shellcheck-py` en un venv).

- **Comparar con HEAD**: para saber si un aviso es nuevo, pasa ShellCheck a `git show HEAD:<archivo>` en un directorio temporal.
- **Dos `local x` en funciones distintas**: ShellCheck los confunde si uno es array y el otro no. Renombra la variable.

## 3. CI en contenedor limpio (docker)

```bash
scripts/dev/ci_replay.sh      # python:3.12, copia del árbol con lo no commiteado; exit 1 si falla
```

El job de Linux entero (sintaxis, ShellCheck, shim, tests) vive en `scripts/dev/ci_verify.sh`: lo ejecutan el CI y `ci_replay.sh`, así que no pueden divergir. Un paso nuevo del CI va ahí, no en `ci.yml`. Si el job cae antes del resumen de unittest, `ci_replay.sh` muestra el final del log.

Detecta lo que solo pasa en una máquina nueva: dependencias que faltan, archivos sin `git add` o rutas que solo existen aquí. Sale con más tests saltados que en local, porque no hay clientes, prefijos ni `pwsh`.

## 4. Instalador de Windows (`setup_windows.ps1`)

```bash
P=$(scripts/dev/get_pwsh.sh)                                  # PowerShell 7 sin root
PATH="$P:$PATH" python3 -m unittest tests.test_windows_setup
```

**Diseño testeable:**
- La parte principal no se ejecuta con dot-source (`$MyInvocation.InvocationName -eq '.'`).
- Los tests llaman a funciones sueltas con `ps_eval`.
- `Select-OptionSlot` se compara contra `run_modes.select_option_ini` en 128 estados.
- Todo test que lance PowerShell pasa `stdin=DEVNULL` y tiempo límite: un `Read-Host` inesperado colgaba la suite.

**Solo falla en Windows real** (job `windows` del CI, PowerShell 5.1):
- **Hz detectados = 1.** `Win32_VideoController` devuelve 0 o 1 Hz en VM y con algunos drivers. Un valor detectado se normaliza (`ConvertTo-DisplayMode`) y nunca hace fallar la instalación.
- **`%ProgramFiles%`.** `CreateProcess` lo vuelve a fijar en cada proceso, así que un test no puede cambiarlo por entorno. Por eso existe `$ProgramFilesRoots`, que se sustituye tras el dot-source.
- **`SystemRoot`.** Cambiarlo en el entorno mata Windows PowerShell (error `8009001d`). Pasa las rutas como parámetro (`Get-TarPath <dir>`).
- **Rutas 8.3.** El `TEMP` del runner usa nombres cortos (`RUNNER~1`). Los tests usan `os.path.realpath`.
- **CRLF.** El checkout en Windows usa CRLF: normaliza antes de usar regex sobre archivos del repo.
- **Texto ASCII.** `setup_windows.ps1` y `.cmd` deben ser solo ASCII, porque PowerShell 5.1 lee un script sin BOM como ANSI.
- **Ventanas modales.** Nada modal sin que se pida: `Show-ErrorBox` solo actúa con `-ErrorBox`, que pasa el acceso directo.

## 5. CI de GitHub sin `gh`

El repo es público; la API sin autenticar basta:

```bash
R=<owner>/<repo>
curl -s "https://api.github.com/repos/$R/actions/runs?per_page=3"            # estado por commit
curl -s "https://api.github.com/repos/$R/actions/runs/<run>/jobs"            # id del job fallido
curl -s "https://api.github.com/repos/$R/check-runs/<job>/annotations"       # trazas
```

- **Logs completos:** sin autenticar no se pueden descargar.
- **Trazas del instalador:** el paso de tests del instalador emite **una anotación por test fallido**, con su traza. GitHub corta cada anotación a 4 KiB, y con una sola anotación el resumen se comía las trazas.
- **Caché de DXVK:** la caché solo se guarda cuando el job termina bien. Por eso el CI descarga y verifica el archivo de DXVK cuando falta; si no, los tests de DXVK se saltarían en silencio.
- **Acciones:** van fijadas por SHA (`uses: owner/action@<40 hex>  # vN`). El test `test_ci_pins_actions_and_limits_permissions` lo exige. Para actualizar, resuelve el tag con `.../git/ref/tags/vN`.

## 6. Juego real (si se tocó el lanzador, red o modos)

El usuario permite abrir y cerrar el juego. **Nunca** se automatiza el login ni el movimiento, ni se envía input de juego o credenciales: riesgo de ban.

```bash
nohup ./scripts/l2_ctl.sh run l2suda-optimizado > <scratch>/real_run.log 2>&1 &   # PID guardado
grep -E 'Sincroniz|relay|WARN|ERROR' <scratch>/real_run.log
cat /tmp/l2_dualbox_$UID/*.pid          # slot_N = PID PERFIL SLOT PREFIJO; relay_<prefijo> = PID PUERTO
```

Comprobaciones:
- **Login:** el servidor de login debe responder a través del relay, sin credenciales. Conecta por TCP a `127.0.0.1:<puerto>` y espera el paquete `Init` de **186 bytes**.
- **Candado:** `launch.lock` debe quedar libre con el juego abierto (`flock -n`).
- **Mapa de catacumbas:** `python3 scripts/qol_overlay.py check l2suda-optimizado`.
- **Captura:** `ab_capture.X11().find_window()` + `capture(w).save(...)`. Debe verse la pantalla de login a 60 FPS.
- **Cierre:** `./scripts/l2_ctl.sh stop l2suda-optimizado` debe tardar menos de 1 s, el lanzador salir solo y no quedar relay, slot ni proceso; `launch.lock` se conserva.

## 6b. Webs locales: verlas, no solo testearlas (`l2items`)

El usuario quiere que los agentes **vean** la web además de testear la API (2026-12-25). Todo en loopback, con datos inventados y sin tocar `data/`:

```bash
scripts/dev/l2items_ui_check.py <scratch>/ui        # demo + web + Firefox headless: recorrido con aserciones y capturas PNG
# leer las PNG con la herramienta de imágenes; --keep-serving deja la demo abierta para explorar
PYTHONPATH=scripts python3 -m l2items demo --dir <scratch>/demo && PYTHONPATH=scripts python3 -m l2items serve --dir <scratch>/demo --port 7790
scripts/dev/browser_check.py http://127.0.0.1:7790/ --steps pasos.json   # go/click/type/wait/wait_ready/assert/eval/shot
```

- Esperar a `body[data-ready]` (`wait_ready`), nunca a que exista un selector: el render anterior ya lo tiene.
- Cualquier `console.error` o excepción JS hace fallar el recorrido. Si se cambia la UI, añadir el paso y su captura en `JOURNEY`.
- La API se prueba sin HTTP con `web.App(db, catalog).handle(path, query)`. Una captura propia se pasa por la misma tubería que la captura en vivo con `l2items replay <pcap> --db <scratch>/x.db`.

## 7. Trabajar mientras el usuario juega

- **Comprueba antes** con `pgrep -af 'L2.exe|l2_ctl.sh run'`. No hagas `stop` ni mates procesos que no lanzaste tú.
- **Bash lee el script mientras lo ejecuta.** Sobrescribir `l2_ctl.sh` en el mismo inode con su lanzador abierto puede hacer que, al cerrar el juego, ejecute trozos del fichero nuevo. Mientras juega, escribe un temporal y renómbralo (inode nuevo) en vez de editar en sitio.
- **Tests:** la suite es segura porque usa árboles desechables. La prueba con el juego real, solo con el juego cerrado y avisando.

## 8. Commit

- Mensajes cortos y directos.
- Sin prefijos `feat:`/`fix:` y sin líneas de coautoría.
- Autor `Floky <floky@local>`.
- Nunca commitear `clients/`, `prefixes/`, `downloads/`, `tools/lsfg_vk/`, `.env` ni archivos comprimidos.
- Después del push, vigila el CI con la API (§5).
