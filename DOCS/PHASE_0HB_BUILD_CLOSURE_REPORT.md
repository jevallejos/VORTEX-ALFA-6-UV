# Reporte Forense de Construccion y Cierre — Fase 0H-B (Simulador FIFO L2 E8, Capas 0–5, Baul Forense 360 y Evaluador H1..H6)

- **Proyecto**: `VORTEX-ALFA-6-UV` (`VORTEX-6-HFT-UV`)
- **Fase**: `Fase 0H-B` — Simulador FIFO L2 E8, Capas 0–3 de Escudos Alfa, Capas 4–5 de Salidas Cinematicas/Portafolio, Baul Forense 360, Analizador `H1..H6` y Replay Runner `K_HFT = 8`
- **Veredicto de Construccion**: `BUILD_CERTIFIED_PENDING_7D_TAPE`
- **Presupuesto Hipotesis (`K_HFT`)**: `K_HFT = 0` consumido sobre cinta real / `8` pre-registrado reservado (`ENTRY_PROFILE {TIGHT, MODERATE} x EXIT_GEOM {COMPACT, WIDE} x NY_MODE {NY_FULL, NY_HALF_RISK}`)
- **Estandar de Ejecucion**: Python 3 stdlib puro (`0` pip, invocado con `python -B`), `0` Rust / `Cargo.toml` (principio `$0.00 primero` hasta `6/6 GO` en Fase 0H-C sobre cinta 7d real), `0` modificaciones a Fase 0H-A, `0` acceso a `data_local\l2_tape\`

---

## 1. Veredicto de Construccion, Topologia Multi-Agente e Inventario Exacto

### 1.1 Veredicto y Gobernanza del Presupuesto (`K_HFT = 0` Real / `8` Reservado)

La **Fase 0H-B** queda cerrada y certificada en construccion con veredicto **`BUILD_CERTIFIED_PENDING_7D_TAPE`**. El motor completo de replay L2 FIFO, los escudos causales Capas 0–3, el motor de salidas y portafolio Capas 4–5, el baul forense de 7 esquemas, el analizador estadistico `H1..H6` y el corredor de grilla `K = 8` operan exclusivamente en **Python 3 biblioteca estandar pura** (`0` paquetes externos, ejecucion con `python -B`), manteniendo `0` archivos Rust / `Cargo.toml` bajo el principio **`$0.00 primero`** hasta alcanzar `6/6 GO` en Fase 0H-C sobre la cinta real de 7 dias.

Se preserva aislamiento absoluto: `0` modificaciones sobre cualquier archivo de **Fase 0H-A** (`v6uv_common.py`, `v6uv_progress.py`, `hft_ws_client.py`, `hft_uv_selector.py`, `hft_l2_recorder.py`, `hft_l2_auditor.py`, `test_hft_core.py`, `test_phase0ha_hft_suite.py`) y `0` acceso (lectura, listado, apertura o modificacion) a `data_local\l2_tape\`. El presupuesto consumido sobre cinta real permanece en `K_HFT = 0`, con `K_HFT = 8` configuraciones pre-registradas en `GRID_K8`:

- **`ENTRY_PROFILE`**: `{"TIGHT", "MODERATE"}` (`z_thresh_e8` = `250_000_000` [`2.50`] con `queue_abort_ratio_e8` = `15_000_000` [`15%` de `Q_0`] vs `200_000_000` [`2.00`] con `20_000_000` [`20%` de `Q_0`]).
- **`EXIT_GEOM`**: `{"COMPACT", "WIDE"}` (`[35, 90] / [55, 120]` bps vs `[45, 120] / [65, 150]` bps).
- **`NY_MODE`**: `{"NY_FULL", "NY_HALF_RISK"}` (tamano pleno vs reduccion al 50% en ventana `[13:00, 21:00)` UTC).

### 1.2 Topologia Multi-Agente en 4 Oleadas

| Oleada | Rol / Agente | Archivos Asignados (Propiedad 100% Disjunta) | Responsabilidad Principal |
| :--- | :--- | :--- | :--- |
| **Oleada 0** | **Lead Architect** | Contrato congelado E8 + `scripts/research/hft_fifo_book.py` | Definicion de escalas E8/bps/funding, streamer determinista `heapq`, libro L2 y gestor FIFO conservador |
| **Oleada 1** | **Subagente A** *(Alpha Shields Engineer)* | `scripts/research/hft_alpha_shields.py` | Capas 0–3 en enteros puros (`RV/BV/Jump`, `VR(2)` Hurst, `TFI/VPIN/Hawkes`, `Arm-and-Fire` y aborto temprano) |
| **Oleada 1** | **Subagente B** *(Exit Portfolio Engineer)* | `scripts/research/hft_exit_portfolio.py` | Capas 4–5 (`Zero-Loss`, `Wald SPRT`, `Anti-Grinder`, `MFE Ratchet`, `LVR`, funding, liquidacion `1.5x`, paridad y choque `G5/H5`) |
| **Oleada 1** | **Subagente C** *(Forensic Vault Engineer)* | `scripts/research/hft_forensic_vault.py` | Baul forense determinista E8 de 7 esquemas canonicos con oraculos causales `+5s/+15s/+60s` y post-cierre `+5s/+15s/+30s/+60s` |
| **Oleada 1** | **Subagente D** *(Forensic Analyzer Engineer)* | `scripts/research/hft_forensic_analyzer.py` | Analizador de 6 matrices 360 (`analyze_vault`) y evaluador binario `H1..H6` (`Newey-West`, `Holm-Bonferroni`, `Phipson-Smyth`) |
| **Oleada 1** | **Subagente E** *(Replay Runner Engineer)* | `scripts/research/phase0hb_replay_runner.py` | Generador de cinta sintetica sin tickers reales, barrido causal `K = 8` Train/OOS/Stress, placebo post-only y reportes canonicos |
| **Oleada 2** | **Subagente F** *(Adversarial QA Engineer)* + **Lead QA** | `tests/test_phase0hb_hft_suite.py` | Suite adversarial con oraculo `fractions.Fraction`, `py_compile`, `6x --self-test`, `unittest 26/26` y `2x SHA-256 --synthetic-smoke` |
| **Oleada 3** | **Subagente G** *(Forensic Technical Scribe)* | `DOCS/PHASE_0HB_BUILD_CLOSURE_REPORT.md`, `DOCS/INDEX.md` | Documentacion forense de cierre con trazabilidad `Formula -> Archivo:Linea` y adicion estricta de `+1` fila oficial en indice |
| **Oleada 4** | **Lead Sign-Off** | Verificacion integral post-DOCS | Validacion final `audit_repo_hygiene('.') == ok` y `unittest 26/26` post-DOCS |

### 1.3 Inventario Exacto de Archivos Fase 0H-B (Todos `<= 350` Lineas)

| Ruta | Funcion en Arquitectura | Lineas | Bytes | SHA-256 | AST Cero-Float |
| :--- | :--- | ---: | ---: | :--- | :--- |
| `scripts/research/hft_fifo_book.py` | Streamer L2, libro E8 y cola FIFO | 336 | 19,764 | `d61dffbfbb24f42d05b8a7d5c744b274864508fc9801d9c61586cf2f29e055b5` | `PASS` |
| `scripts/research/hft_alpha_shields.py` | Escudos Capas 0–3 y Arm-and-Fire | 334 | 26,035 | `12a038681773f8da3fa2c60fa9accb3a283f2b9813799fd117d36c09893a117c` | `PASS` |
| `scripts/research/hft_exit_portfolio.py` | Salidas Capas 4–5, portafolio y paridad | 346 | 32,141 | `7b4473cf299fd330fb06130f2f61af527b9e917e8db7d1b1bc9f96be013f3c79` | `PASS` |
| `scripts/research/hft_forensic_vault.py` | Baul forense 360 (7 esquemas canonicos) | 339 | 22,192 | `5bd6997a3840aff5b6535c326c3c7c15ab75d6236521923c4621f285033a25c5` | `PASS` |
| `scripts/research/hft_forensic_analyzer.py` | Matrices 360 y evaluador binario `H1..H6` | 323 | 29,611 | `d08f1de26105b4af5a2a3b17b129f9ded8be918f8c5b7c4d2915102b02333e2a` | `N/A (estadistica NW/erfc/Holm)` |
| `scripts/research/phase0hb_replay_runner.py` | Orquestador causal `K=8` + placebo + smoke | 344 | 35,739 | `747edc2c83b23f0ac08a6a17a9a5f79d9c8253567c842c18b2a0e2bd980bb03e` | `N/A (orquestador + t_nw/CSV)` |
| `tests/test_phase0hb_hft_suite.py` | Suite adversarial QA (oraculo `Fraction`) | 340 | 31,064 | `af93a3ac1931d55af25cd488ebbee36e6a46b6b861e07cd14b9e74849a62bb03` | `Suite QA (Fraction oracle)` |

---

## 2. Auditoria Matematica E8 y Trazabilidad Verificada `Formula -> Archivo:Linea`

### 2.1 Separacion Estricta de Escalas E8 y Politica Cero-Float

Los cuatro modulos de ruta critica (`hft_fifo_book.py`, `hft_alpha_shields.py`, `hft_exit_portfolio.py`, `hft_forensic_vault.py`) cumplen auditoria AST cero-float (`0` llamadas a `float(...)`, `0` literales flotantes, `0` operadores `ast.Div`), con aritmetica entera determinista y separacion estricta de escalas:

1. **Escala `E8 = 100_000_000`**: Precios (`px_e8`, `mid_e8`, `micro_e8`), cantidades (`qty_e8`), montos USD (`notional_e8`, `net_pnl_e8`, `lvr_settled_e8`) y razones (`r_hurst_e8`, `jump_ratio_e8`, `kappa_e8`, `vpin_e8`).
2. **Escala `bps_e8` (`1 bp = E8 = 100_000_000`)**: Toda conversion de un diferencial en `bps_e8` a delta de precio se ejecuta mediante `div_round_half_even(px_e8 * bps_val_e8, 10_000 * E8)`.
3. **Escala `fr_e8` y tasas de comision (`tasa_decimal * 10^8`, `1 bp = 10_000`)**: `FEE_MAKER_E8 = 20_000` (`2.0 bps`), `FEE_TAKER_E8 = 55_000` (`5.5 bps`), `FEE_MAKER_RT_E8 = 40_000` (`4.0 bps`), `DELTA_NET_MIN_E8 = 10_000` (`1.0 bp`) y `ADVERSE_FR_E8 = 100_000` (`10 bps`).

### 2.2 Tabla Verificada `Formula / Mecanismo -> Archivo:Linea`

| Modulo | Formula / Mecanismo | Implementacion Exacta Verificada | Archivo:Linea |
| :--- | :--- | :--- | :--- |
| `hft_fifo_book.py` | Credito maximo de cancelacion `<= 25%` | `CANCEL_CREDIT_MAX_E8: int = 25_000_000` | `scripts/research/hft_fifo_book.py:18` |
| `hft_fifo_book.py` | `X_OFI` multi-nivel (`500ms / 3s / 15s`) | `_update_ofi` con pesos `(1.0, 0.7, 0.5, 0.35, 0.25) * E8` y mezcla `50/30/20` | `scripts/research/hft_fifo_book.py:176` |
| `hft_fifo_book.py` | Reconstruccion L2 y rechazo libro cruzado | `apply_ob50`: borrado en `qty <= 0`, deteccion `best_bid >= best_ask` (`crossed=True`) | `scripts/research/hft_fifo_book.py:197` |
| `hft_fifo_book.py` | Micro-precio de Stoikov en E8 | `micro_e8 = best_bid + mul_e8(best_ask - best_bid, div_e8(vb, vb + va))` | `scripts/research/hft_fifo_book.py:213` |
| `hft_fifo_book.py` | `X_Geom` L1–L10 normalizado por spread | `x_geom_e8 = div_e8(div_e8(b10 - a10, max(b10 + a10, 1)), max(spread_ticks, E8))` | `scripts/research/hft_fifo_book.py:220` |
| `hft_fifo_book.py` | Gestor FIFO conservador (RTT `25ms` / `50ms`) | `FifoQueueManager`, `advance_time` (`POSTONLY_CROSS_REJECT`), `on_book_update`, `on_trade` (sin fill por toque BBO) | `scripts/research/hft_fifo_book.py:225, 242, 263, 273` |
| `hft_alpha_shields.py` | Perfiles exactos `ENTRY_PROFILES` y `ENTRY_QUEUE_ABORT_RATIOS` | `TIGHT: (250_000_000, 15_000_000)` (`Z=2.50`, `15%`), `MODERATE: (200_000_000, 20_000_000)` (`Z=2.00`, `20%`) | `scripts/research/hft_alpha_shields.py:28-29` |
| `hft_alpha_shields.py` | Umbrales exactos razon de varianza Hurst | `HURST_ARM_MAX_R_E8 = 195_884_070`, `HURST_ABORT_R_E8 = 197_246_540`, `HURST_NOREPEG_R_E8 = 200_000_000` | `scripts/research/hft_alpha_shields.py:23` |
| `hft_alpha_shields.py` | Raiz cuadrada entera pura sin `math` | `_isqrt(n)` por metodo de Newton entero | `scripts/research/hft_alpha_shields.py:34` |
| `hft_alpha_shields.py` | Estimador `RV / BV / sigma_bv / jump_ratio` | `compute_rv_bv_jump_e8` (`BV_PI_HALF_E8 = 157_079_633`, `JUMP_VETO_E8 = 35_000_000` en `:22`) | `scripts/research/hft_alpha_shields.py:55` |
| `hft_alpha_shields.py` | Razon de varianza `VR(2)` como proxy Hurst | `compute_hurst_ratio_e8` (`div_e8(v2, v1)` sobre retornos 2s vs 1s) | `scripts/research/hft_alpha_shields.py:65` |
| `hft_alpha_shields.py` | Compuerta live Capa 0 | `check_layer0_live`: Tick `<= 1.50 bps`, Walk `<= 5.0 bps`, Depth `>= $1,000`, `|basis| <= 100 bps`, funding adverso `side * fr_e8 >= 100_000` o `fi_h == 1`, friccion `>= 35 bps` | `scripts/research/hft_alpha_shields.py:75` |
| `hft_alpha_shields.py` | Aborto temprano Capa 3 y permiso re-peg | `evaluate_early_abort` (Moallemi-Yuan `Q_rem < queue_abort_ratio_e8 * Q_0` [`15%` TIGHT / `20%` MODERATE] & `hawkes_opp > 3.0`, Hurst `> 197_246_540`, micro drift `> 0.75 ticks`, TTL `3,800 ms`) y `can_repeg` (`< 200_000_000`) | `scripts/research/hft_alpha_shields.py:89, 102` |
| `hft_alpha_shields.py` | Flujo de trades: `X_TFI`, `VPIN` y `Hawkes` | `on_trade`: `X_TFI` 15s, `VPIN` en buckets de `$2,000` (ventana 20) y Hawkes recursivo entero 20ms (`98_019_867`) | `scripts/research/hft_alpha_shields.py:165` |
| `hft_alpha_shields.py` | Senal unificada, vetos Capa 1–2 y Arm-and-Fire | `on_book`: EMA `mu_t`, `sign(Z_t) == sign(dp_t)` estricto, veto drift 6h (`600 bps`), veto OFI ancla, `DELTA_ARM_MS = 1,200` con desaceleracion de Lyapunov y Penny-Jump | `scripts/research/hft_alpha_shields.py:203` |
| `hft_exit_portfolio.py` | Constantes Wald SPRT, Liq 1.5x y Choque `G5/H5` | `WALD_A_HOLD_E8 = 289_037_176`, `WALD_B_UNWIND_E8 = -225_129_180`; `LIQ_MULT_LONG_E8 = 33_833_333` / `LIQ_MULT_SHORT_E8 = 166_166_667`; `SHOCK_MOVE_E8 = 25_555_000` (`25% + 55.5 bps`) | `scripts/research/hft_exit_portfolio.py:19-21` |
| `hft_exit_portfolio.py` | Cota estricta `Zero-Loss` y clamp pasivo | `compute_zero_loss_bound` (`4.0 bps + max(1 tick, 1.0 bp)` cuantizado a tick) y `clamp_passive_exit_px` | `scripts/research/hft_exit_portfolio.py:35, 39` |
| `hft_exit_portfolio.py` | Geometrias dinamicas de TP/SL | `compute_tp_sl_bps_e8`: `COMPACT` (`[35, 90]` / `[55, 120]` bps), `WIDE` (`[45, 120]` / `[65, 150]` bps) | `scripts/research/hft_exit_portfolio.py:42` |
| `hft_exit_portfolio.py` | Ratchet convexo de ganancia MFE | `compute_mfe_ratchet_kappa_e8`: `kappa in [0.35, 0.75]` cuadratico por encima de `50%` del TP | `scripts/research/hft_exit_portfolio.py:47` |
| `hft_exit_portfolio.py` | Precio de liquidacion aislada `1.5x` | `compute_liq_px_e8` | `scripts/research/hft_exit_portfolio.py:53` |
| `hft_exit_portfolio.py` | Dimensionamiento Capa 5 y guardias de riesgo | `size_entry_order`: `r_trade = 0.50%`, `L_ind = 10%`, `L_gross = 25%`, NY 13–21 UTC `NY_HALF_RISK`, max `2` mismo lado / `3` totales, `0` piramidacion, anti-dust `>= $10` | `scripts/research/hft_exit_portfolio.py:101` |
| `hft_exit_portfolio.py` | Liquidacion bidireccional de funding | `on_funding_tick`: `-side * qty * mark * fr_e8` (`1 bp = 10_000 E8`), idempotente por `nf_ms` | `scripts/research/hft_exit_portfolio.py:135` |
| `hft_exit_portfolio.py` | Motor 1s de Wald SPRT y Anti-Grinder | `_update_1s_wald_grinder`: ventana Wald `[18s, 300s]` + anti-grinder `> 300s` (3s adversos consecutivos) | `scripts/research/hft_exit_portfolio.py:145` |
| `hft_exit_portfolio.py` | Custodia cinematica, `P1_CHATTERING`, markouts y `LVR` | `step_position`: curva 15 nodos, contadores `exit_regime_switches_count` / `exit_repegs_count`, markouts `1s/5s/15s`, `lvr_cont_e8`, `SL_MARKPRICE`, `LIQ_1_5X` | `scripts/research/hft_exit_portfolio.py:161` |
| `hft_exit_portfolio.py` | Paridad contable, choque y `SqMDD` acumulado | `check_parity_and_shock`: `delta_e8 == 0`, MDD diario/total, `sq_mdd_dir_e8` y `sq_mdd_gross_e8` desde `peak_equity_e8`, `normal_liqs` | `scripts/research/hft_exit_portfolio.py:243` |
| `hft_forensic_vault.py` | 7 tipos canonicos de evento y campos `SqMDD` | `EVENT_TYPES` (`:42`) y `_PARITY_FIELDS` (`:51`, incluye `sq_mdd_dir_e8`, `sq_mdd_gross_e8`) | `scripts/research/hft_forensic_vault.py:42, 51` |
| `hft_forensic_vault.py` | Baul forense, `P1_CHATTERING` y oraculos | `ForensicVault`: `SESION_BOOT` (`:77`), `record_parity_sync` (`:107`), `register_shield` dedup 15s (`:116`), `record_partial_harvest` (`:133`), `record_trade_close` + `P1_CHATTERING` (`:146`), `_resolve_shield_item` (`:186`), `_resolve_post_item` (`:206`), `finalize` (`:234`) | `scripts/research/hft_forensic_vault.py:77, 107, 116, 133, 146, 186, 206, 234` |
| `hft_forensic_analyzer.py` | Estadistico HAC Newey-West | `newey_west_t_stat` (lag Bartlett `floor(4*(T/100)^(2/9))`, `erfc` bilateral) | `scripts/research/hft_forensic_analyzer.py:34` |
| `hft_forensic_analyzer.py` | Correccion multiple y p-valor placebo | `holm_bonferroni` (`alpha=0.01`, `K=8`) y `phipson_smyth_p` (`(1 + count(placebo >= real)) / (B + 1)`) | `scripts/research/hft_forensic_analyzer.py:50, 64` |
| `hft_forensic_analyzer.py` | Analizador de 6 matrices forenses 360 | `analyze_vault` | `scripts/research/hft_forensic_analyzer.py:133` |
| `hft_forensic_analyzer.py` | Profit Factor exacto E8 y compuertas Spec 08 `H1..H6` | `compute_profit_factor` (`sum_wins*100 >= 135*sum_losses`) y `evaluate_h1_h6` (`min_oos_trades=500`, H1..H6 Spec 08) | `scripts/research/hft_forensic_analyzer.py:203, 211` |
| `phase0hb_replay_runner.py` | Grilla `K=8`, generador, barrido, placebo homogeneo y pipeline | `GRID_K8` (`:27`), `generate_synthetic_l2_tape` (`:82`), `_run_single_pass` (`:159`), `_run_postonly_placebo` (`:241`, mismo `ny_mode` + `p_placebo_t_nw` / `p_placebo_net`), `run_phase0hb_pipeline` (`:275`) | `scripts/research/phase0hb_replay_runner.py:27, 82, 159, 241, 275` |

---

## 3. Auditoria del Baul Forense 360

### 3.1 Los 7 Esquemas Canonicos (`EVENT_TYPES`)

El baul `ForensicVault` (`scripts/research/hft_forensic_vault.py`) persiste en JSONL canonico los 7 esquemas obligatorios (`EVENT_TYPES`, linea `41`):

1. **`SESION_BOOT`**: Metadatos de arranque (`session_id`, `split`, `config_id`, `params`, `initial_equity_e8`, `anchor_symbol`, `symbols`, `first_ex_ms`, `mid_ex_ms`, `last_ex_ms`).
2. **`PARITY_SYNC_E8`**: Instantanea horaria y de cierre (`equity_contable_e8`, `equity_mtm_e8`, `delta_e8`, `mdd_total_e8`, `mdd_daily_e8`, `shock_dir_pct_e8`, `shock_gross_pct_e8`, `sq_mdd_dir_e8`, `sq_mdd_gross_e8`, `shock_liquidations`).
3. **`AUDITORIA_ESCUDO_15S`**: Evaluacion contrafactual de vetos con deduplicacion por `(symbol, shield_code, ts_ms // 15_000)` en horizontes `+5s / +15s / +60s` (`move_5s_bps_e8`, `move_15s_bps_e8`, `move_60s_bps_e8`, `est_saved_usd_e8`) y clasificacion en `CAPITAL_SAVED_TRUE_SHIELD` (`<= -2.0 bps`), `NEUTRAL_CHOP_FILTERED` o `FALSE_REJECTION_OPPORTUNITY_LOST` (`>= +4.0 bps`).
4. **`COSECHA_PARCIAL_TRAMO`**: Hito de activacion del ratchet MFE por encima de `50%` del TP (`mfe_bps_e8`, `tp_bps_e8`, `kappa_e8`, `lock_bps_e8`, `ratchet_px_e8`).
5. **`CIERRE_OPERACION_REAL`**: Registro completo de cada trade cerrado (`gross_pnl_e8`, `entry_fee_e8`, `exit_fee_e8`, `funding_e8`, `net_pnl_e8`, `net_bps_e8`, `markout_1s/5s/15s_bps_e8`, `lvr_cont_e8`, `lvr_settled_e8`, `alpha_ex_lvr_e8`, `zero_loss_px_e8`, `zero_loss_respected`, `curva_cinematica_15`, `t_mfe_ms`, `t_mae_ms`, `rho_tau_e8`, `eta_mfe_e8`, `hitos_custodia`, `exit_regime_switches_count`, `exit_repegs_count`, `patologias`, `utc_hour`, `is_ny_session`, `concurrent_slots`, `is_maker_entry`, `is_maker_exit`).
6. **`AUDITORIA_POST_CIERRE_60S`**: Evaluacion causal post-salida en horizontes `+5s / +15s / +30s / +60s` (`post_5s_bps_e8`, `post_15s_bps_e8`, `post_30s_bps_e8`, `post_60s_bps_e8`) con veredictos `SAVED_BY_EXIT` (`post_15s <= -1.5 bps` o `post_60s <= -2.5 bps`), `OPTIMAL_CREST` y `PREMATURE_EXIT_LEFT_ON_TABLE` (`post_15s >= +3.0 bps` o `post_60s >= +5.0 bps`).
7. **`RESUMEN_DIAGNOSTICO_SESION`**: Cierre consolidado con `event_counts`, `trades_closed`, `shield_episodes`, `post_close_audits`, `partial_harvests`, `parity_syncs`, `max_abs_drift_e8`, `final_equity_e8`, `net_pnl_e8`, `lvr_settled_e8` y `alpha_ex_lvr_e8`.

### 3.2 Curva Cinematica de 15 Nodos y Banderas de Patologia `P1..P7`

Cada operacion abierta registra la evolucion en bps a lo largo de la curva de 15 nodos `(1, 3, 5, 10, 15, 18, 25, 30, 45, 60, 75, 120, 180, 300, 600)` segundos (`KINEMATIC_NODES_SEC`), junto con `t_mfe_ms`, `t_mae_ms`, `rho_tau_e8 = t_mfe_ms * E8 / hold_ms`, `eta_mfe_e8 = net_pnl_bps_e8 / mfe_bps_e8`, la lista secuencial `hitos_custodia` y las banderas automaticas `P1..P7`:

- `P1_TOXIC_MARKOUT_15S`: `markout_15s_bps_e8 < 0`
- `P1_CHATTERING`: `exit_regime_switches_count >= 2` o `exit_repegs_count >= 2` (trazable bajo `P1` en el analizador 360)
- `P2_WALD_UNWIND`: salida o decision `WALD_UNWIND`
- `P3_ANTI_GRINDER`: salida o disparo `ANTI_GRINDER`
- `P4_SL_STRUCTURAL`: cierre por `SL_MARKPRICE` o `LIQ_1_5X`
- `P5_POST_TP_RATCHET`: cierre por `MFE_RATCHET_MAKER` o ratchet activo
- `P6_MFE_DECAY`: `mfe_bps_e8 >= 10 bps` con eficiencia de captura `eta_mfe_e8 < 0.50` (`50_000_000`)
- `P7_ADVERSE_FUNDING`: `funding_e8 < 0`

### 3.3 Las 6 Matrices Forenses 360 (`analyze_vault`)

`analyze_vault` (`scripts/research/hft_forensic_analyzer.py:133`) construye 6 matrices analiticas sobre cualquier baul JSONL:

1. **`parity_and_attribution`**: Verificacion contable (`max_abs_drift_e8 == 0`, `identity_ok`) y atribucion completa `gross_pnl_e8 - fees_e8 + funding_e8 == net_pnl_e8` y `net_pnl_e8 - lvr_settled_e8 == alpha_ex_lvr_e8`.
2. **`hold_buckets`**: Segmentacion por duracion (`<5s`, `5-18s`, `18-60s`, `60-300s`, `>300s`) con conteo, ganadoras, WR% y `avg_net_bps_e8`.
3. **`win_ceilings`**: Deciles de MFE (`mfe_deciles_bps_e8`), promedios `avg_eta_mfe_e8` y `avg_rho_tau_e8`, distribucion de veredictos `post_close_verdicts` y promedios `+15s / +60s`.
4. **`cadence_and_concurrency`**: Rendimiento por hora UTC (`by_utc_hour`), comparativa `ny_vs_non_ny` y distribucion de concurrencia (`concurrency_dist`).
5. **`shield_precision`**: Precision empirica por codigo de escudo (`episodes`, `true_shield`, `false_rejection`, `neutral_chop`, tasas % y `est_saved_usd_e8`).
6. **`pathologies_and_loso`**: Frecuencia absoluta y % de `P1..P7` (`pathology_rates`), desglose `by_symbol` y peor escenario Leave-One-Symbol-Out (`loso_min_net_e8`).

---

## 4. Resultados del Smoke Sintetico End-to-End (`2x SHA-256` Identico)

Ejecutado mediante `python -B scripts/research/phase0hb_replay_runner.py --synthetic-smoke` sobre cinta sintetica determinista (`ANCHOR0USDT`, `UV1USDT`, `UV2USDT`, capital inicial `W0 = $2,000` [`200_000_000_000` E8], `clip_usd_e8 = $200`). El candidato seleccionado en Train sintetico (con `min_train_trades = 1` en modo smoke) fue **`K2_TIGHT_COMPACT_NYHALF`** (`ENTRY_PROFILE = TIGHT`, `EXIT_GEOM = COMPACT`, `NY_MODE = NY_HALF_RISK`).

### 4.1 Determinismo `2x SHA-256` y Conteo de Eventos del Baul (Train & OOS)

| Artefacto Producido | Digest SHA-256 Identico en Ambas Corridas (`Run 1 == Run 2`) |
| :--- | :--- |
| `phase0hb_results.json` | `999472eb1b9ee331f4a84a93eb8c464b4769d5b37da835d353e572b6f5d46c33` |
| `phase0hb_summary.csv` | `e1f5b94bd3073a7156152013a6c5e7bfe095c6f0897000423ad0015e92655fe7` |
| `baul_v6uv_forense_train.jsonl` | `f4afb6600a39f6e8e79eae8c12dd33973dd99a9c90c01b3cff0ac54476693871` |
| `baul_v6uv_forense.jsonl` | `2dde555566cc71d1cb98811c3cba94fdd92f2d94c3a8dfa4ced4f70d9f1a8720` |

Ambos splits (`TRAIN` y `OOS`) poblaron de manera identica los **7/7 esquemas canonicos** (`16` eventos totales por split):
`SESION_BOOT: 1`, `PARITY_SYNC_E8: 1`, `AUDITORIA_ESCUDO_15S: 1`, `COSECHA_PARCIAL_TRAMO: 4`, `CIERRE_OPERACION_REAL: 4`, `AUDITORIA_POST_CIERRE_60S: 4`, `RESUMEN_DIAGNOSTICO_SESION: 1`.

### 4.2 Metricas 360 del Candidato OOS (`K2_TIGHT_COMPACT_NYHALF`)

- **Paridad y Atribucion (`parity_and_attribution`)**: `max_abs_drift_e8 = 0`, `delta_e8 = 0`, `identity_ok = true`, `gross_pnl_e8 = 244,000,000`, `fees_e8 = 15,970,400`, `funding_e8 = -3,992,000`, `net_pnl_e8 = 224,037,600` (`$2.240376`), `lvr_settled_e8 = 1,471,160`, `alpha_ex_lvr_e8 = 222,566,440`, `final_equity_e8 = 200,224,037,600` (`$2,002.240376`).
- **Buckets de Duracion (`hold_buckets`)**: `5-18s`: `count = 4`, `wins = 4` (`100.0%` WR), `avg_net_bps_e8 = 5,628,519,746` (`~56.29 bps`).
- **Techos de Ganancia (`win_ceilings`)**: `avg_eta_mfe_e8 = 48,393,932`, `avg_rho_tau_e8 = 84,285,714`, `post_close_verdicts = {"PREMATURE_EXIT_LEFT_ON_TABLE": 2, "SAVED_BY_EXIT": 2}`.
- **Precision de Escudos (`shield_precision`)**: `C1_JUMP_RATIO`: `episodes = 1`, `true_shield = 1` (`100.0%`), `est_saved_usd_e8 = 666,813,899` (`$6.668139`).
- **Patologias y LOSO (`pathologies_and_loso`)**: `UV1USDT = 112,018,800` (`2` trades), `UV2USDT = 112,018,800` (`2` trades), `loso_min_net_e8 = 112,018,800`; `P5 = 2 (50%)`, `P6 = 2 (50%)`, `P7 = 4 (100%)`, `P1..P4 = 0`.

### 4.3 Grilla `K = 8` (Base Train/OOS), Stress OOS, Placebo y Veredicto Spec 08 `H1..H6`

| Configuraciones `GRID_K8` (Base Train & OOS) | `n_trades` | `net_pnl_e8` | `PF` | `t_nw` | `p_nw` | `mdd_total_e8` | `sq_mdd_gross_e8` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `K1_TIGHT_COMPACT_NYFULL` / `K5_MOD_COMPACT_NYFULL` | 4 | 450,045,419 | `INF` | 7.704583 | `1.3127e-14` | 54,152 | 2,608,926 (`2.609%`) |
| `K2_TIGHT_COMPACT_NYHALF` / `K6_MOD_COMPACT_NYHALF` *(Seleccionada)* | 4 | 224,037,600 | `INF` | 7.727113 | `1.1001e-14` | 26,982 | 1,299,943 (`1.300%`) |
| `K3_TIGHT_WIDE_NYFULL` / `K7_MOD_WIDE_NYFULL` | 4 | 570,621,299 | `INF` | 6.443580 | `1.1669e-10` | 54,136 | 2,608,141 (`2.608%`) |
| `K4_TIGHT_WIDE_NYHALF` / `K8_MOD_WIDE_NYHALF` | 4 | 284,025,600 | `INF` | 6.456492 | `1.0716e-10` | 26,982 | 1,299,943 (`1.300%`) |

- **OOS Stress (`RTT 50 ms`, `SL +2 ticks`)**: `K2_TIGHT_COMPACT_NYHALF` -> `4` trades, `net_pnl_e8 = 224,037,600`, `t_nw = 7.727113`, `mdd_total_e8 = 26,982`, `sq_mdd_gross_e8 = 1,299,943`, `max_abs_drift_e8 = 0`.
- **Placebo Homogeneo (`ny_mode = NY_HALF_RISK`, `B = 200`, `seed = 20261222`)**: `pool_size = 147`, `real_metric = 2.240376`, `real_t_nw = 7.727113`, `placebo_mean = -13.253907`, `placebo_median = -11.743044`, `p_placebo_t_nw = 0.004975 < 0.05`, `p_placebo_net = 0.004975 < 0.05`.
- **Veredicto Spec 08 `H1..H6` en Smoke Sintetico**: **`GO (6/6 PASS)`**:
  - `H1`: `n_trades_oos = 4 >= 1` (`min_oos_trades = 500` en corrida oficial 7d) (`PASS`)
  - `H2`: `net_pnl_oos_e8 = 224,037,600 > 0`, `PF >= 1.35` (`sum_losses_e8 = 0`), `stress_net_pnl_e8 = 224,037,600 > 0` (`PASS`)
  - `H3`: `maker_exit_ratio_non_sl = 1.0 >= 0.80`, `alpha_ex_lvr_e8 = 222,566,440 > 0` (`PASS`)
  - `H4`: `net_pnl_ex_top3_e8 = 139,034,500 > 0`, `loso_min_net_e8 = 112,018,800 > 0` (`PASS`)
  - `H5`: `normal_liqs = 0`, `shock_liqs = 0`, `mdd_daily_e8 = 26,982 <= 5%`, `mdd_total_e8 = 26,982 <= 12%`, `sq_mdd_dir_e8 = 1,299,943 <= 12%`, `sq_mdd_gross_e8 = 1,299,943 <= 12%`, `delta_e8 = 0`, `max_abs_drift_e8 = 0`, `zero_loss_violations = 0` (`PASS`)
  - `H6`: `t_nw = 7.727113 > 0`, `p_holm_k8 = 8.801e-14 < 0.01`, `p_placebo_t_nw = 0.004975 < 0.05`, `p_placebo_net = 0.004975 < 0.05` (`PASS`)

> **Nota Metodologica**: En el smoke sintetico se habilita `min_train_trades = 1`, `min_oos_trades = 1` y `B = 200` iteraciones placebo para validar el flujo completo y el poblado de los 7 esquemas en 2 horas sinteticas; la evaluacion oficial sobre la cinta real de 7 dias en Fase 0H-C aplica estrictamente `min_train_trades = 250`, `min_oos_trades = 500` y `B = 2000` iteraciones de placebo (`--placebo-iters 2000`).

---

## 5. Evidencia Cruda QA

Todas las verificaciones tecnicas se ejecutaron con `python -B` sin contaminar el arbol de trabajo ni acceder a `data_local\l2_tape\`:

1. **`py_compile` (`7/7 .py` hacia `tempfile.TemporaryDirectory()`)**: `PASS` (`0 __pycache__`, `0 .pyc`).
2. **`6x --self-test` (`python -B`)**:
   - `hft_fifo_book.py --self-test`:
     ```text
     {"ast_zero_float": true, "micro_e8": 10000500000, "self_test": "PASS"}
     ```
   - `hft_alpha_shields.py --self-test`:
     ```text
     {"ast_zero_flt": true, "lines": 334, "self_test": "PASS"}
     ```
   - `hft_exit_portfolio.py --self-test`:
     ```text
     {"ast_zero_float": true, "delta_e8": 0, "self_test": "PASS", "shock_gross_pct_e8": 6376323}
     ```
   - `hft_forensic_vault.py --self-test`:
     ```text
     {"ast_zero_float": true, "event_types": 7, "lines": 339, "max_abs_drift_e8": 0, "self_test": "PASS", "sha256": "1ee3c75cc1252e2eabc4d42c30907f2a6eb7553d586708e2b2ac92c2378f22c1"}
     ```
   - `hft_forensic_analyzer.py --self-test`:
     ```text
     {"go_verdict": "GO", "kill_verdict": "FALSADO_KILL", "schemas": 7, "self_test": "PASS"}
     ```
   - `phase0hb_replay_runner.py --self-test`:
     `PASS` (`2x SHA-256` match, `max_abs_drift_e8: 0`, `verdict: "GO"`, `7/7` esquemas en Train y OOS).
3. **Bateria `unittest` completa (`python -B -m unittest discover -s tests -p "test_*.py" -v`)**:
   ```text
   Ran 26 tests in 3.403s -> OK
   ```
   *(Cobertura acumulada: `6` tests en `tests/test_hft_core.py` + `10` tests en `tests/test_phase0ha_hft_suite.py` + `10` tests en `tests/test_phase0hb_hft_suite.py`.)*
4. **Auditoria AST cero-float (`4/4` modulos hot-path)**: `PASS`.
5. **Higiene global (`v6uv_common.audit_repo_hygiene('.')`)**: `ok: True` (`0 __pycache__`, `0 .pyc`, `0 BOM`, `0 CRLF`, `0 non-UTF8`, `0 .py > 350 lines`).
6. **Cortafuegos de cinta live**: `data_local\l2_tape\` NUNCA fue leida, listada, abierta ni modificada.

---

## 6. Comandos Exactos PowerShell (`python -B`) para Evaluacion sobre Cinta Live de 7 Dias (Fase 0H-B + 0H-C)

Una vez finalizada la captura continua de 7 dias en `data_local/l2_tape`, ejecutar desde `D:\Desarrollo\VORTEX-ALFA-6-UV` en Windows PowerShell 5.1:

```powershell
# 1. Auditar la cinta live de 7 dias primero
python -B scripts/research/hft_l2_auditor.py --tape-dir data_local/l2_tape --out data_local/phase0hb_out/l2_audit_summary.json ; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 2. Ejecutar replay oficial Fase 0H-B + Fase 0H-C (K_HFT = 8, B = 2000, seed = 20261222)
python -B scripts/research/phase0hb_replay_runner.py --tape-dir data_local/l2_tape --out-dir data_local/phase0hb_out --placebo-iters 2000 --placebo-seed 20261222 ; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. Inspeccionar las 6 matrices forenses 360 en los baules OOS y Train
python -B scripts/research/hft_forensic_analyzer.py --vault data_local/phase0hb_out/baul_v6uv_forense.jsonl --out data_local/phase0hb_out/oos_360_analysis.json ; python -B scripts/research/hft_forensic_analyzer.py --vault data_local/phase0hb_out/baul_v6uv_forense_train.jsonl --out data_local/phase0hb_out/train_360_analysis.json
```
