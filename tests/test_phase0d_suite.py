#!/usr/bin/env python3
"""Independent adversarial test suite for Phase 0D (M6 + M7) in VORTEX-ALFA-6-UV."""

from __future__ import annotations

import ast
from fractions import Fraction
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.m6_engine import M6Config, run_m6_simulation
from scripts.research.m6_signals import M6Signal, load_hourly_cache, scan_m6_signals
from scripts.research.m7_engine import M7Config, run_m7_simulation
from scripts.research.m7_signals import scan_m7_epochs
from scripts.research.phase0d_ablation import BASE_EQUITY_E8, _build_synthetic_fixture, _eval_gates_0d, _placebo_summary, run_ablation
from scripts.research.v6uv_common import E8, bps_e8, div_e8, sha256_file, write_json_canonical, write_jsonl_canonical
from scripts.research.v6uv_sim_data import MS_5M, MS_15M, MS_1H, Q3_START_MS, BtcContext, assert_zero_float_ast, load_jsonl_bulk, load_sim_datastore
from scripts.research.v6uv_stats import holm_bonferroni

RESEARCH_DIR = Path(ROOT, "scripts", "research")
E8_MODULES = ("m6_signals.py", "m6_engine.py", "m7_signals.py", "m7_engine.py")
PHASE0D_MODULES = E8_MODULES + ("phase0d_ablation.py",)
SYNTH_FIVE = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT", "ASSET4USDT")


def _init_store_meta(root: Path, ws: int, we: int, syms: list[str], iv_map: dict[str, int] | None = None) -> None:
    write_json_canonical(Path(root, "census", "download_manifest.json"), {
        "window_start_ms": ws, "window_end_ms": we, "regime_anchors": [syms[0]], "selected_symbols": [{"symbol": s} for s in syms],
    })
    iv_m = iv_map or {}
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": [{
        "symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "",
        "fundingInterval": iv_m.get(s, 480), "priceFilter": {"tickSize": "0.01"},
        "lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001", "minNotionalValue": "5"},
    } for s in syms]})


def _flat_aux(root: Path, sym: str, ws: int, n_1h: int, mark_px_e8: int = 100 * E8, write_k5: bool = False) -> None:
    px = 100 * E8
    write_jsonl_canonical(Path(root, "binance_1h", f"{sym}.jsonl"), [
        {"ts_ms": ws + i * MS_1H, "close_e8": px, "quote_volume_e8": 2_500_000 * E8, "taker_buy_quote_volume_e8": 1_250_000 * E8, "taker_buy_share_e8": 50_000_000}
        for i in range(n_1h)
    ])
    write_jsonl_canonical(Path(root, "bybit_kline_15m", f"{sym}.jsonl"), [
        {"ts_ms": ws + i * MS_15M, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px, "volume_e8": 10 * E8, "turnover_e8": 1000 * E8}
        for i in range(n_1h * 4)
    ])
    write_jsonl_canonical(Path(root, "bybit_mark_15m", f"{sym}.jsonl"), [
        {"ts_ms": ws + i * MS_15M, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": (mark_px_e8 if i == 1 else px)}
        for i in range(n_1h * 4)
    ])
    if write_k5:
        write_jsonl_canonical(Path(root, "bybit_kline_5m", f"{sym}.jsonl"), [
            {"ts_ms": ws + i * MS_5M, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px}
            for i in range(n_1h * 12)
        ])


class TestPhase0DAdversarial(unittest.TestCase):
    """Seven independent adversarial test groups covering Phase 0D M6 + M7."""

    def test_strict_anti_lookahead_causality(self) -> None:
        ws = 1_766_361_600_000
        t0, we, t_cut = ws - 192 * MS_1H, ws + 240 * MS_1H, ws + 168 * MS_1H
        syms, brk = ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT"], {220, 340, 390}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            _init_store_meta(d, ws, we, syms)
            for idx, sym in enumerate(syms):
                k1, m1, i1, b1, fund = [], [], [], [], []
                for h in range(432):
                    ts = t0 + h * MS_1H
                    px = (100 * E8 + h * 10_000_000) if idx == 0 else ((100 * E8 + h * 40_000_000 + (3 * E8 if h in brk else 0)) if idx == 1 else ((350 * E8 - h * 40_000_000 - (3 * E8 if h in brk else 0)) if idx == 2 else 100 * E8 + h * 15_000_000))
                    turn = 2_500_000 * E8 if h in brk else 1_000_000 * E8
                    tbs = 40_000_000 if idx == 2 else (60_000_000 if idx in (1, 3) else 50_000_000)
                    k1.append({"ts_ms": ts, "open_e8": px, "high_e8": px + E8, "low_e8": px - E8, "close_e8": px, "volume_e8": 100 * E8, "turnover_e8": turn})
                    m1.append({"ts_ms": ts, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px})
                    i1.append({"ts_ms": ts, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px})
                    b1.append({"ts_ms": ts, "close_e8": px, "quote_volume_e8": 2_500_000 * E8, "taker_buy_quote_volume_e8": (2_500_000 * E8 * tbs) // E8, "taker_buy_share_e8": tbs})
                    if h % 8 == 0:
                        fund.append({"ts_ms": ts, "funding_rate_e8": 5_000, "inferred_interval_hours": 8})
                for sub, rows in (("bybit_kline_1h", k1), ("bybit_mark_1h", m1), ("bybit_index_1h", i1), ("binance_1h", b1), ("bybit_funding", fund)):
                    write_jsonl_canonical(Path(d, sub, f"{sym}.jsonl"), rows)
            st1 = load_sim_datastore(d)
            m6_1, m7_1 = scan_m6_signals(st1, load_hourly_cache(st1)), scan_m7_epochs(st1)
            m6_pre, m6_pl = [s for s in m6_1.signals if s.t_close_ms <= t_cut], [p for p in m6_1.placebo_pool_oos if p.t_close_ms <= t_cut]
            m7_pre = {lb: [e for e in m7_1.epochs_by_l[lb] if e.ts_close_ms <= t_cut] for lb in (72, 168)}
            self.assertGreater(len(m6_pre), 0)
            self.assertGreater(len(m6_pl), 0)
            self.assertTrue(any(e.long_cands and e.short_cands for e in m7_pre[168]))
            for sym in syms:
                for sub in ("bybit_kline_1h", "bybit_mark_1h", "bybit_index_1h", "binance_1h", "bybit_funding"):
                    p = Path(d, sub, f"{sym}.jsonl")
                    rows = load_jsonl_bulk(p)
                    for r in rows:
                        if sub != "bybit_funding" and int(r["ts_ms"]) >= t_cut:
                            for k in ("open_e8", "high_e8", "low_e8", "close_e8"):
                                if k in r:
                                    r[k] = 500 * E8 if sym == "ASSET2USDT" else 5 * E8
                            if "turnover_e8" in r:
                                r["turnover_e8"] = 1
                            if "quote_volume_e8" in r:
                                r["quote_volume_e8"] = 1
                            if "taker_buy_share_e8" in r:
                                r["taker_buy_share_e8"] = 10_000_000 if sym != "ASSET2USDT" else 90_000_000
                        elif sub == "bybit_funding" and int(r["ts_ms"]) > t_cut:
                            r["funding_rate_e8"] = 9_999_999
                    write_jsonl_canonical(p, rows)
            st2 = load_sim_datastore(d)
            m6_2, m7_2 = scan_m6_signals(st2, load_hourly_cache(st2)), scan_m7_epochs(st2)
            self.assertEqual([s for s in m6_2.signals if s.t_close_ms <= t_cut], m6_pre)
            self.assertEqual([p for p in m6_2.placebo_pool_oos if p.t_close_ms <= t_cut], m6_pl)
            self.assertNotEqual([s for s in m6_2.signals if s.t_close_ms > t_cut], [s for s in m6_1.signals if s.t_close_ms > t_cut])
            for lb in (72, 168):
                self.assertEqual([e for e in m7_2.epochs_by_l[lb] if e.ts_close_ms <= t_cut], m7_pre[lb])
                self.assertNotEqual([e for e in m7_2.epochs_by_l[lb] if e.ts_close_ms > t_cut], [e for e in m7_1.epochs_by_l[lb] if e.ts_close_ms > t_cut])

    def test_fraction_oracle_funding_scale_and_sign(self) -> None:
        self.assertEqual(round(Fraction(1, 10_000) * E8), 10_000)
        self.assertEqual(round(Fraction(10, 10_000) * E8), 100_000)
        self.assertEqual(round(Fraction(15, 10_000) * E8), 150_000)
        self.assertEqual(bps_e8(1, 10_000), E8)  # 1 bp = 10^8 in bps_e8 vs 10_000 in funding_rate_e8
        mark_px_e8 = 101_370_000_00
        with tempfile.TemporaryDirectory() as tmp:
            d, ws = Path(tmp), Q3_START_MS
            syms = ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT"]
            _init_store_meta(d, ws, ws + 8 * MS_1H, syms)
            for s in syms:
                _flat_aux(d, s, ws, 8, mark_px_e8=mark_px_e8, write_k5=True)
            write_jsonl_canonical(Path(d, "bybit_funding", "ANCHOR0USDT.jsonl"), [])
            write_jsonl_canonical(Path(d, "bybit_funding", "ASSET1USDT.jsonl"), [{"ts_ms": ws + 2 * MS_15M, "funding_rate_e8": 100_000, "inferred_interval_hours": 8}])
            write_jsonl_canonical(Path(d, "bybit_funding", "ASSET2USDT.jsonl"), [{"ts_ms": ws + 2 * MS_15M, "funding_rate_e8": -123_456, "inferred_interval_hours": 8}])
            st, ctx = load_sim_datastore(d), BtcContext("ANCHOR0USDT", [ws], [100 * E8], {})
            m6_cfg, m7_cfg = M6Config("M6_F", 24, "BOTH", "TP_15_30", 0, 0, 10_000 * E8), M7Config("M7_F", 72, 12, "BTC_REGIME_DIR", 0, 0, 10_000 * E8)
            c_map = {s: 100 * E8 for s in syms}
            for sym, rate_e8 in (("ASSET1USDT", 100_000), ("ASSET2USDT", -123_456)):
                for side in (1, -1):
                    r6 = run_m6_simulation(st, ctx, [M6Signal(sym, ws + MS_15M, side, 100 * E8, 5_000_000, E8, True, True, 0, True)], m6_cfg, ws, ws + 3 * MS_15M, compute_mtm_and_g5=False)
                    ep = SimpleNamespace(ts_close_ms=ws, is_24h_utc=True, long_cands=([SimpleNamespace(symbol=sym, close_1h_e8=100 * E8)] if side == 1 else []), short_cands=([SimpleNamespace(symbol=sym, close_1h_e8=100 * E8)] if side == -1 else []), btc_ret_168h_e8=side * 10 * E8, close_1h_by_sym=c_map)
                    r7 = run_m7_simulation(st, ctx, [ep], m7_cfg, ws, ws + 3 * MS_15M, compute_mtm_and_g5=False)
                    for tr in (r6.trades[0], r7.trades[0]):
                        exp = round(Fraction(-side * tr.qty_e8 * mark_px_e8 * rate_e8, E8 * E8))
                        self.assertEqual(tr.drift_e8, 0)
                        self.assertLessEqual(abs(tr.funding_e8 - exp), 1)
                        self.assertEqual(tr.funding_e8 > 0, (side * rate_e8) < 0)
        with tempfile.TemporaryDirectory() as tmp2:
            d2, ws2 = Path(tmp2), 1_766_361_600_000
            t0, we2, s2 = ws2 - 80 * MS_1H, ws2 + 60 * MS_1H, ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT"]
            _init_store_meta(d2, ws2, we2, s2, iv_map={"ASSET2USDT": 60})
            for sym in s2:
                k1, m1, i1, b1 = [], [], [], []
                for h in range(140):
                    ts = t0 + h * MS_1H
                    if sym == "ANCHOR0USDT":
                        px, tbs, turn = 100 * E8 + h * 3_000_000, 50_000_000, 1_000_000 * E8
                    elif h <= 104:
                        px = 100 * E8 + min(9, max(0, h - 76)) * 2_500_000_00 + (2_500_000_00 if h >= 86 else 0)
                        tbs, turn = (58_000_000 if h in (81, 82) else 50_000_000), (2_000_000 * E8 if h in (81, 82) else 1_000_000 * E8)
                    else:
                        px = max(20 * E8, 125 * E8 - (h - 104) * 3_000_000_00)
                        tbs, turn = (42_000_000 if h in (108, 109) else 50_000_000), (2_000_000 * E8 if h in (108, 109) else 1_000_000 * E8)
                    k1.append({"ts_ms": ts, "open_e8": px, "high_e8": px + E8, "low_e8": px - E8, "close_e8": px, "volume_e8": 100 * E8, "turnover_e8": turn})
                    m1.append({"ts_ms": ts, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px})
                    i1.append({"ts_ms": ts, "open_e8": px, "high_e8": px, "low_e8": px, "close_e8": px})
                    b1.append({"ts_ms": ts, "close_e8": px, "quote_volume_e8": 2_500_000 * E8, "taker_buy_quote_volume_e8": (2_500_000 * E8 * tbs) // E8, "taker_buy_share_e8": tbs})
                for sub, rows in (("bybit_kline_1h", k1), ("bybit_mark_1h", m1), ("bybit_index_1h", i1), ("binance_1h", b1)):
                    write_jsonl_canonical(Path(d2, sub, f"{sym}.jsonl"), rows)
            write_jsonl_canonical(Path(d2, "bybit_funding", "ANCHOR0USDT.jsonl"), [{"ts_ms": t0, "funding_rate_e8": 0, "inferred_interval_hours": 8}])
            write_jsonl_canonical(Path(d2, "bybit_funding", "ASSET1USDT.jsonl"), [
                {"ts_ms": t0 + 82 * MS_1H, "funding_rate_e8": 149_999, "inferred_interval_hours": 8}, {"ts_ms": t0 + 83 * MS_1H, "funding_rate_e8": 150_000, "inferred_interval_hours": 8},
                {"ts_ms": ws2 + 12 * MS_1H, "funding_rate_e8": 10_000, "inferred_interval_hours": 8}, {"ts_ms": ws2 + 24 * MS_1H, "funding_rate_e8": 10_001, "inferred_interval_hours": 8},
                {"ts_ms": t0 + 109 * MS_1H, "funding_rate_e8": -149_999, "inferred_interval_hours": 8}, {"ts_ms": t0 + 110 * MS_1H, "funding_rate_e8": -150_000, "inferred_interval_hours": 8},
                {"ts_ms": ws2 + 36 * MS_1H, "funding_rate_e8": -10_000, "inferred_interval_hours": 8}, {"ts_ms": ws2 + 48 * MS_1H, "funding_rate_e8": -10_001, "inferred_interval_hours": 8},
            ])
            write_jsonl_canonical(Path(d2, "bybit_funding", "ASSET2USDT.jsonl"), [
                {"ts_ms": t0 + 82 * MS_1H, "funding_rate_e8": 99_999, "inferred_interval_hours": 1}, {"ts_ms": t0 + 83 * MS_1H, "funding_rate_e8": 100_000, "inferred_interval_hours": 1},
                {"ts_ms": ws2 + 12 * MS_1H, "funding_rate_e8": 0, "inferred_interval_hours": 1}, {"ts_ms": ws2 + 24 * MS_1H, "funding_rate_e8": 1, "inferred_interval_hours": 1},
                {"ts_ms": t0 + 109 * MS_1H, "funding_rate_e8": -99_999, "inferred_interval_hours": 1}, {"ts_ms": t0 + 110 * MS_1H, "funding_rate_e8": -100_000, "inferred_interval_hours": 1},
                {"ts_ms": ws2 + 36 * MS_1H, "funding_rate_e8": -1, "inferred_interval_hours": 1}, {"ts_ms": ws2 + 48 * MS_1H, "funding_rate_e8": 0, "inferred_interval_hours": 1},
            ])
            st2 = load_sim_datastore(d2)
            m6_v, m7_v = scan_m6_signals(st2, load_hourly_cache(st2)), scan_m7_epochs(st2)
            self.assertEqual(m6_v.diagnostics["rej_funding"], 4)
            sk = {(s.symbol, s.t_close_ms, s.side) for s in m6_v.signals}
            for sym in ("ASSET1USDT", "ASSET2USDT"):
                self.assertIn((sym, t0 + 82 * MS_1H, 1), sk)
                self.assertNotIn((sym, t0 + 83 * MS_1H, 1), sk)
                self.assertIn((sym, t0 + 109 * MS_1H, -1), sk)
                self.assertNotIn((sym, t0 + 110 * MS_1H, -1), sk)
            eps = {e.ts_close_ms: e for e in m7_v.epochs_by_l[72]}
            self.assertEqual({c.symbol for c in eps[ws2 + 12 * MS_1H].long_cands}, {"ASSET1USDT", "ASSET2USDT"})
            self.assertEqual(eps[ws2 + 24 * MS_1H].long_cands, [])
            self.assertEqual({c.symbol for c in eps[ws2 + 36 * MS_1H].short_cands}, {"ASSET1USDT"})
            self.assertEqual({c.symbol for c in eps[ws2 + 48 * MS_1H].short_cands}, {"ASSET2USDT"})

    def test_pessimistic_tiebreak_m6_and_emerg_stop_m7(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d, ws, n_5m = Path(tmp), Q3_START_MS, 600
            we, syms = ws + n_5m * MS_5M, ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT"]
            _init_store_meta(d, ws, we, syms)
            for s in syms:
                _flat_aux(d, s, ws, n_5m // 12 + 2)
                write_jsonl_canonical(Path(d, "bybit_funding", f"{s}.jsonl"), [])
            flat5 = lambda: [{"ts_ms": ws + i * MS_5M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8} for i in range(n_5m)]
            k1, k2, k3 = flat5(), flat5(), flat5()
            k1[10].update({"high_e8": 110 * E8, "low_e8": 95 * E8}); k1[155]["high_e8"] = 104 * E8; k1[156]["low_e8"] = 100_100_000_00
            k2[20].update({"low_e8": 90 * E8, "high_e8": 105 * E8}); k3[30]["low_e8"] = 96 * E8; k3[31]["high_e8"] = 99_900_000_00
            for s, arr in (("ANCHOR0USDT", flat5()), ("ASSET1USDT", k1), ("ASSET2USDT", k2), ("ASSET3USDT", k3)):
                write_jsonl_canonical(Path(d, "bybit_kline_5m", f"{s}.jsonl"), arr)
            m1_15 = [{"ts_ms": ws + i * MS_15M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": (92_000_000_01 if i == 0 else (92 * E8 if i == 1 else 100 * E8)), "close_e8": 100 * E8} for i in range(200)]
            m2_15 = [{"ts_ms": ws + i * MS_15M, "open_e8": 100 * E8, "high_e8": (107_999_999_99 if i == 0 else (108 * E8 if i == 1 else 100 * E8)), "low_e8": 100 * E8, "close_e8": 100 * E8} for i in range(200)]
            write_jsonl_canonical(Path(d, "bybit_mark_15m", "ASSET1USDT.jsonl"), m1_15)
            write_jsonl_canonical(Path(d, "bybit_mark_15m", "ASSET2USDT.jsonl"), m2_15)
            st, ctx = load_sim_datastore(d), BtcContext("ANCHOR0USDT", [ws], [100 * E8], {})
            mk_sig = lambda sym, idx, side: M6Signal(sym, ws + idx * MS_5M, side, 100 * E8, 2_000_000, E8, True, True, 0, True)
            r6 = run_m6_simulation(st, ctx, [mk_sig("ASSET1USDT", 10, 1), mk_sig("ASSET1USDT", 154, 1), mk_sig("ASSET1USDT", 155, 1), mk_sig("ASSET2USDT", 20, -1), mk_sig("ASSET3USDT", 30, -1)], M6Config("M6_TIE", 24, "BOTH", "TP_15_30", 0, 0, 10_000 * E8), ws, we, compute_mtm_and_g5=False)
            self.assertEqual((r6.signals_skipped_risk, len(r6.trades)), (1, 4))
            self.assertEqual([(t.leg1_reason, t.leg2_reason) for t in r6.trades], [("STOP", "STOP"), ("STOP", "STOP"), ("TP1", "BE_STOP"), ("TP1", "BE_STOP")])
            self.assertEqual((r6.trades[2].leg2_px_e8, r6.trades[3].leg2_px_e8), (99_850_000_00, 100_150_000_00))
            c_map = {s: 100 * E8 for s in syms}
            eps = [SimpleNamespace(ts_close_ms=ws + h * MS_1H, is_24h_utc=(h % 24 == 0), long_cands=[SimpleNamespace(symbol="ASSET1USDT", close_1h_e8=100 * E8)], short_cands=[SimpleNamespace(symbol="ASSET2USDT", close_1h_e8=100 * E8)], btc_ret_168h_e8=10 * E8, close_1h_by_sym=c_map) for h in (0, 12, 24, 36)]
            r7 = run_m7_simulation(st, ctx, eps, M7Config("M7_STOP", 72, 12, "CROSS_LS_NEUTRAL", 0, 0, 10_000 * E8), ws, ws + 48 * MS_1H, compute_mtm_and_g5=False)
            self.assertEqual((r7.emergency_stops_count, r7.signals_skipped_risk), (2, 4))
            for sym, exp_px in (("ASSET1USDT", 92 * E8), ("ASSET2USDT", 108 * E8)):
                trs = [t for t in r7.trades if t.symbol == sym]
                self.assertEqual([(t.exit_reason, t.exit_ts_ms, t.entry_ts_ms) for t in trs], [("EMERG_STOP", ws + 2 * MS_15M, ws), ("SPLIT_END", ws + 48 * MS_1H, ws + 36 * MS_1H)])
                self.assertEqual(trs[0].exit_px_e8, exp_px)

    def test_g5_gross_cap_invariant_and_zero_liquidations(self) -> None:
        self.assertEqual(Fraction(30, 100) * (Fraction(25, 100) + Fraction(555, 100_000)), Fraction(7_666_500, E8))
        with tempfile.TemporaryDirectory() as tmp:
            d, ws, init_eq = Path(tmp), Q3_START_MS, BASE_EQUITY_E8
            we = ws + 24 * MS_1H
            _init_store_meta(d, ws, we, list(SYNTH_FIVE))
            for s in SYNTH_FIVE:
                _flat_aux(d, s, ws, 26, write_k5=True)
                write_jsonl_canonical(Path(d, "bybit_funding", f"{s}.jsonl"), [])
            st, ctx = load_sim_datastore(d), BtcContext("ANCHOR0USDT", [ws], [100 * E8], {})
            m6_cfg = M6Config("M6_G5", 24, "BOTH", "TP_15_30", 0, 0, init_eq)
            for side in (1, -1):
                r6 = run_m6_simulation(st, ctx, [M6Signal(s, ws, side, 100 * E8, 3_000_000, E8, True, True, 0, True) for s in SYNTH_FIVE[1:4]], m6_cfg, ws, we, compute_mtm_and_g5=True)
                self.assertEqual((len(r6.trades), r6.signals_skipped_dust + r6.signals_skipped_risk), (2, 1))
                self.assertLessEqual(sum(Fraction(t.qty_e8 * t.entry_px_e8, E8) for t in r6.trades), Fraction(30, 100) * init_eq)
                self.assertLessEqual(div_e8(r6.squeeze_max_instant_loss_e8, init_eq), 7_666_500)
                self.assertEqual((r6.squeeze_liquidations_dir, r6.squeeze_liquidations_gross, r6.max_abs_drift_e8), (0, 0, 0))
                self.assertLessEqual(r6.squeeze_mdd_e8, 12_000_000)
            c_map, m7_cfg = {s: 100 * E8 for s in SYNTH_FIVE}, M7Config("M7_G5", 72, 12, "BTC_REGIME_DIR", 0, 0, init_eq)
            for br, is_l in ((10 * E8, True), (-10 * E8, False)):
                cands = [SimpleNamespace(symbol=s, close_1h_e8=100 * E8) for s in SYNTH_FIVE[1:]]
                ep = SimpleNamespace(ts_close_ms=ws, is_24h_utc=True, long_cands=(cands if is_l else []), short_cands=([] if is_l else cands), btc_ret_168h_e8=br, close_1h_by_sym=c_map)
                r7 = run_m7_simulation(st, ctx, [ep], m7_cfg, ws, we, compute_mtm_and_g5=True)
                self.assertEqual(len(r7.trades), 3)
                gross_entry = sum(Fraction(t.qty_e8 * t.entry_px_e8, E8) for t in r7.trades)
                self.assertLessEqual(gross_entry, Fraction(30, 100) * init_eq)
                self.assertLessEqual(gross_entry * Fraction(25_555, 100_000) / init_eq, Fraction(7_666_500, E8))
                self.assertEqual((r7.squeeze_liquidations_dir, r7.squeeze_liquidations_gross, r7.max_abs_drift_e8), (0, 0, 0))
                self.assertLessEqual(r7.squeeze_mdd_e8, 12_000_000)

    def test_fraction_oracle_holm28_placebo_and_gates_0d(self) -> None:
        p_fracs = {"C_MIN": Fraction(1, 4096), "C_UP": Fraction(3, 8192), "C_MONO": Fraction(3, 8192) + Fraction(1, 1_048_576), "C_TIE1": Fraction(1, 512), "C_TIE2": Fraction(1, 512), "C_SAT": Fraction(1, 16)}
        got_h = holm_bonferroni({k: float(v) for k, v in p_fracs.items()}, k_total=28)
        prev = Fraction(0)
        for i, (_, cid) in enumerate(sorted((float(v), k) for k, v in p_fracs.items())):
            prev = min(Fraction(1), max(prev, (28 - i) * p_fracs[cid]))
            self.assertAlmostEqual(got_h[cid], float(prev), places=15)
        self.assertEqual((Fraction.from_float(got_h["C_MIN"]), got_h["C_MONO"], got_h["C_SAT"]), (28 * p_fracs["C_MIN"], got_h["C_UP"], 1.0))
        for hits, b_iter in ((0, 2000), (7, 19)):
            ps = _placebo_summary([1.0], [E8], hits, hits, 2.0, 2 * E8, b_iter, 42, 0, {})
            self.assertAlmostEqual(ps["p_placebo"], float(Fraction(1 + hits, b_iter + 1)), places=15)
            self.assertAlmostEqual(ps["p_placebo_net_pnl"], float(Fraction(1 + hits, b_iter + 1)), places=15)
        base_ok = {"n_indep_4h": 100, "net_pnl_e8": 10 * E8, "profit_factor": 1.5, "pf_ge_135": True, "net_pnl_ex_top3_e8": 5 * E8, "loso_min_net_pnl_e8": 1 * E8, "loso_worst_symbol": "ASSET1USDT", "mdd_e8": 12_000_000, "oos_bull_q3": {"mdd_e8": 12_000_000, "net_ret_e8": -5_000_000}, "oos_bear_q4": {"mdd_e8": 12_000_000, "net_ret_e8": -5_000_000}, "squeeze_liquidations_dir": 0, "squeeze_liquidations_gross": 0, "squeeze_mdd_dir_e8": 12_000_000, "squeeze_mdd_gross_e8": 12_000_000, "t_nw": 2.5}
        stress_ok, pl_ok = {"net_pnl_e8": 1}, {"p_placebo": 0.049}
        go = _eval_gates_0d(base_ok, stress_ok, 0.0099, pl_ok)
        self.assertEqual((go["verdict"], go["gates_passed"], go["gates_total"]), ("GO_CANDIDATE", 6, 6))
        for args in [
            ({**base_ok, "n_indep_4h": 99}, stress_ok, 0.0099, pl_ok), ({**base_ok, "pf_ge_135": False}, stress_ok, 0.0099, pl_ok),
            (base_ok, {"net_pnl_e8": 0}, 0.0099, pl_ok), ({**base_ok, "loso_min_net_pnl_e8": 0}, stress_ok, 0.0099, pl_ok),
            ({**base_ok, "oos_bear_q4": {"mdd_e8": 12_000_001, "net_ret_e8": 0}}, stress_ok, 0.0099, pl_ok),
            ({**base_ok, "oos_bear_q4": {"mdd_e8": 1_000_000, "net_ret_e8": -5_000_001}}, stress_ok, 0.0099, pl_ok),
            ({**base_ok, "squeeze_liquidations_gross": 1}, stress_ok, 0.0099, pl_ok), ({**base_ok, "squeeze_mdd_gross_e8": 12_000_001}, stress_ok, 0.0099, pl_ok),
            (base_ok, stress_ok, 0.01, pl_ok), (base_ok, stress_ok, 0.0099, {"p_placebo": 0.05}),
        ]:
            rk = _eval_gates_0d(*args)
            self.assertEqual((rk["verdict"], rk["gates_passed"]), ("FALSADO_KILL", 5))

    def test_ast_zero_float_no_hardcoded_tickers_and_line_limits(self) -> None:
        for fname in E8_MODULES:
            assert_zero_float_ast(Path(RESEARCH_DIR, fname))
        real_tickers = {"BTC" + "USDT", "ETH" + "USDT", "SOL" + "USDT", "XRP" + "USDT", "DOGE" + "USDT"}
        if Path(ROOT, "data_local", "census", "download_manifest.json").exists():
            real_tickers |= set(load_sim_datastore(Path(ROOT, "data_local")).symbols)
        for path in [Path(RESEARCH_DIR, f) for f in PHASE0D_MODULES] + [Path(__file__).resolve()]:
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM in {path}")
            self.assertNotIn(b"\r", raw, f"CR in {path}")
            text = raw.decode("utf-8")
            self.assertLessEqual(len(text.splitlines()), 350, f"Lines > 350 in {path}")
            if path.parent == RESEARCH_DIR:
                consts = {n.value for n in ast.walk(ast.parse(text, filename=str(path))) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                self.assertEqual(consts & real_tickers, set(), f"Hardcoded ticker in {path}")
                self.assertEqual(set(re.findall(r"[A-Za-z0-9]+USDT", text)) & real_tickers, set(), f"Regex ticker in {path}")

    def test_determinism_2x_sha256_m6_and_m7(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp, "data")
            _build_synthetic_fixture(data_dir)
            j1, c1, j2, c2 = Path(tmp, "r1.json"), Path(tmp, "s1.csv"), Path(tmp, "r2.json"), Path(tmp, "s2.csv")
            rep1 = run_ablation(data_dir, j1, c1, placebo_iters=6, seed=20261222, quiet=True)
            rep2 = run_ablation(data_dir, j2, c2, placebo_iters=6, seed=20261222, quiet=True)
            self.assertEqual((rep1["global_max_abs_drift_e8"], rep2["global_max_abs_drift_e8"], rep1["summary_rows_count"]), (0, 0, 96))
            self.assertEqual(rep1, rep2)
            self.assertEqual((sha256_file(j1), sha256_file(c1)), (sha256_file(j2), sha256_file(c2)))
            for trk in ("M6", "M7"):
                td = rep1["tracks"][trk]
                self.assertGreater(td["grid_results"][td["selected_config_id"]]["OOS"]["BASE"]["n_trades"], 0)


if __name__ == "__main__":
    unittest.main()
