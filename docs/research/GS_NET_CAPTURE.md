# Investigación: captura pasiva del tráfico del GameServer

> **En `main` desde el 2026-12-25 por decisión del usuario**, como tercera excepción declarada del invariante ban-safe de [`AGENTS.md`](../../AGENTS.md) §4.1 (y de [`L2_TELEMETRY_STATS_SPEC.md`](../L2_TELEMETRY_STATS_SPEC.md) §1). Las reglas de abajo son las de esa excepción y siguen vigentes; la evidencia resumida está en [`DECISIONS.md`](../DECISIONS.md) §Estadísticas.

## Por qué

Objetivo del usuario (2026-12-25): una lista de los objetos de cada personaje, **con cantidades** y también del **almacén**, para ver qué falta y dónde conseguirlo. Vías descartadas:
- `iwo/*.dat`: solo los IDs del inventario (`DECISIONS.md` §Estadísticas e inventario).
- Pantalla: el icono muestra `99+` a partir de 100 y el tooltip pide pasar el ratón por cada objeto.
- Memoria del proceso: es justo lo que vigila el anticheat, y "hacerlo seguro" pasaría por esquivarlo. No se hace.

## Reglas de la investigación

1. **Pasiva y de solo lectura**: `tcpdump` copia lo que ya llega a la tarjeta de red. No se toca `L2.exe`, no se modifica, inyecta ni reenvía ningún paquete y no se abre ninguna conexión al servidor.
2. **Nunca desmontar `CliExt.dll`** ni ninguna protección del servidor. Si el tráfico no es el estándar de Interlude, la investigación termina.
3. **Las capturas son datos sensibles** (clave de sesión, nombres, susurros de terceros): solo en `data/research/` (`data/` y `*.pcap` están en `.gitignore`), nunca en git, borradas al terminar cada paso.
3b. **Nada del personaje en git (decisión del usuario, 2026-12-25)**: ni nombre, ni cantidades, ni IDs u orden de su inventario o almacén, ni encantamientos, ni lo que le falta para una receta, tampoco en documentos, tests, mensajes de commit ni ejemplos. En el repo solo va el formato del protocolo (opcodes, tamaños, offsets); los resultados de un personaje viven en `data/` (ignorado). Los tests usan objetos inventados.
4. **Solo lo propio, nunca ventaja (decisión del usuario, 2026-12-25)**: nunca se interpretan paquetes de otros jugadores, del mundo (posiciones, mobs, HP, equipo ajeno) ni del chat; solo inventario y almacén propios y las actualizaciones del inventario propio (`0x27`, añadidas por decisión del usuario el 2026-12-25 al ver que la foto del login se quedaba vieja) el nombre del personaje propio elegido (`0x15`, decisión del usuario del 2026-12-25, para separar personajes) y el libro de recetas propio al abrirlo (`0xD6` `RecipeBookItemList`, decisión del usuario del 2026-12-25: tipo de libro e ids de receta, para saber cuáles tiene aprendidas). Nunca se envía, modifica ni reenvía nada. Mismo criterio que rechazar la cámara libre y ver a través de paredes: nada que el juego no enseñe ya. Lo comprueban `tests/test_l2items_protocol.py` y `tests/test_gs_inventory_probe.py` (lista blanca de opcodes y sin red); ampliarla exige una decisión explícita del usuario, nunca la de un agente.
5. **Paso a paso**: cada paso tiene una pregunta y un criterio de parada; el siguiente no empieza sin el resultado del anterior.

## Paso 1: ¿el handshake es el estándar?

**Pregunta**: el primer paquete del cliente ¿es un `ProtocolVersion` en claro (opcode `0x00` + protocolo int32, Interlude = 746) y el primero del servidor un `KeyPacket` en claro (opcode `0x00` + flag + clave de 8 bytes)? Si `CliExt.dll` cifra por su cuenta, ambos parecen ruido.

**Captura** (con el juego en la pantalla de login, **antes** de entrar al servidor; `-Z` deja el fichero a nombre del usuario):
```bash
mkdir -p data/research
sudo tcpdump -i any -U -Z "$USER" -c 200 -w data/research/gs_start.pcap 'tcp port 7777'
# en el juego: login → elegir servidor → pantalla de personajes; tcpdump termina solo (200 paquetes) o con Ctrl+C
scripts/research/gs_handshake_probe.py data/research/gs_start.pcap
rm data/research/gs_start.pcap
```

**Qué mira el analizador** (`scripts/research/gs_handshake_probe.py`, `tests/test_gs_handshake_probe.py`): solo la cabecera del primer paquete de cada sentido de la primera conexión al puerto 7777. No descifra nada y nunca imprime la clave. Salida: `estándar` (rc 0), `no estándar` (rc 1) o `sin tráfico`.

**Criterio**:
- `no estándar` → fin de la investigación; se vuelve a `iwo` + pantalla en `main`.
- `estándar` → paso 2.

## Paso 2: ¿se descifra con el algoritmo estándar? ¿se lee el inventario?

Aprobado por el usuario el 2026-12-25 con un límite: **solo inventario y almacén propios**.

**Analizador** (`scripts/research/gs_inventory_probe.py`, `tests/test_gs_inventory_probe.py`): descifra el lado servidor con el cifrado de juego público de Interlude (clave de 8 bytes del `KeyPacket` + mitad fija conocida; el estado avanza con cada paquete). Solo interpreta `ItemList` (`0x1B`), `InventoryUpdate` (`0x27`) y `WareHouseWithdrawalList` (`0x42`, solo el almacén privado, `whType` 1; el del clan se ignora). Del resto guarda únicamente el opcode, para validar. El tamaño de entrada de cada objeto se deduce de la longitud del paquete (el servidor puede añadir campos). Cifrado validado si el primer paquete descifrado es la lista de personajes (`0x13`).

**Captura**: tiene que empezar **antes** de la conexión, así que el juego tiene que estar cerrado al arrancarla. Sin `-c`: se corta con Ctrl+C tras entrar al mundo y, si se puede, abrir el almacén.
```bash
sudo tcpdump -i any -U -Z "$USER" -w data/research/gs_session.pcap 'tcp port 7777'
scripts/research/gs_inventory_probe.py data/research/gs_session.pcap; rm -f data/research/gs_session.pcap
```
Salida: rc 0 descifrado, 1 no descifrado, 2 captura ilegible, 3 descifrado pero con un hueco (paquetes perdidos: lo posterior falta y las cantidades pueden ser viejas). Un último registro cortado (captura aún en marcha) cuenta como fin de la captura.

**Criterio**: primeros opcodes con sentido y el inventario coincide con lo que se ve en el juego → la vía funciona (paso 3: nombres, cantidades de verdad, almacén). Ruido → `CliExt.dll` cifra por encima: fin.

## Paso 3: paquetes propios de fabricar y de trade terminado (pendiente)

**Decisión del usuario (2026-12-26)**: ampliar la lista blanca con el resultado de fabricar propio y el trade terminado propio, para contar intentos y éxitos sin deducirlos del inventario (la firma de ingredientes confunde dar un kit entero por trade con un intento). Lo que ofrece el otro jugador sigue fuera. Se esperan `RecipeItemMakeInfo` (¿`0xD7`?: receta, libro, MP, éxito) y `TradeDone` (¿`0x22`?: completado o cancelado), pero el servidor no es un L2J estándar: **se verifican antes de ampliar nada**.

**Procedimiento** (captura solo del servidor, sin sudo con el grupo `wireshark`; nada del contenido sale del analizador):

```bash
dumpcap -i any -f "tcp src port 7777" -q -w data/research/gs_craft.pcap   # antes de entrar con el personaje
# en el juego, diciendo la hora de cada cosa: fabricar 2-3 veces (mejor con algún fallo), abrir la ventana de una
# receta sin fabricar, un trade pequeño completado y otro cancelado; luego Ctrl+C
scripts/research/gs_inventory_probe.py --timeline data/research/gs_craft.pcap > data/research/craft_timeline.txt
rm data/research/gs_craft.pcap
```

`--timeline` imprime hora, opcode y tamaño de cada paquete, nunca su contenido. **Criterio**: un opcode que aparece una vez por intento (y no al solo abrir la receta, o con un campo que lo distinga) y otro al cerrar el trade, con tamaño fijo. Solo entonces se amplía `PARSED_OPCODES` con test, y se actualizan la regla 4 y [`AGENTS.md`](../../AGENTS.md) §4.1.

## Resultados

Solo formato del protocolo (regla 3b); ningún dato del personaje.

- **2026-12-25, paso 1: `estándar`.** Captura de la pantalla de login a la de personajes (borrada nada más analizarla). Cliente: `ProtocolVersion` en claro, protocolo **746** (Interlude), 267 bytes (7 de cabecera más 260 que el analizador no mira). Servidor: `KeyPacket` en claro de **28 bytes**, 8 más que el mínimo de Interlude: campos extra del emulador o de `CliExt.dll`, sin identificar.
- **2026-12-25, paso 2: cifrado estándar, sin capa de `CliExt.dll`.** Captura desde el juego cerrado hasta dentro del mundo: primeros paquetes con sentido (`0x13` lista de personajes, `0x15` personaje elegido, `0x04` `UserInfo`). `ItemList` en entradas de **36 bytes**, el formato de Interlude; el orden de los objetos coincide con el de `iwo/*.dat`, que se escribe por otra vía. Cantidades reales, sin el tope `99+`.
- **2026-12-25, paso 2, almacén.** La misma captura, con el almacén abierto, siguió sin desincronizarse durante una sesión larga (decenas de miles de paquetes, cientos de `InventoryUpdate` `0x27`). `WareHouseWithdrawalList` (`0x42`) en entradas de **40 bytes**: el layout de Interlude más dos int32 finales (aumento), encantamiento en el offset 22; los no apilables repiten ID. El int32 de la cabecera es la Adena que lleva el personaje, no la del almacén.

## Utilidad: implementada como `l2items` (2026-12-25)

La propuesta de esta sección se convirtió en [`architecture/specs/l2items.md`](../architecture/specs/l2items.md), con las decisiones del usuario: `dumpcap` + grupo `wireshark`, `0x15` solo por el nombre, Python stdlib + JS sin build y catálogo público fijado. Los probes de esta investigación son ahora una CLI fina sobre `scripts/l2items/protocol.py`, el mismo código que la captura en vivo.
