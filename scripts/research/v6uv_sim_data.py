#!/usr/bin/env python3
"""Deterministic E8 offline data loader and market context for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse
import ast
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

try:
    from v6uv_common import E8, parse_e8, write_json_canonical, write_jsonl_canonical, write_text_lf
except ImportError:
    from scripts.research.v6uv_common import E8, parse_e8, write_json_canonical, write_jsonl_canonical, write_text_lf

MS_5M, MS_15M, MS_1H, MS_4H, MS_24H = 300_000, 900_000, 3_600_000, 14_400_000, 86_400_000
Q3_START_MS, Q4_START_MS = 1_782_864_000_000, 1_790_812_800_000


def quantize_tick_up(price_e8: int, tick_e8: int) -> int:
    """Round price_e8 up to the nearest positive tick_e8 multiple."""
    if tick_e8 <= 0:
        raise ValueError(f"tick_e8 must be positive, got {tick_e8}")
    return 0 if price_e8 <= 0 else ((price_e8 + tick_e8 - 1) // tick_e8) * tick_e8


def quantize_tick_down(price_e8: int, tick_e8: int) -> int:
    """Round price_e8 down to the nearest positive tick_e8 multiple."""
    if tick_e8 <= 0:
        raise ValueError(f"tick_e8 must be positive, got {tick_e8}")
    return 0 if price_e8 <= 0 else (price_e8 // tick_e8) * tick_e8


def quantize_qty_down(qty_e8: int, step_e8: int) -> int:
    """Round qty_e8 down to the nearest positive step_e8 multiple."""
    if step_e8 <= 0:
        raise ValueError(f"step_e8 must be positive, got {step_e8}")
    return 0 if qty_e8 <= 0 else (qty_e8 // step_e8) * step_e8


@dataclass(slots=True)
class InstrumentSpec:
    """Static instrument filters and funding defaults in E8 integers."""

    symbol: str; tick_size_e8: int; qty_step_e8: int; min_order_qty_e8: int; min_notional_e8: int; default_funding_interval_hours: int


@dataclass(slots=True)
class Kline15mSeries:
    """Parallel E8 arrays and O(1) prefix sums for 15m klines."""

    ts_ms: list[int]; open_e8: list[int]; high_e8: list[int]; low_e8: list[int]; close_e8: list[int]; volume_e8: list[int]; turnover_e8: list[int]; pref_vol_e8: list[int]; pref_turn_e8: list[int]


def _fast_index(ts_list: list[int], start_ts: int, step_ms: int, contiguous: bool, target: int) -> int:
    n = len(ts_list)
    if n == 0:
        return -1
    if contiguous and target >= start_ts:
        off = target - start_ts
        if off % step_ms != 0:
            return -1
        idx = off // step_ms
        return idx if idx < n and ts_list[idx] == target else -1
    idx = bisect_left(ts_list, target)
    return idx if idx < n and ts_list[idx] == target else -1


@dataclass(slots=True)
class Ohlc15mSeries:
    """Parallel E8 arrays for 15m mark or index prices with fast ts lookup."""

    ts_ms: list[int]; open_e8: list[int]; high_e8: list[int]; low_e8: list[int]; close_e8: list[int]; start_ts_ms: int; contiguous: bool

    def index_at(self, ts_ms: int) -> int:
        """Return bar index matching exact open ts_ms, or -1 if absent."""
        return _fast_index(self.ts_ms, self.start_ts_ms, MS_15M, self.contiguous, ts_ms)


@dataclass(slots=True)
class Binance1hSeries:
    """Parallel E8 arrays and O(1) quote-volume prefix sum for Binance 1h."""

    ts_ms: list[int]; close_e8: list[int]; quote_vol_e8: list[int]; taker_buy_qvol_e8: list[int]; taker_buy_share_e8: list[int]; pref_qvol_e8: list[int]


@dataclass(slots=True)
class FundingSeries:
    """Parallel arrays for Bybit funding settlement events."""

    ts_ms: list[int]; rate_e8: list[int]; interval_hours: list[int]


@dataclass(slots=True)
class Kline5mSeries:
    """Parallel E8 arrays for 5m execution klines with fast ts lookup."""

    ts_ms: list[int]; open_e8: list[int]; high_e8: list[int]; low_e8: list[int]; close_e8: list[int]; start_ts_ms: int; contiguous: bool

    def index_at(self, ts_ms: int) -> int:
        """Return 5m bar index matching exact open ts_ms, or -1 if absent."""
        return _fast_index(self.ts_ms, self.start_ts_ms, MS_5M, self.contiguous, ts_ms)


@dataclass(slots=True)
class BtcContext:
    """Causal anchor regime and rapid-pump filter context in E8 integers."""

    anchor_symbol: str; ts_ms: list[int]; close_e8: list[int]; blocked_by_ts: dict[int, bool]

    def is_blocked(self, bar_ts_ms: int) -> bool:
        """Return True if anchor 15m bar triggers 4h>=+3% or 1h>=+1.5% block."""
        return self.blocked_by_ts.get(bar_ts_ms, False)

    def regime_30d(self, ts_ms: int) -> str:
        """Return causal 30-day anchor return regime (BULL, NEUTRAL, BEAR) at ts_ms."""
        b = bisect_right(self.ts_ms, ts_ms - MS_15M) - 1
        if b <= 0:
            return "NEUTRAL"
        c_now, c_prev = self.close_e8[b], self.close_e8[max(0, b - 2880)]
        if c_prev <= 0:
            return "NEUTRAL"
        diff_100 = (c_now - c_prev) * 100
        return "BULL" if diff_100 >= 5 * c_prev else ("BEAR" if diff_100 <= -5 * c_prev else "NEUTRAL")


def load_jsonl_bulk(path: Path) -> list[dict[str, Any]]:
    """Fast bulk JSONL parser preserving exact integer/string fields."""
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    return json.loads("[" + ",".join(lines) + "]") if lines else []


def _is_contiguous(ts_list: list[int], step_ms: int) -> bool:
    return all(ts_list[i] - ts_list[i - 1] == step_ms for i in range(1, len(ts_list)))


def _prefix_sums(vals: list[int]) -> list[int]:
    pref, acc = [0], 0
    for v in vals:
        acc += v
        pref.append(acc)
    return pref


@dataclass
class SimDataStore:
    """Lazy-cached offline E8 datastore restricted to verified native crypto universe."""

    data_dir: Path; window_start_ms: int; window_end_ms: int; mid_ms: int; window_start_utc: str; window_end_utc: str
    anchor_symbol: str; selected_count: int; pure_crypto_count: int; rejected_meta_count: int; rejected_binance_count: int
    symbols: list[str]; specs: dict[str, InstrumentSpec]
    _k15: dict[str, Kline15mSeries] = field(default_factory=dict, repr=False)
    _m15: dict[str, Ohlc15mSeries] = field(default_factory=dict, repr=False)
    _i15: dict[str, Ohlc15mSeries] = field(default_factory=dict, repr=False)
    _b1h: dict[str, Binance1hSeries] = field(default_factory=dict, repr=False)
    _fund: dict[str, FundingSeries] = field(default_factory=dict, repr=False)
    _k5: dict[str, Kline5mSeries] = field(default_factory=dict, repr=False)
    _l5_cache: dict[str, dict[str, Any]] | None = field(default=None, repr=False)

    def get_kline_15m(self, symbol: str) -> Kline15mSeries:
        """Load and cache 15m kline series with prefix sums for symbol."""
        if symbol not in self._k15:
            rows = load_jsonl_bulk(Path(self.data_dir, "bybit_kline_15m", f"{symbol}.jsonl"))
            vo, tu = [int(r["volume_e8"]) for r in rows], [int(r["turnover_e8"]) for r in rows]
            self._k15[symbol] = Kline15mSeries(
                [int(r["ts_ms"]) for r in rows], [int(r["open_e8"]) for r in rows], [int(r["high_e8"]) for r in rows],
                [int(r["low_e8"]) for r in rows], [int(r["close_e8"]) for r in rows], vo, tu, _prefix_sums(vo), _prefix_sums(tu),
            )
        return self._k15[symbol]

    def _load_ohlc(self, subdir: str, cache: dict[str, Ohlc15mSeries], symbol: str) -> Ohlc15mSeries:
        if symbol not in cache:
            rows = load_jsonl_bulk(Path(self.data_dir, subdir, f"{symbol}.jsonl"))
            ts = [int(r["ts_ms"]) for r in rows]
            cache[symbol] = Ohlc15mSeries(
                ts, [int(r["open_e8"]) for r in rows], [int(r["high_e8"]) for r in rows], [int(r["low_e8"]) for r in rows],
                [int(r["close_e8"]) for r in rows], ts[0] if ts else 0, _is_contiguous(ts, MS_15M),
            )
        return cache[symbol]

    def get_mark_15m(self, symbol: str) -> Ohlc15mSeries:
        """Load and cache Bybit 15m mark price series."""
        return self._load_ohlc("bybit_mark_15m", self._m15, symbol)

    def get_index_15m(self, symbol: str) -> Ohlc15mSeries:
        """Load and cache Bybit 15m index price series."""
        return self._load_ohlc("bybit_index_15m", self._i15, symbol)

    def get_binance_1h(self, symbol: str) -> Binance1hSeries:
        """Load and cache Binance 1h kline/taker series with quote-vol prefix sum."""
        if symbol not in self._b1h:
            rows = load_jsonl_bulk(Path(self.data_dir, "binance_1h", f"{symbol}.jsonl"))
            qv = [int(r["quote_volume_e8"]) for r in rows]
            self._b1h[symbol] = Binance1hSeries(
                [int(r["ts_ms"]) for r in rows], [int(r["close_e8"]) for r in rows], qv,
                [int(r["taker_buy_quote_volume_e8"]) for r in rows], [int(r["taker_buy_share_e8"]) for r in rows], _prefix_sums(qv),
            )
        return self._b1h[symbol]

    def get_funding(self, symbol: str) -> FundingSeries:
        """Load and cache Bybit funding settlements resolving null interval to spec default."""
        if symbol not in self._fund:
            rows = load_jsonl_bulk(Path(self.data_dir, "bybit_funding", f"{symbol}.jsonl"))
            div = self.specs[symbol].default_funding_interval_hours
            self._fund[symbol] = FundingSeries(
                [int(r["ts_ms"]) for r in rows], [int(r["funding_rate_e8"]) for r in rows],
                [div if r.get("inferred_interval_hours") is None else int(r["inferred_interval_hours"]) for r in rows],
            )
        return self._fund[symbol]

    def get_kline_5m(self, symbol: str) -> Kline5mSeries:
        """Load and cache Bybit 5m execution kline series."""
        if symbol not in self._k5:
            rows = load_jsonl_bulk(Path(self.data_dir, "bybit_kline_5m", f"{symbol}.jsonl"))
            ts = [int(r["ts_ms"]) for r in rows]
            self._k5[symbol] = Kline5mSeries(
                ts, [int(r["open_e8"]) for r in rows], [int(r["high_e8"]) for r in rows], [int(r["low_e8"]) for r in rows],
                [int(r["close_e8"]) for r in rows], ts[0] if ts else 0, _is_contiguous(ts, MS_5M),
            )
        return self._k5[symbol]

    def get_l5_census(self) -> dict[str, dict[str, Any]]:
        """Load and cache L5 census symbol map keyed by symbol."""
        if self._l5_cache is None:
            rep = json.loads(Path(self.data_dir, "census", "l5_census_report.json").read_text(encoding="utf-8"))
            self._l5_cache = {str(item["symbol"]): item for item in rep.get("symbols", [])}
        return self._l5_cache


def load_sim_datastore(data_dir: str | Path) -> SimDataStore:
    """Build SimDataStore from manifest and snapshot using strictly native crypto metadata."""
    base = Path(data_dir)
    manifest = json.loads(Path(base, "census", "download_manifest.json").read_text(encoding="utf-8"))
    snap = json.loads(Path(base, "census", "bybit_instruments_snapshot.json").read_text(encoding="utf-8"))
    inst_map = {str(x["symbol"]): x for x in snap.get("instruments", [])}
    anchors = manifest.get("regime_anchors", [])
    if not anchors:
        raise ValueError("download_manifest.json missing regime_anchors")
    anchor_symbol = str(anchors[0])
    w_start, w_end = int(manifest["window_start_ms"]), int(manifest["window_end_ms"])
    selected, symbols, specs = manifest.get("selected_symbols", []), [], {}
    pure_crypto, rej_meta, rej_bin = 0, 0, 0
    for entry in selected:
        sym = str(entry["symbol"]) if isinstance(entry, dict) else str(entry)
        inst = inst_map.get(sym)
        if not inst or not (inst.get("contractType") == "LinearPerpetual" and inst.get("quoteCoin") == "USDT" and inst.get("symbolType", "") in ("", "innovation") and inst.get("marketRegion", "") == ""):
            rej_meta += 1
            continue
        pure_crypto += 1
        bin_path = Path(base, "binance_1h", f"{sym}.jsonl")
        if not bin_path.exists() or bin_path.stat().st_size == 0:
            rej_bin += 1
            continue
        pf, lf = inst["priceFilter"], inst["lotSizeFilter"]
        specs[sym] = InstrumentSpec(
            sym, parse_e8(pf["tickSize"]), parse_e8(lf["qtyStep"]),
            parse_e8(lf["minOrderQty"]), parse_e8(lf["minNotionalValue"]), max(1, int(inst.get("fundingInterval", 480)) // 60),
        )
        symbols.append(sym)
    symbols.sort()
    if anchor_symbol not in specs:
        raise ValueError(f"Anchor symbol {anchor_symbol} excluded from filtered universe")
    return SimDataStore(
        base, w_start, w_end, (w_start + w_end) // 2, str(manifest.get("window_start_utc", "")),
        str(manifest.get("window_end_utc", "")), anchor_symbol, len(selected), pure_crypto, rej_meta, rej_bin, symbols, specs,
    )


def build_btc_context(store: SimDataStore) -> BtcContext:
    """Precompute causal anchor 15m pump blocks (4h >= +3%, 1h >= +1.5%) and closes."""
    k15 = store.get_kline_15m(store.anchor_symbol)
    ts, cl, blocked = k15.ts_ms, k15.close_e8, {}
    for b in range(len(ts)):
        b4 = b >= 16 and ts[b] - ts[b - 16] == 16 * MS_15M and cl[b - 16] > 0 and (cl[b] - cl[b - 16]) * 10_000 >= 300 * cl[b - 16]
        b1 = b >= 4 and ts[b] - ts[b - 4] == 4 * MS_15M and cl[b - 4] > 0 and (cl[b] - cl[b - 4]) * 10_000 >= 150 * cl[b - 4]
        blocked[ts[b]] = b4 or b1
    return BtcContext(store.anchor_symbol, ts, cl, blocked)


def assert_zero_float_ast(file_path: str | Path) -> None:
    """Verify via AST that file_path contains zero Div nodes, float literals, or float identifiers."""
    tree = ast.parse(Path(file_path).read_text(encoding="utf-8"), filename=str(file_path))
    bad = "flo" + "at"
    for n in ast.walk(tree):
        if isinstance(n, ast.Div) or (isinstance(n, ast.Constant) and type(n.value).__name__ == bad):
            raise AssertionError(f"Disallowed float/Div at {file_path}:{getattr(n, 'lineno', 0)}")
        if (isinstance(n, ast.Name) and n.id == bad) or (isinstance(n, ast.Attribute) and n.attr == bad):
            raise AssertionError(f"Disallowed {bad} identifier at {file_path}:{n.lineno}")


def _run_self_test() -> int:
    """Verify metadata filtering, prefix sums, shifted Ohlc15m alignment, BtcContext, and zero-float AST."""
    assert_zero_float_ast(__file__)
    assert quantize_tick_up(105, 10) == 110 and quantize_tick_down(109, 10) == 100 and quantize_qty_down(199, 50) == 150
    with tempfile.TemporaryDirectory() as tmp:
        d, ws, we = Path(tmp), 1_766_354_400_000, 1_797_890_400_000
        write_json_canonical(Path(d, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "regime_anchors": ["ANCHOR0USDT"], "selected_symbols": [{"symbol": s} for s in ("ANCHOR0USDT", "ASSET1USDT", "EQTY0USDT", "NOBIN0USDT")]})
        def _inst(s: str, st: str, mr: str, iv: int) -> dict[str, Any]:
            return {"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": st, "marketRegion": mr, "fundingInterval": iv, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.1", "minOrderQty": "0.1", "minNotionalValue": "5"}}
        write_json_canonical(Path(d, "census", "bybit_instruments_snapshot.json"), {"instruments": [_inst("ANCHOR0USDT", "", "", 480), _inst("ASSET1USDT", "innovation", "", 60), _inst("EQTY0USDT", "stock", "US", 480), _inst("NOBIN0USDT", "", "", 480)]})
        k15 = [{"ts_ms": ws + i * MS_15M, "open_e8": 100 * E8, "high_e8": 101 * E8, "low_e8": 99 * E8, "close_e8": (102 * E8 if i == 16 else 100 * E8), "volume_e8": 10 * E8, "turnover_e8": 1000 * E8} for i in range(20)]
        m15 = [{"ts_ms": ws + (i - 2) * MS_15M, "open_e8": 100 * E8, "high_e8": 100 * E8, "low_e8": 100 * E8, "close_e8": 100 * E8} for i in range(22)]
        b1h = [{"ts_ms": ws + i * MS_1H, "close_e8": 100 * E8, "quote_volume_e8": 500 * E8, "taker_buy_quote_volume_e8": 250 * E8, "taker_buy_share_e8": 50_000_000} for i in range(6)]
        for sym in ("ANCHOR0USDT", "ASSET1USDT"):
            write_jsonl_canonical(Path(d, "bybit_kline_15m", f"{sym}.jsonl"), k15)
            write_jsonl_canonical(Path(d, "bybit_mark_15m", f"{sym}.jsonl"), m15)
            write_jsonl_canonical(Path(d, "binance_1h", f"{sym}.jsonl"), b1h)
        write_jsonl_canonical(Path(d, "bybit_funding", "ASSET1USDT.jsonl"), [{"ts_ms": ws, "funding_rate_e8": -50_000, "inferred_interval_hours": None}])
        st = load_sim_datastore(d)
        assert st.symbols == ["ANCHOR0USDT", "ASSET1USDT"] and st.mid_ms == (ws + we) // 2 and st.rejected_meta_count == 1 and st.rejected_binance_count == 1
        assert st.get_kline_15m("ASSET1USDT").pref_turn_e8[5] == 5000 * E8 and st.get_mark_15m("ASSET1USDT").index_at(ws) == 2 and st.get_funding("ASSET1USDT").interval_hours[0] == 1
        ctx = build_btc_context(st)
        assert ctx.is_blocked(ws + 16 * MS_15M) and not ctx.is_blocked(ws + 15 * MS_15M) and ctx.regime_30d(ws + 17 * MS_15M) == "NEUTRAL"
    print(json.dumps({"self_test": "PASS", "module": "v6uv_sim_data"}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_sim_data self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV E8 data loader")
    p.add_argument("--self-test", action="store_true", help="Run offline datastore self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
