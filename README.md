# L2 Linux Core — Lineage 2 Interlude (L2 Sudamérica) en Linux

[![CI](https://github.com/tonyESP/l2SudamericaFastSetupUnix/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/tonyESP/l2SudamericaFastSetupUnix/actions/workflows/ci.yml)

Instala, mantiene y mejora el cliente de **Lineage 2 Interlude** del servidor L2 Sudamérica sobre Linux (Wine + DXVK).
Empezó como un instalador rápido; hoy también añade mejoras gráficas propias, corrige cuelgues del motor y mide el
rendimiento, siempre **desde fuera del juego**.

> Proyecto de fans, no oficial. No está afiliado a NCSoft ni a L2 Sudamérica.

## Regla de oro: ban-safe

Nunca se modifican `L2.exe`, `CliExt.dll` ni `l2.ini`. Todo se aplica por fuera: DXVK (`dxvk.conf`), `Option.ini`,
capas Vulkan (vkBasalt) y una librería de red precargada. No se automatiza el login ni el movimiento.

Dos excepciones conscientes, declaradas y reversibles: el mapa de catacumbas y necrópolis (`L2Font-e.utx` y
`zonename-e.dat` del QoL pack, con MD5 fijado; el original queda como `.official`) y el parche de `D3DDrv.dll` que
quita el aviso "AGP desactivado" (original en `.orig`). Un control de integridad del cliente las detectaría.
Además, una lectura pasiva (solo lectura, fuera de Wine) del inventario y almacén propios en el tráfico del servidor;
no toca el cliente ni envía nada ([`docs/research/GS_NET_CAPTURE.md`](docs/research/GS_NET_CAPTURE.md)).

## Qué hace

**Instalación** — `./quick_setup.sh` detecta la GPU y la distribución, descarga Wine 11.22 Staging, DXVK 3.2.1,
MangoHud y vkBasalt, extrae el cliente, crea los prefijos de Wine y los accesos directos. Steam Deck incluido.

**Gráficos** — cadena de efectos vkBasalt sobre DXVK:
`mxao` (oclusión ambiental) → `smaa` → `l2gi` (luz indirecta) → `l2bloom` (halo de fuego y farolas) → `deband` → `lut` (gradación de color) → `dls` (nitidez).
`l2gi` y `l2bloom` son shaders propios (`config/l2fx/`) que respetan el HUD y el texto. Además, se fuerza un rango de
visión y unos *quality locks* del motor que el cliente rebaja solo. Cada efecto entra en producción solo si gana un
A/B en partida y se mide su coste en GPU; lo que no se nota se descarta (god rays, nitidez solo del mundo, MXAO con
más muestras…). Historial y mediciones: [`docs/SHADER_ROADMAP.md`](docs/SHADER_ROADMAP.md).

**Estabilidad** — el lanzador impone en cada arranque los ajustes que evitan cuelgues del Unreal 2.5
(`UseAGP=False`, `GPUAnimation=False`, `PostProc=0`, ventana en vez de pantalla completa, sin pantalla negra al
alt-tab) y repara el `Option.ini` que el cliente reescribe. Dual-box: dos cuentas a la vez con núcleos de CPU
separados; comparten el relay de login del prefijo y la 2.ª ventana arranca sin audio.

**Red** — `l2_auth_proxy.py` + `l2_auth_redir.so` arreglan el login bajo Wine y ajustan cada socket del juego
(`TCP_NODELAY`, `TCP_QUICKACK`, prioridad DSCP) sin tocar la configuración del sistema.

**Actualizaciones** — `l2_ctl.sh update` descarga los parches oficiales una vez y los replica a todos los perfiles,
conservando DXVK y los archivos QoL.

**Objetos y recetas** — mientras juegas, `l2items` guarda en local el inventario y el almacén de cada personaje y
los muestra en `http://127.0.0.1:7781` (`./scripts/l2_ctl.sh items`): tus recetas, lo que tienes, lo que falta para
N intentos (o N éxitos) de cualquier receta, fabricando intermedios, y el botín por sesión, día, semana o mes. Una vez: `items setup` (permiso de captura) e
`items catalog` (nombres y recetas). Nada sale del equipo ni va a git ([spec](docs/architecture/specs/l2items.md)).

**Medición** — `perf_probe.py` dice qué limita los FPS segundo a segundo (hilo del juego, GPU, tirones);
`ab_capture.py` y `ab_cost.py` comparan variantes gráficas en partida sin enviar teclas al juego.

## Instalación (Linux)

```bash
# Ubuntu / Mint / Debian
sudo dpkg --add-architecture i386 && sudo apt update
sudo apt install -y python3 curl tar p7zip-full gamemode winetricks gcc gcc-multilib libc6-dev-i386

git clone https://github.com/tonyESP/l2SudamericaFastSetupUnix.git L2 && cd L2
./quick_setup.sh                      # asistente; --non-interactive para valores por defecto
```

- Arch: `sudo pacman -S --needed python curl p7zip gamemode winetricks lib32-vulkan-driver`
- Fedora: `sudo dnf install -y python3 curl p7zip p7zip-plugins gamemode winetricks`
- Steam Deck: `./quick_setup.sh --deck --no-vkbasalt`
- Cliente en otra ruta: `--client-path <carpeta o .rar>`

Comprobar el entorno: `./scripts/l2_ctl.sh doctor`.

## Instalación (Windows 10/11)

Doble clic en `setup_windows.cmd`. Instala DXVK 3.2.1 (con su hash verificado), el `Option.ini` y el `dxvk.conf`
de cada modo, y crea un acceso directo en el escritorio. Ese acceso directo reaplica la configuración que el cliente
cambia al jugar y abre el juego; si algo falla, lo dice en una ventana y en `%LOCALAPPDATA%\L2Sudamerica\run.log`.
Sin preguntas:

```bat
setup_windows.cmd -ClientDir "C:\L2Sudamerica" -Perfil optimizado -Width 2560 -Height 1440 -RefreshRate 144 -NonInteractive
```

- `-Perfil asedio` crea el acceso directo de PvP masivo. Como en Linux, cada modo tiene su propio `Option.ini` y su
  `dxvk.conf`: lo que ajustes en asedio no cambia el diario.
- Volver a ejecutarlo conserva tus ajustes del juego; solo reaplica pantalla y protecciones. Sin `-Width`, la
  primera instalación usa la resolución actual de la pantalla.
- El acceso directo usa una copia en `%LOCALAPPDATA%\L2Sudamerica`, así que puedes borrar la carpeta descargada.
- Se guardan copias de `Option.ini` y de cualquier `d3d9.dll` previo (por ejemplo, ReShade). `-RemoveDxvk` quita
  DXVK y devuelve el `d3d9.dll` anterior.
- Mejor fuera de `Program Files`: ahí Windows no deja escribir sin administrador.

## Uso diario

| Para | Comando |
|---|---|
| Jugar (perfil diario) | `./scripts/l2_ctl.sh run l2suda-optimizado` |
| Jugar con mapas QoL | `./scripts/l2_ctl.sh run l2suda-optimizado-plus` |
| Asedios / PvP masivo | `./scripts/l2_ctl.sh run l2suda-optimizado --asedio` |
| Sin Vulkan (GPU antigua) | `./scripts/l2_ctl.sh run l2suda-optimizado --wined3d` |
| Actualizar el cliente | `./scripts/l2_ctl.sh update` (solo comprobar: `--check`) |
| Cerrar todo | `./scripts/l2_ctl.sh stop all` |
| Comparar efectos en partida | `./scripts/l2_ctl.sh run l2suda-optimizado --ab` (↑ producción · ↓ variante · → todo apagado) |

En partida: flecha derecha activa/desactiva los efectos; `Shift_R+F12` muestra MangoHud.

## Perfiles y modos (`config/servers.json`)

| Perfil | Para qué |
|---|---|
| `l2suda-optimizado` | Diario: DXVK + cadena vkBasalt completa + rango de visión ampliado |
| `l2suda-optimizado-plus` | Igual, con mapas de Catacumbas/Necrópolis; admite *frame generation* (`--lsfg`, requiere Lossless Scaling) |

Los modos cambian cómo arranca el mismo cliente, sin copiarlo:

| Modo | Para qué |
|---|---|
| `--asedio` | Máximos FPS: sin efectos ni sombras, animación y mallas reducidas. Tiene su propio `Option.ini`: lo que ajustes en asedio no cambia el diario |
| `--wined3d` | Respaldo con WineD3D, sin Vulkan |

## Estado y límites conocidos

- En Giran lleno el juego va a 44–49 FPS, limitado por un solo hilo del motor (la GPU va al ~40 %); fuera de las
  ciudades se mantiene en el tope de 60.
- Sin foco de ventana, L2 baja a 1 FPS a propósito.
- Con MangoHud cargado (`--mangohud`), la mayoría de las salidas terminan forzadas (`rc=137`) tras guardar la
  configuración; por eso es opcional y viene apagado.
- Windows no tiene la cadena de efectos: vkBasalt solo existe en Linux y los shaders propios no se han probado con
  ReShade. Tampoco hay dual-box ni ajustes de red.
- Desde Europa el ping ronda los 230 ms: el servidor de juego está en São Paulo y la ruta cruza el Atlántico hasta
  Fortaleza. No hay relay que lo mejore (ver `docs/DECISIONS.md`, §Red).

Trabajo pendiente, con prioridades y evidencias: [`docs/PENDING_TASKS.md`](docs/PENDING_TASKS.md).

## Documentación

- Stack moderno (DXVK, NTSYNC, `sched_ext`, frame generation): [`docs/MODERN_STACK_GUIDE.md`](docs/MODERN_STACK_GUIDE.md)
- Shaders y A/B: [`docs/SHADER_ROADMAP.md`](docs/SHADER_ROADMAP.md)
- Arquitectura: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- Diagnóstico de Wine y red: [`docs/L2_SUDAMERICA_LINUX.md`](docs/L2_SUDAMERICA_LINUX.md)

## Desarrollo

```bash
python3 -m pip install -r requirements-dev.txt   # Pillow, para los tests de los modelos de imagen
python3 -m unittest discover -s tests -p "test_*.py"
```

Los cambios se hacen con TDD y la CI repite sintaxis de bash, ShellCheck, compilación del shim de red y los tests.
