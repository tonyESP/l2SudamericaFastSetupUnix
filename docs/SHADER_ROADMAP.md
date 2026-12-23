# Hoja de ruta de shaders propios (l2fx) — L2 Linux Core

Estado a **2026-12-22**. Documento de arranque para la siguiente sesión de trabajo gráfico.
Resume el A/B in-game de la Fase D, la investigación de 5 subagentes y el plan acordado.
Producción **no** cambia hasta que un efecto gane en el A/B in-game del usuario.

---

## 1. Estado actual (qué hay y qué funciona)

| Pieza | Estado | Dónde |
|---|---|---|
| Cadena de producción | `mxao:smaa:deband:lut:dls` (sin cambios) | `config/vkBasalt.conf.template` |
| Shader propio `l2ws` (nitidez solo mundo, por depth) | Funciona; **se conserva** como herramienta, no está en producción | `config/l2fx/l2_world_sharpen.fx`, `tests/test_world_sharpen.py` |
| A/B en caliente con flechas | **Verificado in-game** (32-bit, >30 min estable, sin errores) | `tools/patches/vkbasalt-ab-variants.patch`, `tests/test_vkbasalt_variants.py` |
| Config A/B | ↑ `effects` (producción) · ↓ `effects2` (producción con MXAO de 24 muestras `mxaoab`, herramienta; 2026-12-23) · ← `effects3` (sonda `l2dp`) · → todo off. Cada tecla admite lista `:` (`Up:XF86Launch5`…`Right:XF86Launch8`): flecha para el jugador + tecla de reserva para el script | `config/vkBasalt.ab.conf.template` |
| Lanzar en modo A/B | `./scripts/l2_ctl.sh run l2suda-optimizado-plus --ab` | `scripts/l2_ctl.sh` |
| Compilación offline de `.fx` | `./scripts/build_fxc.sh` → `tools/vkbasalt/fxc/fxc` | `scripts/fxc/fxc.cpp` |
| Capa vkBasalt 32/64-bit | Recompiladas con ambos parches; anterior en `<lib>.prev`; sello `<lib>.patches-sha256` | `scripts/setup_vkbasalt.sh` |

| Bucle de capturas automático | `./scripts/ab_capture.py --scene <nombre> [--shots 3]` → `captures/ab/<fecha>_<escena>/` (`0_off`, `1_prod`, `2_l2ws`, `3_sin-dls` + `manifest.json`) | `scripts/ab_capture.py`, `tests/test_ab_capture.py` |

Bucle automático (2026-12-22): el usuario aparca el personaje (sin moverse, sitio seguro) con el cliente lanzado con `--ab`; el script pulsa **solo** las teclas de reserva `XF86Launch5..8` (L2 las ignora; vkBasalt lee el estado global del teclado), confirma cada cambio en el log de la capa (`effect variant N` / `effects off`), captura la ventana `Lineage II` directamente con `XGetImage` (sin barra de título ni escritorio, aunque esté tapada; ~0.4 s por captura) y siempre vuelve al modo 1. Nunca envía input de juego ni requiere credenciales. Verificado de punta a punta con `vkcube` (`--window-id`); con L2 falta la primera tanda real (requiere relanzar con `--ab` para cargar la capa con teclas múltiples).

Notas operativas:
- El usuario juega con el perfil **`l2suda-optimizado-plus`**.
- Con la config de producción solo responde `Right`; las flechas ↑↓← solo se leen si la config declara `effects2`.
- Las flechas se leen globalmente (XQueryKeymap): también al escribir en el chat.
- Los parámetros de un efecto son **globales por nombre**: dos variantes no pueden usar el mismo `.fx` con valores distintos. Sí se pueden cambiar `L2WS_*` en la config A/B sin afectar a `dls`.
- Para añadir un efecto nuevo al A/B: ponerlo en `effects2`/`effects3` de `config/vkBasalt.ab.conf.template` y mantener el test anti-deriva (`tests/test_vkbasalt_variants.py`: el resto de claves debe ser idéntico a producción).

## 2. Resultado del A/B de la Fase D (`dls` vs `l2ws`)

4 escenas (Gludio interior, Forest of the Dead, puente y plaza de Giran), capturas del mismo frame en los 4 modos.
Métrica: detalle = media de |Y − media 3×3| por región, relativo a efectos OFF.

| Región | `l2ws` vs `dls` |
|---|---|
| Media/larga distancia (roca, valla, edificios lejanos) | **+5 % … +28 %** |
| Cerca (suelo, hierba, personaje) | igual |
| HUD (barras, minimapa, ventana de tienda) | idéntico (Δ medio 0.01/255) |
| Carteles de tienda / nombres NPC | +0.4 % / +2 % (no se endurecen) |
| GPU (MangoHud, plaza de Giran) | igual (39–40 %; OFF = 23 %) |

**Veredicto del usuario: no percibe diferencia entre ↑ (`dls`) y ↓ (`l2ws`).**
Lección: el detalle de alta frecuencia medido **no predice** lo perceptible (1080p a ~70 cm ≈ 40–44 px/grado; un sharpen de 1 px está en el límite de resolución y el enmascaramiento de textura lo oculta).
→ Priorizar efectos de **baja frecuencia / gran área** (atmósfera, bloom, luz) y medir con métricas perceptuales.

Descartado 2026-12-22 con la sonda `l2dp` (0 píxeles en la franja). Antes pendiente de verificar en `l2ws` (sospecha de la investigación): el umbral de cielo `L2WS_SKY_DEPTH 0.9999` podría clasificar terreno muy lejano como cielo (las montañas con niebla salieron idénticas en `dls` y `l2ws`). Comprobar con `L2WS_DEBUG = 1`; si se confirma, usar `d >= 1.0` (valor de limpieza exacto).

## 3. Capacidades reales de vkBasalt 0.3.2.10 (auditoría de código)

Rutas en `tools/vkbasalt/src/src/`.

| Característica | ¿Soportado? |
|---|---|
| `source` = timer / frametime / framecount / date / random / pingpong | Sí, se actualizan cada frame (`reshade_uniforms.cpp`) |
| `source` = key / mousebutton / mousepoint | **No** (siempre 0, TODO) → no hay toggles dentro del shader |
| Uniform **con inicializador** | Se convierte en *spec constant* fijada desde el `.conf`, aunque tenga `source` |
| Formatos de textura | r8, r16f, r32f, rg8, rg16(f), rg32f, rgba8, rgba16(f), rgba32f. **Evitar rgb10a2** (R/B intercambiados) |
| Tamaños relativos (`BUFFER_WIDTH/2`) y `MipLevels` | Sí; mips generados por blit tras **cada** pase que escribe la textura |
| Persistencia entre frames | **Sí**: una sola imagen por textura → EMA/acumulación/temporal posibles. Contenido inicial indefinido; todo se reinicia al recrear el swapchain |
| ClearRenderTargets / BlendEnable / SRGBWriteEnable / MRT (≤ 8) | Sí |
| Varias `technique` por archivo | **No** (solo la primera) |
| Compute / storage / atomics | **No** |
| tex2Dfetch / tex2Dlod / tex2Dgather / tex2Dsize | Sí |
| Depth | Crudo (sin linealizar, sin macros `RESHADE_DEPTH_*`). Primera imagen depth 1-sample que crea la app |

Trampas:
- `reshade-shaders/Shaders/ReShade.fxh` define por defecto `RESHADE_DEPTH_INPUT_IS_REVERSED 1` y `FAR_PLANE 1000`. **Nuestro Z es estándar**: cualquier shader de terceros que use `ReShade::GetLinearizedDepth` necesita `#define RESHADE_DEPTH_INPUT_IS_REVERSED 0` antes del include.
- Cada efecto de la cadena reserva imágenes intermedias a pantalla completa por imagen del swapchain + stencil → **mejor un `.fx` propio multipase que muchos efectos sueltos**.
- Contenido inicial de texturas persistentes = basura: resetear si NaN o en los primeros frames.

## 4. Linealizar la profundidad sin conocer near/far

Con Z de D3D9: `1/z = 1/n − d·(1/n − 1/f)` → 1/z es lineal en d. Si n ≪ f:

```
z / z_edge ≈ (1 − d_edge) / (1 − d)
```

Basta medir **una vez** `1 − d` en el borde del pop-in (límite `Terrain=8`) con un modo debug y expresar la niebla como fracción de esa distancia. UE2 documenta `ZoneInfo.DistanceFogStart/End` = 3000/8000 uu por defecto; near/far reales de L2 no verificados.

**Medido 2026-12-22** con la sonda `l2dp` (A/B ←, `scripts/depth_probe.py`, capturas en `captures/ab/`):

| Escena | Lo más lejano visible | `1 − d` (p0.1 % del mundo) |
|---|---|---|
| Plaza de ciudad (edificios) | tejado del fondo | 1.66e-3 |
| Giran, plaza GM Shop | montaña tras la tienda | 7.2e-4 |
| Giran, explanada del templo | montaña a la izquierda | 5.7e-4 |
| **Primeval Isle, campo abierto** | **cresta de montañas en el horizonte** | **4.85e-4** (cresta 4.86–5.06e-4 en todas las columnas; histograma cortado en seco) |

→ `AP_EDGE_1MD ≈ 4.8e-4` (valor inicial; ajustable en el A/B). Por la relación de §4, el personaje (`1 − d ≈ 3.3e-2`) está a ~1/70 de la distancia del borde. HUD = depth 0 y cielo = 1.0 exacto confirmados en las 4 escenas; **0 píxeles** en la franja `0.9999 ≤ d < 1` → el umbral de cielo de `l2ws` no da falsos positivos (sospecha descartada).
Riesgo abierto: si el borde real del terreno estuviera más lejos que estas montañas, la niebla completa en 0.90–1.0 de `z_edge` las borraría. Validar a ojo en el A/B y, si pasa, subir `AP_EDGE_1MD`/`AP_MAX` en lugar de fundir del todo.

## 5. Ranking de efectos (por impacto perceptible)

| # | Efecto | Impacto | Coste est. (T1200, 1080p) | Riesgo MMO | Origen |
|---|---|---|---|---|---|
| 1 | **Atmósfera**: perspectiva aérea + realce de cielo + desaturación por distancia (1 pase) | Alto; además **oculta el pop-in** | ~0.1 ms | Nombres/carteles lejanos lavados | Propio |
| 2 | **Bloom con máscara HUD** | Medio-alto | ~0.3–0.5 ms | Bloom + glow nativo; legibilidad PvP | Propio (refs MIT) |
| 3 | **Fake GI** (rebote de color en sombras) | Medio-alto | ~0.5 ms | Solapa con MXAO (desactivar su AO) | Glamarye (MIT) |
| 4 | Local contrast / clarity | Medio | 0.3–0.6 ms | Halos | CShade (BSD-3) |
| ✗ | Godrays desde cielo brillante | **Descartado 2026-12-22** (§6.4) con 9 capturas reales: velo, sin haces | — | Velo/neblina en vez de haces | Propio (Mitchell 2007) |
| ✗ | DoF, aberración cromática, film grain, SSR | Negativo / alto riesgo | — | — | Descartados para jugar |

Ventaja diferencial: la máscara **HUD = depth 0 exacto** y **cielo = depth 1** permite niebla/bloom/realce de cielo sin ensuciar la UI (motivo por el que nadie los usa en MMOs). **Ojo**: carteles de tienda y nombres flotantes **sí escriben depth** → protegerlos aparte (luma alta / saturados / rango 3×3 alto = firma de texto).

No existe una escena pública de presets ReShade para Lineage 2 (búsqueda en Nexus, ModDB, reshade.me). Críticas en otros MMOs: bloom sumado al glow nativo, desaturación excesiva, niebla/DoF que estropean la UI.

### Licencias

| Usables (se pueden commitear) | No usables (solo descarga local, nunca en el repo) |
|---|---|
| Glamarye Fast Effects (MIT), prod80 (MIT), OtisFX (MIT salvo PandaFX), AcerolaFX (MIT), CShade (BSD-3) | qUINT, iMMERSE, RTGI (all rights reserved), Pilzprinz GodRays (licencia propia), CLAHE LocalContrast (CC BY-SA 3.0), Bloom de Ioxa (sin licencia) |

Preferencia: escribir nuestros propios `.fx` a partir de técnicas publicadas (papers), como `l2ws`.

## 6. Diseños propuestos

### 6.1 `l2_atmos.fx` (prioridad 1)

Orden en cadena: `mxao:smaa:l2atmos:deband:lut:<sharpen>` (deband limpia los gradientes nuevos; la LUT tiñe igual la niebla).

- Modelo Hoffman-Preetham simplificado en luz lineal: `L = L0·T + Lin·(1 − T)`, `T = exp(−σ·k·s²)` con extinción **por canal** (σ ≈ 0.75/1.0/1.35: lo lejano pierde rojo y vira a frío) + desaturación algo más temprana que el tinte.
- `s` = distancia relativa `rel(d) = AP_EDGE_1MD / (1 − d)` normalizada entre `AP_START` y `AP_FULL`.
- Fundido **completo** en la franja 0.90–1.0 de `z_edge` → el recorte de terreno desaparece en el color del horizonte (oculta el pop-in). Fuera de esa franja la niebla se limita a `AP_MAX`.
- Color de niebla **automático**: reducción a 1/16 de resolución de los píxeles de cielo (más peso cerca del horizonte) + banda lejana del mundo → mip superior → EMA en textura 1×1 persistente (ping-pong Stat/Prev, `α = 1 − exp(−frametime/τ)`). Sin cielo visible → mezclar hacia `AP_DEFAULT`.
- Evitar doble niebla: si la banda lejana tiene poca varianza de luma (zona ya brumosa), bajar la densidad.
- HUD (`d ≤ 1e-6`) y cielo (`d ≥ 1.0`) intactos; carteles/nombres protegidos.
- Conflicto con `l2ws`: afila lejos justo donde la niebla quita contraste → bajar `L2WS_FAR_STRENGTH` o escalarlo por `(1 − fog)`.
- Parámetros iniciales: `AP_EDGE_1MD` = **medir**; `AP_START 0.30`, `AP_FULL 0.97`, `AP_DENSITY 1.6`, `AP_MAX 0.65`, `AP_DESAT 0.35`, `AP_TAU 0.6 s`, `AP_NATIVE_STD 0.04`, `AP_DEFAULT lin(0.62, 0.68, 0.75)`. Modo `AP_DEBUG`.
- Realce de cielo (en el mismo `.fx`): gradiente/saturación/contraste solo donde `d ≥ 1.0`, glow suave en el horizonte.

### 6.2 `l2_bloom.fx` (prioridad 2)

Orden: `MXAO → SMAA → l2bloom → deband → LUT → sharpen`.

- P0 prefiltro a 960×540 RGBA16F: downsample 13-tap (Jimenez 2014) + promedio de Karis (anti-fireflies), linealizar (`c^2.2`) + Reinhard inverso (`L/(1−L+ε)`, L ≤ 0.97), umbral *soft knee* (T = 2.0 HDR ≈ 0.67 LDR, K = 0.5), umbral **relativo** al entorno (`L − 1.5·L_avg16`) para que no brillen paredes blancas.
- Máscara HUD en la emisión: `min(depth)` del bloque; si ≤ 1e-6 no emite. Composición solo donde `d > 1e-6` (el bloom no se derrama sobre el HUD).
- P1-5 downsample dual Kawase hasta 30 px; P6-10 upsample tent 3×3 aditivo; P11 composición `lin += bloom·I·(d > 1e-6)`.
- Parámetros iniciales: `L2B_THRESHOLD 2.0`, `L2B_KNEE 0.5`, `L2B_INTENSITY 0.08` (≤ 0.1 para no lavar contraste), 5 niveles, `L2B_DEBUG`.
- Godrays opcionales (`L2B_RAYS 0`): fuente = cielo con luma > 0.8 a 1/4; centroide ponderado `max(0, luma − 0.85)^4` en pase 1×1 (con EMA gracias a la persistencia); 48 muestras radiales, decay 0.96; atenuar por confianza y cerca de los bordes.

**Implementado (2026-12-22, `config/l2fx/l2_bloom.fx`, modelo `scripts/bloom_model.py`, A/B ↓)** — el diseño de arriba cambió tras cuatro vistas previas offline con capturas reales:
- Prefiltro con Karis descartado: hundía ~90 % de la energía de una farola de 5 px. La emisión se decide sobre **medias de bloques 4×4** (pirámide 1/4 → 1/128): los nombres flotantes, carteles y mensajes en pantalla escriben depth, pero sus trazos de 1–2 px se diluyen con el fondo y no brillan (con emisión por píxel, cada nombre tenía un halo de neón).
- Umbral 6 en pseudo-HDR (sRGB ≈ 240) y rodilla 0.25: con 2.0 brillaban la tela blanca y la piel.
- **Color de la fuente, energía del pseudo-HDR**: el pseudo-HDR por canal inflaba el canal recortado y volvía naranja el halo de una luz blanca cálida.
- **Fuentes neutras al 20 %** (`L2B_NEUTRAL`, rampa de croma lineal 0.50→0.80): la piel quemada de las enanas (255,255,218) tiene el mismo color que el núcleo de una llama; lo que distingue al fuego es el naranja saturado que lo rodea (croma ≈ 0.98).
- **Cielo al 15 %** (`L2B_SKY`): un cielo de atardecer emitiendo entero velaba todo el encuadre, el mismo fallo por el que perdió `l2atmos`.
- `resize(BOX)` de PIL en imágenes float pierde la energía con escalas no exactas (45→22): el modelo usa `reduce(2)`.
- Resultado de la vista previa: 0.4–2.7 % de píxeles cambiados (> 2/255) por escena; brillan antorchas, braseros y luces navideñas.
- **A/B in-game (Goddard, dos rondas): aprobado → producción.** +6..7/255 junto a las antorchas, 0 en suelo/HUD/nombres; GPU ≈ 1.5× el modelo cerca de la llama (filtros 13-tap/tent frente a box). Sin fuego (Eva, plaza de Giran) no actúa. Pendiente: coste en ms con una medida limpia.

### 6.3 Glamarye Fast Effects — solo Fake GI (prioridad 3)

MIT, github.com/rj200/Glamarye_Fast_Effects_for_ReShade. Desactivar su AO, FXAA y sharpen (ya tenemos MXAO, SMAA, DLS). Requiere `#define RESHADE_DEPTH_INPUT_IS_REVERSED 0`. Verificar primero que compila con `./scripts/build_fxc.sh`.

**Implementado (2026-12-22) como shader propio `l2gi`** (`config/l2fx/l2_gi.fx`, modelo `scripts/gi_model.py`, `tests/test_gi.py`), no Glamarye: la vista previa con capturas reales mostró que un desenfoque de pantalla plano (la idea de Glamarye) tiñe de oliva el cuero de un enano por el árbol que tiene metros detrás, y que un relleno con el color del entorno agrisa materiales oscuros. Diseño resultante:
- Pirámide 1/16, 1/32, 1/64 de color lineal + log-profundidad `-ln(1-d)` (solo mundo: HUD y cielo ni aportan ni se tocan), *gather* bilateral 2×2 por nivel con gaussiana en log z (`L2G_SIGMA 0.35`): la luz solo rebota entre superficies a distancia parecida. 2×2 *taps* = mismo aspecto que 3×3 (0.1/255) con 24 lecturas en vez de 54 (la T1200 es justa). MRT (color + Z en un pase): vkBasalt lo soporta.
- Sangrado: píxel × croma del entorno (±50 %), luma conservada, fuerza `L2G_BLEED × (1 − luma/luma_entorno)`; cada canal queda entre el croma propio y el del entorno. Un tinte relativo a la media de la escena (primer intento) volvía magenta un objeto gris grande sobre césped.
- Relleno `L2G_FILL 0.12` solo en sombras profundas (ratio 0.45→0.10) con el tono propio (luz indirecta × albedo); solo el negro puro (< 0.03× entorno) toma el tono del entorno. La sombra-blob bajo un monstruo pasa de agujero negro a oliva.
- Riesgo conocido: suaviza algo las sombras de contacto (contrarresta en parte a MXAO), visible en el templo de Goddard en el modelo.
- **Resultado in-game (2026-12-22, aprobado, en producción)**: campo (sombra del enano sobre césped +4.8/+3.1/+0.5, oliva y translúcida; césped al sol ±0.3), lago (agua lejos ±0.4, orilla −0.6/−0.6/−2.3), templo de Einhasad (+0.5..1.4 en sombras, contacto intacto). Coste: GPU% MangoHud estable ~+2 puntos, 60 FPS. Durante ese A/B, ↓ era producción sin `l2gi` (hoy ↓ es MXAO de 24 muestras).
- **Coste medido con `scripts/ab_cost.py`** (nvidia-smi, 5 ciclos intercalados, campo, T1200 normalizado a 2100 MHz): sin efectos 1.90 ms/frame; cadena sin GI (mxao, smaa, l2bloom, deband, lut, dls) +2.99 ± 0.10 ms; `l2gi` +0.83 ± 0.07 ms; total con todo 5.71 ms de 16.7 ms a 60 FPS.
- **Giran lleno** (mismo método, 5 ciclos): limitado por CPU a ~31–33 FPS (CSV de MangoHud en la misma posición). Reescalado a 31.6 ms/frame: sin efectos ~4.4 ms, cadena +2.0 ms, `l2gi` +0.6 ms → GPU ~7 ms de 31.6 (≈78 % ociosa): los efectos no pueden bajar FPS ahí; el límite es CPU (T1/T2 en `PENDING_TASKS.md`). Ojo: `ab_cost.py` normaliza a `--fps` (60): con FPS reales menores, pasar `--fps` o reescalar.

### 6.4 God rays `l2rays` — descartado con capturas reales (2026-12-22)

- **v1 (descartada)**: sol = centroide de luminancia del cielo y todo el cielo emitiendo. Sobre una cúpula casi plana (luma p50 ≈ p95: campo 184/193, afueras 184/192) el *radial blur* da un velo, no haces (mismo fallo que `l2atmos`). Hojas en `captures/ab/2026-12-22_rays_spike*.png`.
- **El sol existe** (copias descifradas en memoria, cliente intacto): `skylevel.unr` (Ver111) define `NSun0` = **luz direccional** (`bDirectional`, `bSunAffect`, pitch −5944 ≈ 33° de elevación; la que proyecta las sombras) y `SkyZoneInfo0` con un **lens flare** de 9 elementos (offsets −0.12…0.6, escalas 0.3…3.0); los 4 primeros, alrededor del sol, son el mismo objeto (casi seguro `Sun01`). `l2_skies.utx` (Ver121) → `Sun01` DXT5 128² aditivo: núcleo a 255 (Ø 14/128 texels ≥ 250, Ø 35/128 ≥ 128) y estrella cálida; `Flare01..07` muy tenues (luma máx. 7–28/255). En las 14 capturas no hay sol: estaba fuera de cuadro.
- **v2 (spike, prometedor)**: emisión solo de la mancha solar (bloques 16×16 de cielo con luma lineal > max(mediana + 0.25, 0.80), tope 0.95 para cielos de atardecer, cobertura de cielo ≥ 0.15); posición = centroide; sin sol → no-op. Máscara fina **a resolución completa** reducida a 1/4 (los huecos de 1–3 px entre hojas sobreviven), limitada a un halo de 0.22× la altura; *radial blur* de 48 pasos. Resultado con soles sintéticos: arco del templo = cuña de luz creíble; copas = halo y haces cerca del sol, débiles más abajo; **sin velo fuera del halo**. Exposición útil entre 0.9 y 2.0 (2.0 quema el cielo del arco).
- **Falsos positivos**: 0/14 con bloques de 16 (pico 0.68 frente a 0.80). Con bloques de 8 o 4 se disparan con las **espirales de los árboles de Navidad** y los textos flotantes (aditivos, sin depth, sobre `d == 1`): Giran, templo, fuego. Si el sol resulta pequeño en pantalla hará falta un test de forma (compacto e isótropo frente a trazo).
- **Capturas reales de noche (2026-12-22, Schuttgart / War-Torn Plains, `captures/ab/*luna*`)**: la luna se dibuja **dentro del cielo** (`d == 1`, ningún píxel brillante del mundo fuera del cielo), es enorme (Ø ≈ 600 px a 1080p) y su brillo **varía** entre capturas (máx. 255 frente a 161) → el umbral absoluto no la ve; con umbral relativo (≥ 4× mediana del cielo y ≥ mediana + 0.15) se detecta en las 3 escenas con luna, el centroide cae en su centro y las estrellas (1–2 px) no molestan; HUD bit-exacto. Pero ese umbral da un **falso positivo** en el templo de Einhasad (`gi-1`: mediana de "cielo" 0.04 por zonas oscuras con `d == 1`; el cielo diurno del arco pasa por "sol") → hace falta contraste **local** (bloque frente al anillo de cielo vecino), no contra la mediana global. Visualmente, sin oclusor sobre la fuente solo sale un **halo** (invisible a exposición 0.9, suave a 2.5) que en parte ya da `l2bloom`; el valor diferencial de `l2rays` son los haces recortados, aún sin ver con datos reales.
- **Veredicto con la luna (captura `luna-ladera`, ladera y árbol junto al disco)**: detección perfecta, pero el resultado visual **empeora** la imagen: a exposición 1.2 toda la ladera recibe un velo gris lechoso (la noche pierde contraste) y el árbol no da haces visibles; a 2.5, peor. La luna es un disco enorme y uniforme: como fuente, su *radial blur* vuelve a ser un velo. **De noche, `l2rays` no debe actuar** (si se retoma, excluir la luna). Confirmado con la mejor geometría posible (`luna-castillo`: luna recortada por agujas y tejados cónicos): ni a exposición 4.0 aparece una cuña oscura tras las agujas; el mapa de diferencias es un brillo radial liso. Causa física: la luna ocupa ~600 px (casi 1/3 del campo de visión) y una fuente tan grande borra la sombra de cada oclusor en su penumbra. El núcleo de `Sun01` es pequeño (Ø 14/128 del sprite), así que el sol sigue siendo candidato. Única prueba restante, y decisiva: **sol bajo** (amanecer/atardecer del juego) detrás de árboles, cuyo núcleo `Sun01` es pequeño; si tampoco da haces nítidos, se descarta definitivamente.
- **Amanecer y día reales (`captures/ab/*sol-*`, `amanecer-1`, jardín del castillo de Aden)**: con el sol justo bajo el borde de la muralla, el detector lo sitúa bien, pero el resultado es un brillo cálido en el borde **más velo** sobre la torre y la muralla (el rojo profundo se agrisa); ningún haz. El **cielo de L2 ya trae rayos pintados** alrededor del resplandor solar. El **lens flare se dibuja como overlay sobre la geometría** (el anillo cruza el suelo y la torre) y aparece aunque el disco esté tapado; además las **flores y la decoración del primer plano no escriben depth** (la sonda ve el cielo o la muralla tras ellas), así que la profundidad no sirve para saber si el sol está ocluido.
- **Veredicto**: en 9 escenas reales (4 con luna, 3 de amanecer/día y 2 de control) ningún haz, siempre halo o velo; el motor ya cubre el aspecto (rayos en la textura del cielo y flare con estrella `Sun01`). **Descartado.** Reabrir solo si aparece una fuente compacta visible tras un oclusor sólido que dé haces claros en una captura `--ab`; en ese caso, excluir la luna y usar contraste local para detectar.
- **Incógnitas que solo resuelve una captura** (`--ab` con la sonda `l2dp` en la variante 3): (1) si el flare se dibuja dentro del cielo (`d == 1`) o como overlay; (2) si el motor lo oculta cuando hay oclusores; (3) su tamaño en pantalla.

## 7. Medición perceptual (herramienta pendiente)

Disponible en la máquina: Python 3.12 + PIL 10.2 (`ImageCms`, `ImageMath`, `ImageChops`), GStreamer `avvideocompare` (SSIM global). **No**: numpy, scipy, opencv, ffmpeg, ImageMagick, butteraugli, ssimulacra2.
Limitaciones de PIL: `BoxBlur`/`GaussianBlur`/`Kernel` fallan en modo "F"; `ImageCms` sRGB→Lab cuantiza a 8 bits (demasiado grueso para ΔE ≈ 1).

Propuesta `scripts/ab_metrics.py` (PIL puro, con tests unittest; vectores de Sharma 2005 para ΔE00):
- Por región (HUD / cerca / lejos, por recorte fijo o máscara):
  - SSIM de Y en bloques 8×8 (imágenes integrales) → p5 y media.
  - S-CIELAB: desenfoque gaussiano σ ≈ 1 px + ΔE2000 → % de píxeles con ΔE00 > 2.
- Veredicto: **perceptible** si SSIM p5 < 0.97 o > 1 % de píxeles con ΔE00 > 2; **igual** si SSIM medio > 0.995 y < 0.1 % con ΔE00 > 1; si no, zona gris (mirarlo a ojo).
- **Calibrar** con el par `dls`/`l2ws` de hoy (debe salir "igual" o zona gris).
- Artefactos: halo (overshoot de B fuera de [min, max] 3×3 de A en bordes, p99 > 3/255), ruido (σ_B/σ_A > 1.25 en zonas planas), banding (histograma de saltos entre vecinos), texto HUD (gradiente de bordes B/A > 1.10 = regresión; ΔE00 ≈ 0 exigido en HUD).
- Si algún día hay numpy: NVIDIA ꟻLIP (`pip flip-evaluator`, BSD-3) con `--ppd 42` como métrica principal (modela justo la comparación alternando imágenes).

Flujo de capturas: preferir `scripts/ab_capture.py` (varias capturas por modo, etiquetadas). Flujo manual alternativo: el usuario guarda capturas con `ImprPant` en `~/Imágenes/` y dice "mira las N últimas"; orden convenido de pulsación → ↑ ← ↓ (off, prod, sin nitidez, variante 2). Verificar el orden por firma: OFF = otro color medio (sin LUT/MXAO); "sin nitidez" = menor detalle con el color de producción.

## 8. Plan de la próxima sesión

> Backlog general (rendimiento, estabilidad, red, proyectos): [`PENDING_TASKS.md`](PENDING_TASKS.md). Recomendado: diagnóstico de rendimiento (T1) antes de añadir efectos.

0. **Primera tanda real del bucle**: relanzar con `--ab`, aparcar en Giran y en campo abierto, `./scripts/ab_capture.py --scene ...`.
0b. **Medición in-game (usuario, ~5 min)**: añadir un modo debug que pinte `1 − d` (o reutilizar `L2WS_DEBUG`), lanzar con `--ab`, mirar el borde del pop-in en campo abierto y en Giran → fijar `AP_EDGE_1MD`. De paso, comprobar el umbral de cielo de `l2ws`.
1. **`scripts/ab_metrics.py`** (TDD) y calibración con las capturas de hoy (ver §9).
2. **`config/l2fx/l2_atmos.fx`** (TDD: estructura, máscaras HUD/cielo, compila con fxc, anti-deriva de la config A/B) → A/B: ↑ prod, ↓ atmos, ← `l2ws`.
3. **`l2_bloom.fx`** con máscara HUD.
4. **Glamarye Fake GI** con corrección de depth.

Reglas: TDD; producción solo cambia tras ganar el A/B in-game del usuario; un `.fx` multipase mejor que muchos efectos; documentar en `AGENTS.md`.

## 9. Datos de referencia de hoy

Capturas copiadas (scratchpad de sesión, puede borrarse; originales en `~/Imágenes/`, 2026-12-22):
- 11:26:16–56: Gludio/escaleras (→ ↑ ← ↓)
- 11:31:15–37: Forest of the Dead (→ ↑ ← ↓)
- 11:38:13–34: puente Giran (sin OFF: `l2ws`, `dls`, sin nitidez, `l2ws`)
- 11:39:42–11:40:09: plaza de Giran (→ ↑ ← ↓)

## 10. Fuentes

- Hoffman & Preetham, GDC 2002: https://drivers.amd.com/developer/gdc/GDC02_HoffmanPreetham.pdf
- UE2 ZoneInfo (DistanceFog): https://wiki.beyondunreal.com/UE2:ZoneInfo
- Jimenez, CoD AW post-processing 2014: https://www.iryoku.com/next-generation-post-processing-in-call-of-duty-advanced-warfare
- Bjørge, dual Kawase, SIGGRAPH 2015: https://community.arm.com/cfs-file/__key/communityserver-blogs-components-weblogfiles/00-00-00-20-66/siggraph2015_2D00_mmg_2D00_marius_2D00_notes.pdf
- Mitchell, GPU Gems 3 cap. 13: https://developer.nvidia.com/gpugems/gpugems3/part-ii-light-and-shadows/chapter-13-volumetric-light-scattering-post-process
- Glamarye: https://github.com/rj200/Glamarye_Fast_Effects_for_ReShade · prod80: https://github.com/prod80/prod80-ReShade-Repository · OtisFX: https://github.com/FransBouma/OtisFX · AcerolaFX: https://github.com/GarrettGunnell/AcerolaFX · CShade: https://papadanku.github.io/CShade
- NVIDIA ꟻLIP: https://github.com/NVlabs/flip · Ihrke et al. 2009 (preferencia de sharpening): https://people.mpi-inf.mpg.de/alumni/d4/2010/kaleigh/Ihrke2009_spie.pdf
