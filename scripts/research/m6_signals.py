#!/usr/bin/env python3
"""M6 Momentum Breakout + Taker-Flow Confirm + ER/Funding Filter (E8 integer)."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

try:
    from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_sim_data import MS_1H, SimDataStore, assert_zero_float_ast, load_jsonl_bulk, load_sim_datastore
except ImportError:
    from scripts.research.v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_sim_data import MS_1H, SimDataStore, assert_zero_float_ast, load_jsonl_bulk, load_sim_datastore

MIN_BYB_24H_E8: int = 20_000_000 * E8
MIN_BIN_24H_E8: int = 50_000_000 * E8
MAX_HYGIENE_E8: int = 550_000_000
MAX_BASIS_BPS_E8: int = 100 * E8
MIN_ER_12H_E8: int = 35_000_000
MIN_LONG_TBS_E8: int = 55_000_000
MAX_SHORT_TBS_E8: int = 45_000_000
FUND_VETO_STD_E8: int = 150_000
FUND_VETO_1H_E8: int = 100_000
MIN_DELTA_STOP_E8: int = 3_000_000
MAX_DELTA_STOP_E8: int = 8_000_000


@dataclass(slots=True)
class HourlySeries:
    """Hourly Bybit kline, prefix turnover, mark, and index close series in E8."""

    ts_ms: list[int]; open_e8: list[int]; high_e8: list[int]; low_e8: list[int]; close_e8: list[int]
    turnover_e8: list[int]; pref_turn_e8: list[int]; mark_close_by_ts: dict[int, int]; index_close_by_ts: dict[int, int]


@dataclass(slots=True)
class M6Signal:
    """Causal 1h M6 breakout signal (or OOS placebo entry) evaluated at t_close_ms."""

    symbol: str; t_close_ms: int; side: int; close_e8: int; delta_stop_e8: int
    er_12h_e8: int; pass_l24: bool; pass_l48: bool; btc_trend: int; btc_trend_ok: bool


@dataclass(slots=True)
class M6ScanOutput:
    """Sorted M6 signals, OOS placebo pool, and scan rejection diagnostics."""

    signals: list[M6Signal]; placebo_pool_oos: list[M6Signal]; diagnostics: dict[str, int]


def _prefix_sums(vals: list[int]) -> list[int]:
    pref, acc = [0], 0
    for v in vals:
        acc += v
        pref.append(acc)
    return pref


def _precompute_tr_and_abs_dc(hi: list[int], lo: list[int], cl: list[int]) -> tuple[list[int], list[int]]:
    """Build prefix sums of True Range and |close[j] - close[j - 1]|."""
    n = len(cl)
    if n == 0:
        return [0], [0]
    tr, abs_dc = [hi[0] - lo[0]], [0]
    for j in range(1, n):
        pc = cl[j - 1]
        tr.append(max(hi[j] - lo[j], abs(hi[j] - pc), abs(lo[j] - pc)))
        abs_dc.append(abs(cl[j] - pc))
    return _prefix_sums(tr), _prefix_sums(abs_dc)


def _is_funding_vetoed(side: int, f_ts: list[int], f_rate: list[int], f_iv: list[int], t_close_ms: int) -> bool:
    """Return True if last funding settlement <= t_close_ms is adversely extreme."""
    fi = bisect_right(f_ts, t_close_ms) - 1
    if fi < 0:
        return False
    fr, iv = f_rate[fi], f_iv[fi]
    if side == 1:
        return fr >= FUND_VETO_STD_E8 or (iv == 1 and fr >= FUND_VETO_1H_E8)
    return fr <= -FUND_VETO_STD_E8 or (iv == 1 and fr <= -FUND_VETO_1H_E8)


def load_hourly_cache(store: SimDataStore) -> dict[str, HourlySeries]:
    """Load 1h Bybit kline, mark, and index series for every symbol in store."""
    cache: dict[str, HourlySeries] = {}
    for sym in store.symbols:
        k_rows = load_jsonl_bulk(Path(store.data_dir, "bybit_kline_1h", f"{sym}.jsonl"))
        m_rows = load_jsonl_bulk(Path(store.data_dir, "bybit_mark_1h", f"{sym}.jsonl"))
        i_rows = load_jsonl_bulk(Path(store.data_dir, "bybit_index_1h", f"{sym}.jsonl"))
        turn = [int(r["turnover_e8"]) for r in k_rows]
        cache[sym] = HourlySeries(
            [int(r["ts_ms"]) for r in k_rows], [int(r["open_e8"]) for r in k_rows],
            [int(r["high_e8"]) for r in k_rows], [int(r["low_e8"]) for r in k_rows],
            [int(r["close_e8"]) for r in k_rows], turn, _prefix_sums(turn),
            {int(r["ts_ms"]): int(r["close_e8"]) for r in m_rows},
            {int(r["ts_ms"]): int(r["close_e8"]) for r in i_rows},
        )
    return cache


def build_btc_sma72_map(anchor_h: HourlySeries) -> dict[int, int]:
    """Map bar close ts_ms to anchor SMA(72) trend (+1, -1, 0) causally."""
    pref_c, ts, cl = _prefix_sums(anchor_h.close_e8), anchor_h.ts_ms, anchor_h.close_e8
    out: dict[int, int] = {}
    for t in range(71, len(ts)):
        if ts[t] - ts[t - 71] == 71 * MS_1H:
            s72, c72 = pref_c[t + 1] - pref_c[t - 71], cl[t] * 72
            out[ts[t] + MS_1H] = 1 if c72 > s72 else (-1 if c72 < s72 else 0)
    return out


def deterministic_placebo_side(symbol: str, t_close_ms: int) -> int:
    """Return deterministic pseudo-random side (+1 or -1) from SHA-256."""
    return 1 if (hashlib.sha256(f"M6_PLACEBO:{symbol}:{t_close_ms}".encode("utf-8")).digest()[0] & 1) else -1


def scan_m6_signals(store: SimDataStore, hourly_cache: dict[str, HourlySeries] | None = None) -> M6ScanOutput:
    """Scan all store symbols causally for M6 signals and OOS placebo pool."""
    cache = hourly_cache if hourly_cache is not None else load_hourly_cache(store)
    btc_map = build_btc_sma72_map(cache[store.anchor_symbol])
    signals: list[M6Signal] = []
    placebo_pool_oos: list[M6Signal] = []
    diag: dict[str, int] = {
        "symbols_scanned": len(store.symbols), "bars_checked": 0, "eligible_bars": 0,
        "placebo_oos_count": 0, "signals_count": 0, "rej_contiguity": 0, "rej_hygiene": 0,
        "rej_liquidity": 0, "rej_basis": 0, "rej_er": 0, "rej_volume": 0,
        "rej_breakout_tbs": 0, "rej_funding": 0,
    }
    for sym in store.symbols:
        h = cache[sym]
        n = len(h.ts_ms)
        if n <= 48:
            continue
        spec, b1, fund = store.specs[sym], store.get_binance_1h(sym), store.get_funding(sym)
        b1_idx = {ts: i for i, ts in enumerate(b1.ts_ms)}
        pref_tr, pref_abs_dc = _precompute_tr_and_abs_dc(h.high_e8, h.low_e8, h.close_e8)
        for t in range(48, n):
            t_open = h.ts_ms[t]
            t_close = t_open + MS_1H
            if not (store.window_start_ms <= t_close < store.window_end_ms):
                continue
            diag["bars_checked"] += 1
            c_now = h.close_e8[t]
            if t_open - h.ts_ms[t - 48] != 48 * MS_1H or c_now <= 0:
                diag["rej_contiguity"] += 1
                continue
            if spec.min_notional_e8 > MAX_HYGIENE_E8 or mul_e8(spec.qty_step_e8, c_now) > MAX_HYGIENE_E8:
                diag["rej_hygiene"] += 1
                continue
            bi = b1_idx.get(t_open)
            bin_ok = (
                bi is not None and bi >= 23 and b1.ts_ms[bi] - b1.ts_ms[bi - 23] == 23 * MS_1H
                and (b1.pref_qvol_e8[bi + 1] - b1.pref_qvol_e8[bi - 23]) >= MIN_BIN_24H_E8
            )
            if (h.pref_turn_e8[t + 1] - h.pref_turn_e8[t - 23]) < MIN_BYB_24H_E8 or not bin_ok:
                diag["rej_liquidity"] += 1
                continue
            mc, ic = h.mark_close_by_ts.get(t_open), h.index_close_by_ts.get(t_open)
            if mc is None or ic is None or mc <= 0 or ic <= 0 or abs(bps_e8(mc - ic, ic)) > MAX_BASIS_BPS_E8:
                diag["rej_basis"] += 1
                continue
            diag["eligible_bars"] += 1
            atr14 = div_round_half_even(pref_tr[t + 1] - pref_tr[t - 13], 14)
            delta_stop = min(MAX_DELTA_STOP_E8, max(MIN_DELTA_STOP_E8, div_e8(2 * atr14, c_now)))
            btc_tr = btc_map.get(t_close, 0)
            if t_close >= store.mid_ms:
                placebo_pool_oos.append(
                    M6Signal(sym, t_close, deterministic_placebo_side(sym, t_close), c_now, delta_stop, 0, True, True, btc_tr, btc_tr != 0)
                )
            den = pref_abs_dc[t + 1] - pref_abs_dc[t - 11]
            er = 0 if den == 0 else div_e8(abs(c_now - h.close_e8[t - 12]), den)
            if er < MIN_ER_12H_E8:
                diag["rej_er"] += 1
                continue
            if h.turnover_e8[t] * 16 < (h.pref_turn_e8[t] - h.pref_turn_e8[t - 24]):
                diag["rej_volume"] += 1
                continue
            h24, l24 = max(h.high_e8[t - 24 : t]), min(h.low_e8[t - 24 : t])
            tbs = b1.taker_buy_share_e8[bi]
            side = 1 if (c_now > h24 and tbs >= MIN_LONG_TBS_E8) else (-1 if (c_now < l24 and tbs <= MAX_SHORT_TBS_E8) else 0)
            if side == 0:
                diag["rej_breakout_tbs"] += 1
                continue
            pass_l48 = (c_now > max(h.high_e8[t - 48 : t])) if side == 1 else (c_now < min(h.low_e8[t - 48 : t]))
            if _is_funding_vetoed(side, fund.ts_ms, fund.rate_e8, fund.interval_hours, t_close):
                diag["rej_funding"] += 1
                continue
            btc_ok = (side == 1 and btc_tr == 1) or (side == -1 and btc_tr == -1)
            signals.append(M6Signal(sym, t_close, side, c_now, delta_stop, er, True, pass_l48, btc_tr, btc_ok))
    signals.sort(key=lambda s: (s.t_close_ms, s.symbol))
    placebo_pool_oos.sort(key=lambda s: (s.t_close_ms, s.symbol))
    diag["placebo_oos_count"], diag["signals_count"] = len(placebo_pool_oos), len(signals)
    return M6ScanOutput(signals, placebo_pool_oos, diag)


def filter_m6_signals(
    signals: list[M6Signal],
    l_brk: int,
    btc_mode: str,
    split_start_ms: int,
    split_end_ms: int,
) -> list[M6Signal]:
    """Filter scanned M6 signals by split bounds, Donchian window, and BTC regime."""
    if l_brk not in (24, 48):
        raise ValueError(f"Unsupported l_brk {l_brk!r}; expected 24 or 48")
    if btc_mode not in ("BOTH", "BTC_TREND"):
        raise ValueError(f"Unsupported btc_mode {btc_mode!r}; expected 'BOTH' or 'BTC_TREND'")
    return [
        s for s in signals
        if split_start_ms <= s.t_close_ms < split_end_ms
        and (s.pass_l48 if l_brk == 48 else s.pass_l24)
        and (True if btc_mode == "BOTH" else s.btc_trend_ok)
    ]


def _write_synthetic_store(root: Path, ws: int, we: int, t0: int) -> None:
    """Populate deterministic synthetic E8 files in root for self-testing."""
    syms = ("ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "HIGHHYGUSDT")
    write_json_canonical(Path(root, "census", "download_manifest.json"), {
        "window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"],
        "selected_symbols": [{"symbol": s} for s in syms],
    })
    insts = [
        {"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "",
         "fundingInterval": iv, "priceFilter": {"tickSize": "0.01"},
         "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": mn}}
        for s, iv, mn in (("ANCHOR0USDT", 480, "5"), ("ASSET1USDT", 480, "5"), ("ASSET2USDT", 60, "5"), ("HIGHHYGUSDT", 480, "6"))
    ]
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": insts})
    n_bars = 140
    anc_cl = [100 * E8 if i < 72 else (110 * E8 if i < 115 else 80 * E8) for i in range(n_bars)]
    write_jsonl_canonical(Path(root, "bybit_kline_1h", "ANCHOR0USDT.jsonl"), [
        {"ts_ms": t0 + i * MS_1H, "open_e8": anc_cl[i], "high_e8": anc_cl[i], "low_e8": anc_cl[i], "close_e8": anc_cl[i], "volume_e8": E8, "turnover_e8": 500_000 * E8}
        for i in range(n_bars)
    ])
    write_jsonl_canonical(Path(root, "bybit_mark_1h", "ANCHOR0USDT.jsonl"), [{"ts_ms": t0 + i * MS_1H, "close_e8": anc_cl[i]} for i in range(n_bars)])
    write_jsonl_canonical(Path(root, "bybit_index_1h", "ANCHOR0USDT.jsonl"), [{"ts_ms": t0 + i * MS_1H, "close_e8": anc_cl[i]} for i in range(n_bars)])
    write_jsonl_canonical(Path(root, "binance_1h", "ANCHOR0USDT.jsonl"), [{"ts_ms": t0 + i * MS_1H, "close_e8": anc_cl[i], "quote_volume_e8": 3_000_000 * E8, "taker_buy_quote_volume_e8": 1_500_000 * E8, "taker_buy_share_e8": 50_000_000} for i in range(n_bars)])
    write_jsonl_canonical(Path(root, "bybit_funding", "ANCHOR0USDT.jsonl"), [{"ts_ms": t0, "funding_rate_e8": 0, "inferred_interval_hours": 8}])
    for sym in ("ASSET1USDT", "ASSET2USDT", "HIGHHYGUSDT"):
        k_rows, m_rows, i_rows, b_rows = [], [], [], []
        for i in range(n_bars):
            c = 100 * E8 if i <= 77 else (
                (100 + 2 * (i - 77)) * E8 if i <= 92 else (
                    130 * E8 if i <= 107 else (130 - 3 * (i - 107)) * E8 if i <= 122 else 85 * E8
                )
            )
            h_v = 135 * E8 if (i == 60 and sym == "ASSET1USDT") else c + E8
            l_v = c - E8
            t_v = 1_500_000 * E8 if i in (90, 120) else (1_600_000 * E8 if i in (91, 121) else (1_499_999 * E8 if i == 92 else 1_000_000 * E8))
            mc = (c * 10_101) // 10_000 if i == 89 else c
            tbs = 55_000_000 if i in (90, 91, 92) else (45_000_000 if i in (120, 121) else 50_000_000)
            ts = t0 + i * MS_1H
            k_rows.append({"ts_ms": ts, "open_e8": c, "high_e8": h_v, "low_e8": l_v, "close_e8": c, "volume_e8": E8, "turnover_e8": t_v})
            m_rows.append({"ts_ms": ts, "close_e8": mc})
            i_rows.append({"ts_ms": ts, "close_e8": c})
            b_rows.append({"ts_ms": ts, "close_e8": c, "quote_volume_e8": 2_500_000 * E8, "taker_buy_quote_volume_e8": (2_500_000 * E8 * tbs) // E8, "taker_buy_share_e8": tbs})
        write_jsonl_canonical(Path(root, "bybit_kline_1h", f"{sym}.jsonl"), k_rows)
        write_jsonl_canonical(Path(root, "bybit_mark_1h", f"{sym}.jsonl"), m_rows)
        write_jsonl_canonical(Path(root, "bybit_index_1h", f"{sym}.jsonl"), i_rows)
        write_jsonl_canonical(Path(root, "binance_1h", f"{sym}.jsonl"), b_rows)
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET1USDT.jsonl"), [
        {"ts_ms": t0 + 91 * MS_1H, "funding_rate_e8": 149_999, "inferred_interval_hours": 8},
        {"ts_ms": t0 + 92 * MS_1H, "funding_rate_e8": 150_000, "inferred_interval_hours": 8},
        {"ts_ms": t0 + 121 * MS_1H, "funding_rate_e8": -149_999, "inferred_interval_hours": 8},
        {"ts_ms": t0 + 122 * MS_1H, "funding_rate_e8": -150_000, "inferred_interval_hours": 8},
    ])
    write_jsonl_canonical(Path(root, "bybit_funding", "ASSET2USDT.jsonl"), [
        {"ts_ms": t0 + 91 * MS_1H, "funding_rate_e8": 99_999, "inferred_interval_hours": None},
        {"ts_ms": t0 + 92 * MS_1H, "funding_rate_e8": 100_000, "inferred_interval_hours": 1},
        {"ts_ms": t0 + 121 * MS_1H, "funding_rate_e8": -99_999, "inferred_interval_hours": None},
        {"ts_ms": t0 + 122 * MS_1H, "funding_rate_e8": -100_000, "inferred_interval_hours": 1},
    ])
    write_jsonl_canonical(Path(root, "bybit_funding", "HIGHHYGUSDT.jsonl"), [{"ts_ms": t0, "funding_rate_e8": 0, "inferred_interval_hours": 8}])


def _run_self_test() -> int:
    """Verify zero-float AST, exact M6 indicators/vetoes, BTC filter, and strict causality."""
    assert_zero_float_ast(__file__)
    assert deterministic_placebo_side("ASSET1USDT", 12345) in (-1, 1)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        assert write_text_lf(Path(d, "_probe.txt"), "ok\n").exists()
        ws = 1_766_354_400_000
        t0, we = ws - 72 * MS_1H, ws + 68 * MS_1H
        _write_synthetic_store(d, ws, we, t0)
        st = load_sim_datastore(d)
        cache = load_hourly_cache(st)
        btc_map = build_btc_sma72_map(cache["ANCHOR0USDT"])
        assert btc_map[ws] == 0 and btc_map[t0 + 91 * MS_1H] == 1 and btc_map[t0 + 121 * MS_1H] == -1
        out = scan_m6_signals(st, cache)
        t90_c, t120_c = t0 + 91 * MS_1H, t0 + 121 * MS_1H
        got = [(s.symbol, s.t_close_ms, s.side, s.pass_l48, s.btc_trend_ok, s.er_12h_e8) for s in out.signals]
        assert got == [
            ("ASSET1USDT", t90_c, 1, False, True, E8), ("ASSET2USDT", t90_c, 1, True, True, E8),
            ("ASSET1USDT", t120_c, -1, True, True, E8), ("ASSET2USDT", t120_c, -1, True, True, E8),
        ], f"Unexpected signals: {got}"
        assert out.signals[1].delta_stop_e8 == div_e8(2 * div_round_half_even(41 * E8, 14), 126 * E8)
        assert out.signals[2].delta_stop_e8 == MAX_DELTA_STOP_E8
        assert all(out.diagnostics[k] > 0 for k in ("rej_hygiene", "rej_basis", "rej_volume")) and out.diagnostics["rej_funding"] == 4
        assert all(p.t_close_ms >= st.mid_ms and p.er_12h_e8 == 0 and p.pass_l24 and p.pass_l48 for p in out.placebo_pool_oos)
        assert len(filter_m6_signals(out.signals, 48, "BTC_TREND", ws, st.mid_ms)) == 1
        assert len(filter_m6_signals(out.signals, 24, "BOTH", ws, st.mid_ms)) == 2
        assert len(filter_m6_signals(out.signals, 48, "BTC_TREND", st.mid_ms, we)) == 2
        for fn in (lambda: filter_m6_signals(out.signals, 12, "BOTH", ws, we), lambda: filter_m6_signals(out.signals, 24, "BAD", ws, we)):
            try:
                fn()
                raise AssertionError("Expected ValueError")
            except ValueError:
                pass
        snap_sig = [s for s in out.signals if s.t_close_ms <= t90_c]
        for sym in st.symbols:
            for folder in ("bybit_kline_1h", "bybit_mark_1h", "bybit_index_1h", "binance_1h", "bybit_funding"):
                p = Path(d, folder, f"{sym}.jsonl")
                rows = load_jsonl_bulk(p)
                for r in rows:
                    if int(r["ts_ms"]) >= t90_c and folder != "bybit_funding":
                        for k in ("open_e8", "high_e8", "low_e8", "close_e8", "turnover_e8", "quote_volume_e8"):
                            if k in r:
                                r[k] = 1
                    elif int(r["ts_ms"]) > t90_c and folder == "bybit_funding":
                        r["funding_rate_e8"] = 9_999_999
                write_jsonl_canonical(p, rows)
        out2 = scan_m6_signals(load_sim_datastore(d))
        assert [s for s in out2.signals if s.t_close_ms <= t90_c] == snap_sig
        print(json.dumps({"self_test": "PASS", "module": "m6_signals", "signals": len(out.signals), "placebo_oos": len(out.placebo_pool_oos)}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for m6_signals self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV M6 signals scanner")
    p.add_argument("--self-test", action="store_true", help="Run offline M6 signal self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
