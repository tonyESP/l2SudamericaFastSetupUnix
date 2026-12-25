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
4. **Solo lo propio, nunca ventaja (decisión del usuario, 2026-12-25)**: nunca se interpretan paquetes de otros jugadores, del mundo (posiciones, mobs, HP, equipo ajeno) ni del chat; solo inventario y almacén propios y las actualizaciones del inventario propio (`0x27`, añadidas por decisión del usuario el 2026-12-25 al ver que la foto del login se quedaba vieja). Nunca se envía, modifica ni reenvía nada. Mismo criterio que rechazar la cámara libre y ver a través de paredes: nada que el juego no enseñe ya. Lo comprueba `tests/test_gs_inventory_probe.py` (lista blanca de opcodes y sin red); ampliarla exige una decisión explícita del usuario, nunca la de un agente.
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

## Resultados

Solo formato del protocolo (regla 3b); ningún dato del personaje.

- **2026-12-25, paso 1: `estándar`.** Captura de la pantalla de login a la de personajes (borrada nada más analizarla). Cliente: `ProtocolVersion` en claro, protocolo **746** (Interlude), 267 bytes (7 de cabecera más 260 que el analizador no mira). Servidor: `KeyPacket` en claro de **28 bytes**, 8 más que el mínimo de Interlude: campos extra del emulador o de `CliExt.dll`, sin identificar.
- **2026-12-25, paso 2: cifrado estándar, sin capa de `CliExt.dll`.** Captura desde el juego cerrado hasta dentro del mundo: primeros paquetes con sentido (`0x13` lista de personajes, `0x15` personaje elegido, `0x04` `UserInfo`). `ItemList` en entradas de **36 bytes**, el formato de Interlude; el orden de los objetos coincide con el de `iwo/*.dat`, que se escribe por otra vía. Cantidades reales, sin el tope `99+`.
- **2026-12-25, paso 2, almacén.** La misma captura, con el almacén abierto, siguió sin desincronizarse durante una sesión larga (decenas de miles de paquetes, cientos de `InventoryUpdate` `0x27`). `WareHouseWithdrawalList` (`0x42`) en entradas de **40 bytes**: el layout de Interlude más dos int32 finales (aumento), encantamiento en el offset 22; los no apilables repiten ID. El int32 de la cabecera es la Adena que lleva el personaje, no la del almacén.

## Propuesta: utilidad propia, autónoma y sin IA (2026-12-25, pendiente de hablar)

Caso de uso que la motiva: "¿cuánto me falta para N unidades de un objeto?", resuelto a mano el 2026-12-25 cruzando la receta con el inventario y el almacén. El usuario lo quiere automático, transparente y **sin IA**: una utilidad exacta.

1. **Captura**: opt-in `l2_ctl.sh run <id> --inventory`. El lanzador arranca la captura antes de Wine y la para al salir. **Nada de tráfico a disco**: `dumpcap` → tubería → proceso que descifra en memoria, se queda solo con la lista blanca de la regla 4 y descarta el resto.
2. **Permisos**: `dumpcap` con `cap_net_raw` en el grupo `wireshark` (una sola instalación con `sudo`). Nunca capacidades a Python ni a `tcpdump`.
3. **Almacenamiento**: `data/l2_stats.db`, foto del inventario por personaje al salir y del almacén al abrirlo, con historial para ver la diferencia entre sesiones.
4. **Catálogo**: nombres y árbol de recetas desde un datapack público de Interlude (XML de código abierto, licencia clara) a JSON. Mejor que copiar webs.
5. **Utilidad**: `l2_ctl.sh inv [personaje]` y `l2_ctl.sh craft "<objeto>" -n N` (falta en material base, gastando primero los intermedios propios). Después, informe HTML (spec de T6 §4.5) y avisos por el MSN (T7).

**Decisiones del usuario pendientes**:
- ¿`dumpcap` con el grupo `wireshark`?
- ¿Ampliar la lista blanca con el paquete "personaje elegido" (propio), para separar personajes?
- ~~¿Entra en `main`?~~ Sí (2026-12-25): tercera excepción de `AGENTS.md` §4.1.

El catálogo y la calculadora no dependen de la captura: se pueden empezar antes.
