#!/usr/bin/env python3
"""Deterministic E8 execution simulator and G5 dual-shock engine for M6."""

from __future__ import annotations

import argparse, json, sys, tempfile
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import MS_5M, MS_15M, MS_1H, MS_24H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore, assert_zero_float_ast, quantize_qty_down, quantize_tick_down, quantize_tick_up
except ImportError:
    from scripts.research.v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import MS_5M, MS_15M, MS_1H, MS_24H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore, assert_zero_float_ast, quantize_qty_down, quantize_tick_down, quantize_tick_up
try:
    from m6_signals import M6Signal
except ImportError:
    try:
        from scripts.research.m6_signals import M6Signal
    except ImportError:
        M6Signal = Any

M6_FRICTION_SCENARIOS = (("BASE", 10, 25), ("STRESS", 20, 50), ("PANIC", 40, 100))
MAKER_FEE_E8, TAKER_FEE_E8 = 20_000, 55_000
LIQ_LONG_MULT_E8, LIQ_SHORT_MULT_E8 = 33_833_333, 166_166_667
G5_SHOCK_LOSS_E8, BE_SHIFT_E8 = 25_555_000, 150_000
TIME_STOP_BARS_5M, COOLDOWN_MS = 864, 12 * MS_1H
_SHOCK_25_E8, _COST_555_E8, _LIQ_LOSS_FRAC_E8 = 25_000_000, 555_000, 66_166_667


@dataclass(slots=True)
class M6Config:
    """Configuration for a single M6 simulation run."""

    config_id: str; l_brk: int; btc_mode: str; exit_style: str; slip_entry_bps: int; slip_stop_bps: int; initial_equity_e8: int = 200_000_000_000


@dataclass(slots=True)
class M6Trade:
    """Completed E8 trade record with leg-level and funding breakdown."""

    symbol: str; side: int; entry_ts_ms: int; exit_ts_ms: int; entry_px_e8: int; stop_px_e8: int; liq_px_e8: int
    qty_e8: int; qty1_e8: int; qty2_e8: int; two_tranches: bool; leg1_ts_ms: int; leg1_px_e8: int; leg1_reason: str
    leg2_ts_ms: int; leg2_px_e8: int; leg2_reason: str; equity_before_e8: int; gross_pnl_e8: int
    fees_e8: int; funding_e8: int; net_pnl_e8: int; drift_e8: int; btc_regime_30d: str


@dataclass(slots=True)
class M6SimResult:
    """Aggregated E8 backtest, MTM drawdown, and G5 shock metrics."""

    initial_equity_e8: int; final_equity_e8: int; gross_pnl_e8: int; total_fees_e8: int; total_funding_e8: int
    net_pnl_e8: int; max_abs_drift_e8: int; trades: list[M6Trade]; daily_mtm_equity_e8: list[tuple[int, int]]
    mdd_e8: int; mdd_bull_q3_e8: int; mdd_bear_q4_e8: int; squeeze_mdd_dir_e8: int; squeeze_mdd_gross_e8: int
    squeeze_mdd_e8: int; squeeze_max_instant_loss_e8: int; squeeze_liquidations_dir: int
    squeeze_liquidations_gross: int; squeeze_liquidations: int; normal_liquidations: int
    signals_received: int; signals_filled: int; signals_skipped_dust: int; signals_skipped_risk: int


@dataclass(slots=True)
class _ActivePos:
    trade: M6Trade; entry_fee_e8: int; leg1_net_e8: int; fund_events: tuple[tuple[int, int], ...]


def build_m6_configs(slip_entry_bps: int = 10, slip_stop_bps: int = 25, initial_equity_e8: int = 200_000_000_000) -> list[M6Config]:
    """Build the 8 canonical M6 parameter combinations."""
    return [M6Config(f"M6_L{l}_{'BOTH' if bm == 'BOTH' else 'BTCTREND'}_{es.replace('_', '')}", l, bm, es, slip_entry_bps, slip_stop_bps, initial_equity_e8) for l in (24, 48) for bm in ("BOTH", "BTC_TREND") for es in ("TP_15_30", "TP_20_40")]


def _q_dir(px_e8: int, tick_e8: int, up: bool) -> int:
    return quantize_tick_up(px_e8, tick_e8) if up else quantize_tick_down(px_e8, tick_e8)

def _slip_px(px_e8: int, mult_sign: int, slip_bps: int, tick_e8: int) -> int:
    return _q_dir(mul_e8(px_e8, E8 + mult_sign * slip_bps * 10_000), tick_e8, mult_sign > 0)

def _hit_stop(side: int, low_e8: int, high_e8: int, level_e8: int) -> bool:
    return low_e8 <= level_e8 if side == 1 else high_e8 >= level_e8


def _get_exec_sym(store: SimDataStore, exec_cache: dict[str, Any], sym: str) -> dict[str, Any]:
    if sym in exec_cache:
        return exec_cache[sym]
    k5, m15, fund, spec = store.get_kline_5m(sym), store.get_mark_15m(sym), store.get_funding(sym), store.specs[sym]
    kts, kl, kh, n, mts, mh, ml, m_len = k5.ts_ms, k5.low_e8, k5.high_e8, len(k5.ts_ms), m15.ts_ms, m15.high_e8, m15.low_e8, len(m15.ts_ms)
    m_ts_arr, m_h_arr, m_l_arr, mi = [-1] * n, [0] * n, [0] * n, 0
    for k, t in enumerate(kts):
        while mi + 1 < m_len and mts[mi + 1] <= t:
            mi += 1
        if mi < m_len and mts[mi] <= t < mts[mi] + MS_15M:
            m_ts_arr[k], m_h_arr[k], m_l_arr[k] = mts[mi], mh[mi], ml[mi]
    b_min_l, b_max_h, b_k5_l, b_k5_h = [], [], [], []
    for b in range((n + 11) // 12):
        s, e = b * 12, min(n, (b + 1) * 12)
        lo, hi = min(kl[s:e]), max(kh[s:e]); b_k5_l.append(lo); b_k5_h.append(hi)
        for i in range(s, e):
            if m_ts_arr[i] >= 0:
                lo, hi = min(lo, m_l_arr[i]), max(hi, m_h_arr[i])
        b_min_l.append(lo); b_max_h.append(hi)
    exec_cache[sym] = {"k5": k5, "m15": m15, "fund": fund, "spec": spec, "m_ts": m_ts_arr, "m_h": m_h_arr, "m_l": m_l_arr, "b_min_l": b_min_l, "b_max_h": b_max_h, "b_k5_l": b_k5_l, "b_k5_h": b_k5_h}
    return exec_cache[sym]


def _finish_exit(two_tr: bool, l1_done: bool, l1_ts: int, l1_px: int, l1_rsn: str, l1_mk: bool, bar_end: int, exit_px: int, rsn: str, mk: bool) -> tuple[int, int, str, bool, int, int, str, bool, int]:
    if l1_done:
        return (l1_ts, l1_px, l1_rsn, l1_mk, bar_end, exit_px, rsn, mk, bar_end)
    return (bar_end, exit_px, rsn, mk, bar_end, exit_px, rsn, mk, bar_end) if two_tr else (bar_end, exit_px, rsn, mk, 0, 0, "", False, bar_end)


def _check_bar_risk(ex: dict[str, Any], k: int, side: int, entry_ts: int, m_cut: int, liq_px: int, active_stop: int, l1_done: bool, slip_stop_bps: int, tick: int) -> tuple[int, str] | None:
    k5, m_ts, m_l, m_h = ex["k5"], ex["m_ts"], ex["m_l"], ex["m_h"]
    kl, kh = k5.low_e8[k], k5.high_e8[k]
    if _hit_stop(side, kl, kh, liq_px) or (m_ts[k] >= 0 and m_ts[k] >= entry_ts and _hit_stop(side, m_l[k], m_h[k], liq_px)):
        return liq_px, "LIQ"
    if _hit_stop(side, kl, kh, active_stop) or (m_ts[k] >= 0 and m_ts[k] >= m_cut and _hit_stop(side, m_l[k], m_h[k], active_stop)):
        return _slip_px(active_stop, -side, slip_stop_bps, tick), ("BE_STOP" if l1_done else "STOP")
    return None


def _simulate_trajectory(ex: dict[str, Any], idx0: int, side: int, entry_ts: int, stop_px: int, liq_px: int, be_px: int, tp1_px: int, tp2_px: int, slip_entry_bps: int, slip_stop_bps: int, split_end_ms: int, two_tr: bool) -> tuple[int, int, str, bool, int, int, str, bool, int]:
    k5, tick = ex["k5"], ex["spec"].tick_size_e8
    kts, ko, kh, kl, kc = k5.ts_ms, k5.open_e8, k5.high_e8, k5.low_e8, k5.close_e8
    b_min_l, b_max_h, b_k5_l, b_k5_h = ex["b_min_l"], ex["b_max_h"], ex["b_k5_l"], ex["b_k5_h"]
    idx_ts, split_bar_end = bisect_left(kts, entry_ts + TIME_STOP_BARS_5M * MS_5M), bisect_left(kts, split_end_ms)
    end_k, k, l1_done, active_stop, target_tp, m_cut = min(idx_ts, split_bar_end), idx0, False, stop_px, tp1_px, entry_ts
    l1_ts = l1_px = 0; l1_rsn, l1_mk = "", False
    while k < end_k:
        if k % 12 == 0 and k + 12 <= end_k:
            b = k // 12
            if (side == 1 and b_min_l[b] > max(liq_px, active_stop) and b_k5_h[b] <= target_tp) or (side == -1 and b_max_h[b] < min(liq_px, active_stop) and b_k5_l[b] >= target_tp):
                k += 12; continue
        bar_end = min(kts[k] + MS_5M, split_end_ms)
        hit = _check_bar_risk(ex, k, side, entry_ts, m_cut, liq_px, active_stop, l1_done, slip_stop_bps, tick)
        if hit is not None:
            return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, bar_end, hit[0], hit[1], False)
        if (side == 1 and kh[k] > target_tp) or (side == -1 and kl[k] < target_tp):
            if l1_done or not two_tr:
                return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, bar_end, tp2_px if l1_done else tp1_px, "TP2" if l1_done else "TP1", True)
            l1_done, l1_ts, l1_px, l1_rsn, l1_mk, active_stop, target_tp, m_cut = True, bar_end, tp1_px, "TP1", True, be_px, tp2_px, bar_end
        k += 1
    if idx_ts < split_bar_end:
        po_px, po_end = ko[idx_ts], min(idx_ts + 3, split_bar_end)
        for j in range(idx_ts, po_end):
            bar_end = min(kts[j] + MS_5M, split_end_ms)
            hit = _check_bar_risk(ex, j, side, entry_ts, m_cut, liq_px, active_stop, l1_done, slip_stop_bps, tick)
            if hit is not None:
                return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, bar_end, hit[0], hit[1], False)
            if (side == 1 and kh[j] > po_px) or (side == -1 and kl[j] < po_px):
                return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, bar_end, po_px, "TIME_POSTONLY", True)
        last_j = po_end - 1
        return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, min(kts[last_j] + MS_5M, split_end_ms), _slip_px(kc[last_j], -side, slip_stop_bps, tick), "TIME_TAKER", False)
    last_k = split_bar_end - 1
    return _finish_exit(two_tr, l1_done, l1_ts, l1_px, l1_rsn, l1_mk, min(kts[last_k] + MS_5M, split_end_ms), _slip_px(kc[last_k], -side, slip_entry_bps, tick), "SPLIT_END", False)


def _mark_close_at(m15: Any, ts_ms: int, fallback_px: int) -> int:
    target = ts_ms - MS_15M
    idx = m15.index_at(target)
    idx = bisect_right(m15.ts_ms, target) - 1 if idx < 0 else idx
    return m15.close_e8[idx] if idx >= 0 and m15.close_e8[idx] > 0 else fallback_px

def _pos_mtm(p: _ActivePos, m15: Any, ts_ms: int) -> tuple[int, int, int, int]:
    tr = p.trade; s_l1 = tr.two_tranches and tr.leg1_ts_ms <= ts_ms
    rem_q = tr.qty2_e8 if s_l1 else tr.qty_e8
    mark_px = _mark_close_at(m15, ts_ms, tr.entry_px_e8)
    return rem_q, mark_px, -p.entry_fee_e8 + (p.leg1_net_e8 if s_l1 else 0) + sum(fp for ft, fp in p.fund_events if ft <= ts_ms), tr.side * mul_e8(rem_q, mark_px - tr.entry_px_e8)

def _calc_w_eq(realized_eq: int, active: list[_ActivePos], ex_map: dict[str, dict[str, Any]], ts_ms: int) -> tuple[int, int]:
    open_n, mtm_eq = 0, realized_eq
    for p in active:
        rem_q, _, cash_part, unrl = _pos_mtm(p, ex_map[p.trade.symbol]["m15"], ts_ms)
        open_n += mul_e8(rem_q, p.trade.entry_px_e8); mtm_eq += cash_part + unrl
    return open_n, mtm_eq

def _upd_dd(peak: int, eq: int, cur_mdd: int) -> tuple[int, int]:
    return (eq, cur_mdd) if eq > peak else (peak, max(cur_mdd, div_e8(peak - eq, peak)) if peak > 0 and eq < peak else cur_mdd)


def _compute_mtm_and_g5(initial_eq: int, positions: list[_ActivePos], ex_map: dict[str, dict[str, Any]], split_start_ms: int, split_end_ms: int) -> tuple[list[tuple[int, int]], int, int, int, int, int, int, int, int, int | None]:
    t0, by_entry = ((split_start_ms // MS_15M) + 1) * MS_15M, sorted(positions, key=lambda p: p.trade.entry_ts_ms)
    idx_add, n_pos, cash_eq, active, daily = 0, len(by_entry), initial_eq, [], []
    peak, prev_eq, peak_q3, peak_q4, last_ts_eq = initial_eq, initial_eq, None, None, None
    mdd = mdd_q3 = mdd_q4 = sq_mdd_dir = sq_mdd_gross = sq_max_loss = sq_liqs_dir = sq_liqs_gross = 0
    for m_ts in range(t0, split_end_ms + 1, MS_15M):
        while idx_add < n_pos and by_entry[idx_add].trade.entry_ts_ms <= m_ts:
            active.append(by_entry[idx_add]); idx_add += 1
        if active:
            cash_eq += sum(p.trade.net_pnl_e8 for p in active if p.trade.exit_ts_ms <= m_ts)
            active = [p for p in active if p.trade.exit_ts_ms > m_ts]
        eq_mtm, snap = cash_eq, []
        for p in active:
            rem_q, mark_px, cash_part, unrl = _pos_mtm(p, ex_map[p.trade.symbol]["m15"], m_ts)
            eq_mtm += cash_part + unrl; snap.append((p.trade.side, mul_e8(rem_q, mark_px), mul_e8(rem_q, p.trade.entry_px_e8), unrl))
        peak, mdd = _upd_dd(peak, eq_mtm, mdd)
        if Q3_START_MS <= m_ts < Q4_START_MS:
            peak_q3, mdd_q3 = _upd_dd(prev_eq if peak_q3 is None else peak_q3, eq_mtm, mdd_q3)
        elif m_ts >= Q4_START_MS:
            peak_q4, mdd_q4 = _upd_dd(prev_eq if peak_q4 is None else peak_q4, eq_mtm, mdd_q4)
        prev_eq, last_ts_eq = eq_mtm, (eq_mtm if m_ts == split_end_ms else last_ts_eq)
        if m_ts % MS_24H == 0:
            daily.append((m_ts, eq_mtm))
        if snap and peak > 0:
            for r_e8 in (_SHOCK_25_E8, -_SHOCK_25_E8):
                sps = [(mul_e8(cn, sd * r_e8 - _COST_555_E8), en, un) for sd, cn, en, un in snap]
                d_eq = eq_mtm + sum(sp for sp, _, _ in sps)
                sq_mdd_dir = max(sq_mdd_dir, div_e8(peak - d_eq, peak)) if d_eq < peak else sq_mdd_dir
                sq_liqs_dir = max(sq_liqs_dir, sum(1 for sp, en, un in sps if -(un + sp) >= mul_e8(en, _LIQ_LOSS_FRAC_E8)))
            g_lps = [(mul_e8(cn, G5_SHOCK_LOSS_E8), en, un) for _, cn, en, un in snap]
            g_loss = sum(lp for lp, _, _ in g_lps)
            sq_max_loss = max(sq_max_loss, g_loss)
            sq_mdd_gross = max(sq_mdd_gross, div_e8(peak - (eq_mtm - g_loss), peak)) if eq_mtm - g_loss < peak else sq_mdd_gross
            sq_liqs_gross = max(sq_liqs_gross, sum(1 for lp, en, un in g_lps if -un + lp >= mul_e8(en, _LIQ_LOSS_FRAC_E8)))
    return daily, mdd, mdd_q3, mdd_q4, max(mdd, sq_mdd_dir), max(mdd, sq_mdd_gross), sq_max_loss, sq_liqs_dir, sq_liqs_gross, last_ts_eq


def run_m6_simulation(
    store: SimDataStore, btc_ctx: BtcContext, signals: list[Any], cfg: M6Config, split_start_ms: int, split_end_ms: int,
    *, compute_mtm_and_g5: bool = True, exec_cache: dict[str, Any] | None = None, traj_cache: dict[Any, Any] | None = None,
) -> M6SimResult:
    """Run causal E8 simulation for M6 config over [split_start_ms, split_end_ms)."""
    if cfg.exit_style not in ("TP_15_30", "TP_20_40"):
        raise ValueError(f"Unsupported exit_style: {cfg.exit_style}")
    ec, tc = (exec_cache if exec_cache is not None else {}), (traj_cache if traj_cache is not None else {})
    realized_eq, active, cooldown, all_positions, trades = cfg.initial_equity_e8, [], {}, [], []
    sig_recv = sig_fill = sig_dust = sig_risk = gross_tot = fee_tot = fund_tot = net_tot = max_drift = norm_liqs = 0
    for sig in sorted(signals, key=lambda s: (s.t_close_ms, s.symbol, s.side)):
        if sig.t_close_ms < split_start_ms or sig.t_close_ms >= split_end_ms:
            continue
        sig_recv += 1; sym, side = sig.symbol, sig.side
        if side not in (1, -1) or sig.delta_stop_e8 <= 0:
            sig_risk += 1; continue
        ex = _get_exec_sym(store, ec, sym); k5, spec = ex["k5"], ex["spec"]
        idx0 = bisect_left(k5.ts_ms, sig.t_close_ms)
        if idx0 >= len(k5.ts_ms) or k5.ts_ms[idx0] >= split_end_ms or k5.ts_ms[idx0] - sig.t_close_ms > MS_1H or k5.open_e8[idx0] <= 0:
            sig_risk += 1; continue
        entry_ts, tick = k5.ts_ms[idx0], spec.tick_size_e8
        entry_px = _slip_px(k5.open_e8[idx0], side, cfg.slip_entry_bps, tick)
        stop_px = _q_dir(mul_e8(entry_px, E8 - side * sig.delta_stop_e8), tick, side == -1)
        liq_px = _q_dir(mul_e8(entry_px, LIQ_LONG_MULT_E8 if side == 1 else LIQ_SHORT_MULT_E8), tick, side == -1)
        be_px = _q_dir(mul_e8(entry_px, E8 + side * BE_SHIFT_E8), tick, side == 1)
        r_e8 = side * (entry_px - stop_px)
        if r_e8 <= 0:
            sig_risk += 1; continue
        d1, d2 = (div_round_half_even(3 * r_e8, 2), 3 * r_e8) if cfg.exit_style == "TP_15_30" else (2 * r_e8, 4 * r_e8)
        tp1_px, tp2_px = _q_dir(entry_px + side * d1, tick, side == 1), _q_dir(entry_px + side * d2, tick, side == 1)
        for p in active:
            if p.trade.exit_ts_ms <= entry_ts:
                realized_eq += p.trade.net_pnl_e8
                if p.trade.leg2_reason in ("STOP", "LIQ") or p.trade.leg1_reason in ("STOP", "LIQ"):
                    cooldown[p.trade.symbol] = max(cooldown.get(p.trade.symbol, 0), p.trade.exit_ts_ms + COOLDOWN_MS)
        active = [p for p in active if p.trade.exit_ts_ms > entry_ts]
        if len(active) >= 3 or any(p.trade.symbol == sym for p in active) or entry_ts < cooldown.get(sym, 0):
            sig_risk += 1; continue
        open_n, w_eq = _calc_w_eq(realized_eq, active, ec, entry_ts)
        n_entry = min(div_round_half_even(15 * w_eq, 100), max(0, div_round_half_even(30 * w_eq, 100) - open_n), div_e8(div_round_half_even(75 * w_eq, 10_000), sig.delta_stop_e8 + 460_000)) if w_eq > 0 else 0
        qty = quantize_qty_down(div_e8(n_entry, entry_px), spec.qty_step_e8) if n_entry > 0 else 0
        if n_entry <= 0 or qty <= 0:
            sig_risk += 1 if n_entry <= 0 else 0; sig_dust += 1 if n_entry > 0 else 0; continue
        qty1, min_not = quantize_qty_down(qty // 2, spec.qty_step_e8), max(spec.min_notional_e8, 10 * E8)
        qty2 = qty - qty1
        two_tr = qty1 >= spec.min_order_qty_e8 and qty2 >= spec.min_order_qty_e8 and mul_e8(qty1, tp1_px) >= min_not and mul_e8(qty2, tp2_px) >= min_not
        if not two_tr:
            if not (qty >= spec.min_order_qty_e8 and mul_e8(qty, entry_px) >= min_not and mul_e8(qty, tp1_px) >= min_not):
                sig_dust += 1; continue
            qty1, qty2 = qty, 0
        tkey = (sym, side, sig.t_close_ms, sig.delta_stop_e8, cfg.exit_style, cfg.slip_entry_bps, cfg.slip_stop_bps, split_end_ms, two_tr)
        l1_ts, l1_px, l1_rsn, l1_mk, l2_ts, l2_px, l2_rsn, l2_mk, exit_ts = tc.get(tkey) or tc.setdefault(tkey, _simulate_trajectory(ex, idx0, side, entry_ts, stop_px, liq_px, be_px, tp1_px, tp2_px, cfg.slip_entry_bps, cfg.slip_stop_bps, split_end_ms, two_tr))
        fund, m15 = ex["fund"], ex["m15"]
        f_ev = [(fund.ts_ms[fi], (1 if side == -1 else -1) * mul_e8(mul_e8((qty1 + qty2) if (not two_tr or fund.ts_ms[fi] <= l1_ts) else qty2, _mark_close_at(m15, fund.ts_ms[fi], entry_px)), fund.rate_e8[fi])) for fi in range(bisect_right(fund.ts_ms, entry_ts), bisect_right(fund.ts_ms, exit_ts))]
        f_tot = sum(fp for _, fp in f_ev)
        l1_gross, l2_gross = side * mul_e8(qty1, l1_px - entry_px), (side * mul_e8(qty2, l2_px - entry_px) if two_tr else 0)
        g_pnl, e_fee, l1_fee = l1_gross + l2_gross, mul_e8(mul_e8(qty, entry_px), TAKER_FEE_E8), mul_e8(mul_e8(qty1, l1_px), MAKER_FEE_E8 if l1_mk else TAKER_FEE_E8)
        fees = e_fee + l1_fee + (mul_e8(mul_e8(qty2, l2_px), MAKER_FEE_E8 if l2_mk else TAKER_FEE_E8) if two_tr else 0)
        net_pnl = g_pnl - fees + f_tot; drift = (g_pnl - fees + f_tot) - net_pnl
        tr = M6Trade(sym, side, entry_ts, exit_ts, entry_px, stop_px, liq_px, qty, qty1, qty2, two_tr, l1_ts, l1_px, l1_rsn, l2_ts, l2_px, l2_rsn, w_eq, g_pnl, fees, f_tot, net_pnl, drift, btc_ctx.regime_30d(entry_ts))
        pos = _ActivePos(tr, e_fee, l1_gross - l1_fee, tuple(f_ev))
        active.append(pos); all_positions.append(pos); trades.append(tr)
        sig_fill, gross_tot, fee_tot, fund_tot, net_tot, max_drift = sig_fill + 1, gross_tot + g_pnl, fee_tot + fees, fund_tot + f_tot, net_tot + net_pnl, max(max_drift, abs(drift))
        norm_liqs += 1 if (l1_rsn == "LIQ" or l2_rsn == "LIQ") else 0
    final_eq = cfg.initial_equity_e8 + net_tot
    daily, mdd, mdd_q3, mdd_q4, sq_dir, sq_grs, sq_loss, liq_dir, liq_grs, last_eq = _compute_mtm_and_g5(cfg.initial_equity_e8, all_positions, ec, split_start_ms, split_end_ms) if compute_mtm_and_g5 else ([], 0, 0, 0, 0, 0, 0, 0, 0, None)
    max_drift = max(max_drift, abs(last_eq - final_eq)) if last_eq is not None else max_drift
    return M6SimResult(cfg.initial_equity_e8, final_eq, gross_tot, fee_tot, fund_tot, net_tot, max_drift, trades, daily, mdd, mdd_q3, mdd_q4, sq_dir, sq_grs, max(sq_dir, sq_grs), sq_loss, liq_dir, liq_grs, max(liq_dir, liq_grs), norm_liqs, sig_recv, sig_fill, sig_dust, sig_risk)


def _run_self_test() -> int:
    """Verify AST zero-float, tie-breaks, BE, R5 dust, Time-Stop, funding, G5 dual, and drift==0."""
    assert_zero_float_ast(__file__)
    from types import SimpleNamespace
    try:
        from v6uv_sim_data import build_btc_context, load_sim_datastore
    except ImportError:
        from scripts.research.v6uv_sim_data import build_btc_context, load_sim_datastore
    assert len(build_m6_configs()) == 8 and len(M6_FRICTION_SCENARIOS) == 3 and build_m6_configs()[0].config_id == "M6_L24_BOTH_TP1530"
    with tempfile.TemporaryDirectory() as tmp:
        d, ws, n_5m = Path(tmp), Q3_START_MS, 1152
        we, syms = ws + n_5m * MS_5M, ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "DUST0USDT"]
        write_json_canonical(Path(d, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": s} for s in syms]})
        inst = lambda s, mn: {"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": mn}}
        write_json_canonical(Path(d, "census", "bybit_instruments_snapshot.json"), {"instruments": [inst("ANCHOR0USDT", "5"), inst("ASSET1USDT", "5"), inst("ASSET2USDT", "5"), inst("DUST0USDT", "500")]})
        b1h = [{"ts_ms": ws + i * MS_1H, "close_e8": 100 * E8, "quote_volume_e8": 1000 * E8, "taker_buy_quote_volume_e8": 500 * E8, "taker_buy_share_e8": 50_000_000} for i in range(n_5m // 12 + 2)]
        k15 = [{"ts_ms": ws + i * MS_15M, "open_e8": 100 * E8, "high_e8": 101 * E8, "low_e8": 99 * E8, "close_e8": 100 * E8, "volume_e8": 10 * E8, "turnover_e8": 1000 * E8} for i in range(n_5m // 3 + 2)]
        m15_base = [{"ts_ms": ws + i * MS_15M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8} for i in range(n_5m // 3 + 2)]
        m1 = [dict(r) for r in m15_base]; m1[50]["low_e8"] = 95 * E8
        for s in syms:
            for sub, rows in (("binance_1h", b1h), ("bybit_kline_15m", k15), ("bybit_mark_15m", m1 if s == "ASSET1USDT" else m15_base), ("bybit_funding", [])):
                write_jsonl_canonical(Path(d, sub, f"{s}.jsonl"), rows)
        k_flat = lambda: [{"ts_ms": ws + i * MS_5M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8} for i in range(n_5m)]
        k1, k2, k0 = k_flat(), k_flat(), k_flat()
        k1[10].update({"high_e8": 110 * E8, "low_e8": 95 * E8}); k1[160]["high_e8"] = 110 * E8; k1[161]["low_e8"] = 99 * E8; k1[170]["low_e8"] = 30 * E8
        k2[30].update({"low_e8": 90 * E8, "high_e8": 105 * E8}); k2[200 + TIME_STOP_BARS_5M]["high_e8"] = 102 * E8
        for off in range(3):
            k0[210 + TIME_STOP_BARS_5M + off]["close_e8"] = 99 * E8
        for fn, arr in (("ASSET1USDT", k1), ("ASSET2USDT", k2), ("ANCHOR0USDT", k0), ("DUST0USDT", k_flat())):
            write_jsonl_canonical(Path(d, "bybit_kline_5m", f"{fn}.jsonl"), arr)
        write_jsonl_canonical(Path(d, "bybit_funding", "ASSET1USDT.jsonl"), [{"ts_ms": ws + 160 * MS_5M + MS_5M // 2, "funding_rate_e8": 10_000, "inferred_interval_hours": 8}, {"ts_ms": ws + 201 * MS_5M, "funding_rate_e8": 10_000, "inferred_interval_hours": 8}])
        write_jsonl_canonical(Path(d, "bybit_funding", "ASSET2USDT.jsonl"), [{"ts_ms": ws + 201 * MS_5M, "funding_rate_e8": 10_000, "inferred_interval_hours": 8}])
        write_jsonl_canonical(Path(d, "bybit_funding", "ANCHOR0USDT.jsonl"), [{"ts_ms": ws + 211 * MS_5M, "funding_rate_e8": -10_000, "inferred_interval_hours": 8}])
        st = load_sim_datastore(d); ctx, cfg = build_btc_context(st), M6Config("TEST", 24, "BOTH", "TP_15_30", 0, 0, 200_000_000_000)
        sig = lambda sym, idx, side, ds: SimpleNamespace(symbol=sym, t_close_ms=ws + idx * MS_5M, side=side, delta_stop_e8=ds)
        ec, tc, s_list = {}, {}, [sig("ASSET1USDT", 10, 1, 2_000_000), sig("ASSET1USDT", 20, 1, 2_000_000), sig("ASSET1USDT", 160, 1, 2_000_000), sig("ASSET1USDT", 165, 1, 2_000_000), sig("ASSET2USDT", 30, -1, 2_000_000), sig("DUST0USDT", 10, 1, 2_000_000)]
        r1 = run_m6_simulation(st, ctx, s_list, cfg, ws, we, exec_cache=ec, traj_cache=tc)
        assert r1.max_abs_drift_e8 == 0 and r1.signals_skipped_dust == 1 and r1.signals_skipped_risk == 1 and len(r1.trades) == 4 and r1.normal_liquidations == 1
        assert r1.trades[0].leg1_reason == "STOP" and r1.trades[1].leg1_reason == "STOP" and r1.trades[2].leg1_reason == "TP1" and r1.trades[2].leg2_reason == "BE_STOP" and r1.trades[2].funding_e8 < 0 and r1.trades[3].leg1_reason == "LIQ"
        assert run_m6_simulation(st, ctx, s_list, cfg, ws, we, compute_mtm_and_g5=False, exec_cache=ec, traj_cache=tc).final_equity_e8 == r1.final_equity_e8
        assert run_m6_simulation(st, ctx, [sig("ASSET1USDT", 151, 1, 2_000_000)], cfg, ws, ws + 155 * MS_5M).trades[0].leg1_reason == "SPLIT_END" and run_m6_simulation(st, ctx, [sig("ASSET1USDT", 150, 1, 2_000_000)], cfg, ws, ws + 155 * MS_5M).trades[0].leg1_reason == "STOP"
        assert not run_m6_simulation(st, ctx, [sig("ASSET1USDT", 160, 1, 2_000_000)], M6Config("ONE", 24, "BOTH", "TP_15_30", 0, 0, 10_000_000_000), ws, we, compute_mtm_and_g5=False).trades[0].two_tranches
        r_ts = run_m6_simulation(st, ctx, [sig("ASSET2USDT", 200, 1, 5_000_000), sig("ANCHOR0USDT", 210, 1, 5_000_000), sig("ASSET1USDT", 350, 1, 5_000_000)], cfg, ws, we)
        assert r_ts.trades[0].leg1_reason == "TIME_POSTONLY" and r_ts.trades[1].leg1_reason == "TIME_TAKER" and r_ts.trades[1].funding_e8 > 0 and r_ts.trades[2].leg1_reason == "SPLIT_END"
        r_g5 = run_m6_simulation(st, ctx, [sig("ASSET1USDT", 200, 1, 5_000_000), sig("ASSET2USDT", 200, -1, 5_000_000)], cfg, ws, we)
        assert r_g5.trades[0].funding_e8 < 0 and r_g5.trades[1].funding_e8 == -r_g5.trades[0].funding_e8 and r_g5.squeeze_mdd_gross_e8 > r_g5.squeeze_mdd_dir_e8 and r_g5.squeeze_max_instant_loss_e8 > 0 and r_g5.max_abs_drift_e8 == 0
        write_text_lf(Path(tmp, "ok.txt"), "ok\n")
    print(json.dumps({"self_test": "PASS", "module": "m6_engine", "max_abs_drift_e8": 0}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for m6_engine self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV M6 execution engine")
    p.add_argument("--self-test", action="store_true", help="Run offline execution engine self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
