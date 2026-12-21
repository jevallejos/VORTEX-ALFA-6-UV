# VORTEX-ALFA-6-UV — Reporte Forense de Cierre de Fase 0A

**Fecha de cierre (UTC):** `2026-12-21`  
**Presupuesto estadístico consumido:** `K = 0` (`M_cum_v6uv = 0`)  
**Veredicto final:** **PASS** (Infraestructura determinista E8, censo Bybit V5/L50, colector Binance 1h resiliente, auditoría offline 2x SHA-256 y suite adversarial verificados al 100%).

---

## Sección 1: Veredicto Ejecutivo, Alcance (`K = 0`, `M_cum_v6uv = 0`), Topología Multi-Agente e Inventario Exacto de Archivos

### 1.1 Veredicto Ejecutivo y Contratos de Alcance

La Fase 0A de **VORTEX-ALFA-6-UV** establece exclusivamente la infraestructura determinista de recolección histórica, censo de liquidez real L5/L50 y auditoría forense offline bajo estricto aislamiento en `D:\Desarrollo\VORTEX-ALFA-6-UV`.

- **Presupuesto estadístico `K = 0` (`M_cum_v6uv = 0`):** Cero estrategias evaluadas, cero simulaciones de PnL, cero backtests y cero pruebas de hipótesis (`audit_summary.json`: `k_budget_used = 0`, `m_cum_v6uv = 0`, `descriptive_1h_windows.descriptive_only = true`).
- **Protocolo `$0.00` primero:** Todo el código productivo y de verificación emplea **Python 3 stdlib puro** ejecutado con `python -B` (`PYTHONDONTWRITEBYTECODE`), cero dependencias `pip` de terceros, cero Rust/Cargo en esta fase y `0` directorios `__pycache__`.
- **Contabilidad exacta en punto fijo E8 (`10^8`):** Todos los precios, volúmenes, turnovers, tasas de funding, profundidades USD y slippages en bps se parsean con `decimal.Decimal` (`ROUND_HALF_EVEN`) hacia enteros `int` escalados por `10^8`, con prohibición verificada por AST de llamadas `float()` en funciones monetarias y de libro, exigiendo `max_abs_drift_e8 == 0`.
- **Higiene canónica de archivos:** Codificación UTF-8 sin BOM, fin de línea LF puro (`\n`, cero `\r`), escrituras atómicas vía archivos `.tmp` + `os.replace`, y límite estricto de `<= 350` líneas físicas por archivo `.py` (máximo observado: `347` líneas).

### 1.2 Topología Multi-Agente por Ondas

La construcción y verificación de la Fase 0A se ejecutó en cuatro ondas secuenciales/paralelas (atribución por archivo de los Subagentes A–D en Onda 1 inferida a partir de la topología de ondas y las marcas temporales UTC observadas en disco):

| Onda | Rol / Agente | Ventana UTC observada | Alcance y entregables |
| :--- | :--- | :--- | :--- |
| **Onda 0** | **Agent 0** (Coordinador / Núcleo Común) | `2026-12-21T02:19:58Z` – `02:20:36Z` | Inicialización del repositorio (`.gitignore`, `README.md`) y biblioteca compartida E8/HTTP/IO/Higiene (`scripts/research/v6uv_common.py`). |
| **Onda 1** | **Subagent A** (Colector Bybit V5) | `2026-12-21T02:28:14Z` | Censo multi-estado de instrumentos Bybit V5, selector dinámico sin listas manuales y descarga paginada 8 series (`scripts/research/bybit_v5_collector.py`). |
| **Onda 1** | **Subagent B** (Colector Binance 1h) | `2026-12-21T02:26:05Z` | Descarga idempotente de klines 1h en Binance USD-M Futures y degradación limpia ante `HTTP 451`/`403`/red (`scripts/research/binance_fapi_collector.py`). |
| **Onda 1** | **Subagent C** (Censo L5/L50) | `2026-12-21T02:27:46Z` | Censo multi-muestra L5/L50 y simulador exacto walking-the-book con acumulador E16 (`scripts/research/l5_orderbook_census.py`). |
| **Onda 1** | **Subagent D** (Auditor Forense) | `2026-12-21T02:28:51Z` | Auditoría 100% offline y determinista de integridad, deriva E8, sesgo de supervivencia, L5/M1 y conteo descriptivo `1h` (`scripts/research/dataset_auditor.py`). |
| **Onda 2** | **Subagent E** (QA Adversarial / Red-Team) + **Agent 0** | `2026-12-21T02:34:04Z` – `02:40:xxZ` | Suite independiente con oráculo racional `fractions.Fraction` y chequeo AST (`tests/test_phase0a_suite.py`); ejecución de `py_compile`, 5x `--self-test`, `unittest`, smoke pull live 14d (`task-58`, `5m26s`) y verificación 2x SHA-256. |
| **Onda 3** | **Subagent F** (Escriba Técnico Forense) | `2026-12-21T02:41:05Z`+ | Redacción de `DOCS/PHASE_0A_CLOSURE_REPORT.md` e índice oficial `DOCS/INDEX.md` bajo firewall estricto de escritura exclusiva. |

### 1.3 Inventario Exacto de Archivos del Repositorio y Artefactos Locales

#### Archivos versionables del repositorio

| Ruta | Onda | Responsable | Líneas físicas | Bytes | SHA-256 |
| :--- | :---: | :--- | :---: | :---: | :--- |
| `.gitignore` | Onda 0 | Agent 0 | 15 | 237 | `7c3a8f032fd667b48d762204bb3645083c6ccfadc262816bf9cd3b263f9c02d2` |
| `README.md` | Onda 0 | Agent 0 | 58 | 5,491 | `d97117dd1824aecf115df7369d69246062872199e13160514e6586d5b22df382` |
| `scripts/research/v6uv_common.py` | Onda 0 | Agent 0 | 339 | 13,636 | `68f65728c288313f9b4cfe461fb1a87b00e6602b99071a504414ea77444da796` |
| `scripts/research/bybit_v5_collector.py` | Onda 1 | Subagent A *(inf.)* | 345 | 20,183 | `beac65d83c81e083587e6de15db433446d358de242f7f940c533e6759b2d249d` |
| `scripts/research/binance_fapi_collector.py` | Onda 1 | Subagent B *(inf.)* | 337 | 17,669 | `1457bd3280df4ea4d01056adcd277e12ff6e59211d9a3bc06bd05b5213d60a89` |
| `scripts/research/l5_orderbook_census.py` | Onda 1 | Subagent C *(inf.)* | 331 | 20,691 | `21860269e179ad98a4e37e1d18f0b2d0cc4978e032fcc07b9384f0af84ee057e` |
| `scripts/research/dataset_auditor.py` | Onda 1 | Subagent D *(inf.)* | 347 | 24,334 | `9bf3306c0a6a348b5427d4789c6b2299bb10a5cacc3c1da933e7ea2f1a720496` |
| `tests/test_phase0a_suite.py` | Onda 2 | Subagent E | 333 | 23,225 | `1f74f6f42b31f8c910868a0e3733a9a9faad2eb36f1c1b5c88102afa3c09350f` |

#### Artefactos locales generados en el Smoke Pull de 14 días (ignorados por `.gitignore` en `data_local/`)

| Ruta local (gitignored) | Líneas físicas | Bytes | SHA-256 / Contenido |
| :--- | :---: | :---: | :--- |
| `data_local/audit_summary.json` | 2,177 | 66,812 | `92b93325bc4beb4761e3a84cce8cb54ecaf5f7363b23ddd67a20e0cc69971744` |
| `data_local/census/download_manifest.json` | 1,288 | 37,644 | `32d9acac7195500013a8269b3ebe738c92b7e9046cbc546fe6d7dfc6cbc165d3` |
| `data_local/census/bybit_instruments_snapshot.json` | 135,844 | 3,809,279 | `49d3d0e0ef409becbb6baa04f1ee5be5db6de1e7ac046245bf4c66f4b85b77ef` |
| `data_local/census/binance_status.json` | 47 | 875 | `94ac0a7103937a8e6ad17edadf7d8bbeee1d44c315b028b757a55ce1df97f0a9` |
| `data_local/census/l5_census_report.json` | 3,413 | 99,951 | `007e3f122eb80a3a66e92d7c9d7ec42c91f07a55b8f71fc67b790c3bf9151ec8` |
| `data_local/census/l5_census_table.csv` | 31 | 7,690 | `70b13a2cfa704137be4cf503626829c4c8a8421f92aa9f29cb400015ed827f95` |
| `data_local/{9 carpetas de series}/*.jsonl` | 94,949 filas totales | — | 90 archivos JSONL (10 símbolos x 9 series: 8 Bybit + 1 Binance) |

---

## Sección 2: Auditoría Matemática E8 y Contratos de Datos

### 2.1 Aritmética Exacta en Punto Fijo E8 (`E8 = 10^8`)

Toda magnitud numérica monetaria o porcentual se representa como entero `int` en escala `E8 = 100_000_000` (`DEC_E8 = Decimal(100_000_000)`), rechazando explícitamente entradas `bool`, `float`, `None`, cadenas vacías o valores no finitos (`NaN`, `sNaN`, `Inf`).

1. **`parse_e8(raw_str, strict=False)`:**
   $$\text{val}_{\text{E8}} = \text{int}\!\left(\text{quantize}\!\left(\text{Decimal}(\text{text}) \times 10^8,\; \text{1},\; \text{ROUND\_HALF\_EVEN}\right)\right)$$
   Con precisión de contexto `max(50, len(text) + 20)`, validación `dec.is_finite()`, rechazo si `strict=True` y `scaled != rounded`, y comprobación obligatoria de ida y vuelta `Decimal(format_e8(val)) * 10^8 == Decimal(val)`.

2. **`div_round_half_even(num, den)`:**
   Dados enteros $n, d \in \mathbb{Z}$ ($d \ne 0$, normalizando $d < 0 \implies (-n, -d)$), sea $s = \operatorname{sgn}(n)$, $q, r = \operatorname{divmod}(|n|, d)$:
   $$\operatorname{div\_half\_even}(n, d) = s \cdot \begin{cases} q + 1 & \text{si } 2r > d \;\lor\; (2r = d \land (q \bmod 2) = 1), \\ q & \text{en otro caso.} \end{cases}$$

3. **Operadores escalados (`mul_e8`, `div_e8`, `bps_e8`, `median_e8`):**
   - Multiplicación E8: $\operatorname{mul\_e8}(a, b) = \operatorname{div\_half\_even}(a \cdot b,\; 10^8)$
   - División E8: $\operatorname{div\_e8}(\text{num}, \text{den}) = \operatorname{div\_half\_even}(\text{num} \cdot 10^8,\; \text{den})$
   - Puntos base E8 (`1 bp = 10^8`): $\operatorname{bps\_e8}(\text{num}, \text{den}) = \operatorname{div\_half\_even}(\text{num} \cdot 10{,}000 \cdot 10^8,\; \text{den})$
   - Mediana E8 sobre lista ordenada $v_0 \le \dots \le v_{m-1}$: $v_{\lfloor m/2 \rfloor}$ si $m$ es impar, o $\operatorname{div\_half\_even}(v_{m/2 - 1} + v_{m/2},\; 2)$ si $m$ es par (`None` si $m = 0$).

### 2.2 Simulador Walking-the-Book Exacto (Acumulador E16) y Métricas de Libro L5/L50

Para cada snapshot de libro L50, los asks se ordenan ascendentemente por precio ($p > 0, q > 0$) y los bids descendentemente:

- **Midpoint y Spread:**
  $$\text{mid}_{\text{E8}} = \operatorname{div\_half\_even}(\text{best\_bid}_{\text{E8}} + \text{best\_ask}_{\text{E8}},\; 2), \qquad \text{spread\_bps}_{\text{E8}} = \operatorname{bps\_e8}(\text{best\_ask}_{\text{E8}} - \text{best\_bid}_{\text{E8}},\; \text{mid}_{\text{E8}})$$
- **Profundidad L1 / L5 y Mínimo Bid/Ask:**
  $$\text{bid\_l5}_{\text{E8}} = \sum_{j=0}^{\min(5, |B|)-1} \operatorname{mul\_e8}(p_j^B, q_j^B), \quad \text{ask\_l5}_{\text{E8}} = \sum_{j=0}^{\min(5, |A|)-1} \operatorname{mul\_e8}(p_j^A, q_j^A), \quad \text{min\_l5\_usd}_{\text{E8}} = \min(\text{bid\_l5}_{\text{E8}}, \text{ask\_l5}_{\text{E8}})$$
- **Simulación `simulate_walk_book` para tier objetivo $T \in \{100, 200, 500, 1000, 2000\}$ USD (`target_usd_e8` $= T \cdot 10^8$):**
  Se recorre cada nivel $(p_{\text{E8}}, q_{\text{E8}})$ calculando $\text{lvl\_usd}_{\text{E8}} = \operatorname{mul\_e8}(p_{\text{E8}}, q_{\text{E8}})$ mientras el remanente $\text{rem} > 0$:
  - Si $\text{lvl\_usd}_{\text{E8}} \le \text{rem}$: $\text{filled\_usd}_{\text{E8}} \mathrel{+}= \text{lvl\_usd}_{\text{E8}}$, $\text{total\_qty}_{\text{E16}} \mathrel{+}= q_{\text{E8}} \cdot 10^8$, $\text{rem} \mathrel{-}= \text{lvl\_usd}_{\text{E8}}$.
  - Si $\text{lvl\_usd}_{\text{E8}} > \text{rem}$ (relleno parcial del nivel): $\text{total\_qty}_{\text{E16}} \mathrel{+}= \operatorname{div\_half\_even}(\text{rem} \cdot 10^{16},\; p_{\text{E8}})$, $\text{filled\_usd}_{\text{E8}} \mathrel{+}= \text{rem}$, $\text{rem} \leftarrow 0$.
  - Si al agotar los 50 niveles persiste $\text{rem} > 0$ o $\text{total\_qty}_{\text{E16}} \le 0$, la muestra retorna estado **`UNFILLABLE_L50`** (`slippage_bps_e8 = null`, `vwap_e8 = null`).
  - Si se completa el relleno:
    $$\text{vwap}_{\text{E8}} = \operatorname{div\_half\_even}\!\left(\text{filled\_usd}_{\text{E8}} \cdot 10^{16},\; \text{total\_qty}_{\text{E16}}\right)$$
    $$\Delta_{\text{E8}} = \begin{cases} \text{vwap}_{\text{E8}} - \text{mid}_{\text{E8}} & \text{si side = }\texttt{buy\_to\_cover}, \\ \text{mid}_{\text{E8}} - \text{vwap}_{\text{E8}} & \text{si side = }\texttt{sell}, \end{cases} \qquad \text{slippage\_bps}_{\text{E8}} = \operatorname{bps\_e8}(\Delta_{\text{E8}},\; \text{mid}_{\text{E8}})$$
  - En la agregación multi-muestra por símbolo (`_aggregate_symbol`), si no hay muestras válidas rellenas o `unfill_cnt * 2 > len(snaps)` (mayoría estricta infactible), el tier agregado se marca `UNFILLABLE_L50`; de lo contrario se reporta `median_e8(filled)`.

### 2.3 Inferencia Dinámica de Funding, Ventanas Móviles `1h` y Supervivencia

- **Intervalo inferido de funding (`inferred_interval_hours`):** Sobre registros ordenados ascendentemente por `ts_ms` y deduplicados, `None` para el índice `0` y para $i \ge 1$:
  $$\text{inferred\_interval\_hours}_i = \operatorname{div\_half\_even}(\text{ts\_ms}_i - \text{ts\_ms}_{i-1},\; 3{,}600{,}000)$$
- **Turnover móvil 24h y retorno 24h en `bybit_kline_1h` (solo descriptivo, `K = 0`):**
  Mediante suma prefija $P_0 = 0$, $P_{k+1} = P_k + \text{turnover\_e8}_k$, y exigiendo racha contigua de 24 saltos exactos de `3,600,000 ms` (`run >= 24`, $\text{ts\_ms}_i - \text{ts\_ms}_{i-24} = 24 \cdot 3{,}600{,}000$, $\text{close\_e8}_{i-24} > 0$):
  $$\text{rolling\_24h\_turnover\_e8}_i = P_{i+1} - P_{i-23}, \qquad \text{ret\_24h\_bps\_e8}_i = \operatorname{bps\_e8}(\text{close\_e8}_i - \text{close\_e8}_{i-24},\; \text{close\_e8}_{i-24})$$
  Conteo de barras cuando $\text{rolling\_24h\_turnover\_e8}_i \ge 20{,}000{,}000 \cdot 10^8$ y $\text{ret\_24h\_bps\_e8}_i \in \{\ge 2000\cdot 10^8,\; \ge 3000\cdot 10^8,\; \ge 4000\cdot 10^8\}$ (`+20%`, `+30%`, `+40%`).
- **Taker buy share Binance 1h:**
  $$\text{taker\_buy\_share\_e8} = \begin{cases} \operatorname{div\_e8}(\text{taker\_buy\_quote\_volume\_e8},\; \text{quote\_volume\_e8}) & \text{si quote\_volume\_e8} > 0, \\ 0 & \text{si quote\_volume\_e8} = 0. \end{cases}$$
- **Métricas de sesgo de supervivencia (sobre `LinearPerpetual` con `quoteCoin == "USDT"`):**
  - `censored_fraction_str`: $\text{launched\_inside\_window\_count} / \text{trading\_usdt\_perp\_count}$ (6 decimales `ROUND_HALF_EVEN`).
  - `delisting_ratio_str`: $\text{closed\_usdt\_perp\_count} / (\text{trading\_usdt\_perp\_count} + \text{closed\_usdt\_perp\_count})$ (6 decimales `ROUND_HALF_EVEN`).

### 2.4 Tabla de Trazabilidad `Fórmula -> Archivo:Línea`

| Fórmula / Regla | Símbolo / Implementación | Ubicación exacta (`Archivo:Línea`) |
| :--- | :--- | :--- |
| Constante de escala `E8 = 10^8` y `DEC_E8` | `E8`, `DEC_E8` | `scripts/research/v6uv_common.py:22-23` |
| División entera IEEE 754 half-to-even | `div_round_half_even` | `scripts/research/v6uv_common.py:36-50` |
| Formateo canónico 8 decimales sin `float` | `format_e8` | `scripts/research/v6uv_common.py:53-59` |
| Parseo `Decimal` `ROUND_HALF_EVEN` + chequeo round-trip | `parse_e8` | `scripts/research/v6uv_common.py:62-93` |
| Multiplicación, división, bps y mediana E8 | `mul_e8`, `div_e8`, `bps_e8`, `median_e8` | `scripts/research/v6uv_common.py:96-119` |
| Cliente HTTP con rate limit y manejo `451`/`403` | `http_get_json` | `scripts/research/v6uv_common.py:145-182` |
| Escritura atómica LF, JSON/JSONL canónico, SHA-256 | `write_text_lf`, `write_json_canonical`, `write_jsonl_canonical`, `sha256_file` | `scripts/research/v6uv_common.py:185-224` |
| Auditoría de higiene del repositorio | `audit_repo_hygiene` | `scripts/research/v6uv_common.py:241-284` |
| Censo multi-estado Bybit V5 y manejo `retCode=10001` | `fetch_instruments_and_tickers` | `scripts/research/bybit_v5_collector.py:96-141` |
| Selector dinámico sin tickers hardcodeados | `select_dynamic_universe` | `scripts/research/bybit_v5_collector.py:59-77` |
| Deduplicación/orden `ts_ms` e inferencia `inferred_interval_hours` | `merge_dedup_sort_rows`, `infer_funding_intervals` | `scripts/research/bybit_v5_collector.py:80-93` |
| Sincronización idempotente acotada por `launch_time_ms` | `_sync_symbol_series` | `scripts/research/bybit_v5_collector.py:228-267` |
| Parseo Binance 1h y `taker_buy_share_e8` | `_parse_kline_row` | `scripts/research/binance_fapi_collector.py:45-59` |
| Clasificación `DEGRADED_GEO_451` / `403` / `NETWORK` / `400` | `_classify_http_failure`, `collect_binance_1h` | `scripts/research/binance_fapi_collector.py:84-96`, `145-220` |
| Tiers L5/L50 (`100, 200, 500, 1000, 2000`) | `TIERS_USD` | `scripts/research/l5_orderbook_census.py:16` |
| Walking-the-book acumulador E16, `vwap_e8`, `UNFILLABLE_L50` | `simulate_walk_book` | `scripts/research/l5_orderbook_census.py:100-129` |
| Midpoint, `spread_bps_e8`, `bid_l5`, `ask_l5`, `min_l5_usd_e8` | `analyze_orderbook_snapshot` | `scripts/research/l5_orderbook_census.py:132-151` |
| Agregación mediana L5/L50 y umbral mayoría `UNFILLABLE_L50` | `_aggregate_symbol` | `scripts/research/l5_orderbook_census.py:169-197` |
| Verificación recursiva de deriva E8 en snapshots | `_check_snapshot_e8_drift` | `scripts/research/dataset_auditor.py:52-72` |
| Invariantes OHLC, gaps, `missing_bars`, `gap_pct_str` | `_is_ohlc_violation`, `_audit_symbol_rows` | `scripts/research/dataset_auditor.py:98-138` |
| Auditoría de supervivencia (`censored_fraction`, `delisting_ratio`) | `_audit_survivorship` | `scripts/research/dataset_auditor.py:181-205` |
| Suma prefija `rolling_24h_turnover_e8` y `ret_24h_bps_e8` (`K=0`) | `_audit_1h_windows`, `PUMP_THRESHOLDS` | `scripts/research/dataset_auditor.py:23-24`, `210-236` |
| Oráculo racional `Fraction` y auditoría AST anti-`float`/tickers | `TestExactE8Arithmetic`, `TestIndependentBookWalking`, `TestHygieneAndAstSecurityAudit` | `tests/test_phase0a_suite.py:23-114`, `165-194`, `287-328` |

### 2.5 Contratos y Esquemas Canónicos de Datos

Todos los archivos JSONL se serializan con claves ordenadas alfabéticamente, separadores compactos `("," , ":")` y fin de línea LF puro (`\n`):

| Carpeta / Archivo | Claves exactas por registro (verificadas en disco) |
| :--- | :--- |
| `bybit_kline_5m/*.jsonl`, `bybit_kline_15m/*.jsonl`, `bybit_kline_1h/*.jsonl` | `close_e8` (`int`), `high_e8` (`int`), `low_e8` (`int`), `open_e8` (`int`), `ts_ms` (`int`), `turnover_e8` (`int`), `volume_e8` (`int`) |
| `bybit_mark_15m/*.jsonl`, `bybit_mark_1h/*.jsonl`, `bybit_index_15m/*.jsonl`, `bybit_index_1h/*.jsonl` | `close_e8` (`int`), `high_e8` (`int`), `low_e8` (`int`), `open_e8` (`int`), `ts_ms` (`int`) |
| `bybit_funding/*.jsonl` | `funding_rate_e8` (`int`), `inferred_interval_hours` (`int \| null`), `ts_ms` (`int`) |
| `binance_1h/*.jsonl` | `close_e8` (`int`), `quote_volume_e8` (`int`), `taker_buy_quote_volume_e8` (`int`), `taker_buy_share_e8` (`int`), `ts_ms` (`int`) |
| `census/download_manifest.json` | `days`, `window_start_ms`, `window_end_ms`, `window_start_utc`, `window_end_utc`, `min_vol_byb_usd`, `min_vol_byb_usd_e8`, `max_symbols`, `regime_anchors`, `extra_census_symbols`, `eligible_universe_ranked`, `selected_symbols`, `series_coverage` |
| `census/bybit_instruments_snapshot.json` | `captured_at_utc`, `category`, `status_query_results`, `status_counts_all_linear`, `status_counts_usdt_perp`, `instrument_count`, `instruments`, `ticker_count`, `tickers` |
| `census/binance_status.json` | `status`, `http_status`, `timestamp_utc`, `error`, `symbols_requested`, `symbols_ok`, `symbols_unavailable`, `window_start_ms`, `window_end_ms`, `window_start_utc`, `window_end_utc`, `row_counts` |
| `census/l5_census_report.json` | `generated_at_utc`, `exchange`, `budget_k` (`0`), `m_cum_v6uv` (`0`), `cross_sectional_warning` (`true`), `cross_sectional_warning_message`, `samples_requested`, `interval_sec_ms`, `tiers_usd`, `symbols_count`, `symbols`, `m1_exclusive_audit`, `top5_most_liquid_eligible`, `bottom5_least_liquid_eligible` |
| `census/l5_census_table.csv` | 22 columnas: `symbol`, `cohort_tag`, `cross_sectional_warning`, `samples_ok`, `samples_attempted`, `turnover24h_byb_usd`, `med_bid_l1_usd`, `med_ask_l1_usd`, `med_bid_l5_usd`, `med_ask_l5_usd`, `med_min_l5_byb_usd`, `med_spread_bps`, `buy_slip_{100,200,500,1000,2000}_bps`, `sell_slip_{100,200,500,1000,2000}_bps` |

---

## Sección 3: Resultados Reales del Censo Live Bybit V5 & Binance 1h

### 3.1 Censo Multi-Estado Bybit V5 Linear (`2026-12-21T02:35:15Z`)

El censo completo de `/v5/market/instruments-info?category=linear` consultó los 5 estados configurados en `INSTRUMENT_STATUSES` y recuperó `2,080` instrumentos lineales únicos y `951` tickers en `/v5/market/tickers?category=linear`:

#### Respuesta por parámetro `status` en API Bybit V5 (`status_query_results`)

| Parámetro consultado `status=` | `retCode` | `retMsg` | Conteo devuelto | Comportamiento real observado en el payload |
| :--- | :---: | :--- | :---: | :--- |
| `Trading` | `0` | `"OK"` | `945` | Devuelve exclusivamente los `945` instrumentos en estado `Trading`. |
| `Settling` | `10001` | `"params error: status invalid"` | `0` | Rechazo esperado por validación de API Bybit V5; manejado sin abortar el censo (`count = 0`). |
| `Delivering` | `0` | `"OK"` | `0` | Consulta aceptada por la API; `0` contratos actualmente en liquidación/entrega. |
| `Closed` | `0` | `"OK"` | `1,129` | Devuelve mezclados `1,124` instrumentos con `status="Closed"` y `5` con `status="PendingOpen"`. |
| `PreLaunch` | `0` | `"OK"` | `6` | Devuelve `6` perpetuos USDT en pre-lanzamiento (`BPUSDT`, `DANGOTEUSDT`, `MOONSHOTUSDT`, `OPENAIUSDT`, `OURAUSDT`, `POLYMARKETUSDT`). |

#### Desglose exacto de estados (`all_linear` vs `usdt_perp`)

| Estado del instrumento | `all_linear` (`2,080` total) | `usdt_perp` (`1,184` total) | Otros contratos lineales (`896` total) |
| :--- | :---: | :---: | :--- |
| `Trading` | `945` | `842` | `40` `LinearFutures` USDT + `63` `LinearPerpetual` USDC |
| `Closed` | `1,124` | `333` | `512` `LinearFutures` USDT + `257` `LinearFutures` USDC + `22` `LinearPerpetual` USDC |
| `PendingOpen` | `5` | `3` | `2` `LinearFutures` USDC (`BTC-24MAR23`, `ETH-24MAR23`); en USDT Perp: `DATAOLD01USDT`, `LITENTRYUSDT`, `MONPROUSDT` |
| `PreLaunch` | `6` | `6` | `0` |
| **Total** | **`2,080`** | **`1,184`** | **`896`** |

De los `842` perpetuos lineales USDT en estado `Trading`, exactamente **`38` símbolos** cumplieron el umbral dinámico `turnover24h >= $20,000,000` (`min_vol_byb_usd_e8 = 2000000000000000`), liderados por `BTCUSDT` (`$3,615,183,735.1349`), `ETHUSDT` (`$1,570,778,190.3765`), `SOLUSDT` (`$358,546,772.7940`), `XRPUSDT` (`$187,914,126.0465`) y `ZECUSDT` (`$164,397,943.1647`), cerrando el rango 38 en `AKEUSDT` (`$20,650,886.9275`). Nótese que dentro de los `38` elegibles aparecen también contratos perpetuos USDT sobre RWA/ETF/commodities (`SOXLUSDT` rango `#6`, `XAUUSDT` rango `#17`, `NVDAUSDT` rango `#21`, `QQQUSDT` rango `#29`, `SKHYNIXUSDT` rango `#36`).

### 3.2 Sesgo de Supervivencia Observado (`survivorship_audit`)

Evaluado sobre la ventana real de 14 días (`window_start_utc = 2026-12-07T02:00:00Z`, `window_start_ms = 1796608800000`):

- **`trading_usdt_perp_count`:** `842`
- **`closed_usdt_perp_count`:** `333`
- **`delisting_ratio_str` (`333 / (842 + 333)`):** **`0.283404`** (`28.3404%` de contratos USDT Perp ya cerrados respecto del total listado+cerrado observable).
- **`launched_inside_window_count`:** **`12`**
- **`censored_fraction_str` (`12 / 842`):** **`0.014252`** (`1.4252%` de los contratos `Trading` USDT Perp lanzados después de `window_start_ms`).
- **`launched_inside_window_symbols` (12 símbolos exactos con `launchTime` UTC):**
  1. `ANUUUSDT` (`2026-12-08T09:29:53Z`)
  2. `QBTSUSDT` (`2026-12-08T09:31:31Z`)
  3. `DAMDUSDT` (`2026-12-08T09:32:21Z`)
  4. `RBLXUSDT` (`2026-12-08T09:34:14Z`)
  5. `STRNUSDT` (`2026-12-09T12:20:41Z`)
  6. `NATGASUSDT` (`2026-12-15T12:09:52Z`)
  7. `XPTUSDT` (`2026-12-15T12:17:21Z`)
  8. `XPDUSDT` (`2026-12-15T12:18:23Z`)
  9. `XCUUSDT` (`2026-12-15T12:20:01Z`)
  10. `IVVUSDT` (`2026-12-17T09:05:35Z`)
  11. `KREUSDT` (`2026-12-17T09:08:35Z`)
  12. `STRCUSDT` (`2026-12-17T09:09:26Z`)

### 3.3 Estado Real Binance Futures `1h` y Disponibilidad de Fallback

- **`binance_status.json` (`2026-12-21T02:37:26Z`):** `status = "OK"`, `http_status = 200`, `error = ""`.
- **Cobertura:** `10 / 10` símbolos solicitados descargados completamente (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, `ZECUSDT`, `FILUSDT`, `IOTXUSDT`, `NMRUSDT`, `RIVERUSDT`, `ZETAUSDT`), `symbols_unavailable = []`, `336` barras horarias por símbolo (`3,360` filas totales sobre `[2026-12-07T02:00:00Z, 2026-12-21T02:00:00Z)`).
- **Resiliencia verificada:** Aunque el entorno de ejecución tuvo acceso HTTP `200`, el colector implementa degradación no fatal con código de salida `0` y persistencia parcial para `DEGRADED_GEO_451` (`HTTP 451`), `DEGRADED_HTTP_403` (`HTTP 403`), `DEGRADED_NETWORK` y `PARTIAL_OK` (`HTTP 400` por símbolo inexistente), validada tanto en `--self-test` como en `TestBinanceHttp451Degradation`.

### 3.4 Censo Real L5/L50 (`l5_census_report.json`): Universo M1 Exclusivo, Top-5 y Bottom-5

> **Advertencia obligatoria (`cross_sectional_warning = true`):**  
> `"CROSS-SECTIONAL SNAPSHOT ONLY: Current L5/L50 depth and 24h turnover MUST NOT be used to retroactively filter historical universes without anti-look-ahead ablation."`

El censo ejecutó `6` pasadas (`interval_sec = 2.0`, `samples_ok = 6/6`, `samples_failed = 0`) sobre `30` símbolos únicos: los Top-25 de `eligible_universe_ranked` (`BYBIT_MANIFEST`) más los `5` símbolos `M1_EXCLUSIVE_AUDIT` (`FILUSDT`, `IOTXUSDT`, `NMRUSDT`, `RIVERUSDT` en rango `#31` elegible, y `ZETAUSDT`). Ningún símbolo ni tier arrojó `UNFILLABLE_L50` en las 6 muestras L50 (`30 x 6 x 2 x 5 = 1,800` simulaciones rellenadas dentro de las 50 mejores cotizaciones de Bybit).

#### Tabla completa de los 5 símbolos M1 exclusivos (valores exactos E8 en USD y slippage en bps)

| Símbolo | `vol24h_byb` (USD) | `med_min_l5_byb` (USD) | `med_spread_bps` | Lado | `$100` (bps) | `$200` (bps) | `$500` (bps) | `$1,000` (bps) | `$2,000` (bps) |
| :--- | :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **`FILUSDT`** | `5,555,988.05200000` | `20,164.67437500` | `2.24921280` | `buy_to_cover` | `1.16813786` | `1.97661082` | `2.81468570` | `3.09400652` | `3.23377938` |
| **`FILUSDT`** | `5,555,988.05200000` | `20,164.67437500` | `2.24921280` | `sell` | `1.12473294` | `1.12473294` | `1.74274710` | `2.39255594` | `2.88305408` |
| **`IOTXUSDT`** | `603,129.19860000` | `2,792.06180200` | `6.72721157` | `buy_to_cover` | `5.04625736` | `5.75224116` | `7.30025231` | `8.69638352` | `10.19257987` |
| **`IOTXUSDT`** | `603,129.19860000` | `2,792.06180200` | `6.72721157` | `sell` | `5.04625736` | `5.21130072` | `7.29961863` | `10.01852696` | `12.33198924` |
| **`NMRUSDT`** | `634,215.16030000` | `427.99465000` | `4.56100364` | `buy_to_cover` | `3.85590256` | `4.23075158` | `5.39319312` | `7.90742028` | `10.93009730` |
| **`NMRUSDT`** | `634,215.16030000` | `427.99465000` | `4.56100364` | `sell` | `2.28050182` | `3.31909267` | `5.29876806` | `7.45452020` | `10.15638512` |
| **`RIVERUSDT`** | `24,031,472.69870000` | `1,192.26101000` | `2.70137295` | `buy_to_cover` | `2.43724905` | `2.56577879` | `2.88989496` | `3.70413497` | `4.78508041` |
| **`RIVERUSDT`** | `24,031,472.69870000` | `1,192.26101000` | `2.70137295` | `sell` | `1.70131030` | `2.06427244` | `2.54282289` | `3.32663204` | `4.32006230` |
| **`ZETAUSDT`** | `1,424,992.12180000` | `7,059.81694000` | `4.69704320` | `buy_to_cover` | `2.35072886` | `4.13499782` | `5.88625158` | `6.46921908` | `8.56612668` |
| **`ZETAUSDT`** | `1,424,992.12180000` | `7,059.81694000` | `4.69704320` | `sell` | `2.35017626` | `3.30989586` | `5.55480047` | `6.30231788` | `7.82547413` |

Obsérvese que `NMRUSDT` (`med_min_l5_byb = $427.99465000`, `bid_l5 = $496.03725000`, `ask_l5 = $543.16335000`) y `RIVERUSDT` (`med_min_l5_byb = $1,192.26101000`, `bid_l5 = $1,686.84177000`, `ask_l5 = $1,340.56909500`) agotan completamente los primeros 5 niveles L5 antes de alcanzar `$2,000`, requiriendo niveles L6–L50 para completar el relleno sin caer en `UNFILLABLE_L50`. Asimismo, de los 5 símbolos M1, únicamente `RIVERUSDT` supera el umbral de `$20M` de turnover 24h al momento del censo.

#### Top-5 más líquidos y Bottom-5 menos líquidos por `med_min_l5_byb` (universo Top-25 elegible; `cross_sectional_warning = true`)

| Cohorte L5 | Símbolo | `vol24h_byb` (USD) | `med_min_l5_byb` (USD) | `med_spread_bps` | `buy_500` (bps) | `buy_2000` (bps) | `sell_500` (bps) | `sell_2000` (bps) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Top-1** | `ADAUSDT` | `30,318,569.50960000` | `464,878.33420000` | `7.63067531` | `3.81533766` | `3.81533766` | `3.81533766` | `3.81533766` |
| **Top-2** | `SOLUSDT` | `358,546,772.79400000` | `425,180.06750000` | `1.69692866` | `0.84846434` | `0.84846434` | `0.84846434` | `0.84846434` |
| **Top-3** | `SOXLUSDT` | `160,002,619.47000000` | `339,082.57470000` | `2.28128208` | `1.14064104` | `1.14064104` | `1.14064104` | `1.14064104` |
| **Top-4** | `NEARUSDT` | `70,886,040.99130000` | `280,589.58510000` | `4.34310532` | `2.17155266` | `2.17155266` | `2.17155266` | `2.17202443` |
| **Top-5** | `XRPUSDT` | `187,914,126.04650000` | `278,725.17411000` | `1.30199857` | `0.65112647` | `0.65112647` | `0.65099928` | `0.65099928` |
| **Bottom-1** | `INITUSDT` | `65,405,618.53540000` | `313.97936500` | `0.94579590` | `1.79793823` | `3.62734530` | `1.82918324` | `3.69879144` |
| **Bottom-2** | `BTWUSDT` | `148,072,485.18300000` | `437.42100000` | `5.04853224` | `5.40329280` | `7.80018416` | `4.65098760` | `8.12898656` |
| **Bottom-3** | `USELESSUSDT` | `42,663,071.05230000` | `475.84947000` | `1.97530154` | `3.25068996` | `5.50527355` | `4.67674566` | `7.70000952` |
| **Bottom-4** | `CYSUSDT` | `36,760,245.46180000` | `537.54033000` | `8.97274904` | `9.67143169` | `17.15731670` | `8.65206896` | `15.81836080` |
| **Bottom-5** | `HYPEUSDT` | `131,361,364.57290000` | `1,211.49744500` | `0.14794869` | `0.07977132` | `0.63730955` | `0.38908370` | `0.69229560` |
| *Ancla #1* | `BTCUSDT` | `3,615,183,735.13490000` | `45,309.71315000` | `0.02179468` | `0.01089974` | `0.01089974` | `0.01089734` | `0.01089734` |
| *Ancla #2* | `ETHUSDT` | `1,570,778,190.37650000` | `12,532.42635000` | `0.06630508` | `0.03315254` | `0.03315441` | `0.03315254` | `0.03315254` |

**Nota microestructural crítica:** `BTCUSDT` y `ETHUSDT` exhiben los spreads más estrechos (`0.0218 bps` y `0.0663 bps`) y menor slippage (`0.0109 bps` y `0.0332 bps` a `$2,000`), aunque no aparezcan en el Top-5 por `med_min_l5_byb` debido a la granularidad fina de su `tickSize` (solo 5 niveles de tick alrededor del midpoint), mientras que `ADAUSDT` concentra `$464,878.33` en L5 pero a costa de `7.6307 bps` de spread. Por el contrario, `CYSUSDT` y `BTWUSDT` combinan alto turnover 24h (`$36.76M` y `$148.07M`) con books L5 de apenas `$537.54` y `$437.42`, generando `17.1573 bps` y `8.1290 bps` de impacto a `$2,000`.

---

## Sección 4: Resultados del Smoke Pull Real (14 Días) y Auditoría de Calidad

### 4.1 Cobertura Temporal, Integridad y Distribución Real de Funding

La corrida acotada en vivo (`task-58`, `14` días, `window_start_utc = 2026-12-07T02:00:00Z`, `window_end_utc = 2026-12-21T02:00:00Z`, `max_symbols = 5`) seleccionó `10` símbolos únicos: `BTCUSDT` (rango 1, `DYNAMIC_ELIGIBLE` + `REGIME_ANCHOR`), `ETHUSDT` (rango 2, `DYNAMIC_ELIGIBLE` + `REGIME_ANCHOR`), `SOLUSDT` (rango 3), `XRPUSDT` (rango 4), `ZECUSDT` (rango 5) y los 5 símbolos `M1_EXCLUSIVE_AUDIT` (`FILUSDT`, `IOTXUSDT`, `NMRUSDT`, `RIVERUSDT` en rango 31, `ZETAUSDT`).

#### Resumen de integridad por serie (`audit_summary.json`)

| Serie | `step_ms` | Símbolos | Filas / símbolo | Total filas | Rango UTC exacto (`first_utc` .. `last_utc`) | Duplicados | Gaps / Missing | Violaciones OHLC | `max_abs_drift_e8` |
| :--- | :---: | :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: |
| `bybit_kline_5m` | `300,000` | `10` | `4,032` | `40,320` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:55:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_kline_15m` | `900,000` | `10` | `1,344` | `13,440` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:45:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_kline_1h` | `3,600,000` | `10` | `336` | `3,360` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:00:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_mark_15m` | `900,000` | `10` | `1,344` | `13,440` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:45:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_mark_1h` | `3,600,000` | `10` | `336` | `3,360` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:00:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_index_15m` | `900,000` | `10` | `1,344` | `13,440` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:45:00Z` | `0` | `0` / `0` | `0` | `0` |
| `bybit_index_1h` | `3,600,000` | `10` | `336` | `3,360` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:00:00Z` | `0` | `0` / `0` | `0` | `0` |
| `binance_1h` | `3,600,000` | `10` | `336` | `3,360` | `2026-12-07T02:00:00Z` .. `2026-12-21T01:00:00Z` | `0` | `0` / `0` | N/A | `0` |
| `bybit_funding` | `null` | `10` | `42`–`244` | `869` | `2026-12-07T04:00:00Z`/`08:00Z` .. `2026-12-21T00:00:00Z` | `0` | `0` (`> 8h`) | N/A | `0` |

En las `90` series auditadas (`94,949` filas totales), `strictly_monotonic` fue `true` en el `100%` de los archivos, con `0` duplicados, `0` gaps (`gap_pct_str = "0.0000"`) y `0` violaciones OHLC.

#### Cobertura y transiciones reales de `bybit_funding` por símbolo

| Símbolo | Filas | `first_utc` | `last_utc` | Distribución `inferred_interval_hours` | `large_gap_gt_8h_count` | Transiciones de régimen observadas en vivo |
| :--- | :---: | :--- | :--- | :--- | :---: | :--- |
| `BTCUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `ETHUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `SOLUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `XRPUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `ZECUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `FILUSDT` | `42` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `8h: 41`, `null: 1` | `0` | Régimen constante `8h`. |
| `RIVERUSDT` | `84` | `2026-12-07T04:00:00Z` | `2026-12-21T00:00:00Z` | `4h: 83`, `null: 1` | `0` | Régimen constante `4h`. |
| `IOTXUSDT` | `244` | `2026-12-07T08:00:00Z` | `2026-12-21T00:00:00Z` | `1h: 230`, `2h: 1`, `8h: 12`, `null: 1` | `0` | De `8h` (`-2.00%` el `12-09T16:00Z`) a `1h` (`12-09T17:00Z`), luego retorno a grilla `8h` (`12-19T06:00Z -> 08:00Z`, paso `2h`). |
| `NMRUSDT` | `150` | `2026-12-07T04:00:00Z` | `2026-12-21T00:00:00Z` | `1h: 88`, `4h: 61`, `null: 1` | `0` | De `4h` (`-0.50%` el `12-08T12:00Z`) a `1h` (`12-08T13:00Z`), luego retorno a `4h` (`12-12T08:00Z`). |
| `ZETAUSDT` | `139` | `2026-12-07T04:00:00Z` | `2026-12-21T00:00:00Z` | `1h: 73`, `3h: 1`, `4h: 64`, `null: 1` | `0` | De `4h` (`-2.00%` el `12-08T16:00Z`) a `1h` (`12-08T17:00Z`), luego retorno a grilla `4h` (`12-11T17:00Z -> 20:00Z`, paso `3h`). |

### 4.2 Conteo Descriptivo (`K = 0`) de Ventanas Horarias `1h`

El módulo `dataset_auditor.py` contabilizó exclusivamente con fines descriptivos (`descriptive_only = true`, `k_budget_used = 0`) las barras horarias con ventana móvil contigua de 24h (`336 - 24 = 312` barras válidas por símbolo):

| Símbolo / Agregado | `contiguous_24h_bars` | `turnover_ge_20m_bars` | `ge_20pct` (`+20%`) | `ge_30pct` (`+30%`) | `ge_40pct` (`+40%`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `BTCUSDT` | `312` | `312` | `0` | `0` | `0` |
| `ETHUSDT` | `312` | `312` | `0` | `0` | `0` |
| `SOLUSDT` | `312` | `312` | `0` | `0` | `0` |
| `XRPUSDT` | `312` | `312` | `0` | `0` | `0` |
| `ZECUSDT` | `312` | `312` | `0` | `0` | `0` |
| `FILUSDT` | `312` | `0` | `0` | `0` | `0` |
| `IOTXUSDT` | `312` | `49` | `23` | `23` | `23` |
| `NMRUSDT` | `312` | `12` | `3` | `0` | `0` |
| `RIVERUSDT` | `312` | `161` | `38` | `25` | `18` |
| `ZETAUSDT` | `312` | `82` | `25` | `21` | `18` |
| **Mes UTC `2026-12`** | **`3,120`** | **`1,864`** | **`89`** | **`69`** | **`59`** |
| **Total global** | **`3,120`** | **`1,864`** | **`89`** | **`69`** | **`59`** |

### 4.3 Verificación de Deriva E8 y Determinismo Offline 2x SHA-256

- **Deriva E8 global (`max_abs_drift_e8`):** **`0`** sobre las `94,949` filas JSONL y sobre los `2,080` instrumentos + `951` tickers en `bybit_instruments_snapshot.json` (incluyendo comparación de filtros crudos `priceFilter` / `lotSizeFilter` / `turnover24h`).
- **Determinismo byte-a-byte (`dataset_auditor.py` ejecutado 2 veces offline):**
  - Corrida 1 SHA-256: `92b93325bc4beb4761e3a84cce8cb54ecaf5f7363b23ddd67a20e0cc69971744`
  - Corrida 2 SHA-256: `92b93325bc4beb4761e3a84cce8cb54ecaf5f7363b23ddd67a20e0cc69971744`
  - Coincidencia: **`True`** (`0` bytes de diferencia).

---

## Sección 5: Evidencia Determinista de Verificación

### 5.1 Salida Verbatim de `py_compile`, 5x `--self-test` y `unittest` (Onda 2)

```text
PY_COMPILE=PASS
SELF_TEST:v6uv_common.py
{"max_abs_drift_e8": 0, "self_test": "PASS"}
SELF_TEST:bybit_v5_collector.py
{"self_test": "PASS", "checks": ["infer_funding_intervals", "merge_dedup_sort_rows", "select_dynamic_universe"]}
SELF_TEST:binance_fapi_collector.py
{"cases": ["451", "403", "network", "kline_e8_partial", "cached", "manifest"], "self_test": "PASS"}
SELF_TEST:l5_orderbook_census.py
{"max_abs_drift_e8": 0, "self_test": "PASS", "tiers_verified": [100, 200, 500, 1000, 2000]}
SELF_TEST:dataset_auditor.py
{"max_abs_drift_e8": 0, "self_test": "PASS", "sha256_run1": "ca5fe0b3638c75a32ed090c04cb20ccecd3f39bb72bdbb9d24bb238c63363fab", "sha256_run2": "ca5fe0b3638c75a32ed090c04cb20ccecd3f39bb72bdbb9d24bb238c63363fab"}
UNITTEST_START
test_main_http_451_degrades_with_zero_exit_code (test_phase0a_suite.TestBinanceHttp451Degradation.test_main_http_451_degrades_with_zero_exit_code) ... ok
test_valid_1h_payload_exact_taker_buy_share_e8 (test_phase0a_suite.TestBinanceHttp451Degradation.test_valid_1h_payload_exact_taker_buy_share_e8) ... ok
test_merge_dedup_and_exact_gap_metrics_across_timeframes (test_phase0a_suite.TestDedupOrderAndGapCounting.test_merge_dedup_and_exact_gap_metrics_across_timeframes) ... ok
test_audit_dataset_2x_sha256_survivorship_and_pumps (test_phase0a_suite.TestDeterministicAudit2xSha256.test_audit_dataset_2x_sha256_survivorship_and_pumps) ... ok
test_unsorted_with_duplicates_and_interval_transitions (test_phase0a_suite.TestDynamicFundingInference.test_unsorted_with_duplicates_and_interval_transitions) ... ok
test_div_round_half_even_mul_div_bps_against_fraction_oracle (test_phase0a_suite.TestExactE8Arithmetic.test_div_round_half_even_mul_div_bps_against_fraction_oracle) ... ok
test_parse_format_and_zero_drift (test_phase0a_suite.TestExactE8Arithmetic.test_parse_format_and_zero_drift) ... ok
test_strict_rejection_of_non_finite_and_invalid_types (test_phase0a_suite.TestExactE8Arithmetic.test_strict_rejection_of_non_finite_and_invalid_types) ... ok
test_ast_no_hardcoded_tickers_and_no_float_calls (test_phase0a_suite.TestHygieneAndAstSecurityAudit.test_ast_no_hardcoded_tickers_and_no_float_calls) ... ok
test_repo_hygiene_clean (test_phase0a_suite.TestHygieneAndAstSecurityAudit.test_repo_hygiene_clean) ... ok
test_snapshot_and_walk_book_against_fraction_oracle (test_phase0a_suite.TestIndependentBookWalking.test_snapshot_and_walk_book_against_fraction_oracle) ... ok

----------------------------------------------------------------------
Ran 11 tests in 0.170s

OK
```

### 5.2 Salida Verbatim del Smoke Pull LIVE de 14 Días y Auditoría 2x SHA-256 (`task-58`, `5m26s`, exit code `0`)

```text
=== STEP 2.4a BYBIT V5 COLLECTOR (14d) ===
Bybit V5 collection complete: eligible=38 selected=10
=== STEP 2.4b BINANCE FAPI COLLECTOR (14d) ===
{"error": "", "http_status": 200, "row_counts": {"BTCUSDT": 336, "ETHUSDT": 336, "FILUSDT": 336, "IOTXUSDT": 336, "NMRUSDT": 336, "RIVERUSDT": 336, "SOLUSDT": 336, "XRPUSDT": 336, "ZECUSDT": 336, "ZETAUSDT": 336}, "status": "OK", "symbols_ok": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ZECUSDT", "FILUSDT", "IOTXUSDT", "NMRUSDT", "RIVERUSDT", "ZETAUSDT"], "symbols_requested": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ZECUSDT", "FILUSDT", "IOTXUSDT", "NMRUSDT", "RIVERUSDT", "ZETAUSDT"], "symbols_unavailable": [], "timestamp_utc": "2026-12-21T02:37:26Z", "window_end_ms": 1797818400000, "window_end_utc": "2026-12-21T02:00:00Z", "window_start_ms": 1796608800000, "window_start_utc": "2026-12-07T02:00:00Z"}
=== STEP 2.4c L5 ORDERBOOK CENSUS (TOP 25 + 5 M1, 6 SAMPLES) ===
{"cross_sectional_warning": true, "status": "OK", "symbols_count": 30}
=== STEP 2.4d DATASET AUDITOR 2x SHA-256 ===
{"audit": "PASS", "max_abs_drift_e8": 0, "out": "data_local\\audit_summary.json"}
{"audit": "PASS", "max_abs_drift_e8": 0, "out": "data_local\\audit_summary.json"}
AUDIT_RUN1_SHA256=92b93325bc4beb4761e3a84cce8cb54ecaf5f7363b23ddd67a20e0cc69971744
AUDIT_RUN2_SHA256=92b93325bc4beb4761e3a84cce8cb54ecaf5f7363b23ddd67a20e0cc69971744
SHA256_MATCH=True
```

### 5.3 Evidencia de Higiene del Repositorio (`audit_repo_hygiene('.')`)

Resultados verificados directamente sobre disco mediante `v6uv_common.audit_repo_hygiene('.')` (`max_py_lines = 350`):

- **`ok`:** `True`
- **`bom_files`:** `[]` (UTF-8 sin BOM en todos los archivos del repositorio, incluyendo `DOCS/*.md` y `data_local/**`)
- **`crlf_files`:** `[]` (cero bytes `\r`, pure LF `\n` en el 100% del repositorio)
- **`non_utf8_files`:** `[]`
- **`pycache_dirs`:** `[]` (`0` directorios `__pycache__`)
- **`pyc_files`:** `[]` (`0` archivos `.pyc` / `.pyo`)
- **`oversized_py_files`:** `{}` (todos los archivos `.py` cumplen `<= 350` líneas)
- **`py_line_counts` observados:** `v6uv_common.py` (`339`), `bybit_v5_collector.py` (`345`), `binance_fapi_collector.py` (`337`), `l5_orderbook_census.py` (`331`), `dataset_auditor.py` (`347`), `tests/test_phase0a_suite.py` (`333`).

---

## Sección 6: Limitaciones Residuales, Brechas Detectadas y Comandos Exactos PowerShell (`python -B`)

### 6.1 Limitaciones Residuales y Brechas Detectadas

1. **Comportamiento asimétrico del endpoint Bybit V5 `/v5/market/instruments-info`:**
   - La consulta con `status=Settling` es rechazada por la API con `retCode=10001` (`"params error: status invalid"`), mientras `Delivering` devuelve `retCode=0` (`count=0`) y `status=Closed` mezcla contratos `Closed` (`1,124`) y `PendingOpen` (`5`). El colector captura todos los registros recuperables hoy (`Trading`, `Closed`, `PendingOpen`, `PreLaunch`), pero cualquier contrato eliminado históricamente de la API pública de Bybit no puede reconstruirse vía REST sin dumps históricos propios.
2. **Naturaleza puramente transversal (cross-sectional) del censo L5/L50 (`cross_sectional_warning = true`):**
   - Los snapshots L5/L50 corresponden únicamente al instante del censo (`~12 segundos` entre pasadas el `2026-12-21T02:37Z`). No reflejan la profundidad histórica en momentos de alta volatilidad ni son comparables directamente sin considerar `tickSize` (como demuestra `BTCUSDT` con `$45,309.71` en L5 y `0.0109 bps` de slippage vs `ADAUSDT` con `$464,878.33` en L5 y `3.8153 bps` de slippage). Queda estrictamente prohibido usar este snapshot para filtrar universos históricos sin ablación anti-look-ahead.
3. **Cobertura acotada del smoke pull (`14` días, `--max-symbols 5`):**
   - La corrida de verificación descargó únicamente `10` símbolos (`5` dinámicos + `5` M1) durante `14` días (`2026-12-07` a `2026-12-21`). Quedan fuera del smoke pull los otros `32` símbolos elegibles `>= $20M` (excluyendo `RIVERUSDT` ya incluido en M1), y no se dispone aún del histórico de `180`/`365` días requerido para congelar el dataset antes de la Pre-Fase 0B.
4. **Censura de lanzamiento y composición heterogénea del universo elegible:**
   - En apenas 14 días, `12` perpetuos USDT (`1.4252%` de los `842` activos) fueron lanzados dentro de la ventana, y el `delisting_ratio_str` observado asciende a `0.283404` (`333` cerrados). En corridas de `180` o `365` días, la fracción de contratos con historia truncada (`eff_start_ms = max(window_start_ms, launch_time_ms)`) será sustancialmente mayor. Además, el filtro dinámico lineal USDT incluye perpetuos de activos sintéticos/acciones/commodities (`SOXLUSDT`, `XAUUSDT`, `NVDAUSDT`, `QQQUSDT`, `SKHYNIXUSDT`) si superan `$20M` de turnover en Bybit.
5. **Saltos frontera no canónicos en `inferred_interval_hours`:**
   - En las series reales de funding (`IOTXUSDT` con `2h` el `2026-12-19T08:00Z` y `ZETAUSDT` con `3h` el `2026-12-11T20:00Z`), las transiciones `1h -> 8h` o `1h -> 4h` alineadas a reloj UTC producen deltas intermedios distintos de `{1, 4, 8}`. Los consumidores de Fase 0B+ deberán procesar el valor exacto `inferred_interval_hours` sin asumir únicamente `{1, 4, 8}`.
6. **Exposición geográfica de Binance Futures (`fapi.binance.com`):**
   - Aunque la ejecución local obtuvo `HTTP 200` (`10/10` símbolos), futuros traslados a hosts geo-restringidos activarán `DEGRADED_GEO_451` / `DEGRADED_HTTP_403`, por lo que `binance_1h` debe tratarse como fuente secundaria resiliente y no bloqueante.

### 6.2 Comandos Exactos PowerShell (`python -B`) previos al Freeze Pre-Fase 0B

Antes de declarar el **Pre-Phase 0B Freeze**, ejecútese en `D:\Desarrollo\VORTEX-ALFA-6-UV` la descarga histórica completa (`--max-symbols 0`) de **180 días** o **365 días** sobre `data_local/`, seguida de la doble auditoría determinista SHA-256 y la verificación de higiene:

#### Descarga histórica completa de 180 días (universo dinámico completo `>= $20M`)

```powershell
python -B scripts/research/bybit_v5_collector.py --out-dir data_local --days 180 --min-vol-byb-usd 20000000 --max-symbols 0 --regime-anchors BTCUSDT,ETHUSDT --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT
python -B scripts/research/binance_fapi_collector.py --out-dir data_local --days 180 --from-bybit-manifest data_local/census/download_manifest.json
python -B scripts/research/l5_orderbook_census.py --out-dir data_local --from-bybit-manifest data_local/census/download_manifest.json --top-n 25 --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT --samples 6 --interval-sec 2.0
python -B scripts/research/dataset_auditor.py --data-dir data_local --out data_local/audit_summary.json
```

#### Descarga histórica completa de 365 días (universo dinámico completo `>= $20M`) y verificación 2x SHA-256 + higiene

```powershell
python -B scripts/research/bybit_v5_collector.py --out-dir data_local --days 365 --min-vol-byb-usd 20000000 --max-symbols 0 --regime-anchors BTCUSDT,ETHUSDT --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT
python -B scripts/research/binance_fapi_collector.py --out-dir data_local --days 365 --from-bybit-manifest data_local/census/download_manifest.json
python -B scripts/research/l5_orderbook_census.py --out-dir data_local --from-bybit-manifest data_local/census/download_manifest.json --top-n 25 --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT --samples 6 --interval-sec 2.0
python -B scripts/research/dataset_auditor.py --data-dir data_local --out data_local/audit_summary.json
python -B -c "import sys; sys.path.insert(0, 'scripts/research'); import v6uv_common as c, dataset_auditor as a; from pathlib import Path; h1 = c.sha256_file('data_local/audit_summary.json'); a.audit_dataset(Path('data_local'), Path('data_local/audit_summary.json')); h2 = c.sha256_file('data_local/audit_summary.json'); print('SHA256_MATCH:', h1 == h2, h1); print('HYGIENE:', c.audit_repo_hygiene('.'))"
```
