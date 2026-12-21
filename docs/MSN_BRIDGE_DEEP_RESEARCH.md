# Investigación Multi-Modelo: Límites Binarios y Usos Legales del Puente MSNP8 en Lineage 2 Interlude (C6)

Síntesis de ingeniería verificada mediante **4 modelos independientes en paralelo**, con verificación cruzada directa sobre binarios en solo lectura (`nwindow.dll`, `engine.dll`, `CliExt.dll`, `dsetup.dll`, `smallfont-e.gly`), logs reales en vivo (`logs/msn_bridge_l2suda-optimizado-plus.log`) y sonda real del host Linux (`Intel UHD + NVIDIA T1200 4 GiB`, `16 threads`, `62 GiB RAM`, Mint 22.3 X11/Muffin, `lsfg-vk v1.0.0`).

| Especialista | Modelo | Dominio |
|---|---|---|
| Binary Forensics Specialist | Gemini Neon (High) | Desensamblado `nwindow.dll` / `engine.dll` / `smallfont-e.gly` |
| MSNP8 Native UX Architect | Gemini Carbon (High) | Explotación nativa de `MsnTree`, `AlarmWnd`, `StatusWnd`, `ChatWnd`, `IRO` |
| Hybrid Linux Overlay Architect | Gemini Helium (High) | Control-Bus Linux/X11/Vulkan, overlay *click-through*, OCR pasivo, 4 GiB VRAM |
| Ban-Safe Auditor & L2 Specialist | Gemini Hydrogen (High) | Auditoría red-team `CliExt.dll`/ToS, SQLite C6 + RAG, ecosistema L2 Sudamérica |

---

## 0. Descubrimiento Crítico de Seguridad (Validación Cruzada: `Opcode 0xCE`)

> [!CAUTION]
> **La suposición inicial de `MSN_BRIDGE_SPEC.md` era incorrecta.**
> El desensamblado de `nwindow.dll` y `engine.dll` (**confirmado independientemente en la raíz**) demuestra que **`RequestSendMsnChatLog` NO se usa solo para reportes de abuso**: se ejecuta **de forma incondicional en cada mensaje de chat MSN enviado o recibido** dentro de `ChatWnd`.

### Evidencia binaria exacta
- `nwindow.dll!0x10148660` salta directamente a `UNetworkHandler::vtable[+0x480]` (`engine.dll!0x108b26a4` → `0x10409ef0` = `?RequestSendMsnChatLog@UNetworkHandler@@UAEXPAG0H@Z`).
- `engine.dll!0x10409ef0` **no tiene ningún condicional ni flag GM-snoop**; llama incondicionalmente a `SendPacket("cSSd", 0xCE, message, email, type)` sobre el socket del GameServer (`:7777`), registrando `L"(Send)RequestSendMsnChatLog"`.
- **Los 4 llamadores en `nwindow.dll` (todos incondicionales)**:
  1. `0x1009ce1c` — `ChatWnd::ReceiveInstantMessage`: envía `(senderEmail, msgBody, 1)` por **cada `MSG` recibido**.
  2. `0x10099c40`, `0x1009b872`, `0x1009d0c2` — rutas de envío de `ChatWnd`: envía `(peerEmail, inputText, 0)` por **cada `MSG` enviado** (por cada participante del roster).
- **Trama C->S real hacia `:7777`**: `Opcode 0xCE`, payload `[UTF-16LE message\0][UTF-16LE peerEmail\0][int32 type (0=sent, 1=recv)]`.

### Reglas OpSec y Anti-Flood obligatorias desde ahora
1. **NUNCA escribir contraseñas, API keys, tokens ni conversaciones privadas sensibles en `ChatWnd`** (todo texto de `ChatWnd` viaja en claro hacia el GameServer en `0xCE`).
2. **NUNCA volcar flujos de alto volumen (`Discord`/`Twitch` masivos) en `ChatWnd`**: además de filtrar texto al servidor, un *firehose* puede activar protecciones anti-flood de paquetes `:7777`.
3. **Priorizar los canales `CERO-0xCE` (100% invisibles para `:7777`)**:
   - Actualizaciones en vivo de `MsnTree` (`NLN` / `FLN` / `REG`).
   - Toasts deslizantes `AlarmWnd` de **8 segundos** (`text/x-msmsgsemailnotification` con `From-Addr:` y **sin** `Inbox-Unread:`).
   - `TypingUser` (`text/x-msmsgscontrol`).
   - Controles nativos (`CHG`, `ADD`, `REM`, `BL`, `ADG`, `RMG`, `REG`).
   - **Overlay X11 transparente *click-through*** (GTK3+Cairo) y Dashboard LAN en móvil/tablet.
4. **Flag muerto confirmado**: `?GIsOnlyMSN@@3HA` (`IsOnlyMSN`) solo tiene 1 xref en `engine.dll` (`0x105799ea`, carga INI) y **nunca** es leído por `nwindow.dll` ni suprime `0xCE`.

---

## 1. Límites Binarios y de Protocolo Verificados (`Gemini Neon`)

### 1.1 Renderizado y `X-MMS-IM-Format`
- **`X-MMS-IM-Format` (`CO=`, `EF=`, `FN=`) se ignora completamente al recibir.**
- `NotifyMessage::Parse` (`0x100a95a7`): para `text/plain` fuerza el inicio del cuerpo en `lines[4]` (`mov edi, 4`). **Exige exactamente 3 cabeceras + línea en blanco** (`MIME-Version`, `Content-Type`, `X-MMS-IM-Format`, `\r\n`, cuerpo).
- `ChatBox::AddMessage` (`0x10099300`) fuerza colores fijos: cabecera `0xFF929292` (gris), cuerpo `0xFFDCDCDC` (plateado), indentado `+15 px` en `ChatBox::OnPaint` (`0x10097182`).

### 1.2 Techos reales de búfer (evitar truncado/crash)
| Ruta | Dirección | Búfer | Límite duro / Riesgo |
|---|---|---|---|
| `Socket::RecvPayload` | `0x100c4060` | `char raw[0x1040]` (4,160 B) | **< 4,160 B** total MIME (`recv` único sin bucle + `raw[len]=0` sin chequeo → overflow si `>= 4,160 B`). |
| `Socket::RecvLine` | `0x100c3f70` | `char raw[0x1040]` (4,160 B) | **< 4,160 B** por línea CRLF. |
| `ChatBox::Add` | `0x10098660` | `wchar_t buf[2048]` | **<= 2,047 UTF-16 chars** (`appSprintf`; overflow activa `/GS`). |
| `ChatBox::AddMessage` | `0x10099300` | `wchar_t header[1024]` | **<= 1,023 UTF-16 chars** para cabecera de remitente. |
| Saliente `Socket::Send` | `0x100bdb6e` | `char utf8[0x410]` (1,040 B) | Máximo saliente desde el cliente. |

**Techo seguro servidor → cliente**: cuerpo `<= 1,000` chars ASCII y payload MIME total `<= 1,200` B (cabe en un único segmento TCP MSS).

### 1.3 Causa raíz del bug `más` → `m6s` (RESUELTO)
- **`nwindow.dll` decodifica UTF-8 correctamente** (`MultiByteToWideChar(CP_UTF8 [0xFDE9], ...)` en `0x100c7500`).
- La culpa es **`system/smallfont-e.gly`** (5,536 B, SHA-256 `076813f1f3f96a88`): es **idéntico byte a byte** a `smallfont-r.gly` / `smallfont-ru.gly` (mapa cirílico Windows-1251). Aliasing del atlas de `L2Font-e.utx`:
  - `á` (`U+00E1`) → `б` cirílica (visualmente idéntica a **`6`**) → `"más"` se dibuja como `"m6s"`.
  - `é` → `й`, `í` → `н`, `ñ` → `с`, `ó` → `у`, `ú` → `ъ`.
- Nuestro `to_l2_ascii()` del lado servidor es la **solución óptima 100% Ban-Safe**.

### 1.4 Mapa exacto de los 7 iconos (`L2UI_CH3.Msn.msnicon1..7`)
| Icono | Significado real en `nwindow.dll` |
|---|---|
| `msnicon1` | `NLN` (Verde / Online) |
| `msnicon2` | `BRB`, `IDL`, `AWY`, `LUN` (Ámbar — los 4 estados colapsan al mismo icono) |
| `msnicon3` | `BSY`, `PHN` (Rojo / Ocupado) |
| `msnicon4` | `FLN`, `HDN` (Gris / Offline) |
| `msnicon5` | **Bloqueado (`BL`)** — prioridad sobre el estado de presencia |
| `msnicon6` | Icono de pestaña / chat minimizado (`TaskBox`) |
| `msnicon7` | Icono de advertencia / error (`0xFFE37171` en `ChatBox`) |

### 1.5 Causa raíz del GPF al salir (`NCWnd::GetWindowName <- NCWnd::DeleteChild ... appPreExit`)
- **Double-destroy / Use-After-Free en `MsnWnd::OnDestroy` (`0x100b8c50..0x100b8f48`)**: tanto las ventanas `ChatWnd` (`m_ChatWndMap`) como 11 diálogos/`AlarmWnd` son hijos directos de `RootWnd` (no de `MsnWnd`). Al abrir/enfocar un chat o alarma, sube por delante de `MsnWnd` en el Z-order y `RootWnd::DestroyAllChildren()` lo libera **antes** de `MsnWnd::OnDestroy`.
- **Mitigación parcial desde servidor**: enviar **`OUT`** en el NS (o cerrar sesión MSN antes de salir de L2) vacía `m_ChatWndMap` (`MsnWnd::Clear`) y evita el UAF de `ChatWnd`. (`AlarmWnd` y diálogos solo se ocultan, así que aún pueden dispararlo si subieron en Z-order.) `BYE` en SB **no** lo previene.

---

## 2. Explotación Creativa 100% Nativa MSNP8 (`Gemini Carbon`)

> Todos los mecanismos de las secciones 2.1, 2.2 y 2.3 generan **CERO paquetes `0xCE`** hacia el GameServer (`:7777`).

### 2.1 Dashboard vivo en `MsnTree` (0 `0xCE`, 0 overlays)
- `MsnTree` renderiza `friendly_name` puro sin sufijos `(Busy)`/`(Away)` hasta **`218 px`** (~28–30 chars ASCII).
- Los grupos muestran siempre `%s (%d/%d)` (`online/total`) aunque estén colapsados y se pueden renombrar en vivo con `REG`.
- **Actualización silenciosa** (`0x100b8370`): enviar `NLN <substatus> <email> <nombre_nuevo> 0` sobre un contacto **ya online** cambia texto e icono **sin sonido ni toast**.
- **Ordenación automática**: online encima de offline + orden ASCII alfabético (`!` `0x21` < `+` `0x2B` < `~` `0x7E`).

```text
[-] 1. Host & Net (3/3)
  [Green NLN] 1|RTT 26ms Jtr 1ms [BBR]
  [Green NLN] 2|GPU 56C 41% | CPU 51C
  [Amber AWY] 3|LSFG v1 FIFO OK
[-] 2. Raid Windows (2/5)       <-- (2/5) visible incluso colapsado
  [Red   BSY] !04m Baium [TOI-14 OPEN]
  [Amber AWY] +22m Cabrio [WIN SOON]
  [Grey  FLN] ~2h15m Hallate [ToI-3]
[+] 3. Farm & Buffs (1/2)
  [Amber BRB] !01:45 CoV / Dance
```
- **Edge trigger audible (`FLN -> BSY`)**: pasar un contacto de `FLN` a `BSY`/`NLN` dispara `MessengerSound.online` + toast de **8s** en `AlarmWnd` **sin robar foco**.

### 2.2 Bus de alertas de 4 niveles (Prioridad vs. Focus & `0xCE`)
| Nivel | Mecanismo MSNP8 | ¿Roba foco? | ¿Emite `0xCE`? | Sonido / UX |
|---|---|---|---|---|
| **0 (Ambiente)** | `NLN` silencioso en `MsnTree` | NO | **NO** | Silencioso; contadores/estados en vivo |
| **1 (Toast suave)** | `MSG Hotmail` `text/x-msmsgsemailnotification` con `From-Addr:` (**sin** `Inbox-Unread:`) | NO | **NO** | `MessengerSound.newemail` + slide-up `AlarmWnd` (`8000 ms`) |
| **2 (Señal fija)** | `FLN` → `NLN BSY` | NO | **NO** | `MessengerSound.online` + toast `8000 ms` + sube arriba en `MsnTree` (rojo) |
| **3 (Escalada)** | `RNG` → `ANS` → `MSG` en `ChatWnd` | Sí (si abierto/flashing) | **SÍ (`0xCE`)** | `MessengerSound.type` + diálogo accionable (`1`/`2`) |

> [!IMPORTANT]
> **Quirk verificado (`0x100bf000..0x100bf13f`)**: en `text/x-msmsgsemailnotification`, `Inbox-Unread:` llama a un no-op (`ret 4`) y **salta sobre `From-Addr:`**, suprimiendo `AlarmWnd`. **NUNCA incluyas `Inbox-Unread:`** al disparar un toast. Aplica *token-bucket* (`>= 4s`) para no pisar un toast en vuelo.

### 2.3 Botones nativos de MSN como controles de app sin teclear (`0 `0xCE``)
- **Menú de estado propio (`StatusWnd` → `CHG`)**:
  - `NLN` (Online) → Modo normal.
  - `BSY` (Busy) → **Modo Asedio/Oly (DND)**: silencia `RNG`/toasts no críticos.
  - `PHN` (On the Phone) → **Modo Shotcaller**: solo alertas de líder / boss.
  - **`IDL`** *(quirk real: pulsar "Away" envía `IDL`, **NO** `AWY`!)* → **Modo AFK Relay**: reenvía alertas al móvil por Telegram Bot.
  - `BRB` → Temporizador rápido 5 min + auto-respuesta.
  - `LUN` → Watchdog de tienda / caída `:7777` con alerta Telegram.
  - **`HDN`** → **Blackout total** *(además `nwindow.dll` `0x1009cf17` descarta `MSG` entrantes en cliente cuando estás en `HDN`)*.
- **Botón `Block`/`Unblock`** (`REM AL` + `ADD BL`) → Mute/Unmute instantáneo por canal/bot con icono `msnicon5`.
- **Botón `Add`/`Delete`** (`ADD FL` / `REM FL`) → Suscribirse a bosses/timers (`baium@boss`, `timer:20m@alarm`).
- **Botón `Move Group`** (`ADD FL` nuevo grupo + `REM FL` viejo) → Enrutamiento de prioridad (`0: Alarma ON`, `1: Silencioso`).
- **Modal nativo de 2 botones (`ADD 0 RL` no solicitado)** → Abre `AddedConfirmDialog` (`Allow` = RSVP SÍ / `Block` = RSVP NO) sin escribir nada.

### 2.4 Salas multiusuario Switchboard (`IRO` + múltiples `JOI`/`BYE` + `Invite`)
- `ChatWnd::SetRoster` (`0x1009a8b0`) soporta salas de grupo nativas (`m_bIsGroupChat = Roster.Num() > 1`).
- Permite proyectar un canal de Discord/Telegram con participantes virtuales transitorios (sin ensuciar `MsnTree`) y usar el botón nativo **Invite** (`CAL`) para meter a `IA / L2 Wiki` en la misma sala.
- *Límite OpSec*: recuerda que todo `MSG` en `ChatWnd` emite `0xCE` **por cada participante del roster** (`0x10099c40`). Mantén el roster pequeño (`<= 4-5` hablantes) y evita canales ruidosos.

### 2.5 Patrones Micro-TUI ASCII (`<= 32` chars/línea)
- `ChatWnd` añade `'   '` (3 espacios) de margen → **~32–34 chars** útiles en fuente proporcional.
- Barras proporcionales `[====------]` y *sparklines* ASCII de 5 niveles (`_ . - ~ ^`):
  ```text
  GPU 58C [====------] 41% 1.8G
  NET 60s _..--~^~-.._ peak:68m
  ```
- Menús con estado de **1 tecla** (`1`-`3` detalle, `n`/`p` paginar, `0` atrás, `.` repetir última consulta).

---

## 3. Arquitectura Híbrida Linux / X11 / Vulkan Control-Bus (`Gemini Helium`)

La evolución que rompe definitivamente el techo de "solo texto": **MSNP8 actúa como plano de control Zero-Alt-Tab**, conectado por Unix Domain Socket (`/tmp/l2_bus_${UID}.sock`) a un supervisor externo en Linux (`l2_control_bus.py`) que renderiza gráficos reales y ejecuta visión pasiva **sin tocar `clients/*`, sin leer RAM, sin descifrar `:7777` y sin enviar inputs sintéticos**.

### 3.1 Baseline real verificado en este host (**0 paquetes nuevos necesarios**)
- Ya instalado: Python `gi` (GTK3/Gdk/GdkX11/GLib), `cairo`, `PIL`, `numpy`, `Xlib`, `dbus`, `tesseract 5.3.4`, `xclip`, `pactl`, `xwininfo`, `wmctrl`, `notify-send`, `spd-say`, `arecord`/`parecord`.
- **16 threads / 62 GiB RAM** (~53 GiB libres) vs **NVIDIA T1200 4096 MiB VRAM** (híbrida Intel+NVIDIA PRIME) con `lsfg-vk v1.0.0` (alto uso de VRAM). Regla de oro: **todo el Control-Bus corre en CPU/RAM (~0.4–2 MiB VRAM totales)**.

### 3.2 Diagrama de arquitectura desacoplada
```text
L2.exe (WoW64) -> DXVK -> vkBasalt 64b -> lsfg-vk x2 -> MangoHud -> X11 Root
      │ (MSNP8 :1863 opt-in)                                           │ (read-only crop)
      ▼                                                                ▼
l2_msn_bridge.py (stdlib, no bloqueante)                     l2_vision_worker (nice 19)
  • MsnTree / AlarmWnd (0xCE-free!)                            • ROI HUD 1 Hz (EXP/h, Adena/h,
  • cmd@l2.local / wiki@l2.local / sistema@l2.local              Inv X/250, barra HP/CP numpy)
      │ Unix Socket JSON-RPC (/tmp/l2_bus_${UID}.sock)         • `scan` bajo demanda -> Gemini Vision
      ▼                                                                │
l2_control_bus.py (SQLite WAL + cola async) ◄──────────────────────────┘
  ├── GTK3+Cairo Overlay click-through (<=1 Hz, ~0.4-2 MiB VRAM, bypass vkBasalt/lsfg-vk)
  ├── Telemetry: ss -tin :7777 (3s) + MangoHud CSV tailer + Dual-Box DC watchdog
  ├── Audio/Media/Clip: pactl (ducking L2) + dbus MPRIS2 + xclip + spd-say (0 VRAM)
  └── Bridges: LAN HTTP/SSE Dashboard (móvil/tablet) + cliprec CPU libx264 (/dev/shm)
```

### 3.3 Componentes clave y trampas técnicas evitadas
1. **Overlay GTK3 + Cairo *click-through*** (`input_shape_combine_region(cairo.Region())`, `accept_focus=False`, `DOCK`, superficie CPU `ImageSurface`):
   - **Nunca** ventana `1920x1080` transparente (8.3 MiB + alpha-blend fullscreen en Muffin). Usa tarjetas ajustadas (`420x240` ≈ **0.40 MiB**).
   - **Repintado `<= 1 Hz`** (y `0 Hz` en mapas/tablas) para no competir con el *vblank* de Muffin y el *pacing* `fifo` de `lsfg-vk`.
   - Al vivir fuera de Vulkan, **ni `vkBasalt` altera los colores ni `lsfg-vk` emborrona el texto**.
   - Auto-oculta al perder foco `_NET_ACTIVE_WINDOW`.
2. **Captura visual pasiva (equivalente a OBS) — REGLA PRIME**:
   - **SIEMPRE recorte sobre la ventana raíz (`Xlib` root crop / `XShm`)**, **NUNCA** `XComposite` por ventana (causa `VK_ERROR_OUT_OF_DATE_KHR` `-1000001004` en híbridos Intel+NVIDIA PRIME).
   - En Tesseract fija **`OMP_THREAD_LIMIT=1` + `nice -n 19`**, usa *pixel-diff* para saltar OCR si la cifra no cambió y **voto temporal 2-de-3** para anular *ghosting* de frames interpolados por `lsfg-vk`.
3. **Presupuesto de VRAM en T1200 (4096 MiB)**:
   | Componente | VRAM NVIDIA | RAM Host | CPU (16T) |
   |---|---:|---:|---:|
   | L2 + DXVK + vkBasalt 64-bit | 1,400–2,100 MiB | 2.5–3.5 GiB | 120–250% |
   | `lsfg-vk v1.0.0` (actual) / `v2.0.0` | **900–1,400 MiB** / ~300–450 MiB | ~200 MiB | ~5% |
   | Bridge + Control-Bus + SQLite | **0 MiB** | ~40 MiB | <0.2% |
   | Overlay GTK3+Cairo (`420x240`, `<=1 Hz`) | **0.4–2 MiB** | ~55 MiB | <0.3% |
   | ROI OCR 3 zonas (`1 Hz`, `nice 19`) | **0 MiB** | ~55 MiB | 1–3% |
   | LAN Dashboard + `ss -tin` + MPRIS2 + `spd-say` | **0 MiB** | ~25 MiB | <0.3% |
   | `cliprec` opt-in (`libx264 ultrafast`, **NO NVENC**) | **0 MiB** | 300–600 MiB | 60–150% |
   | **Overhead total (sin `cliprec`)** | **~0.4–2 MiB** | **~175 MiB** | **~1.5–4%** |
4. **Prohibido en 4 GiB VRAM**: Whisper CUDA local, NVENC simultáneo con `lsfg-vk v1.0.0`, overlays WebKitGTK/GL, apps Electron. *(Para voz STT: `parecord` → Gemini Audio API = 0 VRAM.)*
5. **Refactors previos en `l2_msn_bridge.py`**: `handle_message()` y `poll_outgoing()` son síncronos; comandos lentos (`scan`, `hud`, `cliprec`, `tts`) deben despacharse en cola asíncrona para no bloquear `PNG`/`QNG`.

---

## 4. Auditoría Legal / Ban-Safe (`Gemini Hydrogen`) y Ecosistema C6

### 4.1 Realidad del cliente local (`clients/l2suda-optimizado/system/`)
- **`dsetup.dll`**: bypass de GameGuard (`?GL2UseGameGuard@@3HA` desactivado).
- **`CliExt.dll`** (build AdvExt/Vanganth mayo 2014): inspecciona módulos Win32 (`EnumerateLoadedModules`, `PSAPI`, `VirtualQuery`, `WS2_32`, `hwid=`). No tiene firmas Linux/`LD_PRELOAD`, **pero** anticheats modernos (*SmartGuard*, *ActiveAnticheat*, *Strix-Guard*) sí detectarían `LD_PRELOAD` / regiones no respaldadas en `VirtualQuery`.

### 4.2 Matriz de Clasificación (`VERDE` / `AMARILLO` / `ROJO`)
| Mecanismo | Clase | Condición / Motivo |
|---|---|---|
| Bridge MSNP8 local (`:1863` → `127.0.0.1`) + `MsnTree` + `AlarmWnd` | **VERDE** | 100% externo, cero modificación de cliente. |
| Capas implícitas Vulkan (`MangoHud`, `vkBasalt`, `lsfg-vk`) | **VERDE** | Fuera del PEB Win32 de `CliExt.dll`. |
| Bot oficial Discord (`DISCORD_BOT_TOKEN`) / Telegram (`@BotFather`) | **VERDE** | Cumple ToS; con whitelist de `chat_id` y rate-limit. |
| Gemini API (cabecera `x-goog-api-key`) / Ollama local | **VERDE** | Solo consultas de juego, nunca credenciales ni datos personales. |
| SQLite C6 local (`data/l2_c6_wiki.db`) + Timers de Boss/Siege/Oly | **VERDE** | Datos locales/manuales o de canal Discord del clan. |
| `LD_PRELOAD` (`l2_auth_redir.so`) en `CliExt.dll` 2014 | **AMARILLO** | Seguro aquí; endurecer `:1863` a `198.18.0.1`. **ROJO** en servidores SmartGuard/ActiveAnticheat. |
| CA raíz aislada en `WINEPREFIX` (`passport_root.reg`) | **AMARILLO** | Nunca en `/etc/ssl`; endurecer cert (ver §4.3). |
| Overlay X11 *click-through* externo | **AMARILLO** | Solo visualización pasiva; nunca robar foco ni disparar macros. |
| Captura pasiva raíz X11 + OCR / `scan` (estilo OBS) | **AMARILLO** | Solo analítica personal/lectura; **ROJO** al instante si dispara cualquier input. |
| Scraping de webs públicas del servidor (RB/Asedios) | **AMARILLO** | Solo endpoints públicos sin auth, `>= 120s`, ETag, **cero** bypass de Cloudflare/CAPTCHA. |
| Dual-Box informativo (sin broadcasting) | **AMARILLO** | Permitido según reglas de cada evento (ej. Oly/TVT). |
| **Volcar chats privados/sensibles o *firehoses* en `ChatWnd`** | **ROJO** | **Todo `ChatWnd` emite `0xCE` en texto claro al GameServer.** |
| **Discord Self-Bot (token de cuenta personal)** | **ROJO** | Viola ToS de Discord → baneo permanente de cuenta. |
| **Modificar `clients/*` (`nwindow.dll`, `.utx`, `l2.ini`) o proxy `d3d9.dll` custom** | **ROJO** | Rompe invariante Ban-Safe y salta checksums. |
| **Pixel-bot / `xdotool` / `uinput` / Dual-Box input mirroring / leer RAM o `:7777`** | **ROJO** | Baneo inmediato en cualquier servidor. |

### 4.3 Tres bugs/hardening reales detectados en nuestro repo actual
1. **`tools/shims/l2_auth_redir.c`**: actualmente redirige *cualquier* `:1863` no-loopback cuando `L2_MSN_BRIDGE=1`. Conviene acotarlo estrictamente a `198.18.0.1` (igual que `:443` ya está acotado a `198.18.0.2`).
2. **`scripts/l2_msn_bridge.py` (`ensure_passport_ca_and_reg`)**: emite un cert `CA:TRUE` + `keyCertSign` sin `nameConstraints`. Conviene añadir `nameConstraints=critical,permitted;DNS:nexus.passport.com` (o cert hoja `CA:FALSE`).
3. **`scripts/l2_ctl.sh` (Dual-Box + `--msn`)**: si Box 1 y Box 2 comparten prefijo, el `wineserver` de Box 1 fija un solo entorno (`L2_MSN_PORT` o ausencia de `L2_MSN_BRIDGE`). Si Box 1 arranca sin `--msn` y Box 2 con `--msn`, Box 2 falla en silencio; si ambos usan `--msn`, ambos caen en el puerto de Box 1.

### 4.4 Por qué `SQLite FTS5 + RAG` supera a Gemini puro para Interlude C6
- Gemini puro tarda **5–6s** (`logs/msn_bridge_l2suda-optimizado-plus.log`), mezcla crónicas (Gracia/H5/Classic/Essence vs C6 lvl 80) y erra rates (**x10/x7** en L2 Sudamérica vs x1).
- **Arquitectura híbrida legal**:
  1. **Nivel 1 (`<5 ms`, 0 cuota, 0 alucinaciones)**: `data/l2_c6_wiki.db` construido offline desde datapacks públicos open-source L2J/aCis C6 (+ opcionalmente nombres exactos de `.dat` locales en solo lectura) → `spoil`, `drop` escalado a `x7`, `recipe`, `mats` recursivo (árbol completo de sub-materiales), alias (`sop`, `cbp`, `dc`, `am`, `tts`).
  2. **Nivel 2 (RAG fundamentado)**: inyecta `<verified_c6_facts>` desde SQLite en Gemini (u Ollama opcional) solo para preguntas estratégicas abiertas.

---

## 5. Hoja de Ruta Priorizada (Top 10 — Valor × Novedad × Seguridad ÷ Esfuerzo)

1. **Hardening inmediato (`l2_auth_redir.c` `198.18.0.1`, CA `nameConstraints`, Dual-Box `wineserver`, aviso `0xCE` en docs)** — *Esfuerzo mínimo, cierre de brechas reales*.
2. **Canal `0xCE`-free en `l2_msn_bridge.py`: `AlarmWnd` (`From-Addr:` sin `Inbox-Unread:`), `MsnTree` live dashboard (`NLN`/`FLN`/`REG`), `CHG` modos (`BSY` DND, `IDL` AFK, `HDN` blackout), `Block` = mute** — *Salto brutal de UX in-game con 0 riesgo `0xCE`*.
3. **Bus asíncrono (`l2_control_bus.py` sobre `/tmp/l2_bus_${UID}.sock`)** — *Desacopla tareas lentas de `PNG`/`QNG`*.
4. **Overlay GTK3+Cairo *click-through* (`hud net`, `hud boss`, `hud map cata`, `hud craft`, `hud off`)** — *Rompe el límite de "solo texto" con `<2 MiB VRAM` y 0 dependencias nuevas*.
5. **SQLite C6 FTS5 (`data/l2_c6_wiki.db`) + Calculadora recursiva de craft + RAG fundamentado en `IA / L2 Wiki`** — *`<5 ms`, 0 alucinaciones, escalado a rates x7*.
6. **Alertas activas Host (`ss -tin :7777` cada 3s, MangoHud CSV `1% low`, GPU >85C) + `pactl` ducking / MPRIS2 (`dbus`) / `xclip` / `spd-say`** — *0 dependencias nuevas, 0 VRAM*.
7. **Timers de Raid Bosses / Oly / Siege (`rb@l2.local`) con alertas `AlarmWnd` (-15m / OPEN) + sync por canal Discord del clan**.
8. **OCR pasivo raíz X11 (`EXP/h`, `ETA`, `Adena/h`, `Inv X/250`, HP/CP ratio) + `scan store|wh|craft` (Gemini Vision + Price Ledger SQLite)** — *0 deps nuevas, estilo OBS, 0 automatización*.
9. **Bots oficiales Telegram (`@BotFather`) y Discord (con `/dnd` anti-flood `0xCE` y salas `IRO`/`JOI` acotadas)**.
10. **Extensiones pro opt-in**: Dashboard Companion LAN (móvil/tablet vía HTTP/SSE), `cliprec` CPU (`libx264 ultrafast` `/dev/shm`), STT por nube (`parecord` → Gemini Audio), Ollama offline, Twitch/YT bot.

---

# Parte II — ¿Se puede evitar o garantizar que no se envíe `0xCE`? (2026-12-21, verificado en local y en vivo)

## II.1 Evidencia binaria propia (este `engine.dll` / `nwindow.dll`)
- `engine.dll` export `?RequestSendMsnChatLog@UNetworkHandler@@...` = `0x103089bd` → `jmp 0x10409ef0`. Cuerpo **sin ninguna condición**: `SendPacket(conn, "cSSd", 0xCE, msg, peer, type)` (`[ecx+0x68]`) + log. No hay flag, estado ni INI que lo desactive.
- `nwindow.dll` `ChatWnd::ReceiveInstantMessage` (`0x1009ccf0`): pinta el texto (`0x1009cde1`) y **acto seguido** llama a `0xCE` (`0x1009ce1c`) sin ramas que lo eviten. Mismo patrón en las 3 rutas de envío. **No existe forma de mostrar/enviar texto en `ChatWnd` sin `0xCE`.**
- Desde todo el código MSN (`0x10098000-0x100c8000`) solo se tocan 3 slots de `UNetworkHandler`: `+0x480` (`0xCE`), `+0x47c` (`RequestSendL2FriendSay`, susurro manual a amigos L2) y `+0xe0` (`RefreshWSAAsyncSelect`, local). Login MSN, `MsnTree`, `AlarmWnd` y `CHG` no llaman a la red del juego.

## II.2 Lado servidor (foros/implementaciones)
- En emuladores L2J (Mobius, l2r) `RequestSendMsnChatLog` está **reconocido pero sin implementar** (handler comentado). En aCis/L2J Interlude no consta handler. Formato confirmado: `CE=RequestSendMsnChatLog:s(msg)s(receiver)d(d)`.
- L2 Sudamérica distribuye `CliExt.dll` (típico de servidores con extender); **no se pudo determinar** su software de servidor ni qué hace con `0xCE`. Por tanto **no se puede garantizar desde el servidor**: hay que asumir que se registra.

## II.3 Opciones evaluadas
| Opción | Veredicto |
|---|---|
| Filtrar/descartar `0xCE` en `:7777` (shim/proxy) | **ROJO**: tráfico cifrado (habría que descifrar/modificar) y romper el flujo de cifrado desconecta. |
| Parchear/hookear `nwindow.dll`/`engine.dll` en disco o memoria | **ROJO**: rompe invariante Ban-Safe. |
| Flag/INI (`IsOnlyMSN`, etc.) | Inexistente: `GIsOnlyMSN` es un flag muerto. |
| `ChatWnd` con roster vacío (hotfix actual) | **VERDE, verificado en vivo**: 0 bytes a `:7777`; el cliente muestra "could not be delivered". |
| Botón **Add** como entrada | Descartado: exige MSN Messenger real instalado (probado en vivo). |
| **Diálogo de login MSN como entrada de texto** (usuario = pregunta) | **VERDE candidato**: el login MSN completo midió 0 bytes a `:7777` en vivo; el campo usuario aceptó texto libre sin `@` (`mandarina`, `ggg`). Falta verificar espacios/longitud. |
| Salida multilínea en `MsnTree` (grupo con N contactos-línea, ≤28 chars c/u, renombrados vía `NLN`) + toast `AlarmWnd` | **VERDE**: mismo canal ya verificado (20/20 entregados, 0 bytes). |
| Overlay X11 propio / MangoHud | **VERDE**: fuera del cliente; texto libre y formato ilimitado. |

## II.4 Confirmación EN VIVO del envío `0xCE` (prueba A/B, 2026-12-21 14:30)
Puente de diagnóstico temporal (fuera del repo) que aceptaba conversación solo con `Prueba AB`; contadores del kernel (`ss -ti`) muestreados a 20 Hz, sin leer contenido.

| Instante | Evento MSN | Tráfico C->S a `:7777` |
|---|---|---|
| 14:30:44.821 | Abrir conversación (`JOIN`) | 0 |
| 14:30:49.404 | Usuario envía mensaje en la ventana de conversación | **+2 segmentos / +106 bytes a los 40 ms** |
| 14:30:59.405 | Contacto envía `eco` al usuario | **+2 segmentos / +94 bytes a los 82 ms** |

Huella exacta del formato `cSSd`: cada paquete de recepción mide **47 bytes** = 2 (longitud) + 1 (`0xCE`) + 8 (`"eco\0"` UTF-16LE) + 32 (`"prueba@l2.local\0"` UTF-16LE) + 4 (`int32` tipo). Es decir, **el servidor del juego recibe el texto del mensaje y el email del contacto**. Con el chat cerrado (estado de producción) el mismo cliente envió 0 bytes.
