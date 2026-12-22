#!/usr/bin/env python3
"""Deterministic E8 portfolio simulation engine, TP anti-dust ladder, and G5 squeeze audit."""

from __future__ import annotations

import argparse, json, sys, tempfile
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from heapq import heappop, heappush
from pathlib import Path
from typing import Any

try:
    from v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import BtcContext, InstrumentSpec, MS_15M, MS_24H, MS_5M, Q3_START_MS, Q4_START_MS, SimDataStore, assert_zero_float_ast, build_btc_context, load_sim_datastore, quantize_qty_down, quantize_tick_down
except ImportError:
    from scripts.research.v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import BtcContext, InstrumentSpec, MS_15M, MS_24H, MS_5M, Q3_START_MS, Q4_START_MS, SimDataStore, assert_zero_float_ast, build_btc_context, load_sim_datastore, quantize_qty_down, quantize_tick_down

MIN_CLIP_E8, FEE_MAKER_NUM, FEE_TAKER_NUM, FEE_DEN, STOP_RISK_BUF_E8 = 1_000_000_000, 20, 55, 100_000, 305_000


@dataclass(slots=True)
class SimConfig:
    """Simulation configuration in pure integer / E8 units."""
    config_id: str; theta_pct: int; stop_policy: str; btc_filter: bool; slip_bps: int; initial_equity_e8: int


@dataclass(slots=True)
class TradeRecord:
    """Closed trade audit record with exact E8 PnL decomposition."""
    symbol: str; signal_ts_ms: int; entry_ts_ms: int; exit_ts_ms: int; entry_price_e8: int; init_stop_e8: int
    qty_entry_e8: int; notional_entry_e8: int; equity_before_e8: int; tp_tiers: int; tps_hit: int; exit_reason: str
    gross_pnl_e8: int; fees_e8: int; funding_pnl_e8: int; net_pnl_e8: int; liquidated: bool; btc_regime_30d: str


@dataclass(slots=True)
class SimResult:
    """Portfolio simulation output including MTM MDD, Q3/Q4 MDD, and G5 squeeze stress."""
    initial_equity_e8: int; final_equity_e8: int; net_pnl_e8: int; gross_pnl_e8: int; total_fees_e8: int
    total_funding_e8: int; max_abs_drift_e8: int; trades: list[TradeRecord]; mdd_e8: int; mdd_bull_q3_e8: int
    mdd_bear_q4_e8: int; squeeze_mdd_e8: int; squeeze_max_instant_loss_e8: int; squeeze_liquidations: int
    normal_liquidations: int; signals_received: int; signals_filled: int; signals_skipped_dust: int; signals_skipped_risk: int


@dataclass(slots=True)
class TrajectoryCache:
    """Reusable deterministic caches for 5m entry fills and custody trajectories."""
    entries: dict[Any, Any] = field(default_factory=dict); trajs: dict[Any, Any] = field(default_factory=dict)


def _tp_prices(entry_e8: int, r_dist: int, tick: int, tier: int) -> list[int]:
    p1 = quantize_tick_down(entry_e8 - r_dist, tick)
    if tier == 3:
        return [p1, quantize_tick_down(entry_e8 - 2 * r_dist, tick), quantize_tick_down(entry_e8 - div_round_half_even(7 * r_dist, 2), tick)]
    return [p1, quantize_tick_down(entry_e8 - 2 * r_dist, tick)] if tier == 2 else [quantize_tick_down(entry_e8 - div_round_half_even(3 * r_dist, 2), tick)]


def build_tp_ladder(qty_entry_e8: int, entry_e8: int, stop_e8: int, spec: InstrumentSpec) -> tuple[int, list[tuple[int, int]]]:
    """Build R5 anti-dust short TP ladder returning (tier_count, [(qty_e8, tp_price_e8), ...])."""
    r_dist = stop_e8 - entry_e8
    if r_dist <= 0 or qty_entry_e8 <= 0 or entry_e8 <= 0:
        return 0, []
    tick, step, min_q = spec.tick_size_e8, spec.qty_step_e8, spec.min_order_qty_e8
    _ok = lambda legs: all(q > 0 and q >= min_q and p > 0 and mul_e8(q, p) >= MIN_CLIP_E8 for q, p in legs)
    p1, p2, p3 = _tp_prices(entry_e8, r_dist, tick, 3)
    q1, q2 = quantize_qty_down(div_round_half_even(qty_entry_e8 * 40, 100), step), quantize_qty_down(div_round_half_even(qty_entry_e8 * 35, 100), step)
    legs3 = [(q1, p1), (q2, p2), (qty_entry_e8 - q1 - q2, p3)]
    if _ok(legs3):
        return 3, legs3
    q1 = quantize_qty_down(div_round_half_even(qty_entry_e8 * 50, 100), step)
    legs2 = [(q1, p1), (qty_entry_e8 - q1, p2)]
    if _ok(legs2):
        return 2, legs2
    legs1 = [(qty_entry_e8, _tp_prices(entry_e8, r_dist, tick, 1)[0])]
    return (1, legs1) if _ok(legs1) else (0, [])


def precompute_entry_fill(store: SimDataStore, sym: str, bar_ts_ms: int, t_close_ms: int, p_limit_e8: int, p_stop_e8: int, split_end_ms: int, cache: TrajectoryCache) -> tuple[int, int] | None:
    """Resolve and cache 5m entry fill (fill_idx, fill_ts_ms) or None across 6-bar TTL."""
    ekey = (sym, bar_ts_ms, p_limit_e8, p_stop_e8, split_end_ms)
    if ekey in cache.entries:
        return cache.entries[ekey]
    k5 = store.get_kline_5m(sym); ts5, hi5, n5 = k5.ts_ms, k5.high_e8, len(k5.ts_ms)
    k = k5.index_at(t_close_ms); k = bisect_left(ts5, t_close_ms) if k < 0 else k
    win_end, res = min(split_end_ms, t_close_ms + 6 * MS_5M), None
    while k < n5 and ts5[k] < win_end:
        if hi5[k] >= p_stop_e8:
            break
        if hi5[k] > p_limit_e8:
            res = (k, ts5[k]); break
        k += 1
    cache.entries[ekey] = res
    return res


def precompute_entry_and_trajectory(
    store: SimDataStore, sym: str, bar_ts_ms: int, t_close_ms: int, p_limit_e8: int, p_stop_e8: int,
    tier: int, stop_policy: str, slip_bps: int, split_end_ms: int, cache: TrajectoryCache | None = None,
) -> tuple[tuple[int, int] | None, list[tuple[Any, ...]]]:
    """Compute/fetch cached 5m entry fill and full custody trajectory for a short position."""
    tc = TrajectoryCache() if cache is None else cache
    fill = precompute_entry_fill(store, sym, bar_ts_ms, t_close_ms, p_limit_e8, p_stop_e8, split_end_ms, tc)
    if fill is None or tier <= 0:
        return fill, []
    fill_idx = fill[0]; tkey = (sym, fill_idx, p_limit_e8, p_stop_e8, tier, stop_policy, slip_bps, split_end_ms)
    if tkey in tc.trajs:
        return fill, tc.trajs[tkey]
    k5, mark, fund = store.get_kline_5m(sym), store.get_mark_15m(sym), store.get_funding(sym)
    ts5, op5, hi5, lo5, cl5, n5, tick = k5.ts_ms, k5.open_e8, k5.high_e8, k5.low_e8, k5.close_e8, len(k5.ts_ms), store.specs[sym].tick_size_e8
    tp_prices = _tp_prices(p_limit_e8, p_stop_e8 - p_limit_e8, tick, tier)
    p_liq, p_be = div_round_half_even(p_limit_e8 * 166_167, 100_000), quantize_tick_down(div_round_half_even(p_limit_e8 * 9_990, 10_000), tick)
    p_stop_cur, is_be, tp_idx, ts_limit, mark_eff = p_stop_e8, False, 0, 0, ((ts5[fill_idx] // MS_15M) + 1) * MS_15M
    fts, frate, nf, fidx = fund.ts_ms, fund.rate_e8, len(fund.ts_ms), bisect_right(fund.ts_ms, ts5[fill_idx])
    events: list[tuple[Any, ...]] = []; m, last_m = fill_idx + 1, fill_idx
    while m < n5 and ts5[m] < split_end_ms:
        t_bar = ts5[m]; last_m, ev_ts = m, t_bar + MS_5M
        while fidx < nf and fts[fidx] <= t_bar:
            f_ts = fts[fidx]; mi_p = mark.index_at(f_ts - MS_15M)
            m_px = mark.close_e8[mi_p] if mi_p >= 0 else (mark.open_e8[mi_c] if (mi_c := mark.index_at(f_ts)) >= 0 else op5[m])
            events.append(("FUND", ev_ts, m_px, frate[fidx])); fidx += 1
        ts_m15 = (t_bar // MS_15M) * MS_15M; mi = mark.index_at(ts_m15) if ts_m15 >= mark_eff else -1
        if hi5[m] >= p_stop_cur or (mi >= 0 and mark.high_e8[mi] >= p_stop_cur):
            liq = hi5[m] >= p_liq or (mi >= 0 and mark.high_e8[mi] >= p_liq)
            events.append(("STOP", ev_ts, div_round_half_even(p_stop_cur * (10_000 + slip_bps), 10_000), is_be, liq)); break
        while tp_idx < tier and lo5[m] < tp_prices[tp_idx]:
            events.append(("TP", ev_ts, tp_idx, tp_prices[tp_idx]))
            if tp_idx == 0 and stop_policy == "BE_TRAS_TP1" and tier >= 2:
                p_stop_cur, is_be, mark_eff = p_be, True, ts_m15 + MS_15M
            tp_idx += 1
        if tp_idx == tier:
            break
        held = m - fill_idx
        if held == 576:
            ts_limit = quantize_tick_down(cl5[m], tick)
        elif 577 <= held <= 579:
            if lo5[m] < ts_limit:
                events.append(("TS_MAKER", ev_ts, ts_limit)); break
            if held == 579:
                events.append(("TS_TAKER", ev_ts, div_round_half_even(cl5[m] * 10_025, 10_000))); break
        m += 1
    else:
        events.append(("MTM", split_end_ms, cl5[last_m]))
    tc.trajs[tkey] = events
    return fill, events


def _upd_dd(eq: int, peak: int, mdd: int) -> tuple[int, int]:
    return (eq, mdd) if eq > peak else (peak, max(mdd, div_e8(peak - eq, peak)) if peak > 0 else mdd)


def compute_mtm_and_squeeze_g5(store: SimDataStore, initial_equity_e8: int, trades: list[TradeRecord], ledger_events: list[tuple[Any, ...]], split_end_ms: int) -> tuple[int, int, int, int, int, int]:
    """Compute exact 5m MTM MDD, Q3/Q4 MDD, and G5 +25% short-squeeze metrics."""
    if not trades:
        return 0, 0, 0, 0, 0, 0
    merged: list[tuple[int, int]] = []
    for s, e in sorted((t.entry_ts_ms, max(t.entry_ts_ms, t.exit_ts_ms - MS_5M)) for t in trades):
        if merged and s <= merged[-1][1] + MS_5M:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    ledger_events.sort(key=lambda x: (x[0], x[1]))
    ev_idx, n_ev, realized_eq, peak_eq, last_eq = 0, len(ledger_events), initial_equity_e8, initial_equity_e8, initial_equity_e8
    peak_q3 = peak_q4 = None; mdd_e8 = mdd_q3 = mdd_q4 = sq_mdd = sq_loss = 0
    active: dict[int, list[Any]] = {}; last_cl: dict[str, int] = {}; liq_ids: set[int] = set()
    def _apply(ev: tuple[Any, ...]) -> None:
        nonlocal realized_eq
        kind = ev[2]
        if kind == "OPEN":
            realized_eq += ev[7]; active[ev[3]] = [ev[4], ev[5], ev[6], div_round_half_even(ev[5] * 166_167, 100_000)]
        elif kind == "TP":
            realized_eq += ev[5]
            if ev[3] in active:
                active[ev[3]][2] -= ev[4]
        else:
            realized_eq += ev[4]
            if kind == "CLOSE":
                active.pop(ev[3], None)
    for iv_s, iv_e in merged:
        t_bar = iv_s
        while t_bar <= iv_e:
            t_snap = min(split_end_ms, t_bar + MS_5M)
            while ev_idx < n_ev and ledger_events[ev_idx][0] <= t_snap:
                _apply(ledger_events[ev_idx]); ev_idx += 1
            unrl = sh_unrl = 0
            for pid, (sym, p_ent, q_rem, p_liq) in active.items():
                k5 = store.get_kline_5m(sym); bi = k5.index_at(t_bar)
                c5 = k5.close_e8[bi] if bi >= 0 else last_cl.get(sym, p_ent); last_cl[sym] = c5
                unrl += mul_e8(q_rem, p_ent - c5)
                p_sh = div_round_half_even(c5 * 125, 100); p_fl = div_round_half_even(p_sh * 10_050, 10_000)
                sh_unrl += mul_e8(q_rem, p_ent - p_fl) - div_round_half_even(mul_e8(q_rem, p_fl) * FEE_TAKER_NUM, FEE_DEN)
                if p_sh >= p_liq:
                    liq_ids.add(pid)
            mtm_eq, sh_eq = realized_eq + unrl, realized_eq + sh_unrl
            peak_eq, mdd_e8 = _upd_dd(mtm_eq, peak_eq, mdd_e8)
            if Q3_START_MS <= t_bar < Q4_START_MS:
                peak_q3, mdd_q3 = _upd_dd(mtm_eq, last_eq if peak_q3 is None else peak_q3, mdd_q3)
            elif Q4_START_MS <= t_bar < split_end_ms:
                peak_q4, mdd_q4 = _upd_dd(mtm_eq, last_eq if peak_q4 is None else peak_q4, mdd_q4)
            if peak_eq > 0 and sh_eq < peak_eq:
                sq_mdd = max(sq_mdd, div_e8(peak_eq - sh_eq, peak_eq))
            if mtm_eq > 0 and sh_eq < mtm_eq:
                sq_loss = max(sq_loss, div_e8(mtm_eq - sh_eq, mtm_eq))
            last_eq = mtm_eq; t_bar += MS_5M
    while ev_idx < n_ev:
        _apply(ledger_events[ev_idx]); ev_idx += 1
        peak_eq, mdd_e8 = _upd_dd(realized_eq, peak_eq, mdd_e8); sq_mdd = max(sq_mdd, mdd_e8)
    return mdd_e8, mdd_q3, mdd_q4, sq_mdd, sq_loss, len(liq_ids)


def run_portfolio_simulation(
    store: SimDataStore, btc_ctx: BtcContext, signals: list[Any], cfg: SimConfig, split_start_ms: int, split_end_ms: int,
    *, compute_mtm_and_g5: bool = True, traj_cache: TrajectoryCache | None = None,
) -> SimResult:
    """Run exact event-driven E8 portfolio replay over [split_start_ms, split_end_ms)."""
    tc = TrajectoryCache() if traj_cache is None else traj_cache
    elig = sorted((s for s in signals if split_start_ms <= s.bar_ts_ms < split_end_ms and s.symbol in store.specs), key=lambda s: (s.t_close_ms, s.symbol, s.bar_ts_ms))
    heap: list[tuple[int, int, int, str, Any]] = []
    for seq, sig in enumerate(elig, 1):
        heappush(heap, (sig.t_close_ms, 2, seq, "SIGNAL", sig))
    seq = len(elig); w_eq, open_pos, pending_syms, cooldown_until = cfg.initial_equity_e8, {}, set(), {}
    trades: list[TradeRecord] = []; ledger: list[tuple[Any, ...]] = []
    sig_recv, sig_filled, sig_dust, sig_risk, pos_seq, led_seq = len(elig), 0, 0, 0, 0, 0
    def _close(sym: str, pos: dict[str, Any], ts: int, reason: str, liq: bool) -> None:
        open_pos.pop(sym, None)
        trades.append(TradeRecord(sym, pos["sig_ts"], pos["ent_ts"], ts, pos["p_ent"], pos["p_stp"], pos["qty_ent"], pos["not_ent"], pos["eq_bef"], pos["tier"], pos["tps_hit"], reason, pos["gross"], pos["fees"], pos["fund"], pos["gross"] - pos["fees"] + pos["fund"], liq, pos["regime"]))
    while heap:
        ev_ts, _, _, kind, pl = heappop(heap)
        if kind == "SIGNAL":
            sym = pl.symbol
            if (cfg.btc_filter and btc_ctx.is_blocked(pl.bar_ts_ms)) or len(open_pos) >= 3 or sym in open_pos or sym in pending_syms or ev_ts < cooldown_until.get(sym, 0):
                sig_risk += 1; continue
            fill = precompute_entry_fill(store, sym, pl.bar_ts_ms, pl.t_close_ms, pl.p_limit_e8, pl.p_stop_e8, split_end_ms, tc)
            pending_syms.add(sym); seq += 1
            heappush(heap, (min(split_end_ms, pl.t_close_ms + 6 * MS_5M), 1, seq, "EXPIRE_PENDING", sym) if fill is None else (fill[1], 1, seq, "FILL_ATTEMPT", (pl, fill[0], fill[1])))
        elif kind == "EXPIRE_PENDING":
            pending_syms.discard(pl)
        elif kind == "FILL_ATTEMPT":
            sig, _, fill_ts = pl; sym = sig.symbol; pending_syms.discard(sym)
            spec, p_ent, p_stp = store.specs[sym], sig.p_limit_e8, sig.p_stop_e8
            l_ind, l_gross = div_round_half_even(w_eq * 20, 100), div_round_half_even(w_eq * 45, 100)
            gross_avail, denom = max(0, l_gross - sum(p["open_n"] for p in open_pos.values())), sig.delta_stop_e8 + STOP_RISK_BUF_E8
            if len(open_pos) >= 3 or sym in open_pos or ev_ts < cooldown_until.get(sym, 0) or w_eq <= 0 or gross_avail <= 0 or p_ent <= 0 or p_stp <= p_ent or denom <= 0:
                sig_risk += 1; continue
            n_target = min(l_ind, gross_avail, div_e8(div_round_half_even(w_eq, 100), denom))
            qty = quantize_qty_down(div_e8(n_target, p_ent), spec.qty_step_e8); notional = mul_e8(qty, p_ent)
            tier, tp_legs = build_tp_ladder(qty, p_ent, p_stp, spec)
            if qty < spec.min_order_qty_e8 or notional < spec.min_notional_e8 or tier == 0:
                sig_dust += 1; continue
            eq_bef, entry_fee = w_eq, div_round_half_even(notional * FEE_MAKER_NUM, FEE_DEN)
            w_eq -= entry_fee; sig_filled += 1; pos_seq += 1; led_seq += 1
            ledger.append((min(split_end_ms, fill_ts + MS_5M), led_seq, "OPEN", pos_seq, sym, p_ent, qty, -entry_fee))
            open_pos[sym] = {"id": pos_seq, "sig_ts": sig.bar_ts_ms, "ent_ts": fill_ts, "p_ent": p_ent, "p_stp": p_stp, "qty_ent": qty, "qty_rem": qty, "not_ent": notional, "open_n": notional, "eq_bef": eq_bef, "tier": tier, "tp_legs": tp_legs, "tps_hit": 0, "gross": 0, "fees": entry_fee, "fund": 0, "regime": btc_ctx.regime_30d(fill_ts)}
            _, traj = precompute_entry_and_trajectory(store, sym, sig.bar_ts_ms, sig.t_close_ms, p_ent, p_stp, tier, cfg.stop_policy, cfg.slip_bps, split_end_ms, tc)
            for tev in traj:
                seq += 1; heappush(heap, (tev[1], 0, seq, tev[0], (sym, pos_seq, tev)))
        else:
            sym, pid, tev = pl; pos = open_pos.get(sym)
            if pos is None or pos["id"] != pid:
                continue
            led_seq += 1
            if kind == "FUND":
                fpnl = mul_e8(mul_e8(pos["qty_rem"], tev[2]), tev[3]); w_eq += fpnl; pos["fund"] += fpnl
                ledger.append((ev_ts, led_seq, "FUND", pid, fpnl))
            elif kind == "TP":
                q_leg, p_tp = pos["tp_legs"][tev[2]]
                gross, fee = mul_e8(q_leg, pos["p_ent"] - p_tp), div_round_half_even(mul_e8(q_leg, p_tp) * FEE_MAKER_NUM, FEE_DEN)
                w_eq += gross - fee; pos["gross"] += gross; pos["fees"] += fee; pos["qty_rem"] -= q_leg; pos["open_n"] = mul_e8(pos["qty_rem"], pos["p_ent"]); pos["tps_hit"] += 1
                if pos["qty_rem"] <= 0:
                    ledger.append((ev_ts, led_seq, "CLOSE", pid, gross - fee)); _close(sym, pos, ev_ts, "TP_ALL", False)
                else:
                    ledger.append((ev_ts, led_seq, "TP", pid, q_leg, gross - fee))
            else:
                q_rem, p_exit = pos["qty_rem"], tev[2]; gross = mul_e8(q_rem, pos["p_ent"] - p_exit)
                f_num = 0 if kind == "MTM" else (FEE_MAKER_NUM if kind == "TS_MAKER" else FEE_TAKER_NUM)
                fee = 0 if f_num == 0 else div_round_half_even(mul_e8(q_rem, p_exit) * f_num, FEE_DEN)
                w_eq += gross - fee; pos["gross"] += gross; pos["fees"] += fee
                is_be, liq = (bool(tev[3]), bool(tev[4])) if kind == "STOP" else (False, False)
                if kind == "STOP" and not is_be:
                    cooldown_until[sym] = ev_ts + MS_24H
                ledger.append((ev_ts, led_seq, "CLOSE", pid, gross - fee))
                _close(sym, pos, ev_ts, ("BE_STOP" if is_be else "STOP") if kind == "STOP" else kind, liq)
    gross_tot, fees_tot, fund_tot = sum(t.gross_pnl_e8 for t in trades), sum(t.fees_e8 for t in trades), sum(t.funding_pnl_e8 for t in trades)
    drift = abs(w_eq - (cfg.initial_equity_e8 + sum(t.net_pnl_e8 for t in trades)))
    mdd, mdd_q3, mdd_q4, sq_mdd, sq_loss, sq_liq = compute_mtm_and_squeeze_g5(store, cfg.initial_equity_e8, trades, ledger, split_end_ms) if compute_mtm_and_g5 else (0, 0, 0, 0, 0, 0)
    return SimResult(cfg.initial_equity_e8, w_eq, w_eq - cfg.initial_equity_e8, gross_tot, fees_tot, fund_tot, drift, trades, mdd, mdd_q3, mdd_q4, sq_mdd, sq_loss, sq_liq, sum(1 for t in trades if t.liquidated), sig_recv, sig_filled, sig_dust, sig_risk)


@dataclass(slots=True)
class _MockSig:
    symbol: str; bar_ts_ms: int; t_close_ms: int; p_limit_e8: int; p_stop_e8: int; delta_stop_e8: int


def _run_self_test() -> int:
    """Verify tie-break, funding signs, BE stop, R5 anti-dust, 48h TS, G5 <=12%/0 liq, drift==0, AST."""
    assert_zero_float_ast(__file__)
    assert len(Path(__file__).read_text(encoding="utf-8").splitlines()) <= 350
    with tempfile.TemporaryDirectory() as tmp:
        d, ws, n_bars = Path(tmp), Q3_START_MS, 620; we, syms = ws + n_bars * MS_5M, ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT")
        write_json_canonical(Path(d, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": s} for s in syms]})
        write_json_canonical(Path(d, "census", "bybit_instruments_snapshot.json"), {"instruments": [{"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": "5"}} for s in syms]})
        def _wsym(sym: str, o5: list[tuple[int, int, int, int, int]], m15: list[tuple[int, int, int, int, int]], fr: list[dict[str, Any]]) -> None:
            write_jsonl_canonical(Path(d, "bybit_kline_5m", f"{sym}.jsonl"), [{"ts_ms": t, "open_e8": o, "high_e8": h, "low_e8": l, "close_e8": c} for t, o, h, l, c in o5])
            write_jsonl_canonical(Path(d, "bybit_mark_15m", f"{sym}.jsonl"), [{"ts_ms": t, "open_e8": o, "high_e8": h, "low_e8": l, "close_e8": c} for t, o, h, l, c in m15])
            write_jsonl_canonical(Path(d, "bybit_kline_15m", f"{sym}.jsonl"), [{"ts_ms": t, "open_e8": o, "high_e8": h, "low_e8": l, "close_e8": c, "volume_e8": E8, "turnover_e8": 100 * E8} for t, o, h, l, c in m15])
            write_jsonl_canonical(Path(d, "binance_1h", f"{sym}.jsonl"), [{"ts_ms": ws, "close_e8": 100 * E8, "quote_volume_e8": E8, "taker_buy_quote_volume_e8": 50_000_000, "taker_buy_share_e8": 50_000_000}])
            write_jsonl_canonical(Path(d, "bybit_funding", f"{sym}.jsonl"), fr)
        flat5 = [(ws + i * MS_5M, 100 * E8, 100 * E8, 100 * E8, 100 * E8) for i in range(n_bars)]
        flat15 = [(ws + i * MS_15M, 100 * E8, 100 * E8, 100 * E8, 100 * E8) for i in range(n_bars // 3 + 2)]
        anc15 = list(flat15); anc15[6] = (ws + 6 * MS_15M, 100 * E8, 102 * E8, 100 * E8, 102 * E8); _wsym("ANCHOR0USDT", flat5, anc15, [])
        a1, m1, a2, m2, a3 = list(flat5), list(flat15), list(flat5), list(flat15), list(flat5)
        m1[4] = (ws + 4 * MS_15M, 100 * E8, 102 * E8, 94 * E8, 95 * E8); m2[1] = (ws + MS_15M, 100 * E8, 200 * E8, 100 * E8, 100 * E8)
        a1[3], a1[4], a1[12], a1[13] = (ws + 3 * MS_5M, 100 * E8, 101 * E8, 100 * E8, 100 * E8), (ws + 4 * MS_5M, 100 * E8, 106 * E8, 90 * E8, 95 * E8), (ws + 12 * MS_5M, 100 * E8, 101 * E8, 100 * E8, 100 * E8), (ws + 13 * MS_5M, 100 * E8, 100 * E8, 94 * E8, 95 * E8)
        a1[14], a1[15], a1[21], a1[22] = (ws + 14 * MS_5M, 95 * E8, 96 * E8, 95 * E8, 95 * E8), (ws + 15 * MS_5M, 95 * E8, 100 * E8, 95 * E8, 100 * E8), (ws + 21 * MS_5M, 100 * E8, 101 * E8, 100 * E8, 100 * E8), (ws + 22 * MS_5M, 100 * E8, 100 * E8, 80 * E8, 80 * E8)
        _wsym("ASSET1USDT", a1, m1, [{"ts_ms": ws + 4 * MS_5M, "funding_rate_e8": 100_000, "inferred_interval_hours": 8}, {"ts_ms": ws + 15 * MS_5M, "funding_rate_e8": -50_000, "inferred_interval_hours": 8}])
        a2[3], a2[580], a3[3] = (ws + 3 * MS_5M, 100 * E8, 101 * E8, 100 * E8, 100 * E8), (ws + 580 * MS_5M, 100 * E8, 100 * E8, 99 * E8, 100 * E8), (ws + 3 * MS_5M, 100 * E8, 101 * E8, 100 * E8, 100 * E8)
        _wsym("ASSET2USDT", a2, m2, []); _wsym("ASSET3USDT", a3, flat15, [])
        st, cache = load_sim_datastore(d), TrajectoryCache(); ctx, spec = build_btc_context(st), st.specs["ASSET1USDT"]
        assert build_tp_ladder(37 * 1_000_000, 100 * E8, 105 * E8, spec)[0] == 2 and build_tp_ladder(18 * 1_000_000, 100 * E8, 110 * E8, spec)[0] == 1
        assert build_tp_ladder(10 * 1_000_000, 100 * E8, 120 * E8, spec)[0] == 0 and build_tp_ladder(377 * 1_000_000, 100 * E8, 105 * E8, spec)[0] == 3
        c_big, c_sm = SimConfig("big", 20, "BE_TRAS_TP1", False, 15, 2000 * E8), SimConfig("sm", 20, "BE_TRAS_TP1", False, 15, 200 * E8)
        s_tie, s_be, s_post = _MockSig("ASSET1USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000), _MockSig("ASSET1USDT", ws + 9 * MS_5M, ws + 12 * MS_5M, 100 * E8, 105 * E8, 5_000_000), _MockSig("ASSET1USDT", ws + 18 * MS_5M, ws + 21 * MS_5M, 100 * E8, 105 * E8, 5_000_000)
        r_tie = run_portfolio_simulation(st, ctx, [s_tie, s_be], c_big, ws, we, traj_cache=cache)
        assert len(r_tie.trades) == 1 and r_tie.trades[0].exit_reason == "STOP" and r_tie.trades[0].tps_hit == 0 and r_tie.trades[0].funding_pnl_e8 > 0 and r_tie.signals_skipped_risk == 1 and r_tie.max_abs_drift_e8 == 0
        r_be = run_portfolio_simulation(st, ctx, [s_be, s_post], c_big, ws, we, traj_cache=cache)
        assert len(r_be.trades) == 2 and r_be.trades[0].exit_reason == "BE_STOP" and r_be.trades[0].tps_hit == 1 and r_be.trades[0].funding_pnl_e8 < 0 and r_be.trades[1].exit_reason == "TP_ALL" and r_be.max_abs_drift_e8 == 0
        r_btc = run_portfolio_simulation(st, ctx, [s_post], SimConfig("bf", 20, "BE_TRAS_TP1", True, 15, 2000 * E8), ws, we, traj_cache=cache)
        assert len(r_btc.trades) == 0 and r_btc.signals_skipped_risk == 1 and r_btc.max_abs_drift_e8 == 0
        r_ts = run_portfolio_simulation(st, ctx, [_MockSig("ASSET2USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000), _MockSig("ASSET3USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000), s_tie], c_big, ws, we, traj_cache=cache)
        reasons = {t.symbol: t.exit_reason for t in r_ts.trades}
        assert reasons["ASSET2USDT"] == "TS_MAKER" and reasons["ASSET3USDT"] == "TS_TAKER" and r_ts.max_abs_drift_e8 == 0
        assert r_ts.squeeze_max_instant_loss_e8 <= 12_000_000 and r_ts.squeeze_mdd_e8 <= 12_000_000 and r_ts.squeeze_liquidations == 0 and r_ts.normal_liquidations == 0 and r_ts.mdd_bull_q3_e8 > 0
        r_sm = run_portfolio_simulation(st, ctx, [_MockSig("ASSET2USDT", ws, ws + 3 * MS_5M, 100 * E8, 105 * E8, 5_000_000), _MockSig("ASSET3USDT", ws, ws + 3 * MS_5M, 100 * E8, 125 * E8, 25_000_000)], c_sm, ws, we, traj_cache=cache)
        assert len(r_sm.trades) == 1 and r_sm.trades[0].tp_tiers == 2 and r_sm.signals_skipped_dust == 1 and r_sm.max_abs_drift_e8 == 0
    print(json.dumps({"self_test": "PASS", "module": "v6uv_sim_engine", "max_abs_drift_e8": 0}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_sim_engine self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV E8 portfolio simulation engine")
    p.add_argument("--self-test", action="store_true", help="Run offline engine self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
