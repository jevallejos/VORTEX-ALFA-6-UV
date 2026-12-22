#!/usr/bin/env python3
"""Causal E8 signal scanner and OOS placebo pool generator for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

try:
    from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import (
        BtcContext, MS_15M, MS_1H, SimDataStore, assert_zero_float_ast,
        build_btc_context, load_sim_datastore, quantize_tick_down, quantize_tick_up,
    )
except ImportError:
    from scripts.research.v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import (
        BtcContext, MS_15M, MS_1H, SimDataStore, assert_zero_float_ast,
        build_btc_context, load_sim_datastore, quantize_tick_down, quantize_tick_up,
    )

MIN_NOTIONAL_MAX_E8: int = 550_000_000
BYBIT_TURNOVER_24H_MIN_E8: int = 20_000_000 * E8
BINANCE_QVOL_24H_MIN_E8: int = 50_000_000 * E8
FUNDING_VETO_ANY_E8: int = -150_000
FUNDING_VETO_1H_E8: int = -100_000
BASIS_VETO_BPS_E8: int = -100 * E8
TAKER_SHARE_HALF_E8: int = 50_000_000


@dataclass(slots=True)
class SignalCandidate:
    """Single causal strategy or OOS placebo signal candidate in E8 integers."""

    symbol: str
    bar_idx_15m: int
    bar_ts_ms: int
    t_close_ms: int
    close_e8: int
    p_low_24h_e8: int
    p_peak_e8: int
    pump_pct_e8: int
    p_limit_e8: int
    p_stop_e8: int
    delta_stop_e8: int
    btc_blocked: bool
    split: str
    is_placebo: bool


@dataclass(slots=True)
class ScanResult:
    """Aggregated causal strategy candidates, OOS placebo pool, and funnel diagnostics."""

    strategy_signals: list[SignalCandidate]
    placebo_pool_oos: list[SignalCandidate]
    diagnostics: dict[str, Any]


def _empty_diagnostics() -> dict[str, int]:
    keys = (
        "symbols_scanned", "bars_in_window", "rej_gate1_contig", "rej_gate2_hygiene",
        "rej_gate3_liquidity", "rej_gate4_pump", "lazy_loaded_symbols", "pass_gate4_pump",
        "rej_gate5_funding", "rej_gate6_basis", "pass_gate6_eligible", "placebo_oos_count",
        "rej_gate8_exhaustion", "rej_gate9_geometry", "strategy_signals_count",
        "strategy_train_count", "strategy_oos_count", "strategy_btc_blocked_count",
    )
    return {k: 0 for k in keys}


def _postonly_prices(close_t: int, p_peak: int, tick: int) -> tuple[int, int]:
    p_lim = quantize_tick_up(div_round_half_even(close_t * 10_020, 10_000), tick)
    p_stp = quantize_tick_up(div_round_half_even(p_peak * 102, 100), tick)
    return p_lim, p_stp


def scan_symbol_signals(store: SimDataStore, symbol: str, btc_ctx: BtcContext) -> ScanResult:
    """Run strictly causal single-pass 15m/1h gate scan for one symbol."""
    k15, b1h, spec = store.get_kline_15m(symbol), store.get_binance_1h(symbol), store.specs[symbol]
    ts15, high15, low15, close15 = k15.ts_ms, k15.high_e8, k15.low_e8, k15.close_e8
    pref_vol, pref_turn = k15.pref_vol_e8, k15.pref_turn_e8
    b1h_ts, b1h_pqv = b1h.ts_ms, b1h.pref_qvol_e8
    b1h_tbs, b1h_tbq = b1h.taker_buy_share_e8, b1h.taker_buy_qvol_e8
    tick, min_notional, qty_step = spec.tick_size_e8, spec.min_notional_e8, spec.qty_step_e8
    w_start, w_end, mid_ms = store.window_start_ms, store.window_end_ms, store.mid_ms
    n15, n1h = len(ts15), len(b1h_ts)
    strat: list[SignalCandidate] = []
    placebo: list[SignalCandidate] = []
    diag = _empty_diagnostics()
    diag["symbols_scanned"] = 1
    dq: deque[int] = deque()
    h = -1
    fund = mark = idx = None
    for t in range(n15):
        lt = low15[t]
        while dq and low15[dq[-1]] >= lt:
            dq.pop()
        dq.append(t)
        if dq[0] <= t - 96:
            dq.popleft()
        bar_ts = ts15[t]
        t_close = bar_ts + MS_15M
        while h + 1 < n1h and b1h_ts[h + 1] + MS_1H <= t_close:
            h += 1
        if t_close < w_start:
            continue
        if t_close >= w_end:
            break
        diag["bars_in_window"] += 1
        if t < 95 or bar_ts - ts15[t - 95] != 95 * MS_15M:
            diag["rej_gate1_contig"] += 1
            continue
        close_t = close15[t]
        if close_t <= 0 or min_notional > MIN_NOTIONAL_MAX_E8 or mul_e8(qty_step, close_t) > MIN_NOTIONAL_MAX_E8:
            diag["rej_gate2_hygiene"] += 1
            continue
        if (
            pref_turn[t + 1] - pref_turn[t - 95] < BYBIT_TURNOVER_24H_MIN_E8
            or h < 23
            or b1h_ts[h] - b1h_ts[h - 23] != 23 * MS_1H
            or b1h_pqv[h + 1] - b1h_pqv[h - 23] < BINANCE_QVOL_24H_MIN_E8
        ):
            diag["rej_gate3_liquidity"] += 1
            continue
        t_0 = dq[0]
        p_low = low15[t_0]
        if p_low <= 0:
            diag["rej_gate4_pump"] += 1
            continue
        p_peak, t_peak = high15[t_0], t_0
        for j in range(t_0 + 1, t + 1):
            hj = high15[j]
            if hj >= p_peak:
                p_peak, t_peak = hj, j
        if (p_peak - p_low) * 100 < 20 * p_low:
            diag["rej_gate4_pump"] += 1
            continue
        diag["pass_gate4_pump"] += 1
        if fund is None:
            fund, mark, idx = store.get_funding(symbol), store.get_mark_15m(symbol), store.get_index_15m(symbol)
            diag["lazy_loaded_symbols"] = 1
        f = bisect_right(fund.ts_ms, t_close) - 1
        if f < 0 or fund.rate_e8[f] <= FUNDING_VETO_ANY_E8 or (fund.interval_hours[f] == 1 and fund.rate_e8[f] <= FUNDING_VETO_1H_E8):
            diag["rej_gate5_funding"] += 1
            continue
        mi, ii = mark.index_at(bar_ts), idx.index_at(bar_ts)
        if mi < 0 or ii < 0 or idx.close_e8[ii] <= 0 or bps_e8(mark.close_e8[mi] - idx.close_e8[ii], idx.close_e8[ii]) < BASIS_VETO_BPS_E8:
            diag["rej_gate6_basis"] += 1
            continue
        diag["pass_gate6_eligible"] += 1
        split = "TRAIN" if t_close < mid_ms else "OOS"
        btc_blocked = btc_ctx.is_blocked(bar_ts)
        pump_pct_e8 = div_e8((p_peak - p_low) * 100, p_low)
        if split == "OOS" and (close_t - p_low) * 100 >= 20 * p_low:
            p_lim_pl, p_stp_pl = _postonly_prices(close_t, p_peak, tick)
            stp_lo = quantize_tick_up(div_round_half_even(p_lim_pl * 10_250, 10_000), tick)
            stp_hi = quantize_tick_down(div_round_half_even(p_lim_pl * 10_600, 10_000), tick)
            if p_stp_pl < stp_lo:
                p_stp_pl = stp_lo
            if p_stp_pl > stp_hi:
                p_stp_pl = stp_hi
            if p_stp_pl > p_lim_pl and 250 * p_lim_pl <= (p_stp_pl - p_lim_pl) * 10_000 <= 600 * p_lim_pl:
                placebo.append(SignalCandidate(
                    symbol, t, bar_ts, t_close, close_t, p_low, p_peak, pump_pct_e8,
                    p_lim_pl, p_stp_pl, div_e8(p_stp_pl - p_lim_pl, p_lim_pl), btc_blocked, split, True,
                ))
                diag["placebo_oos_count"] += 1
        if not (2 <= t - t_peak <= 16) or not (200 * p_peak <= (p_peak - close_t) * 10_000 <= 600 * p_peak):
            diag["rej_gate8_exhaustion"] += 1
            continue
        sum_vol, sum_turn = pref_vol[t + 1] - pref_vol[t_0], pref_turn[t + 1] - pref_turn[t_0]
        vwap_break = sum_vol > 0 and close_t < div_e8(sum_turn, sum_vol)
        low4_break = close_t < min(low15[t - 4], low15[t - 3], low15[t - 2], low15[t - 1])
        if not (vwap_break or low4_break) or not (b1h_tbs[h] < TAKER_SHARE_HALF_E8 or b1h_tbq[h] < b1h_tbq[h - 1]):
            diag["rej_gate8_exhaustion"] += 1
            continue
        p_lim, p_stp = _postonly_prices(close_t, p_peak, tick)
        if not (250 * p_lim <= (p_stp - p_lim) * 10_000 <= 600 * p_lim):
            diag["rej_gate9_geometry"] += 1
            continue
        strat.append(SignalCandidate(
            symbol, t, bar_ts, t_close, close_t, p_low, p_peak, pump_pct_e8,
            p_lim, p_stp, div_e8(p_stp - p_lim, p_lim), btc_blocked, split, False,
        ))
        diag["strategy_signals_count"] += 1
        diag["strategy_train_count" if split == "TRAIN" else "strategy_oos_count"] += 1
        if btc_blocked:
            diag["strategy_btc_blocked_count"] += 1
    return ScanResult(strat, placebo, diag)


def scan_all_signals(store: SimDataStore, btc_ctx: BtcContext, progress: Any = None) -> ScanResult:
    """Scan all symbols in store causally, returning sorted strategy and OOS placebo pools."""
    all_strat: list[SignalCandidate] = []
    all_placebo: list[SignalCandidate] = []
    agg = _empty_diagnostics()
    for sym in store.symbols:
        res = scan_symbol_signals(store, sym, btc_ctx)
        all_strat.extend(res.strategy_signals)
        all_placebo.extend(res.placebo_pool_oos)
        for k, v in res.diagnostics.items():
            agg[k] = agg.get(k, 0) + v
        if progress is not None:
            progress.advance(1, sym)
    all_strat.sort(key=lambda c: (c.t_close_ms, c.symbol))
    all_placebo.sort(key=lambda c: (c.t_close_ms, c.symbol))
    return ScanResult(all_strat, all_placebo, agg)


def filter_signals_for_config(
    signals: list[SignalCandidate], theta_pct: int, btc_filter: bool, split: str,
) -> list[SignalCandidate]:
    """Filter causal candidates by split, exact theta_pct pump threshold, and optional BTC block."""
    return [
        c for c in signals
        if c.split == split
        and (c.p_peak_e8 - c.p_low_24h_e8) * 100 >= theta_pct * c.p_low_24h_e8
        and (not btc_filter or not c.btc_blocked)
    ]


def _write_synth_fixture(
    root: Path, *, funding_rate_e8: int = -50_000, funding_iv: int = 8,
    basis_mark_e8: int | None = None, btc_pump_at_sig: bool = False, mutate_future: bool = False,
) -> tuple[SimDataStore, BtcContext, int]:
    base_ts = 1_766_354_400_000
    ws, we, t_sig = base_ts + 100 * MS_15M, base_ts + 140 * MS_15M, 126
    t_sig_close = base_ts + (t_sig + 1) * MS_15M
    write_json_canonical(Path(root, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": "ANCHOR0USDT"}, {"symbol": "ASSET1USDT"}]})
    def _inst(sym: str) -> dict[str, Any]:
        return {"symbol": sym, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": "5"}}
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": [_inst("ANCHOR0USDT"), _inst("ASSET1USDT")]})
    anchor_k15, asset_k15, m15, i15 = [], [], [], []
    ov = {
        120: (104 * E8, 106 * E8, 100 * E8, 105 * E8),
        121: (105 * E8, 120 * E8, 105 * E8, 118 * E8),
        122: (126 * E8, 130 * E8, 126 * E8, 129 * E8),
        123: (129 * E8, 1298 * E8 // 10, 129 * E8, 1295 * E8 // 10),
        124: (1295 * E8 // 10, 1295 * E8 // 10, 128 * E8, 1285 * E8 // 10),
        125: (1285 * E8 // 10, 1285 * E8 // 10, 127 * E8, 128 * E8),
        126: (128 * E8, 128 * E8, 124 * E8, 125 * E8),
    }
    for i in range(160):
        ts = base_ts + i * MS_15M
        ac = 102 * E8 if (btc_pump_at_sig and i == t_sig) else (120 * E8 if (mutate_future and i > t_sig) else 100 * E8)
        anchor_k15.append({"ts_ms": ts, "open_e8": ac, "high_e8": ac, "low_e8": ac, "close_e8": ac, "volume_e8": 3000 * E8, "turnover_e8": 300_000 * E8})
        o, h_, l_, c = (500 * E8,) * 4 if (mutate_future and i > t_sig) else ov.get(i, (105 * E8, 106 * E8, 104 * E8, 105 * E8))
        asset_k15.append({"ts_ms": ts, "open_e8": o, "high_e8": h_, "low_e8": l_, "close_e8": c, "volume_e8": 3000 * E8, "turnover_e8": 300_000 * E8})
        mc = basis_mark_e8 if (basis_mark_e8 is not None and i == t_sig) else (50 * E8 if (mutate_future and i > t_sig) else c)
        ic = 100 * E8 if (basis_mark_e8 is not None and i == t_sig) else c
        m15.append({"ts_ms": ts, "open_e8": mc, "high_e8": mc, "low_e8": mc, "close_e8": mc})
        i15.append({"ts_ms": ts, "open_e8": ic, "high_e8": ic, "low_e8": ic, "close_e8": ic})
    b1h = []
    for k in range(40):
        hts = base_ts + k * MS_1H
        fut = mutate_future and (hts + MS_1H > t_sig_close)
        tbs = 99_000_000 if fut else (45_000_000 if k == 30 else 55_000_000)
        tbq = (999_000_000 if fut else (1_350_000 if k == 30 else 1_650_000)) * E8
        b1h.append({"ts_ms": hts, "close_e8": 100 * E8, "quote_volume_e8": 3_000_000 * E8, "taker_buy_quote_volume_e8": tbq, "taker_buy_share_e8": tbs})
    write_jsonl_canonical(Path(root, "bybit_kline_15m", "ANCHOR0USDT.jsonl"), anchor_k15)
    write_jsonl_canonical(Path(root, "bybit_kline_15m", "ASSET1USDT.jsonl"), asset_k15)
    f_rows = [{"ts_ms": base_ts, "funding_rate_e8": -50_000, "inferred_interval_hours": 8}, {"ts_ms": t_sig_close, "funding_rate_e8": funding_rate_e8, "inferred_interval_hours": funding_iv}]
    if mutate_future:
        f_rows.append({"ts_ms": t_sig_close + 1, "funding_rate_e8": -500_000, "inferred_interval_hours": 1})
    for sym in ("ANCHOR0USDT", "ASSET1USDT"):
        write_jsonl_canonical(Path(root, "binance_1h", f"{sym}.jsonl"), b1h)
        write_jsonl_canonical(Path(root, "bybit_mark_15m", f"{sym}.jsonl"), m15)
        write_jsonl_canonical(Path(root, "bybit_index_15m", f"{sym}.jsonl"), i15)
        write_jsonl_canonical(Path(root, "bybit_funding", f"{sym}.jsonl"), f_rows)
    st = load_sim_datastore(root)
    return st, build_btc_context(st), t_sig_close


def _run_self_test() -> int:
    """Verify causal signal scanning, vetoes, BTC filter, causality, AST, LF, and line limit."""
    assert_zero_float_ast(__file__)
    raw = Path(__file__).read_bytes()
    assert b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf") and len(raw.decode("utf-8").splitlines()) <= 350
    class _Prog:
        def __init__(self) -> None:
            self.seen: list[str] = []
        def advance(self, n: int, label: str) -> None:
            self.seen.append(f"{n}:{label}")
    with tempfile.TemporaryDirectory() as tmp:
        st, ctx, t_sig_close = _write_synth_fixture(Path(tmp, "base"))
        prog = _Prog()
        res = scan_all_signals(st, ctx, progress=prog)
        d = res.diagnostics
        assert prog.seen == ["1:ANCHOR0USDT", "1:ASSET1USDT"] and "ANCHOR0USDT" not in st._fund
        assert d["bars_in_window"] == d["rej_gate1_contig"] + d["rej_gate2_hygiene"] + d["rej_gate3_liquidity"] + d["rej_gate4_pump"] + d["pass_gate4_pump"]
        assert d["pass_gate4_pump"] == d["rej_gate5_funding"] + d["rej_gate6_basis"] + d["pass_gate6_eligible"]
        assert d["pass_gate6_eligible"] == d["rej_gate8_exhaustion"] + d["rej_gate9_geometry"] + d["strategy_signals_count"]
        assert len(res.strategy_signals) == 1 and d["lazy_loaded_symbols"] == 1
        sig = res.strategy_signals[0]
        assert sig.symbol == "ASSET1USDT" and sig.bar_idx_15m == 126 and sig.t_close_ms == t_sig_close
        assert sig.pump_pct_e8 == 30 * E8 and sig.p_limit_e8 == 12_525_000_000 and sig.p_stop_e8 == 13_260_000_000
        assert not sig.is_placebo and sig.split == "OOS" and not sig.btc_blocked
        pl_123 = [c for c in res.placebo_pool_oos if c.bar_idx_15m == 123]
        assert len(pl_123) == 1 and pl_123[0].is_placebo and pl_123[0].p_stop_e8 == 13_301_000_000
        assert len(filter_signals_for_config(res.strategy_signals, 30, False, "OOS")) == 1
        assert len(filter_signals_for_config(res.strategy_signals, 31, False, "OOS")) == 0
        assert len(filter_signals_for_config(res.strategy_signals, 30, False, "TRAIN")) == 0
        for name, kw, want in (
            ("fund_15bp", {"funding_rate_e8": -150_000, "funding_iv": 8}, 0),
            ("fund_14bp", {"funding_rate_e8": -149_999, "funding_iv": 8}, 1),
            ("fund_1h_10bp", {"funding_rate_e8": -100_000, "funding_iv": 1}, 0),
            ("fund_1h_pass", {"funding_rate_e8": -99_999, "funding_iv": 1}, 1),
            ("fund_8h_10bp", {"funding_rate_e8": -100_000, "funding_iv": 8}, 1),
            ("basis_veto", {"basis_mark_e8": 9_899_000_000}, 0),
            ("basis_edge", {"basis_mark_e8": 9_900_000_000}, 1),
        ):
            s_i, c_i, _ = _write_synth_fixture(Path(tmp, name), **kw)
            assert len(scan_all_signals(s_i, c_i).strategy_signals) == want, f"Failed case {name}"
        s_btc, c_btc, _ = _write_synth_fixture(Path(tmp, "btc"), btc_pump_at_sig=True)
        r_btc = scan_all_signals(s_btc, c_btc)
        assert len(r_btc.strategy_signals) == 1 and r_btc.strategy_signals[0].btc_blocked
        assert len(filter_signals_for_config(r_btc.strategy_signals, 30, True, "OOS")) == 0
        assert len(filter_signals_for_config(r_btc.strategy_signals, 30, False, "OOS")) == 1
        s_mut, c_mut, _ = _write_synth_fixture(Path(tmp, "mut"), mutate_future=True)
        r_mut = scan_all_signals(s_mut, c_mut)
        assert [c for c in r_mut.strategy_signals if c.t_close_ms <= t_sig_close] == res.strategy_signals
        assert [c for c in r_mut.placebo_pool_oos if c.t_close_ms <= t_sig_close] == res.placebo_pool_oos
        write_text_lf(Path(tmp, "ok.txt"), "ok\n")
    print(json.dumps({"self_test": "PASS", "module": "v6uv_signals"}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_signals self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV causal E8 signal scanner")
    p.add_argument("--self-test", action="store_true", help="Run offline causal signal self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
