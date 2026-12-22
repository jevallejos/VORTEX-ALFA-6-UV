# Reporte Forense de Cierre — Fase 0H-A (Infraestructura L2 Bybit UTA V5)

- **Proyecto**: `VORTEX-ALFA-6-UV` (`VORTEX-6-HFT-UV`)
- **Fase**: `Fase 0H-A` — Selector Capa 0, Cliente WS RFC 6455, Grabador Horario L2/Trade/Ticker y Auditor Determinista E8
- **Veredicto Ejecutivo**: `PASS / LISTO PARA CAPTURA 7 DIAS`
- **Presupuesto Hipotesis**: `K_HFT = 0` (solo infraestructura de datos virgen; cero estrategias, cero senales, cero simulaciones PnL/backtest, cero Rust/Cargo)
- **Fecha UTC de Cierre**: `2026-12-22T18:09Z` (manifiesto `2026-12-22T18:07:24Z`, bootstrap `2026-12-22T18:07:33Z`, smoke live 90 s cerrado y auditado)

---

## 1. Veredicto Ejecutivo, Alcance, Topologia Multi-Agente e Inventario

### 1.1 Veredicto y Alcance (`K_HFT = 0`)

La **Fase 0H-A** queda cerrada con veredicto **`PASS / LISTO PARA CAPTURA 7 DIAS`**. La infraestructura completa opera exclusivamente sobre **Python 3 biblioteca estandar pura** (`0` dependencias externas, `0` Rust/Cargo bajo el principio `$0.00 primero`), sin implementar senales alfa, modelos predictivos, simulacion de cola FIFO (`Fase 0H-B`) ni evaluacion estadistica `H1..H6` (`Fase 0H-C`).

Los cuatro entregables productivos (`hft_ws_client.py`, `hft_uv_selector.py`, `hft_l2_recorder.py`, `hft_l2_auditor.py`) y la suite adversarial (`test_phase0ha_hft_suite.py`) respetan el limite estricto de `<= 350` lineas fisicas por archivo `.py`, formato UTF-8 sin BOM con saltos LF (`\n`), auditoria AST cero-float en aritmetica financiera/L2, determinismo bit-a-bit `2x SHA-256` y ejecucion verificada en vivo contra Bybit V5 durante 90 segundos (`7` simbolos, `29,819` eventos, `0` libros cruzados, `0` gaps/resyncs, `0` regresiones `ns`/`seq` y `max_abs_drift_e8 = 0`).

### 1.2 Topologia Multi-Agente en 4 Oleadas

| Oleada | Rol / Agente | Archivos Asignados (Propiedad Disjunta) | Responsabilidad Principal |
| :--- | :--- | :--- | :--- |
| **Oleada 0** | **Lead Architect** | `scripts/research/hft_ws_client.py` + parches A1/A2 | Congelacion de contratos E8/JSONL, parches minimos autorizados A1/A2, cliente TLS WS RFC 6455 stdlib (347 L) y `--self-test` |
| **Oleada 1** | **Subagente A** *(Layer 0 Selector Engineer)* | `scripts/research/hft_uv_selector.py` | Selector Capa 0 (compuertas 1–6 en enteros E8/E16) y bootstrap REST (`24` velas 1h + `10` funding) |
| **Oleada 1** | **Subagente B** *(L2 Tape Recorder Engineer)* | `scripts/research/hft_l2_recorder.py` | Grabador horario rotativo `.jsonl.gz` con auto-resync (`RESYNC_SEQ_GAP`), ping 20s y cierre atomico |
| **Oleada 1** | **Subagente C** *(Offline L2 Auditor Engineer)* | `scripts/research/hft_l2_auditor.py` | Auditor determinista offline E8 con reconstruccion L2, estadistica 1s y verificacion `2x SHA-256` |
| **Oleada 2** | **Subagente D** *(Adversarial QA Engineer)* + **Lead** | `tests/test_phase0ha_hft_suite.py` + smoke live 90 s | Suite adversarial (6 familias, oraculo `Fraction`), QA completo (`16/16`), selector live, captura 90 s y `2x` auditoria offline |
| **Oleada 3** | **Subagente E** *(Forensic Technical Scribe)* | `DOCS/PHASE_0HA_HFT_CLOSURE_REPORT.md`, `DOCS/INDEX.md` | Cierre forense con trazabilidad `Formula -> Archivo:Linea` y adicion de `+1` fila oficial en indice |
| **Oleada 4** | **Lead Agent** *(Sign-Off & Higiene Final)* | Verificacion integral final | Verificacion final `unittest` 16/16, `audit_repo_hygiene('.') == ok`, integridad SHA-256 y entrega en consola |

### 1.3 Parches Minimos Autorizados (A1 y A2)

Durante el cierre operativo para permitir la convivencia de la cinta binaria `.jsonl.gz` en `data_local/` y los nuevos modulos dentro del repositorio sin alterar la logica matematica ni de progreso base, el usuario autorizo exactamente dos parches de 1 linea sobre el nucleo base:

1. **Parche A1 (`scripts/research/v6uv_common.py:248`)**: En `audit_repo_hygiene`, exclusion de `"data_local"` junto a `".git"` (`dirnames[:] = sorted(d for d in dirnames if d not in (".git", "data_local"))`) para evitar que los archivos comprimidos `.jsonl.gz` de cinta local disparen falsos positivos en `non_utf8_files`.
2. **Parche A2 (`tests/test_hft_core.py:193`)**: Sustitucion de igualdad exacta de conjuntos por `expected_py.issubset(set(res["py_line_counts"].keys()))` en `test_repo_hygiene`, permitiendo que la bateria base verifique la presencia del nucleo original sin fallar ante la adicion de los modulos de Fase 0H-A.

### 1.4 Inventario Exacto de Archivos y Artefactos

| Ruta | Origen / Estado | Lineas | Bytes | SHA-256 |
| :--- | :--- | ---: | ---: | :--- |
| `scripts/research/v6uv_common.py` | Nucleo Base + Parche A1 (`:248`) | 339 | 13,656 | `73e718749498461510a45dc1ab1f798cc232de3c9941307fba2478d3507d0638` |
| `scripts/research/v6uv_progress.py` | Nucleo Base (intacto) | 114 | 5,910 | `d8cd1604206de8e87df9620da55985ca24be68ddb716c5155fbf018d5d0812d3` |
| `scripts/research/hft_ws_client.py` | Fase 0H-A (Lead, Oleada 0) | 347 | 16,027 | `8aa5c38ea82baa4616914b4a748fad7120f20bc362de22adbbfe152ebf420b9f` |
| `scripts/research/hft_uv_selector.py` | Fase 0H-A (Subagente A) | 344 | 24,180 | `a4bbc9110a6ca421f3d966e2806ed3601b5b5f4eb420d1c5aa778b8f480cccc8` |
| `scripts/research/hft_l2_recorder.py` | Fase 0H-A (Subagente B) | 344 | 18,442 | `67b0217c1a0df0cd2cb1b8dc5243df2e6874f3f540aed3afda5073510f771b94` |
| `scripts/research/hft_l2_auditor.py` | Fase 0H-A (Subagente C) | 342 | 18,429 | `fcaf32b5595056809b798b459419dd57dca7721a73be75014f2979f42919cd28` |
| `tests/test_hft_core.py` | Nucleo Base + Parche A2 (`:193`) | 198 | 9,028 | `41b81032e3b6b9ddb20dad94e7053cc442928a0d3414c0b3ee9bdbde9a77bc7b` |
| `tests/test_phase0ha_hft_suite.py` | Fase 0H-A (Subagente D) | 340 | 26,045 | `63060968e2f0bd6b11c09397f4fde760dd2964127c29b63b37578b8392b19f621` |
| `data_local/l2_tape/session_manifest.json` | Artefacto smoke live (excluido Git) | 243 | 7,569 | `29f3d972d90d4b1482e143c656a22d072ab146bcf8d69edd80b849e7b17215c2` |
| `data_local/l2_tape/bootstrap_context.json` | Artefacto smoke live (excluido Git) | 1,853 | 47,990 | `10b9ea2b9ac606611ebcdd178b40674a496876224fdeec30bd8342b74666b6b9` |
| `data_local/l2_tape/l2_audit_summary.json` | Artefacto smoke live (excluido Git) | 302 | 9,128 | `6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9` |

---

## 2. Auditoria Matematica E8 Capa 0, Protocolo RFC 6455, Esquemas y Trazabilidad

### 2.1 Aritmetica Entera E8/E16 y Separacion de Escalas

Toda la matematica financiera y de microestructura opera con enteros `int` sin punto flotante binario (`float`), redondeo IEEE 754 mitad-al-par (`div_round_half_even`) y verificacion de ida y vuelta en `parse_e8` / `format_e8`:

1. **Escala base `E8 = 100_000_000` (`10^8`)**: Precios (`px_e8`, `mid_px_e8`, `tick_size_e8`), cantidades (`qty_e8`, `qty_step_e8`), nocionales USD (`turnover24h_e8`, `clip_usd_e8`, `depth_*_usd_e8`, `trade_usd_e8`) y porcentajes en puntos base (`bps_e8` = `(num / den) * 10_000 * 10^8`, donde `1 bp = 100_000_000`).
2. **Separacion critica `funding_rate_e8` vs `bps_e8`**: `funding_rate_e8 = parse_e8(raw_rate)` codifica `tasa_decimal * 10^8` directamente (`1 bp = 0.0001 = 10_000` unidades en `funding_rate_e8`; por ejemplo, `-0.0001 -> -10_000`). Por el contrario, `bps_e8` codifica `1 bp = 100_000_000`. Ninguna funcion mezcla ambas escalas.
3. **`walk_book_bps_e8` en escala intermedia E16**: Para simular el llenado de `clip_usd_e8` ($500 = `50_000_000_000` E8) contra niveles ordenados (`ask` ascendente, `bid` descendente), el remanente se escala a `rem_e16 = clip_usd_e8 * E8` y el nocional de cada nivel es `lvl_e16 = px_e8 * qty_e8`. En el nivel parcial marginal se calcula `div_round_half_even(rem_e16, px_e8)` evitando truncamiento sub-E8. Si `rem_e16 > 0` tras agotar todos los niveles (o `filled_qty_e8 <= 0`), la funcion retorna `None` (`UNFILLABLE`). El precio efectivo es `exec_px_e8 = div_e8(clip_usd_e8, filled_qty_e8)` y el deslizamiento en `bps_e8` se mide respecto a `mid_e8`.
4. **`depth_within_bps_usd_e8` en banda de 10 bps**: Suma `total_e16 = sum(px_e8 * qty_e8)` de los niveles con distancia al `mid_e8` `<= 1_000_000_000` (`10` bps) y convierte a USD E8 mediante `div_round_half_even(total_e16, E8)`.

### 2.2 Compuertas Capa 0 (1 a 6)

- **Compuerta 1 (Nativos cripto lineales)**: `contractType == "LinearPerpetual"`, `quoteCoin == "USDT"`, `status == "Trading"`, `symbolType in ("", "innovation")` y `marketRegion == ""` (excluye acciones tokenizadas, materias primas, USDC y mercados regionales).
- **Compuerta 2 (Higiene de contrato)**: Valida `min_notional_e8` y `min_order_usd_e8 = mul_e8(qty_step_e8, last_px_e8)`, exigiendo ambos `<= MAX_MIN_NOTIONAL_E8` (`550_000_000` = `$5.50`).
- **Compuerta 3 (Guardia de tick)**: Exige `tick_size_e8 > 0`, `ticker_mid_e8 > 0` y `compute_tick_bps_e8(tick_size_e8, ticker_mid_e8) <= MAX_TICK_BPS_E8` (`150_000_000` = `1.5` bps).
- **Compuerta 4 (Volumen 24h)**: Exige `turnover24h_e8 >= min_vol_byb_usd_e8` (`20_000_000 * E8` = `$20,000,000`).
- **Compuerta 5 (Guardia de basis y rango 24h)**: Exige `basis_bps_e8` y `range_24h_bps_e8` finitos y validos, con `|basis_bps_e8| <= MAX_BASIS_BPS_E8` (`10_000_000_000` = `100` bps).
- **Compuerta 6 (Profundidad y deslizamiento de libro L2)**: Toma `samples` (`3`) snapshots de `orderbook.50`; rechaza cualquier candidato con libro vacio, cruzado (`best_bid >= best_ask`) o `UNFILLABLE` en `$500`. Calcula `median_e8` sobre las 3 muestras y exige `tick_bps_e8 <= 1.5 bps`, `max(walk_ask_bps_e8, walk_bid_bps_e8) <= max_walk_bps_e8` (`5` bps = `500_000_000`) y `min(depth_ask_10bps, depth_bid_10bps) >= 5 * clip_usd_e8` (`$2,500`). Ordena los candidatos por `(-range_24h_bps_e8, symbol)` tomando hasta `max_uv_symbols`; el ancla `BTCUSDT` se inserta primero con `role = "REGIME_ANCHOR"` y `enforce_gate6 = False`.

### 2.3 Protocolo WebSocket RFC 6455 (`hft_ws_client.py`)

- **Transporte y Handshake**: Socket TCP con `TCP_NODELAY = 1`, envoltura TLS mediante `ssl.create_default_context().wrap_socket` para `wss://`, peticion `HTTP/1.1` con nonce aleatorio de 16 bytes en Base64 y verificacion estricta de estado `101`, cabeceras `Upgrade: websocket`, `Connection: Upgrade` y `Sec-WebSocket-Accept == Base64(SHA-1(key + WS_GUID))`.
- **Framing, Masking y Fragmentacion**: Codificacion de longitudes de carga util en `7-bit` (`<= 125`), `16-bit` (`126`, `!BBH`) y `64-bit` (`127`, `!BBQ`); todo envio cliente->servidor se enmascara con `os.urandom(4)` y XOR `idx & 3`. En recepcion se rechazan bits `RSV` no nulos (`0x70`), se reensamblan tramas fragmentadas (`OP_TEXT`/`OP_BINARY` con `fin=False` + `OP_CONT` hasta `fin=True`) y se atienden tramas de control inline incluso en medio de un mensaje fragmentado (`OP_PING` -> `send_pong(payload)`, `OP_PONG`, `OP_CLOSE` -> eco de codigo `1000`/recibido y `WsClosedError`).
- **Suscripcion por lotes**: `chunk_topics(topics, max_per_msg=9)` respeta el limite de Bybit V5 linear (`<= 10` argumentos por frame `subscribe`; con `7` simbolos = `21` topicos enviados en 3 frames: `9 + 9 + 3`).

### 2.4 Esquemas Exactos `JSONL.GZ`

Los archivos se rotan por simbolo y hora UTC en `data_local/l2_tape/YYYY-MM-DD/HH/{SYMBOL}.jsonl.gz`, serializados en JSON canonico compacto (`sort_keys=True, separators=(",", ":"), ensure_ascii=False`) con salto LF (`\n`):

- **Canal `ob50`** (snapshot `t="s"` o delta `t="d"`):
  `{"a":[[px_e8,qty_e8],...],"b":[[px_e8,qty_e8],...],"ch":"ob50","ex_ms":<int>,"ns":<int>,"seq":<int>,"t":"s"|"d","u":<int>}`
- **Canal `tr`** (`publicTrade`):
  `{"ch":"tr","ex_ms":<int>,"id":<str>,"ns":<int>,"px_e8":<int>,"qty_e8":<int>,"s":"B"|"S"}`
- **Canal `tk`** (`tickers`, modelo disperso preservando `null`):
  `{"ch":"tk","ex_ms":<int>,"fi_h":<int|null>,"fr_e8":<int|null>,"ix_e8":<int|null>,"mk_e8":<int|null>,"nf_ms":<int|null>,"ns":<int>,"t":"s"|"d"}`
  *(Ejemplo real en cinta BTCUSDT delta: `{"ch":"tk","ex_ms":1797962879244,"fi_h":null,"fr_e8":null,"ix_e8":null,"mk_e8":null,"nf_ms":null,"ns":1797962879383288800,"t":"d"}` — preserva `null` explicitamente para no inventar ni borrar estado previo en el auditor.)*
- **Canal `meta`** (ciclo de vida y resincronizacion):
  `{"ch":"meta","detail":<str>,"event":"START"|"STOP"|"RECONNECT"|"RESYNC_SEQ_GAP","ns":<int>}`

### 2.5 Trazabilidad `Formula / Mecanismo -> Archivo:Linea`

| Formula / Mecanismo | Implementacion Exacta | Archivo:Linea |
| :--- | :--- | :--- |
| Escala base `E8` y division mitad-al-par | `E8 = 100_000_000`; `div_round_half_even` con desempate `(quotient & 1) == 1` | `scripts/research/v6uv_common.py:22, 36-50` |
| Parsing E8 y round-trip cero drift | `format_e8`, `parse_e8` via `Decimal`, rechazo de `float`/`bool`/`NaN`, chequeo round-trip | `scripts/research/v6uv_common.py:53-93` |
| Aritmetica `mul_e8`, `div_e8`, `bps_e8`, `median_e8` | Multiplicacion/division escalada E8, `(num*10_000*E8)/den` y mediana entera | `scripts/research/v6uv_common.py:96-119` |
| Escritura atomica LF y auditoria higiene | `write_text_lf`, `write_json_canonical`, `audit_repo_hygiene` (Parche A1 `:248`) | `scripts/research/v6uv_common.py:185-203, 241-284` |
| Constantes de compuertas Capa 0 | `$5.50` min notional, `1.5` bps max tick, `100` bps max basis, `10` bps banda | `scripts/research/hft_uv_selector.py:20` |
| Formulas `mid`, `tick_bps`, `basis_bps`, `range_24h_bps` | `compute_mid_e8`, `compute_tick_bps_e8`, `compute_basis_bps_e8`, `compute_range_24h_bps_e8` | `scripts/research/hft_uv_selector.py:23-40` |
| Deslizamiento de libro `walk_book_bps_e8` (E16) | Escala `rem_e16 = clip_usd_e8 * E8`, consumo por nivel, retorno `None` si `rem_e16 > 0` | `scripts/research/hft_uv_selector.py:48-64` |
| Profundidad `depth_within_bps_usd_e8` y evaluador snapshot | Suma `px_e8 * qty_e8` dentro de `10` bps -> E8; deteccion `crossed`/`unfillable` | `scripts/research/hft_uv_selector.py:67-98` |
| Escala `funding_rate_e8` y compuertas 1–5 | `parse_e8(fundingRate)` (1 bp = 10,000 E8); filtros nativo/contrato/tick/vol/basis (`_eval_gates_1_to_5`) | `scripts/research/hft_uv_selector.py:133, 137-154` |
| Compuerta 6 (mediana 3x OB50), ranking y bootstrap | `_build_symbol_entry`, `select_universe_offline`, `run_live_selector` (`walk_max <= 5 bps`, `min_depth >= 5*clip`, `24` klines + `10` fh) | `scripts/research/hft_uv_selector.py:166-229, 254-293` |
| Clave RFC 6455, masking y framing 7/16/64-bit | `compute_accept_key`, `_apply_mask`, `encode_frame` (`!BB`/`!BBH`/`!BBQ`), `chunk_topics(9)` | `scripts/research/hft_ws_client.py:25-54` |
| Handshake TLS, control frames y fragmentacion | `HftWsClient.connect`, `_try_pop_frame`, `_fill_buffer`, `recv_text`, `close` | `scripts/research/hft_ws_client.py:79-125, 149-267` |
| Reloj monotono nanosegundo y rotacion horaria gzip | `now_ns()` sin salto NTP; `HourlyTapeWriter` (`YYYY-MM-DD/HH/{SYM}.jsonl.gz`) | `scripts/research/hft_l2_recorder.py:24-66` |
| Deteccion de gaps OB50 y auto-resuscripcion | `parse_ob50_message` (`u==1` o `snapshot`, gap -> `RESYNC_SEQ_GAP`), `_process_ws_message` | `scripts/research/hft_l2_recorder.py:69-86, 163-190` |
| Parsers `publicTrade` y `tickers` disperso + bucle live | `parse_trade_message`, `parse_ticker_message` (`null`), `record_live` (ping 20s, flush 5s, stale 45s) | `scripts/research/hft_l2_recorder.py:89-118, 203-280` |
| Reconstruccion de libro y estadistica 1s entera | `_apply_book` (borrado en `qty<=0`), `_compute_1s_stats` (`rv_1s_sum_e8`, `bv_1s_proxy_e8`) | `scripts/research/hft_l2_auditor.py:81-107` |
| Auditoria de simbolo y proyeccion global `2x SHA-256` | `_audit_symbol` (`crossed`, `microprice`, `tk_state`, `ns`/`seq`), `audit_tape` (`projected_day/7d`) | `scripts/research/hft_l2_auditor.py:110-273` |

---

## 3. Resultados Reales del Selector Capa 0 (Bybit V5 Live)

Ejecutado el `2026-12-22T18:07:24Z` contra Bybit V5 (`https://api.bybit.com`) con `--max-uv-symbols 6 --anchor-symbol BTCUSDT --min-vol-byb-usd 20000000 --clip-usd 500 --max-walk-bps 5 --samples 3`.

### 3.1 Embudo de Filtrado Capa 0 y Contexto Bootstrap

| Etapa del Embudo | Conteo | Criterio Aplicado |
| :--- | ---: | :--- |
| `total_linear_instruments` | 945 | Universo total paginado `/v5/market/instruments-info?category=linear` |
| `pass_gate1_native_crypto` | 503 | `LinearPerpetual`, `USDT`, `Trading`, `symbolType in ("", "innovation")`, `marketRegion == ""` |
| `pass_gate2_contract_hygiene` | 498 | `min_notional_e8 <= $5.50` y `min_order_usd_e8 <= $5.50` |
| `pass_gate3_tick_guard` | 95 | `tick_bps_e8 <= 1.5 bps` |
| `pass_gate4_turnover_24h` | 10 | `turnover24h_e8 >= $20,000,000` |
| `pass_gate5_basis_guard` | 9 | `|basis_bps_e8| <= 100 bps` y rango 24h valido |
| `pass_gate6_book_depth` | 6 | Mediana de 3x OB50 con `walk_max <= 5 bps` y `min_depth_10bps >= $2,500` *(nota: `BTCUSDT` no paso Compuerta 2 por `qty_step * last_px = $45.05 > $5.50`, y se incorpora incondicionalmente como `REGIME_ANCHOR` via `--anchor-symbol BTCUSDT` con `_extract_anchor_fields` y `enforce_gate6=False`)* |
| `selected_uv_count` / `selected_total` | **6 / 7** | `6` `UV_CANDIDATE` + `1` `REGIME_ANCHOR` (`BTCUSDT`) -> `21` topicos WebSocket |

En `data_local/l2_tape/bootstrap_context.json` (`created_utc = 2026-12-22T18:07:33Z`) se persistieron exactamente **`24` velas 1h** (`ts_ms` `1797879600000..1797962400000`) y **`10` registros historicos de funding** para cada uno de los `7` simbolos (`HOMEUSDT` y `ENAUSDT` con intervalo de `240` min; `BTCUSDT`, `HYPEUSDT`, `LINKUSDT`, `XRPUSDT`, `BNBUSDT` con intervalo de `480` min).

### 3.2 Universo Seleccionado (`BTCUSDT` Ancla + 6 Pares Ultra-Volatiles)

| Simbolo | Rol | `last_px` (USD) | `turnover24h` (USD) | `range_24h_bps` | `Tick_bps` | `walk_ask_bps` ($500) | `walk_bid_bps` ($500) | `min_depth_10bps_usd` | `basis_bps` | `fr_e8` (`fi_min`) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BTCUSDT` | `REGIME_ANCHOR` | 45,054.10 | 4,264,887,396.65 | 329.4477 | 0.0222 | 0.0120 | 0.0130 | $519,424.08 | -4.6434 | 3,258 (`480m`) |
| `HOMEUSDT` | `UV_CANDIDATE` | 0.006945 | 171,389,100.23 | 3,225.9327 | 1.4382 | 4.1148 | 1.4382 | $3,146.79 | -14.3678 | -14,039 (`240m`) |
| `ENAUSDT` | `UV_CANDIDATE` | 0.11515 | 42,175,346.34 | 667.1633 | 0.8684 | 0.8944 | 0.4342 | $70,591.69 | -10.4103 | 3,167 (`240m`) |
| `HYPEUSDT` | `UV_CANDIDATE` | 64.452 | 118,478,367.34 | 473.1613 | 0.1551 | 0.0776 | 0.2081 | $206,500.72 | -6.3573 | 10,000 (`480m`) |
| `LINKUSDT` | `UV_CANDIDATE` | 7.483 | 24,210,237.25 | 376.6183 | 1.3363 | 0.6681 | 1.1725 | $81,295.44 | -8.0118 | 1,692 (`480m`) |
| `XRPUSDT` | `UV_CANDIDATE` | 0.7374 | 183,058,013.35 | 337.4683 | 1.3568 | 0.6784 | 0.6784 | $407,904.66 | -4.0672 | 10,000 (`480m`) |
| `BNBUSDT` | `UV_CANDIDATE` | 440.45 | 22,498,349.78 | 300.6405 | 0.2271 | 0.1135 | 0.1136 | $87,680.07 | -3.6313 | 10,000 (`480m`) |

*(Nota: los valores mostrados en tabla corresponden a la representacion decimal exacta de los campos `*_e8` registrados en `data_local/l2_tape/session_manifest.json`; por ejemplo, `HOMEUSDT` `walk_ask_bps_e8 = 411481188` -> `4.11481188` bps, dentro del limite `5.0` bps, y `min_depth_10bps_usd_e8 = 314679185000` -> `$3,146.79185`, por encima del piso `$2,500`.)*

---

## 4. Resultados del Smoke Live de 90 Segundos (`l2_audit_summary.json`)

### 4.1 Resumen Global, Proyeccion de Disco y Determinismo `2x SHA-256`

El smoke live en `data_local/l2_tape/2026-12-22/18/` capturo `7` archivos `.jsonl.gz` durante exactamente **`90.00000000` s** (`first_ns = 1797962878055288800`, `last_ns = 1797962968055288800`):

- **Eventos Totales**: `29,819` (`331.32222222` msg/s) distribuidos en `ob50_snap = 7`, `ob50_delta = 20,809`, `total_trades = 5,209` (`57.87777778` trades/s; volumen nocional `total_trade_usd = $3,661,364.12215`), `tickers_snap = 7`, `tickers_delta = 3,773`, `meta_events = 14` (`START` + `STOP` por simbolo).
- **Integridad de Cinta**: `crossed_book_count = 0`, `resync_gaps = 0`, `reconnects = 0`, `ns_regressions = 0`, `seq_regressions = 0`, `max_abs_drift_e8 = 0`.
- **Tamano y Proyeccion (7 simbolos del smoke)**:
  - Tamano comprimido observado (`90` s): **`1,123,583` bytes** (`1.124` MB / `1.072` MiB).
  - Proyeccion diaria (`projected_day_bytes`): **`1,078,639,680` B/dia** (`~1.079` GB/dia | `1.005` GiB/dia).
  - Proyeccion semanal (`projected_7d_bytes`): **`7,550,477,760` B/7d** (`~7.550` GB/7d | `7.032` GiB/7d).
  - **Escalado orientativo a 11 simbolos** (`--max-uv-symbols 10` + `BTCUSDT`, factor lineal `11/7` asumiendo tasa media equivalente): `~1.695` GB/dia y `~11.865` GB/7d.
- **Verificacion `2x SHA-256` sobre `l2_audit_summary.json`**:
  - `SHA256_RUN1 = 6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9`
  - `SHA256_RUN2 = 6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9`
  - Coincidencia bit-a-bit entre corrida 1, corrida 2 y archivo en disco.

### 4.2 Desglose por Simbolo — Trafico, Canales y Almacenamiento

| Simbolo | Rol | `compressed_bytes` | `total_events` | `ob50_snap` | `ob50_delta` | `trades` | `tickers_snap` | `tickers_delta` | `meta` | `msg/s` | `trades/s` | `trade_usd` ($) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BTCUSDT` | `REGIME_ANCHOR` | 229,889 | 6,648 | 1 | 3,520 | 2,328 | 1 | 796 | 2 | 73.8667 | 25.8667 | 3,153,395.45 |
| `HOMEUSDT` | `UV_CANDIDATE` | 406,519 | 6,741 | 1 | 4,204 | 1,821 | 1 | 712 | 2 | 74.9000 | 20.2333 | 86,886.04 |
| `ENAUSDT` | `UV_CANDIDATE` | 75,461 | 2,601 | 1 | 1,970 | 259 | 1 | 368 | 2 | 28.9000 | 2.8778 | 52,702.31 |
| `HYPEUSDT` | `UV_CANDIDATE` | 147,913 | 4,075 | 1 | 3,228 | 317 | 1 | 526 | 2 | 45.2778 | 3.5222 | 75,498.23 |
| `LINKUSDT` | `UV_CANDIDATE` | 48,159 | 1,787 | 1 | 1,297 | 135 | 1 | 351 | 2 | 19.8556 | 1.5000 | 21,905.01 |
| `XRPUSDT` | `UV_CANDIDATE` | 128,920 | 4,211 | 1 | 3,213 | 304 | 1 | 690 | 2 | 46.7889 | 3.3778 | 265,619.43 |
| `BNBUSDT` | `UV_CANDIDATE` | 86,722 | 3,756 | 1 | 3,377 | 45 | 1 | 330 | 2 | 41.7333 | 0.5000 | 5,357.65 |
| **Total Global** | `7 simbolos` | **1,123,583** | **29,819** | **7** | **20,809** | **5,209** | **7** | **3,773** | **14** | **331.3222** | **57.8778** | **3,661,364.12** |

### 4.3 Desglose por Simbolo — Microestructura L2, Calidad e Integridad

Todos los simbolos registraron `crossed_book_count = 0`, `resync_gaps = 0`, `reconnects = 0`, `ns_regressions = 0`, `seq_regressions = 0`, `max_abs_drift_e8 = 0` y `med_spread_ticks = 1.00000000`:

| Simbolo | `med_spread_bps` | `med_walk_ask_bps` | `med_walk_bid_bps` | `med_min_depth_10bps_usd` | `tick_ok_ratio` | `basis_ok_ratio` | `microprice_range_bps` | `sec_bars_1s` | `med_abs_ret_1s_bps` | `rv_1s_sum` | `bv_1s_proxy` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BTCUSDT` | 0.02221208 | 0.01021277 | 0.01020400 | $469,487.25 | 1.0000 | 1.0000 | 10.69799394 | 90 | 0.00000000 | 69.06023750 | 23.47825393 |
| `HOMEUSDT` | 1.44980065 | 2.56931340 | 2.57467274 | $2,774.77 | 1.0000 | 1.0000 | 62.13509026 | 90 | 2.88787813 | 2,650.18883348 | 1,576.92960133 |
| `ENAUSDT` | 0.86816860 | 0.43408430 | 0.43408430 | $50,544.23 | 1.0000 | 1.0000 | 15.23515261 | 90 | 0.00000000 | 76.15316830 | 16.58177032 |
| `HYPEUSDT` | 0.15526865 | 0.09767052 | 0.07764657 | $204,763.85 | 1.0000 | 1.0000 | 7.65988379 | 90 | 0.00000000 | 54.81660950 | 19.83903734 |
| `LINKUSDT` | 1.33663035 | 0.66831518 | 0.66849388 | $77,185.01 | 1.0000 | 1.0000 | 8.63664148 | 88 | 0.00000000 | 39.30287125 | 1.78634193 |
| `XRPUSDT` | 1.35804984 | 0.67902492 | 0.67902492 | $427,492.99 | 1.0000 | 1.0000 | 9.78067361 | 90 | 0.00000000 | 57.17129307 | 5.53415096 |
| `BNBUSDT` | 0.22715657 | 0.11358095 | 0.11359146 | $97,001.34 | 1.0000 | 1.0000 | 6.42017465 | 90 | 0.00000000 | 22.90929515 | 3.66327605 |

---

## 5. Evidencia Cruda QA (Reproducida en Cierre)

Todas las validaciones tecnicas fueron ejecutadas directamente con `python -B` sobre los artefactos finales sin contaminar el repositorio con `__pycache__` o `.pyc`:

### 5.1 Compilacion a Directorio Temporal (`py_compile` 8/8 PASS)

```text
PY_COMPILE_OK 8
```

Compilados en `tempfile.TemporaryDirectory()`: `v6uv_common.py`, `v6uv_progress.py`, `hft_ws_client.py`, `hft_uv_selector.py`, `hft_l2_recorder.py`, `hft_l2_auditor.py`, `test_hft_core.py`, `test_phase0ha_hft_suite.py`.

### 5.2 Auto-Pruebas Offline (`4x --self-test` PASS)

```text
{"checks": ["rfc6455_handshake", "7bit_16bit", "fragmented_plus_ping", "timeout_none", "pong", "close", "chunk_topics"], "self_test": "PASS"}
{"funnel": {"pass_gate1_native_crypto": 11, "pass_gate2_contract_hygiene": 8, "pass_gate3_tick_guard": 7, "pass_gate4_turnover_24h": 6, "pass_gate5_basis_guard": 5, "pass_gate6_book_depth": 3, "selected_total": 3, "selected_uv_count": 2, "total_linear_instruments": 12}, "max_abs_drift_e8": 0, "self_test": "PASS"}
{"checks": ["ob50_snap_delta_u1_gap", "trade_e8", "ticker_sparse_null", "hourly_gzip_rotation", "lazy_selector"], "max_abs_drift_e8": 0, "self_test": "PASS"}
{"max_abs_drift_e8": 0, "self_test": "PASS", "sha256": "08715b59900adbbb1daf465d3c72a2ddab4aa68cf7bc31ea9279f7b92e8b8173"}
```

### 5.3 Bateria `unittest` Completa (16/16 OK)

```text
python -B -m unittest -v tests/test_hft_core.py tests/test_phase0ha_hft_suite.py
...
----------------------------------------------------------------------
Ran 16 tests in 0.239s

OK
```

Cobertura verificada: `6` tests en `tests/test_hft_core.py` (aritmetica E8 contra `Fraction`, rechazo de `float`/`NaN`/`Inf`, `ProgressBar`, AST cero-float e higiene) + `10` tests en `tests/test_phase0ha_hft_suite.py` (oraculo `Fraction` Capa 0 y compuertas 1–6, cliente RFC 6455 contra servidor mock local, reconstruccion OB50/resync/tickers dispersos, rotacion medianoche UTC `.jsonl.gz`, determinismo multi-hora `2x SHA-256`, AST cero-float y cero tickers hardcodeados).

### 5.4 Auditoria AST Cero-Float, `2x SHA-256` e Higiene del Repositorio

```text
AST scripts/research/hft_uv_selector.py float_calls=0 float_lits=0 div_ops=0 banned=[]
AST scripts/research/hft_l2_recorder.py float_calls=0 float_lits=0 div_ops=0 banned=[]
AST scripts/research/hft_l2_auditor.py float_calls=0 float_lits=0 div_ops=0 banned=[]
AST scripts/research/v6uv_progress.py float_calls=0 float_lits=0 div_ops=0 banned=[]
AUDIT_2X s1=6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9 s2=6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9 orig=6c6054e8c7e8fe42bade910dd09bcc67d6c34669a2d0ab580484addcb85bf0b9 match=True
HYGIENE {"bom_files": [], "crlf_files": [], "non_utf8_files": [], "ok": true, "oversized_py_files": {}, "py_line_counts": {"scripts/research/hft_l2_auditor.py": 342, "scripts/research/hft_l2_recorder.py": 344, "scripts/research/hft_uv_selector.py": 344, "scripts/research/hft_ws_client.py": 347, "scripts/research/v6uv_common.py": 339, "scripts/research/v6uv_progress.py": 114, "tests/test_hft_core.py": 198, "tests/test_phase0ha_hft_suite.py": 340}, "pyc_files": [], "pycache_dirs": []}
```

---

## 6. Limitaciones Residuales y Comandos Exactos para Captura de 7 Dias

### 6.1 Limitaciones Residuales Conocidas

1. **Alcance estricto `K_HFT = 0`**: No existen aun el simulador de cola FIFO (`Fase 0H-B`), senales alfa ni validacion estadistica `H1..H6` (`Fase 0H-C`).
2. **Ventana live de 90 s previa a la cinta continua**: El smoke test live valido conectividad estable en una sola hora UTC (`2026-12-22/18`) con `0` reconexiones ni gaps y con `--max-uv-symbols 6`; la rotacion horaria continua de 168 horas y la recuperacion en vivo ante caidas de socket (`RECONNECT`) o desfase de secuencia (`RESYNC_SEQ_GAP`) quedan probadas en suite offline y sujetas a observacion durante los 7 dias reales.
3. **Dependencia de red publica Bybit V5 y capacidad de disco para 11 simbolos**: El selector depende de conectividad REST/WSS hacia `api.bybit.com` / `stream.bybit.com`. Al subir a `--max-uv-symbols 10` (`11` simbolos totales con `BTCUSDT`), el almacenamiento semanal proyectado escalaria aproximadamente de `~7.55` GB a `~11.9` GB si 10 pares UV superan las compuertas 1–6 en el instante de arranque.
4. **Anclaje de reloj monotono local**: `now_ns()` ancla `base_wall_ns` al arranque y progresa con `time.monotonic_ns()` para evitar saltos NTP negativos; cualquier deriva reloj local frente a tiempo real durante 7 dias se preserva acotada frente a `ex_ms` del exchange, pero no se reajusta retroactivamente sobre `ns`.

### 6.2 Comandos Exactos PowerShell (`python -B`) para Captura Continua de 7 Dias

Ejecutar desde `D:\Desarrollo\VORTEX-ALFA-6-UV` en Windows PowerShell 5.1 (`--duration-sec 604800`, `--max-uv-symbols 10`, `--anchor-symbol BTCUSDT`):

```powershell
# 1. (Opcional) Limpiar cinta smoke previa si se desea directorio virgen para la captura de 7 dias
Remove-Item -Recurse -Force data_local\l2_tape -ErrorAction SilentlyContinue

# 2. Ejecutar Selector Capa 0 live (10 UV max + ancla BTCUSDT) y generar manifest + bootstrap
python -B scripts/research/hft_uv_selector.py --out-dir data_local/l2_tape --max-uv-symbols 10 --anchor-symbol BTCUSDT --min-vol-byb-usd 20000000 --clip-usd 500 --max-walk-bps 5 --samples 3
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. Iniciar grabador L2 continuo durante 7 dias (604800 s) sobre el manifest generado
python -B scripts/research/hft_l2_recorder.py --out-dir data_local/l2_tape --duration-sec 604800 --max-uv-symbols 10 --anchor-symbol BTCUSDT
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# Alternativa en un solo comando (seleccion + grabacion concatenada):
# python -B scripts/research/hft_l2_recorder.py --out-dir data_local/l2_tape --duration-sec 604800 --max-uv-symbols 10 --anchor-symbol BTCUSDT --select-first

# 4. Al finalizar los 7 dias, auditar cinta offline y verificar determinismo 2x SHA-256
python -B scripts/research/hft_l2_auditor.py --tape-dir data_local/l2_tape --out data_local/l2_tape/l2_audit_summary.json
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python -B scripts/research/hft_l2_auditor.py --tape-dir data_local/l2_tape --out data_local/l2_tape/l2_audit_summary_verify.json
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-FileHash -Algorithm SHA256 data_local/l2_tape/l2_audit_summary.json, data_local/l2_tape/l2_audit_summary_verify.json
```
