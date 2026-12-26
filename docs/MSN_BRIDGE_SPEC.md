# Especificación Técnica: L2 Native MSNP8 Bridge (100% Ban-Safe)

Diseño arquitectónico para reutilizar la ventana nativa de **MSN Messenger** integrada en el cliente de **Lineage 2 Interlude (C6)** y conectarla externamente —sin tocar un solo archivo del cliente— con:

- **Contacto #4 — `Sistema Linux`**: telemetría en vivo (GPU/CPU/VRAM/temps/RTT/`sched_ext`) y utilidades del host.
- **Contacto #1 — `IA / L2 Wiki`**: asistente especializado en drops, spoil, recipes y crafting de Interlude C6 (Gemini / Ollama / OpenAI-compatible).
- **Contacto #2 — `Discord` / `Telegram` (Bots oficiales)**: lectura y escritura bidireccional en canales/chats desde `L2ChatWnd` con alertas y sonidos nativos.

> [!CAUTION]
> **Hotfix de privacidad (2026-12-21) — Invariante de Privacidad OBLIGATORIO.**
> `nwindow.dll` copia **cada** mensaje de `ChatWnd` (enviado o recibido) al GameServer `:7777` vía `Opcode 0xCE` (`RequestSendMsnChatLog`). Por eso el plano Switchboard del puente está **cerrado**: `CAL` → `217` (ningún contacto entra al chat), `ANS` → `911`, nunca se emite `RNG`, y cualquier `MSG` entrante se descarta sin pasarlo a plugins ni loguear su contenido. Los contactos `Sistema Linux` / `IA / L2 Wiki` siguen visibles en `MsnTree` pero **ya no responden por chat**; su salida va por canales CERO-`0xCE`: `presence_label()` → renombrado silencioso `NLN` en `MsnTree` (≤28 chars ASCII, cada 5 s) y `poll_toasts()` → toast `AlarmWnd` (`MSG Hotmail` `text/x-msmsgsemailnotification`, solo `From-Addr`, ≤64 chars, ≥4 s entre toasts). Verificado estáticamente (2026-12-21): desde el código MSN de `nwindow.dll` solo hay 2 llamadas de red al GameServer: `RequestSendMsnChatLog` (vtable `+0x480`, 4 llamadas en `ChatWnd`) y `RequestSendL2FriendSay` (`+0x47c`, `0x100b1b84`, susurro manual a amigos L2); `+0xe0` es `RefreshWSAAsyncSelect` (local). El texto que el usuario teclee en `ChatWnd` sigue siendo enviado por el propio cliente: **no escribir nada privado ahí**. Las menciones a chat bidireccional en este documento quedan supersedidas.

---

## 1. Invariante Ban-Safe (NO negociable)

- **PROHIBIDO** modificar `L2UI_CH3.utx`, `nwindow.dll`, `engine.dll`, `L2.exe`, `l2.ini` ni `CliExt.dll`.
- Por lo tanto, el **logo/marco visual de MSN** (`L2UI_CH3.Msn.msnlogo`) permanece intacto.
- Lo que **sí** controlamos al 100% desde fuera por red son todos los **grupos (`LSG`), contactos (`LST`), estados (`NLN`/`AWY`/`BSY`/`FLN`)** y los toasts `AlarmWnd` dentro de la ventana nativa. Los mensajes de chat (`MSG` en Switchboard) están vetados por el Invariante de Privacidad.
- Toda redirección se activa **únicamente** en modo opt-in con **`--msn`** (o `L2_MSN_BRIDGE=1`). Con el flag apagado, el puerto `1863` no se toca.

---

## 2. Hallazgos verificados en `clients/l2suda-optimizado/system/nwindow.dll`

Inspección en solo lectura realizada sobre `nwindow.dll` y `engine.dll`:

- **Cliente nativo embebido**: `nwindow.dll` incluye una implementación C++ propia de **MSNP8** (`.\MSN\MsnFriend.cpp`, `.\MSN\MsnTree.cpp`, `.\MSN\Process.cpp`, `.\MSN\TreeCtrl.cpp`) que se identifica como MSN Messenger **`6.2.0.205`** (`ncsoft`).
- **Servidor Dispatch**: `messenger.hotmail.com:1863` (TCP texto plano).
- **Comandos MSNP8 presentes en binario**:
  `VER`, `CVR`, `USR`, `XFR`, `SYN`, `LSG`, `LST`, `CHG`, `REA`, `ADG`, `RMG`, `REG`, `ADD`, `REM`, `CHL`, `QRY`, `CAL`, `ANS`, `JOI`, `BYE`, `MSG`.
- **Autenticación Passport verificada en binario**:
  `TWN`, `https://nexus.passport.com/rdr/pprdr.asp`, `DALogin=`, `https://`.
- **Cabeceras MIME y eventos de chat verificados**:
  - `MIME-Version: 1.0`
  - `Content-Type: text/plain; charset=UTF-8`
  - `X-MMS-IM-Format: FN=%s; EF=%s; CO=%d; CS=0; PF=22`
  - `text/x-msmsgscontrol` (`TypingUser: `)
  - `text/x-msmsgsinvite` (`Invitation-Cookie`, `CANCEL`, `REJECT`)
  - `text/x-msmsgsemailnotification`
  - `text/x-msmsgsprofile`
- **Sonidos y alertas nativas de la UI**:
  - `MessengerSound.online`, `MessengerSound.type`, `MessengerSound.newemail`
  - `HideAll`, `DontDisturb`, `SoundAlarm`, `NewEMailAlarm`, `MessageAlarm`, `LoginAlarm`
- **Nota crítica sobre `engine.dll` (actualizada tras desensamblado — ver [`docs/MSN_BRIDGE_DEEP_RESEARCH.md`](MSN_BRIDGE_DEEP_RESEARCH.md))**:
  - `nwindow.dll!0x10148660` invoca `?RequestSendMsnChatLog@UNetworkHandler@@UAEXPAG0H@Z` (`engine.dll!0x10409ef0`) **de forma incondicional en cada mensaje de chat `ChatWnd` enviado y recibido**, transmitiendo C->S **Opcode `0xCE`** (`[UTF-16LE msg, UTF-16LE peerEmail, int32 type]`) al GameServer (`:7777`).
  - **Regla OpSec**: nunca escribir contraseñas, tokens ni flujos masivos en `ChatWnd`. Para telemetría y alertas frecuentes usar canales **`CERO-0xCE`**: `MsnTree` (`NLN`/`FLN`/`REG`), `AlarmWnd` (`text/x-msmsgsemailnotification` con `From-Addr:` y **sin** `Inbox-Unread:`), `CHG`/`ADD`/`REM`/`BL` y overlays X11 externos.

---

## 3. Arquitectura Propuesta (SOLID / Open-Closed)

### A. Shim de sockets (`tools/shims/l2_auth_redir.c`)
- Extensión opt-in gobernada por `L2_MSN_BRIDGE=1` (por defecto `0`).
- Cuando está activo:
  - Redirige conexiones TCP salientes al puerto **`1863`** → `127.0.0.1:${L2_MSN_PORT:-18630}` (reutilizando el mismo patrón seguro que `2106 -> L2_AUTH_PROXY_PORT`).
  - **Fallback Passport condicional (solo si la prueba en vivo de Fase 1 lo exige)**: si `nwindow.dll` rechaza el atajo `USR <trid> OK` y fuerza la llamada HTTPS a `nexus.passport.com:443`, redirigir exclusivamente `nexus.passport.com:443` → `127.0.0.1:${L2_MSN_PASSPORT_PORT:-18643}` con una CA local confiada únicamente dentro del `WINEPREFIX` aislado.
- Con `L2_MSN_BRIDGE=0` (por defecto), el shim no intercepta ni modifica tráfico en `1863` ni `443`.
- **Resolución fail-closed** (tras el review): `messenger.hotmail.com` y `nexus.passport.com` **solo** resuelven a los sumideros IPv4 `198.18.0.1`/`198.18.0.2` vía `getaddrinfo`, `gethostbyname(_r)` y `gethostbyname2(_r)`. Cualquier consulta no-IPv4 de esos hosts devuelve `EAI_NONAME`/`HOST_NOT_FOUND`, porque el hook de `connect()` solo reescribe esas IPv4. Antes de este arreglo, `gethostbyname2(AF_INET)` devolvía la IP real de Microsoft y podía filtrar el login Passport.
- **Marcador ABI** `L2_SHIM_ABI=2` embebido en `.rodata`, que sobrevive a `--strip-all`. `l2_ctl.sh run --msn` aborta si algún `.so` no lo contiene (shim anterior a los hooks MSN) y pide recompilar con `./quick_setup.sh --non-interactive`.

### B. Daemon local en Python stdlib (`scripts/l2_msn_bridge.py`)
- Sin dependencias externas (`asyncio` / `selectors` + `urllib.request`, consistente con `scripts/l2_auth_proxy.py`).
- Implementa los tres planos de **MSNP8**:
  1. **Dispatch Server** (`VER` → `CVR` → `USR TWN I` / `XFR <trid> NS 127.0.0.1:<port> 0 ...`).
  2. **Notification Server** (`VER`, `CVR`, `USR`, `SYN`, `LSG`, `LST`, `CHG`, `XFR <trid> SB 127.0.0.1:<port> CKI <cookie>`, `RNG` para mensajes entrantes proactivos, `CHL`/`QRY`, `OUT`).
  3. **Switchboard Server** (`USR`/`ANS`, `CAL`, `JOI`, `MSG` UTF-8, `BYE`).
- Interfaz de plugins desacoplada (`MsnContactPlugin`: `handle_message(sender, text) -> str | None`, `poll_outgoing()` para notificaciones entrantes).

### C. Integración CLI (`scripts/l2_ctl.sh`)
- Nuevo flag **`--msn`** (o `L2_MSN_BRIDGE=1`) en `cmd_run`.
- Arranca `scripts/l2_msn_bridge.py` en segundo plano junto a `l2_auth_proxy.py`, registra su PID en `cleanup_run` para apagado limpio al cerrar L2 y exporta `L2_MSN_BRIDGE=1` y `L2_MSN_PORT=<puerto_libre>`.
- **Dual-box**: `--msn` se ignora (con `log_warn`) si ya hay otra instancia L2 activa. El wineserver compartido es quien ejecuta `connect()` y conserva el entorno de la primera instancia, así que un segundo puente nunca se usaría y el cierre de la primera instancia mataría el puente del que dependería la segunda.
- La CA local se importa (con `wineserver -w` previo y verificación `reg query` más un reintento) siempre que su SHA-1 no esté en `system.reg`, también en prefijos recién creados. Si falla la generación de la CA, se aborta con un mensaje claro.
- `l2_ctl.sh stop [perfil]` también termina los `l2_msn_bridge.py` de este proyecto (filtrados por perfil vía `msn_bridge_<id>.log`).
- Umbrales de alertas de "Sistema Linux": `L2_MSN_GPU_HOT_C` (85) y `L2_MSN_RTT_LAG_MS` (300), en env o `.env`.
- **Fallo visto (2026-12-25), sin causa aún**: en el primer `--msn` del prefijo `l2suda-optimizado` la CA se generó, se importó y el `reg query` del lanzador no avisó, pero minutos después no estaba ni en el wineserver vivo ni en `system.reg`: el Messenger se quedó tras `USR 3 TWN S` sin abrir Passport. `wine reg import` a mano con el juego abierto lo arregló al instante.
- **Riesgo aceptado (nit del review)**: el certificado Passport es una CA raíz (`CA:TRUE`) confiada solo dentro del prefijo aislado, con la clave en `l2_msn_ca/` (`0700`/`0600`). Migrar a un certificado hoja `CA:FALSE` requiere verificar en vivo que wininet de Wine lo acepta. Queda pendiente para no romper el inicio de sesión validado.

---

## 4. Plan de Implementación por Fases

> **Histórico.** Chat, Ollama/OpenAI y Discord/Telegram bidireccional quedaron descartados: manda §6.

### Fase 1 — PoC MSNP8 en vivo + Contacto #4 (`Sistema Linux`)
1. Añadir redirección opt-in del puerto `1863` en `tools/shims/l2_auth_redir.c` y recompilar 32/64-bit.
2. Implementar `scripts/l2_msn_bridge.py` con Dispatch + Notification + Switchboard + plugin `Sistema Linux` (`sistema@l2.local`):
   - Comandos: `status`, `temp`, `gpu`, `cpu`, `ping`, `scx`, `help`.
3. Añadir flag `--msn` en `scripts/l2_ctl.sh`.
4. **Validación crítica en vivo**: abrir la ventana MSN dentro de `L2.exe` (`./scripts/l2_ctl.sh run l2suda-optimizado-plus --lsfg --msn`) y confirmar si `nwindow.dll` acepta:
   - Opción rápida: `USR <trid> OK <account> <friendly> 1 0` directo, **o**
   - Opción completa: handshake HTTPS `TWN` contra `nexus.passport.com/rdr/pprdr.asp` (`DALogin=`) con endpoint HTTPS local + CA en `WINEPREFIX`.
5. Verificar chat bidireccional real, caracteres UTF-8/acentos y `MessengerSound.type`.

### Fase 2 — Plugins Modulares (Contactos #1 y #2)
- **Plugin #1 — `IA / L2 Wiki` (`wiki@l2.local`)**:
  - Backend configurable exclusivamente vía `.env` (`L2_MSN_AI_PROVIDER=gemini|ollama|openai`, `GEMINI_API_KEY` / `OPENAI_API_KEY` / `OLLAMA_URL`, modelo).
  - System prompt especializado en **Lineage 2 Interlude C6** (drops, spoil, recipes, cantidades de materiales, quests, subclases).
- **Plugin #2 — `Discord` (Bot oficial) y/o `Telegram` (Bot oficial)**:
  - **Solo Bot Token oficial** en `.env` (`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_IDS`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_IDS`).
  - **Prohibidos los self-bots** de cuentas personales de Discord (violan ToS y conllevan riesgo de baneo).
  - Cada canal/chat configurado se proyecta como un contacto bajo el grupo `Discord` / `Telegram` (`LSG`/`LST`).
  - Mensajes entrantes disparan `RNG` → `L2ChatWnd` con notificación y sonido nativo; respuestas del usuario se reenvían al canal/chat original.

---

## 5. Plan TDD y Verificación (`tests/test_msn_bridge.py`)

- Handshake MSNP8 completo (`VER` → `CVR` → `USR` → `XFR NS` → `SYN` → `LSG`/`LST` → `CHG`).
- Sesión Switchboard (`XFR SB` → `CAL` → `JOI` → `MSG` UTF-8 con longitud exacta en bytes → `BYE`).
- Plugin `Sistema Linux` (`help`, `status`, `temp`, `ping`, `scx`) con stubs sin depender del hardware.
- Gating de `l2_auth_redir.c` (con `L2_MSN_BRIDGE=0`, el puerto `1863` no se redirige).
- Higiene de secretos (`.env` nunca versionado; tokens leídos solo de variables de entorno).
- Validación de `bash -n`, `shellcheck --severity=error` (CI) y suite completa `python3 -m unittest discover -s tests -p "test_*.py" -v`.

---

## 6. Decisiones del usuario (2026-12-25)

1. **Solo notificaciones**: el puente sirve avisos que genera nuestro backend por `MsnTree`/`AlarmWnd` (sin `0xCE`). No hay chat con contactos ni reenvío de mensajes de Discord/Telegram a `ChatWnd`: lo que pasa por `ChatWnd` llega al GameServer, también lo de terceros. El Plugin #2 bidireccional y el chat del Plugin #1 quedan descartados.
2. **Backend de IA**: Gemini API (clave en `.env`). Sin IA local: competiría con el juego por la GPU. Lo que diga debe salir de datos (catálogo de objetos/NPC de T6), no de la memoria del modelo, que se inventa drops de un servidor x10.
3. **Primer aviso de T7 (petición del usuario, 2026-12-25)**: contacto «Botín» (`LootAlertPlugin`, `botin@l2.local`). Manda un toast cuando cae un objeto vigilado (`l2_ctl.sh items watch add`), a partir de los cambios del inventario propio que guarda `l2items`. Contrato en [`architecture/CONTRACTS.md`](architecture/CONTRACTS.md) §9.
   - **En vivo (2026-12-25)**: los toasts `AlarmWnd` llegan al cliente (log del puente) pero **no se dibujan**, ni con `EmailEnabled: 0` ni con `1` (`L2_MSN_EMAIL_ENABLED=1`, solo diagnóstico). Los nombres de contacto sí se ven y se renombran en vivo.
   - Por eso, **cuenta atrás en contactos** (idea del usuario): «Botin 1…N» (`LootSlotPlugin`, `botin<N>@l2.local`, `L2_MSN_LOOT_SLOTS`, por defecto 8, máx. 20). Por receta vigilada del personaje que juega: el producto, el marcador de lo fabricado («1 creado, 2/4 gastados», fallos incluidos; «[X] …» al terminar) y una línea «[ ] 8 Mineral» por material que falte para lo que queda, ordenadas por nombre; lo ya reunido desaparece (diseño con el usuario, 2026-12-26); después los objetos vigilados con lo obtenido («Mineral +3»). Si hay más líneas que contactos, el último dice «+N mas». Un contacto sin línea recupera su nombre neutro y pasa a desconectado (`NLN` + `FLN`, sin sonido): el cliente conserva el último nombre de un contacto desconectado. Vuelve con `NLN` cuando hay una línea nueva. **En vivo (2026-12-25)**: la cuenta atrás se refrescó sola mientras caían materiales.
   - Toasts: `L2_MSN_TOAST_MODE=online` (por defecto) desconecta y reconecta «Botín» con el texto del aviso por nombre (aviso nativo «se ha conectado»); `email` usa `AlarmWnd`. Que el modo `online` se vea en pantalla está **sin confirmar**.
4. **Abierto**: qué otros avisos se envían y si Discord/Telegram entran solo como fuente de avisos.

---

## 7. Verificación en vivo del Invariante de Privacidad (`scripts/l2_leak_probe.py`)

Mide **solo metadatos del kernel** (`ss -tin`: `bytes_sent`, `data_segs_out`) de tu propia conexión a `:7777`. No captura paquetes, no lee payloads, no descifra, no toca la RAM de `L2.exe` y no envía nada al servidor.

1. Lanzar con el contacto de diagnóstico: `L2_MSN_PROBE=1 ./scripts/l2_ctl.sh run l2suda-optimizado-plus --msn` (aparece `Probe privacidad`; `SIGUSR1` al puente = renombrado `MsnTree` + toast `AlarmWnd`).
2. Entrar al mundo con un personaje **quieto** en zona tranquila (sin party/chat activo).
3. `python3 scripts/l2_leak_probe.py correlate` → 20 eventos cada 6 s (~2 min). Exit `0 CLEAN` / `1 LEAK` / `2 INCONCLUSIVE` (ruido de fondo o precondición fallida; falla cerrado antes de enviar señales).
4. Prueba manual del `ChatWnd` con roster vacío: `python3 scripts/l2_leak_probe.py count --seconds 30` quieto (base) y luego otra vez abriendo el chat con `Probe privacidad` y enviando ~5 mensajes **sin contenido privado** (p. ej. `test1`..`test5`). Control positivo: una 3ª medición enviando 3 mensajes en el chat normal de L2 debe subir `data_segs` en ≥3.

Validado sin juego (2026-12-21) con el puente real y un cliente MSN simulado: sin fuga → `CLEAN` (0/6); fuga simulada de 1 byte por evento → `LEAK` (6/6 vs 1/6 control).
