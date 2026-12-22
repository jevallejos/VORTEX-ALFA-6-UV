# VORTEX-6-HFT-UV (Bybit UTA V5)

Chasis de investigacion HFT de alta disciplina para perpetuos ultra-volatiles sobre cinta L2 real (Bybit UTA V5).

## Principio $0.00 Primero

`0` Rust y `0` infraestructura AWS hasta aprobar **6/6 compuertas bloqueantes (`H1..H6`)** en replay FIFO determinista sobre cinta L2 real.

## Arquitectura HFT de 6 Capas

1. **Ingesta L2 virgen**: grabacion sincronizada de `orderbook`, `publicTrade` y `tickers` (Bybit UTA V5).
2. **Estado determinista del libro**: precios y cantidades en enteros fijos E8 (`10^8`, cero `float` financiero).
3. **Senales de microestructura**: generacion con presupuesto estricto de hipotesis (`K_HFT`).
4. **Simulador FIFO L2**: cola realista con latencia `RTT >= 25 ms` y limite de cancelaciones `<= 25%`.
5. **Validacion estadistica**: compuertas bloqueantes `H1..H6` contra sesgo de seleccion y microestructura.
6. **Ejecucion Rust (4 Leyes D)**: habilitada unicamente tras veredicto `6/6 GO`.

## Hoja de Ruta

| Fase | Alcance | Presupuesto `K_HFT` | Criterio de Paso |
| :--- | :--- | :--- | :--- |
| **Fase 0H-A** | Grabador L2 + `publicTrade` + `tickers` (Python 3 stdlib puro) | `K_HFT = 0` | Cinta L2 integra y reproducible en `data_local/` |
| **Fase 0H-B** | Simulador FIFO (`RTT >= 25 ms`, `<= 25%` cancelaciones) | `K_HFT <= 8` | Replay determinista sin `float` y cero drift |
| **Fase 0H-C** | Graduacion de compuertas `H1..H6` | Acumulado controlado | `6/6 GO` verificable |
| **Fase 1** | Motor de ejecucion en Rust (4 Leyes D) | Post-graduacion | Solo tras `6/6 GO` en Fase 0H-C |

## Nucleo Conservado y Verificacion QA

- `scripts/research/v6uv_common.py`: aritmetica E8 determinista, escritura atomica UTF-8 LF y auditoria de higiene.
- `scripts/research/v6uv_progress.py`: barra de progreso stdlib sin `float`.
- `tests/test_hft_core.py`: bateria offline de exactitud E8 (oraculo `Fraction`), progreso, AST cero-float e higiene.

```powershell
python -B -m py_compile scripts/research/v6uv_common.py scripts/research/v6uv_progress.py tests/test_hft_core.py
python -B scripts/research/v6uv_common.py --self-test
python -B scripts/research/v6uv_progress.py --self-test
python -B -m unittest discover -s tests -p "test_*.py" -v
```

## Trazabilidad Historica

La era swing anterior (Fases `0A-0D`, estrategias `M5/M6/M7`, `M_cum_swing = 28`) quedo cerrada con veredicto `FALSADO_KILL` y archivada de forma inmutable en el tag Git `v0-swing-archive`. El registro documental vigente reside en [DOCS/INDEX.md](DOCS/INDEX.md).
