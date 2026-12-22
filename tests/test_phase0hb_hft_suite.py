#!/usr/bin/env python3
"""Adversarial Phase 0H-B verification suite for VORTEX-ALFA-6-UV (K_HFT=8)."""

from __future__ import annotations

import ast, json, math, re, subprocess, sys, tempfile, unittest
from fractions import Fraction
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESEARCH_DIR = REPO_ROOT.joinpath("scripts", "research")
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

from hft_alpha_shields import DELTA_ARM_MS, ENTRY_PROFILES, ENTRY_QUEUE_ABORT_RATIOS, HURST_ABORT_R_E8, HURST_ARM_MAX_R_E8, HURST_NOREPEG_R_E8, JUMP_VETO_E8, LAMBDA_CRIT_E8, TTL_MS, AlphaShieldEngine, can_repeg, compute_hurst_ratio_e8, compute_rv_bv_jump_e8, evaluate_early_abort  # noqa: E402
from hft_exit_portfolio import KINEMATIC_NODES_SEC, WALD_A_HOLD_E8, WALD_B_UNWIND_E8, PortfolioEngine, clamp_passive_exit_px, compute_mfe_ratchet_kappa_e8, compute_zero_loss_bound, is_ny_session  # noqa: E402
from hft_fifo_book import BookSnapshot, FifoQueueManager, L2Book  # noqa: E402
from hft_forensic_analyzer import analyze_vault, compute_profit_factor, evaluate_h1_h6, holm_bonferroni, newey_west_t_stat, phipson_smyth_p  # noqa: E402
from hft_forensic_vault import EVENT_TYPES, ForensicVault, ShieldVeto  # noqa: E402
from v6uv_common import E8, audit_repo_hygiene, bps_e8, div_e8, div_round_half_even, parse_e8, sha256_file  # noqa: E402

ZERO_FLOAT_MODS = ("hft_fifo_book.py", "hft_alpha_shields.py", "hft_exit_portfolio.py", "hft_forensic_vault.py")
PHASE0HB_MODS = (*ZERO_FLOAT_MODS, "hft_forensic_analyzer.py", "phase0hb_replay_runner.py")
TICKER_RE, SYNTHETIC_RE = re.compile(r"^[A-Z0-9]{2,}(USDT|USDC|USD|PERP)$"), re.compile(r"^(ANCHOR\d+|UV\d+)USDT$")


def _mk_snap(bid_e8: int, ask_e8: int, tick_e8: int, *, x_ofi: int = 0, x_geom: int = 0, depth: int = 2_000 * E8) -> BookSnapshot:
    mid = div_round_half_even(bid_e8 + ask_e8, 2)
    return BookSnapshot(True, False, bid_e8, ask_e8, mid, mid, bps_e8(ask_e8 - bid_e8, mid), div_e8(ask_e8 - bid_e8, tick_e8), 100_000_000, 100_000_000, depth, depth, depth, x_ofi, x_ofi, x_ofi, x_ofi, x_geom)


class TestFifoQueueStrictness(unittest.TestCase):
    """Family 1: RTT latency, POSTONLY_CROSS_REJECT, <=25% cancel credit, zero OB-touch fill, micro-price."""

    def test_rtt_activation_and_postonly_cross_reject_both_sides(self) -> None:
        t0, tk = 1_766_400_000_000, parse_e8("0.01")
        bk = L2Book("UV1USDT", tk)
        bk.apply_ob50({"t": "s", "b": [[parse_e8("100.00"), 10 * E8]], "a": [[parse_e8("100.02"), 10 * E8]]}, t0)
        qm = FifoQueueManager(rtt_ms=25)
        b_ok = qm.submit_order("B_OK", "UV1USDT", 1, parse_e8("100.00"), 2 * E8, t0)
        for dt in (0, 1, 24):
            self.assertEqual(qm.on_trade(t0 + dt, "UV1USDT", parse_e8("99.99"), 20 * E8, -1, bk), [])
            self.assertEqual((b_ok.state, b_ok.filled_qty_e8), ("PENDING_SUBMIT", 0))
        qm.advance_time(t0 + 25, bk)
        self.assertEqual((b_ok.state, b_ok.queue_ahead_qty_e8), ("RESTING", 10 * E8))
        b_cr, a_cr = qm.submit_order("B_CR", "UV1USDT", 1, parse_e8("100.02"), E8, t0 + 30), qm.submit_order("A_CR", "UV1USDT", -1, parse_e8("100.00"), E8, t0 + 30)
        b_sh = qm.submit_order("B_SH", "UV1USDT", 1, parse_e8("100.01"), E8, t0 + 30)
        self.assertEqual(qm.on_trade(t0 + 54, "UV1USDT", parse_e8("100.02"), 5 * E8, -1, bk), [])
        bk.apply_ob50({"t": "d", "b": [], "a": [[parse_e8("100.02"), 0], [parse_e8("100.01"), 5 * E8]]}, t0 + 55)
        qm.advance_time(t0 + 55, bk)
        for o in (b_cr, a_cr, b_sh):
            self.assertEqual((o.state, o.reject_reason, o.filled_qty_e8), ("REJECTED", "POSTONLY_CROSS_REJECT", 0))

    def test_cancel_credit_zero_touch_fill_and_stoikov_micro(self) -> None:
        t0, tk = 1_766_400_000_000, parse_e8("0.01")
        bk = L2Book("UV1USDT", tk)
        for bid_s, ask_s, vb, va in (("100.00", "100.02", 10 * E8, 30 * E8), ("100.00", "100.03", E8, 2 * E8), ("99.50", "99.55", 3 * E8, 7 * E8), ("50000.0", "50000.5", 5 * E8, 3 * E8)):
            bp, ap = parse_e8(bid_s), parse_e8(ask_s)
            snap = bk.apply_ob50({"t": "s", "b": [[bp, vb]], "a": [[ap, va]]}, t0)
            self.assertEqual(snap.micro_e8, bp + round(Fraction((ap - bp) * vb, vb + va)))
        bk.apply_ob50({"t": "s", "b": [[parse_e8("100.00"), 10 * E8]], "a": [[parse_e8("100.03"), 10 * E8]]}, t0)
        qm = FifoQueueManager(rtt_ms=25)
        ord_b, ord_pj = qm.submit_order("B1", "UV1USDT", 1, parse_e8("100.00"), 2 * E8, t0), qm.submit_order("PJ1", "UV1USDT", 1, parse_e8("100.01"), 2 * E8, t0)
        qm.advance_time(t0 + 25, bk)
        self.assertTrue(ord_pj.is_penny_jump and ord_pj.queue_ahead_qty_e8 == 0)
        bk.apply_ob50({"t": "d", "b": [], "a": [[parse_e8("100.01"), 5 * E8]]}, t0 + 30)
        qm.on_book_update(t0 + 30, bk)
        self.assertEqual((ord_pj.state, ord_pj.filled_qty_e8), ("RESTING", 0))
        self.assertEqual(qm.on_trade(t0 + 35, "UV1USDT", parse_e8("100.01"), E8, 1, bk), [])
        self.assertEqual(qm.on_trade(t0 + 36, "UV1USDT", parse_e8("100.01"), E8, -1, bk), [])
        self.assertEqual((len(qm.on_trade(t0 + 37, "UV1USDT", parse_e8("100.01"), E8, -1, bk)), ord_pj.state, ord_pj.filled_qty_e8), (1, "FILLED", 2 * E8))
        qm.on_trade(t0 + 40, "UV1USDT", parse_e8("100.00"), 2 * E8, -1, bk)
        bk.apply_ob50({"t": "d", "b": [[parse_e8("100.00"), 4 * E8]], "a": []}, t0 + 45)
        qm.on_book_update(t0 + 45, bk)
        exp_q = 8 * E8 - round(Fraction(max(0, 6 * E8 - 2 * E8), 4))
        self.assertEqual(ord_b.queue_ahead_qty_e8, exp_q)
        for dt, new_q, drop_u in ((50, 4 * E8 - 6, 6), (55, 4 * E8 - 8, 2)):
            bk.apply_ob50({"t": "d", "b": [[parse_e8("100.00"), new_q]], "a": []}, t0 + dt)
            qm.on_book_update(t0 + dt, bk)
            exp_q -= round(Fraction(drop_u, 4))
            self.assertEqual(ord_b.queue_ahead_qty_e8, exp_q)
        qm.on_trade(t0 + 60, "UV1USDT", parse_e8("100.00"), 5 * E8, -1, bk)
        bk.apply_ob50({"t": "d", "b": [[parse_e8("100.00"), E8]], "a": []}, t0 + 65); qm.on_book_update(t0 + 65, bk)
        self.assertEqual(ord_b.queue_ahead_qty_e8, exp_q - 5 * E8)


class TestAlphaShieldsExactE8(unittest.TestCase):
    """Family 2: Layers 1-3 RV/BV/Jump, Hurst VR(2), Arm-and-Fire, and Early Abort."""

    def test_rv_bv_jump_and_hurst_thresholds_vs_fraction(self) -> None:
        self.assertEqual((HURST_ARM_MAX_R_E8, HURST_ABORT_R_E8, HURST_NOREPEG_R_E8), (195_884_070, 197_246_540, 200_000_000))
        for seq in ([100 * E8, 100 * E8, 100 * E8, 110 * E8], [parse_e8(x) for x in ("100", "100.4", "100.1", "100.6", "100.2")]):
            rv, bv, sbv, jr = compute_rv_bv_jump_e8(seq)
            rets = [round(Fraction((seq[k] - seq[k - 1]) * 10_000 * E8, seq[k - 1])) for k in range(1, len(seq))]
            rv_o = sum(round(Fraction(r * r, E8)) for r in rets)
            bv_o = round(Fraction(157_079_633 * sum(round(Fraction(abs(rets[k]) * abs(rets[k - 1]), E8)) for k in range(1, len(rets))), E8))
            self.assertEqual((rv, bv, sbv, jr), (rv_o, bv_o, math.isqrt(bv_o * E8), round(Fraction(max(0, rv_o - bv_o) * E8, max(rv_o, 1)))))
        h_seqs = ("100.00 100.50 101.00 100.50 101.00 101.50 101.00 100.00 100.45", "100.00 100.50 101.00 100.50 101.00 101.50 101.00 100.05 100.45", "100.00 100.50 101.00 100.50 101.00 101.50 101.00 100.00 100.40", "100.00 100.50 101.00 100.50 101.00 101.50 101.00 100.50")
        got_h = []
        for raw_s in h_seqs:
            pxs = [parse_e8(x) for x in raw_s.split()]
            r1, r2 = [Fraction(pxs[i] - pxs[i - 1], pxs[i - 1]) for i in range(1, len(pxs))], [Fraction(pxs[i] - pxs[i - 2], pxs[i - 2]) for i in range(2, len(pxs))]
            h_val = compute_hurst_ratio_e8(pxs)
            self.assertEqual(h_val, round((sum(x * x for x in r2) / len(r2)) / (sum(x * x for x in r1) / len(r1)) * E8))
            got_h.append(h_val)
        self.assertTrue(got_h[0] <= HURST_ARM_MAX_R_E8 < got_h[1] <= HURST_ABORT_R_E8 < got_h[2] < HURST_NOREPEG_R_E8 <= got_h[3])
        tk, t0, good_tk = parse_e8("0.01"), 1_766_400_000_000, {"ix_e8": 100 * E8, "mk_e8": 100 * E8, "fr_e8": 0, "fi_h": 8}
        eng = AlphaShieldEngine("UV1USDT", tk, "MODERATE")
        for k in range(5):
            px = parse_e8("100.00") if k < 4 else parse_e8("101.00")
            res = eng.on_book(t0 + k * 1_000, _mk_snap(px - tk, px + tk, tk, x_ofi=-160_000_000 if k == 4 else 0, x_geom=-40_000_000 if k == 4 else 0), good_tk)
        self.assertTrue(eng.last_jump_ratio_e8 > JUMP_VETO_E8 and res[1] is not None and res[1].shield_code == "C1_JUMP_RATIO")

    def test_arm_and_fire_and_layer3_early_abort(self) -> None:
        self.assertEqual((ENTRY_PROFILES, ENTRY_QUEUE_ABORT_RATIOS), ({"TIGHT": 250_000_000, "MODERATE": 200_000_000}, {"TIGHT": 15_000_000, "MODERATE": 20_000_000}))
        tk, t0, good_tk = parse_e8("0.01"), 1_766_400_000_000, {"ix_e8": 100 * E8, "mk_e8": 100 * E8, "fr_e8": 0, "fi_h": 8}
        osc = [parse_e8("100") if i % 2 == 0 else parse_e8("100.3") for i in range(10)]
        def _seed_arm(prof: str = "MODERATE") -> AlphaShieldEngine:
            e = AlphaShieldEngine("UV1USDT", tk, prof)
            for k, px in enumerate(osc): e.on_book(t0 + k * 1_000, _mk_snap(px - tk, px + tk, tk), good_tk)
            e.on_book(t0 + 10_000, _mk_snap(parse_e8("100.14"), parse_e8("100.16"), tk), good_tk)
            self.assertEqual(e.on_book(t0 + 10_100, _mk_snap(parse_e8("99.89"), parse_e8("99.91"), tk, x_ofi=(200_000_000 if prof == "TIGHT" else 160_000_000), x_geom=(50_000_000 if prof == "TIGHT" else 40_000_000)), good_tk), (None, None))
            return e
        eng = _seed_arm("MODERATE")
        self.assertEqual((eng.get_diagnostics()["armed"], eng.on_book(t0 + 10_100 + DELTA_ARM_MS, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk, x_ofi=129_000_000, x_geom=40_000_000), good_tk), eng.on_book(t0 + 10_100 + DELTA_ARM_MS, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk, x_ofi=-10_000_000, x_geom=200_000_000), good_tk)), (1, (None, None), (None, None)))
        sig, veto = eng.on_book(t0 + 10_100 + DELTA_ARM_MS, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk, x_ofi=135_000_000, x_geom=40_000_000), good_tk)
        self.assertTrue(veto is None and sig is not None and sig.side == 1)
        for j in range(4): eng.on_trade(t0 + 11_320 + j * 5, parse_e8("99.84"), 10 * E8, -1)
        qm = FifoQueueManager(rtt_ms=25); ord_l3 = qm.submit_order("L3", "UV1USDT", 1, parse_e8("99.84"), E8, t0 + 11_300)
        bk = L2Book("UV1USDT", tk); bk.apply_ob50({"t": "s", "b": [[parse_e8("99.84"), 10 * E8]], "a": [[parse_e8("99.86"), 10 * E8]]}, t0 + 11_300)
        qm.advance_time(t0 + 11_325, bk); ord_l3.queue_ahead_qty_e8 = 2 * E8
        self.assertIsNone(eng.check_order_abort(ord_l3, t0 + 11_330, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk)))
        ord_l3.queue_ahead_qty_e8 = parse_e8("1.9")
        self.assertEqual(eng.check_order_abort(ord_l3, t0 + 11_340, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk)), "C3_ABORT_MOALLEMI_HAWKES")
        eng_t = _seed_arm("TIGHT"); eng_t.hawkes_sell_e8 = LAMBDA_CRIT_E8 + E8; ord_l3.queue_ahead_qty_e8 = parse_e8("1.5")
        self.assertIsNone(eng_t.check_order_abort(ord_l3, t0 + 11_340, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk)))
        ord_l3.queue_ahead_qty_e8 = parse_e8("1.4")
        self.assertEqual(eng_t.check_order_abort(ord_l3, t0 + 11_340, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk)), "C3_ABORT_MOALLEMI_HAWKES")
        eng2 = _seed_arm("MODERATE")
        self.assertEqual((eng2.on_book(t0 + 10_100 + DELTA_ARM_MS + 1, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk, x_ofi=140_000_000, x_geom=40_000_000), good_tk), eng2.get_diagnostics()["armed"]), ((None, None), 0))
        for args, exp in (((1, 100 * E8, 100 * E8, tk, E8, 10 * E8, 5 * E8, 0, TTL_MS), "C3_TTL_EXPIRED"), ((1, 100 * E8, 100 * E8, tk, HURST_ABORT_R_E8 + 1, 10 * E8, 5 * E8, 0, 100), "C3_ABORT_HURST_REGIME"), ((1, 100 * E8, 100 * E8, tk, HURST_ABORT_R_E8, 10 * E8, parse_e8("1.5"), LAMBDA_CRIT_E8 + 1, 100, 15_000_000), None), ((1, 100 * E8, 100 * E8, tk, E8, 10 * E8, parse_e8("1.4"), LAMBDA_CRIT_E8 + 1, 100, 15_000_000), "C3_ABORT_MOALLEMI_HAWKES"), ((1, parse_e8("100.00"), parse_e8("99.99"), tk, E8, 10 * E8, 5 * E8, 0, 100), "C3_ABORT_MICRO_DRIFT"), ((-1, parse_e8("100.00"), parse_e8("100.01"), tk, E8, 10 * E8, 5 * E8, 0, 100), "C3_ABORT_MICRO_DRIFT")):
            self.assertEqual(evaluate_early_abort(*args), exp)
        self.assertTrue(can_repeg(HURST_NOREPEG_R_E8 - 1) and not can_repeg(HURST_NOREPEG_R_E8))


class TestExitsAndPortfolioExactE8(unittest.TestCase):
    """Family 3: Layers 4-5 Zero-Loss, Wald SPRT, MFE ratchet, funding, LVR, NY, and G5/H5 shock."""

    def test_zero_loss_wald_sprt_and_mfe_ratchet(self) -> None:
        for entry_s, tk_s in (("100.00", "0.01"), ("50000.0", "0.1"), ("10.00", "0.01"), ("123.45", "0.005")):
            epx, tk = parse_e8(entry_s), parse_e8(tk_s)
            fee_d, pad = round(Fraction(epx * 4, 10_000)), max(tk, round(Fraction(epx, 10_000)))
            zl_l, zl_s = compute_zero_loss_bound(1, epx, tk), compute_zero_loss_bound(-1, epx, tk)
            self.assertEqual((zl_l, zl_s), (((epx + fee_d + pad + tk - 1) // tk) * tk, ((epx - fee_d - pad) // tk) * tk))
            self.assertEqual((clamp_passive_exit_px(1, epx, zl_l, tk), clamp_passive_exit_px(-1, epx, zl_s, tk)), (zl_l, zl_s))
            self.assertGreater(zl_l - epx - round(Fraction((epx + zl_l) * 2, 10_000)), 0)
            self.assertGreater(epx - zl_s - round(Fraction((epx + zl_s) * 2, 10_000)), 0)
        for mfe, tp in ((25 * E8, 50 * E8), (35 * E8, 50 * E8), (45 * E8, 50 * E8), (60 * E8, 50 * E8)):
            k = compute_mfe_ratchet_kappa_e8(mfe, tp)
            if mfe <= tp // 2:
                self.assertEqual(k, 0)
            else:
                pr = min(E8, round(Fraction((mfe - tp // 2) * E8, tp - tp // 2)))
                self.assertEqual(k, 35_000_000 + round(Fraction(40_000_000 * round(Fraction(pr * pr, E8)), E8)))
                self.assertTrue(35_000_000 <= k <= 75_000_000)
        t0, tk, p100 = 1_766_376_000_000, parse_e8("0.01"), 100 * E8
        pe = PortfolioEngine(2_000 * E8, "COMPACT", "NY_FULL")
        for sym, sbv in (("UV1USDT", 35 * E8), ("UV2USDT", 35 * E8), ("UV3USDT", 20 * E8)):
            pe.open_position(sym, 1, E8, p100, t0, tk, sbv)
            pe.step_position(sym, t0 + 18_000, _mk_snap(p100 - tk, p100 + tk, tk), {"mk_e8": p100}, 100_000_000)
        q_u = None
        for s in range(19, 25):
            up, dn = p100 + (s - 18) * parse_e8("0.12"), p100 - (s - 18) * parse_e8("0.12")
            pe.step_position("UV1USDT", t0 + s * 1_000, _mk_snap(up - tk, up + tk, tk), {"mk_e8": up}, 100_000_000)
            q_step, _, _ = pe.step_position("UV2USDT", t0 + s * 1_000, _mk_snap(dn - tk, dn + tk, tk), {"mk_e8": dn}, 100_000_000)
            q_u = q_step if q_step is not None else q_u
        self.assertTrue(pe.positions["UV1USDT"].wald_lambda_e8 >= WALD_A_HOLD_E8 and pe.positions["UV1USDT"].wald_decision == "HOLD")
        self.assertTrue(pe.positions["UV2USDT"].wald_lambda_e8 <= WALD_B_UNWIND_E8 and pe.positions["UV2USDT"].wald_decision == "UNWIND")
        self.assertTrue(q_u is not None and (q_u["reason"], q_u["px_e8"]) == ("WALD_UNWIND_MAKER", pe.positions["UV2USDT"].zero_loss_px_e8))
        _, hv, _ = pe.step_position("UV3USDT", t0 + 19_000, _mk_snap(parse_e8("100.39"), parse_e8("100.41"), tk), {"mk_e8": parse_e8("100.40")}, 100_000_000)
        q_r, _, _ = pe.step_position("UV3USDT", t0 + 20_000, _mk_snap(parse_e8("100.09"), parse_e8("100.11"), tk), {"mk_e8": parse_e8("100.10")}, 100_000_000)
        self.assertTrue(hv is not None and q_r is not None and q_r["reason"] == "MFE_RATCHET_MAKER" and q_r["px_e8"] >= pe.positions["UV3USDT"].zero_loss_px_e8)

    def test_funding_lvr_ny_half_risk_and_g5_shock(self) -> None:
        t_off, t_ny13, t_ny20, t_ny21 = 1_766_376_000_000, 1_766_408_400_000, 1_766_437_199_000, 1_766_437_200_000
        self.assertTrue(not is_ny_session(t_off) and is_ny_session(t_ny13) and is_ny_session(t_ny20) and not is_ny_session(t_ny21))
        tk, p100 = parse_e8("0.01"), 100 * E8
        pe_ny = PortfolioEngine(2_000 * E8, "COMPACT", "NY_HALF_RISK")
        self.assertEqual([pe_ny.size_entry_order("UV1USDT", 1, p100, 70 * E8, tk, 5 * E8, ts, set())[0] for ts in (t_ny13, t_ny20, t_ny21)], [E8, E8, 2 * E8])
        pe = PortfolioEngine(2_000 * E8, "COMPACT", "NY_FULL")
        pe.open_position("UV1USDT", 1, parse_e8("1.5"), p100, t_off, tk, 20 * E8)
        pe.open_position("UV2USDT", -1, parse_e8("1.5"), p100, t_off, tk, 20 * E8)
        mk = parse_e8("100.00")
        self.assertEqual(pe.on_funding_tick("UV1USDT", t_off + 999, {"nf_ms": t_off + 1_000, "mk_e8": mk, "fr_e8": 10_000}), 0)
        f_l1 = pe.on_funding_tick("UV1USDT", t_off + 1_000, {"nf_ms": t_off + 1_000, "mk_e8": mk, "fr_e8": 10_000})
        f_s1 = pe.on_funding_tick("UV2USDT", t_off + 1_000, {"nf_ms": t_off + 1_000, "mk_e8": mk, "fr_e8": 10_000})
        f_oracle = round(Fraction(parse_e8("1.5") * mk * 10_000, E8 * E8))
        self.assertEqual((f_l1, f_s1, pe.on_funding_tick("UV1USDT", t_off + 1_500, {"nf_ms": t_off + 1_000, "mk_e8": mk, "fr_e8": 10_000})), (-f_oracle, f_oracle, 0))
        self.assertEqual((pe.on_funding_tick("UV1USDT", t_off + 2_000, {"nf_ms": t_off + 2_000, "mk_e8": mk, "fr_e8": -10_000}), pe.on_funding_tick("UV2USDT", t_off + 2_000, {"nf_ms": t_off + 2_000, "mk_e8": mk, "fr_e8": -10_000})), (-f_l1, -f_s1))
        pe.open_position("UV3USDT", 1, parse_e8("1.99"), p100, t_off, tk, 20 * E8)
        snaps = {s: _mk_snap(p100 - tk, p100 + tk, tk) for s in ("UV1USDT", "UV2USDT", "UV3USDT")}
        chk = pe.check_parity_and_shock(t_off + 3_000, snaps)
        self.assertTrue(chk["delta_e8"] == 0 and chk["shock_gross_pct_e8"] <= 6_390_000 and chk["shock_liquidations"] == 0)
        pe.step_position("UV1USDT", t_off + 4_000, _mk_snap(parse_e8("100.29"), parse_e8("100.31"), tk), {"mk_e8": parse_e8("100.30")}, 100_000_000)
        tr = pe.close_position_maker("UV1USDT", parse_e8("100.50"), t_off + 5_000, "TP_MAKER")
        self.assertTrue(tr.lvr_settled_e8 > 0 and tr.alpha_ex_lvr_e8 == tr.net_pnl_e8 - tr.lvr_settled_e8)
        pe_sq = PortfolioEngine(2_000 * E8, "COMPACT", "NY_FULL"); pe_sq.cash_equity_e8 = 1_840 * E8
        pe_sq.open_position("UV1USDT", 1, 5 * E8, p100, t_off, tk, 20 * E8)
        sq = pe_sq.check_parity_and_shock(t_off + 1_000, {"UV1USDT": _mk_snap(p100 - tk, p100 + tk, tk)})
        self.assertTrue(sq["mdd_total_e8"] < 12_000_000 and sq["shock_gross_pct_e8"] < 7_000_000 and sq["sq_mdd_gross_e8"] > 12_000_000)


class TestForensicVaultAndAnalyzer360(unittest.TestCase):
    """Family 4: All 7 Vault EVENT_TYPES, 15 kinematic nodes, oracles, parity, and 6 analyzer matrices."""

    def test_vault_7_events_kinematic15_oracles_and_6_matrices(self) -> None:
        t0, tk, p100 = 1_766_400_000_000, parse_e8("0.01"), 100 * E8
        pe = PortfolioEngine(2_000 * E8, "COMPACT", "NY_FULL")
        pe.open_position("UV1USDT", 1, 2 * E8, p100, t0, tk, 20 * E8)
        for sec in KINEMATIC_NODES_SEC:
            px = p100 + (20 if sec < 300 else 40) * tk
            _, hv, _ = pe.step_position("UV1USDT", t0 + sec * 1_000, _mk_snap(px - tk, px + tk, tk), {"mk_e8": px}, 100_000_000)
            if sec == 300:
                hv_event = hv
        tr1 = pe.close_position_maker("UV1USDT", parse_e8("100.50"), t0 + 601_000, "TP_MAKER")
        self.assertEqual(set(tr1.curva_cinematica_15.keys()), {str(s) for s in KINEMATIC_NODES_SEC})
        self.assertTrue(all(tr1.curva_cinematica_15[str(s)] is not None for s in KINEMATIC_NODES_SEC))
        pe.open_position("UV2USDT", 1, 2 * E8, p100, t0 + 700_000, tk, 20 * E8)
        for dm, ps in ((500, "100.00"), (1_000, "100.40"), (1_500, "100.10"), (2_000, "100.08")):
            pe.step_position("UV2USDT", t0 + 700_000 + dm, _mk_snap(parse_e8(ps) - tk, parse_e8(ps) + tk, tk), {"mk_e8": parse_e8(ps)}, 100_000_000)
        tr2 = pe.close_position_maker("UV2USDT", parse_e8("100.10"), t0 + 703_000, "MFE_RATCHET_MAKER")
        self.assertTrue(tr2.exit_repegs_count >= 2 and "P1_CHATTERING" in tr2.patologias)
        pe.open_position("UV2USDT", 1, 2 * E8, p100, t0 + 710_000, tk, 20 * E8)
        tr3 = pe.close_position_maker("UV2USDT", parse_e8("100.20"), t0 + 750_000, "TP_MAKER")
        with tempfile.TemporaryDirectory() as td:
            vp = Path(td, "vault.jsonl")
            v = ForensicVault("S1", "OOS", "CFG1", {}, 2_000 * E8, "ANCHOR0USDT", ["ANCHOR0USDT", "UV1USDT", "UV2USDT"], t0, t0 + 400_000, t0 + 900_000)
            v.record_parity_sync(t0 + 1_000, 0, pe.check_parity_and_shock(t0 + 1_000, {}))
            self.assertTrue(v.register_shield(ShieldVeto("UV1USDT", t0, "C1_JUMP_RATIO", 1, p100, 200_000_000, 100_000_000, 40_000_000)))
            self.assertFalse(v.register_shield(ShieldVeto("UV1USDT", t0 + 14_000, "C1_JUMP_RATIO", 1, p100, 200_000_000, 100_000_000, 40_000_000)))
            self.assertTrue(v.register_shield(ShieldVeto("UV1USDT", t0 + 15_000, "C1_JUMP_RATIO", 1, p100, 200_000_000, 100_000_000, 40_000_000)))
            self.assertTrue(v.register_shield(ShieldVeto("UV2USDT", t0 + 15_000, "C2_ANCHOR_OFI", 1, p100, 200_000_000, 100_000_000, 0)))
            v.record_partial_harvest(hv_event)
            for idx, (tr, tid) in enumerate(((tr1, "T1"), (tr2, "T2"), (tr3, "T3"))):
                v.record_trade_close(tr, concurrent_slots=(idx % 2) + 1, trade_id=tid)
            for dt, sym, px in (
                (5_000, "UV1USDT", parse_e8("99.98")), (15_000, "UV1USDT", parse_e8("99.97")), (20_000, "UV1USDT", parse_e8("99.99")), (30_000, "UV1USDT", parse_e8("100.05")), (60_000, "UV1USDT", parse_e8("99.99")), (75_000, "UV1USDT", parse_e8("100.02")),
                (20_000, "UV2USDT", p100), (30_000, "UV2USDT", p100), (75_000, "UV2USDT", p100),
                (606_000, "UV1USDT", parse_e8("100.51")), (616_000, "UV1USDT", parse_e8("100.40")), (631_000, "UV1USDT", parse_e8("100.45")), (661_000, "UV1USDT", parse_e8("100.20")),
                (708_000, "UV2USDT", parse_e8("100.12")), (718_000, "UV2USDT", parse_e8("100.50")), (733_000, "UV2USDT", parse_e8("100.55")), (763_000, "UV2USDT", parse_e8("100.60")),
                (755_000, "UV2USDT", parse_e8("100.21")), (765_000, "UV2USDT", parse_e8("100.22")), (780_000, "UV2USDT", parse_e8("100.23")), (810_000, "UV2USDT", parse_e8("100.25")),
            ):
                v.advance_oracles(t0 + dt, sym, px)
            vsum = v.finalize(t0 + 900_000, {"UV1USDT": p100, "UV2USDT": p100}, pe.check_parity_and_shock(t0 + 900_000, {}), out_path=vp)
            rows, rep = [json.loads(ln) for ln in vp.read_text(encoding="utf-8").splitlines() if ln.strip()], analyze_vault(vp)
        self.assertTrue({r["event_type"] for r in rows} == set(EVENT_TYPES) and vsum["max_abs_drift_e8"] == 0)
        self.assertEqual({r["verdict"] for r in rows if r["event_type"] == "AUDITORIA_ESCUDO_15S"}, {"CAPITAL_SAVED_TRUE_SHIELD", "FALSE_REJECTION_OPPORTUNITY_LOST", "NEUTRAL_CHOP_FILTERED"})
        self.assertEqual({r["verdict"] for r in rows if r["event_type"] == "AUDITORIA_POST_CIERRE_60S"}, {"SAVED_BY_EXIT", "PREMATURE_EXIT_LEFT_ON_TABLE", "OPTIMAL_CREST"})
        for m in ("parity_and_attribution", "hold_buckets", "win_ceilings", "cadence_and_concurrency", "shield_precision", "pathologies_and_loso"):
            self.assertIn(m, rep)
        self.assertTrue(rep["parity_and_attribution"]["identity_ok"] and rep["parity_and_attribution"]["alpha_ex_lvr_e8"] == rep["parity_and_attribution"]["net_pnl_e8"] - rep["parity_and_attribution"]["lvr_settled_e8"])
        self.assertTrue(rep["hold_buckets"][">300s"]["count"] == 1 and rep["hold_buckets"]["<5s"]["count"] == 1 and rep["shield_precision"]["C1_JUMP_RATIO"]["est_saved_usd_e8"] == -4_000_000)
        self.assertTrue(rep["pathologies_and_loso"]["pathology_rates"]["P1"]["count"] >= 1 and any("P1_CHATTERING" in r["patologias"] for r in rows if r["event_type"] == "CIERRE_OPERACION_REAL"))
        self.assertFalse(analyze_vault(rows + [{"event_type": "PARITY_SYNC_E8", "delta_e8": 1}])["parity_and_attribution"]["identity_ok"])


class TestH1H6StatisticalOracle(unittest.TestCase):
    """Family 5: Independent Fraction/erfc oracle for NW, Holm-Bonferroni, Phipson-Smyth, and H1..H6."""

    def test_newey_west_holm_phipson_and_h1_h6_go_and_kills(self) -> None:
        for vals in ([], [5.0], [2.0] * 4, [1.0, 3.0] * 4, [1.0] * 4 + [3.0] * 4, [1.5 if i % 5 else -0.5 for i in range(250)]):
            got_t, got_p, got_lag = newey_west_t_stat(vals)
            n = len(vals)
            if n < 2:
                self.assertEqual((got_t, got_p, got_lag), (0.0, 1.0, 0)); continue
            lag = min(n - 1, max(0, math.floor(4.0 * ((n / 100.0) ** (2.0 / 9.0)))))
            fv = [Fraction(x) for x in vals]
            mu = sum(fv) / n; d = [x - mu for x in fv]
            g0 = sum(x * x for x in d) / n
            cov = sum((1 - Fraction(l_i, lag + 1)) * (sum(d[i] * d[i - l_i] for i in range(l_i, n)) / n) for l_i in range(1, lag + 1))
            s = float(g0 + 2 * cov) if float(g0 + 2 * cov) > 1e-18 else float(g0)
            exp_t = (float(mu) / math.sqrt(s / n)) if s > 1e-18 else 0.0
            self.assertEqual(got_lag, lag); self.assertAlmostEqual(got_t, exp_t, places=11)
            self.assertAlmostEqual(got_p, min(1.0, math.erfc(abs(exp_t) / math.sqrt(2.0))) if s > 1e-18 else 1.0, places=11)
        hb = holm_bonferroni({"C1": 0.001, "C2": 0.0014, "C3": 0.002, "C4": 0.0017}, alpha=0.01, k_total=8)
        self.assertTrue(hb["C1"]["pass"] and hb["C2"]["pass"] and not hb["C4"]["pass"] and not hb["C3"]["pass"])
        self.assertAlmostEqual(hb["C2"]["threshold"], float(Fraction(1, 100) / 7), places=14)
        self.assertAlmostEqual(phipson_smyth_p(10.0, [1.0, 10.0, 12.0, 3.0]), float(Fraction(3, 5)), places=14)
        t0 = 1_766_361_600_000
        oos = [{"symbol": "UV1USDT" if i % 2 == 0 else "UV2USDT", "entry_ms": t0 + (i // 20) * 86_400_000 + i * 10_000, "exit_ms": t0 + (i // 20) * 86_400_000 + i * 10_000 + 8_000, "gross_pnl_e8": (20 if i % 5 != 1 else -5) * E8, "entry_fee_e8": E8, "exit_fee_e8": E8, "funding_e8": 0, "net_pnl_e8": (18 if i % 5 != 1 else -7) * E8, "lvr_settled_e8": 2 * E8, "alpha_ex_lvr_e8": (16 if i % 5 != 1 else -9) * E8, "exit_reason": "TP_MAKER", "exit_is_maker": (i < 400), "zero_loss_respected": True} for i in range(500)]
        _, p_oos, _ = newey_west_t_stat([t["net_pnl_e8"] / E8 for t in oos])
        p_all, ok_p = {"K1": p_oos, **{f"K{j}": 0.25 for j in range(2, 9)}}, {"delta_e8": 0, "max_abs_drift_e8": 0, "zero_loss_violations": 0, "sq_mdd_dir_e8": 2_000_000, "sq_mdd_gross_e8": 2_000_000, "normal_liqs": 0, "shock_liqs": 0}
        go = evaluate_h1_h6(oos, p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.02)
        self.assertTrue(go["verdict"] == "GO" and go["gates_passed"] == 6 and abs(go["gates"]["H3"]["maker_exit_ratio_non_sl"] - 0.80) < 1e-12)
        self.assertTrue(compute_profit_factor([134 * E8, -100 * E8])[0] is False and compute_profit_factor([135 * E8, -100 * E8])[0] is True)
        pf_bad = [dict(t, gross_pnl_e8=(136 * E8 if i < 250 else -98 * E8), net_pnl_e8=(134 * E8 if i < 250 else -100 * E8), alpha_ex_lvr_e8=(132 * E8 if i < 250 else -102 * E8)) for i, t in enumerate(oos)]
        kills = {"H1": evaluate_h1_h6(oos[:499], p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.01), "H2": evaluate_h1_h6(pf_bad, p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.01), "H3": evaluate_h1_h6([dict(t, exit_is_maker=(i < 399)) for i, t in enumerate(oos)], p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.01), "H4": evaluate_h1_h6([dict(t, net_pnl_e8=(5_000 * E8 if i == 0 else -E8)) for i, t in enumerate(oos)], p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.01), "H5": evaluate_h1_h6(oos, p_all, "K1", 500 * E8, 2_000_000, {**ok_p, "shock_gross_pct_e8": 5_000_000, "mdd_total_e8": 8_000_000, "sq_mdd_gross_e8": 12_000_001}, 0.01, 0.01), "H6": evaluate_h1_h6(oos, p_all, "K1", 500 * E8, 2_000_000, ok_p, 0.01, 0.05)}
        for gate, res in kills.items():
            self.assertEqual((res["verdict"], res["gates"][gate]["pass"]), ("FALSADO_KILL", False))


class TestGovernanceHygieneAndDeterminism(unittest.TestCase):
    """Family 6 & 7: AST zero-float, zero real tickers, line limits, hygiene, and 2x SHA-256 determinism."""

    def test_ast_zero_float_tickers_lines_and_repo_hygiene(self) -> None:
        for mod in ZERO_FLOAT_MODS:
            tree = ast.parse(RESEARCH_DIR.joinpath(mod).read_text(encoding="utf-8"))
            fc = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)) and getattr(n.func, "id", getattr(n.func, "attr", None)) == "float")
            fl = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, float))
            dv = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Div))
            self.assertEqual((fc, fl, dv), (0, 0, 0), f"AST zero-float violation in {mod}")
        for mod in PHASE0HB_MODS:
            src = RESEARCH_DIR.joinpath(mod).read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), 350, f"{mod} exceeds 350 lines")
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and TICKER_RE.match(node.value):
                    self.assertRegex(node.value, SYNTHETIC_RE, f"Real ticker {node.value} found in {mod}")
        hyg = audit_repo_hygiene(REPO_ROOT, max_py_lines=350)
        self.assertTrue(hyg["ok"], f"Hygiene failure: {hyg}")
        self.assertTrue(all(hyg["py_line_counts"][f"scripts/research/{m}"] <= 350 for m in PHASE0HB_MODS))
        self.assertLessEqual(hyg["py_line_counts"]["tests/test_phase0hb_hft_suite.py"], 350)

    def test_end_to_end_2x_sha256_determinism(self) -> None:
        out_files = ("phase0hb_results.json", "phase0hb_summary.csv", "baul_v6uv_forense_train.jsonl", "baul_v6uv_forense.jsonl")
        digests: list[dict[str, str]] = []
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            for td in (td1, td2):
                subprocess.run([sys.executable, "-B", "scripts/research/phase0hb_replay_runner.py", "--synthetic-smoke", "--out-dir", td, "--no-progress"], cwd=str(REPO_ROOT), check=True, capture_output=True, text=True)
                res = json.loads(Path(td, "phase0hb_results.json").read_text(encoding="utf-8"))
                self.assertEqual(res["max_abs_drift_e8"], 0)
                for vkey in ("train_vault_summary", "oos_vault_summary"):
                    self.assertTrue(all(res[vkey]["event_counts"].get(et, 0) > 0 for et in EVENT_TYPES))
                for fn in out_files:
                    self.assertNotIn(Path(td).name, Path(td, fn).read_text(encoding="utf-8"))
                digests.append({fn: sha256_file(Path(td, fn)) for fn in out_files})
        self.assertEqual(digests[0], digests[1])


if __name__ == "__main__":
    unittest.main()
