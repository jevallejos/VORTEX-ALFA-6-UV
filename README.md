# VORTEX-ALFA-6-UV

Fase 0A de infraestructura determinista de datos historicos, censo real de liquidez L5/L50 y auditoria forense offline para **VORTEX-ALFA-6-UV**.

## Principios No Negociables (Fase 0A)

- **Presupuesto estadistico**: `K = 0` (`M_cum_v6uv = 0`). Cero estrategias, cero simulaciones de PnL, cero backtests y cero pruebas de hipotesis.
- **Protocolo $0.00 primero**: Python 3 stdlib puro (`python -B`). Cero dependencias `pip` externas, cero Rust/Cargo en esta fase, `0` directorios `__pycache__`.
- **Aislamiento absoluto**: todo el trabajo y artefactos viven exclusivamente bajo `D:\Desarrollo\VORTEX-ALFA-6-UV`.
- **Exactitud contable E8**: todo precio, volumen, turnover, funding rate, profundidad USD y slippage se parsea con `decimal.Decimal` hacia enteros E8 (`10^8`), exigiendo `max_abs_drift_e8 == 0` y cero `float` en aritmetica monetaria o acumuladores de libro.
- **Higiene canonica**: UTF-8 sin BOM, fin de linea LF puro (`\n`), y cada modulo Python `<= 350` lineas fisicas.

## Estructura del Repositorio

- `scripts/research/v6uv_common.py` — Utilidades E8, cliente HTTP con backoff y manejo 451/403, escrituras atomicas LF, SHA-256 e higiene.
- `scripts/research/bybit_v5_collector.py` — Censo completo de instrumentos Bybit V5 (incluyendo contratos cerrados/pre-launch), selector dinamico sin listas manuales y descarga historica paginada (`kline` 5m/15m/1h, `mark` 15m/1h, `index` 15m/1h, `funding` con inferencia `8h/4h/1h`).
- `scripts/research/binance_fapi_collector.py` — Descarga de klines `1h` en Binance Futures (`quote_volume`, `taker_buy_share_e8`) con degradacion limpia ante `HTTP 451`/`403`.
- `scripts/research/l5_orderbook_census.py` — Censo real L5/L50 y simulador exacto walking-the-book (`$100`, `$200`, `$500`, `$1,000`, `$2,000` y `UNFILLABLE_L50`).
- `scripts/research/dataset_auditor.py` — Auditoria 100% offline y determinista (`2x SHA-256`) de gaps, OHLC, sesgo de supervivencia, resumen L5/M1 y conteo descriptivo (`K = 0`) de ventanas `1h` por turnover y retorno 24h.
- `tests/test_phase0a_suite.py` — Suite adversarial `unittest` independiente.
- `DOCS/PHASE_0A_CLOSURE_REPORT.md` y `DOCS/INDEX.md` — Reporte forense de cierre e indice oficial.
- `data_local/` — Artefactos locales generados al ejecutar los scripts (ignorado por `.gitignore`).

## Comandos Reproducibles (PowerShell, siempre `python -B`)

### 1. Compilacion, auto-pruebas y suite `unittest`
```powershell
python -B -m py_compile scripts/research/v6uv_common.py scripts/research/bybit_v5_collector.py scripts/research/binance_fapi_collector.py scripts/research/l5_orderbook_census.py scripts/research/dataset_auditor.py tests/test_phase0a_suite.py
python -B scripts/research/v6uv_common.py --self-test
python -B scripts/research/bybit_v5_collector.py --self-test
python -B scripts/research/binance_fapi_collector.py --self-test
python -B scripts/research/l5_orderbook_census.py --self-test
python -B scripts/research/dataset_auditor.py --self-test
python -B -m unittest discover -s tests -p "test_*.py" -v
```

### 2. Smoke Pull Real Acotado (14 dias)
```powershell
python -B scripts/research/bybit_v5_collector.py --out-dir data_local --days 14 --min-vol-byb-usd 20000000 --max-symbols 5 --regime-anchors BTCUSDT,ETHUSDT --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT
python -B scripts/research/binance_fapi_collector.py --out-dir data_local --days 14 --from-bybit-manifest data_local/census/download_manifest.json
python -B scripts/research/l5_orderbook_census.py --out-dir data_local --from-bybit-manifest data_local/census/download_manifest.json --top-n 25 --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT --samples 6 --interval-sec 2.0
python -B scripts/research/dataset_auditor.py --data-dir data_local --out data_local/audit_summary.json
```

### 3. Descarga Historica Completa (180 y 365 dias)
```powershell
# Descarga historica de 180 dias (universo dinamico completo >= $20M)
python -B scripts/research/bybit_v5_collector.py --out-dir data_local --days 180 --min-vol-byb-usd 20000000 --max-symbols 0 --regime-anchors BTCUSDT,ETHUSDT --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT
python -B scripts/research/binance_fapi_collector.py --out-dir data_local --days 180 --from-bybit-manifest data_local/census/download_manifest.json
python -B scripts/research/l5_orderbook_census.py --out-dir data_local --from-bybit-manifest data_local/census/download_manifest.json --top-n 25 --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT --samples 6 --interval-sec 2.0
python -B scripts/research/dataset_auditor.py --data-dir data_local --out data_local/audit_summary.json

# Descarga historica completa de 365 dias (universo dinamico completo >= $20M)
python -B scripts/research/bybit_v5_collector.py --out-dir data_local --days 365 --min-vol-byb-usd 20000000 --max-symbols 0 --regime-anchors BTCUSDT,ETHUSDT --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT
python -B scripts/research/binance_fapi_collector.py --out-dir data_local --days 365 --from-bybit-manifest data_local/census/download_manifest.json
python -B scripts/research/l5_orderbook_census.py --out-dir data_local --from-bybit-manifest data_local/census/download_manifest.json --top-n 25 --extra-census-symbols FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT --samples 6 --interval-sec 2.0
python -B scripts/research/dataset_auditor.py --data-dir data_local --out data_local/audit_summary.json
```
