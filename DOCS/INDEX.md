# DOCS/INDEX — VORTEX-6-HFT-UV

Indice oficial de trazabilidad del repositorio tras el reinicio limpio hacia el chasis **VORTEX-6-HFT-UV** (`K_HFT = 0`, cinta L2 virgen).

## Registro Oficial de Fases y Veredictos

| Fase / Era | Referencia / Documento | Presupuesto K | Estado / Veredicto | Resumen |
| :--- | :--- | :--- | :--- | :--- |
| **Fases 0A-0D (Era Swing)** | Tag Git `v0-swing-archive` | `M_cum_swing = 28` | `FALSADO_KILL` *(ARCHIVADO)* | Hipotesis swing M5/M6/M7 falsadas y archivadas; scripts, suites y reportes swing eliminados del workspace activo. |
| **Reset HFT (Base)** | `README.md`, `tests/test_hft_core.py` | `K_HFT = 0` | `ACTIVO (LISTO PARA 0H-A)` | Reinicio limpio de `VORTEX-6-HFT-UV` sobre cinta L2 virgen; nucleo E8 (`v6uv_common.py`) y barra stdlib (`v6uv_progress.py`) verificados. |
| **Fase 0H-A** | Grabador L2 + `publicTrade` + `tickers` *(proximo)* | `K_HFT = 0` | `PENDIENTE` | Captura determinista en Python 3 stdlib de cinta Bybit UTA V5 en `data_local/` (excluida de Git). |
| **Fase 0H-B** | Simulador FIFO L2 *(planificado)* | `K_HFT <= 8` | `PENDIENTE` | Replay FIFO con `RTT >= 25 ms` y `<= 25%` cancelaciones bajo aritmetica entera E8. |
| **Fase 0H-C** | Evaluacion `H1..H6` *(planificado)* | `K_HFT <= 8` | `PENDIENTE` | Graduacion obligatoria (`6/6 GO`) antes de habilitar Fase 1 (Rust 4 Leyes D, $0.00 primero). |
| **Fase 0H-A (Cierre Infraestructura L2)** | [DOCS/PHASE_0HA_HFT_CLOSURE_REPORT.md](PHASE_0HA_HFT_CLOSURE_REPORT.md) | `K_HFT = 0` | `PASS / LISTO PARA CAPTURA 7 DIAS` | Selector Capa 0, cliente RFC 6455, grabador horario `.jsonl.gz` y auditor E8 verificados (16/16 tests, AST 0-float, 2x SHA-256, smoke live 90s con 7 simbolos y 0 gaps/cruzados). |
| **Fase 0H-B (Construccion Simulador + Baul 360)** | [DOCS/PHASE_0HB_BUILD_CLOSURE_REPORT.md](PHASE_0HB_BUILD_CLOSURE_REPORT.md) | `K_HFT = 0 real / 8 reservado` | `BUILD_CERTIFIED_PENDING_7D_TAPE` | Simulador FIFO L2 E8 (RTT>=25ms, <=25% cancel), Capas 0-5, Baul Forense 360 (7 esquemas), Analizador H1..H6 y Runner K=8 certificados (26/26 unittest, AST 0-float 4/4, 2x SHA-256 sintetico, 0 acceso a cinta live). |

## Inventario Versionable Vigente (Nucleo Base)

1. `.gitignore`
2. `README.md`
3. `DOCS/INDEX.md`
4. `scripts/research/v6uv_common.py`
5. `scripts/research/v6uv_progress.py`
6. `tests/test_hft_core.py`

> `data_local/` se mantiene vacia en el arranque de `Fase 0H-A` y excluida de control de versiones.
