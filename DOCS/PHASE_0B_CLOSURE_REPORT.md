# VORTEX-ALFA-6-UV — Reporte Forense de Cierre Fase 0B + 0C

- **Fecha de cierre (UTC):** `2026-12-22`
- **Fase:** Fase 0B + 0C — Simulación Offline Exacta E8, Ablación Pre-Registrada `K = 12`, Placebo Monte Carlo `2,000x` y Auditoría Forense
- **Veredicto Ejecutivo Binario:** **`FALSADO_KILL`** (`2 / 6` compuertas `PASS` en OOS Ciego H2: `G4` y `G5` `PASS`; `G1`, `G2`, `G3` y `G6` `FAIL`)
- **Presupuesto Estadístico:** `K = 12` (`M_cum_v6uv: 0 -> 12`, cerrado sin expansión)
- **Candidato Seleccionado en Train (H1):** `P30_BE_TRAS_TP1_BTC_OFF` (selección por *fallback*; `qualifying_count = 0` de 12)
- **Integridad Contable E8:** `global_max_abs_drift_e8 = 0` (`2,075` simulaciones de portafolio: `72` celdas de grilla + `3` niveles de capital + `2,000` iteraciones placebo)
- **Decisión de Ingeniería:** **NO avanzar a Fase 1 Rust** — abortar estrategia Short Exhaustion M1 bajo parámetros congelados (Principio `$0.00` exige `6/6 GO`)

---

## Sección 1 — Veredicto Ejecutivo Binario (`FALSADO_KILL`)

La hipótesis de reversión corta post-pump (*Short Exhaustion M1*) bajo la especificación congelada de Fase 0B queda **formalmente falsada** en el conjunto OOS Ciego (H2). De las seis compuertas obligatorias (`G1..G6`), el candidato único seleccionado causalmente en Train H1 (`P30_BE_TRAS_TP1_BTC_OFF`) aprueba únicamente **2 de 6** (`G4` control de drawdown y `G5` resistencia a *short squeeze* `+25%`), fallando en tamaño muestral independiente (`G1: 12 < 100`), factor de beneficio exacto (`G2: PF = 1.349445 < 1.35`), concentración por operación y símbolo (`G3: ex-top-3% = -$1.30`, `LOSO = -$1.30` al retirar `HBARUSDT`) y significancia estadística ajustada por multiplicidad y placebo (`G6: p_holm_oos = 1.0000`, `p_placebo = 0.159920`).

El presupuesto estadístico de Fase 0B queda **cerrado en `K = 12`** (`M_cum_v6uv: 0 -> 12`). Bajo disciplina cuantitativa estricta, este resultado negativo no se re-optimiza ni se suaviza sobre la ventana OOS ya expuesta.

### 1.1 Embudo del Universo y Partición Temporal Causal

| Dimensión | Valor verificado | Trazabilidad / Regla |
| :--- | :--- | :--- |
| Símbolos en manifiesto Fase 0A (`selected_count`) | `137` | `data_local/census/download_manifest.json` |
| Rechazados por filtro nativo cripto (`rejected_meta_count`) | `39` | Exclusión de contratos no `LinearPerpetual`, `quoteCoin != USDT`, `symbolType not in ("", "innovation")` o `marketRegion != ""` |
| Universo cripto nativo (`pure_crypto_count`) | `98` | `137 - 39 = 98` |
| Rechazados sin serie `binance_1h` (`rejected_binance_count`) | `6` | Archivo `binance_1h/<SYM>.jsonl` ausente o de `0` bytes |
| **Universo activo simulado (`active_symbols_count`)** | **`92`** | Incluye ancla de régimen `BTCUSDT` (`anchor_symbol`) |
| Ventana total (`window_start_utc` → `window_end_utc`) | `2025-12-21T22:00:00Z` → `2026-12-21T22:00:00Z` | `1766354400000` → `1797890400000` (`365.0` días exactos) |
| Punto medio causal (`mid_ms`) | `1782122400000` (`2026-06-22T10:00:00Z`) | `(window_start_ms + window_end_ms) // 2` |
| Split Train (H1) | `[2025-12-21T22:00:00Z, 2026-06-22T10:00:00Z)` | `182.5` días — selección exclusiva del candidato |
| Split OOS Ciego (H2) | `[2026-06-22T10:00:00Z, 2026-12-21T22:00:00Z)` | `182.5` días — evaluación ciega `G1..G6`, Holm `K=12` y Placebo `2,000x` |
| Subperíodos OOS | `OOS_BULL_Q3`: `[2026-07-01, 2026-10-01)` / `OOS_BEAR_Q4`: `[2026-10-01, 2026-12-21T22:00Z)` | `Q3_START_MS = 1782864000000`, `Q4_START_MS = 1790812800000` |

### 1.2 Inventario Verificado de Entregables (Líneas, Bytes y SHA-256)

| Archivo | Líneas | Bytes | SHA-256 (hexadecimal) | Rol |
| :--- | :---: | :---: | :--- | :--- |
| `scripts/research/v6uv_sim_data.py` | `334` | `17,410` | `e60b135b0d307249998cbe31ed7e85ebd68d537a8189403f0caa81832513de23` | Cargador E8 *lazy*, filtro cripto nativo, cuantización y `BtcContext` |
| `scripts/research/v6uv_signals.py` | `343` | `17,794` | `8fa820d36a95c2b60534d1ab23f29fe560cb3c42b7cbb7cfab6d88b0d2ff9ddc` | Escáner causal 15m/1h (Gates 1–9), Módulo B y pool placebo OOS |
| `scripts/research/v6uv_sim_engine.py` | `347` | `25,534` | `bc3bf2afd5d7854f2dbd7cb5ad05ecb98678df56dc036cbb2e528e166825efc4` | Motor de portafolio E8, escalera TP anti-polvo R5, *tie-break* y estrés G5 |
| `scripts/research/v6uv_stats.py` | `326` | `20,210` | `ccc90b54d95eb604ea154dc5ad13487d67fcf98867cc000343a3dd323f912bfb` | Newey-West HAC, Holm-Bonferroni `K=12`, Placebo `2,000x` y compuertas G1–G6 |
| `scripts/research/phase0b_ablation.py` | `345` | `22,220` | `0255222e6d322a6f8317e9cc913cd74d5161a2076dc86aad9716cdc9adf30a58` | Orquestador determinista `K=12`, sensibilidad de capital y cruce L5 |
| `tests/test_phase0b_suite.py` | `334` | `25,668` | `3ee68e2b96efd370aefa01e96d932f4bc74f25a656e8e4e3d7488d78ecfbf6ab` | 8 pruebas adversarias con oráculos `Fraction`, AST cero-float y determinismo 2x |
| `data_local/phase0b_results.json` | `5,757` | `186,289` | `8bb249c48ed790c09f34ff4c43008064bc2322481ebd4deebb01e423713188d0` | Artefacto canónico completo (`schema_version = phase0b_ablation_v1`) |
| `data_local/phase0b_summary.csv` | `73` | `12,828` | `ea7ca28c7b32498d57df3b835d13428518c6a5c11cb058029b587c259c870465` | Tabla plana de `72` celdas (`12` configs × `2` splits × `3` slippages + cabecera) |

---

## Sección 2 — Auditoría Matemática E8 y Trazabilidad (`fórmula -> archivo:línea`)

### 2.1 Mapa Completo de Trazabilidad Fórmula → Código

| Dominio / Fórmula | Especificación matemática implementada | Archivo y líneas exactas |
| :--- | :--- | :--- |
| Aritmética base E8 y redondeo IEEE | `E8 = 10^8`; división entera `div_round_half_even` (*round-half-to-even*), `mul_e8`, `div_e8`, `bps_e8`, `median_e8` | `scripts/research/v6uv_common.py:L21,L35-L50,L95-L119` |
| Cuantización de tick y lote | `quantize_tick_up`, `quantize_tick_down`, `quantize_qty_down` en enteros puros | `scripts/research/v6uv_sim_data.py:L25-L43` |
| Universo cripto nativo y partición `mid_ms` | Filtro `LinearPerpetual` + `USDT` + `symbolType in ("", "innovation")` + `marketRegion == ""` + existencia `binance_1h`; `mid_ms = (w_start + w_end) // 2`; `Q3_START_MS`, `Q4_START_MS` | `scripts/research/v6uv_sim_data.py:L21-L22,L238-L274` |
| Contexto causal del ancla (`BtcContext`) | Bloqueo por rally rápido del ancla: `ret_4h >= +3.0%` (`b4`) o `ret_1h >= +1.5%` (`b1`); régimen causal `regime_30d` sobre barras cerradas (`2880` barras 15m, `>= +5%` BULL, `<= -5%` BEAR) | `scripts/research/v6uv_sim_data.py:L116-L128,L277-L285` |
| Verificador AST cero-float y cero-`Div` | `assert_zero_float_ast` rechaza `ast.Div`, literales `float` e identificadores `float` | `scripts/research/v6uv_sim_data.py:L288-L296` |
| Alineación causal 15m/1h y Gates 1–4 | Solo barras Binance 1h completamente cerradas (`b1h_ts + MS_1H <= t_close`); Gate 1 contigüidad `96` barras 15m; Gate 2 higiene (`min_notional <= $5.50`, `qty_step * close <= $5.50`); Gate 3 liquidez (`Bybit 24h >= $20M`, `Binance 24h >= $50M`); Gate 4 mínimo móvil 24h `dq[0]` y pico post-mínimo `>= +20%` | `scripts/research/v6uv_signals.py:L29-L35,L107-L141` |
| Vetos de funding y basis (Gates 5–6) | Gate 5: último funding `<= t_close` veta si `rate <= -15 bps` (cualquier intervalo) o `<= -10 bps` (intervalo 1h). Gate 6: veta si `(mark - index)/index < -100 bps` | `scripts/research/v6uv_signals.py:L146-L153` |
| Pool Placebo OOS causal | En `split == "OOS"` con `close_t >= 1.20 * p_low`, stop acotado a `[2.5%, 6.0%]` sobre `p_lim` | `scripts/research/v6uv_signals.py:L158-L173` |
| Módulo B agotamiento y geometría R1 (Gates 8–9) | `2 <= t - t_peak <= 16`; pullback `2.0% <= (p_peak - close_t)/p_peak <= 6.0%`; `vwap_break` (`L179`) o `low4_break` (`L180`); flujo Binance 1h (`taker_buy_share < 0.50` o caída de `taker_buy_qvol`, `L181`); `_postonly_prices` (`p_lim = ceil_tick(1.002*close_t)`, `p_stp = ceil_tick(1.02*p_peak)`, `L78-L81`); Gate 9 `2.50% <= delta_stop <= 6.00%` (`L184-L187`) | `scripts/research/v6uv_signals.py:L78-L81,L174-L187,L217-L226` |
| Escalera TP anti-polvo R5 | `build_tp_ladder`: 3 tramos (`40/35/25%` a `1R/2R/3.5R`) → 2 tramos (`50/50%` a `1R/2R`) → 1 tramo (`100%` a `1.5R`) → descarte `dust` si algún clip `< $10` o `< min_order_qty` | `scripts/research/v6uv_sim_engine.py:L20,L51-L75` |
| Llenado PostOnly 5m, *tie-break* pesimista y Time-Stop 48h | TTL `6` barras 5m (`30 min`), cancelación si `hi5 >= p_stop`, fill estricto si `hi5 > p_limit`; `STOP` evaluado antes de `TP` en `5m` y `mark_15m` (`L121-L125`); `BE_TRAS_TP1` a `floor_tick(0.999*p_lim)` con guardia causal `mark_eff` (`L110,L126-L130`); liquidación `p_liq = 1.66167*p_lim`; Time-Stop 48h (`held == 576..579`, maker luego taker `+25 bps`, `L134-L141`) | `scripts/research/v6uv_sim_engine.py:L78-L144` |
| Gestión de portafolio, funding y contabilidad E8 | Máximo `3` Shorts simultáneos, tope individual `20%` equity, exposición bruta `<= 45%` equity, dimensionamiento por riesgo `1% / (delta_stop + 30.5 bps)`, fees `2 bps` maker / `5.5 bps` taker, liquidación de funding sobre `mark_15m` previo cerrado, *cooldown* `24h` post-stop, verificación de deriva `drift == 0` (`L280`) | `scripts/research/v6uv_sim_engine.py:L20,L116-L120,L211-L283` |
| Estrés de *short squeeze* G5 y MTM MDD | Replay 5m MTM de MDD global, `Q3`/`Q4` y choque instantáneo `+25%` + `50 bps` slip + `5.5 bps` taker (`55.5 bps`), conteo de liquidaciones `p_sh >= p_liq` | `scripts/research/v6uv_sim_engine.py:L151-L208` |
| Inferencia HAC, Holm-Bonferroni, Placebo y G1–G6 | `count_indep_4h` (ventana fija 4h, `L36-L47`), `newey_west_t_stat` (Bartlett `floor(4*(T/100)^(2/9))`, `L50-L66`), `holm_bonferroni` (`k_total = 12`, `L69-L77`), `_profit_factor` entero exacto `wins*100 >= 135*losses` (`L80-L85`), `compute_split_metrics` (`L123-L167`), `select_train_candidate` (`L170-L179`), `run_placebo_test` Phipson-Smyth `(1+hits)/(N+1)` (`L203-L233`), `evaluate_gates_g1_g6` (`L236-L250`) | `scripts/research/v6uv_stats.py:L36-L85,L123-L250` |
| Grilla `K = 12`, sensibilidad de capital y cruce L5 | `build_k12_grid` (`3 × 2 × 2 = 12`, `L34-L39`), `_audit_l5_symbols` (`$500` y `$2,000` vs `+25/+50/+100 bps`, `L95-L128`), `run_ablation` (`L159-L250`) | `scripts/research/phase0b_ablation.py:L34-L39,L95-L128,L159-L250` |

### 2.2 Pruebas de Invarianza E8, Cero-Float AST y Cero Tickers Hardcodeados

1. **Invarianza Contable Exacta (`global_max_abs_drift_e8 == 0`):** En las `72` celdas de la grilla `K = 12`, las `3` corridas de sensibilidad de capital (`$200`, `$500`, `$2,000`) y las `2,000` simulaciones Monte Carlo del test placebo (`2,075` simulaciones completas), se verificó con `0` discrepancias que:
   - `abs(final_equity_e8 - (initial_equity_e8 + sum(trade.net_pnl_e8))) == 0`
   - `gross_pnl_e8 - total_fees_e8 + total_funding_e8 == net_pnl_e8` (verificado en las `72/72` celdas)
2. **Auditoría AST Cero-Float / Cero-`ast.Div`:** Los cuatro módulos de datos, señales, simulación y orquestación (`v6uv_sim_data.py`, `v6uv_signals.py`, `v6uv_sim_engine.py`, `phase0b_ablation.py`) aprueban `assert_zero_float_ast` con cero divisiones flotantes (`/`), cero literales `float` y cero identificadores `float`. El módulo estadístico `v6uv_stats.py` emplea `float`/`math` exclusivamente para inferencia continua (`math.sqrt`, `math.erfc`, Newey-West HAC, Holm-Bonferroni y cuantiles placebo), manteniendo intactas en enteros E8 todas las sumas monetarias y la desigualdad de `G2` (`wins_e8 * 100 >= 135 * losses_e8`).
3. **Cero Tickers Hardcodeados:** `tests/test_phase0b_suite.py::test_07_ast_zero_float_no_tickers_and_hygiene` verifica que ninguno de los 5 módulos de investigación contiene tickers reales incrustados; el universo se descubre exclusivamente desde `download_manifest.json` y `bybit_instruments_snapshot.json`, y los `--self-test` y suites unitarias utilizan nombres sintéticos (`ANCHOR0USDT`, `ASSET1USDT`, `ASSET2USDT`, `ASSET3USDT`, `ASSET4USDT`).

---

## Sección 3 — Tabla Completa `K = 12` en Train (H1) y OOS Ciego (H2) (`+25 / +50 / +100 bps`)

### 3.1 Matriz Exhaustiva de las 72 Celdas (`Capital Base = $2,000` / `200,000,000,000` E8)

| `config_id` | Split | Slip | `N_sig` | `N_tr` | `N_4h` | Dust | WR % | Net PnL (USD) | Net Ret % | PF | MDD % | SqLiq | `t_NW` | `p_2t` | `p_Holm` | Drift E8 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `P20_BE_TRAS_TP1_BTC_OFF` | TRAIN | +25 | 140 | 60 | 54 | 0 | 50.00% | -$94.97 | -4.7487% | 0.8375 | 11.4976% | 0 | -0.6358 | 0.5249 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_OFF` | TRAIN | +50 | 140 | 60 | 54 | 0 | 50.00% | -$128.06 | -6.4030% | 0.7892 | 12.1880% | 0 | -0.8651 | 0.3870 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_OFF` | TRAIN | +100 | 140 | 60 | 54 | 0 | 50.00% | -$191.61 | -9.5807% | 0.7060 | 13.5422% | 0 | -1.2899 | 0.1971 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_OFF` | OOS | +25 | 113 | 68 | 56 | 0 | 47.06% | -$70.79 | -3.5394% | 0.8897 | 15.9020% | 0 | -0.3528 | 0.7242 | 1.0000 | 0 |
| `P20_BE_TRAS_TP1_BTC_OFF` | OOS | +50 | 113 | 68 | 56 | 0 | 47.06% | -$108.51 | -5.4255% | 0.8372 | 16.8201% | 0 | -0.5621 | 0.5740 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_OFF` | OOS | +100 | 113 | 68 | 56 | 0 | 47.06% | -$182.03 | -9.1017% | 0.7450 | 18.6501% | 0 | -0.9593 | 0.3374 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | TRAIN | +25 | 118 | 60 | 54 | 0 | 46.67% | -$145.39 | -7.2697% | 0.7507 | 11.4991% | 0 | -1.0835 | 0.2786 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | TRAIN | +50 | 118 | 60 | 54 | 0 | 46.67% | -$177.14 | -8.8572% | 0.7077 | 12.1832% | 0 | -1.3149 | 0.1886 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | TRAIN | +100 | 118 | 60 | 54 | 0 | 46.67% | -$239.37 | -11.9685% | 0.6317 | 13.8109% | 0 | -1.7542 | 0.0794 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | OOS | +25 | 105 | 67 | 57 | 0 | 43.28% | -$154.09 | -7.7047% | 0.7659 | 17.8552% | 0 | -0.8061 | 0.4202 | 1.0000 | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | OOS | +50 | 105 | 67 | 57 | 0 | 43.28% | -$190.98 | -9.5490% | 0.7205 | 18.8039% | 0 | -1.0013 | 0.3167 | — | 0 |
| `P20_BE_TRAS_TP1_BTC_ON` | OOS | +100 | 105 | 67 | 57 | 0 | 43.28% | -$262.51 | -13.1256% | 0.6414 | 20.6524% | 0 | -1.3715 | 0.1702 | — | 0 |
| `P20_STOP_FIJO_BTC_OFF` | TRAIN | +25 | 140 | 57 | 51 | 0 | 35.09% | -$165.85 | -8.2925% | 0.7084 | 11.0730% | 0 | -1.2473 | 0.2123 | — | 0 |
| `P20_STOP_FIJO_BTC_OFF` | TRAIN | +50 | 140 | 57 | 51 | 0 | 35.09% | -$195.14 | -9.7572% | 0.6716 | 11.8149% | 0 | -1.4596 | 0.1444 | — | 0 |
| `P20_STOP_FIJO_BTC_OFF` | TRAIN | +100 | 140 | 57 | 51 | 0 | 35.09% | -$251.29 | -12.5645% | 0.6094 | 14.3799% | 0 | -1.8524 | 0.0640 | — | 0 |
| `P20_STOP_FIJO_BTC_OFF` | OOS | +25 | 113 | 68 | 56 | 0 | 39.71% | -$17.25 | -0.8627% | 0.9735 | 16.1957% | 0 | -0.0367 | 0.9707 | 1.0000 | 0 |
| `P20_STOP_FIJO_BTC_OFF` | OOS | +50 | 113 | 68 | 56 | 0 | 39.71% | -$52.00 | -2.6002% | 0.9234 | 17.0825% | 0 | -0.2089 | 0.8345 | — | 0 |
| `P20_STOP_FIJO_BTC_OFF` | OOS | +100 | 113 | 68 | 56 | 0 | 39.71% | -$120.18 | -6.0089% | 0.8360 | 18.8251% | 0 | -0.5363 | 0.5917 | — | 0 |
| `P20_STOP_FIJO_BTC_ON` | TRAIN | +25 | 118 | 57 | 51 | 0 | 31.58% | -$210.03 | -10.5016% | 0.6306 | 12.6353% | 0 | -1.7400 | 0.0819 | — | 0 |
| `P20_STOP_FIJO_BTC_ON` | TRAIN | +50 | 118 | 57 | 51 | 0 | 31.58% | -$238.24 | -11.9120% | 0.5989 | 13.9225% | 0 | -1.9562 | 0.0504 | — | 0 |
| `P20_STOP_FIJO_BTC_ON` | TRAIN | +100 | 118 | 57 | 51 | 0 | 31.58% | -$293.55 | -14.6777% | 0.5436 | 16.4508% | 0 | -2.3665 | 0.0180 | — | 0 |
| `P20_STOP_FIJO_BTC_ON` | OOS | +25 | 105 | 66 | 56 | 0 | 37.88% | -$79.03 | -3.9514% | 0.8816 | 17.5151% | 0 | -0.3285 | 0.7425 | 1.0000 | 0 |
| `P20_STOP_FIJO_BTC_ON` | OOS | +50 | 105 | 66 | 56 | 0 | 37.88% | -$113.35 | -5.6675% | 0.8369 | 18.2728% | 0 | -0.4874 | 0.6259 | — | 0 |
| `P20_STOP_FIJO_BTC_ON` | OOS | +100 | 105 | 66 | 56 | 0 | 37.88% | -$180.55 | -9.0274% | 0.7588 | 19.7790% | 0 | -0.7897 | 0.4297 | — | 0 |
| **`P30_BE_TRAS_TP1_BTC_OFF`** | TRAIN | +25 | 21 | 12 | 10 | 0 | 58.33% | +$16.08 | +0.8040% | 1.1563 | 3.8556% | 0 | +0.2423 | 0.8086 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_OFF` | TRAIN | +50 | 21 | 12 | 10 | 0 | 58.33% | +$10.60 | +0.5301% | 1.0985 | 4.0928% | 0 | +0.1614 | 0.8717 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_OFF` | TRAIN | +100 | 21 | 12 | 10 | 0 | 58.33% | -$0.38 | -0.0192% | 0.9967 | 4.5693% | 0 | +0.0101 | 0.9919 | — | 0 |
| **`P30_BE_TRAS_TP1_BTC_OFF`** | OOS | +25 | 16 | 12 | 12 | 0 | 58.33% | +$36.23 | +1.8115% | 1.3494 | 2.8928% | 0 | +0.7401 | 0.4592 | 1.0000 | 0 |
| `P30_BE_TRAS_TP1_BTC_OFF` | OOS | +50 | 16 | 12 | 12 | 0 | 58.33% | +$29.62 | +1.4809% | 1.2735 | 2.9828% | 0 | +0.6015 | 0.5475 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_OFF` | OOS | +100 | 16 | 12 | 12 | 0 | 58.33% | +$16.69 | +0.8346% | 1.1422 | 3.1610% | 0 | +0.3419 | 0.7324 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | TRAIN | +25 | 13 | 9 | 9 | 0 | 44.44% | -$12.20 | -0.6099% | 0.8797 | 3.8524% | 0 | -0.1835 | 0.8544 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | TRAIN | +50 | 13 | 9 | 9 | 0 | 44.44% | -$17.68 | -0.8839% | 0.8334 | 4.0942% | 0 | -0.2670 | 0.7895 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | TRAIN | +100 | 13 | 9 | 9 | 0 | 44.44% | -$28.44 | -1.4222% | 0.7534 | 4.5678% | 0 | -0.4232 | 0.6721 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | OOS | +25 | 14 | 11 | 11 | 0 | 54.55% | +$28.96 | +1.4480% | 1.2801 | 2.8943% | 0 | +0.6808 | 0.4960 | 1.0000 | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | OOS | +50 | 14 | 11 | 11 | 0 | 54.55% | +$23.01 | +1.1506% | 1.2131 | 2.9822% | 0 | +0.5395 | 0.5896 | — | 0 |
| `P30_BE_TRAS_TP1_BTC_ON` | OOS | +100 | 14 | 11 | 11 | 0 | 54.55% | +$11.09 | +0.5545% | 1.0947 | 3.1611% | 0 | +0.2688 | 0.7881 | — | 0 |
| `P30_STOP_FIJO_BTC_OFF` | TRAIN | +25 | 21 | 12 | 10 | 0 | 50.00% | -$0.44 | -0.0221% | 0.9959 | 4.0873% | 0 | +0.0082 | 0.9934 | — | 0 |
| `P30_STOP_FIJO_BTC_OFF` | TRAIN | +50 | 21 | 12 | 10 | 0 | 50.00% | -$5.89 | -0.2946% | 0.9473 | 4.3240% | 0 | -0.0714 | 0.9430 | — | 0 |
| `P30_STOP_FIJO_BTC_OFF` | TRAIN | +100 | 21 | 12 | 10 | 0 | 50.00% | -$16.82 | -0.8410% | 0.8623 | 4.7962% | 0 | -0.2198 | 0.8260 | — | 0 |
| `P30_STOP_FIJO_BTC_OFF` | OOS | +25 | 16 | 12 | 12 | 0 | 41.67% | +$38.21 | +1.9105% | 1.3408 | 2.9841% | 0 | +0.7653 | 0.4441 | 1.0000 | 0 |
| `P30_STOP_FIJO_BTC_OFF` | OOS | +50 | 16 | 12 | 12 | 0 | 41.67% | +$32.14 | +1.6068% | 1.2730 | 3.0767% | 0 | +0.6402 | 0.5220 | — | 0 |
| `P30_STOP_FIJO_BTC_OFF` | OOS | +100 | 16 | 12 | 12 | 0 | 41.67% | +$20.09 | +1.0043% | 1.1557 | 3.2688% | 0 | +0.4018 | 0.6879 | — | 0 |
| `P30_STOP_FIJO_BTC_ON` | TRAIN | +25 | 13 | 9 | 9 | 0 | 33.33% | -$28.59 | -1.4293% | 0.7284 | 4.0895% | 0 | -0.5168 | 0.6053 | — | 0 |
| `P30_STOP_FIJO_BTC_ON` | TRAIN | +50 | 13 | 9 | 9 | 0 | 33.33% | -$33.94 | -1.6970% | 0.6924 | 4.3242% | 0 | -0.6043 | 0.5456 | — | 0 |
| `P30_STOP_FIJO_BTC_ON` | TRAIN | +100 | 13 | 9 | 9 | 0 | 33.33% | -$44.77 | -2.2387% | 0.6285 | 4.8003% | 0 | -0.7730 | 0.4395 | — | 0 |
| `P30_STOP_FIJO_BTC_ON` | OOS | +25 | 14 | 11 | 11 | 0 | 45.45% | +$42.75 | +2.1375% | 1.3968 | 2.8933% | 0 | +0.9863 | 0.3240 | 1.0000 | 0 |
| `P30_STOP_FIJO_BTC_ON` | OOS | +50 | 14 | 11 | 11 | 0 | 45.45% | +$37.29 | +1.8645% | 1.3304 | 2.9828% | 0 | +0.8520 | 0.3942 | — | 0 |
| `P30_STOP_FIJO_BTC_ON` | OOS | +100 | 14 | 11 | 11 | 0 | 45.45% | +$26.24 | +1.3121% | 1.2132 | 3.1600% | 0 | +0.5940 | 0.5525 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | TRAIN | +25 | 1 | 1 | 1 | 0 | 0.00% | -$20.00 | -0.9999% | 0.0000 | 0.9999% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | TRAIN | +50 | 1 | 1 | 1 | 0 | 0.00% | -$21.05 | -1.0523% | 0.0000 | 1.0523% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | TRAIN | +100 | 1 | 1 | 1 | 0 | 0.00% | -$23.14 | -1.1570% | 0.0000 | 1.1570% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | OOS | +25 | 8 | 7 | 7 | 0 | 57.14% | +$40.44 | +2.0221% | 1.6371 | 2.9612% | 0 | +0.7179 | 0.4728 | 1.0000 | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | OOS | +50 | 8 | 7 | 7 | 0 | 57.14% | +$36.86 | +1.8431% | 1.5559 | 3.0505% | 0 | +0.6470 | 0.5176 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_OFF` | OOS | +100 | 8 | 7 | 7 | 0 | 57.14% | +$29.63 | +1.4815% | 1.4115 | 3.2289% | 0 | +0.5100 | 0.6101 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | TRAIN | +25 | 1 | 1 | 1 | 0 | 0.00% | -$20.00 | -0.9999% | 0.0000 | 0.9999% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | TRAIN | +50 | 1 | 1 | 1 | 0 | 0.00% | -$21.05 | -1.0523% | 0.0000 | 1.0523% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | TRAIN | +100 | 1 | 1 | 1 | 0 | 0.00% | -$23.14 | -1.1570% | 0.0000 | 1.1570% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | OOS | +25 | 8 | 7 | 7 | 0 | 57.14% | +$40.44 | +2.0221% | 1.6371 | 2.9612% | 0 | +0.7179 | 0.4728 | 1.0000 | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | OOS | +50 | 8 | 7 | 7 | 0 | 57.14% | +$36.86 | +1.8431% | 1.5559 | 3.0505% | 0 | +0.6470 | 0.5176 | — | 0 |
| `P40_BE_TRAS_TP1_BTC_ON` | OOS | +100 | 8 | 7 | 7 | 0 | 57.14% | +$29.63 | +1.4815% | 1.4115 | 3.2289% | 0 | +0.5100 | 0.6101 | — | 0 |
| `P40_STOP_FIJO_BTC_OFF` | TRAIN | +25 | 1 | 1 | 1 | 0 | 0.00% | -$20.00 | -0.9999% | 0.0000 | 0.9999% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_OFF` | TRAIN | +50 | 1 | 1 | 1 | 0 | 0.00% | -$21.05 | -1.0523% | 0.0000 | 1.0523% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_OFF` | TRAIN | +100 | 1 | 1 | 1 | 0 | 0.00% | -$23.14 | -1.1570% | 0.0000 | 1.1570% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_OFF` | OOS | +25 | 8 | 7 | 7 | 0 | 57.14% | +$66.32 | +3.3161% | 2.0403 | 2.9612% | 0 | +1.1898 | 0.2341 | 1.0000 | 0 |
| `P40_STOP_FIJO_BTC_OFF` | OOS | +50 | 8 | 7 | 7 | 0 | 57.14% | +$63.15 | +3.1573% | 1.9478 | 3.0505% | 0 | +1.1182 | 0.2635 | — | 0 |
| `P40_STOP_FIJO_BTC_OFF` | OOS | +100 | 8 | 7 | 7 | 0 | 57.14% | +$56.96 | +2.8478% | 1.7874 | 3.2289% | 0 | +0.9839 | 0.3252 | — | 0 |
| `P40_STOP_FIJO_BTC_ON` | TRAIN | +25 | 1 | 1 | 1 | 0 | 0.00% | -$20.00 | -0.9999% | 0.0000 | 0.9999% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_ON` | TRAIN | +50 | 1 | 1 | 1 | 0 | 0.00% | -$21.05 | -1.0523% | 0.0000 | 1.0523% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_ON` | TRAIN | +100 | 1 | 1 | 1 | 0 | 0.00% | -$23.14 | -1.1570% | 0.0000 | 1.1570% | 0 | +0.0000 | 1.0000 | — | 0 |
| `P40_STOP_FIJO_BTC_ON` | OOS | +25 | 8 | 7 | 7 | 0 | 57.14% | +$66.32 | +3.3161% | 2.0403 | 2.9612% | 0 | +1.1898 | 0.2341 | 1.0000 | 0 |
| `P40_STOP_FIJO_BTC_ON` | OOS | +50 | 8 | 7 | 7 | 0 | 57.14% | +$63.15 | +3.1573% | 1.9478 | 3.0505% | 0 | +1.1182 | 0.2635 | — | 0 |
| `P40_STOP_FIJO_BTC_ON` | OOS | +100 | 8 | 7 | 7 | 0 | 57.14% | +$56.96 | +2.8478% | 1.7874 | 3.2289% | 0 | +0.9839 | 0.3252 | — | 0 |

*Nota: `N_4h` corresponde a `n_indep_4h` (clúster causal de ventana fija 4h). En las 72 celdas `signals_skipped_dust = 0`, `squeeze_liquidations = 0`, `normal_liquidations = 0` y `max_abs_drift_e8 = 0`. `p_Holm` se calcula sobre la familia completa `K = 12` en OOS base `+25 bps`.*

### 3.2 Análisis de Selección en Train (H1)

La regla pre-registrada en `select_train_candidate` (`v6uv_stats.py:L170-L179`) exige seleccionar en Train H1 (`+25 bps`) la configuración con mayor `t_nw` entre aquellas que cumplan simultáneamente `net_pnl_e8 > 0` y `n_indep_4h >= 50`:

- **`qualifying_count = 0` (`train_filter_met = False`):** Ninguna de las `12` configuraciones cumplió el filtro conjunto en Train H1.
  - El bloque `theta = 20%` (`4` configs) alcanzó el umbral muestral (`n_indep_4h = 51..54 >= 50`), pero perdió dinero en las cuatro variantes (`-$94.97` a `-$210.03`; `PF = 0.6306..0.8375`; `t_nw = -1.7400..-0.6358`).
  - El bloque `theta = 30%` (`4` configs) tuvo solo una configuración con PnL neto positivo: **`P30_BE_TRAS_TP1_BTC_OFF`** (`+$16.08` / `+0.8040%`, `PF = 1.1563`, `t_nw = +0.2423`, `p_2t = 0.8086`), pero con apenas `n_trades = 12` (`n_indep_4h = 10 < 50`). Las otras tres variantes `P30` fueron negativas (`-$0.44` a `-$28.59`).
  - El bloque `theta = 40%` (`4` configs) registró apenas `1` señal y `1` operación en todo H1 (`POWERUSDT`, pérdida `-$20.00` / `-1.00%`, `PF = 0.00`, `t_nw = 0.0000`).
- **Activación del *fallback* determinista:** Ante `qualifying_count = 0`, la regla selecciona el máximo `(net_pnl_e8, t_nw, config_id)` en Train H1, designando a **`P30_BE_TRAS_TP1_BTC_OFF`** como candidato único para auditoría OOS sin inspección previa de H2.
- **Efecto del filtro BTC en Train:** Activar `BTC_ON` empeoró el PnL neto en el 100% de los pares donde filtró señales (`P20` y `P30`; en `P40` ninguna señal fue bloqueada, por lo que `BTC_ON == BTC_OFF`).

### 3.3 Autopsia del Embudo de Señales y Cuello de Botella Algebraico en Gate 9

| Etapa del embudo causal (`scan_summary.diagnostics`) | Barras / Candidatos | Descartados en etapa | Retención vs etapa previa |
| :--- | :---: | :---: | :---: |
| Barras 15m en ventana (`92` símbolos, `80` *lazy-loaded*) | `2,893,806` | — | `100.00%` |
| Gate 1 — Contigüidad `96` barras 15m | `2,888,551` | `5,255` | `99.82%` |
| Gate 2 — Higiene (`min_notional <= $5.50`, `step*close <= $5.50`) | `2,669,024` | `219,527` | `92.40%` |
| Gate 3 — Liquidez (`Bybit >= $20M` y `Binance >= $50M` 24h) | `751,848` | `1,917,176` | `28.17%` |
| Gate 4 — Pump `>= +20%` desde mínimo móvil 24h (`pass_gate4_pump`) | `75,695` | `676,153` | `10.07%` |
| Gate 5 — Veto de funding (`<= -15 bps` o `<= -10 bps` en 1h) | `69,561` | `6,134` | `91.90%` |
| Gate 6 — Veto de basis (`< -100 bps`) (`pass_gate6_eligible`) | `69,327` | `234` | `99.66%` |
| Gate 8 — Agotamiento Módulo B (`lag 2..16`, `pb 2..6%`, VWAP/Low4, Taker 1h) | **`710`** | `68,617` | `1.02%` |
| **Gate 9 — Geometría R1 (`2.50% <= delta_stop <= 6.00%`)** | **`253`** | **`457`** | **`35.63%`** |
| Desglose final `strategy_signals_count` | `253` (`140` TRAIN / `113` OOS) | (`30` marcadas `btc_blocked`) | Pool placebo OOS: `24,576` |

**Autopsia algebraica del rechazo en Gate 9 (`457 / 710 = 64.37%`):**
El Módulo B (Gate 8, `v6uv_signals.py:L175`) exige un retroceso desde el pico `pb = (P_peak - close_t) / P_peak` en `[2.00%, 6.00%]`. Sin embargo, la geometría R1 PostOnly (`_postonly_prices`, `L78-L81`) fija `P_limit = ceil_tick(1.002 * close_t)` y `P_stop = ceil_tick(1.02 * P_peak)`. Al imponer Gate 9 (`delta_stop = (P_stop - P_limit) / P_limit <= 6.00%`, `L185`), despreciando el redondeo de tick:

`(1.02 * P_peak) / (1.002 * P_peak * (1 - pb)) <= 1.06  ==>  1 - pb >= 1.02 / 1.06212 = 0.960343  ==>  pb <= 3.9657%`

En consecuencia, la interacción algebraica entre `P_stop = 1.02 * P_peak`, `P_limit = 1.002 * close_t` y `delta_stop <= 6.00%` recorta el corredor factible de *pullback* a `pb in [2.00%, ~3.97%–3.98%]`, eliminando casi toda la mitad superior `[3.97%, 6.00%]` (precisamente donde se confirma el agotamiento en pumps `>= +30%` y `>= +40%`). Este cuello de botella estructural explica la escasez severa de señales en `theta >= 30%` (`21` Train / `16` OOS en `P30`; `1` Train / `8` OOS en `P40`) y garantiza el fallo de `G1` (`N_indep_4h >= 100`) en toda la grilla `K = 12`.

---

## Sección 4 — Autopsia Detallada de Compuertas G1..G6 en OOS Ciego (`P30_BE_TRAS_TP1_BTC_OFF`)

### 4.1 Tabla de Evaluación Celda por Celda (`G1..G6`)

| Compuerta | Criterio obligatorio (OOS Ciego H2, `$2,000`, `+25 bps`) | Valor observado (`P30_BE_TRAS_TP1_BTC_OFF`) | Margen frente al umbral | Estado |
| :---: | :--- | :--- | :--- | :---: |
| **G1** | `n_indep_4h >= 100` | `n_indep_4h = 12` (`n_trades = 12`, `n_signals = 16`, `skipped_risk = 3`, `1` PostOnly expirada) | `-88` episodios (`12.0%` del mínimo) | **FAIL** |
| **G2** | `net_pnl_e8 > 0` Y `PF >= 1.35` (`wins*100 >= 135*losses`) Y `stress_+50bp_net_pnl_e8 > 0` | `net_pnl = +$36.23` (`3,622,918,030` E8, PASS); `stress_+50bp = +$29.62` (`2,961,762,995` E8, PASS); **`PF = 1.349445`** (`sum_wins = $139.91`, `sum_losses = $103.68`, `pf_ge_135 = False`) | `-0.000555` PF (faltante exacto: `$0.0575` en ganancias) | **FAIL** |
| **G3** | `net_pnl_ex_top3_e8 > 0` Y `loso_min_net_pnl_e8 > 0` | `net_pnl_ex_top3 = -$1.30` (`-130,190,604` E8); `loso_min_net_pnl = -$1.30` (`-130,190,604` E8, peor símbolo: `HBARUSDT`, contribución `+$37.53`) | `-$1.30` debajo de `0` (dependencia total de `1` trade/símbolo) | **FAIL** |
| **G4** | `OOS MDD <= 12%` Y `OOS_BULL_Q3 MDD <= 12%` Y `OOS_BULL_Q3 Net Ret >= -5%` | `OOS MDD = 2.8928%` (`2,892,840` E8); `Q3 MDD = 2.1876%` (`2,187,631` E8); `Q3 Net Ret = +2.4349%` (`+2,434,939` E8) | Holgura `9.11 pp` MDD global / `+7.43 pp` retorno Q3 | **PASS** |
| **G5** | `squeeze_liquidations == 0` Y `squeeze_mdd <= 12%` (choque `+25%` + `55.5 bps`) | `squeeze_liquidations = 0` (`normal_liquidations = 0`); `squeeze_mdd = 7.7336%` (`7,733,617` E8); `max_instant_loss = 7.0684%` | Holgura `4.27 pp` sobre tope `12.00%` | **PASS** |
| **G6** | `t_nw > 0` Y `p_holm_oos < 0.01` (`K=12`) Y `p_placebo < 0.05` (`2,000x`) | `t_nw = +0.7401` (`nw_lag = 2`, `p_2t = 0.459235`); `p_holm_oos = 1.0000`; `p_placebo = 0.159920` (`319/2000` hits) | `p_holm` `100x` sobre `0.01`; `p_placebo` `3.2x` sobre `0.05` | **FAIL** |

**Resumen binario:** **`2 / 6 PASS` → `FALSADO_KILL`**. Nótese además que incluso en Train H1 (informativo), `P30_BE_TRAS_TP1_BTC_OFF` registró `squeeze_mdd = 12.9617%` (`squeeze_max_instant_loss = 11.7779%`, `0` liquidaciones) al sumarse el choque `+25%` sobre el drawdown previo de `3.86%`.

### 4.2 Desglose por Subperíodo OOS (`Q3` vs `Q4`) y Régimen Causal `BTC_30D`

| Corte OOS (`P30_BE_TRAS_TP1_BTC_OFF`, `+25 bps`) | `N_tr` | `N_4h` | WR % | Net PnL (E8) | Net PnL (USD) | Net Ret % | PF | MDD % |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`OOS_BULL_Q3`** (`2026-07-01` → `2026-10-01`) | `6` | `6` | — | `4,869,878,134` | `+$48.70` | `+2.4349%` | `2.2023` | `2.1876%` |
| **`OOS_BEAR_Q4`** (`2026-10-01` → `2026-12-21`) | `6` | `6` | — | `-1,246,960,104` | `-$12.47` | `-0.6235%` | `0.8026` | `2.8928%` |
| **Total OOS Ciego (H2)** | **`12`** | **`12`** | **`58.33%`** | **`3,622,918,030`** | **`+$36.23`** | **`+1.8115%`** | **`1.3494`** | **`2.8928%`** |
| Régimen causal `BTC_30D = BULL` (`>= +5%`) | `4` | — | `75.00%` | `3,150,195,755` | `+$31.50` | — | `2.5456` | — |
| Régimen causal `BTC_30D = NEUTRAL` (`(-5%, +5%)`) | `2` | — | `50.00%` | `1,719,682,379` | `+$17.20` | — | `1.8546` | — |
| Régimen causal `BTC_30D = BEAR` (`<= -5%`) | `6` | — | `50.00%` | `-1,246,960,104` | `-$12.47` | — | `0.8026` | — |

**Hallazgo estructural paradójico:** La tesis económica de *Short Exhaustion* suponía desempeño robusto en entornos bajistas (`BEAR` / `Q4`) y vulnerabilidad en mercados alcistas (`BULL` / `Q3`). Los datos reales OOS muestran exactamente lo opuesto: `P30_BE_TRAS_TP1_BTC_OFF` generó más del `100%` de su beneficio en `Q3` (`+$48.70`; `BULL +$31.50`, `NEUTRAL +$17.20`) y **perdió `-$12.47` en `Q4` / `BEAR`** (`PF = 0.8026`). El mismo patrón se repite en `P40_STOP_FIJO_BTC_OFF` (y `BTC_ON`, idéntica): en OOS obtuvo `+$66.32` (`+3.3161%`, `PF = 2.0403`, `N = 7`, `t_nw = +1.1898`, `p_2t = 0.2341`, `p_holm = 1.0000`) con `+$75.74` en `Q3` (`2` trades) y `-$9.42` en `Q4` (`5` trades), y no fue seleccionada en Train porque allí registró únicamente `N = 1` operación (`-$20.00`, `POWERUSDT`). Incluso en retrospectiva sesgada, `P40_STOP_FIJO_*` fallaría igualmente `G1` (`7 < 100`) y `G6` (`p_holm = 1.0000`).

### 4.3 Estrés de *Short Squeeze* `G5` (`+25%` + `55.5 bps`)

El modelo G5 (`v6uv_sim_engine.py:L151-L208`) somete todas las posiciones cortas abiertas en cada barra de 5 minutos a un salto alcista instantáneo de `+25%` sobre el cierre `c5`, más `50 bps` de deslizamiento adicional y `5.5 bps` de comisión taker (`55.5 bps` de coste de cierre). En las `72` celdas de la grilla `K = 12` se registraron **`0` liquidaciones normales y `0` liquidaciones bajo squeeze** (el apalancamiento efectivo acotado al `45%` de exposición bruta mantiene `p_sh = 1.25 * c5` holgadamente debajo del umbral de liquidación `1.66167 * p_entry`). En el candidato OOS (`+25 bps`), `squeeze_max_instant_loss = 7.0684%` y `squeeze_mdd = 7.7336% <= 12.00%` (`G5 PASS`).

### 4.4 Corrección Holm-Bonferroni (`K = 12`) y Test Placebo Monte Carlo `2,000x` (`G6`)

- **Holm-Bonferroni (`K = 12`):** El menor `p_two_tailed` crudo entre las `12` configuraciones en OOS base `+25 bps` fue `0.234130` (`P40_STOP_FIJO_BTC_OFF` y `P40_STOP_FIJO_BTC_ON`). Al multiplicar por `K = 12` (`12 × 0.234130 = 2.8096`), todas las configuraciones quedan saturadas en **`p_holm_oos = 1.0000`**.
- **Placebo Monte Carlo `2,000x` (`seed = 20261221`, `pool_size = 24,576`, `sample_size = 16`, `max_abs_drift_e8 = 0`):**
  - `hits_t_nw = 319 / 2000` → **`p_placebo = (1 + 319) / 2001 = 0.159920`** (umbral `< 0.05` → **FAIL**)
  - `hits_net_pnl = 391 / 2000` → **`p_placebo_net_pnl = (1 + 391) / 2001 = 0.195902`**

| Métrica distribución Placebo (`2,000` iteraciones OOS) | `p05` | `p50` (mediana) | `mean` | `p95` | `max` | Observado candidato | Percentil implícito |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `t_nw_dist` | `-3.1208` | `-0.5025` | `-0.6308` | `+1.4771` | `+5.4170` | **`+0.7401`** | `p = 0.159920` (bajo `p95`) |
| `net_pnl_e8_dist` (E8) | `-13,954,476,433` | `-3,078,507,052` | `-2,682,410,371` | `+9,490,417,776` | `+22,360,979,238` | **`+3,622,918,030`** | `p = 0.195902` (bajo `p95`) |
| `net_pnl` (USD) | `-$139.54` | `-$30.79` | `-$26.82` | `+$94.90` | `+$223.61` | **`+$36.23`** | No distinguible de ruido |

*Interpretación estadística:* Aunque vender en corto de forma aleatoria activos con pump `>= +20%` tiene esperanza negativa (`mean = -$26.82`, `p50 = -$30.79`), casi `1` de cada `6` sorteos aleatorios (`15.99%` por `t_nw`; `19.59%` por PnL neto) iguala o supera el resultado observado del candidato, y el percentil `95%` del azar puro (`+$94.90`, `t_nw = +1.4771`) duplica ampliamente el desempeño real de `P30_BE_TRAS_TP1_BTC_OFF`.

---

## Sección 5 — Sensibilidad de Capital (`$200 / $500 / $2,000`), Atribución Bruto vs Fees vs Funding, y Cruce L5 Real

### 5.1 Sensibilidad de Capital OOS (`P30_BE_TRAS_TP1_BTC_OFF`, `+25 bps`)

| Capital inicial | `initial_equity_e8` | `N_tr` | `signals_skipped_dust` | Net PnL (E8) | Net PnL (USD) | Net Ret % | PF | MDD % | `t_NW` | `max_abs_drift_e8` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`$200`** | `20,000,000,000` | `12` | `0` | `304,536,967` | `+$3.05` | `+1.5227%` | `1.2979` | `2.8946%` | `+0.7506` | `0` |
| **`$500`** | `50,000,000,000` | `12` | `0` | `924,311,053` | `+$9.24` | `+1.8486%` | `1.3574` | `2.8934%` | `+0.7495` | `0` |
| **`$2,000`** | `200,000,000,000` | `12` | `0` | `3,622,918,030` | `+$36.23` | `+1.8115%` | `1.3494` | `2.8928%` | `+0.7401` | `0` |

La escalera anti-polvo R5 mantiene `signals_skipped_dust = 0` en los tres niveles de capital (`$200`, `$500` y `$2,000`). Sin embargo, a `$200` el redondeo discreto de lote (`qty_step`) y la compresión de tramos TP degradan el retorno de `+1.81%` a `+1.52%` y reducen el Profit Factor de `1.3494` a `1.2979`.

### 5.2 Atribución Exacta E8 de PnL (Bruto vs Comisiones vs Funding)

| Split | Slip | Bruto E8 (`gross_pnl_e8`) | Bruto (USD) | Fees E8 (`total_fees_e8`) | Fees (USD) | Funding E8 (`total_funding_e8`) | Funding (USD) | Neto E8 (`net_pnl_e8`) | Neto (USD) | Verificación `Bruto - Fees + Funding == Neto` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| TRAIN | +25 bps | `1,796,449,229` | +$17.96 | `245,417,884` | -$2.45 | `57,019,251` | +$0.57 | `1,608,050,596` | +$16.08 | EXACT (`drift=0`) |
| TRAIN | +50 bps | `1,248,728,545` | +$12.49 | `245,497,182` | -$2.45 | `57,006,031` | +$0.57 | `1,060,237,394` | +$10.60 | EXACT (`drift=0`) |
| TRAIN | +100 bps | `150,604,330` | +$1.51 | `245,692,510` | -$2.46 | `56,782,447` | +$0.57 | `-38,305,733` | -$0.38 | EXACT (`drift=0`) |
| OOS | +25 bps | `4,042,490,626` | +$40.42 | `260,860,431` | -$2.61 | `-158,712,165` | -$1.59 | `3,622,918,030` | +$36.23 | EXACT (`drift=0`) |
| OOS | +50 bps | `3,380,894,664` | +$33.81 | `260,886,085` | -$2.61 | `-158,245,584` | -$1.58 | `2,961,762,995` | +$29.62 | EXACT (`drift=0`) |
| OOS | +100 bps | `2,087,490,174` | +$20.87 | `260,909,272` | -$2.61 | `-157,388,423` | -$1.57 | `1,669,192,479` | +$16.69 | EXACT (`drift=0`) |

**Hallazgos clave de atribución:**
1. **Funding neto negativo en OOS (`-$1.59` en `+25 bps`):** A pesar del veto de Gate 5 contra tasas extremas (`<= -15 bps` general / `<= -10 bps` en 1h), las posiciones cortas mantenidas tras pumps en H2 acumularon un drenaje neto de funding de `-$1.59` (`-158,712,165` E8), equivalente al **`60.8%` del costo total de comisiones** (`$2.61`). En Train H1 el funding había aportado `+$0.57`, evidenciando inestabilidad de régimen en el *carry* de cortos post-pump.
2. **Erosión lineal por deslizamiento en stops:** Cada `+25 bps` adicionales de slippage sobre stops reduce el PnL neto OOS en `~$6.55–$6.61` (`+$36.23 → +$29.62 → +$16.69`) y convierte Train H1 en negativo a `+100 bps` (`+$16.08 → +$10.60 → -$0.38`).

### 5.3 Cruce Real con Censo de Libro de Órdenes L5 (10 Símbolos del Candidato y Unión `K = 12` de 36 Símbolos)

Todos los símbolos operados en OOS base por el candidato (`10/10`, `missing = []`) y por la unión de las `12` configuraciones (`36/36`, `missing = []`) figuran en el censo L5 real de Fase 0A (`data_local/census/l5_census_report.json`):

| Símbolo | `med_spread` (bps) | `med_min_l5_byb` (USD) | `buy_to_cover` @ `$100` (bps) | `buy_to_cover` @ `$500` (bps) | `buy_to_cover` @ `$2,000` (bps) | `sell` @ `$500` (bps) | `sell` @ `$2,000` (bps) | ≤ +25 bps? |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ALGOUSDT` | 1.0369 | $2,352.00 | 1.2807 | 2.2301 | 3.3086 | 2.1956 | 3.3787 | Sí |
| `BTWUSDT` | 4.1782 | $313.32 | 2.7513 | 4.9141 | 8.7817 | 4.8900 | 8.6468 | Sí |
| `HBARUSDT` | 2.2427 | $37,183.03 | 1.1213 | 2.3560 | 3.1100 | 1.1220 | 1.8579 | Sí |
| `ICNTUSDT` | 6.4144 | $1,046.68 | 3.4396 | 4.9295 | 9.3198 | 5.7722 | 11.2457 | Sí |
| `INITUSDT` | 2.5510 | $66.04 | 3.3693 | 6.8579 | 13.5368 | 5.5250 | 12.5915 | Sí |
| `LITUSDT` | 1.0535 | $492.37 | 1.1843 | 2.2718 | 3.9609 | 1.5948 | 3.6443 | Sí |
| `NEARUSDT` | 4.6577 | $276,834.25 | 2.3294 | 2.3294 | 2.3294 | 2.3288 | 2.3288 | Sí |
| `ONDOUSDT` | 6.5511 | $131,094.42 | 3.2755 | 3.2777 | 4.9144 | 3.2755 | 3.2927 | Sí |
| `OUSDT` | 6.2864 | $4,578.33 | 3.9287 | 5.9970 | 8.2702 | 5.8978 | 8.9001 | Sí |
| `STRKUSDT` | 2.0794 | $12,594.39 | 2.3426 | 2.9426 | 3.4680 | 1.8623 | 2.8794 | Sí |

| Grupo auditado L5 | Símbolos en censo | `med_spread` (bps) | `med_min_l5_byb` (USD) | `buy_to_cover` @ `$500` (med / max bps) | `buy_to_cover` @ `$2,000` (med / max bps) | Exceden `+25 / +50 / +100 bps` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Candidato OOS (`P30_BE_TRAS_TP1_BTC_OFF`)** | `10 / 10` | `3.3646` | `$3,465.16` | `3.1102` / `6.8579` (`INITUSDT`) | `4.4377` / `13.5368` (`INITUSDT`) | `0` / `0` / `0` |
| **Unión `K = 12` OOS** | `36 / 36` | `2.4434` | `$4,857.25` | `2.6151` / `12.9032` (`AKEUSDT`) | `4.0395` / `13.5368` (`INITUSDT`) | `0` / `0` / `0` |

**Advertencia metodológica obligatoria (*cross-sectional snapshot caveat*):** Aunque el 100% de los símbolos auditados cae dentro del supuesto base de `+25 bps` (holgura mediana `+21.89 bps` a `$500` y `+20.56 bps` a `$2,000` en el candidato), el censo L5 representa una **fotografía transversal estática en condiciones normales de mercado** y NO la profundidad histórica del libro durante un *short squeeze* vertical de `+30%`. Varios símbolos efectivamente operados por el candidato exhiben libros L5 extremadamente delgados incluso en calma —notablemente `INITUSDT` (`$66.04`), `BTWUSDT` (`$313.32`) y `LITUSDT` (`$492.37`)— por lo que el deslizamiento real bajo ejecución de stops en vivo sería estructuralmente superior al capturado por el censo estático.

---

## Sección 6 — Evidencia Cruda QA y Recomendación de Siguiente Paso

### 6.1 Evidencia Cruda de Verificación QA y Determinismo

| Verificación QA | Comando / Alcance | Resultado crudo observado | Estado |
| :--- | :--- | :--- | :---: |
| Compilación de bytecode sin caché | `python -B -m py_compile` sobre los 5 módulos de investigación + `tests/test_phase0b_suite.py` | Exit code `0`, cero advertencias sintácticas | **PASS** |
| Auto-pruebas unitarias integradas (`5x --self-test`) | `v6uv_sim_data.py`, `v6uv_signals.py`, `v6uv_sim_engine.py`, `v6uv_stats.py`, `phase0b_ablation.py` | `5 / 5` salidas JSON con `"self_test": "PASS"` y `max_abs_drift_e8 = 0` | **PASS** |
| Suite completa de pruebas (Fase 0A + Fase 0B) | `python -B -m unittest tests/test_phase0a_suite.py tests/test_phase0b_suite.py -v` | `Ran 20 tests in 5.592s` — `OK` | **PASS** |
| Reproducibilidad bit a bit (`Run 1` vs `Run 2`) | Dos ejecuciones completas independientes de `phase0b_ablation.py` (`91.04s` y `86.32s`) | SHA-256 idéntico byte a byte: `phase0b_results.json` = `8bb249c48ed790c09f34ff4c43008064bc2322481ebd4deebb01e423713188d0`; `phase0b_summary.csv` = `ea7ca28c7b32498d57df3b835d13428518c6a5c11cb058029b587c259c870465` | **PASS** |
| Auditoría de higiene de repositorio | `v6uv_common.audit_repo_hygiene('.')` | `"ok": true` (`0` `__pycache__`, `0` `.pyc`/`.pyo`, `0` BOM, `0` CRLF, `0` no-UTF-8, `0` archivos `.py` > `350` líneas) | **PASS** |

### 6.2 Recomendación Binaria de Ingeniería y Siguiente Paso

1. **NO avanzar a Fase 1 Rust:** Bajo el **Principio `$0.00`**, el paso a implementación en Rust / ejecución en producción exige un veredicto unánime `6 / 6 GO` en OOS Ciego. Con `2 / 6` (`FALSADO_KILL`), **queda bloqueada cualquier línea de código en Rust para M1**.
2. **Abortar la estrategia *Short Exhaustion M1* bajo parámetros congelados:** El presupuesto de Fase 0B queda cerrado en `K = 12` (`M_cum_v6uv = 12`). Queda estrictamente prohibido iterar sobre Gate 9, relajar `delta_stop`, o rescatar `P40_STOP_FIJO` ex-post utilizando el mismo conjunto OOS H2 ya inspeccionado.
3. **Siguientes ramas de investigación offline candidatas** (sujetas a nueva pre-registración formal, hipótesis económica diferenciada y contabilidad acumulativa sobre `M_cum_v6uv`):
   - **`M6_BreakoutFlow`:** Estrategia de continuación direccional apalancada en flujo *taker* institucional y ruptura sobre universo líquido profundo, alineada con la asimetría positiva de volatilidad cripto en lugar de oponerse a impulsos verticales.
   - **`M7_AntiCyclical_CarryMom`:** Modelo híbrido anticíclico de *carry* de funding + momentum adaptativo diseñado para cobrar prima de financiamiento positiva (evitando el drenaje estructural de `-$1.59` observado en M1 OOS) y sostener una densidad muestral verificable `N_indep_4h >= 100`.
