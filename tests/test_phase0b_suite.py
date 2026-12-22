#!/usr/bin/env python3
"""Adversarial Phase 0B verification suite with Fraction oracles for VORTEX-ALFA-6-UV."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math, sys, tempfile, unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RESEARCH_DIR = Path(ROOT, "scripts", "research")
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import phase0b_ablation  # noqa: E402
from v6uv_common import E8, sha256_file, utc_ms_to_iso, write_json_canonical, write_jsonl_canonical  # noqa: E402
from v6uv_signals import SignalCandidate, scan_all_signals  # noqa: E402
from v6uv_sim_data import MS_15M, MS_1H, MS_4H, MS_5M, Q3_START_MS, assert_zero_float_ast, build_btc_context, load_sim_datastore  # noqa: E402
from v6uv_sim_engine import SimConfig, build_tp_ladder, run_portfolio_simulation  # noqa: E402
from v6uv_stats import count_indep_4h, holm_bonferroni, newey_west_t_stat, run_placebo_test  # noqa: E402


def _f_e8(val: Fraction) -> int:
    return int(round(val * E8))


def _inst(sym: str) -> dict[str, Any]:
    return {
        "symbol": sym, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "",
        "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": "5"},
    }


def _write_meta(root: Path, ws: int, we: int, syms: tuple[str, ...], l5: list[dict[str, Any]] | None = None) -> None:
    write_json_canonical(Path(root, "census", "download_manifest.json"), {
        "window_start_ms": ws, "window_end_ms": we, "window_start_utc": utc_ms_to_iso(ws), "window_end_utc": utc_ms_to_iso(we),
        "regime_anchors": [syms[0]], "selected_symbols": [{"symbol": s} for s in syms],
    })
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": [_inst(s) for s in syms]})
    if l5 is not None:
        write_json_canonical(Path(root, "census", "l5_census_report.json"), {"symbols": l5})


def _write_sym(root: Path, sym: str, k15: list[dict[str, Any]], m15: list[dict[str, Any]], i15: list[dict[str, Any]], b1h: list[dict[str, Any]], fund: list[dict[str, Any]], k5: list[dict[str, Any]] | None = None) -> None:
    for sub, rows in (("bybit_kline_15m", k15), ("bybit_mark_15m", m15), ("bybit_index_15m", i15), ("binance_1h", b1h), ("bybit_funding", fund)):
        write_jsonl_canonical(Path(root, sub, f"{sym}.jsonl"), rows)
    if k5 is not None:
        write_jsonl_canonical(Path(root, "bybit_kline_5m", f"{sym}.jsonl"), k5)


def _mk_signal_fixture(root: Path, *, funding_rate_e8: int = -50_000, funding_iv: int = 8, mutate_future: bool = False, b1h_boundary: bool = False) -> tuple[Any, Any, int]:
    base_ts, t_sig = 1_766_354_400_000, 126
    ws, we, t_cut = base_ts + 100 * MS_15M, base_ts + 140 * MS_15M, base_ts + (t_sig + 1) * MS_15M
    _write_meta(root, ws, we, ("ANCHOR0USDT", "ASSET1USDT"))
    ov = {
        120: (104 * E8, 106 * E8, 100 * E8, 105 * E8), 121: (105 * E8, 120 * E8, 105 * E8, 118 * E8),
        122: (126 * E8, 130 * E8, 126 * E8, 129 * E8), 123: (129 * E8, 1298 * E8 // 10, 129 * E8, 1295 * E8 // 10),
        124: (1295 * E8 // 10, 1295 * E8 // 10, 128 * E8, 1285 * E8 // 10), 125: (1285 * E8 // 10, 1285 * E8 // 10, 127 * E8, 128 * E8),
        126: (128 * E8, 128 * E8, 125 * E8, 125 * E8),
    }
    if b1h_boundary:
        ov[127] = (125 * E8, 125 * E8, 1249 * E8 // 10, 1249 * E8 // 10)
    anc15, ast15, m15, i15, b1h = [], [], [], [], []
    for i in range(160):
        ts, fut = base_ts + i * MS_15M, mutate_future and i > t_sig
        ac = 120 * E8 if fut else 100 * E8
        anc15.append({"ts_ms": ts, "open_e8": ac, "high_e8": ac, "low_e8": ac, "close_e8": ac, "volume_e8": 3000 * E8, "turnover_e8": 300_000 * E8})
        o, h_, l_, c = (500 * E8,) * 4 if fut else ov.get(i, (105 * E8, 106 * E8, 104 * E8, 105 * E8))
        ast15.append({"ts_ms": ts, "open_e8": o, "high_e8": h_, "low_e8": l_, "close_e8": c, "volume_e8": (1 if fut else 3000 * E8), "turnover_e8": (1 if fut else 300_000 * E8)})
        mc, ic = (50 * E8, 200 * E8) if fut else (c, c)
        m15.append({"ts_ms": ts, "open_e8": mc, "high_e8": mc, "low_e8": mc, "close_e8": mc})
        i15.append({"ts_ms": ts, "open_e8": ic, "high_e8": ic, "low_e8": ic, "close_e8": ic})
    for k in range(40):
        hts = base_ts + k * MS_1H
        if b1h_boundary:
            qv, tbs, tbq = 3_000_000 * E8, (40_000_000 if k == 31 else 60_000_000), (1_200_000 if k == 31 else 1_500_000 + k * 10_000) * E8
        else:
            uf = mutate_future and (hts + MS_1H > t_cut)
            qv, tbs = (0 if uf else 3_000_000 * E8), (99_000_000 if uf else (45_000_000 if k == 30 else 55_000_000))
            tbq = (999_000_000 if uf else (1_350_000 if k == 30 else 1_650_000)) * E8
        b1h.append({"ts_ms": hts, "close_e8": 100 * E8, "quote_volume_e8": qv, "taker_buy_quote_volume_e8": tbq, "taker_buy_share_e8": tbs})
    f_rows = [{"ts_ms": base_ts, "funding_rate_e8": -50_000, "inferred_interval_hours": 8}, {"ts_ms": t_cut, "funding_rate_e8": funding_rate_e8, "inferred_interval_hours": funding_iv}]
    if mutate_future:
        f_rows.append({"ts_ms": t_cut + 1, "funding_rate_e8": -500_000, "inferred_interval_hours": 1})
    _write_sym(root, "ANCHOR0USDT", anc15, m15, i15, b1h, f_rows)
    _write_sym(root, "ASSET1USDT", ast15, m15, i15, b1h, f_rows)
    st = load_sim_datastore(root)
    return st, build_btc_context(st), t_cut


def _mk_engine_fixture(root: Path, syms: tuple[str, ...], n5: int, ov5: dict[str, dict[int, tuple[int, int, int, int]]], ovm: dict[str, dict[int, tuple[int, int, int, int]]] | None = None, fmap: dict[str, list[dict[str, Any]]] | None = None) -> tuple[Any, Any, int, int]:
    ws, we = Q3_START_MS, Q3_START_MS + n5 * MS_5M
    _write_meta(root, ws, we, syms)
    for sym in syms:
        s5, sm = ov5.get(sym, {}), (ovm or {}).get(sym, {})
        k5 = [{"ts_ms": ws + i * MS_5M, **dict(zip(("open_e8", "high_e8", "low_e8", "close_e8"), s5.get(i, (100 * E8,) * 4)))} for i in range(n5)]
        m15 = [{"ts_ms": ws + i * MS_15M, **dict(zip(("open_e8", "high_e8", "low_e8", "close_e8"), sm.get(i, (100 * E8,) * 4)))} for i in range(n5 // 3 + 2)]
        k15 = [{**r, "volume_e8": E8, "turnover_e8": 100 * E8} for r in m15]
        b1h = [{"ts_ms": ws, "close_e8": 100 * E8, "quote_volume_e8": E8, "taker_buy_quote_volume_e8": 50_000_000, "taker_buy_share_e8": 50_000_000}]
        _write_sym(root, sym, k15, m15, m15, b1h, (fmap or {}).get(sym, []), k5=k5)
    st = load_sim_datastore(root)
    return st, build_btc_context(st), ws, we


@dataclass(slots=True)
class _Sig:
    symbol: str; bar_ts_ms: int; t_close_ms: int; p_limit_e8: int; p_stop_e8: int; delta_stop_e8: int


class TestPhase0BSuite(unittest.TestCase):
    """8 adversarial tests for Phase 0B causality, E8 execution, stats, hygiene, and determinism."""

    def test_01_anti_lookahead_causality(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st0, ctx0, t_cut = _mk_signal_fixture(Path(tmp, "base"), mutate_future=False)
            st1, ctx1, t_cut1 = _mk_signal_fixture(Path(tmp, "mut"), mutate_future=True)
            self.assertEqual(t_cut, t_cut1)
            b1h_ts31 = st0.get_binance_1h("ASSET1USDT").ts_ms[31]
            self.assertTrue(b1h_ts31 < t_cut < b1h_ts31 + MS_1H)
            r0, r1 = scan_all_signals(st0, ctx0), scan_all_signals(st1, ctx1)
            s0, s1 = [c for c in r0.strategy_signals if c.t_close_ms <= t_cut], [c for c in r1.strategy_signals if c.t_close_ms <= t_cut]
            p0, p1 = [c for c in r0.placebo_pool_oos if c.t_close_ms <= t_cut], [c for c in r1.placebo_pool_oos if c.t_close_ms <= t_cut]
            self.assertEqual((len(s0), s0), (1, s1))
            self.assertGreater(len(p0), 0)
            self.assertEqual(p0, p1)
            st_b, ctx_b, t_cut_b = _mk_signal_fixture(Path(tmp, "b1h"), b1h_boundary=True)
            rb = scan_all_signals(st_b, ctx_b)
            self.assertEqual([c.bar_idx_15m for c in rb.strategy_signals], [127])
            self.assertEqual(rb.strategy_signals[0].t_close_ms, b1h_ts31 + MS_1H)
            self.assertGreater(b1h_ts31 + MS_1H, t_cut_b)

    def test_02_pessimistic_intrabar_stop_before_tp_fraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            syms = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT")
            ov5 = {
                "ASSET1USDT": {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8), 4: (100 * E8, 105 * E8, 80 * E8, 85 * E8)},
                "ASSET2USDT": {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8), 6: (100 * E8, 102 * E8, 90 * E8, 92 * E8)},
            }
            ovm = {"ASSET2USDT": {1: (100 * E8, 200 * E8, 100 * E8, 100 * E8), 2: (100 * E8, 105 * E8, 95 * E8, 100 * E8)}}
            st, ctx, ws, we = _mk_engine_fixture(Path(tmp), syms, 15, ov5, ovm)
            cfg = SimConfig("t2", 20, "BE_TRAS_TP1", False, 25, 2000 * E8)
            r1 = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], cfg, ws, we)
            tr1 = r1.trades[0]
            self.assertEqual((len(r1.trades), tr1.exit_reason, tr1.tps_hit), (1, "STOP", 0))
            w_f, p_ent_f, p_stp_f = Fraction(2000), Fraction(100), Fraction(105)
            n_tgt = min(Fraction(20, 100) * w_f, Fraction(45, 100) * w_f, (w_f / 100) / (Fraction(5, 100) + Fraction(305, 100_000)))
            qty_f = Fraction(int((n_tgt / p_ent_f) * 100), 100)
            p_exit_f = p_stp_f * (1 + Fraction(25, 10_000))
            ent_fee = _f_e8((qty_f * p_ent_f) * Fraction(2, 10_000))
            ext_fee = _f_e8((qty_f * p_exit_f) * Fraction(55, 100_000))
            gross_e8, fees_e8 = _f_e8(qty_f * (p_ent_f - p_exit_f)), ent_fee + ext_fee
            net_e8 = gross_e8 - fees_e8
            self.assertEqual((tr1.qty_entry_e8, tr1.gross_pnl_e8, tr1.fees_e8, tr1.net_pnl_e8), (_f_e8(qty_f), gross_e8, fees_e8, net_e8))
            self.assertEqual((r1.max_abs_drift_e8, r1.final_equity_e8), (0, cfg.initial_equity_e8 + net_e8))
            r2 = run_portfolio_simulation(st, ctx, [_Sig("ASSET2USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], cfg, ws, we)
            tr2 = r2.trades[0]
            self.assertEqual((len(r2.trades), tr2.exit_reason, tr2.tps_hit, tr2.exit_ts_ms, tr2.net_pnl_e8, r2.max_abs_drift_e8), (1, "STOP", 0, ws + 7 * MS_5M, net_e8, 0))

    def test_03_funding_exact_and_dynamic_veto(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            syms = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT")
            ov5 = {s: {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8)} for s in syms[1:]}
            ovm = {"ASSET1USDT": {1: (100 * E8, 102 * E8, 100 * E8, 10_123_000_000)}, "ASSET2USDT": {2: (100 * E8, 100 * E8, 98 * E8, 9_876_000_000)}}
            fmap = {
                "ASSET1USDT": [{"ts_ms": Q3_START_MS + 6 * MS_5M, "funding_rate_e8": 123_456, "inferred_interval_hours": 8}],
                "ASSET2USDT": [{"ts_ms": Q3_START_MS + 9 * MS_5M, "funding_rate_e8": -87_654, "inferred_interval_hours": 8}],
            }
            st, ctx, ws, we = _mk_engine_fixture(Path(tmp, "eng"), syms, 12, ov5, ovm, fmap)
            cfg = SimConfig("t3", 20, "STOP_FIJO", False, 25, 2000 * E8)
            r_pos = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], cfg, ws, we)
            r_neg = run_portfolio_simulation(st, ctx, [_Sig("ASSET2USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], cfg, ws, we)
            exp_pos = _f_e8(Fraction(377, 100) * Fraction(10_123, 100) * Fraction(123_456, E8))
            exp_neg = _f_e8(Fraction(377, 100) * Fraction(9_876, 100) * Fraction(-87_654, E8))
            self.assertTrue(exp_pos > 0 > exp_neg)
            self.assertEqual((r_pos.trades[0].funding_pnl_e8, r_pos.max_abs_drift_e8), (exp_pos, 0))
            self.assertEqual((r_neg.trades[0].funding_pnl_e8, r_neg.max_abs_drift_e8), (exp_neg, 0))
            for tag, rate_e8, iv_h, want in (("1h_10bp", -100_000, 1, 0), ("1h_pass", -99_999, 1, 1), ("8h_10bp", -100_000, 8, 1), ("8h_15bp", -150_000, 8, 0), ("8h_pass", -149_999, 8, 1)):
                s_v, c_v, _ = _mk_signal_fixture(Path(tmp, tag), funding_rate_e8=rate_e8, funding_iv=iv_h)
                self.assertEqual(len(scan_all_signals(s_v, c_v).strategy_signals), want, tag)

    def test_04_r5_antidust_and_max3_shorts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            syms = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT", "ASSET4USDT")
            ov5 = {s: {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8), 4: (100 * E8, 100 * E8, 80 * E8, 80 * E8)} for s in syms[1:]}
            st, ctx, ws, we = _mk_engine_fixture(Path(tmp, "r5"), syms, 12, ov5)
            spec = st.specs["ASSET1USDT"]
            self.assertEqual(build_tp_ladder(377_000_000, 100 * E8, 105 * E8, spec), (3, [(150_000_000, 95 * E8), (131_000_000, 90 * E8), (96_000_000, 825 * E8 // 10)]))
            self.assertEqual(build_tp_ladder(37_000_000, 100 * E8, 105 * E8, spec), (2, [(18_000_000, 95 * E8), (19_000_000, 90 * E8)]))
            self.assertEqual(build_tp_ladder(19_000_000, 100 * E8, 110 * E8, spec), (1, [(19_000_000, 85 * E8)]))
            r_2k = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], SimConfig("c2k", 20, "STOP_FIJO", False, 25, 2000 * E8), ws, we)
            r_2t = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000)], SimConfig("c2t", 20, "STOP_FIJO", False, 25, 200 * E8), ws, we)
            r_1t = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 110 * E8, 10_000_000)], SimConfig("c1t", 20, "STOP_FIJO", False, 25, 200 * E8), ws, we)
            r_du = run_portfolio_simulation(st, ctx, [_Sig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 116 * E8, 16_000_000)], SimConfig("cdu", 20, "STOP_FIJO", False, 25, 200 * E8), ws, we)
            self.assertEqual((r_2k.trades[0].tp_tiers, r_2k.trades[0].tps_hit, r_2k.trades[0].exit_reason), (3, 3, "TP_ALL"))
            self.assertEqual((r_2t.trades[0].tp_tiers, r_2t.trades[0].tps_hit), (2, 2))
            self.assertEqual((r_1t.trades[0].tp_tiers, r_1t.trades[0].tps_hit, r_1t.trades[0].gross_pnl_e8), (1, 1, _f_e8(Fraction(19, 100) * Fraction(15))))
            self.assertEqual((len(r_du.trades), r_du.signals_skipped_dust, r_du.max_abs_drift_e8), (0, 1, 0))
            st3, ctx3, ws3, we3 = _mk_engine_fixture(Path(tmp, "m3"), syms, 12, {s: {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8)} for s in syms[1:]})
            r_m3 = run_portfolio_simulation(st3, ctx3, [_Sig(s, ws3, ws3 + 3 * MS_5M, 100 * E8, 110 * E8, 10_000_000) for s in syms[1:]], SimConfig("m3", 20, "STOP_FIJO", False, 25, 2000 * E8), ws3, we3)
            self.assertEqual((len(r_m3.trades), r_m3.signals_skipped_risk, r_m3.max_abs_drift_e8), (3, 1, 0))
            self.assertNotIn("ASSET4USDT", {t.symbol for t in r_m3.trades})
            self.assertLess(sum(t.notional_entry_e8 for t in r_m3.trades), 700 * E8)

    def test_05_g5_squeeze_invariant_fraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            syms = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT")
            st, ctx, ws, we = _mk_engine_fixture(Path(tmp), syms, 6, {s: {3: (100 * E8, 101 * E8, 100 * E8, 100 * E8)} for s in syms[1:]})
            cfg = SimConfig("g5", 20, "STOP_FIJO", False, 25, 2000 * E8)
            res = run_portfolio_simulation(st, ctx, [_Sig(s, ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000) for s in syms[1:]], cfg, ws, we)
            tot_not = sum(t.notional_entry_e8 for t in res.trades)
            self.assertEqual(len(res.trades), 3)
            self.assertTrue(44 * cfg.initial_equity_e8 // 100 < tot_not <= 45 * cfg.initial_equity_e8 // 100)
            w0_f, p_ent_f = Fraction(2000), Fraction(100)
            qtys_f = [Fraction(t.qty_entry_e8, E8) for t in res.trades]
            ent_fees = sum(_f_e8(q * p_ent_f * Fraction(2, 10_000)) for q in qtys_f)
            real_f = w0_f - Fraction(ent_fees, E8)
            p_sh_f = p_ent_f * Fraction(125, 100)
            p_fl_f = p_sh_f * Fraction(10_050, 10_000)
            self.assertLess(p_sh_f, p_ent_f * Fraction(166_167, 100_000))
            sh_unrl_e8 = sum(_f_e8(q * (p_ent_f - p_fl_f)) - _f_e8((q * p_fl_f) * Fraction(55, 100_000)) for q in qtys_f)
            sh_eq_f = real_f + Fraction(sh_unrl_e8, E8)
            oracle_mdd = _f_e8((w0_f - sh_eq_f) / w0_f)
            oracle_inst = _f_e8((real_f - sh_eq_f) / real_f)
            self.assertEqual((res.squeeze_liquidations, res.normal_liquidations, res.max_abs_drift_e8), (0, 0, 0))
            self.assertLessEqual(res.squeeze_mdd_e8, 12_000_000)
            self.assertEqual((res.squeeze_mdd_e8, res.squeeze_max_instant_loss_e8), (oracle_mdd, oracle_inst))

    def test_06_stats_oracles_nw_holm_placebo(self) -> None:
        self.assertEqual((count_indep_4h([]), count_indep_4h([42])), ((0, 0), (1, 1)))
        self.assertEqual(count_indep_4h([2 * MS_4H, 0, MS_4H // 2, 3 * MS_4H // 4, MS_4H, 3 * MS_4H // 2]), (3, 1))
        self.assertEqual(count_indep_4h([0, MS_4H - 1, MS_4H]), (2, 1))
        for n_len in (10, 30, 100):
            rf = [Fraction(20 + (12 if (i // 3) % 2 == 0 else -7) + (i % 5), 1000) for i in range(n_len)]
            nw = newey_west_t_stat([float(x) for x in rf])
            lag = min(n_len - 1, max(0, math.floor(4.0 * ((n_len / 100.0) ** (2.0 / 9.0)))))
            mu_f = sum(rf) / n_len
            ef = [r - mu_f for r in rf]
            om_f = sum(x * x for x in ef) / n_len + sum(2 * Fraction(lag + 1 - k, lag + 1) * (sum(ef[t] * ef[t - k] for t in range(k, n_len)) / n_len) for k in range(1, lag + 1))
            se_e = math.sqrt(float(om_f) / n_len)
            t_e = float(mu_f) / se_e
            self.assertEqual(nw["lag"], lag)
            self.assertAlmostEqual(nw["se"], se_e, places=13)
            self.assertAlmostEqual(nw["t_nw"], t_e, places=11)
            self.assertAlmostEqual(nw["p_two_tailed"], math.erfc(abs(t_e) / math.sqrt(2.0)), places=12)
        raw_p_f = {
            "C01": Fraction(5, 10_000), "C02": Fraction(10, 10_000), "C03": Fraction(105, 100_000), "C04": Fraction(12, 10_000),
            "C05": Fraction(20, 10_000), "C06": Fraction(50, 10_000), "C07": Fraction(1, 100), "C08": Fraction(5, 100),
            "C09": Fraction(1, 10), "C10": Fraction(25, 100), "C11": Fraction(5, 10), "C12": Fraction(9, 10),
        }
        hb = holm_bonferroni({k: float(v) for k, v in raw_p_f.items()}, k_total=12)
        prev_f = Fraction(0)
        ordered = sorted((v, k) for k, v in raw_p_f.items())
        for idx, (pv, cid) in enumerate(ordered):
            prev_f = min(Fraction(1), max(prev_f, (12 - idx) * pv))
            self.assertAlmostEqual(hb[cid], float(prev_f), places=14)
        self.assertEqual((hb["C02"], hb["C03"], hb["C04"], hb["C11"], hb["C12"]), (0.011, 0.011, 0.011, 1.0, 1.0))
        with tempfile.TemporaryDirectory() as tmp:
            ov5 = {"ASSET1USDT": {i: (100 * E8, 102 * E8 if i % 4 == 0 else 100 * E8, 92 * E8 if i % 4 == 1 else 100 * E8, 95 * E8 if i % 4 == 1 else 100 * E8) for i in range(40)}}
            st, ctx, ws, we = _mk_engine_fixture(Path(tmp), ("ANCHOR0USDT", "ASSET1USDT"), 40, ov5)
            pool = [SignalCandidate("ASSET1USDT", i, ws + i * 4 * MS_5M, ws + i * 4 * MS_5M, 100 * E8, 80 * E8, 103 * E8, 25 * E8, 100 * E8, 105 * E8, 5_000_000, i % 3 == 0, "OOS", True) for i in range(9)]
            cfg = SimConfig("pl", 20, "STOP_FIJO", True, 25, 2000 * E8)
            pl1 = run_placebo_test(st, ctx, pool, cfg, 4, 1.5, 10 * E8, ws, we, n_iter=19, seed=20261221)
            pl2 = run_placebo_test(st, ctx, pool, cfg, 4, 1.5, 10 * E8, ws, we, n_iter=19, seed=20261221)
            self.assertEqual((pl1, pl1["pool_size"], pl1["max_abs_drift_e8"]), (pl2, 6, 0))
            self.assertAlmostEqual(pl1["p_placebo"], float(Fraction(1 + pl1["hits_t_nw"], 20)), places=15)
            self.assertAlmostEqual(pl1["p_placebo_net_pnl"], float(Fraction(1 + pl1["hits_net_pnl"], 20)), places=15)

    def test_07_ast_zero_float_no_tickers_and_hygiene(self) -> None:
        for name in ("v6uv_sim_data.py", "v6uv_signals.py", "v6uv_sim_engine.py"):
            assert_zero_float_ast(Path(RESEARCH_DIR, name))
        with tempfile.TemporaryDirectory() as tmp:
            for idx, (code, exc) in enumerate((("x = 1.5\n", AssertionError), ("x = float(1)\n", AssertionError), ("x = 1 / 2\n", (AssertionError, AttributeError)))):
                bp = Path(tmp, f"bad_{idx}.py"); bp.write_text(code, encoding="utf-8")
                with self.assertRaises(exc):
                    assert_zero_float_ast(bp)
        research_5 = [Path(RESEARCH_DIR, n) for n in ("v6uv_sim_data.py", "v6uv_signals.py", "v6uv_sim_engine.py", "v6uv_stats.py", "phase0b_ablation.py")]
        forbidden = tuple(b + "USDT" for b in ("BTC", "ETH", "SOL", "PEPE", "XAU", "XAG", "NVDA", "AAPL", "DOGE", "XRP"))
        for fp in research_5:
            src_u = fp.read_text(encoding="utf-8").upper()
            for tok in forbidden:
                self.assertNotIn(tok, src_u, f"Hardcoded ticker {tok} in {fp.name}")
        for fp in research_5 + [Path(__file__).resolve()]:
            raw = fp.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM in {fp.name}")
            self.assertNotIn(b"\r", raw, f"CR in {fp.name}")
            self.assertLessEqual(len(raw.decode("utf-8").splitlines()), 350, f"{fp.name} > 350 lines")
        for d in (ROOT, Path(ROOT, "scripts"), RESEARCH_DIR, Path(ROOT, "tests")):
            self.assertFalse(Path(d, "__pycache__").exists(), f"__pycache__ in {d}")
        for d in (RESEARCH_DIR, Path(ROOT, "tests")):
            self.assertEqual(list(d.glob("*.pyc")) + list(d.glob("*.pyo")), [])

    def test_08_ablation_2x_sha256_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d, ws, n15, syms = Path(tmp, "data"), 1_767_225_600_000, 512, ("ANCHOR0USDT", "ASSET1USDT")
            l5 = [{"symbol": s, "med_spread_bps_e8": 5 * E8, "med_min_l5_byb_e8": 50_000 * E8, "med_slippage_bps_e8": {sd: {t: 10 * E8 for t in ("100", "200", "500", "1000", "2000")} for sd in ("buy_to_cover", "sell")}} for s in syms]
            _write_meta(d, ws, ws + n15 * MS_15M, syms, l5=l5)
            def _px(i: int) -> tuple[int, int, int, int]:
                for p in (120, 376):
                    if i == p: return (100 * E8, 106 * E8, 100 * E8, 105 * E8)
                    if i == p + 1: return (105 * E8, 125 * E8, 105 * E8, 124 * E8)
                    if i == p + 2: return (140 * E8, 145 * E8, 140 * E8, 144 * E8)
                    if p + 3 <= i <= p + 5: k = i - p - 2; return ((145 - k) * E8, (145 - k) * E8, (143 - k) * E8, (144 - k) * E8)
                    if i == p + 6: return (141 * E8, 141 * E8, 1395 * E8 // 10, 1395 * E8 // 10)
                    if i == p + 7: return (1395 * E8 // 10, 142 * E8, 100 * E8, 100 * E8)
                return (100 * E8, 101 * E8, 100 * E8, 100 * E8)
            for sym in syms:
                k15, m15, k5, b1h, fund = [], [], [], [], []
                for idx in range(n15):
                    ts = ws + idx * MS_15M
                    o, h_, l_, c = (100 * E8, 101 * E8, 100 * E8, 100 * E8) if sym == syms[0] else _px(idx)
                    k15.append({"ts_ms": ts, "open_e8": o, "high_e8": h_, "low_e8": l_, "close_e8": c, "volume_e8": 3000 * E8, "turnover_e8": 300_000 * E8})
                    m15.append({"ts_ms": ts, "open_e8": o, "high_e8": h_, "low_e8": l_, "close_e8": c})
                    for sub in range(3):
                        bar = (1395 * E8 // 10, 141 * E8, 1395 * E8 // 10, 1395 * E8 // 10) if (sym == syms[1] and idx in (127, 383) and sub == 0) else ((100 * E8, 100 * E8, 90 * E8, 95 * E8) if (sym == syms[1] and idx in (127, 383)) else (o, h_, l_, c))
                        k5.append({"ts_ms": ts + sub * MS_5M, **dict(zip(("open_e8", "high_e8", "low_e8", "close_e8"), bar))})
                    if idx % 4 == 0:
                        b1h.append({"ts_ms": ws + (idx // 4) * MS_1H, "close_e8": c, "quote_volume_e8": 3_000_000 * E8, "taker_buy_quote_volume_e8": 1_260_000 * E8, "taker_buy_share_e8": 42_000_000})
                    if idx % 32 == 0:
                        fund.append({"ts_ms": ts, "funding_rate_e8": 10_000, "inferred_interval_hours": 8})
                _write_sym(d, sym, k15, m15, m15, b1h, fund, k5=k5)
            j1, c1, j2, c2 = Path(tmp, "r1.json"), Path(tmp, "r1.csv"), Path(tmp, "r2.json"), Path(tmp, "r2.csv")
            r1 = phase0b_ablation.run_ablation(d, out_json=j1, out_csv=c1, placebo_iters=12, placebo_seed=20261221, show_progress=False)
            r2 = phase0b_ablation.run_ablation(d, out_json=j2, out_csv=c2, placebo_iters=12, placebo_seed=20261221, show_progress=False)
            self.assertEqual((sha256_file(j1), sha256_file(c1)), (sha256_file(j2), sha256_file(c2)))
            self.assertEqual((r1["global_max_abs_drift_e8"], r2["global_max_abs_drift_e8"]), (0, 0))
            self.assertEqual((len(r1["k12_grid"]), r1["summary_rows_count"], len(c1.read_text(encoding="utf-8").splitlines())), (12, 72, 73))
            self.assertTrue(r1["scan_summary"]["total_signals"] >= 2 and r1["scan_summary"]["placebo_pool_oos_count"] >= 1)
            self.assertTrue(b"\r" not in j1.read_bytes() and b"\r" not in c1.read_bytes())


if __name__ == "__main__":
    unittest.main()
