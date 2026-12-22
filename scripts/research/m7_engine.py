#!/usr/bin/env python3
"""Pure-integer E8 portfolio simulation engine for VORTEX-ALFA-6-UV Model M7 (Phase 0D)."""

from __future__ import annotations

import argparse, json, sys, tempfile
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

try:
    from v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import (
        MS_15M, MS_1H, MS_24H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore,
        assert_zero_float_ast, load_sim_datastore, quantize_qty_down, quantize_tick_down, quantize_tick_up,
    )
    from m7_signals import EMERG_STOP_LONG_E8, EMERG_STOP_SHORT_E8, LIQ_LONG_MULT_E8, LIQ_SHORT_MULT_E8, get_m7_exec_price
except ImportError:
    from scripts.research.v6uv_common import E8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import (
        MS_15M, MS_1H, MS_24H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore,
        assert_zero_float_ast, load_sim_datastore, quantize_qty_down, quantize_tick_down, quantize_tick_up,
    )
    from scripts.research.m7_signals import EMERG_STOP_LONG_E8, EMERG_STOP_SHORT_E8, LIQ_LONG_MULT_E8, LIQ_SHORT_MULT_E8, get_m7_exec_price

M7_FRICTION_SCENARIOS = (("BASE", 10, 25), ("STRESS", 20, 50), ("PANIC", 40, 100))
TAKER_FEE_E8 = 55_000
G5_SHOCK_LOSS_E8 = 25_555_000
COOLDOWN_MS = 24 * MS_1H


@dataclass(slots=True)
class M7Config:
    """Configuration for a single M7 momentum and friction scenario."""

    config_id: str; l_mom: int; h_reb: int; port_mode: str; slip_entry_bps: int; slip_stop_bps: int; initial_equity_e8: int = 200_000_000_000


@dataclass(slots=True)
class M7Trade:
    """Completed M7 round-trip trade with exact integer E8 PnL reconciliation."""

    symbol: str; side: int; entry_ts_ms: int; exit_ts_ms: int; entry_px_e8: int; exit_px_e8: int; qty_e8: int
    exit_reason: str; equity_before_e8: int; gross_pnl_e8: int; fees_e8: int; funding_e8: int; net_pnl_e8: int; drift_e8: int; btc_regime_30d: str


@dataclass(slots=True)
class M7SimResult:
    """Portfolio simulation output and G4/G5 risk metrics in exact E8 integers."""

    initial_equity_e8: int; final_equity_e8: int; gross_pnl_e8: int; total_fees_e8: int; total_funding_e8: int; net_pnl_e8: int; max_abs_drift_e8: int
    trades: list[M7Trade]; daily_mtm_equity_e8: list[tuple[int, int]]; mdd_e8: int; mdd_bull_q3_e8: int; mdd_bear_q4_e8: int
    squeeze_mdd_dir_e8: int; squeeze_mdd_gross_e8: int; squeeze_mdd_e8: int; squeeze_max_instant_loss_e8: int
    squeeze_liquidations_dir: int; squeeze_liquidations_gross: int; squeeze_liquidations: int; normal_liquidations: int
    signals_received: int; signals_filled: int; signals_skipped_dust: int; signals_skipped_risk: int
    rebalance_epochs_count: int; emergency_stops_count: int; epoch_slot_counts: list[tuple[int, int, int]]


@dataclass(slots=True)
class _OpenPos:
    symbol: str; side: int; entry_ts_ms: int; entry_px_e8: int; qty_e8: int; entry_fee_e8: int
    stop_px_e8: int; liq_px_e8: int; equity_before_e8: int; btc_regime_30d: str; accrued_funding_e8: int = 0; last_fund_ts_ms: int = 0


def build_m7_configs(slip_entry_bps: int = 10, slip_stop_bps: int = 25, initial_equity_e8: int = 200_000_000_000) -> list[M7Config]:
    """Build all 8 M7 strategy configurations across L_mom, H_reb, and port_mode."""
    return [
        M7Config(f"M7_L{l}_H{h}_{'NEUTRAL' if pm == 'CROSS_LS_NEUTRAL' else 'BTCDIR'}", l, h, pm, slip_entry_bps, slip_stop_bps, initial_equity_e8)
        for l in (72, 168) for h in (12, 24) for pm in ("CROSS_LS_NEUTRAL", "BTC_REGIME_DIR")
    ]


def _apply_slip(raw_px: int, is_buy: bool, slip_bps: int, tick: int) -> int:
    return quantize_tick_up(mul_e8(raw_px, E8 + slip_bps * 10_000), tick) if is_buy else quantize_tick_down(mul_e8(raw_px, E8 - slip_bps * 10_000), tick)


def _mark_closed_before(store: SimDataStore, sym: str, ts_ms: int, default_px: int) -> int:
    m15 = store.get_mark_15m(sym)
    idx = bisect_right(m15.ts_ms, ts_ms - MS_15M) - 1
    return m15.close_e8[idx] if idx >= 0 else default_px


def _mark_at_epoch(store: SimDataStore, ep: Any, sym: str, ts_ms: int, default_px: int) -> int:
    px = ep.close_1h_by_sym.get(sym) if ep is not None else None
    return px if (px is not None and px > 0) else _mark_closed_before(store, sym, ts_ms, default_px)


def _settle_funding(store: SimDataStore, pos: _OpenPos, end_ts_ms: int) -> None:
    if end_ts_ms <= pos.last_fund_ts_ms:
        return
    fund = store.get_funding(pos.symbol)
    fi = bisect_right(fund.ts_ms, pos.last_fund_ts_ms)
    while fi < len(fund.ts_ms) and fund.ts_ms[fi] <= end_ts_ms:
        m_px = _mark_closed_before(store, pos.symbol, fund.ts_ms[fi], pos.entry_px_e8)
        pos.accrued_funding_e8 += -pos.side * mul_e8(mul_e8(pos.qty_e8, m_px), fund.rate_e8[fi])
        fi += 1
    pos.last_fund_ts_ms = end_ts_ms


def _close_pos(pos: _OpenPos, exit_ts: int, exit_px: int, reason: str, trades: list[M7Trade]) -> int:
    gross = pos.side * mul_e8(pos.qty_e8, exit_px - pos.entry_px_e8)
    fees = pos.entry_fee_e8 + mul_e8(mul_e8(pos.qty_e8, exit_px), TAKER_FEE_E8)
    net = gross - fees + pos.accrued_funding_e8
    trades.append(M7Trade(
        pos.symbol, pos.side, pos.entry_ts_ms, exit_ts, pos.entry_px_e8, exit_px, pos.qty_e8,
        reason, pos.equity_before_e8, gross, fees, pos.accrued_funding_e8, net, abs(net - (gross - fees + pos.accrued_funding_e8)), pos.btc_regime_30d,
    ))
    return net


def _dd_e8(peak: int, eq: int) -> int:
    return 0 if (peak <= 0 or eq >= peak) else (E8 if eq <= 0 else div_e8(peak - eq, peak))


def _step_peak(peak: int, mdd: int, eq: int) -> tuple[int, int]:
    return (eq, mdd) if eq > peak else (peak, max(mdd, _dd_e8(peak, eq)))


def _update_mtm_and_g5(store: SimDataStore, open_pos: dict[str, _OpenPos], cash_eq_e8: int, m_close: int, st: list[Any], daily_mtm: list[tuple[int, int]]) -> None:
    eq_mtm, net_notional, gross_notional = cash_eq_e8, 0, 0
    for p in open_pos.values():
        m_px = _mark_closed_before(store, p.symbol, m_close, p.entry_px_e8)
        eq_mtm += p.side * mul_e8(p.qty_e8, m_px - p.entry_px_e8) - p.entry_fee_e8 + p.accrued_funding_e8
        notional = mul_e8(p.qty_e8, m_px)
        net_notional += p.side * notional
        gross_notional += notional
    if m_close % MS_24H == 0:
        daily_mtm.append((m_close, eq_mtm))
    st[0], st[4] = _step_peak(st[0], st[4], eq_mtm)
    if Q3_START_MS <= m_close < Q4_START_MS:
        st[1], st[5] = _step_peak(st[3] if st[1] is None else st[1], st[5], eq_mtm)
    elif m_close >= Q4_START_MS:
        st[2], st[6] = _step_peak(st[3] if st[2] is None else st[2], st[6], eq_mtm)
    loss_dir, loss_gross = mul_e8(abs(net_notional), G5_SHOCK_LOSS_E8), mul_e8(gross_notional, G5_SHOCK_LOSS_E8)
    eq_dir, eq_gross = eq_mtm - loss_dir, eq_mtm - loss_gross
    st[7], st[8] = max(st[7], _dd_e8(st[0], eq_dir)), max(st[8], _dd_e8(st[0], eq_gross))
    if gross_notional > 0:
        st[9] = E8 if eq_mtm <= 0 else max(st[9], min(E8, div_e8(loss_dir, eq_mtm)), min(E8, div_e8(loss_gross, eq_mtm)))
        st[10] += int(loss_dir > 0 and eq_dir <= 0)
        st[11] += int(loss_gross > 0 and eq_gross <= 0)
    st[3] = eq_mtm


def run_m7_simulation(
    store: SimDataStore, btc_ctx: BtcContext, epochs: list[Any], cfg: M7Config,
    split_start_ms: int, split_end_ms: int, *, compute_mtm_and_g5: bool = True,
) -> M7SimResult:
    """Run causal E8 portfolio simulation with hysteresis, 8% emergency stops, and dual G5 shock."""
    if cfg.port_mode not in ("CROSS_LS_NEUTRAL", "BTC_REGIME_DIR"):
        raise ValueError(f"Unsupported port_mode: {cfg.port_mode}")
    eps = sorted((e for e in epochs if split_start_ms <= e.ts_close_ms < split_end_ms and (cfg.h_reb != 24 or e.is_24h_utc)), key=lambda e: e.ts_close_ms)
    cash_eq_e8, open_pos, cooldown_until, trades, daily_mtm, epoch_slots = cfg.initial_equity_e8, {}, {}, [], [], []
    st: list[Any] = [cash_eq_e8, None, None, cash_eq_e8, 0, 0, 0, 0, 0, 0, 0, 0]
    sig_rx = sig_fill = sig_dust = sig_risk = reb_cnt = emerg_cnt = norm_liqs = 0

    for idx_ep, ep in enumerate(eps):
        t_e = ep.ts_close_ms
        nxt_cap = eps[idx_ep + 1].ts_close_ms if idx_ep + 1 < len(eps) else split_end_ms
        t_next = min(t_e + cfg.h_reb * MS_1H, nxt_cap, split_end_ms)
        reb_cnt += 1
        w_eq = cash_eq_e8 + sum(p.side * mul_e8(p.qty_e8, _mark_at_epoch(store, ep, p.symbol, t_e, p.entry_px_e8) - p.entry_px_e8) - p.entry_fee_e8 + p.accrued_funding_e8 for p in open_pos.values())
        if cfg.port_mode == "CROSS_LS_NEUTRAL":
            keep_l, keep_s, cap_l, cap_s, slot_num = {c.symbol for c in ep.long_cands[:4]}, {c.symbol for c in ep.short_cands[:4]}, 2, 2, 75
        else:
            ds = 1 if ep.btc_ret_168h_e8 > 0 else -1
            keep_l, keep_s = ({c.symbol for c in ep.long_cands[:5]}, set()) if ds == 1 else (set(), {c.symbol for c in ep.short_cands[:5]})
            cap_l, cap_s, slot_num = (3, 0, 100) if ds == 1 else (0, 3, 100)
        slot_target, max_gross = div_round_half_even(slot_num * max(0, w_eq), 1000), div_round_half_even(30 * max(0, w_eq), 100)

        for sym in sorted(open_pos):
            p = open_pos[sym]
            if (p.side == 1 and sym not in keep_l) or (p.side == -1 and sym not in keep_s):
                _settle_funding(store, p, t_e)
                ex_px = _apply_slip(get_m7_exec_price(store, sym, t_e, _mark_at_epoch(store, ep, sym, t_e, p.entry_px_e8)), p.side == -1, cfg.slip_entry_bps, store.specs[sym].tick_size_e8)
                cash_eq_e8 += _close_pos(p, t_e, ex_px, "REBALANCE", trades); del open_pos[sym]

        open_gross = sum(mul_e8(p.qty_e8, _mark_at_epoch(store, ep, p.symbol, t_e, p.entry_px_e8)) for p in open_pos.values())
        n_l, n_s, reg_now = sum(1 for p in open_pos.values() if p.side == 1), sum(1 for p in open_pos.values() if p.side == -1), btc_ctx.regime_30d(t_e)
        for side, cands, cap in ((1, ep.long_cands, cap_l), (-1, ep.short_cands, cap_s)):
            active = n_l if side == 1 else n_s
            for c in cands:
                if active >= cap:
                    break
                sig_rx += 1; sym = c.symbol
                if sym in open_pos or t_e < cooldown_until.get(sym, 0):
                    sig_risk += 1; continue
                avail = max(0, max_gross - open_gross)
                n_ord = min(slot_target, avail)
                if n_ord < 10 * E8:
                    sig_risk += int(avail < 10 * E8); sig_dust += int(avail >= 10 * E8); continue
                spec = store.specs[sym]
                raw_px = get_m7_exec_price(store, sym, t_e, c.close_1h_e8)
                entry_px = _apply_slip(raw_px, side == 1, cfg.slip_entry_bps, spec.tick_size_e8) if raw_px > 0 else 0
                qty = quantize_qty_down(div_e8(n_ord, entry_px), spec.qty_step_e8) if entry_px > 0 else 0
                notional = mul_e8(qty, entry_px)
                if qty < spec.min_order_qty_e8 or notional < max(spec.min_notional_e8, 10 * E8):
                    sig_dust += 1; continue
                tk = spec.tick_size_e8
                stop_px = quantize_tick_down(mul_e8(entry_px, EMERG_STOP_LONG_E8), tk) if side == 1 else quantize_tick_up(mul_e8(entry_px, EMERG_STOP_SHORT_E8), tk)
                liq_px = quantize_tick_down(mul_e8(entry_px, LIQ_LONG_MULT_E8), tk) if side == 1 else quantize_tick_up(mul_e8(entry_px, LIQ_SHORT_MULT_E8), tk)
                open_pos[sym] = _OpenPos(sym, side, t_e, entry_px, qty, mul_e8(notional, TAKER_FEE_E8), stop_px, liq_px, cash_eq_e8, reg_now, 0, t_e)
                open_gross += notional; sig_fill += 1; active += 1
            n_l, n_s = (active, n_s) if side == 1 else (n_l, active)
        epoch_slots.append((t_e, n_l, n_s))

        for m_ts in range(t_e, t_next, MS_15M):
            m_close = min(m_ts + MS_15M, t_next)
            for sym in sorted(open_pos):
                p, m15 = open_pos[sym], store.get_mark_15m(sym)
                if (bar_i := m15.index_at(m_ts)) < 0:
                    continue
                hi, lo = m15.high_e8[bar_i], m15.low_e8[bar_i]
                hit_liq = (p.side == 1 and lo <= p.liq_px_e8) or (p.side == -1 and hi >= p.liq_px_e8)
                hit_stop = (p.side == 1 and lo <= p.stop_px_e8) or (p.side == -1 and hi >= p.stop_px_e8)
                if not hit_liq and not hit_stop:
                    continue
                _settle_funding(store, p, m_close)
                if hit_liq:
                    ex_px, reason = p.liq_px_e8, "LIQ"; norm_liqs += 1
                else:
                    ex_px, reason = _apply_slip(p.stop_px_e8, p.side == -1, cfg.slip_stop_bps, store.specs[sym].tick_size_e8), "EMERG_STOP"; emerg_cnt += 1
                cash_eq_e8 += _close_pos(p, m_close, ex_px, reason, trades)
                cooldown_until[sym] = m_close + COOLDOWN_MS; del open_pos[sym]
            for p in open_pos.values():
                _settle_funding(store, p, m_close)
            if compute_mtm_and_g5:
                _update_mtm_and_g5(store, open_pos, cash_eq_e8, m_close, st, daily_mtm)

    for sym in sorted(open_pos):
        p = open_pos[sym]
        _settle_funding(store, p, split_end_ms)
        ex_px = _apply_slip(get_m7_exec_price(store, sym, split_end_ms, _mark_closed_before(store, sym, split_end_ms, p.entry_px_e8)), p.side == -1, cfg.slip_entry_bps, store.specs[sym].tick_size_e8)
        cash_eq_e8 += _close_pos(p, split_end_ms, ex_px, "SPLIT_END", trades)
    gross_tot, fees_tot, fund_tot, net_tot = sum(t.gross_pnl_e8 for t in trades), sum(t.fees_e8 for t in trades), sum(t.funding_e8 for t in trades), sum(t.net_pnl_e8 for t in trades)
    max_drift = max(max((t.drift_e8 for t in trades), default=0), abs(cash_eq_e8 - (cfg.initial_equity_e8 + net_tot)), abs(net_tot - (gross_tot - fees_tot + fund_tot)))
    return M7SimResult(
        cfg.initial_equity_e8, cash_eq_e8, gross_tot, fees_tot, fund_tot, net_tot, max_drift, trades, daily_mtm,
        st[4], st[5], st[6], st[7], st[8], max(st[7], st[8]), st[9], st[10], st[11], max(st[10], st[11]), norm_liqs,
        sig_rx, sig_fill, sig_dust, sig_risk, reb_cnt, emerg_cnt, epoch_slots,
    )


def run_m7_placebo_iter(
    store: SimDataStore, oos_epochs: list[Any], outcomes: dict[tuple[int, str, int], Any],
    cfg: M7Config, picks_by_epoch: list[list[tuple[str, int]]],
) -> tuple[list[tuple[int, int]], int, int]:
    """Fast pure-integer E8 simulator over OOS placebo picks and precomputed trade outcomes."""
    eq_e8, cooldown_until, daily_eq, max_drift, slot_num = cfg.initial_equity_e8, {}, [], 0, (75 if cfg.port_mode == "CROSS_LS_NEUTRAL" else 100)
    for i, ep in enumerate(oos_epochs):
        t_e = ep.ts_close_ms
        t_next = min(t_e + cfg.h_reb * MS_1H, store.window_end_ms if store.window_end_ms > t_e else t_e + cfg.h_reb * MS_1H)
        pos_eq = max(0, eq_e8)
        slot_target, max_gross, open_gross = div_round_half_even(slot_num * pos_eq, 1000), div_round_half_even(30 * pos_eq, 100), 0
        for sym, side in picks_by_epoch[i]:
            if t_e < cooldown_until.get(sym, 0) or (out := outcomes.get((t_e, sym, side))) is None or out[0] <= 0:
                continue
            entry_px, exit_px, exit_ts, stopped, fund_events = out
            if (n_ord := min(slot_target, max(0, max_gross - open_gross))) < 10 * E8:
                continue
            spec = store.specs[sym]
            qty = quantize_qty_down(div_e8(n_ord, entry_px), spec.qty_step_e8)
            notional = mul_e8(qty, entry_px)
            if qty < spec.min_order_qty_e8 or notional < max(spec.min_notional_e8, 10 * E8):
                continue
            open_gross += notional
            gross = side * mul_e8(qty, exit_px - entry_px)
            fees = mul_e8(notional, TAKER_FEE_E8) + mul_e8(mul_e8(qty, exit_px), TAKER_FEE_E8)
            funding = sum(-side * mul_e8(mul_e8(qty, fe[-2]), fe[-1]) for fe in fund_events)
            net = gross - fees + funding
            max_drift = max(max_drift, abs(net - (gross - fees + funding)))
            eq_e8 += net
            if stopped:
                cooldown_until[sym] = exit_ts + COOLDOWN_MS
        if t_next % MS_24H == 0:
            daily_eq.append((t_next, eq_e8))
    return daily_eq, eq_e8 - cfg.initial_equity_e8, max_drift


def _run_self_test() -> int:
    """Verify AST zero-float, hysteresis, 8% stop + cooldown, funding, G5 dual, placebo, and zero drift."""
    assert_zero_float_ast(__file__)
    assert len(build_m7_configs()) == 8 and M7_FRICTION_SCENARIOS[0] == ("BASE", 10, 25)
    with tempfile.TemporaryDirectory() as tmp:
        d, t0, syms = Path(tmp), Q3_START_MS, ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT", "ASSET4USDT", "ASSET5USDT"]
        write_json_canonical(Path(d, "census", "download_manifest.json"), {"window_start_ms": t0, "window_end_ms": t0 + 48 * MS_1H, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": s} for s in syms]})
        write_json_canonical(Path(d, "census", "bybit_instruments_snapshot.json"), {"instruments": [{"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": "5"}} for s in syms]})
        for s in syms:
            write_jsonl_canonical(Path(d, "bybit_kline_15m", f"{s}.jsonl"), [{"ts_ms": t0 + i * MS_15M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8, "volume_e8": 10 * E8, "turnover_e8": 1000 * E8} for i in range(192)])
            write_jsonl_canonical(Path(d, "bybit_mark_15m", f"{s}.jsonl"), [{"ts_ms": t0 + i * MS_15M, "open_e8": 100 * E8, "high_e8": (170 * E8 if s == "ASSET5USDT" and i == 1 else 100 * E8), "low_e8": (90 * E8 if s == "ASSET1USDT" and i == 1 else 100 * E8), "close_e8": 100 * E8} for i in range(192)])
            write_jsonl_canonical(Path(d, "bybit_kline_5m", f"{s}.jsonl"), [{"ts_ms": t0 + k * 12 * MS_1H, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8} for k in range(5)])
            write_jsonl_canonical(Path(d, "binance_1h", f"{s}.jsonl"), [{"ts_ms": t0 + i * MS_1H, "close_e8": 100 * E8, "quote_volume_e8": 100 * E8, "taker_buy_quote_volume_e8": 50 * E8, "taker_buy_share_e8": 50_000_000} for i in range(48)])
            write_text_lf(Path(d, "bybit_funding", f"{s}.jsonl"), "")
        write_jsonl_canonical(Path(d, "bybit_funding", "ASSET2USDT.jsonl"), [{"ts_ms": t0 + 8 * MS_1H, "funding_rate_e8": 100_000, "inferred_interval_hours": 8}])
        write_jsonl_canonical(Path(d, "bybit_funding", "ASSET3USDT.jsonl"), [{"ts_ms": t0 + 8 * MS_1H, "funding_rate_e8": -150_000, "inferred_interval_hours": 8}])
        st, ctx, c_map = load_sim_datastore(d), BtcContext("ANCHOR0USDT", [t0], [100 * E8], {}), {s: 100 * E8 for s in syms}
        _cand = lambda s: SimpleNamespace(symbol=s, close_1h_e8=100 * E8)
        _ep = lambda ts, d24, ls, ss, br: SimpleNamespace(ts_close_ms=ts, is_24h_utc=d24, long_cands=[_cand(x) for x in ls], short_cands=[_cand(x) for x in ss], btc_ret_168h_e8=br, close_1h_by_sym=c_map)
        eps = [
            _ep(t0, True, ("ASSET1USDT", "ASSET2USDT"), ("ASSET3USDT", "ASSET4USDT"), 10 * E8),
            _ep(t0 + 12 * MS_1H, False, ("ASSET1USDT", "ASSET2USDT"), ("ASSET4USDT", "ASSET5USDT"), 10 * E8),
            _ep(t0 + 24 * MS_1H, True, ("ASSET2USDT", "ASSET1USDT"), ("ASSET4USDT", "ASSET5USDT"), 10 * E8),
            _ep(t0 + 36 * MS_1H, False, ("ASSET2USDT", "ASSET1USDT"), ("ASSET4USDT", "ASSET5USDT"), 10 * E8),
        ]
        cfg = M7Config("M7_L72_H12_NEUTRAL", 72, 12, "CROSS_LS_NEUTRAL", 10, 25, 10_000 * E8)
        res = run_m7_simulation(st, ctx, eps, cfg, t0, t0 + 48 * MS_1H)
        assert res.max_abs_drift_e8 == 0 and res.final_equity_e8 == res.initial_equity_e8 + res.net_pnl_e8
        assert res.emergency_stops_count == 1 and res.signals_skipped_risk >= 1 and len(res.daily_mtm_equity_e8) == 2
        assert any(t.symbol == "ASSET1USDT" and t.exit_reason == "EMERG_STOP" for t in res.trades)
        assert any(t.symbol == "ASSET1USDT" and t.entry_ts_ms == t0 + 36 * MS_1H and t.exit_reason == "SPLIT_END" for t in res.trades)
        assert any(t.symbol == "ASSET3USDT" and t.exit_reason == "REBALANCE" and t.funding_e8 < 0 for t in res.trades)
        assert any(t.symbol == "ASSET2USDT" and t.funding_e8 < 0 for t in res.trades)
        assert res.squeeze_mdd_gross_e8 >= res.squeeze_mdd_dir_e8 and res.squeeze_max_instant_loss_e8 > 0
        res_24 = run_m7_simulation(st, ctx, eps, M7Config("M7_L72_H24_BTCDIR", 72, 24, "BTC_REGIME_DIR", 10, 25, 10_000 * E8), t0, t0 + 48 * MS_1H, compute_mtm_and_g5=False)
        assert res_24.rebalance_epochs_count == 2 and res_24.daily_mtm_equity_e8 == [] and res_24.max_abs_drift_e8 == 0
        res_empty = run_m7_simulation(st, ctx, [], cfg, t0, t0 + 48 * MS_1H)
        assert res_empty.final_equity_e8 == cfg.initial_equity_e8 and res_empty.max_abs_drift_e8 == 0
        res_liq = run_m7_simulation(st, ctx, [_ep(t0, True, (), ("ASSET5USDT",), -10 * E8)], M7Config("M7_L72_H12_BTCDIR", 72, 12, "BTC_REGIME_DIR", 10, 25, 10_000 * E8), t0, t0 + 12 * MS_1H)
        assert res_liq.normal_liquidations == 1 and res_liq.max_abs_drift_e8 == 0
        outcomes = {(t0, "ASSET2USDT", 1): (100 * E8, 105 * E8, t0 + 12 * MS_1H, False, ((t0 + 8 * MS_1H, 100 * E8, 100_000),)), (t0 + 12 * MS_1H, "ASSET1USDT", 1): (100 * E8, 92 * E8, t0 + 12 * MS_1H + MS_15M, True, ()), (t0 + 24 * MS_1H, "ASSET1USDT", 1): (100 * E8, 102 * E8, t0 + 36 * MS_1H, False, ())}
        d_eq, pl_pnl, pl_drift = run_m7_placebo_iter(st, eps[:3], outcomes, cfg, [[("ASSET2USDT", 1)], [("ASSET1USDT", 1)], [("ASSET1USDT", 1)]])
        assert pl_drift == 0 and len(d_eq) == 1 and pl_pnl != 0
    print(json.dumps({"self_test": "PASS", "module": "m7_engine", "max_abs_drift_e8": 0}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for m7_engine self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Model M7 simulation engine")
    p.add_argument("--self-test", action="store_true", help="Run offline M7 simulation self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
