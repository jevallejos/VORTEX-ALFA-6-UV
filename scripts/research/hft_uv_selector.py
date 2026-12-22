#!/usr/bin/env python3
"""Offline and live Layer 0 ultra-volatile perpetual selector for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse, json, sys, urllib.parse
from pathlib import Path
from typing import Any

try:
    from .v6uv_common import E8, bps_e8, div_e8, div_round_half_even, http_get_json, median_e8, mul_e8, parse_e8, utc_now_iso, write_json_canonical
    from .v6uv_progress import ProgressBar
except ImportError:
    _DIR = str(Path(__file__).resolve().parent)
    sys.path.insert(0, _DIR) if _DIR not in sys.path else None
    from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, http_get_json, median_e8, mul_e8, parse_e8, utc_now_iso, write_json_canonical
    from v6uv_progress import ProgressBar

BYBIT_BASE_URL, WS_URL = "https://api.bybit.com", "wss://stream.bybit.com/v5/public/linear"
MAX_MIN_NOTIONAL_E8, MAX_TICK_BPS_E8, MAX_BASIS_BPS_E8, DEPTH_BAND_BPS_E8 = 550_000_000, 150_000_000, 10_000_000_000, 1_000_000_000


def compute_mid_e8(best_bid_e8: int, best_ask_e8: int) -> int:
    """Compute exact E8 mid-price using round-half-to-even."""
    return div_round_half_even(best_bid_e8 + best_ask_e8, 2)


def compute_tick_bps_e8(tick_size_e8: int, mid_e8: int) -> int:
    """Compute tick-size-to-mid ratio in bps * E8."""
    return bps_e8(tick_size_e8, mid_e8)


def compute_basis_bps_e8(mark_e8: int, index_e8: int) -> int:
    """Compute (mark - index) / index in bps * E8."""
    return bps_e8(mark_e8 - index_e8, index_e8)


def compute_range_24h_bps_e8(high24h_e8: int, low24h_e8: int, prev24h_e8: int) -> int:
    """Compute 24h range relative to prevPrice24h in bps * E8."""
    return bps_e8(high24h_e8 - low24h_e8, prev24h_e8)


def _require_side(side: str) -> None:
    if side not in ("ask", "bid"):
        raise ValueError(f"Invalid side: {side!r}")


def walk_book_bps_e8(levels: list[tuple[int, int]], mid_e8: int, clip_usd_e8: int, side: str) -> int | None:
    """Compute effective slippage in bps * E8 to fill clip_usd_e8 across book levels."""
    _require_side(side)
    if mid_e8 <= 0 or clip_usd_e8 <= 0:
        return None
    rem_e16, filled_qty_e8 = clip_usd_e8 * E8, 0
    for px_e8, qty_e8 in sorted(((p, q) for p, q in levels if p > 0 and q > 0), key=lambda x: x[0], reverse=(side == "bid")):
        lvl_e16 = px_e8 * qty_e8
        if lvl_e16 <= rem_e16:
            filled_qty_e8, rem_e16 = filled_qty_e8 + qty_e8, rem_e16 - lvl_e16
        else:
            filled_qty_e8, rem_e16 = filled_qty_e8 + div_round_half_even(rem_e16, px_e8), 0
            break
    if rem_e16 > 0 or filled_qty_e8 <= 0:
        return None
    exec_px_e8 = div_e8(clip_usd_e8, filled_qty_e8)
    return bps_e8(exec_px_e8 - mid_e8, mid_e8) if side == "ask" else bps_e8(mid_e8 - exec_px_e8, mid_e8)


def depth_within_bps_usd_e8(levels: list[tuple[int, int]], mid_e8: int, max_bps_e8: int, side: str) -> int:
    """Sum notional USD * E8 of book levels within max_bps_e8 of mid_e8."""
    _require_side(side)
    if mid_e8 <= 0:
        return 0
    total_e16 = sum(
        px_e8 * qty_e8 for px_e8, qty_e8 in levels
        if px_e8 > 0 and qty_e8 > 0 and (bps_e8(px_e8 - mid_e8, mid_e8) if side == "ask" else bps_e8(mid_e8 - px_e8, mid_e8)) <= max_bps_e8
    )
    return div_round_half_even(total_e16, E8)


def evaluate_orderbook_snapshot_e8(
    bids: list[tuple[int, int]], asks: list[tuple[int, int]], clip_usd_e8: int, depth_band_bps_e8: int = DEPTH_BAND_BPS_E8
) -> dict[str, Any]:
    """Validate one L2 snapshot and compute mid, walk slippage, and 10bps depth."""
    cbids = sorted(((p, q) for p, q in bids if p > 0 and q > 0), key=lambda x: x[0], reverse=True)
    casks = sorted(((p, q) for p, q in asks if p > 0 and q > 0), key=lambda x: x[0])
    if not cbids or not casks:
        return {"valid": False, "crossed": False, "unfillable": False}
    if cbids[0][0] >= casks[0][0]:
        return {"valid": False, "crossed": True, "unfillable": False}
    mid_e8 = compute_mid_e8(cbids[0][0], casks[0][0])
    wa, wb = walk_book_bps_e8(casks, mid_e8, clip_usd_e8, "ask"), walk_book_bps_e8(cbids, mid_e8, clip_usd_e8, "bid")
    if wa is None or wb is None:
        return {"valid": False, "crossed": False, "unfillable": True, "mid_e8": mid_e8}
    da, db = depth_within_bps_usd_e8(casks, mid_e8, depth_band_bps_e8, "ask"), depth_within_bps_usd_e8(cbids, mid_e8, depth_band_bps_e8, "bid")
    return {
        "valid": True, "crossed": False, "unfillable": False, "mid_e8": mid_e8,
        "walk_ask_bps_e8": wa, "walk_bid_bps_e8": wb, "walk_max_bps_e8": max(wa, wb),
        "depth_ask_10bps_usd_e8": da, "depth_bid_10bps_usd_e8": db, "min_depth_10bps_usd_e8": min(da, db),
    }


def _try_parse_e8(raw: Any) -> int | None:
    if isinstance(raw, str) and not raw.strip():
        return None
    try:
        return parse_e8(raw)
    except ValueError:
        return None


def _pick(mapping: dict[str, Any], *keys: str) -> Any:
    return next((mapping[k] for k in keys if k in mapping and mapping[k] not in (None, "")), None)


def _extract_raw_fields(inst: dict[str, Any], ticker: dict[str, Any]) -> dict[str, Any]:
    pf = inst.get("priceFilter") if isinstance(inst.get("priceFilter"), dict) else {}
    lsf = inst.get("lotSizeFilter") if isinstance(inst.get("lotSizeFilter"), dict) else {}
    raw_mn = lsf["minNotionalValue"] if lsf.get("minNotionalValue") not in (None, "") else inst.get("minNotionalValue")
    raw_tk = pf["tickSize"] if pf.get("tickSize") not in (None, "") else inst.get("tickSize")
    raw_st = lsf["qtyStep"] if lsf.get("qtyStep") not in (None, "") else inst.get("qtyStep")
    bid1, ask1, last_e8 = _try_parse_e8(ticker.get("bid1Price")), _try_parse_e8(ticker.get("ask1Price")), _try_parse_e8(ticker.get("lastPrice"))
    tmid_e8 = compute_mid_e8(bid1, ask1) if (bid1 is not None and ask1 is not None and bid1 > 0 and ask1 > 0) else last_e8
    step_e8 = _try_parse_e8(raw_st)
    idx_e8, mrk_e8 = _try_parse_e8(_pick(ticker, "indexPrice", "indexPx")), _try_parse_e8(_pick(ticker, "markPrice", "markPx"))
    prv_e8, hi_e8, lo_e8 = _try_parse_e8(_pick(ticker, "prevPrice24h", "prev24h")), _try_parse_e8(_pick(ticker, "highPrice24h", "high24h")), _try_parse_e8(_pick(ticker, "lowPrice24h", "low24h"))
    return {
        "symbol": str(inst.get("symbol") or "").strip(), "symbol_type": str(inst.get("symbolType") or ""),
        "tick_size_e8": _try_parse_e8(raw_tk), "qty_step_e8": step_e8, "min_notional_e8": _try_parse_e8(raw_mn),
        "last_px_e8": last_e8, "ticker_mid_e8": tmid_e8, "turnover24h_e8": _try_parse_e8(ticker.get("turnover24h")),
        "index_e8": idx_e8, "mark_e8": mrk_e8, "prev24h_e8": prv_e8, "high24h_e8": hi_e8, "low24h_e8": lo_e8,
        "min_order_usd_e8": mul_e8(step_e8, last_e8) if (step_e8 and last_e8 and step_e8 > 0 and last_e8 > 0) else None,
        "basis_bps_e8": compute_basis_bps_e8(mrk_e8, idx_e8) if (mrk_e8 and idx_e8 and mrk_e8 > 0 and idx_e8 > 0) else None,
        "range_24h_bps_e8": compute_range_24h_bps_e8(hi_e8, lo_e8, prv_e8) if (prv_e8 and prv_e8 > 0 and hi_e8 is not None and lo_e8 is not None and lo_e8 >= 0 and hi_e8 >= lo_e8) else None,
        "funding_rate_e8": _try_parse_e8(ticker.get("fundingRate") or "0") or 0, "funding_interval_min": int(inst.get("fundingInterval") or 480),
    }


def _eval_gates_1_to_5(inst: dict[str, Any], ticker: dict[str, Any] | None, min_vol_byb_usd_e8: int) -> tuple[int, dict[str, Any] | None]:
    sym = str(inst.get("symbol") or "").strip()
    if (not sym or inst.get("contractType") != "LinearPerpetual" or inst.get("quoteCoin") != "USDT"
            or inst.get("status") != "Trading" or (inst.get("symbolType") or "") not in ("", "innovation") or (inst.get("marketRegion") or "") != ""):
        return 0, None
    if not isinstance(ticker, dict):
        return 1, None
    f = _extract_raw_fields(inst, ticker)
    if f["min_notional_e8"] is None or f["min_notional_e8"] < 0 or f["min_notional_e8"] > MAX_MIN_NOTIONAL_E8 or f["min_order_usd_e8"] is None or f["min_order_usd_e8"] > MAX_MIN_NOTIONAL_E8:
        return 1, None
    tk_e8, tmid_e8 = f["tick_size_e8"], f["ticker_mid_e8"]
    if tk_e8 is None or tk_e8 <= 0 or tmid_e8 is None or tmid_e8 <= 0 or compute_tick_bps_e8(tk_e8, tmid_e8) > MAX_TICK_BPS_E8:
        return 2, None
    if f["turnover24h_e8"] is None or f["turnover24h_e8"] < min_vol_byb_usd_e8:
        return 3, None
    if f["basis_bps_e8"] is None or f["range_24h_bps_e8"] is None or abs(f["basis_bps_e8"]) > MAX_BASIS_BPS_E8:
        return 4, None
    return 5, f


def _extract_anchor_fields(inst: dict[str, Any], ticker: dict[str, Any]) -> dict[str, Any] | None:
    f = _extract_raw_fields(inst, ticker)
    if not f["symbol"] or not f["tick_size_e8"] or f["tick_size_e8"] <= 0 or f["min_order_usd_e8"] is None or f["basis_bps_e8"] is None or f["range_24h_bps_e8"] is None:
        return None
    f["min_notional_e8"] = f["min_notional_e8"] if f["min_notional_e8"] is not None else 0
    f["turnover24h_e8"] = f["turnover24h_e8"] if f["turnover24h_e8"] is not None else 0
    return f


def _build_symbol_entry(
    f: dict[str, Any], ob_samples: list[tuple[list[tuple[int, int]], list[tuple[int, int]]]],
    role: str, clip_usd_e8: int, max_walk_bps_e8: int, *, enforce_gate6: bool,
) -> dict[str, Any] | None:
    if not ob_samples:
        return None
    evals = [evaluate_orderbook_snapshot_e8(bids, asks, clip_usd_e8) for bids, asks in ob_samples]
    if any(not ev["valid"] for ev in evals):
        return None
    med_mid, med_wa, med_wb, med_da, med_db = (
        int(median_e8([e[k] for e in evals]))  # type: ignore[arg-type]
        for k in ("mid_e8", "walk_ask_bps_e8", "walk_bid_bps_e8", "depth_ask_10bps_usd_e8", "depth_bid_10bps_usd_e8")
    )
    tick_bps_e8, walk_max_bps_e8, min_depth_e8 = compute_tick_bps_e8(f["tick_size_e8"], med_mid), max(med_wa, med_wb), min(med_da, med_db)
    if enforce_gate6 and (tick_bps_e8 > MAX_TICK_BPS_E8 or walk_max_bps_e8 > max_walk_bps_e8 or min_depth_e8 < 5 * clip_usd_e8):
        return None
    return {
        "symbol": f["symbol"], "role": role, "symbol_type": f["symbol_type"], "tick_size_e8": f["tick_size_e8"],
        "qty_step_e8": f["qty_step_e8"], "min_notional_e8": f["min_notional_e8"], "min_order_usd_e8": f["min_order_usd_e8"],
        "last_px_e8": f["last_px_e8"], "mid_px_e8": med_mid, "mark_px_e8": f["mark_e8"], "index_px_e8": f["index_e8"],
        "high24h_e8": f["high24h_e8"], "low24h_e8": f["low24h_e8"], "prev24h_e8": f["prev24h_e8"], "turnover24h_e8": f["turnover24h_e8"],
        "funding_rate_e8": f["funding_rate_e8"], "funding_interval_min": f["funding_interval_min"], "tick_bps_e8": tick_bps_e8,
        "basis_bps_e8": f["basis_bps_e8"], "range_24h_bps_e8": f["range_24h_bps_e8"], "walk_ask_bps_e8": med_wa,
        "walk_bid_bps_e8": med_wb, "walk_max_bps_e8": walk_max_bps_e8, "depth_ask_10bps_usd_e8": med_da,
        "depth_bid_10bps_usd_e8": med_db, "min_depth_10bps_usd_e8": min_depth_e8,
    }


def select_universe_offline(
    instruments: list[dict[str, Any]], tickers_by_sym: dict[str, dict[str, Any]],
    ob_samples_by_sym: dict[str, list[tuple[list[tuple[int, int]], list[tuple[int, int]]]]],
    *, anchor_symbol: str = "BTCUSDT", max_uv_symbols: int = 10,
    min_vol_byb_usd_e8: int = 20_000_000 * E8, clip_usd_e8: int = 500 * E8, max_walk_bps_e8: int = 5 * E8,
) -> dict[str, Any]:
    """Run Layer 0 Gates 1-6 offline and return canonical session manifest dictionary."""
    stage_keys = ("pass_gate1_native_crypto", "pass_gate2_contract_hygiene", "pass_gate3_tick_guard", "pass_gate4_turnover_24h", "pass_gate5_basis_guard")
    funnel = {"total_linear_instruments": len(instruments), **{k: 0 for k in stage_keys}, "pass_gate6_book_depth": 0, "selected_total": 0, "selected_uv_count": 0}
    inst_by_sym, gate6_entries = {}, []
    for inst in instruments:
        sym = str(inst.get("symbol") or "").strip()
        if sym and sym not in inst_by_sym:
            inst_by_sym[sym] = inst
        stage, parsed = _eval_gates_1_to_5(inst, tickers_by_sym.get(sym), min_vol_byb_usd_e8)
        for idx, key in enumerate(stage_keys, start=1):
            funnel[key] += int(stage >= idx)
        if stage >= 5 and parsed is not None:
            entry = _build_symbol_entry(parsed, ob_samples_by_sym.get(sym, []), "UV_CANDIDATE", clip_usd_e8, max_walk_bps_e8, enforce_gate6=True)
            if entry is not None:
                funnel["pass_gate6_book_depth"] += 1
                gate6_entries.append(entry)
    uv_entries = sorted((e for e in gate6_entries if e["symbol"] != anchor_symbol), key=lambda e: (-e["range_24h_bps_e8"], e["symbol"]))[: max(0, max_uv_symbols)]
    symbols: list[dict[str, Any]] = []
    if anchor_symbol in inst_by_sym and anchor_symbol in tickers_by_sym:
        ap = _extract_anchor_fields(inst_by_sym[anchor_symbol], tickers_by_sym[anchor_symbol])
        ae = _build_symbol_entry(ap, ob_samples_by_sym.get(anchor_symbol, []), "REGIME_ANCHOR", clip_usd_e8, max_walk_bps_e8, enforce_gate6=False) if ap else None
        symbols.extend([ae] if ae is not None else [])
    symbols.extend(uv_entries)
    funnel["selected_uv_count"], funnel["selected_total"] = len(uv_entries), len(symbols)
    return {
        "anchor_symbol": anchor_symbol, "clip_usd_e8": clip_usd_e8, "created_utc": utc_now_iso(), "funnel": funnel,
        "max_uv_symbols": max_uv_symbols, "max_walk_bps_e8": max_walk_bps_e8, "min_depth_10bps_usd_e8": 5 * clip_usd_e8,
        "min_vol_byb_usd_e8": min_vol_byb_usd_e8, "samples": max((len(v) for v in ob_samples_by_sym.values()), default=0),
        "symbols": symbols, "topics": [t for e in symbols for t in (f"orderbook.50.{e['symbol']}", f"publicTrade.{e['symbol']}", f"tickers.{e['symbol']}")], "ws_url": WS_URL,
    }


def _bybit_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    url = f"{BYBIT_BASE_URL}{path}?{urllib.parse.urlencode(params)}"
    resp = http_get_json(url)
    payload = resp.get("data")
    if not resp.get("ok") or not isinstance(payload, dict) or payload.get("retCode") != 0:
        raise RuntimeError(f"Bybit API error [{url}]: status={resp.get('status')} err={resp.get('error')} data={payload}")
    return payload.get("result") if isinstance(payload.get("result"), dict) else {}


def _fetch_all_instruments() -> list[dict[str, Any]]:
    instruments, cursor, seen = [], "", set()
    while True:
        result = _bybit_get("/v5/market/instruments-info", {"category": "linear", "limit": 1000, **({"cursor": cursor} if cursor else {})})
        instruments.extend(result.get("list") or [])
        next_cursor = str(result.get("nextPageCursor") or "").strip()
        if not next_cursor or next_cursor in seen:
            break
        seen.add(next_cursor)
        cursor = next_cursor
    return instruments


def run_live_selector(
    out_dir: str | Path, max_uv_symbols: int = 10, anchor_symbol: str = "BTCUSDT",
    min_vol_byb_usd: int = 20_000_000, clip_usd: int = 500, max_walk_bps: int = 5, samples: int = 3, no_progress: bool = False,
) -> dict[str, Any]:
    """Fetch live Bybit linear universe, filter Gates 1-6, and write manifest + bootstrap JSON."""
    instruments = _fetch_all_instruments()
    tickers_by_sym = {str(t["symbol"]): t for t in (_bybit_get("/v5/market/tickers", {"category": "linear"}).get("list") or []) if isinstance(t, dict) and t.get("symbol")}
    candidates = list(dict.fromkeys(
        s for i in instruments if (s := str(i.get("symbol") or "").strip()) and _eval_gates_1_to_5(i, tickers_by_sym.get(s), min_vol_byb_usd * E8)[0] >= 5
    ))
    if anchor_symbol in {str(i.get("symbol") or "").strip() for i in instruments} and anchor_symbol in tickers_by_sym and anchor_symbol not in candidates:
        candidates.insert(0, anchor_symbol)
    ob_samples_by_sym: dict[str, list[tuple[list[tuple[int, int]], list[tuple[int, int]]]]] = {s: [] for s in candidates}
    n_rounds = max(1, int(samples))
    pb_ob = ProgressBar("orderbook.50", len(candidates) * n_rounds, enabled=not no_progress)
    for r_idx in range(n_rounds):
        for sym in candidates:
            ob = _bybit_get("/v5/market/orderbook", {"category": "linear", "symbol": sym, "limit": 50})
            ob_samples_by_sym[sym].append(([(parse_e8(p), parse_e8(q)) for p, q in (ob.get("b") or [])], [(parse_e8(p), parse_e8(q)) for p, q in (ob.get("a") or [])]))
            pb_ob.advance(1, f"r{r_idx + 1}/{n_rounds} {sym}")
    pb_ob.finish("DONE")
    manifest = select_universe_offline(
        instruments, tickers_by_sym, ob_samples_by_sym, anchor_symbol=anchor_symbol, max_uv_symbols=max_uv_symbols,
        min_vol_byb_usd_e8=min_vol_byb_usd * E8, clip_usd_e8=clip_usd * E8, max_walk_bps_e8=max_walk_bps * E8,
    )
    manifest["samples"] = n_rounds
    boot_symbols, pb_boot = {}, ProgressBar("bootstrap", len(manifest["symbols"]) * 2, enabled=not no_progress)
    for entry in manifest["symbols"]:
        sym = entry["symbol"]
        kl_list = _bybit_get("/v5/market/kline", {"category": "linear", "symbol": sym, "interval": 60, "limit": 24}).get("list") or []
        klines = sorted([{"ts_ms": int(r[0]), "o_e8": parse_e8(r[1]), "h_e8": parse_e8(r[2]), "l_e8": parse_e8(r[3]), "c_e8": parse_e8(r[4]), "v_e8": parse_e8(r[5]), "to_e8": parse_e8(r[6])} for r in kl_list], key=lambda x: x["ts_ms"])
        pb_boot.advance(1, f"kline {sym}")
        fh_list = _bybit_get("/v5/market/funding/history", {"category": "linear", "symbol": sym, "limit": 10}).get("list") or []
        fhist = sorted([{"ts_ms": int(r["fundingRateTimestamp"]), "funding_rate_e8": parse_e8(r["fundingRate"])} for r in fh_list], key=lambda x: x["ts_ms"])
        pb_boot.advance(1, f"funding {sym}")
        boot_symbols[sym] = {"funding_interval_min": entry["funding_interval_min"], "last_funding_rate_e8": fhist[-1]["funding_rate_e8"] if fhist else entry["funding_rate_e8"], "klines_1h": klines, "funding_history": fhist}
    pb_boot.finish("DONE")
    write_json_canonical(Path(out_dir).joinpath("session_manifest.json"), manifest)
    write_json_canonical(Path(out_dir).joinpath("bootstrap_context.json"), {"created_utc": utc_now_iso(), "symbols": boot_symbols})
    return manifest


def _mk_inst(sym: str, *, stype: str = "", tick: str = "0.01", step: str = "0.01", mn: str = "5") -> dict[str, Any]:
    return {"symbol": sym, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "symbolType": stype, "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": tick}, "lotSizeFilter": {"qtyStep": step, "minNotionalValue": mn}}


def _mk_tick(sym: str, last: str = "100", bid1: str = "99.99", ask1: str = "100.01", mark: str = "100.05", idx: str = "100", hi: str = "110", lo: str = "90", prev: str = "100", to: str = "30000000") -> dict[str, Any]:
    return {"symbol": sym, "lastPrice": last, "bid1Price": bid1, "ask1Price": ask1, "markPrice": mark, "indexPrice": idx, "highPrice24h": hi, "lowPrice24h": lo, "prevPrice24h": prev, "turnover24h": to, "fundingRate": "-0.0001"}


def _run_self_test() -> int:
    """Offline self-test verifying Tick_bps, walk_book, UNFILLABLE, depth, basis, Gates 1-6, and zero drift."""
    drift = max(abs(compute_mid_e8(1, 2) - 2), abs(compute_mid_e8(2, 3) - 2), abs(compute_tick_bps_e8(parse_e8("0.01"), 100 * E8) - E8), abs(compute_basis_bps_e8(parse_e8("100.5"), 100 * E8) - 50 * E8), abs(compute_range_24h_bps_e8(110 * E8, 90 * E8, 100 * E8) - 2000 * E8))
    asks = [(parse_e8("100.05"), 2 * E8), (parse_e8("100.01"), 3 * E8), (parse_e8("100.10"), 10 * E8), (parse_e8("100.11"), 50 * E8)]
    bids = [(parse_e8("99.95"), 2 * E8), (parse_e8("99.99"), 3 * E8), (parse_e8("99.90"), 10 * E8), (parse_e8("99.89"), 50 * E8)]
    wa, wb = walk_book_bps_e8(asks, 100 * E8, 500 * E8, "ask"), walk_book_bps_e8(bids, 100 * E8, 500 * E8, "bid")
    exp_qa = 3 * E8 + div_round_half_even(500 * E8 * E8 - 3 * E8 * parse_e8("100.01"), parse_e8("100.05"))
    exp_qb = 5 * E8 + div_round_half_even(500 * E8 * E8 - 3 * E8 * parse_e8("99.99") - 2 * E8 * parse_e8("99.95"), parse_e8("99.90"))
    assert wa is not None and wb is not None and walk_book_bps_e8([(parse_e8("100.01"), 4 * E8)], 100 * E8, 500 * E8, "ask") is None
    drift = max(drift, abs(wa - bps_e8(div_e8(500 * E8, exp_qa) - 100 * E8, 100 * E8)), abs(wb - bps_e8(100 * E8 - div_e8(500 * E8, exp_qb), 100 * E8)), abs(depth_within_bps_usd_e8(asks, 100 * E8, DEPTH_BAND_BPS_E8, "ask") - parse_e8("1501.13")), abs(depth_within_bps_usd_e8(bids, 100 * E8, DEPTH_BAND_BPS_E8, "bid") - parse_e8("1498.87")))
    assert evaluate_orderbook_snapshot_e8([(100 * E8, 10 * E8)], [(100 * E8, 10 * E8)], 500 * E8)["crossed"] is True
    assert evaluate_orderbook_snapshot_e8([(99 * E8, 10 * E8)], [(101 * E8, 2 * E8)], 500 * E8)["unfillable"] is True
    good_bk = ([(parse_e8("99.99"), 20 * E8), (parse_e8("99.95"), 20 * E8)], [(parse_e8("100.01"), 20 * E8), (parse_e8("100.05"), 20 * E8)])
    thin_bk, unfill_bk, btc_bk = ([(parse_e8("99.99"), 5 * E8)], [(parse_e8("100.01"), 5 * E8)]), ([(parse_e8("99.99"), 1 * E8)], [(parse_e8("100.01"), 1 * E8)]), ([(parse_e8("89999.9"), 1 * E8)], [(parse_e8("90000.1"), 1 * E8)])
    insts = [_mk_inst("BTCUSDT", tick="0.1", step="0.001"), _mk_inst("G1EQUSDT", stype="equity"), _mk_inst("G2MNUSDT", mn=""), _mk_inst("G2STUSDT", step="100"), _mk_inst("G3TKUSDT", tick="0.02"), _mk_inst("G4VLUSDT"), _mk_inst("G5BSUSDT"), _mk_inst("G6BKUSDT"), _mk_inst("G6UNFUSDT"), _mk_inst("UVLOWUSDT"), _mk_inst("UVHI2USDT"), _mk_inst("UVHI1USDT")]
    ticks = {"BTCUSDT": _mk_tick("BTCUSDT", "90000", "89999.9", "90000.1", "90005", "90000", "92000", "88000", "90000", "900000000"), "G1EQUSDT": _mk_tick("G1EQUSDT"), "G2MNUSDT": _mk_tick("G2MNUSDT"), "G2STUSDT": _mk_tick("G2STUSDT", last="1"), "G3TKUSDT": _mk_tick("G3TKUSDT"), "G4VLUSDT": _mk_tick("G4VLUSDT", to="10000000"), "G5BSUSDT": _mk_tick("G5BSUSDT", mark="102", idx="100"), "G6BKUSDT": _mk_tick("G6BKUSDT"), "G6UNFUSDT": _mk_tick("G6UNFUSDT"), "UVLOWUSDT": _mk_tick("UVLOWUSDT", hi="105", lo="100"), "UVHI2USDT": _mk_tick("UVHI2USDT", hi="115", lo="100"), "UVHI1USDT": _mk_tick("UVHI1USDT", hi="115", lo="100")}
    obs = {"BTCUSDT": [btc_bk] * 3, "G6BKUSDT": [thin_bk] * 3, "G6UNFUSDT": [good_bk, good_bk, unfill_bk], "UVLOWUSDT": [good_bk] * 3, "UVHI2USDT": [good_bk] * 3, "UVHI1USDT": [good_bk] * 3}
    man = select_universe_offline(insts, ticks, obs, anchor_symbol="BTCUSDT", max_uv_symbols=2)
    f = man["funnel"]
    assert (f["total_linear_instruments"], f["pass_gate1_native_crypto"], f["pass_gate2_contract_hygiene"], f["pass_gate3_tick_guard"], f["pass_gate4_turnover_24h"], f["pass_gate5_basis_guard"], f["pass_gate6_book_depth"], f["selected_uv_count"], f["selected_total"]) == (12, 11, 8, 7, 6, 5, 3, 2, 3)
    assert [(s["symbol"], s["role"]) for s in man["symbols"]] == [("BTCUSDT", "REGIME_ANCHOR"), ("UVHI1USDT", "UV_CANDIDATE"), ("UVHI2USDT", "UV_CANDIDATE")]
    assert man["symbols"][1]["funding_rate_e8"] == -10_000 and len(man["topics"]) == 9 and drift == 0
    print(json.dumps({"self_test": "PASS", "max_abs_drift_e8": drift, "funnel": f}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for VORTEX-ALFA-6-UV Layer 0 selector."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Layer 0 UV perpetual selector")
    for flag, kw in (("--out-dir", {"default": "data_local/l2_tape"}), ("--max-uv-symbols", {"type": int, "default": 10}), ("--anchor-symbol", {"default": "BTCUSDT"}), ("--min-vol-byb-usd", {"type": int, "default": 20_000_000}), ("--clip-usd", {"type": int, "default": 500}), ("--max-walk-bps", {"type": int, "default": 5}), ("--samples", {"type": int, "default": 3}), ("--no-progress", {"action": "store_true"}), ("--self-test", {"action": "store_true"})):
        p.add_argument(flag, **kw)
    args = p.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    man = run_live_selector(args.out_dir, args.max_uv_symbols, args.anchor_symbol, args.min_vol_byb_usd, args.clip_usd, args.max_walk_bps, args.samples, args.no_progress)
    print(json.dumps({"funnel": man["funnel"], "symbols": [s["symbol"] for s in man["symbols"]]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
