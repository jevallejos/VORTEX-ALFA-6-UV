#!/usr/bin/env python3
"""Bybit V5 L5/L50 orderbook census and exact E8 walking-the-book simulator (K=0)."""

from __future__ import annotations

import argparse, csv, io, json, sys, tempfile, time, urllib.parse
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v6uv_common import (  # noqa: E402
    E8, bps_e8, div_round_half_even, format_e8, http_get_json, median_e8,
    mul_e8, parse_e8, utc_now_iso, write_json_canonical, write_text_lf,
)
from v6uv_progress import ProgressBar  # noqa: E402

TIERS_USD: tuple[int, ...] = (100, 200, 500, 1000, 2000)
DEFAULT_EXTRA_SYMBOLS = "FILUSDT,IOTXUSDT,NMRUSDT,RIVERUSDT,ZETAUSDT"
BYBIT_ORDERBOOK_URL = "https://api.bybit.com/v5/market/orderbook"
CROSS_SECTIONAL_WARNING_MSG = (
    "CROSS-SECTIONAL SNAPSHOT ONLY: Current L5/L50 depth and 24h turnover MUST NOT be "
    "used to retroactively filter historical universes without anti-look-ahead ablation."
)


def _parse_symbols_arg(raw: str | Iterable[str] | None) -> list[str]:
    """Normalize a comma-separated string or iterable into unique uppercase symbols."""
    if raw is None:
        return []
    items = raw.split(",") if isinstance(raw, str) else raw
    out, seen = [], set()
    for item in items:
        sym = str(item).strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def _extract_turnover(rec: dict[str, Any]) -> tuple[int | None, str]:
    """Extract exact (turnover24h_byb_e8, turnover24h_byb_str) from a metadata dict."""
    t_pref = next((str(rec[k]).strip() for k in ("turnover24h_byb_str", "turnover24h_str") if rec.get(k)), "")
    for key in ("turnover24h_byb_e8", "turnover24h_e8"):
        val = rec.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            return val, t_pref or format_e8(val)
    for key in ("turnover24h_byb_str", "turnover24h_str", "turnover24h"):
        raw = rec.get(key)
        if raw is not None and str(raw).strip():
            parsed = parse_e8(str(raw))
            return parsed, t_pref or format_e8(parsed)
    return None, ""


def _load_manifest(manifest_path: str | Path | None, top_n: int) -> tuple[list[str], dict[str, dict[str, Any]], bool]:
    """Load symbols from Bybit manifest (eligible_universe_ranked[:top_n] or selected_symbols)."""
    if not manifest_path or not str(manifest_path).strip() or not Path(manifest_path).exists():
        return [], {}, False
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    raw_items = data.get("eligible_universe_ranked") or data.get("selected_symbols") or []
    sliced = raw_items[:top_n] if top_n >= 0 else list(raw_items)
    symbols, meta, seen = [], {}, set()
    for entry in sliced:
        if isinstance(entry, dict):
            sym = str(entry.get("symbol", "")).strip().upper()
            t_e8, t_str = _extract_turnover(entry)
            if sym and t_e8 is not None:
                meta[sym] = {"turnover24h_byb_e8": t_e8, "turnover24h_byb_str": t_str}
        else:
            sym = str(entry).strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            symbols.append(sym)
    return symbols, meta, True


def _load_instruments_snapshot(snapshot_path: Path) -> tuple[dict[str, dict[str, Any]], bool]:
    """Load <out_dir>/census/bybit_instruments_snapshot.json into symbol -> turnover map."""
    if not snapshot_path.exists():
        return {}, False
    data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    meta: dict[str, dict[str, Any]] = {}
    if isinstance(data, list):
        containers: list[Any] = [data]
    elif isinstance(data, dict):
        keys = ("instruments", "tickers", "symbols", "rows", "list", "by_symbol", "universe")
        containers = [data[k] for k in keys if isinstance(data.get(k), (list, dict))] or [data]
    else:
        containers = []
    for box in containers:
        items = box.items() if isinstance(box, dict) else (("", x) for x in box)
        for hint, rec in items:
            if isinstance(rec, dict):
                sym = str(rec.get("symbol") or hint).strip().upper()
                t_e8, t_str = _extract_turnover(rec)
                if sym and t_e8 is not None:
                    meta[sym] = {"turnover24h_byb_e8": t_e8, "turnover24h_byb_str": t_str}
    return meta, True


def simulate_walk_book(
    levels: list[tuple[int, int]], target_usd_e8: int, mid_e8: int, side: str
) -> dict[str, Any]:
    """Walk sorted E8 orderbook levels using exact integer/E16 arithmetic (zero float)."""
    if side not in ("buy_to_cover", "sell"):
        raise ValueError(f"Unsupported side: {side!r}")
    if target_usd_e8 <= 0 or mid_e8 <= 0:
        raise ValueError("target_usd_e8 and mid_e8 must be positive integers")
    filled_usd_e8, total_qty_e16, rem, levels_consumed = 0, 0, target_usd_e8, 0
    for price_e8, qty_e8 in levels:
        if rem <= 0:
            break
        if price_e8 <= 0 or qty_e8 <= 0:
            continue
        levels_consumed += 1
        lvl_usd_e8 = mul_e8(price_e8, qty_e8)
        if lvl_usd_e8 <= rem:
            filled_usd_e8 += lvl_usd_e8
            total_qty_e16 += qty_e8 * E8
            rem -= lvl_usd_e8
        else:
            total_qty_e16 += div_round_half_even(rem * E8 * E8, price_e8)
            filled_usd_e8 += rem
            rem = 0
            break
    if rem > 0 or total_qty_e16 <= 0:
        return {"status": "UNFILLABLE_L50", "slippage_bps_e8": None, "vwap_e8": None, "filled_usd_e8": filled_usd_e8, "levels_consumed": levels_consumed}
    vwap_e8 = div_round_half_even(filled_usd_e8 * E8 * E8, total_qty_e16)
    delta_e8 = (vwap_e8 - mid_e8) if side == "buy_to_cover" else (mid_e8 - vwap_e8)
    return {"status": "FILLED", "slippage_bps_e8": bps_e8(delta_e8, mid_e8), "vwap_e8": vwap_e8, "filled_usd_e8": filled_usd_e8, "levels_consumed": levels_consumed}


def analyze_orderbook_snapshot(raw_ob: dict[str, Any], tiers_usd: tuple[int, ...] = TIERS_USD) -> dict[str, Any]:
    """Parse raw Bybit orderbook snapshot into exact E8 depth, spread, and tiered slippage."""
    ob = raw_ob["result"] if ("a" not in raw_ob and "b" not in raw_ob and isinstance(raw_ob.get("result"), dict)) else raw_ob
    asks = sorted([(p, q) for r in ob.get("a", []) for p, q in ((parse_e8(r[0]), parse_e8(r[1])),) if p > 0 and q > 0], key=lambda x: x[0])
    bids = sorted([(p, q) for r in ob.get("b", []) for p, q in ((parse_e8(r[0]), parse_e8(r[1])),) if p > 0 and q > 0], key=lambda x: x[0], reverse=True)
    if not asks or not bids:
        raise ValueError("Orderbook snapshot missing positive bid/ask levels")
    best_bid, best_ask = bids[0][0], asks[0][0]
    mid_e8 = div_round_half_even(best_bid + best_ask, 2)
    bid_l5 = sum(mul_e8(p, q) for p, q in bids[:5])
    ask_l5 = sum(mul_e8(p, q) for p, q in asks[:5])
    return {
        "best_bid_e8": best_bid, "best_ask_e8": best_ask, "mid_e8": mid_e8,
        "spread_bps_e8": bps_e8(best_ask - best_bid, mid_e8),
        "bid_l1_usd_e8": mul_e8(bids[0][0], bids[0][1]), "ask_l1_usd_e8": mul_e8(asks[0][0], asks[0][1]),
        "bid_l5_usd_e8": bid_l5, "ask_l5_usd_e8": ask_l5, "min_l5_usd_e8": min(bid_l5, ask_l5),
        "ask_levels_count": len(asks), "bid_levels_count": len(bids),
        "buy_to_cover": {str(t): simulate_walk_book(asks, t * E8, mid_e8, "buy_to_cover") for t in tiers_usd},
        "sell": {str(t): simulate_walk_book(bids, t * E8, mid_e8, "sell") for t in tiers_usd},
    }


def _unwrap_ob_response(resp: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Unwrap http_get_json envelope or direct Bybit V5 payload into orderbook dict."""
    if not isinstance(resp, dict):
        return None, f"Non-dict response: {type(resp).__name__}"
    payload = resp.get("data") if "ok" in resp else resp
    if "ok" in resp and not resp.get("ok"):
        return None, str(resp.get("error") or f"HTTP {resp.get('status')}")
    if not isinstance(payload, dict):
        return None, "Missing JSON object payload"
    if "retCode" in payload and payload["retCode"] != 0:
        return None, f"Bybit retCode={payload.get('retCode')}: {payload.get('retMsg', '')}"
    ob = payload["result"] if isinstance(payload.get("result"), dict) else payload
    return (ob, None) if isinstance(ob, dict) else (None, "Missing orderbook result object")


def _aggregate_symbol(
    sym: str, cohort_tags: list[str], turnover_meta: dict[str, Any],
    snaps: list[dict[str, Any]], errors: list[str], samples_attempted: int, tiers_usd: tuple[int, ...],
) -> dict[str, Any]:
    """Aggregate per-sample E8 orderbook metrics into symbol medians and tier statuses."""
    agg_sides: dict[str, dict[str, Any]] = {}
    for side in ("buy_to_cover", "sell"):
        side_map: dict[str, Any] = {}
        for tier in tiers_usd:
            tk = str(tier)
            rows = [s[side][tk] for s in snaps]
            filled = [r["slippage_bps_e8"] for r in rows if r["status"] == "FILLED" and r["slippage_bps_e8"] is not None]
            unfill_cnt = sum(1 for r in rows if r["status"] == "UNFILLABLE_L50")
            if not snaps or not filled or unfill_cnt * 2 > len(snaps):
                side_map[tk] = {"status": "UNFILLABLE_L50", "slippage_bps_e8": None, "slippage_bps_str": "UNFILLABLE_L50", "filled_samples": len(filled), "unfillable_samples": unfill_cnt}
            else:
                med_slip = median_e8(filled)
                side_map[tk] = {"status": "FILLED", "slippage_bps_e8": med_slip, "slippage_bps_str": format_e8(med_slip) if med_slip is not None else "UNFILLABLE_L50", "filled_samples": len(filled), "unfillable_samples": unfill_cnt}
        agg_sides[side] = side_map
    med_keys = (("med_bid_l1_usd_e8", "bid_l1_usd_e8"), ("med_ask_l1_usd_e8", "ask_l1_usd_e8"), ("med_bid_l5_usd_e8", "bid_l5_usd_e8"), ("med_ask_l5_usd_e8", "ask_l5_usd_e8"), ("med_min_l5_byb_e8", "min_l5_usd_e8"), ("med_spread_bps_e8", "spread_bps_e8"))
    return {
        "symbol": sym, "cohort_tag": "M1_EXCLUSIVE_AUDIT" if "M1_EXCLUSIVE_AUDIT" in cohort_tags else cohort_tags[0],
        "cohort_tags": cohort_tags, "is_m1_exclusive_audit": "M1_EXCLUSIVE_AUDIT" in cohort_tags,
        "cross_sectional_warning": True, "turnover24h_byb_e8": turnover_meta.get("turnover24h_byb_e8"),
        "turnover24h_byb_str": turnover_meta.get("turnover24h_byb_str", ""),
        "samples_attempted": samples_attempted, "samples_ok": len(snaps), "samples_failed": len(errors),
        "sample_errors": errors, **{dst: median_e8([s[src] for s in snaps]) for dst, src in med_keys},
        "buy_to_cover": agg_sides["buy_to_cover"], "sell": agg_sides["sell"],
    }


def _build_csv_text(symbol_reports: list[dict[str, Any]], tiers_usd: tuple[int, ...]) -> str:
    """Format aggregated L5/L50 census rows as pure-LF CSV using csv.writer."""
    headers = ["symbol", "cohort_tag", "cross_sectional_warning", "samples_ok", "samples_attempted", "turnover24h_byb_usd", "med_bid_l1_usd", "med_ask_l1_usd", "med_bid_l5_usd", "med_ask_l5_usd", "med_min_l5_byb_usd", "med_spread_bps", *[f"buy_slip_{t}_bps" for t in tiers_usd], *[f"sell_slip_{t}_bps" for t in tiers_usd]]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    for rep in symbol_reports:
        fmt = lambda k: format_e8(rep[k]) if rep[k] is not None else ""
        writer.writerow([rep["symbol"], rep["cohort_tag"], "true", rep["samples_ok"], rep["samples_attempted"], fmt("turnover24h_byb_e8"), fmt("med_bid_l1_usd_e8"), fmt("med_ask_l1_usd_e8"), fmt("med_bid_l5_usd_e8"), fmt("med_ask_l5_usd_e8"), fmt("med_min_l5_byb_e8"), fmt("med_spread_bps_e8"), *[rep["buy_to_cover"][str(t)]["slippage_bps_str"] for t in tiers_usd], *[rep["sell"][str(t)]["slippage_bps_str"] for t in tiers_usd]])
    return buf.getvalue()


def run_l5_census(
    out_dir: str | Path = "data_local", from_bybit_manifest: str | Path | None = "data_local/census/download_manifest.json",
    top_n: int = 25, extra_census_symbols: str | Iterable[str] = DEFAULT_EXTRA_SYMBOLS, samples: int = 6,
    interval_sec: float = 2.0, fetch_fn: Callable[[str], dict[str, Any]] = http_get_json, sleep_fn: Callable[[float], None] = time.sleep,
    show_progress: bool = False,
) -> dict[str, Any]:
    """Run round-robin Bybit V5 L5/L50 orderbook census and emit JSON + CSV artifacts."""
    if samples < 1:
        raise ValueError("samples must be >= 1")
    census_dir = Path(out_dir) / "census"
    manifest_syms, manifest_meta, manifest_loaded = _load_manifest(from_bybit_manifest, top_n)
    extra_syms = _parse_symbols_arg(extra_census_symbols)
    snapshot_meta, snapshot_loaded = _load_instruments_snapshot(census_dir / "bybit_instruments_snapshot.json")
    manifest_set, extra_set = set(manifest_syms), set(extra_syms)
    targets = _parse_symbols_arg([*manifest_syms, *extra_syms])
    raw_snaps: dict[str, list[dict[str, Any]]] = {sym: [] for sym in targets}
    errors: dict[str, list[str]] = {sym: [] for sym in targets}
    pb = ProgressBar("l5_census", samples * len(targets), enabled=show_progress)
    for pass_idx in range(samples):
        for sym in targets:
            tag = f"S{pass_idx + 1}/{samples} {sym}"
            pb.set_detail(tag)
            url = f"{BYBIT_ORDERBOOK_URL}?category=linear&symbol={urllib.parse.quote(sym, safe='')}&limit=50"
            try:
                ob_raw, err = _unwrap_ob_response(fetch_fn(url))
                if err or ob_raw is None:
                    errors[sym].append(f"pass_{pass_idx}: {err}")
                else:
                    raw_snaps[sym].append(analyze_orderbook_snapshot(ob_raw, tiers_usd=TIERS_USD))
            except Exception as exc:
                errors[sym].append(f"pass_{pass_idx}: {type(exc).__name__}: {exc}")
            pb.advance(1, tag)
        if pass_idx + 1 < samples and interval_sec > 0:
            sleep_fn(interval_sec)
    pb.finish()
    symbol_reports = [
        _aggregate_symbol(
            sym, [t for t in ("BYBIT_MANIFEST" if sym in manifest_set else "", "M1_EXCLUSIVE_AUDIT" if sym in extra_set else "") if t],
            snapshot_meta.get(sym) or manifest_meta.get(sym) or {}, raw_snaps[sym], errors[sym], samples, TIERS_USD,
        )
        for sym in targets
    ]
    elig_liq = [r for r in symbol_reports if "BYBIT_MANIFEST" in r["cohort_tags"] and r["med_min_l5_byb_e8"] is not None]
    liq_brief = lambda r: {"symbol": r["symbol"], "med_min_l5_byb_e8": r["med_min_l5_byb_e8"], "med_min_l5_byb_usd": format_e8(r["med_min_l5_byb_e8"]), "med_spread_bps_e8": r["med_spread_bps_e8"]}
    report = {
        "generated_at_utc": utc_now_iso(), "exchange": "bybit_linear_v5", "budget_k": 0, "m_cum_v6uv": 0,
        "cross_sectional_warning": True, "cross_sectional_warning_message": CROSS_SECTIONAL_WARNING_MSG,
        "manifest_loaded": manifest_loaded, "instruments_snapshot_loaded": snapshot_loaded,
        "samples_requested": samples, "interval_sec_ms": int(round(interval_sec * 1000)),
        "tiers_usd": list(TIERS_USD), "symbols_count": len(symbol_reports), "symbols": symbol_reports,
        "m1_exclusive_audit": {r["symbol"]: r for r in symbol_reports if r["is_m1_exclusive_audit"]},
        "top5_most_liquid_eligible": [liq_brief(r) for r in sorted(elig_liq, key=lambda x: (-x["med_min_l5_byb_e8"], x["symbol"]))[:5]],
        "bottom5_least_liquid_eligible": [liq_brief(r) for r in sorted(elig_liq, key=lambda x: (x["med_min_l5_byb_e8"], x["symbol"]))[:5]],
    }
    write_json_canonical(census_dir / "l5_census_report.json", report)
    write_text_lf(census_dir / "l5_census_table.csv", _build_csv_text(symbol_reports, TIERS_USD))
    return report


def _run_self_test() -> int:
    """Offline validation of exact E8 book-walking against closed-form analytical calculations."""
    synthetic_ob = {
        "a": [["125.00", "1.0"], ["100.00", "1.0"], ["200.00", "4.0"], ["128.00", "2.5"], ["160.00", "3.0"], ["250.00", "4.0"]],
        "b": [["40.00", "10.0"], ["80.00", "2.0"], ["50.00", "5.0"], ["32.00", "10.0"], ["64.00", "2.0"]],
    }
    snap = analyze_orderbook_snapshot(synthetic_ob)
    assert (snap["mid_e8"], snap["spread_bps_e8"]) == (9_000_000_000, 222_222_222_222)
    assert (snap["bid_l1_usd_e8"], snap["ask_l1_usd_e8"]) == (16_000_000_000, 10_000_000_000)
    assert (snap["bid_l5_usd_e8"], snap["ask_l5_usd_e8"], snap["min_l5_usd_e8"]) == (125_800_000_000, 182_500_000_000, 125_800_000_000)
    exp_buy = {"100": (10_000_000_000, 111_111_111_111, 1), "200": (11_111_111_111, 234_567_901_222, 2), "500": (12_052_730_697, 339_192_299_667, 3), "1000": (13_617_021_277, 513_002_364_111, 4), "2000": (16_393_442_623, 821_493_624_778, 6)}
    for t, (vw, sl, lv) in exp_buy.items():
        g = snap["buy_to_cover"][t]
        assert g["status"] == "FILLED" and (g["vwap_e8"], g["slippage_bps_e8"], g["levels_consumed"]) == (vw, sl, lv)
    exp_sell = {"100": (8_000_000_000, 111_111_111_111, 1), "200": (7_619_047_619, 153_439_153_444, 2), "500": (6_067_961_165, 325_782_092_778, 3), "1000": (4_776_119_403, 469_320_066_333, 5)}
    for t, (vw, sl, lv) in exp_sell.items():
        g = snap["sell"][t]
        assert g["status"] == "FILLED" and (g["vwap_e8"], g["slippage_bps_e8"], g["levels_consumed"]) == (vw, sl, lv)
    assert snap["sell"]["2000"] == {"status": "UNFILLABLE_L50", "slippage_bps_e8": None, "vwap_e8": None, "filled_usd_e8": 125_800_000_000, "levels_consumed": 5}
    thin_snap = analyze_orderbook_snapshot({"a": [["100.00", "2.0"]], "b": [["99.00", "1.0"]]})
    assert thin_snap["buy_to_cover"]["500"]["status"] == "UNFILLABLE_L50" and thin_snap["sell"]["100"]["status"] == "UNFILLABLE_L50"
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        write_json_canonical(root / "census" / "download_manifest.json", {"eligible_universe_ranked": ["BTCUSDT", "ETHUSDT"]})
        assert _load_manifest(root / "census" / "download_manifest.json", 1)[0] == ["BTCUSDT"]
        write_json_canonical(root / "census" / "download_manifest.json", {"selected_symbols": [{"symbol": "BTCUSDT"}]})
        write_json_canonical(root / "census" / "bybit_instruments_snapshot.json", {"instruments": [{"symbol": "BTCUSDT"}], "tickers": [{"symbol": "BTCUSDT", "turnover24h_e8": 500_000_000_000_000, "turnover24h": "5000000"}, {"symbol": "FILUSDT", "turnover24h": "123456.78"}]})
        sleeps, calls = [], {"n": 0}

        def mock_fetch(url: str) -> dict[str, Any]:
            sym = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["symbol"][0]
            calls["n"] += 1
            ob = synthetic_ob if (sym == "BTCUSDT" or calls["n"] % 2 == 0) else {"a": [["100.00", "2.0"]], "b": [["99.00", "1.0"]]}
            return {"ok": True, "status": 200, "data": {"retCode": 0, "result": ob}}

        rep = run_l5_census(root, root / "census" / "download_manifest.json", 1, "FILUSDT", samples=4, interval_sec=0.5, fetch_fn=mock_fetch, sleep_fn=sleeps.append)
        assert rep["cross_sectional_warning"] is True and sleeps == [0.5, 0.5, 0.5]
        by_sym = {s["symbol"]: s for s in rep["symbols"]}
        assert by_sym["FILUSDT"]["cohort_tag"] == "M1_EXCLUSIVE_AUDIT" and by_sym["FILUSDT"]["turnover24h_byb_e8"] == 12_345_678_000_000
        assert by_sym["FILUSDT"]["sell"]["2000"]["status"] == "UNFILLABLE_L50" and by_sym["FILUSDT"]["buy_to_cover"]["500"]["status"] == "FILLED"
        assert "FILUSDT" in rep["m1_exclusive_audit"] and len(rep["top5_most_liquid_eligible"]) == 1
        csv_bytes = (root / "census" / "l5_census_table.csv").read_bytes()
        assert b"\r" not in csv_bytes and not csv_bytes.startswith(b"\xef\xbb\xbf") and ",true," in csv_bytes.decode("utf-8")
    print(json.dumps({"self_test": "PASS", "max_abs_drift_e8": 0, "tiers_verified": list(TIERS_USD)}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for VORTEX-ALFA-6-UV L5/L50 orderbook census."""
    p = argparse.ArgumentParser(description="Bybit V5 L5/L50 orderbook census and E8 book-walking simulator")
    p.add_argument("--out-dir", default="data_local")
    p.add_argument("--from-bybit-manifest", default="data_local/census/download_manifest.json")
    p.add_argument("--top-n", type=int, default=25)
    p.add_argument("--extra-census-symbols", default=DEFAULT_EXTRA_SYMBOLS)
    p.add_argument("--samples", type=int, default=6)
    p.add_argument("--interval-sec", type=float, default=2.0)
    p.add_argument("--no-progress", action="store_true")
    p.add_argument("--self-test", action="store_true", help="Run offline closed-form E8 book-walking self-tests")
    args = p.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    rep = run_l5_census(args.out_dir, args.from_bybit_manifest, args.top_n, args.extra_census_symbols, args.samples, args.interval_sec, show_progress=not args.no_progress)
    print(json.dumps({"status": "OK", "symbols_count": rep["symbols_count"], "cross_sectional_warning": rep["cross_sectional_warning"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
