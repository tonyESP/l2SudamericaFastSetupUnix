# Especificación de Ingeniería: L2 Fair-Play Telemetry & Stats Engine (PvE + PvP)

> **Estado (2026-12-24): fase 1 en parte.** Existe `scripts/l2_stats.py` (tablas `sessions`, `net_samples`, `crash_traces`; ingesta en `cleanup_run` antes del recorte de `net_telemetry.log`; `./scripts/l2_ctl.sh stats`; `tests/test_stats_core.py`). Falta: CSV de MangoHud, inventario `iwo` y las fases 2–4.
>
> **Decisión 2026-12-25 (supersede este documento donde choque)**: no se descifra ningún `.dat` Ver413, tampoco en solo lectura. Las menciones a un decoder `Ver413` y a `itemname-e.dat`/`npcname-e.dat` quedan sustituidas por un catálogo Interlude público. `iwo/*.dat` no está cifrado (`DECISIONS.md` §Estadísticas e inventario). `sessions` lleva además un índice único `(profile, started_at)` para que reingerir sea idempotente.

Documento de diseño técnico y hoja de ruta para el sistema de estadísticas y telemetría **100% fair-play y ban-safe** de **L2 Linux Core** (`l2SudamericaFastSetupUnix`).

---

## 1. Objetivo y Principios Inviolables

Construir un motor de análisis de sesiones, rendimiento técnico, farmeo **PvE** y combate **PvP / Asedios / Olimpiadas** para Lineage 2 Interlude en Linux, respetando estrictamente las invariantes de `AGENTS.md`:

1. **100% Ban-Safe / Fair-Play**:
   - **Prohibido** modificar `L2.exe`, `Engine.dll`, `dsetup.dll`, `Interface.u`, `.utx` o `.dat` del cliente.
   - **Prohibido** leer memoria del proceso (`ptrace`, `/proc/<pid>/mem`), inyectar, modificar o reenviar paquetes en el puerto de juego (`:7777`) o hacer ingeniería inversa de `dsetup.dll`. Única lectura de `:7777` permitida: la pasiva de inventario y almacén propios de `AGENTS.md` §4.1 ([`research/GS_NET_CAPTURE.md`](research/GS_NET_CAPTURE.md)).
   - **Prohibido** cualquier tipo de automatización (macros externas, auto-potions, auto-target) o exposición de información no visible en la interfaz oficial.
2. **Arquitectura 100% Pasiva y Externa**:
   - Solo consume telemetría del sistema Linux (`ss -tin`, MangoHud CSV, `logs/last_run_*.log`), ficheros de caché locales de solo lectura (`iwo/*.dat`, `itemname-e.dat` en memoria) y —en la fase de combate— **captura visual pasiva** del rectángulo de *System Messages* en X11.
3. **Coste Nulo o Despreciable en Juego**:
   - Ingesta de sesión al cierre: `0%` impacto durante la partida.
   - Captura pasiva opcional de *System Messages* (Fase 3): proceso aislado con `nice -n 19`, frecuencia baja (`1–2 Hz`), `<1%` CPU y `0` impacto en FPS/frametime.
4. **TDD Estricto & Higiene Git**:
   - Toda la lógica (parser de telemetría, decoder `iwo`, parser de combate PvE/PvP, agregador de encuentros) se desarrolla bajo TDD (`tests/test_stats_*.py`).
   - Base de datos local (`data/l2_stats.db`), calibraciones (`config/stats_roi.local.json`) e informes (`logs/stats_report.html`) ignorados por Git.

---

## 2. Arquitectura General

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    FUENTES PASIVAS (0 contacto con L2.exe)              │
├───────────────────┬───────────────────┬──────────────────┬──────────────┤
│ net_telemetry.log │ logs/last_run_*   │ iwo/*.dat +      │ X11 ROI OCR  │
│ (ss -tin :7777)   │ + MangoHud CSV    │ itemname-e.dat   │ (SysMsg Wnd) │
└─────────┬─────────┴─────────┬─────────┴────────┬─────────┴──────┬───────┘
          │                   │                  │                │
          ▼                   ▼                  ▼                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│             scripts/l2_stats.py (Ingesta + Parsers + Aggregator)        │
│  • SessionIngestor (hook en cleanup_run de l2_ctl.sh)                   │
│  • IwoInventoryTracker (diff de ítems entre sesiones)                   │
│  • SysMsgParser (regex PvE + PvP + Debuffs + Encounter Splitter)        │
│  • X11SysMsgCapture (captura pasiva ROI + deduplicación rolling-hash)   │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │
                                    ▼
                         ┌────────────────────┐
                         │  data/l2_stats.db  │  (SQLite local, WAL mode)
                         └─────────┬──────────┘
                                   │
                    ┌──────────────┴──────────────┐
                    ▼                             ▼
        ./scripts/l2_ctl.sh stats       logs/stats_report.html
        (resumen rápido en CLI)         (dashboard HTML offline)
```

---

## 3. Catálogo de Métricas (Sistema + PvE + PvP)

### A. Telemetría de Sesión, Red y Hardware (Automática)
- **Tiempo y estabilidad**: duración por sesión/día/semana/perfil, ratio de sesiones limpias vs crashes (`rc != 0` / `Running.ini`).
- **Calidad de red**: `minRTT`, `avgRTT`, `p95 RTT`, jitter (`rttvar`), total de retransmisiones TCP, bytes TX/RX y detección de picos de `Recv-Q` (indicador de freezes de cliente).
- **Rendimiento gráfico (MangoHud CSV)**: FPS medio, `1% low`, `0.1% low`, frametime `p99`, temperatura máxima GPU/CPU.
- **Progreso de inventario (`iwo/*.dat`)**: *diff* automático al finalizar cada sesión indicando qué `ItemID`s (resueltos a nombre real desde `itemname-e.dat`) aparecieron o desaparecieron respecto a la sesión anterior (recetas, partes, equipo, materiales).

### B. Métricas PvE (Farmeo / Catacumbas / Raids)
- **Progreso**: `XP/h`, `SP/h`, `Adena/h`, kills/hora y tiempo estimado (ETA) de sesión.
- **Eficiencia de combate**: `DPS` efectivo, daño medio por golpe, golpe máximo, `% críticos`, `% miss/evasión`, `% resistencias mágicas`.
- **Spoil & Drop Tracker**:
  - Conteo exacto por ítem de drops y spoils obtenidos (`You have obtained...`, `You have earned...`).
  - Ratio de éxito de Spoil (`The Spoil condition has been activated` vs fallos).
  - Desglose de ganancias estimadas por sesión de farmeo.

### C. Métricas PvP, Asedios y Olimpiadas
- **Encounter Splitter automático**: agrupa eventos PvP en encuentros discretos (nuevo encuentro cuando pasan `>15 s` sin intercambio PvP), etiquetables por contexto (`pvp`, `siege`, `olympiad`).
- **Damage Breakdown (Saliente vs Entrante)**:
  - Daño total infligido y recibido, desglosado **por rival** y **por skill** (`You hit <Target> for X`, `<Attacker> hit you for Y`, `You use <Skill>`).
  - `DPS` en burst, golpe crítico máximo infligido y recibido, `% crit rate` propio vs recibido.
- **Control y Debuffs (Land Rate real)**:
  - Porcentaje real de acierto vs resistencia en debuffs (Stun, Sleep, Root, Anchor, Silence, Fear, Cancel, Bleed, Poison):
    - Propios: `<Target> has resisted your <Skill>` vs aplicación efectiva (`You can feel <Skill>'s effect` / daño+efecto).
    - Recibidos: `You have resisted <Attacker>'s <Skill>` vs debuffs sufridos.
- **Supervivencia y soporte**:
  - `DTPS` (daño recibido por segundo), picos de burst recibidos en ventanas de 3 s.
  - Curación/CP recibida (`You have restored X HP/CP`, `<Healer> has restored your HP by X`).
  - Conteo de kills PvP, muertes y `K/D` por sesión o asedio.
- **Correlación Técnica en PvP/Asedios**:
  - Cruce temporal entre picos de combate PvP y ventanas de `net_telemetry.log` + MangoHud (`RTT`, retransmisiones, `1% low FPS`) para diagnosticar si una muerte coincidió con un pico de latencia o caída de FPS.

### D. Trazas Históricas Granulares (Re-procesables)
Además de los agregados por sesión, la BD SQLite (`data/l2_stats.db`, modo `WAL`) almacena las **trazas crudas estructuradas** para poder recalcular estadísticas nuevas o filtrar cualquier ventana temporal a posteriori:
- **Trazas de red (`net_samples`)**: cada muestra de `ss -tin` (30 s) con `rtt`, `rttvar`, `min_rtt`, `retrans`, `recv_q`, `bytes_sent/recv` (ingerida antes de que `l2_ctl.sh` recorte `net_telemetry.log` a 200 líneas).
- **Trazas de crashes/errores (`crash_traces`)**: código de salida, firma detectada y extracto de `logs/last_run_*.log` / `DXVK` / *Critical Error* para medir estabilidad entre versiones de Wine/parches.
- **Trazas crudas de System Message (`raw_sysmsg_traces`)**: líneas deduplicadas con `ts` y `parsed_ok`, permitiendo mejorar el parser PvE/PvP en el futuro y re-procesar todo el histórico sin perder datos.

---

## 4. Esquema de Base de Datos (`data/l2_stats.db`)

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_sec INTEGER NOT NULL,
    exit_code INTEGER NOT NULL,
    clean_exit INTEGER NOT NULL,          -- 1 = salida limpia, 0 = crash/Running.ini
    mode_tag TEXT DEFAULT 'auto',         -- pve | pvp | siege | olympiad | auto
    avg_rtt REAL,
    p95_rtt REAL,
    min_rtt REAL,
    retransmits INTEGER DEFAULT 0,
    max_recv_q INTEGER DEFAULT 0,
    avg_fps REAL,
    fps_1_low REAL,
    fps_01_low REAL,
    gpu_temp_max REAL
);

CREATE TABLE net_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    rtt REAL,
    rttvar REAL,
    min_rtt REAL,
    retrans INTEGER DEFAULT 0,
    recv_q INTEGER DEFAULT 0,
    send_q INTEGER DEFAULT 0,
    bytes_sent INTEGER DEFAULT 0,
    bytes_recv INTEGER DEFAULT 0
);

CREATE TABLE crash_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    source TEXT NOT NULL,                 -- 'wine_log' | 'dxvk' | 'ue25_critical' | 'coredump'
    exit_code INTEGER,
    signature TEXT,
    excerpt TEXT
);

CREATE TABLE inventory_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    char_key TEXT NOT NULL,               -- nombre de archivo iwo sin .dat
    captured_at TEXT NOT NULL,
    item_ids_json TEXT NOT NULL           -- JSON array de ItemIDs ordenados
);

CREATE TABLE inventory_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    char_key TEXT NOT NULL,
    change_type TEXT NOT NULL,            -- 'added' | 'removed'
    item_id INTEGER NOT NULL,
    item_name TEXT NOT NULL
);

CREATE TABLE raw_sysmsg_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    line_hash TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    parsed_ok INTEGER DEFAULT 0
);

CREATE TABLE combat_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    trace_id INTEGER REFERENCES raw_sysmsg_traces(id),
    ts TEXT NOT NULL,
    scope TEXT NOT NULL,                  -- 'pve' | 'pvp' | 'system'
    event_type TEXT NOT NULL,             -- dmg_out | dmg_in | crit_out | crit_in | heal_in | cp_in | xp_sp | drop | spoil_ok | spoil_fail | debuff_land | debuff_resist | kill | death
    actor TEXT,
    skill TEXT,
    item_name TEXT,
    value INTEGER DEFAULT 0,
    raw_line TEXT
);

CREATE TABLE pvp_encounters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_sec INTEGER NOT NULL,
    opponents_json TEXT NOT NULL,
    dmg_dealt INTEGER DEFAULT 0,
    dmg_taken INTEGER DEFAULT 0,
    max_hit_dealt INTEGER DEFAULT 0,
    max_hit_taken INTEGER DEFAULT 0,
    crits_dealt INTEGER DEFAULT 0,
    hits_dealt INTEGER DEFAULT 0,
    debuffs_landed INTEGER DEFAULT 0,
    debuffs_resisted INTEGER DEFAULT 0,
    kills INTEGER DEFAULT 0,
    deaths INTEGER DEFAULT 0
);

CREATE INDEX idx_net_samples_session_ts ON net_samples(session_id, ts);
CREATE INDEX idx_combat_events_session_scope ON combat_events(session_id, scope, ts);
CREATE INDEX idx_raw_sysmsg_session_hash ON raw_sysmsg_traces(session_id, line_hash);
CREATE INDEX idx_pvp_encounters_session ON pvp_encounters(session_id, started_at);
```

---

## 4.5. Sistema de Reporting Dinámico en HTML (Offline + Live Local)

Para visualizar y explorar las estadísticas de forma interactiva **sin frameworks pesados ni servicios externos** (solo Python 3 estándar + HTML/CSS/JS puro):

1. **Modo Exportación Estática Interactiva (`./scripts/l2_ctl.sh stats report`)**:
   - Genera un único archivo `logs/stats_report.html` auto-contenido (tema oscuro de telemetría) con los datos embebidos como JSON y gráficas interactivas (SVG/Canvas nativo, 100% offline sin CDN obligatorio).
   - **Filtros dinámicos en el navegador**:
     - Rango temporal (`Hoy`, `7 días`, `30 días`, `Todo`), perfil y modo (`l2suda-optimizado`, `l2suda-optimizado-plus`, `--asedio`) y vista (`Resumen`, `Red & FPS`, `PvE / Farm`, `PvP / Asedios`, `Mochila & Trazas`).
   - **Vistas clave**:
     - *KPI Cards*: horas jugadas, estabilidad (`%` salidas limpias), `avgRTT`/`p95`, `FPS 1% low`, `XP/h`, `DPS`, `K/D` PvP.
     - *Gráficas temporales*: serie de `RTT`/`Recv-Q` por sesión, evolución de `FPS`/`frametime`, y curva de daño/XP.
     - *Explorador PvP*: tabla filtrable de encuentros con desglose de daño por rival/skill, `% land rate` de debuffs y correlación con latencia/FPS.
     - *Explorador de Trazas & Mochila*: buscador sobre `crash_traces`, `inventory_diffs` y `raw_sysmsg_traces`.
2. **Modo Reporting Dinámico en Vivo (`./scripts/l2_ctl.sh stats ui`)**:
   - Arranca un micro-servidor local **solo en `127.0.0.1:8765`** (`http.server` de la librería estándar de Python, sin `pip`) que expone endpoints JSON de solo lectura (`/api/summary`, `/api/sessions`, `/api/session/<id>/net`, `/api/pve`, `/api/pvp`, `/api/traces`) directamente sobre `data/l2_stats.db` en modo `WAL`.
   - Permite dejar el dashboard abierto en el navegador (o segundo monitor) con **auto-refresco en vivo** mientras juegas, y cerrarlo con `Ctrl+C` cuando termines.

---

## 5. Diseño del Lector Pasivo de System Messages (Fases 2 y 3)

### Separación estricta (SOLID)
1. **`scripts/l2_sysmsg_parser.py` (Lógica pura, sin X11 ni OCR)**:
   - Recibe líneas de texto plano en inglés (idioma estándar del cliente L2 Sudamérica) y emite objetos tipados `CombatEvent`.
   - Clasifica automáticamente **PvE vs PvP** cruzando el nombre del actor contra el catálogo de NPCs (`npcname-e.dat` cacheado a JSON de solo lectura en memoria): si el objetivo **no** está en `npcname-e.dat`, es un jugador (**PvP**).
   - Incluye deduplicador por ventana deslizante (*sliding-window suffix/prefix overlap*) para reconstruir el flujo continuo de líneas a partir de capturas sucesivas de la caja de chat con scroll.
2. **`scripts/l2_ocr_watcher.py` (Adaptador X11 + OCR, opcional)**:
   - Calibración inicial asistida (`./scripts/l2_ctl.sh stats calibrate`) para guardar las coordenadas relativas `(x, y, w, h)` de la ventana de *System Message* respecto a la ventana de `L2.exe` en `config/stats_roi.local.json`.
   - Preprocesado optimizado para la fuente bitmap/Tahoma de L2: escalado `2x–3x` + separación por canal de brillo/color de mensajes de sistema (evita que el fondo 3D semitransparente ensucie el OCR; recomendable tener fondo de chat oscuro o opaco).
   - Motor OCR enchufable (interfaz `OcrBackend`): `tesseract` (`--psm 6`, sin dependencias GPU) como backend por defecto.
   - Se activa únicamente de forma explícita (`./scripts/l2_ctl.sh run l2suda-optimizado-plus --stats-ocr` o en segundo plano independiente) para mantener 0 overhead cuando no se quiera usar.

---

## 6. Hoja de Ruta Incremental (TDD)

| Fase | Alcance | Entregables y Tests | Criterio de Validación ("Done") |
|---|---|---|---|
| **Fase 1 (MVP — Bloque A)** | Sesiones, Red, Crashes, MangoHud CSV y Diff de `iwo/*.dat` | `scripts/l2_stats.py`, decoder `Ver413` solo lectura para caché de `itemname-e.dat`/`npcname-e.dat`, hook en `cleanup_run()` de `scripts/l2_ctl.sh` (antes del `tail -n 200`), subcomando `./scripts/l2_ctl.sh stats`, `tests/test_stats_core.py`, `data/` en `.gitignore` | `unittest` 100% verde; jugar una sesión real y verificar registro automático en `data/l2_stats.db` + salida legible en `./scripts/l2_ctl.sh stats`. |
| **Fase 2 (Motor PvE + PvP)** | Parser de líneas *System Message*, clasificador NPC vs Player y *Encounter Splitter* PvP | `scripts/l2_sysmsg_parser.py`, `tests/test_sysmsg_parser.py` con fixtures reales de combate PvE, Spoil, Olimpiadas y Asedio (incluyendo tolerancia a pequeños errores de OCR en números/puntuación) | `>98%` de precisión en fixtures PvE/PvP + deduplicación de scroll probada en tests. |
| **Fase 3 (Captura Pasiva X11 + OCR)** | Captura ligera del ROI de *System Messages* en vivo | `scripts/l2_ocr_watcher.py`, comando `stats calibrate`, preprocesado de imagen + `tesseract`, tests con capturas reales recortadas (`tests/test_ocr_pipeline.py`) | Captura en vivo en Oren/Catacumbas/PvP con `<1%` CPU, `0` caída de FPS y eventos guardados en `combat_events` / `pvp_encounters`. |
| **Fase 4 (Reporting HTML Dinámico)** | Dashboard interactivo offline + micro-servidor local en vivo | Generador `logs/stats_report.html` auto-contenido (filtros JS, gráficas SVG/Canvas) + `./scripts/l2_ctl.sh stats ui` (`127.0.0.1:8765`, `http.server` puro sobre SQLite WAL) con vistas de Sesiones, Red/FPS, PvE, PvP y Trazas | `./scripts/l2_ctl.sh stats report` genera HTML interactivo navegable y `stats ui` sirve endpoints JSON en vivo probados con tests unitarios. |

---

## 7. Cómo Retomar en una Sesión Nueva (o tras `/compact`)

Si se abre una conversación nueva con memoria fresca, basta con indicar:

> *"Lee `docs/L2_TELEMETRY_STATS_SPEC.md` y comienza la **Fase 1** aplicando TDD estricto."*

Toda la arquitectura, esquemas SQL, invariantes ban-safe y decisiones de diseño quedan autocontenidas en este documento y registradas en Engram.
