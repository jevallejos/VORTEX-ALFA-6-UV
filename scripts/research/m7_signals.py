#!/usr/bin/env python3
"""Causal E8 signal scanner and placebo outcome precomputer for M7."""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

try:
    from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import MS_5M, MS_15M, MS_1H, MS_24H, SimDataStore, assert_zero_float_ast, load_jsonl_bulk, load_sim_datastore, quantize_tick_down, quantize_tick_up
except ImportError:
    from scripts.research.v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import MS_5M, MS_15M, MS_1H, MS_24H, SimDataStore, assert_zero_float_ast, load_jsonl_bulk, load_sim_datastore, quantize_tick_down, quantize_tick_up

MIN_BYB_24H_E8: int = 20_000_000 * E8
MIN_BIN_24H_E8: int = 50_000_000 * E8
MAX_HYGIENE_E8: int = 550_000_000
MAX_BASIS_BPS_E8: int = 100 * E8
MIN_RET_L_E8: int = 3_000_000
MAX_CARRY_RATE_E8: int = 10_000
MIN_MAD_FLOOR_E8: int = 50_000
EMERG_STOP_LONG_E8: int = 92_000_000
EMERG_STOP_SHORT_E8: int = 108_000_000
LIQ_LONG_MULT_E8: int = 33_833_333
LIQ_SHORT_MULT_E8: int = 166_166_667
LOOKBACKS_H: tuple[int, int] = (72, 168)


@dataclass(slots=True)
class M7Cand:
    """Single directional M7 carry-momentum candidate at an epoch."""

    symbol: str; score_e8: int; ret_e8: int; mad_e8: int; funding_rate_e8: int; funding_interval_h: int; close_1h_e8: int


@dataclass(slots=True)
class M7EpochSnapshot:
    """Causal universe, closes, and ranked M7 candidates at a 12h UTC epoch."""

    ts_close_ms: int; is_24h_utc: bool; btc_ret_168h_e8: int; eligible_symbols: list[str]
    close_1h_by_sym: dict[str, int]; long_cands: list[M7Cand]; short_cands: list[M7Cand]


@dataclass(slots=True)
class M7ScanOutput:
    """Precomputed M7 epoch snapshots per lookback L and integer diagnostics."""

    epochs_by_l: dict[int, list[M7EpochSnapshot]]; diagnostics: dict[str, int]


@dataclass(slots=True)
class _HourlySymData:
    """Internal duck-typed 1h Bybit kline, mark, and index container."""

    ts_ms: list[int]; close_e8: list[int]; pref_turn_e8: list[int]
    mark_close_by_ts: dict[int, int]; index_close_by_ts: dict[int, int]


def _load_hourly_sym(store: SimDataStore, sym: str) -> _HourlySymData:
    """Load 1h kline, mark, and index series for one symbol using bulk JSONL."""
    k_path = Path(store.data_dir, "bybit_kline_1h", f"{sym}.jsonl")
    m_path = Path(store.data_dir, "bybit_mark_1h", f"{sym}.jsonl")
    i_path = Path(store.data_dir, "bybit_index_1h", f"{sym}.jsonl")
    k_rows = load_jsonl_bulk(k_path) if k_path.exists() else []
    m_rows = load_jsonl_bulk(m_path) if m_path.exists() else []
    i_rows = load_jsonl_bulk(i_path) if i_path.exists() else []
    ts_ms, close_e8, pref_turn, acc = [], [], [0], 0
    for row in k_rows:
        ts_ms.append(int(row["ts_ms"])); close_e8.append(int(row["close_e8"]))
        acc += int(row["turnover_e8"]); pref_turn.append(acc)
    return _HourlySymData(
        ts_ms, close_e8, pref_turn,
        {int(r["ts_ms"]): int(r["close_e8"]) for r in m_rows},
        {int(r["ts_ms"]): int(r["close_e8"]) for r in i_rows},
    )


def _compute_btc_ret_map(anchor_h: Any, epoch_ts: list[int]) -> dict[int, int]:
    """Compute causal 168h anchor return at each 12h epoch close timestamp."""
    ts, cl = anchor_h.ts_ms, anchor_h.close_e8
    ts_to_idx = {ts[i]: i for i in range(len(ts))}
    out, span_168h = {}, 168 * MS_1H
    for ts_close in epoch_ts:
        t = ts_to_idx.get(ts_close - MS_1H)
        if t is not None and t >= 168 and ts[t] - ts[t - 168] == span_168h and cl[t - 168] > 0 and cl[t] > 0:
            out[ts_close] = div_e8(cl[t] - cl[t - 168], cl[t - 168])
        else:
            out[ts_close] = 0
    return out


def _build_abs_ret_prefix(ts: list[int], cl: list[int]) -> list[int]:
    """Build prefix sums of 1h absolute returns in E8."""
    pref, acc = [0], 0
    for j in range(len(cl)):
        if j >= 1 and cl[j - 1] > 0 and ts[j] - ts[j - 1] == MS_1H:
            acc += div_e8(abs(cl[j] - cl[j - 1]), cl[j - 1])
        pref.append(acc)
    return pref


def scan_m7_epochs(store: SimDataStore, hourly_cache: dict[str, Any] | None = None) -> M7ScanOutput:
    """Scan all 12h UTC epochs in store window and emit causal M7 candidates for L in (72, 168)."""
    step_12h = 12 * MS_1H
    rem = store.window_start_ms % step_12h
    first_ts = store.window_start_ms if rem == 0 else store.window_start_ms + (step_12h - rem)
    epoch_ts = list(range(first_ts, store.window_end_ms, step_12h))
    anchor_hd = hourly_cache[store.anchor_symbol] if (hourly_cache is not None and store.anchor_symbol in hourly_cache) else _load_hourly_sym(store, store.anchor_symbol)
    btc_ret_map = _compute_btc_ret_map(anchor_hd, epoch_ts)
    epochs_by_l = {lb: [M7EpochSnapshot(tc, tc % MS_24H == 0, btc_ret_map[tc], [], {}, [], []) for tc in epoch_ts] for lb in LOOKBACKS_H}
    diag = {
        "total_epochs": len(epoch_ts), "epochs_24h": sum(1 for tc in epoch_ts if tc % MS_24H == 0),
        "symbols_scanned": len(store.symbols), "fail_missing_1h": 0, "fail_hygiene": 0,
        "fail_byb_liq": 0, "fail_bin_liq": 0, "fail_basis": 0, "fail_no_funding": 0,
    }
    span_23h = 23 * MS_1H

    for sym in store.symbols:
        hd = anchor_hd if sym == store.anchor_symbol else (hourly_cache[sym] if (hourly_cache is not None and sym in hourly_cache) else _load_hourly_sym(store, sym))
        ts, cl, pref_turn = hd.ts_ms, hd.close_e8, hd.pref_turn_e8
        mark_by_ts, idx_by_ts = hd.mark_close_by_ts, hd.index_close_by_ts
        ts_to_idx, pref_ar = {ts[i]: i for i in range(len(ts))}, _build_abs_ret_prefix(ts, cl)
        b1, fund, spec = store.get_binance_1h(sym), store.get_funding(sym), store.specs[sym]
        b1_idx = {b1.ts_ms[i]: i for i in range(len(b1.ts_ms))}

        for ep_i, ts_close in enumerate(epoch_ts):
            t_open = ts_close - MS_1H
            t = ts_to_idx.get(t_open)
            if t is None or cl[t] <= 0:
                diag["fail_missing_1h"] += 1; continue
            if spec.min_notional_e8 > MAX_HYGIENE_E8 or mul_e8(spec.qty_step_e8, cl[t]) > MAX_HYGIENE_E8:
                diag["fail_hygiene"] += 1; continue
            if not (t >= 23 and ts[t] - ts[t - 23] == span_23h and pref_turn[t + 1] - pref_turn[t - 23] >= MIN_BYB_24H_E8):
                diag["fail_byb_liq"] += 1; continue
            bi = b1_idx.get(t_open)
            if not (bi is not None and bi >= 23 and b1.ts_ms[bi] - b1.ts_ms[bi - 23] == span_23h and b1.pref_qvol_e8[bi + 1] - b1.pref_qvol_e8[bi - 23] >= MIN_BIN_24H_E8):
                diag["fail_bin_liq"] += 1; continue
            mc, ic = mark_by_ts.get(t_open), idx_by_ts.get(t_open)
            if mc is None or ic is None or mc <= 0 or ic <= 0 or abs(bps_e8(mc - ic, ic)) > MAX_BASIS_BPS_E8:
                diag["fail_basis"] += 1; continue
            fi = bisect_right(fund.ts_ms, ts_close) - 1
            if fi < 0:
                diag["fail_no_funding"] += 1
            for lb in LOOKBACKS_H:
                if not (t >= lb and ts[t] - ts[t - lb] == lb * MS_1H and cl[t - lb] > 0):
                    continue
                snap = epochs_by_l[lb][ep_i]
                snap.eligible_symbols.append(sym); snap.close_1h_by_sym[sym] = cl[t]
                if fi < 0:
                    continue
                fr, iv = fund.rate_e8[fi], fund.interval_hours[fi]
                ret_l = div_e8(cl[t] - cl[t - lb], cl[t - lb])
                mad_l = div_round_half_even(pref_ar[t + 1] - pref_ar[t + 1 - lb], lb)
                score_l = div_e8(ret_l, max(mad_l, MIN_MAD_FLOOR_E8))
                if ret_l >= MIN_RET_L_E8 and fr <= MAX_CARRY_RATE_E8 and not (iv == 1 and fr > 0):
                    snap.long_cands.append(M7Cand(sym, score_l, ret_l, mad_l, fr, iv, cl[t]))
                elif ret_l <= -MIN_RET_L_E8 and fr >= -MAX_CARRY_RATE_E8 and not (iv == 1 and fr < 0):
                    snap.short_cands.append(M7Cand(sym, score_l, ret_l, mad_l, fr, iv, cl[t]))

    for lb in LOOKBACKS_H:
        elig_tot, long_tot, short_tot = 0, 0, 0
        for snap in epochs_by_l[lb]:
            snap.eligible_symbols.sort()
            snap.long_cands.sort(key=lambda c: (-c.score_e8, c.symbol))
            snap.short_cands.sort(key=lambda c: (c.score_e8, c.symbol))
            elig_tot += len(snap.eligible_symbols); long_tot += len(snap.long_cands); short_tot += len(snap.short_cands)
        diag[f"eligible_slots_{lb}"], diag[f"long_cands_{lb}"], diag[f"short_cands_{lb}"] = elig_tot, long_tot, short_tot
    return M7ScanOutput(epochs_by_l=epochs_by_l, diagnostics=diag)


def get_m7_exec_price(store: SimDataStore, symbol: str, ts_ms: int, fallback_close_1h_e8: int) -> int:
    """Return first valid 5m open >= ts_ms within 1h, else fallback_close_1h_e8."""
    k5 = store.get_kline_5m(symbol)
    idx = bisect_left(k5.ts_ms, ts_ms)
    if idx < len(k5.ts_ms) and k5.ts_ms[idx] - ts_ms <= MS_1H and k5.open_e8[idx] > 0:
        return k5.open_e8[idx]
    return fallback_close_1h_e8


def precompute_m7_placebo_outcomes(
    store: SimDataStore, oos_epochs: list[M7EpochSnapshot], h_reb: int,
    slip_entry_bps: int, slip_stop_bps: int, split_end_ms: int,
) -> dict[tuple[int, str, int], tuple[int, int, int, bool, tuple[tuple[int, int, int], ...]]]:
    """Precompute exact E8 entry/exit, liq/stop, and funding outcomes for placebo OOS."""
    ordered = sorted(oos_epochs, key=lambda e: e.ts_close_ms)
    ep_close_by_ts = {ep.ts_close_ms: ep.close_1h_by_sym for ep in ordered}
    last_close_by_sym: dict[str, int] = {}
    outcomes: dict[tuple[int, str, int], tuple[int, int, int, bool, tuple[tuple[int, int, int], ...]]] = {}
    slip_in_pos, slip_in_neg = E8 + slip_entry_bps * 10_000, E8 - slip_entry_bps * 10_000
    slip_st_pos, slip_st_neg = E8 + slip_stop_bps * 10_000, E8 - slip_stop_bps * 10_000

    for ep in ordered:
        t_e = ep.ts_close_ms
        if (h_reb == 24 and not ep.is_24h_utc) or t_e >= split_end_ms:
            last_close_by_sym.update(ep.close_1h_by_sym); continue
        t_next = min(t_e + h_reb * MS_1H, split_end_ms)
        next_ep_closes = ep_close_by_ts.get(t_next, {})
        for sym in ep.eligible_symbols:
            tick = store.specs[sym].tick_size_e8
            m15, fund = store.get_mark_15m(sym), store.get_funding(sym)
            raw_in = get_m7_exec_price(store, sym, t_e, ep.close_1h_by_sym[sym])
            m15_start, f_start, raw_out_cached = bisect_left(m15.ts_ms, t_e), bisect_right(fund.ts_ms, t_e), None

            for side in (1, -1):
                if side == 1:
                    entry_px = quantize_tick_up(mul_e8(raw_in, slip_in_pos), tick)
                    liq_px = quantize_tick_down(mul_e8(entry_px, LIQ_LONG_MULT_E8), tick)
                    stop_px = quantize_tick_down(mul_e8(entry_px, EMERG_STOP_LONG_E8), tick)
                else:
                    entry_px = quantize_tick_down(mul_e8(raw_in, slip_in_neg), tick)
                    liq_px = quantize_tick_up(mul_e8(entry_px, LIQ_SHORT_MULT_E8), tick)
                    stop_px = quantize_tick_up(mul_e8(entry_px, EMERG_STOP_SHORT_E8), tick)
                stopped, exit_ts, exit_px, mi = False, t_next, 0, m15_start
                while mi < len(m15.ts_ms) and m15.ts_ms[mi] < t_next:
                    if side == 1:
                        if m15.low_e8[mi] <= liq_px:
                            stopped, exit_ts, exit_px = True, m15.ts_ms[mi] + MS_15M, liq_px; break
                        if m15.low_e8[mi] <= stop_px:
                            stopped, exit_ts, exit_px = True, m15.ts_ms[mi] + MS_15M, quantize_tick_down(mul_e8(stop_px, slip_st_neg), tick); break
                    else:
                        if m15.high_e8[mi] >= liq_px:
                            stopped, exit_ts, exit_px = True, m15.ts_ms[mi] + MS_15M, liq_px; break
                        if m15.high_e8[mi] >= stop_px:
                            stopped, exit_ts, exit_px = True, m15.ts_ms[mi] + MS_15M, quantize_tick_up(mul_e8(stop_px, slip_st_pos), tick); break
                    mi += 1
                if not stopped:
                    if raw_out_cached is None:
                        fb = next_ep_closes.get(sym)
                        if fb is None:
                            mi_fb = bisect_right(m15.ts_ms, t_next - MS_15M) - 1
                            fb = m15.close_e8[mi_fb] if (mi_fb >= 0 and m15.close_e8[mi_fb] > 0) else last_close_by_sym.get(sym, ep.close_1h_by_sym[sym])
                        raw_out_cached = get_m7_exec_price(store, sym, t_next, fb)
                    exit_px = quantize_tick_down(mul_e8(raw_out_cached, slip_in_neg), tick) if side == 1 else quantize_tick_up(mul_e8(raw_out_cached, slip_in_pos), tick)
                fev, fi = [], f_start
                while fi < len(fund.ts_ms) and fund.ts_ms[fi] <= exit_ts:
                    fts = fund.ts_ms[fi]
                    m_idx = bisect_right(m15.ts_ms, fts - MS_15M) - 1
                    fev.append((fts, m15.close_e8[m_idx] if m_idx >= 0 else entry_px, fund.rate_e8[fi])); fi += 1
                outcomes[(t_e, sym, side)] = (entry_px, exit_px, exit_ts, stopped, tuple(fev))
        last_close_by_sym.update(ep.close_1h_by_sym)
    return outcomes


def _write_synth_store(root: Path, flip_future: bool = False) -> tuple[SimDataStore, int, int]:
    """Create deterministic synthetic datastore with ANCHOR0USDT and ASSET1..5USDT."""
    ws, we = 1_766_361_600_000, 1_766_361_600_000 + 240 * MS_1H
    syms = ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT", "ASSET4USDT", "ASSET5USDT"]
    write_json_canonical(Path(root, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": s} for s in syms]})
    insts = [{"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": (60 if s in ("ASSET3USDT", "ASSET4USDT") else 480), "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": ("6" if s == "ASSET5USDT" else "5")}} for s in syms]
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": insts})
    t_epoch = ws + 192 * MS_1H  # exact 00:00 UTC, >= 168h
    for s in syms:
        k1, m1, i1, b1, k5, m15 = [], [], [], [], [], []
        for h in range(240):
            ts, c = ws + h * MS_1H, 100 * E8
            if s == "ANCHOR0USDT" and h >= 191: c = 110 * E8
            elif s == "ASSET1USDT" and 119 <= h <= 191: c = 100 * E8 + (h - 119) * 4_500_000
            elif s == "ASSET2USDT" and h >= 191: c = 110 * E8
            elif s == "ASSET3USDT" and h >= 191: c = 90 * E8
            elif s == "ASSET4USDT" and h >= 191: c = 108 * E8
            if flip_future and ts >= t_epoch: c = 200 * E8
            k1.append({"ts_ms": ts, "open_e8": c, "high_e8": c, "low_e8": c, "close_e8": c, "volume_e8": 100 * E8, "turnover_e8": 2_000_000 * E8})
            m1.append({"ts_ms": ts, "open_e8": c, "high_e8": c, "low_e8": c, "close_e8": c}); i1.append({"ts_ms": ts, "open_e8": c, "high_e8": c, "low_e8": c, "close_e8": c})
            b1.append({"ts_ms": ts, "close_e8": c, "quote_volume_e8": 3_000_000 * E8, "taker_buy_quote_volume_e8": E8, "taker_buy_share_e8": 50_000_000})
        for q in range(240 * 4):
            ts15, lo, hi, cl15 = ws + q * MS_15M, 100 * E8, 100 * E8, 100 * E8
            if s == "ASSET1USDT" and ts15 == t_epoch + 5 * MS_15M: lo = 90 * E8
            elif s == "ASSET2USDT" and ts15 == t_epoch + MS_15M: lo = 30 * E8
            m15.append({"ts_ms": ts15, "open_e8": cl15, "high_e8": hi, "low_e8": lo, "close_e8": cl15})
        for f in range(240 * 12):
            ts5 = ws + f * MS_5M
            p5 = 105 * E8 if (s == "ASSET4USDT" and ts5 == t_epoch + 24 * MS_1H) else 100 * E8
            k5.append({"ts_ms": ts5, "open_e8": p5, "high_e8": p5, "low_e8": p5, "close_e8": p5})
        for sub, rows in (("bybit_kline_1h", k1), ("bybit_mark_1h", m1), ("bybit_index_1h", i1), ("binance_1h", b1), ("bybit_mark_15m", m15), ("bybit_kline_5m", k5)):
            write_jsonl_canonical(Path(root, sub, f"{s}.jsonl"), rows)
    write_jsonl_canonical(Path(root, "bybit_funding", "ANCHOR0USDT.jsonl"), [{"ts_ms": t_epoch, "funding_rate_e8": 10_001, "inferred_interval_hours": 8}])
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET1USDT.jsonl"), [{"ts_ms": t_epoch, "funding_rate_e8": 10_000, "inferred_interval_hours": 8}, {"ts_ms": t_epoch + MS_1H, "funding_rate_e8": 25_000, "inferred_interval_hours": 8}, {"ts_ms": t_epoch + 8 * MS_1H, "funding_rate_e8": 30_000, "inferred_interval_hours": 8}])
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET2USDT.jsonl"), [{"ts_ms": t_epoch, "funding_rate_e8": 10_001, "inferred_interval_hours": 8}])
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET3USDT.jsonl"), [{"ts_ms": t_epoch, "funding_rate_e8": 0, "inferred_interval_hours": 1}, {"ts_ms": t_epoch + 12 * MS_1H, "funding_rate_e8": -1, "inferred_interval_hours": 1}])
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET4USDT.jsonl"), [{"ts_ms": t_epoch, "funding_rate_e8": 1, "inferred_interval_hours": 1}])
    write_text_lf(Path(root, "bybit_funding", "ASSET5USDT.jsonl"), "")
    return load_sim_datastore(root), t_epoch, we


def _run_self_test() -> int:
    """Verify AST zero-float compliance, E8 scoring, carry filters, causality, and placebo outcomes."""
    assert_zero_float_ast(__file__)
    with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
        st1, t_ep, we = _write_synth_store(Path(td1), flip_future=False)
        st2, _, _ = _write_synth_store(Path(td2), flip_future=True)
        out1, out2 = scan_m7_epochs(st1), scan_m7_epochs(st2)
        assert scan_m7_epochs(st1, hourly_cache={s: _load_hourly_sym(st1, s) for s in st1.symbols}) == out1
        ep72 = next(e for e in out1.epochs_by_l[72] if e.ts_close_ms == t_ep)
        ep168 = next(e for e in out1.epochs_by_l[168] if e.ts_close_ms == t_ep)
        ep168_12h = next(e for e in out1.epochs_by_l[168] if e.ts_close_ms == t_ep + 12 * MS_1H)
        assert ep72.btc_ret_168h_e8 == 10_000_000 and out1.epochs_by_l[72][1].btc_ret_168h_e8 == 0
        assert "ASSET5USDT" not in ep72.eligible_symbols and [c.symbol for c in ep72.long_cands] == ["ASSET1USDT"]
        c1 = ep72.long_cands[0]
        assert c1.mad_e8 < MIN_MAD_FLOOR_E8 and c1.score_e8 == div_e8(c1.ret_e8, MIN_MAD_FLOOR_E8)
        assert [c.symbol for c in ep72.short_cands] == ["ASSET3USDT"] and ep168_12h.short_cands == []
        assert "ASSET2USDT" not in [c.symbol for c in ep72.long_cands] and "ASSET4USDT" not in [c.symbol for c in ep72.long_cands]
        for lb in LOOKBACKS_H:
            for e1, e2 in zip(out1.epochs_by_l[lb], out2.epochs_by_l[lb]):
                if e1.ts_close_ms <= t_ep: assert e1 == e2
        assert get_m7_exec_price(st1, "ASSET4USDT", t_ep + 24 * MS_1H, 99 * E8) == 105 * E8
        assert get_m7_exec_price(st1, "ASSET4USDT", we + 2 * MS_1H, 99 * E8) == 99 * E8
        outcomes = precompute_m7_placebo_outcomes(st1, [ep168, ep168_12h], 24, 5, 10, we)
        assert (ep168_12h.ts_close_ms, "ASSET1USDT", 1) not in outcomes
        o1, o2, o4 = outcomes[(t_ep, "ASSET1USDT", 1)], outcomes[(t_ep, "ASSET2USDT", 1)], outcomes[(t_ep, "ASSET4USDT", 1)]
        assert o1[3] is True and o1[2] == t_ep + 6 * MS_15M and len(o1[4]) == 1 and o1[4][0][0] == t_ep + MS_1H
        assert o2[3] is True and o2[1] == quantize_tick_down(mul_e8(o2[0], LIQ_LONG_MULT_E8), 1_000_000)
        assert o4[3] is False and o4[1] == quantize_tick_down(mul_e8(105 * E8, E8 - 50_000), 1_000_000)
    print(json.dumps({"self_test": "PASS", "module": "m7_signals"}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for m7_signals self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV M7 E8 signal scanner")
    p.add_argument("--self-test", action="store_true", help="Run offline M7 signal self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
