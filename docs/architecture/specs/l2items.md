# Spec: `l2items`, inventario, almacén y recetas del personaje

- **Estado**: `active` (fase 1 implementada; ver §7)
- **Fecha**: 2026-12-25
- **Autor / agente**: Claude Code, con las decisiones del usuario del 2026-12-25

## 1. Problema y evidencia

- El usuario quiere ver lo que lleva cada personaje (inventario y almacén, con cantidades reales) y responder sin hacer cuentas a mano: "¿qué me falta para N intentos de esta receta?", y también para recetas que aún no tiene.
- La investigación ([`../../research/GS_NET_CAPTURE.md`](../../research/GS_NET_CAPTURE.md)) demostró que el tráfico del GameServer es Interlude estándar. `ItemList` `0x1B` (36 B por entrada), `InventoryUpdate` `0x27` y `WareHouseWithdrawalList` `0x42` (40 B) se leen de forma pasiva y siguieron sincronizados durante decenas de miles de paquetes.
- Las vías descartadas (`iwo/*.dat` sin cantidades, la pantalla con `99+`, la memoria del proceso) están en [`../../DECISIONS.md`](../../DECISIONS.md) §Estadísticas.

## 2. Objetivo y no-objetivos

**Objetivo**: una subaplicación local, `scripts/l2items/`, que:
1. **Captura** de forma pasiva mientras se juega (arranca con `l2_ctl.sh run`) y guarda en `data/l2items.db` una foto por personaje del inventario y del almacén, con historial.
2. **Sirve** una web local (`http://127.0.0.1:7781`) con objetos, recetas propias y una calculadora (necesario / tengo / falta, para N intentos o N éxitos, expandiendo intermedios).
3. Ofrece lo mismo desde la terminal (`l2_ctl.sh items inv|craft`).
4. **Botín** (petición del usuario, 2026-12-25): lo que entra y sale del inventario por sesión, día, semana y mes, con ritmo por hora jugada.

**Botín, cómo se cuenta**:
- El `tracker` compara el inventario en cada escritura (cada 5 s como mucho) con la anterior y emite `Delta` por objeto. La lista del login es la línea base: lo que cambió con el juego cerrado no cuenta.
- `ledger` guarda por personaje, minuto y objeto lo obtenido y lo gastado por separado, para que comprar y gastar en el mismo minuto no se anulen. `sessions` va del `CharSelected` al último cambio de inventario; no hay cierre explícito, así que un cuelgue o un relog solo la detienen.
- Día, semana (desde el lunes) y mes se calculan en hora local. Las sesiones y los periodos del calendario leen el mismo `ledger`, así que suman lo mismo.
- **Objetos y recetas vigilados**: estrella en Objetos, «Vigilar lo que falta» en la Calculadora, pestaña Vigilados, o la CLI (`items watch add|goal`). Se guardan en `data/l2items/watch.json`. Con `--msn`, los contactos «Botin 1…N» muestran como nombre la cuenta atrás de lo que falta («8 Mineral») y lo obtenido de los vigilados; «Botín» además manda un aviso por cada subida (cómo se ve en el juego: [`MSN_BRIDGE_SPEC.md`](../../MSN_BRIDGE_SPEC.md) §6).
- **El pergamino de la receta no es ingrediente**: el catálogo público lo pone como ingrediente x1 en 448 de 871 recetas; `catalog.py` lo quita al leer, porque fabricar no lo gasta.
- **Lo fabricado (diseño con el usuario, 2026-12-26)**: no se captura el paquete de fabricar (lista blanca), pero cada intento, salga o no, gasta **a la vez y en proporción** todos los ingredientes: una ventana de cambios (la escritura de 5 s) con cada ingrediente bajando al menos k veces su cantidad son k intentos, y el producto que entra en ella, los éxitos (en unidades de `product_count`, nunca más de k). Casos cubiertos con test:
  - varios intentos en una ventana (k); gasto ajeno de un material (vender) no llega a la proporción y no cuenta, y el que sobra encima de un intento se ignora;
  - un objetivo hecho de parte de los ingredientes de otro: las recetas con más ingredientes explican la ventana primero y se descuenta lo gastado;
  - comprar el producto mientras fabricas no infla los éxitos (tope k); un producto comprado sin gastar nada no es fabricado;
  - solo cuenta lo posterior al objetivo (`since`); cambiar N lo conserva, quitarlo y ponerlo empieza de cero; archivos antiguos sin `since` cuentan desde 0, sin ventanas viejas;
  - los materiales se planifican para lo que queda: si al fabricar vuelve a faltar algo (se vendió), reaparece su línea;
  - dar el kit entero (trade, almacén) tiene la misma firma: solo cuenta si el libro de esa receta no se ha visto o la incluye;
  - volver a vigilar una receta terminada empieza de cero; la web corrige a mano («+ fallo», «+ éxito», «− intento»).
  Pendiente: leer los paquetes propios de fabricar y de trade terminado (aprobado por el usuario el 2026-12-26; [`GS_NET_CAPTURE.md`](../../research/GS_NET_CAPTURE.md) paso 3).
  Límites documentados: fabricar un intermedio y gastarlo dentro de la misma ventana de 5 s, o recibir un ingrediente justo en ella, puede ocultar un intento; con la captura caída no se ven intentos (el inventario se corrige al volver).
- **No se atribuye a cada bicho**: saber qué mob soltó qué exige paquetes del mundo, y la regla 4 los prohíbe. Lo que se mide es el neto del inventario, que en una sesión de caza es el botín menos lo gastado, más compras, ventas, intercambios y movimientos de almacén.

**No-objetivos**:
- Ningún paquete fuera de la lista blanca (§4); nada de otros jugadores, mundo, chat ni posiciones.
- Nada se envía al servidor. Sin automatización. Los avisos dentro del juego los da el puente MSN (T7), que lee la base en solo lectura ([`../../MSN_BRIDGE_SPEC.md`](../../MSN_BRIDGE_SPEC.md) §6).
- Sin IA: los cálculos son exactos y deterministas.
- Sin iconos del juego (arte de terceros): por ahora nombre, tipo y grado.

## 3. Arquitectura

Núcleo funcional puro y borde imperativo ([`../STANDARDS.md`](../STANDARDS.md) §1). Un paquete plano, un módulo por responsabilidad y sin capas artificiales:

```
dumpcap (cap_net_raw) ──pcap──▶ service.py ─▶ pcap.py ─▶ tcpflow.py ─▶ protocol.py ─▶ tracker.py ─▶ store.py ─▶ data/l2items.db
                                     │                                                                     ▲ (solo lectura)
                                     └──── hilo HTTP: web.py ─▶ views.py ─▶ craft.py + catalog.py ─────────┘
                                                      ▲
                                navegador (static/: index.html, app.js, app.css; JS sin build)
```

| Módulo | Responsabilidad | Pureza |
|---|---|---|
| `pcap.py` | Lee pcap clásico **en streaming** (fichero o tubería) → segmentos TCP IPv4 | lector puro sobre un `BinaryIO` |
| `tcpflow.py` | Reensamblado de un sentido TCP: retransmisiones, desorden acotado y huecos | puro |
| `protocol.py` | Cifrado de juego Interlude, troceo en paquetes, **lista blanca** y parseo → eventos | puro |
| `tracker.py` | Estado por conexión: personaje (`0x15`), inventario al día, almacén y libro de recetas → eventos o pérdida | puro |
| `store.py` | SQLite WAL: personajes, fotos con historial acotado, estado de la captura | E/S, ruta inyectada |
| `catalog.py` | Catálogo compacto (objetos y recetas) y su construcción desde el origen fijado | transformación pura + descarga con SHA-256 |
| `craft.py` | Calculadora: plan de N intentos/éxitos, intermedios y máximo fabricable | puro |
| `views.py` | Modelos JSON para la web y la CLI (une store, catálogo y calculadora) | puro sobre datos |
| `web.py` | Servidor HTTP local con cabeceras de seguridad; base en solo lectura, única escritura en la lista de vigilados | borde |
| `service.py` | Proceso de la sesión: `dumpcap` → tracker → store, más el hilo web | borde |
| `__main__.py` | CLI (`service`, `serve`, `inv`, `craft`, `catalog`, `status`) | borde |

**Decisiones de diseño**:
- **Python 3.12 solo con stdlib + JS sin build** (decisión del usuario): cero dependencias que auditar, mismos mypy y tests que el resto. Frontend en módulos ES con `textContent` (nunca `innerHTML` con datos).
- **Un único proceso por sesión de juego**, aunque haya dual-box: `dumpcap` captura todo el puerto 7777 y el tracker separa conexiones por 4-tupla. Exclusión con `flock`, y se para cuando sale el último cliente.
- **Arranque tardío sin descifrado falso**: el inicio de un flujo se acepta solo si el primer paquete parece un `KeyPacket` **y** el primer paquete descifrado es `CharSelectInfo` (`0x13`). Si no, el flujo se ignora (hay que reloguear).
- **Huecos**: los segmentos desordenados se esperan en un búfer acotado. Un hueco real deja el flujo `perdido`, sus fotos se marcan `stale` y la web lo avisa.
- **Persistencia ligera**: el inventario cambia a menudo (~50 `0x27`/min). Se escribe como mucho cada 5 s por personaje y tipo y solo si cambió (digest). El historial guarda una foto por cada 10 min de cambios (la última se actualiza en sitio), con 500 por personaje y tipo como máximo. Se agregan las filas por `(objeto, encantamiento, equipado)`.
- **El catálogo no va en git**: [`cuteshaun/lineage2-api`](https://github.com/cuteshaun/lineage2-api) (MIT; objetos y recetas Interlude derivados de aCis) en un commit fijo con SHA-256 → `data/l2items/catalog.json`. Elegido frente al datapack GPL porque ya viene en JSON y es más ligero de mantener. Recetas propias del servidor: `data/l2items/overrides.json` (opcional).

## 4. Seguridad y ban-safe

- **Excepción declarada** de [`AGENTS.md`](../../../AGENTS.md) §4.1 (lectura pasiva del tráfico propio). Lista blanca **cerrada** en `protocol.PARSED_OPCODES = {0x1B, 0x27, 0x42, 0x15, 0xD6}`. `0x15` `CharSelected` se lee solo por el **nombre del personaje propio**; `0xD6` `RecipeBookItemList`, que el servidor manda al abrir el libro, solo por el **tipo de libro y los ids de receta** aprendidos (decisiones del usuario, 2026-12-25). De cualquier otro paquete solo se cuenta el opcode. Lo fijan los tests, y ampliarla es decisión del usuario.
- **Nada de tráfico a disco**: `dumpcap -w -` va por una tubería y se descifra en memoria. Solo se persiste el resultado de la lista blanca. La clave de sesión nunca se escribe ni se imprime.
- **Privilegios mínimos**: `cap_net_raw` solo en `dumpcap` (grupo `wireshark`, instalado una vez con `scripts/setup_items_capture.sh`). Python y tcpdump nunca reciben capacidades. Sin permiso la captura no arranca y la web sigue sirviendo lo último guardado.
- **Web local**:
  - Escucha solo en `127.0.0.1` (rechaza otra IP al arrancar).
  - `Host` debe ser `127.0.0.1:<puerto>` o `localhost:<puerto>`, contra *DNS rebinding*.
  - `Sec-Fetch-Site` debe ser `same-origin` o `none`.
  - `GET` y `HEAD`, más **una** escritura: `POST /api/watch`, que solo cambia `data/l2items/watch.json`. Contra CSRF exige `Sec-Fetch-Site: same-origin`, `Origin` propio, la cabecera `X-L2items: 1` (una página ajena no puede mandarla sin preflight, y el preflight nunca se contesta), JSON y cuerpo de 4 KB como mucho (decisión del usuario, 2026-12-25: vigilar desde la web). Los ficheros estáticos salen de una lista fija (sin rutas del cliente, sin *path traversal*).
  - La SQLite se abre en solo lectura (`mode=ro`); la web nunca escribe en ella.
  - Cabeceras: CSP `default-src 'none'` con `script-src 'self'` y `style-src 'self'`, `nosniff`, `no-referrer`, `frame-ancestors 'none'`, COOP/CORP `same-origin`, `no-store` en la API.
- **Datos del personaje** (regla 3b): solo en `data/` (ignorado). Los tests usan objetos y nombres inventados.
- **Descarga del catálogo**: URL con commit fijo y SHA-256 verificado antes de escribir. Escritura atómica (`l2paths.atomic_write_bytes`).

## 5. Contratos

- **Lanzador** ([`../CONTRACTS.md`](../CONTRACTS.md) §9):
  - Activo por defecto; se desactiva con `--no-items` o `L2_ITEMS=0`.
  - `run_start_items` arranca el servicio **antes** de Wine, para ver el `KeyPacket`. Si ya hay uno vivo, se reutiliza.
  - Termina solo tras el último `L2.exe` (ningún cleanup lo mata); `stop all` lo para al momento.
  - Lock y PID en `${XDG_RUNTIME_DIR:-/tmp}/l2items/` (`0700`).
- **CLI**: `l2_ctl.sh items <comando>`; la lista vigente, en [`../CONTRACTS.md`](../CONTRACTS.md) §9.
- **Datos**:
  - `data/l2items.db` con `schema_version` en `meta`; migraciones solo hacia delante.
  - `data/l2items/catalog.json` con `{"source", "items", "recipes"}`.

## 6. Plan TDD

Tests primero, por módulo (objetos inventados):
- `test_l2items_protocol.py`: lista blanca exacta; nombre de `0x15`; el resto queda en opcode; ida y vuelta del cifrado.
- `test_l2items_tcpflow.py` (con `pcap.py`): retransmisión, desorden, hueco y pcap cortado en streaming.
- `test_l2items_tracker.py`: personaje → inventario → actualizaciones → almacén; dual-box; relog; arranque tardío ignorado; hueco → `stale`.
- `test_l2items_store.py`: digest sin cambios, fusión de 10 min, retención, solo lectura.
- `test_l2items_craft.py`: N intentos, N éxitos, intermedios con reserva compartida, ciclos, máximo fabricable.
- `test_l2items_catalog.py`: transformación, SHA-256 erróneo rechazado, overrides.
- `test_l2items_web.py`: `Host` ajeno → 403, `Sec-Fetch-Site: cross-site` → 403, métodos no admitidos → 405, *traversal* → 404, cabeceras CSP, API con base temporal.
- `test_l2items_service.py`: pcap de prueba por tubería → filas en la base; sin `dumpcap` → solo web.
- Probes de investigación: siguen pasando sus tests, ahora sobre el núcleo del paquete.
- Lanzador (`launcher_tree.py`): `--no-items` y `L2_ITEMS=0` no arrancan nada; por defecto arranca antes de Wine.

## 7. Criterio de cierre y verificación

- `scripts/dev/check.py`, la suite completa, `python3 -m mypy`, `bash -n` + ShellCheck de lo tocado y `scripts/dev/ci_replay.sh`.
- Prueba real (la hace el usuario, que es quien entra al juego): `setup_items_capture.sh`, lanzar, entrar al mundo, abrir el almacén y comprobar en la web las cantidades frente a las del juego.
- Mismo commit: `INDEX.md` (§2.x y enrutado), `CONTRACTS.md` §9, `DECISIONS.md`, `PENDING_TASKS.md` (Hechas) y `GS_NET_CAPTURE.md` (propuesta → implementada).

## 8. Decisiones abiertas del usuario

- Ninguna. Los avisos por el MSN se decidieron el 2026-12-25 ([`../../MSN_BRIDGE_SPEC.md`](../../MSN_BRIDGE_SPEC.md) §6).
