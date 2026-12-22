# VORTEX-ALFA-6-UV — Reporte de Cierre Forense Fase 0D (`M6_BreakoutFlow` + `M7_CarryMom_Perp`)

**Fecha de cierre (UTC):** `2026-12-22`
**Esquema de auditoría:** `phase0d_ablation_v1`
**Ventana total evaluada:** `2025-12-21T22:00:00Z` (`1766354400000 ms`) a `2026-12-21T22:00:00Z` (`1797890400000 ms`)
**Corte Train / OOS (`mid_ms`):** `2026-06-22T10:00:00Z` (`1782122400000 ms`) | **Inicio Q3:** `2026-07-01T00:00:00Z` (`1782864000000 ms`) | **Inicio Q4:** `2026-10-01T00:00:00Z` (`1790812800000 ms`)
**Universo activo:** `92` símbolos (sobre `137` seleccionados / `98` cripto puros / `39` rechazados meta / `6` rechazados Binance; ancla `BTCUSDT`)
**Invariante de exactitud entera E8:** `global_max_abs_drift_e8 = 0` (`96/96` corridas del grid + `6/6` corridas de sensibilidad de capital + `4,000/4,000` iteraciones placebo)

---

## Sección 1 — Veredicto Ejecutivo Binario, Presupuesto Estadístico e Inventario

### 1.1 Veredicto binario independiente por pista

| Pista | Modelo | Candidata seleccionada en Train (H1) | Compuertas OOS | `t_NW` OOS Base (primario) | `Net_PnL` OOS Base | `p_holm_cum28` | `p_placebo` (`B=2,000`) | Veredicto binario |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Pista A** | `M6_BreakoutFlow` | `M6_L48_BTCTREND_TP1530` | `1 / 6` (`G1`) | `-2.0357` (`trade`) / `-1.8315` (`daily_mtm`) | `-$432.31` (`-21.62%`) | `1.0000` | `0.6677` (`1,335/2,000` hits) | **`FALSADO_KILL`** |
| **Pista B** | `M7_CarryMom_Perp` | `M7_L168_H12_BTCDIR` | `1 / 6` (`G1`) | `+0.8689` (`daily_mtm`) / `+0.9691` (`trade`) | `+$331.66` (`+16.58%`) | `1.0000` | `0.00049975` (`0/2,000` hits) | **`FALSADO_KILL`** |

**Decisión ejecutiva global de Fase 0D:** **`NO-GO / KILL`** en ambas pistas. Ni `M6_BreakoutFlow` ni `M7_CarryMom_Perp` superan el estándar mínimo `6/6` compuertas OOS requerido para avanzar a implementación en Rust ni a despliegue en producción.

### 1.2 Presupuesto estadístico acumulado (`M_cum_v6uv`)

| Concepto | Valor | Desglose |
| :--- | :---: | :--- |
| Presupuesto previo acumulado (`k_prev`) | `12` | Fases 0B + 0C |
| Configuraciones Pista A (`k_m6`) | `8` | `L_brk in {24, 48}` x `btc_mode in {BOTH, BTC_TREND}` x `exit_style in {TP_15_30, TP_20_40}` |
| Configuraciones Pista B (`k_m7`) | `8` | `L_mom in {72, 168}` x `H_reb in {12, 24}` x `port_mode in {CROSS_LS_NEUTRAL, BTC_REGIME_DIR}` |
| Configuraciones Fase 0D (`k_phase0d`) | `16` | `k_m6 + k_m7` |
| **Presupuesto acumulado total (`M_cum_v6uv`)** | **`28`** | `12 -> 28`; parámetro `k_total = 28` aplicado en `holm_bonferroni` |
| Matriz total ejecutada en grilla | `96` corridas | `16` configuraciones x `2` splits (`TRAIN`, `OOS`) x `3` escenarios (`BASE [10/25 bps]`, `STRESS [20/50 bps]`, `PANIC [40/100 bps]`) |

### 1.3 Inventario completo de entregables verificados

| Archivo | Líneas | Bytes | SHA-256 (minúsculas) | Rol en Fase 0D |
| :--- | :---: | :---: | :--- | :--- |
| `scripts/research/m6_signals.py` | `346` | `18,482` | `7dc3b8f73e577e61a28b17d20678f6c1f3d7970abed17b04ccdd6919ad12c9b9` | Escáner causal 1h de señales M6 y pool placebo OOS (E8 cero-float) |
| `scripts/research/m6_engine.py` | `347` | `26,544` | `d16a57644ca498b7e95cda15a04027395bde72632afe41fea5b94ae6645bdaf1` | Simulador 5m/15m M6, BE/TP1/TP2/Time-Stop/R5/G5 dual (E8 cero-float) |
| `scripts/research/m7_signals.py` | `332` | `20,454` | `e5581bfbe100c8847e66d18c850705cd3e072dbfa5acd5c556dbe7fed57e3fe3` | Escáner causal 12h/24h de momentum/carry M7 y precomputación placebo (E8 cero-float) |
| `scripts/research/m7_engine.py` | `336` | `22,513` | `00093d54c4986142c760ea808d51b0e40f580e4d11e2278fa9047436d87809b4` | Motor de portafolio M7 con histéresis, stop 8% 15m y G5 dual (E8 cero-float) |
| `scripts/research/phase0d_ablation.py` | `344` | `27,595` | `77185cb0d32a24d9799b12857bfa759f8c08a0845dfc7bb6d3ecb589801744ad` | Orquestador determinista de grilla, selección Train, Holm-28, placebo, sensibilidad y L5 |
| `tests/test_phase0d_suite.py` | `327` | `26,337` | `bbd230a10d91eccb6af969b3224147c152aa4c5df53a886716918b2cae6290e1` | Suite adversarial de 7 grupos (causality, `Fraction` oráculo, tie-breaks, G5, AST, 2x SHA-256) |
| `data_local/phase0d_results.json` | `8,952` | `349,635` | `c47c64511bb00748d7f121348593ccf52f3bc75d592aae7ceb65e20c503e0838` | Salida canónica completa (`RUN1 == RUN2` bit-idéntica) |
| `data_local/phase0d_summary.csv` | `97` | `27,575` | `8d0a0f75f72e6b7e836799d137682a8144e0524283df3196473a17a69304955a` | Tabla resumen (`1` cabecera + `96` filas ordenadas, `RUN1 == RUN2` bit-idéntica) |

---

## Sección 2 — Auditoría Matemática E8 y Trazabilidad Fórmula -> `archivo:linea`

### 2.1 Trazabilidad de implementación (`archivo:linea`)

| Pista / Módulo | Componente o fórmula auditada | Trazabilidad exacta |
| :--- | :--- | :--- |
| **M6 Señales** | Umbrales de veto de funding (`15 bps` estándar = `150_000`; `10 bps` intervalo 1h = `100_000`) | `scripts/research/m6_signals.py:30-31`, `_is_funding_vetoed` (`L80-88`, llamada `L193`) |
| **M6 Señales** | Filtro causal de régimen BTC `SMA(72)` sobre cierre 1h (`+1 / -1 / 0`) | `scripts/research/m6_signals.py:109-117` (`build_btc_sma72_map`) |
| **M6 Señales** | Escáner causal `scan_m6_signals`: contiguidad 48h, higiene `<= $5.50`, liquidez 24h Bybit `>= $20M` / Binance `>= $50M`, basis `<= 100 bps` | `scripts/research/m6_signals.py:125-201` (`L146-169`) |
| **M6 Señales** | `ATR_14` y `delta_stop = clamp(2 * ATR_14 / close, 3%, 8%)` | `scripts/research/m6_signals.py:170-172` |
| **M6 Señales** | `ER_12h >= 0.35`, expansión de volumen `turnover * 16 >= sum24`, Donchian `24h/48h` + `TBS` (`>= 0.55` / `<= 0.45`) y filtrado por split | `scripts/research/m6_signals.py:178-192`, `filter_m6_signals` (`L204-219`) |
| **M6 Motor** | Fees (`maker = 2.0 bps = 20_000`, `taker = 5.5 bps = 55_000`), multiplicadores `LIQ` (`33.833333%` / `166.166667%`) y choque `G5_SHOCK_LOSS_E8 = 25_555_000` (`25.555%`) | `scripts/research/m6_engine.py:27-29` |
| **M6 Motor** | Tie-break intrabar pesimista (`LIQ` > `STOP`/`BE_STOP` > `TP1`/`TP2` en 5m + cobertura 15m mark) y Time-Stop (`864` barras 5m = 72h) | `scripts/research/m6_engine.py:112-119` (`_check_bar_risk`), `L122-157` (`_simulate_trajectory`) |
| **M6 Motor** | MTM 15m, MDD total y subperiodos Q3/Q4, y choque dual G5 direccional (`+-25%`) y bruto simultáneo (`-25.555%`) | `scripts/research/m6_engine.py:181-215` (`_compute_mtm_and_g5`) |
| **M6 Motor** | Sizing `N_entry = min(15%*W_eq, max(0, 30%*W_eq - open_n), 0.75%*W_eq/(delta_stop+0.46%))`, regla R5 anti-dust (`2 -> 1 -> dust`) y funding bidireccional `(qty1+qty2)/qty2 * mark * rate` | `scripts/research/m6_engine.py:257`, `L261-267`, `L271-273` |
| **M7 Señales** | Constantes `MAX_CARRY_RATE_E8 = 10_000` (`+1.0 bp`), `MIN_MAD_FLOOR_E8 = 50_000` (`5 bps`), `EMERG_STOP_LONG_E8 = 92_000_000`, `EMERG_STOP_SHORT_E8 = 108_000_000`, `LIQ_*` | `scripts/research/m7_signals.py:27-32` |
| **M7 Señales** | Escáner causal `scan_m7_epochs`: `ret_l` (`L159`), `mad_l` (`L160`), `score_l = ret_l / max(mad_l, 5 bps)` (`L161`), filtro de carry favorable + bloqueo `1h` (`L162-165`) | `scripts/research/m7_signals.py:109-175` |
| **M7 Señales** | Resolución causal de precio de ejecución `5m` (`get_m7_exec_price`) y precomputación exacta de trayectorias placebo OOS | `scripts/research/m7_signals.py:178-184`, `L187-246` |
| **M7 Motor** | Constantes `TAKER_FEE_E8 = 55_000` (`5.5 bps`), `G5_SHOCK_LOSS_E8 = 25_555_000`, `COOLDOWN_MS = 24 * MS_1H` | `scripts/research/m7_engine.py:29-31` |
| **M7 Motor** | Liquidación bidireccional de funding `_settle_funding` y MTM 15m + Q3/Q4 MDD + choque dual G5 `_update_mtm_and_g5` | `scripts/research/m7_engine.py:90-99`, `L121-143` |
| **M7 Motor** | Rebalanceo 12h/24h, histéresis (`top-4`/`top-5`), tope bruto `30% * W_eq`, chequeo intrabar 15m (`LIQ` / `EMERG_STOP 8%`) y simulador rápido placebo | `scripts/research/m7_engine.py:146-242` (`L170`, `L210-225`), `L245-278` |
| **Orquestador** | Presupuesto `K_CUM_V6UV = 28`, dual `t_NW` (`trade` + `daily_mtm`), compuertas `G1-G6` Fase 0D, auditoría `L5`, placebos `M6`/`M7` y `holm_bonferroni(..., k_total=28)` | `scripts/research/phase0d_ablation.py:31`, `L46-59`, `L83-95`, `L98-115`, `L125-168`, `L213` |
| **Suite QA** | Verificación independiente `Fraction` (funding y Holm-28), G5, tie-breaks, anti-lookahead, AST cero-float y determinismo 2x SHA-256 | `tests/test_phase0d_suite.py:67-326` |

### 2.2 Escala crítica de `funding_rate_e8` y verificación contra oráculo `Fraction`

1. **Separación estricta de escalas E8:**
   - En los archivos `data_local/bybit_funding/*.jsonl`, el campo `funding_rate_e8` almacena la **tasa decimal multiplicada por `10^8`** (`rate * E8`). Por tanto:
     - `1.0 bp` (`0.0001`) `= 10_000 E8` (`MAX_CARRY_RATE_E8 = 10_000` en `m7_signals.py:27`)
     - `10.0 bps` (`0.0010`) `= 100_000 E8` (`FUND_VETO_1H_E8 = 100_000` en `m6_signals.py:31`)
     - `15.0 bps` (`0.0015`) `= 150_000 E8` (`FUND_VETO_STD_E8 = 150_000` en `m6_signals.py:30`)
   - En contraste, `v6uv_common.bps_e8(num, den)` (`scripts/research/v6uv_common.py:106-108`) computa **basis points multiplicados por `10^8`**, es decir `(num / den) * 10_000 * E8`, donde `1.0 bp = 100_000_000 E8` y `100 bps = 100 * E8` (utilizado para `MAX_BASIS_BPS_E8 = 100 * E8` y `slippage_bps_e8` en `l5_census_report.json`).
   - En Fase 0D ambas escalas jamás se mezclan ni se comparan directamente; los vetos de funding y liquidaciones de caja emplean exclusivamente `rate * E8`.

2. **Verificación contra oráculo `fractions.Fraction` (`tests/test_phase0d_suite.py:127-197`):**
   - Frente a la aritmética racional exacta `round(Fraction(-side * qty_e8 * mark_px_e8 * rate_e8, E8 * E8))`, tanto `m6_engine.py` como `m7_engine.py` presentan diferencia máxima `<= 1 E8` (`1e-8` USD) atribuible únicamente a la descomposición secuencial `mul_e8(mul_e8(qty, mark), rate)` con redondeo half-to-even, `drift_e8 = 0`, y signo bidireccional exacto (`funding > 0` si y solo si `side * rate < 0`: long cobra cuando `rate < 0`, short cobra cuando `rate > 0`).
   - Los umbrales de frontera (`149_999` vs `150_000`, `99_999` vs `100_000`, `10_000` vs `10_001`, y bloqueo estricto `fr > 0` / `fr < 0` en intervalo `1h`) pasaron todas las pruebas adversariales sin desviación.

### 2.3 Nota forense sobre compuerta G5 (choque dual y mecánica intrabar/histéresis)

- **Acotamiento matemático de entrada (`L_gross = 30% * W_eq`):** Bajo la restricción de exposición bruta máxima de `30%` sobre el patrimonio `W_eq`, un choque instantáneo de `25.555%` (`25%` salto adverso + `0.555%` costo de liquidación/cierre) acota la pérdida instantánea de entrada a `0.30 * 25.555% = 7.6665%` de `W_eq` (`7_666_500 E8`), garantizando `0` liquidaciones tanto bajo choque direccional correlacionado (`squeeze_liquidations_dir = 0`) como bajo choque bruto simultáneo (`squeeze_liquidations_gross = 0`) en las `96/96` corridas ejecutadas de M6 y M7.
- **Efecto de valorización MTM con histéresis en M7:** Entre rebalanceos de 12h/24h, las posiciones retenidas por histéresis no se recortan en tamaño si su valor de mercado crece o si el patrimonio MTM retrocede ligeramente por pérdidas no realizadas en otras patas. Como resultado, el pico de pérdida instantánea bruta observada sobre `eq_mtm` en `M7_L168_H12_BTCDIR` alcanzó **`9.54%`** (`9_539_015 E8`) en OOS Base y **`9.63%`** (`9_629_548 E8`) en Train Base (y en el conjunto del grid M7 llegó hasta `11.37%` en `M7_L168_H24_NEUTRAL` OOS Base). En todos los casos se mantuvo por debajo del umbral `12.00%` y con **`0` liquidaciones** (`M6_L48_BTCTREND_TP1530` registró pico instantáneo de `$158.78` = `7.94%` de `$2,000` en OOS Base y `$188.82` = `9.44%` en Train Base, igualmente con `0` liquidaciones).
- **Causa del rechazo en G5:** Aunque la parte de liquidaciones se cumple (`0` dir / `0` gross), `squeeze_mdd_dir_e8` y `squeeze_mdd_gross_e8` evalúan el drawdown acumulado desde el **pico histórico** (`max_t((peak - (eq_mtm - loss_shock)) / peak)`). Al superponerse el choque instantáneo de `25.555%` sobre el drawdown MTM preexistente (`23.07%` en M6, `15.59%` en M7), el drawdown de estrés alcanza **`28.64%`** en M6 y **`22.00%`** en M7, excediendo el techo institucional `<= 12.00%`.

---

## Sección 3 — Pista A: `M6_BreakoutFlow` (`K = 8`)

### 3.1 Diagnóstico del escáner causal (`scan_m6_signals`)

| Métrica de escaneo (`92` símbolos) | Conteo | Porcentaje sobre barras evaluadas | Causa / filtro aplicado |
| :--- | :---: | :---: | :--- |
| `bars_checked` | `750,798` | `100.00%` | Barras 1h válidas en ventana `[window_start_ms, window_end_ms)` con `idx >= 48` |
| `rej_contiguity` | `0` | `0.00%` | Huecos en ventana 48h o `close <= 0` |
| `rej_hygiene` | `54,737` | `7.29%` | `min_notional > $5.50` o `qty_step * close > $5.50` |
| `rej_liquidity` | `505,662` | `67.35%` | Turnover 24h Bybit `< $20M` o quote volume 24h Binance `< $50M` |
| `rej_basis` | `663` | `0.09%` | `|mark - index| / index > 100 bps` |
| **`eligible_bars`** | **`189,736`** | **`25.27%`** | Universo elegible tras filtros previos (y fuente del pool placebo OOS: `89,915`) |
| `rej_er` | `120,646` | `16.07%` | `ER_12h < 0.35` |
| `rej_volume` | `51,990` | `6.92%` | `turnover_1h * 16 < sum_24h_turnover` |
| `rej_breakout_tbs` | `13,880` | `1.85%` | Sin ruptura Donchian 24h o sin confirmación `TBS >= 0.55` / `<= 0.45` |
| `rej_funding` | `8` | `0.00%` | Veto de funding adverso (`>= 15 bps` o `>= 10 bps` en 1h) |
| **`signals_count`** | **`3,212`** | **`0.43%`** | Señales causales emitidas (`placebo_oos_count = 89,915`) |

### 3.2 Tabla completa `K = 8` de Pista A (`M6_BreakoutFlow`)

*(Unidades monetarias en USD sobre capital inicial `$2,000.00`; `SqMDD_dir%` y `SqMDD_grs%` corresponden a `squeeze_mdd_dir` y `squeeze_mdd_gross`; `t_NW_trade` es el estadístico primario de M6).*

#### 3.2.1 Split `TRAIN` — Escenario `BASE` (`10 / 25 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_tr` | `t_NW_dy` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M6_L24_BOTH_TP1530` | 328 | 248 | 288 | 43.29% | 137.47 | 79.67 | -5.53 | 52.28 | 2.61% | 1.0293 | 11.48% | 18.38% | 18.38% | 0.2844 | 0.3662 | — | 0 |
| `M6_L24_BOTH_TP2040` | 303 | 236 | 231 | 38.61% | 203.37 | 75.10 | -11.70 | 116.57 | 5.83% | 1.0641 | 10.81% | 17.76% | 17.76% | 0.5321 | 0.5949 | — | 0 |
| `M6_L24_BTCTREND_TP1530` | 287 | 214 | 260 | 46.34% | 343.54 | 74.59 | -6.74 | 262.21 | 13.11% | 1.1719 | 9.92% | 16.76% | 16.76% | 1.1007 | 1.1653 | — | 0 |
| `M6_L24_BTCTREND_TP2040` | 252 | 194 | 322 | 38.89% | 181.49 | 64.28 | -9.97 | 107.24 | 5.36% | 1.0723 | 9.32% | 16.27% | 16.27% | 0.5050 | 0.5644 | — | 0 |
| `M6_L48_BOTH_TP1530` | 286 | 225 | 207 | 44.06% | 275.81 | 76.00 | -8.54 | 191.27 | 9.56% | 1.1138 | 12.40% | 19.10% | 19.10% | 0.9339 | 1.0043 | — | 0 |
| `M6_L48_BOTH_TP2040` | 262 | 211 | 265 | 38.17% | 130.07 | 64.78 | -10.69 | 54.60 | 2.73% | 1.0339 | 10.27% | 16.96% | 17.04% | 0.3317 | 0.4487 | — | 0 |
| **`M6_L48_BTCTREND_TP1530`** | **256** | **203** | **224** | **45.70%** | **453.07** | **71.09** | **-7.19** | **374.79** | **18.74%** | **1.2551** | **7.21%** | **14.31%** | **14.31%** | **1.7001** | **1.7085** | — | **0** |
| `M6_L48_BTCTREND_TP2040` | 233 | 187 | 281 | 38.20% | 106.79 | 59.37 | -11.54 | 35.88 | 1.79% | 1.0256 | 10.18% | 16.79% | 16.79% | 0.2423 | 0.3054 | — | 0 |

*Selección en Train (`qualifying_count = 8/8` con `net_pnl > 0` y `n_indep_4h >= 50`):* `M6_L48_BTCTREND_TP1530` fue seleccionada determinísticamente por mayor `t_NW_trade = 1.7001` (`+$374.79`).

#### 3.2.2 Split `OOS` — Escenario `BASE` (`10 / 25 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_tr` | `t_NW_dy` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M6_L24_BOTH_TP1530` | 317 | 248 | 236 | 41.32% | -154.96 | 67.37 | -1.13 | -223.46 | -11.17% | 0.8574 | 15.63% | 21.73% | 21.98% | -0.9385 | -0.9991 | 1.0000 | 0 |
| `M6_L24_BOTH_TP2040` | 273 | 218 | 312 | 33.33% | -211.19 | 59.45 | -1.24 | -271.88 | -13.59% | 0.8259 | 18.36% | 24.44% | 24.86% | -1.0657 | -1.0812 | 1.0000 | 0 |
| `M6_L24_BTCTREND_TP1530` | 267 | 199 | 316 | 39.70% | -187.74 | 61.01 | -1.32 | -250.06 | -12.50% | 0.8230 | 17.42% | 23.82% | 23.82% | -1.0533 | -0.9180 | 1.0000 | 0 |
| `M6_L24_BTCTREND_TP2040` | 232 | 180 | 391 | 32.33% | -254.84 | 54.67 | -1.50 | -311.02 | -15.55% | 0.7814 | 18.28% | 24.46% | 24.69% | -1.1646 | -0.9883 | 1.0000 | 0 |
| `M6_L48_BOTH_TP1530` | 297 | 234 | 236 | 37.37% | -344.95 | 63.23 | -2.62 | -410.81 | -20.54% | 0.7401 | 23.69% | 29.18% | 29.34% | -1.6930 | -1.7686 | 1.0000 | 0 |
| `M6_L48_BOTH_TP2040` | 264 | 216 | 265 | 32.95% | -235.33 | 58.80 | -2.86 | -296.98 | -14.85% | 0.8134 | 18.76% | 24.95% | 24.95% | -1.0413 | -1.0125 | 1.0000 | 0 |
| **`M6_L48_BTCTREND_TP1530`** | **241** | **187** | **319** | **36.10%** | **-373.95** | **55.87** | **-2.49** | **-432.31** | **-21.62%** | **0.6838** | **23.07%** | **28.64%** | **28.64%** | **-2.0357** | **-1.8315** | **1.0000** | **0** |
| `M6_L48_BTCTREND_TP2040` | 218 | 175 | 353 | 29.36% | -358.50 | 51.82 | -2.63 | -412.95 | -20.65% | 0.7027 | 23.06% | 28.56% | 28.56% | -1.7251 | -1.4968 | 1.0000 | 0 |

#### 3.2.3 Split `OOS` — Escenario `STRESS` (`20 / 50 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_tr` | `t_NW_dy` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M6_L24_BOTH_TP1530` | 320 | 251 | 229 | 40.31% | -316.33 | 66.11 | -1.21 | -383.65 | -19.18% | 0.7676 | 21.32% | 27.31% | 27.31% | -1.6394 | -1.5158 | — | 0 |
| `M6_L24_BOTH_TP2040` | 269 | 217 | 333 | 33.46% | -332.61 | 57.08 | -1.23 | -390.92 | -19.55% | 0.7531 | 22.94% | 28.78% | 28.90% | -1.5607 | -1.4893 | — | 0 |
| `M6_L24_BTCTREND_TP1530` | 272 | 201 | 308 | 37.87% | -371.43 | 59.29 | -1.64 | -432.36 | -21.62% | 0.7107 | 23.65% | 29.54% | 29.54% | -1.9153 | -1.6599 | — | 0 |
| `M6_L24_BTCTREND_TP2040` | 235 | 182 | 372 | 31.06% | -393.49 | 53.29 | -1.91 | -448.69 | -22.43% | 0.6970 | 24.37% | 29.99% | 30.17% | -1.7319 | -1.4935 | — | 0 |
| `M6_L48_BOTH_TP1530` | 299 | 236 | 226 | 36.79% | -455.58 | 61.87 | -2.13 | -519.59 | -25.98% | 0.6832 | 28.77% | 33.96% | 33.96% | -2.1176 | -2.1041 | — | 0 |
| `M6_L48_BOTH_TP2040` | 268 | 217 | 260 | 31.34% | -411.55 | 57.22 | -2.20 | -470.97 | -23.55% | 0.7154 | 25.44% | 30.96% | 30.96% | -1.7851 | -1.6037 | — | 0 |
| **`M6_L48_BTCTREND_TP1530`** | **246** | **191** | **319** | **34.55%** | **-516.08** | **53.96** | **-2.43** | **-572.47** | **-28.62%** | **0.5994** | **29.73%** | **34.86%** | **34.86%** | **-2.6601** | **-2.3989** | — | **0** |
| `M6_L48_BTCTREND_TP2040` | 219 | 173 | 339 | 28.31% | -480.10 | 50.58 | -2.43 | -533.12 | -26.66% | 0.6343 | 28.60% | 33.73% | 33.73% | -2.2354 | -1.9608 | — | 0 |

#### 3.2.4 Split `OOS` — Escenario `PANIC` (`40 / 100 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_tr` | `t_NW_dy` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M6_L24_BOTH_TP1530` | 334 | 258 | 236 | 36.23% | -681.30 | 63.76 | -0.68 | -745.73 | -37.29% | 0.6026 | 38.99% | 43.58% | 43.58% | -3.3425 | -3.1104 | — | 0 |
| `M6_L24_BOTH_TP2040` | 274 | 217 | 339 | 31.02% | -621.67 | 55.38 | -1.19 | -678.24 | -33.91% | 0.6156 | 36.59% | 41.39% | 41.46% | -2.8973 | -2.7572 | — | 0 |
| `M6_L24_BTCTREND_TP1530` | 278 | 203 | 337 | 35.25% | -689.81 | 56.57 | -1.53 | -747.91 | -37.40% | 0.5516 | 38.01% | 42.73% | 42.73% | -3.4131 | -3.0588 | — | 0 |
| `M6_L24_BTCTREND_TP2040` | 241 | 182 | 347 | 29.46% | -602.10 | 51.52 | -1.99 | -655.61 | -32.78% | 0.5956 | 34.03% | 38.96% | 39.02% | -2.6242 | -2.2484 | — | 0 |
| `M6_L48_BOTH_TP1530` | 310 | 244 | 179 | 33.23% | -749.13 | 58.05 | -2.02 | -809.20 | -40.46% | 0.5458 | 42.39% | 46.61% | 46.61% | -3.4923 | -3.2685 | — | 0 |
| `M6_L48_BOTH_TP2040` | 267 | 214 | 236 | 29.96% | -670.53 | 53.14 | -2.11 | -725.78 | -36.29% | 0.5841 | 39.60% | 44.21% | 44.21% | -2.9868 | -2.8072 | — | 0 |
| **`M6_L48_BTCTREND_TP1530`** | **253** | **195** | **294** | **32.41%** | **-789.36** | **52.00** | **-2.37** | **-843.73** | **-42.19%** | **0.4744** | **42.82%** | **47.09%** | **47.09%** | **-4.0195** | **-3.6116** | — | **0** |
| `M6_L48_BTCTREND_TP2040` | 226 | 177 | 316 | 26.99% | -694.97 | 48.82 | -2.59 | -746.38 | -37.32% | 0.5317 | 38.67% | 43.13% | 43.13% | -3.0551 | -2.6690 | — | 0 |

#### 3.2.5 Comportamiento `TRAIN` bajo estrés (`STRESS` y `PANIC`)

En Train bajo fricción `STRESS` (`20 / 50 bps`), `6/8` configuraciones retuvieron PnL neto positivo marginal (`$2.40` a `$155.08`, destacando la seleccionada con `+$155.08` / `+7.75%`, `PF = 1.1007`, `t_NW_trade = 0.7704`), mientras `2/8` pasaron a negativo (`-$44.84` y `-$17.35`). Bajo `PANIC` (`40 / 100 bps`), `8/8` configuraciones fueron negativas en Train (`-$86.95` a `-$339.44`).

| Config ID | `TRAIN STRESS`: `n_tr` / `ind4h` | `Neto ($)` / `Ret%` | `PF` / `MDD%` | `t_NW_tr` / `t_NW_dy` | `TRAIN PANIC`: `n_tr` / `ind4h` | `Neto ($)` / `Ret%` | `PF` / `MDD%` | `t_NW_tr` / `t_NW_dy` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M6_L24_BOTH_TP1530` | 333 / 247 | -44.84 / -2.24% | 0.9761 / 11.58% | -0.1150 / -0.0547 | 338 / 259 | -339.44 / -16.97% | 0.8309 / 22.46% | -1.3767 / -1.3597 | 0 |
| `M6_L24_BOTH_TP2040` | 300 / 232 | 22.02 / 1.10% | 1.0119 / 9.59% | 0.1649 / 0.2206 | 290 / 225 | -240.88 / -12.04% | 0.8696 / 15.67% | -0.9416 / -0.9189 | 0 |
| `M6_L24_BTCTREND_TP1530` | 292 / 215 | 30.58 / 1.53% | 1.0188 / 13.43% | 0.1858 / 0.2623 | 293 / 215 | -204.25 / -10.21% | 0.8826 / 19.72% | -0.8206 / -0.6905 | 0 |
| `M6_L24_BTCTREND_TP2040` | 262 / 202 | 25.71 / 1.29% | 1.0163 / 9.55% | 0.1717 / 0.2402 | 264 / 202 | -276.84 / -13.84% | 0.8306 / 15.84% | -1.1698 / -1.0487 | 0 |
| `M6_L48_BOTH_TP1530` | 288 / 225 | 33.06 / 1.65% | 1.0191 / 14.19% | 0.2373 / 0.3371 | 297 / 232 | -147.19 / -7.36% | 0.9175 / 15.43% | -0.5777 / -0.5004 | 0 |
| `M6_L48_BOTH_TP2040` | 262 / 212 | -17.35 / -0.87% | 0.9896 / 13.66% | -0.0041 / 0.0977 | 273 / 221 | -144.45 / -7.22% | 0.9199 / 12.47% | -0.5855 / -0.4935 | 0 |
| **`M6_L48_BTCTREND_TP1530`** | 255 / 202 | 155.08 / 7.75% | 1.1007 / 11.22% | 0.7704 / 0.7995 | 253 / 199 | -86.95 / -4.35% | 0.9449 / 14.57% | -0.3342 / -0.2909 | 0 |
| `M6_L48_BTCTREND_TP2040` | 235 / 186 | 2.40 / 0.12% | 1.0017 / 10.59% | 0.0790 / 0.1333 | 240 / 188 | -137.51 / -6.88% | 0.9108 / 12.90% | -0.5949 / -0.5148 | 0 |

### 3.3 Autopsia forense `G1–G6` de la candidata seleccionada (`M6_L48_BTCTREND_TP1530`)

- **Degradación Train -> OOS:** La configuración óptima en Train (`+$374.79` / `+18.74%`, `PF = 1.2551`, `WR = 45.70%`, `MDD = 7.21%`, `t_NW_trade = +1.7001`, `39` símbolos) colapsó en OOS Base a la **peor** variante de las 8 (`-$432.31` / `-21.62%`, `PF = 0.6838`, `WR = 36.10%`, `MDD = 23.07%`, `t_NW_trade = -2.0357`, `t_NW_daily = -1.8315`, `40` símbolos; `signals_received = 1,059`, `filled = 241`, `dust = 319`, `risk_skip = 499`). En toda la familia M6, **`8/8` configuraciones perdieron dinero en OOS Base, Stress y Panic**.
- **Atribución de pérdida OOS Base:** Bruto **`-$373.95`** (`-37,394,506,600 E8`), Fees **`-$55.87`** (`5,586,804,362 E8`), Funding **`-$2.49`** (`-249,410,643 E8`), Neto **`-$432.31`** (`-43,230,721,605 E8`). El `86.50%` de la pérdida neta proviene del alfa bruto negativo antes de fricciones.
- **Subperiodos OOS Base (`Q3 Bull` vs `Q4 Bear`):**
  - `Q3 Bull` (`2026-07-01` a `2026-10-01`): `119` trades (`94` indep), Neto `-$228.43` (`-11.42%`), `MDD = 13.89%`, `PF = 0.6608`.
  - `Q4 Bear` (`2026-10-01` a `2026-12-21`): `103` trades (`80` indep), Neto `-$148.29` (`-7.41%`), `MDD = 9.55%`, `PF = 0.7361`.
  - Tramo previo `2026-06-22` a `2026-07-01`: `19` trades, Neto `-$55.59`.
- **Desglose por régimen BTC 30d (OOS Base):** `BEAR` (`97` trades, `-$105.81`, `WR = 38.14%`, `PF = 0.7943`), `BULL` (`81` trades, `-$145.93`, `WR = 37.04%`, `PF = 0.6849`), `NEUTRAL` (`63` trades, `-$180.56`, `WR = 31.75%`, `PF = 0.5363`). Negativo en los tres regímenes.
- **Concentración y estabilidad:** `Top-3% ex = -$631.63` (`-63,162,919,705 E8`, excluidos los `8` mejores trades que aportaron `+$199.32`), `LOSO min = -$475.71` (`-47,571,208,796 E8`, peor símbolo `WLDUSDT`).
- **Placebo Monte Carlo (`B = 2,000`, semilla `20261222`):** `pool_size = 89,915` (filtrado `btc_trend != 0`), `sample_size = 1,059`, `max_abs_drift_e8 = 0`. Se observaron `hits_t_nw = 1,335` (`p_placebo = 1336/2001 = 0.6677`) y `hits_net_pnl = 1,072` (`p_placebo_net_pnl = 1073/2001 = 0.5362`). Distribución placebo `t_NW`: `p05 = -3.0309`, `p50 = -1.6955`, `mean = -1.7095`, `p95 = -0.4082`, `max = +0.8502` (vs observado `-2.0357`); `Net_PnL`: `p05 = -$658.69`, `p50 = -$417.94`, `mean = -$407.94`, `p95 = -$124.00`, `max = +$235.54` (vs observado `-$432.31`).

| Compuerta | Regla Fase 0D | Valor observado (`M6_L48_BTCTREND_TP1530`) | Resultado |
| :--- | :--- | :--- | :---: |
| **G1** | `n_indep_4h >= 100` | `187 >= 100` | **PASS** |
| **G2** | `Net_Base > 0`, `PF >= 1.35`, `Net_Stress > 0` | `-$432.31`, `PF = 0.6838`, `Stress = -$572.47` | **FAIL** |
| **G3** | `Top-3% ex > 0` y `LOSO_min > 0` | `Top-3% ex = -$631.63`, `LOSO_min = -$475.71` (`WLDUSDT`) | **FAIL** |
| **G4** | `MDD <= 12%`, `Q3/Q4 MDD <= 12%`, `Q3/Q4 Ret >= -5%` | `MDD = 23.07%`, `Q3 MDD = 13.89%` (`-11.42%`), `Q4 MDD = 9.55%` (`-7.41%`) | **FAIL** |
| **G5** | `Liq_dir = 0`, `Liq_grs = 0`, `SqMDD_dir/grs <= 12%` | `Liq = 0/0`, `Sq_inst = $158.78` (`7.94%`), pero `SqMDD_dir/grs = 28.64%` | **FAIL** |
| **G6** | `t_NW > 0`, `p_holm_cum28 < 0.01`, `p_placebo < 0.05` | `t_NW_trade = -2.0357`, `t_NW_daily = -1.8315`, `p_holm28 = 1.0`, `p_placebo = 0.6677` | **FAIL** |

---

## Sección 4 — Pista B: `M7_CarryMom_Perp` (`K = 8`)

### 4.1 Diagnóstico del escáner causal (`scan_m7_epochs`)

| Métrica de escaneo (`92` símbolos) | Conteo | Observación técnica |
| :--- | :---: | :--- |
| `total_epochs` / `epochs_24h` | `730` / `365` | Épocas de rebalanceo `12h UTC` / `24h UTC` en 365 días (`67,160` pares símbolo-época) |
| `fail_missing_1h` | `4,308` | Símbolos sin historia 1h válida en época |
| `fail_hygiene` | `4,578` | `min_notional > $5.50` o `qty_step * close > $5.50` |
| `fail_byb_liq` | `40,600` | Turnover 24h Bybit `< $20M` |
| `fail_bin_liq` | `1,792` | Quote volume 24h Binance `< $50M` |
| `fail_basis` | `56` | `|mark - index| / index > 100 bps` |
| `fail_no_funding` | `0` | `0` slots elegibles sin registro previo de funding |
| **`eligible_slots_72`** | **`15,736`** | Slots elegibles con ventana continua `L = 72h` (`long_cands_72 = 5,222`, `short_cands_72 = 4,573`) |
| **`eligible_slots_168`** | **`15,555`** | Slots elegibles con ventana continua `L = 168h` (`long_cands_168 = 5,887`, `short_cands_168 = 5,307`) |

### 4.2 Tabla completa `K = 8` de Pista B (`M7_CarryMom_Perp`)

*(Unidades monetarias en USD sobre capital inicial `$2,000.00`; en M7 el estadístico primario de evaluación es **`t_NW_dy`** (`daily_mtm`) y el secundario es **`t_NW_tr`** (`trade`)).*

#### 4.2.1 Split `TRAIN` — Escenario `BASE` (`10 / 25 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_dy` | `t_NW_tr` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M7_L72_H12_NEUTRAL` | 511 | 286 | 0 | 39.92% | -64.62 | 82.23 | 149.77 | 2.92 | 0.15% | 1.0015 | 14.56% | 17.02% | 21.15% | -0.0250 | 0.0860 | — | 0 |
| `M7_L72_H12_BTCDIR` | 461 | 275 | 0 | 39.91% | 51.68 | 105.69 | 157.39 | 103.38 | 5.17% | 1.0446 | 19.32% | 25.22% | 25.22% | 0.4445 | 0.3812 | — | 0 |
| `M7_L72_H24_NEUTRAL` | 378 | 163 | 0 | 39.42% | -368.48 | 58.76 | 180.04 | -247.21 | -12.36% | 0.8652 | 21.57% | 24.58% | 27.49% | -0.8327 | -0.8107 | — | 0 |
| `M7_L72_H24_BTCDIR` | 315 | 157 | 0 | 39.37% | -231.22 | 67.13 | 160.87 | -137.49 | -6.87% | 0.9243 | 21.41% | 27.72% | 27.72% | -0.1838 | -0.3148 | — | 0 |
| `M7_L168_H12_NEUTRAL` | 423 | 267 | 0 | 38.77% | -124.82 | 69.48 | 147.75 | -46.55 | -2.33% | 0.9757 | 13.87% | 15.71% | 20.26% | -0.0349 | -0.0845 | — | 0 |
| **`M7_L168_H12_BTCDIR`** | **401** | **248** | **0** | **41.90%** | **90.50** | **91.60** | **185.16** | **184.07** | **9.20%** | **1.0930** | **21.19%** | **27.02%** | **27.02%** | **0.5817** | **0.6300** | — | **0** |
| `M7_L168_H24_NEUTRAL` | 311 | 151 | 0 | 35.05% | -432.99 | 45.98 | 97.15 | -381.82 | -19.09% | 0.7495 | 22.67% | 24.97% | 28.49% | -1.2209 | -1.7568 | — | 0 |
| `M7_L168_H24_BTCDIR` | 287 | 155 | 0 | 40.77% | -323.92 | 58.37 | 186.86 | -195.44 | -9.77% | 0.8870 | 21.89% | 27.68% | 27.68% | -0.4181 | -0.5368 | — | 0 |

*Selección en Train (`qualifying_count = 3/8`: `M7_L168_H12_BTCDIR`, `M7_L72_H12_BTCDIR`, `M7_L72_H12_NEUTRAL`):* `M7_L168_H12_BTCDIR` fue seleccionada por mayor `t_NW_daily = 0.5817` (`+$184.07`).

#### 4.2.2 Split `OOS` — Escenario `BASE` (`10 / 25 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_dy` | `t_NW_tr` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M7_L72_H12_NEUTRAL` | 582 | 307 | 0 | 36.94% | -214.50 | 87.00 | 60.55 | -240.95 | -12.05% | 0.9069 | 26.01% | 28.10% | 31.70% | -0.5611 | -0.4999 | 1.0000 | 0 |
| `M7_L72_H12_BTCDIR` | 454 | 278 | 0 | 40.09% | 178.91 | 96.86 | 3.41 | 85.46 | 4.27% | 1.0383 | 17.02% | 23.67% | 23.67% | 0.2791 | 0.3346 | 1.0000 | 0 |
| `M7_L72_H24_NEUTRAL` | 413 | 173 | 0 | 34.87% | -35.25 | 68.69 | 36.76 | -67.18 | -3.36% | 0.9717 | 22.28% | 23.70% | 28.16% | -0.0060 | -0.0386 | 1.0000 | 0 |
| `M7_L72_H24_BTCDIR` | 321 | 163 | 0 | 42.37% | 189.43 | 68.74 | 4.11 | 124.80 | 6.24% | 1.0720 | 17.81% | 23.95% | 23.95% | 0.3260 | 0.4259 | 1.0000 | 0 |
| `M7_L168_H12_NEUTRAL` | 479 | 281 | 0 | 37.79% | 373.13 | 87.48 | 101.90 | 387.56 | 19.38% | 1.1446 | 19.07% | 21.97% | 23.97% | 0.9589 | 0.9218 | 1.0000 | 0 |
| **`M7_L168_H12_BTCDIR`** | **400** | **245** | **0** | **40.25%** | **411.26** | **88.53** | **8.93** | **331.66** | **16.58%** | **1.1727** | **15.59%** | **22.00%** | **22.00%** | **0.8689** | **0.9691** | **1.0000** | **0** |
| `M7_L168_H24_NEUTRAL` | 329 | 163 | 0 | 36.47% | 44.02 | 54.50 | 112.20 | 101.72 | 5.09% | 1.0549 | 20.02% | 23.07% | 25.88% | 0.3734 | 0.3792 | 1.0000 | 0 |
| `M7_L168_H24_BTCDIR` | 272 | 143 | 0 | 43.38% | 492.83 | 60.81 | 9.69 | 441.71 | 22.09% | 1.2903 | 17.21% | 23.66% | 23.66% | 0.9094 | 1.0577 | 1.0000 | 0 |

#### 4.2.3 Split `OOS` — Escenario `STRESS` (`20 / 50 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_dy` | `t_NW_tr` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M7_L72_H12_NEUTRAL` | 583 | 307 | 0 | 36.19% | -355.57 | 83.59 | 55.92 | -383.24 | -19.16% | 0.8518 | 30.32% | 32.26% | 35.68% | -0.9920 | -0.8894 | — | 0 |
| `M7_L72_H12_BTCDIR` | 455 | 278 | 0 | 39.12% | -14.38 | 92.70 | 3.10 | -103.98 | -5.20% | 0.9536 | 20.20% | 26.56% | 26.56% | -0.1896 | -0.1954 | — | 0 |
| `M7_L72_H24_NEUTRAL` | 413 | 173 | 0 | 34.14% | -168.68 | 66.42 | 34.50 | -200.60 | -10.03% | 0.9158 | 24.35% | 25.73% | 30.07% | -0.3128 | -0.3519 | — | 0 |
| `M7_L72_H24_BTCDIR` | 321 | 163 | 0 | 39.88% | 29.69 | 66.42 | 3.88 | -32.85 | -1.64% | 0.9814 | 20.30% | 26.23% | 26.23% | -0.0366 | 0.0206 | — | 0 |
| `M7_L168_H12_NEUTRAL` | 480 | 281 | 0 | 35.62% | 185.64 | 83.96 | 90.54 | 192.22 | 9.61% | 1.0716 | 21.16% | 23.97% | 25.86% | 0.5600 | 0.5366 | — | 0 |
| **`M7_L168_H12_BTCDIR`** | **401** | **245** | **0** | **38.90%** | **197.59** | **84.55** | **8.43** | **121.47** | **6.07%** | **1.0624** | **17.30%** | **23.58%** | **23.58%** | **0.3452** | **0.4242** | — | **0** |
| `M7_L168_H24_NEUTRAL` | 329 | 163 | 0 | 34.65% | -95.95 | 52.56 | 106.77 | -41.73 | -2.09% | 0.9778 | 20.85% | 23.87% | 26.64% | 0.1494 | -0.0195 | — | 0 |
| `M7_L168_H24_BTCDIR` | 272 | 143 | 0 | 40.81% | 360.07 | 59.16 | 9.36 | 310.27 | 15.51% | 1.2012 | 18.56% | 24.60% | 24.60% | 0.6694 | 0.7954 | — | 0 |

#### 4.2.4 Split `OOS` — Escenario `PANIC` (`40 / 100 bps`)

| Config ID | `n_tr` | `ind4h` | `dust` | `WR%` | Bruto ($) | Fees ($) | Fund ($) | Neto ($) | `Ret%` | `PF` | `MDD%` | `SqMDD_dir%` | `SqMDD_grs%` | `t_NW_dy` | `t_NW_tr` | `p_holm28` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M7_L72_H12_NEUTRAL` | 586 | 307 | 0 | 32.25% | -653.59 | 76.81 | 47.37 | -683.03 | -34.15% | 0.7356 | 40.42% | 42.47% | 45.01% | -1.9918 | -1.8337 | — | 0 |
| `M7_L72_H12_BTCDIR` | 455 | 278 | 0 | 36.04% | -345.73 | 84.80 | 2.52 | -428.02 | -21.40% | 0.8100 | 29.01% | 34.66% | 34.66% | -1.1057 | -1.2344 | — | 0 |
| `M7_L72_H24_NEUTRAL` | 413 | 173 | 0 | 30.75% | -407.43 | 62.35 | 30.59 | -439.18 | -21.96% | 0.8175 | 28.01% | 30.10% | 33.09% | -0.9049 | -0.9706 | — | 0 |
| `M7_L72_H24_BTCDIR` | 321 | 163 | 0 | 36.45% | -249.25 | 62.12 | 3.52 | -307.86 | -15.39% | 0.8313 | 25.46% | 31.02% | 31.02% | -0.7251 | -0.7619 | — | 0 |
| `M7_L168_H12_NEUTRAL` | 480 | 281 | 0 | 32.71% | -120.69 | 77.96 | 81.01 | -117.63 | -5.88% | 0.9562 | 23.95% | 26.79% | 29.65% | -0.1357 | -0.1520 | — | 0 |
| **`M7_L168_H12_BTCDIR`** | **404** | **246** | **0** | **35.89%** | **-167.76** | **77.84** | **7.35** | **-238.26** | **-11.91%** | **0.8806** | **24.80%** | **30.67%** | **30.67%** | **-0.6702** | **-0.6310** | — | **0** |
| `M7_L168_H24_NEUTRAL` | 329 | 163 | 0 | 31.31% | -286.44 | 49.94 | 99.77 | -236.61 | -11.83% | 0.8762 | 23.08% | 25.82% | 28.93% | -0.1778 | -0.6102 | — | 0 |
| `M7_L168_H24_BTCDIR` | 272 | 143 | 0 | 36.40% | 90.44 | 55.71 | 9.09 | 43.82 | 2.19% | 1.0274 | 22.82% | 28.55% | 28.55% | 0.1423 | 0.2131 | — | 0 |

#### 4.2.5 Comportamiento `TRAIN` bajo estrés (`STRESS` y `PANIC`)

| Config ID | `TRAIN STRESS`: `n_tr` / `ind4h` | `Fund ($)` | `Neto ($)` / `Ret%` | `PF` / `MDD%` | `t_NW_dy` / `t_NW_tr` | `TRAIN PANIC`: `n_tr` / `ind4h` | `Fund ($)` | `Neto ($)` / `Ret%` | `PF` / `MDD%` | `t_NW_dy` / `t_NW_tr` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `M7_L72_H12_NEUTRAL` | 511 / 286 | 144.81 | -151.61 / -7.58% | 0.9252 / 15.90% | -0.5475 / -0.4787 | 512 / 287 | 136.16 | -433.71 / -21.69% | 0.7911 / 23.92% | -1.5943 / -1.6404 |
| `M7_L72_H12_BTCDIR` | 464 / 277 | 154.00 | -117.68 / -5.88% | 0.9501 / 20.99% | -0.0881 / -0.1781 | 465 / 277 | 146.24 | -471.02 / -23.55% | 0.8034 / 30.61% | -1.0770 / -1.2184 |
| `M7_L72_H24_NEUTRAL` | 378 / 163 | 176.73 | -352.96 / -17.65% | 0.8094 / 25.31% | -1.1912 / -1.2215 | 379 / 163 | 170.46 | -545.55 / -27.28% | 0.7108 / 32.75% | -1.8777 / -2.0431 |
| `M7_L72_H24_BTCDIR` | 318 / 158 | 155.59 | -279.28 / -13.96% | 0.8490 / 23.91% | -0.6070 / -0.7864 | 319 / 158 | 148.13 | -520.04 / -26.00% | 0.7272 / 30.89% | -1.4058 / -1.6344 |
| `M7_L168_H12_NEUTRAL` | 426 / 268 | 143.49 | -189.99 / -9.50% | 0.9019 / 14.69% | -0.5110 / -0.6074 | 425 / 268 | 135.77 | -422.11 / -21.11% | 0.7867 / 22.54% | -1.3506 / -1.5555 |
| **`M7_L168_H12_BTCDIR`** | 406 / 250 | 179.86 | -41.33 / -2.07% | 0.9796 / 23.01% | 0.0578 / 0.0027 | 406 / 250 | 172.25 | -374.73 / -18.74% | 0.8210 / 31.08% | -0.8170 / -1.0685 |
| `M7_L168_H24_NEUTRAL` | 311 / 151 | 94.85 | -460.40 / -23.02% | 0.7028 / 25.94% | -1.5126 / -2.1820 | 312 / 151 | 91.05 | -623.39 / -31.17% | 0.6195 / 32.81% | -2.1109 / -3.0332 |
| `M7_L168_H24_BTCDIR` | 287 / 155 | 182.05 | -302.58 / -15.13% | 0.8271 / 24.38% | -0.7613 / -0.9103 | 286 / 155 | 175.79 | -501.20 / -25.06% | 0.7221 / 30.03% | -1.4340 / -1.6196 |

### 4.3 Verificación explícita del filtro de carry en M7

- **`total_funding_e8 > 0` en `8/8` configuraciones en Train y `8/8` configuraciones en OOS (`48/48` corridas en total, incluyendo `BASE`, `STRESS` y `PANIC`; cero corridas con financiamiento negativo o nulo).**
- En la candidata seleccionada `M7_L168_H12_BTCDIR`, el financiamiento neto cobrado fue **`+$185.16`** en Train Base (`+$179.86` Stress, `+$172.25` Panic) y **`+$8.93`** en OOS Base (`+$8.43` Stress, `+$7.35` Panic).
- En las variantes market-neutral `L168`, el carry recaudado en OOS Base alcanzó **`+$101.90`** (`M7_L168_H12_NEUTRAL`) y **`+$112.20`** (`M7_L168_H24_NEUTRAL`), reflejando la exposición balanceada continua entre pata larga y corta filtradas por tasa favorable (`|rate| <= 1.0 bp` sin intervalo adverso `1h`).

### 4.4 Autopsia forense `G1–G6` de la candidata seleccionada (`M7_L168_H12_BTCDIR`)

- **Desempeño OOS y resiliencia parcial a fricción:** En OOS Base entregó **`+$331.66`** (`+16.58%`, `PF = 1.1727`, `WR = 40.25%`, `400` trades, `245` indep, `67` símbolos, `62` emergency stops, `0` liquidaciones normales; atribución Bruto `+$411.26`, Fees `-$88.53`, Funding `+$8.93`). Sobrevivió a `OOS STRESS` (`+$121.47` / `+6.07%`, `PF = 1.0624`, `t_NW_daily = +0.3452`) y pasó a negativo solo en `OOS PANIC` (`-$238.26` / `-11.91%`, `PF = 0.8806`, `t_NW_daily = -0.6702`).
- **Asimetría de subperiodos (`Q3 Bull` vs `Q4 Bear`):**
  - `Q3 Bull` (`2026-07-01` a `2026-10-01`): `200` trades (`124` indep), Neto **`-$51.60`** (`-2.58%`), `MDD = 15.59%`, `PF = 0.9467`.
  - `Q4 Bear` (`2026-10-01` a `2026-12-21`): `187` trades (`113` indep), Neto **`+$289.61`** (`+14.48%`), `MDD = 8.55%`, `PF = 1.3039`.
  - Tramo previo `2026-06-22` a `2026-07-01`: `13` trades, Neto `+$93.64`.
- **Desglose por régimen BTC 30d (OOS Base):** La rentabilidad es marcadamente dependiente de caídas sostenidas de BTC: `BEAR` (`145` trades, **`+$400.53`**, `WR = 48.28%`, `PF = 1.5440`), frente a `BULL` (`133` trades, `-$6.63`, `WR = 39.85%`, `PF = 0.9903`) y `NEUTRAL` (`122` trades, `-$62.24`, `WR = 31.15%`, `PF = 0.8760`).
- **Concentración y LOSO:** `LOSO_min = +$164.35 > 0` (peor ticker `FIGHTUSDT`, mostrando diversificación entre símbolos), pero **`Top-3% ex = -$597.56 < 0`**: los `12` trades del `Top-3%` aportaron `+$929.22`, mientras los `388` trades restantes acumulan pérdida neta de `-$597.56`.
- **Placebo Monte Carlo (`B = 2,000`, semilla `20261222`):** Sobre `365` épocas OOS y `sample_slots_total = 1,076` (`max_abs_drift_e8 = 0`), la candidata obtuvo **`0 / 2,000`** réplicas placebo por encima en `t_NW` y **`0 / 2,000`** por encima en `Net_PnL` (**`p_placebo = 1/2001 = 0.00049975 < 0.05`** en ambos criterios). Distribución placebo `t_NW`: `p05 = -3.0472`, `p50 = -1.6430`, `mean = -1.6734`, `p95 = -0.3185`, `max = +0.6207` (vs observado **`+0.8689`**); `Net_PnL`: `p05 = -$839.79`, `p50 = -$563.12`, `mean = -$540.27`, `p95 = -$146.93`, `max = +$315.40` (vs observado **`+$331.66`**).
- **Significancia ajustada:** Pese a superar con holgura al azar contemporáneo, `t_NW_daily = +0.8689` (`p_two_tailed_daily = 0.3849`) y `t_NW_trade = +0.9691` (`p_two_tailed_trade = 0.3325`) no sobreviven a la corrección de multiplicidad acumulada (`p_holm_cum28 = 1.0000 >= 0.01`).

| Compuerta | Regla Fase 0D | Valor observado (`M7_L168_H12_BTCDIR`) | Resultado |
| :--- | :--- | :--- | :---: |
| **G1** | `n_indep_4h >= 100` | `245 >= 100` | **PASS** |
| **G2** | `Net_Base > 0`, `PF >= 1.35`, `Net_Stress > 0` | `+$331.66` (>0) y `Stress = +$121.47` (>0), pero **`PF = 1.1727 < 1.35`** | **FAIL** |
| **G3** | `Top-3% ex > 0` y `LOSO_min > 0` | `LOSO_min = +$164.35` (`FIGHTUSDT`, >0), pero **`Top-3% ex = -$597.56 < 0`** | **FAIL** |
| **G4** | `MDD <= 12%`, `Q3/Q4 MDD <= 12%`, `Q3/Q4 Ret >= -5%` | `Q4 MDD = 8.55%` (`+14.48%`), `Q3 Ret = -2.58%`, pero **`MDD = 15.59%` / `Q3 MDD = 15.59% > 12%`** | **FAIL** |
| **G5** | `Liq_dir = 0`, `Liq_grs = 0`, `SqMDD_dir/grs <= 12%` | `Liq = 0/0`, `Sq_inst = 9.54%` OOS (`9.63%` Train), pero **`SqMDD_dir/grs = 22.00% > 12%`** | **FAIL** |
| **G6** | `t_NW > 0`, `p_holm_cum28 < 0.01`, `p_placebo < 0.05` | `t_NW_daily = +0.8689` (>0), `p_placebo = 0.00049975` (<0.05), pero **`p_holm28 = 1.0 >= 0.01`** | **FAIL** |

---

## Sección 5 — Sensibilidad de Capital (`$200 / $500 / $2,000`) y Cruce Transversal contra Censo L5 Real

### 5.1 Sensibilidad de capital en OOS Base

| Pista (`Config ID`) | Capital | `n_tr` | `ind4h` | `dust` | `Neto ($)` | `Ret%` | `PF` | `MDD%` | `t_NW_tr` | `t_NW_dy` | `drift` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **M6** (`M6_L48_BTCTREND_TP1530`) | `$200` | 248 | 190 | 386 | -39.26 | -19.63% | 0.7181 | 21.13% | -1.7990 | -1.6288 | 0 |
| **M6** (`M6_L48_BTCTREND_TP1530`) | `$500` | 242 | 188 | 337 | -108.91 | -21.78% | 0.6807 | 23.23% | -2.0573 | -1.8600 | 0 |
| **M6** (`M6_L48_BTCTREND_TP1530`) | `$2,000` | 241 | 187 | 319 | -432.31 | -21.62% | 0.6838 | 23.07% | -2.0357 | -1.8315 | 0 |
| **M7** (`M7_L168_H12_BTCDIR`) | `$200` | 400 | 245 | 0 | +33.65 | +16.82% | 1.1770 | 15.32% | +0.9864 | +0.8840 | 0 |
| **M7** (`M7_L168_H12_BTCDIR`) | `$500` | 400 | 245 | 0 | +83.64 | +16.73% | 1.1747 | 15.50% | +0.9790 | +0.8780 | 0 |
| **M7** (`M7_L168_H12_BTCDIR`) | `$2,000` | 400 | 245 | 0 | +331.66 | +16.58% | 1.1727 | 15.59% | +0.9691 | +0.8689 | 0 |

En M6, reducir capital de `$2,000` a `$200` incrementa los rechazos anti-dust R5 de `319` a `386` por el mínimo nocional de `$10` por tramo sin rescatar la rentabilidad (`-19.63%`). En M7, todos los tamaños de slot (`10% * W_eq = $20 / $50 / $200`) superan `$10`, manteniendo `dust = 0`, `400` trades y escalamiento cuasi-lineal de retorno (`+16.82%` a `+16.58%`).

### 5.2 Cruce transversal contra censo L5 real (`l5_census_report.json`)

#### 5.2.1 Pista A — `M6_L48_BTCTREND_TP1530` (`40/40` símbolos presentes en L5; `missing = []`; mediana de profundidad L5 mínima Bybit `med_min_l5_byb = $23,451.30`)

| Lado | Clip ($) | `n` | `Med (bps)` | `Max (bps)` | Exceden `10 bps` | Exceden `20 bps` | Exceden `25 bps` | Exceden `40 bps` | Exceden `50 bps` | Exceden `100 bps` | Headroom `Med @ 10/25/50` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `buy_to_cover` | `$100` | 40 | 1.2401 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +8.76 / +23.76 / +48.76 |
| `buy_to_cover` | `$200` | 40 | 1.6933 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +8.31 / +23.31 / +48.31 |
| `buy_to_cover` | `$500` | 40 | 2.0674 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +7.93 / +22.93 / +47.93 |
| `buy_to_cover` | `$1,000` | 40 | 2.3498 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +7.65 / +22.65 / +47.65 |
| `buy_to_cover` | `$2,000` | 40 | 2.8113 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +7.19 / +22.19 / +47.19 |
| `sell` | `$100` | 40 | 1.1822 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +8.82 / +23.82 / +48.82 |
| `sell` | `$200` | 40 | 1.2381 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +8.76 / +23.76 / +48.76 |
| `sell` | `$500` | 40 | 1.5518 | 12.9032 | 1 | 0 | 0 | 0 | 0 | 0 | +8.45 / +23.45 / +48.45 |
| `sell` | `$1,000` | 40 | 1.8664 | 12.9199 | 1 | 0 | 0 | 0 | 0 | 0 | +8.13 / +23.13 / +48.13 |
| `sell` | `$2,000` | 40 | 2.3308 | 12.9199 | 2 | 0 | 0 | 0 | 0 | 0 | +7.67 / +22.67 / +47.67 |

#### 5.2.2 Pista B — `M7_L168_H12_BTCDIR` (`67/67` símbolos presentes en L5; `missing = []`; mediana de profundidad L5 mínima Bybit `med_min_l5_byb = $4,999.28`)

| Lado | Clip ($) | `n` | `Med (bps)` | `Max (bps)` | Exceden `10 bps` | Exceden `20 bps` | Exceden `25 bps` | Exceden `40 bps` | Exceden `50 bps` | Exceden `100 bps` | Headroom `Med @ 10/25/50` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `buy_to_cover` | `$100` | 67 | 2.0394 | 28.1325 | 3 | 1 | 1 | 0 | 0 | 0 | +7.96 / +22.96 / +47.96 |
| `buy_to_cover` | `$200` | 67 | 2.2159 | 32.5880 | 3 | 1 | 1 | 0 | 0 | 0 | +7.78 / +22.78 / +47.78 |
| `buy_to_cover` | `$500` | 67 | 3.1692 | 41.9241 | 3 | 2 | 2 | 1 | 0 | 0 | +6.83 / +21.83 / +46.83 |
| `buy_to_cover` | `$1,000` | 67 | 3.6617 | 51.7390 | 9 | 2 | 2 | 1 | 1 | 0 | +6.34 / +21.34 / +46.34 |
| `buy_to_cover` | `$2,000` | 67 | 4.3824 | 70.2125 | 11 | 2 | 2 | 1 | 1 | 0 | +5.62 / +20.62 / +45.62 |
| `sell` | `$100` | 67 | 2.1218 | 23.3170 | 3 | 1 | 0 | 0 | 0 | 0 | +7.88 / +22.88 / +47.88 |
| `sell` | `$200` | 67 | 2.3288 | 25.5574 | 3 | 1 | 1 | 0 | 0 | 0 | +7.67 / +22.67 / +47.67 |
| `sell` | `$500` | 67 | 3.0143 | 31.7939 | 4 | 1 | 1 | 0 | 0 | 0 | +6.99 / +21.99 / +46.99 |
| `sell` | `$1,000` | 67 | 3.6864 | 42.9753 | 5 | 2 | 1 | 1 | 0 | 0 | +6.31 / +21.31 / +46.31 |
| `sell` | `$2,000` | 67 | 4.1308 | 66.0983 | 12 | 2 | 2 | 1 | 1 | 0 | +5.87 / +20.87 / +45.87 |

Mientras M6 operó un subconjunto de mayor liquidez L5 (`$23,451.30`, `0/40` excedencias sobre `>= 20 bps`), M7 rotó hacia `67` altcoins con profundidad L5 mediana de apenas `$4,999.28`: aunque las medianas de deslizamiento (`2.04` a `4.38 bps`) se mantienen dentro del supuesto `BASE = 10 bps`, los casos extremos en libro real alcanzan hasta `70.21 bps` en clip `$2,000` (`11–12/67` > `10 bps`, `2/67` > `25 bps`, `1/67` > `50 bps`), lo que confirma que el supuesto `BASE` es optimista para la cola ilíquida de M7 y que el tamaño operativo realista estaría acotado a clips `<= $200–$500` por orden.

---

## Sección 6 — Evidencia Cruda QA y Recomendación Binaria de Siguiente Paso

### 6.1 Evidencia cruda QA verificada

1. **Compilación limpia sin bytecode residual (`py_compile.compile` a tempdir, `0 __pycache__`):** `5/5` módulos de investigación (`m6_signals.py`, `m6_engine.py`, `m7_signals.py`, `m7_engine.py`, `phase0d_ablation.py`) + `tests/test_phase0d_suite.py` -> **OK**.
2. **AST Cero-Float (`assert_zero_float_ast`):** **PASS** en `m6_signals.py`, `m6_engine.py`, `m7_signals.py`, `m7_engine.py` (`0` divisiones `/`, `0` literales `float`, `0` símbolos `float`).
3. **5x `--self-test` (`python -B <módulo> --self-test`):**
   - `m6_signals.py`: `{"module": "m6_signals", "placebo_oos": 68, "self_test": "PASS", "signals": 4}`
   - `m6_engine.py`: `{"max_abs_drift_e8": 0, "module": "m6_engine", "self_test": "PASS"}`
   - `m7_signals.py`: `{"module": "m7_signals", "self_test": "PASS"}`
   - `m7_engine.py`: `{"max_abs_drift_e8": 0, "module": "m7_engine", "self_test": "PASS"}`
   - `phase0d_ablation.py`: `{"m6_trades": 6, "m7_trades": 5, "rows": 96, "self_test": "PASS", "sha256_csv": "8da03422f0e3b91fd53b7baad2a70b8d049f8bee17e5e79940298ee62096e1bf", "sha256_json": "369cb2f56d4c208f044298b30c7e31a275b005ea57984e1f3557c8bf152fe1f5"}`
4. **Suite `unittest` completa (`python -B -m unittest tests/test_phase0a_suite.py tests/test_phase0b_suite.py tests/test_phase0d_suite.py -v`):**
   - `Ran 27 tests in 13.850s` -> **`OK`** (`12` tests 0A + `8` tests 0B + `7` tests adversariales 0D).
5. **2x Corrida Real 365 días (`python -B scripts/research/phase0d_ablation.py --data-dir data_local --out-json data_local/phase0d_results.json --out-csv data_local/phase0d_summary.csv`):**
   - **Run 1:** `EXIT=0`, `ELAPSED_SEC=268.07` (interno `00:04:09`), `global_max_abs_drift_e8=0`, `summary_rows_count=96`
   - **Run 2:** `EXIT=0`, `ELAPSED_SEC=271.50` (interno `00:04:12`), `global_max_abs_drift_e8=0`, `summary_rows_count=96`
   - **Determinismo bit-idéntico `RUN1 == RUN2`:** SHA-256 JSON `c47c64511bb00748d7f121348593ccf52f3bc75d592aae7ceb65e20c503e0838` y CSV `8d0a0f75f72e6b7e836799d137682a8144e0524283df3196473a17a69304955a` confirmados idénticos.
6. **Higiene total de repositorio (`audit_repo_hygiene('.')`):**
   - `ok=true`, `bom_files=[]`, `crlf_files=[]`, `non_utf8_files=[]`, `pycache_dirs=[]`, `pyc_files=[]`, `oversized_py_files={}`.

### 6.2 Recomendación binaria de siguiente paso

- **Decisión binaria:** **`NO AVANZAR A RUST NI A DESPLIEGUE (`deploy`)`** con `M6_BreakoutFlow` ni con `M7_CarryMom_Perp` (`FALSADO_KILL` `1/6` en ambas pistas).
- **Síntesis objetiva de hallazgos:**
  1. **`M6_BreakoutFlow` queda falsado por completo:** sufrió inversión total Train (`+18.74%`) -> OOS (`-21.62%`), perdió en `8/8` configuraciones OOS antes de comisiones (`Bruto -$373.95`), perdió en los tres regímenes BTC (`BULL`, `NEUTRAL`, `BEAR`) y quedó debajo de la mediana del placebo (`p_placebo = 0.6677`). No existe señal rescatable en breakouts direccionales 1h en este universo.
  2. **`M7_CarryMom_Perp` demuestra dos propiedades válidas pero insuficientes:** (a) el filtro de carry eliminó la sangría de funding (`total_funding_e8 > 0` en `48/48` corridas, `8/8` Train y `8/8` OOS), y (b) el ranking momentum-sobre-MAD superó de forma limpia al azar (`0/2,000` iteraciones placebo igualaron su `t_NW` o `Net_PnL`, `p_placebo = 0.00049975`). Sin embargo, falla el estándar institucional por **`PF = 1.1727 < 1.35`**, dependencia total del **`Top-3%` (`Top-3% ex = -$597.56`)**, concentración en **`Q4 Bear` (`+14.48%` vs `Q3 Bull -2.58%`)**, **`MDD = 15.59% > 12%`**, **`SqMDD = 22.00% > 12%`** y **`p_holm_cum28 = 1.0000`**.
- **Opciones disciplinadas bajo presupuesto `M_cum_v6uv = 28`:**
  - **Cierre estricto (recomendado):** Declarar cerrada la investigación de las familias M6 y M7 sin iterar ni ajustar umbrales/filtros sobre OOS (`anti-overfitting` estricto bajo `M_cum_v6uv = 28`).
  - **Alternativa si se abre una nueva fase experimental:** Diseñar únicamente una hipótesis ortogonal desde cero (e.g., estructura neutral a beta/régimen o extracción de carry/dispersión con control estricto de colas y exposición L5) evaluada sobre nueva ventana OOS virgen posterior a `2026-12-21` o heredando explícitamente `M_cum_v6uv >= 28` en la corrección Holm-Bonferroni.
