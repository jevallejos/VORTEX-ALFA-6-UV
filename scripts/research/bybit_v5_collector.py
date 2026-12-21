#!/usr/bin/env python3
"""Bybit V5 linear perpetual census, dynamic universe selection, and historical collector."""

from __future__ import annotations

import argparse, sys, tempfile, time, urllib.parse
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v6uv_common import E8, div_round_half_even, format_e8, http_get_json, parse_e8, read_jsonl, utc_ms_to_iso, utc_now_iso, write_json_canonical, write_jsonl_canonical  # noqa: E402
from v6uv_progress import ProgressBar  # noqa: E402

BYBIT_BASE = "https://api.bybit.com"
INSTRUMENT_STATUSES = ("Trading", "Settling", "Delivering", "Closed", "PreLaunch")
DEFAULT_REGIME_ANCHORS = "BTCUSDT,ETHUSDT"
ROLE_ORDER = ("DYNAMIC_ELIGIBLE", "REGIME_ANCHOR", "M1_EXCLUSIVE_AUDIT")
HOUR_MS, DAY_MS, MAX_CENSUS_PAGES = 3_600_000, 86_400_000, 50
SERIES_SPECS: tuple[tuple[str, str, str, str | None, int, int], ...] = (
    ("kline_5m", "bybit_kline_5m", "/v5/market/kline", "5", 5 * 60_000, 1000),
    ("kline_15m", "bybit_kline_15m", "/v5/market/kline", "15", 15 * 60_000, 1000),
    ("kline_1h", "bybit_kline_1h", "/v5/market/kline", "60", HOUR_MS, 1000),
    ("mark_15m", "bybit_mark_15m", "/v5/market/mark-price-kline", "15", 15 * 60_000, 1000),
    ("mark_1h", "bybit_mark_1h", "/v5/market/mark-price-kline", "60", HOUR_MS, 1000),
    ("index_15m", "bybit_index_15m", "/v5/market/index-price-kline", "15", 15 * 60_000, 1000),
    ("index_1h", "bybit_index_1h", "/v5/market/index-price-kline", "60", HOUR_MS, 1000),
    ("funding", "bybit_funding", "/v5/market/funding/history", None, 8 * HOUR_MS, 200),
)


def _parse_int(val: Any, default: int = 0) -> int:
    """Parse non-bool integer or digit string without float."""
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str) and val.strip().lstrip("-").isdigit():
        return int(val.strip())
    return default


def _parse_symbol_csv(raw: str) -> list[str]:
    """Parse comma-separated symbols preserving unique uppercase order."""
    seen: set[str] = set()
    return [s for p in raw.split(",") if (s := p.strip().upper()) and not (s in seen or seen.add(s))]


def _extract_turnover_e8(ticker: dict[str, Any]) -> int | None:
    """Extract exact E8 24h turnover from ticker dict without float."""
    raw_e8 = ticker.get("turnover24h_e8")
    if isinstance(raw_e8, int) and not isinstance(raw_e8, bool):
        return raw_e8
    raw_str = ticker.get("turnover24h")
    return parse_e8(str(raw_str)) if raw_str is not None and str(raw_str).strip() else None


def select_dynamic_universe(
    instruments: list[dict[str, Any]], tickers: list[dict[str, Any]], min_vol_byb_usd_e8: int, max_symbols: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select eligible trading USDT perpetuals meeting minimum 24h turnover threshold."""
    ticker_map = {str(t.get("symbol", "")): t for t in tickers if t.get("symbol")}
    candidates: list[tuple[int, str]] = []
    seen: set[str] = set()
    for inst in instruments:
        sym = str(inst.get("symbol", ""))
        if not sym or sym in seen or inst.get("contractType") != "LinearPerpetual" or inst.get("quoteCoin") != "USDT" or inst.get("status") != "Trading":
            continue
        tkr = ticker_map.get(sym)
        to_e8 = _extract_turnover_e8(tkr) if tkr is not None else None
        if to_e8 is not None and to_e8 >= min_vol_byb_usd_e8:
            seen.add(sym)
            candidates.append((to_e8, sym))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    eligible = [{"symbol": sym, "rank": idx, "turnover24h_e8": to_e8, "turnover24h_str": format_e8(to_e8)} for idx, (to_e8, sym) in enumerate(candidates, start=1)]
    return eligible, (eligible[:max_symbols] if max_symbols > 0 else list(eligible))


def merge_dedup_sort_rows(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge existing and incoming rows keyed by ts_ms in ascending order."""
    by_ts = {int(row["ts_ms"]): dict(row) for row in existing}
    for row in incoming:
        by_ts[int(row["ts_ms"])] = dict(row)
    return [by_ts[ts] for ts in sorted(by_ts)]


def infer_funding_intervals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Annotate funding rows with exact integer inferred_interval_hours."""
    ordered = [dict(r) for r in sorted(rows, key=lambda r: int(r["ts_ms"]))]
    for idx, row in enumerate(ordered):
        row["inferred_interval_hours"] = None if idx == 0 else div_round_half_even(int(row["ts_ms"]) - int(ordered[idx - 1]["ts_ms"]), HOUR_MS)
    return ordered


def fetch_instruments_and_tickers(fetch_fn: Callable[[str], dict[str, Any]] = http_get_json) -> dict[str, Any]:
    """Fetch paginated linear instruments across all statuses plus linear tickers."""
    dedup: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    status_query_results: dict[str, dict[str, Any]] = {}
    for st in INSTRUMENT_STATUSES:
        cursor, seen_cursors, st_count = "", set(), 0
        for _ in range(MAX_CENSUS_PAGES):
            params: dict[str, Any] = {"category": "linear", "limit": 1000, "status": st}
            if cursor:
                params["cursor"] = urllib.parse.unquote(cursor)
            resp = fetch_fn(f"{BYBIT_BASE}/v5/market/instruments-info?{urllib.parse.urlencode(params)}")
            data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
            ret_code, ret_msg = data.get("retCode"), str(data.get("retMsg", ""))
            if ret_code == 10001:
                status_query_results[st] = {"retCode": 10001, "retMsg": ret_msg, "count": 0}
                break
            if not resp.get("ok") or ret_code != 0:
                raise RuntimeError(f"instruments-info failed status={st}: retCode={ret_code} {resp.get('error') or ret_msg}")
            result = data.get("result") or {}
            items = result.get("list") or []
            st_count += len(items)
            for item in items:
                dedup.setdefault((str(item.get("symbol", "")), str(item.get("status", "")), str(item.get("launchTime", "")), str(item.get("deliveryTime", ""))), item)
            status_query_results[st] = {"retCode": 0, "retMsg": ret_msg, "count": st_count}
            next_cursor = str(result.get("nextPageCursor") or "")
            if not next_cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
    instruments = [dedup[k] for k in sorted(dedup)]
    counts_all, counts_perp = {}, {}
    for inst in instruments:
        ist = str(inst.get("status", ""))
        counts_all[ist] = counts_all.get(ist, 0) + 1
        if inst.get("contractType") == "LinearPerpetual" and inst.get("quoteCoin") == "USDT":
            counts_perp[ist] = counts_perp.get(ist, 0) + 1
    t_resp = fetch_fn(f"{BYBIT_BASE}/v5/market/tickers?category=linear")
    t_data = t_resp.get("data") if isinstance(t_resp.get("data"), dict) else {}
    if not t_resp.get("ok") or t_data.get("retCode") != 0:
        raise RuntimeError(f"tickers query failed: {t_resp.get('error') or t_data.get('retMsg')}")
    tickers = [{**raw_t, "turnover24h_e8": parse_e8(s) if (s := str(raw_t.get("turnover24h") or "").strip()) else None} for raw_t in (t_data.get("result") or {}).get("list") or []]
    return {"captured_at_utc": utc_now_iso(), "category": "linear", "status_query_results": status_query_results, "status_counts_all_linear": counts_all, "status_counts_usdt_perp": counts_perp, "instrument_count": len(instruments), "instruments": instruments, "ticker_count": len(tickers), "tickers": tickers}


def _inst_priority(inst: dict[str, Any]) -> tuple[bool, bool, int]:
    """Rank instrument records by USDT perpetual, Trading status, and launch time."""
    return (inst.get("contractType") == "LinearPerpetual" and inst.get("quoteCoin") == "USDT", inst.get("status") == "Trading", _parse_int(inst.get("launchTime")))


def _merge_selected_symbols(
    eligible_ranked: list[dict[str, Any]], selected_dynamic: list[dict[str, Any]], instruments: list[dict[str, Any]],
    tickers: list[dict[str, Any]], regime_anchors: list[str], extra_census_symbols: list[str],
) -> list[dict[str, Any]]:
    """Merge dynamic, anchor, and audit symbol sets with explicit roles and metadata."""
    inst_by_sym: dict[str, dict[str, Any]] = {}
    for inst in instruments:
        if (sym := str(inst.get("symbol", ""))) and (sym not in inst_by_sym or _inst_priority(inst) > _inst_priority(inst_by_sym[sym])):
            inst_by_sym[sym] = inst
    tkr_by_sym = {str(t.get("symbol", "")): t for t in tickers if t.get("symbol")}
    elig_by_sym = {r["symbol"]: r for r in eligible_ranked}
    roles_by_sym: dict[str, set[str]] = {}
    order: list[str] = []
    for sym, rname in [(r["symbol"], "DYNAMIC_ELIGIBLE") for r in selected_dynamic] + [(s, "REGIME_ANCHOR") for s in regime_anchors] + [(s, "M1_EXCLUSIVE_AUDIT") for s in extra_census_symbols]:
        if sym not in roles_by_sym:
            roles_by_sym[sym] = set()
            order.append(sym)
        roles_by_sym[sym].add(rname)
    merged: list[dict[str, Any]] = []
    for sym in order:
        roles = [r for r in ROLE_ORDER if r in roles_by_sym[sym]]
        inst, tkr, elig = inst_by_sym.get(sym, {}), tkr_by_sym.get(sym, {}), elig_by_sym.get(sym)
        to_e8 = _extract_turnover_e8(tkr) if tkr else None
        f_hr = _parse_int(tkr.get("fundingIntervalHour")) if tkr else 0
        if f_hr <= 0 and inst:
            f_min = _parse_int(inst.get("fundingInterval"))
            f_hr = f_min // 60 if f_min > 0 and f_min % 60 == 0 else 0
        merged.append({"symbol": sym, "role": roles[0], "roles": roles, "eligible_rank": elig["rank"] if elig else None, "turnover24h_e8": to_e8, "turnover24h_str": format_e8(to_e8) if to_e8 is not None else None, "status": str(inst.get("status", "MISSING")) if inst else "MISSING", "launch_time_ms": _parse_int(inst.get("launchTime")) if inst else 0, "funding_interval_hours": f_hr if f_hr > 0 else 8})
    return merged


def _parse_series_item(item: Any, series_key: str) -> dict[str, Any]:
    """Convert raw Bybit kline or funding item into canonical E8 row."""
    if series_key == "funding":
        return {"ts_ms": int(item["fundingRateTimestamp"]), "funding_rate_e8": parse_e8(str(item["fundingRate"])), "inferred_interval_hours": None}
    row = {"ts_ms": int(item[0]), "open_e8": parse_e8(str(item[1])), "high_e8": parse_e8(str(item[2])), "low_e8": parse_e8(str(item[3])), "close_e8": parse_e8(str(item[4]))}
    if series_key.startswith("kline_"):
        row["volume_e8"], row["turnover_e8"] = parse_e8(str(item[5])), parse_e8(str(item[6]))
    return row


def _fetch_range_backward(
    series_key: str, endpoint: str, symbol: str, interval: str | None, limit: int,
    range_start_ms: int, range_end_ms: int, fetch_fn: Callable[[str], dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None]:
    """Backward-paginate Bybit V5 history over [range_start_ms, range_end_ms)."""
    if range_start_ms >= range_end_ms:
        return [], None
    start_key, end_key = ("startTime", "endTime") if series_key == "funding" else ("start", "end")
    base = {"category": "linear", "symbol": symbol, "limit": limit, **({"interval": interval} if interval is not None else {})}
    cur_end, prev_oldest, rows = range_end_ms - 1, None, []
    for _ in range(2000):
        if cur_end < range_start_ms:
            break
        resp = fetch_fn(f"{BYBIT_BASE}{endpoint}?{urllib.parse.urlencode({**base, start_key: range_start_ms, end_key: cur_end})}")
        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        if not resp.get("ok") or data.get("retCode") != 0:
            return rows, f"retCode={data.get('retCode')} {resp.get('error') or data.get('retMsg', '')}".strip()
        items = (data.get("result") or {}).get("list") or []
        if not items:
            break
        oldest_ts: int | None = None
        for item in items:
            parsed = _parse_series_item(item, series_key)
            ts_ms = parsed["ts_ms"]
            oldest_ts = ts_ms if oldest_ts is None or ts_ms < oldest_ts else oldest_ts
            if range_start_ms <= ts_ms < range_end_ms:
                rows.append(parsed)
        if oldest_ts is None or (prev_oldest is not None and oldest_ts >= prev_oldest) or oldest_ts <= range_start_ms or len(items) < limit:
            break
        prev_oldest, cur_end = oldest_ts, oldest_ts - 1
    return rows, None


def _sync_symbol_series(
    out_dir: Path, sym_meta: dict[str, Any], spec: tuple[str, str, str, str | None, int, int],
    window_start_ms: int, window_end_ms: int, fetch_fn: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    """Synchronize one series JSONL idempotently over [window_start_ms, window_end_ms)."""
    series_key, folder, endpoint, interval, default_step_ms, limit = spec
    symbol, rel_path = sym_meta["symbol"], f"{folder}/{sym_meta['symbol']}.jsonl"
    fpath, is_funding = out_dir / rel_path, series_key == "funding"
    step_ms = sym_meta["funding_interval_hours"] * HOUR_MS if is_funding else default_step_ms
    start_step_ms = max(step_ms, 8 * HOUR_MS) if is_funding else step_ms
    eff_start_ms = max(window_start_ms, sym_meta["launch_time_ms"])
    existing = merge_dedup_sort_rows(read_jsonl(fpath), []) if fpath.exists() else []
    ranges: list[tuple[int, int]] = []
    skipped = eff_start_ms >= window_end_ms
    if not skipped and existing:
        first_ts, last_ts = existing[0]["ts_ms"], existing[-1]["ts_ms"]
        cov_start, cov_end = first_ts <= eff_start_ms + start_step_ms, last_ts >= window_end_ms - step_ms
        skipped = cov_start and cov_end
        if not cov_start:
            ranges.append((eff_start_ms, min(window_end_ms, first_ts)))
        if not cov_end:
            ranges.append((max(eff_start_ms, last_ts), window_end_ms))
    elif not skipped:
        ranges.append((eff_start_ms, window_end_ms))
    incoming, err_msg = [], None
    for r_start, r_end in ranges:
        part, err = _fetch_range_backward(series_key, endpoint, symbol, interval, limit, r_start, r_end, fetch_fn)
        incoming.extend(part)
        err_msg = err or err_msg
    merged = merge_dedup_sort_rows(existing, incoming) if incoming or not existing else existing
    if is_funding and merged:
        merged = infer_funding_intervals(merged)
    if incoming or (not fpath.exists() and err_msg is None):
        write_jsonl_canonical(fpath, merged)
    return {"path": rel_path, "rows": len(merged), "first_ts_ms": merged[0]["ts_ms"] if merged else None, "last_ts_ms": merged[-1]["ts_ms"] if merged else None, "first_utc": utc_ms_to_iso(merged[0]["ts_ms"]) if merged else None, "last_utc": utc_ms_to_iso(merged[-1]["ts_ms"]) if merged else None, "skipped_cached": skipped, "fetched_rows": len(incoming), "error": err_msg}


def run_collection(
    out_dir: str | Path, days: int, min_vol_byb_usd: str, max_symbols: int,
    regime_anchors: list[str], extra_census_symbols: list[str], fetch_fn: Callable[[str], dict[str, Any]] = http_get_json,
    show_progress: bool = False,
) -> dict[str, Any]:
    """Run Bybit V5 census, dynamic universe selection, and historical download."""
    root, min_vol_e8 = Path(out_dir), parse_e8(min_vol_byb_usd)
    snapshot = fetch_instruments_and_tickers(fetch_fn=fetch_fn)
    write_json_canonical(root / "census" / "bybit_instruments_snapshot.json", snapshot)
    eligible_ranked, selected_dynamic = select_dynamic_universe(snapshot["instruments"], snapshot["tickers"], min_vol_e8, max_symbols=max_symbols)
    selected_symbols = _merge_selected_symbols(eligible_ranked, selected_dynamic, snapshot["instruments"], snapshot["tickers"], regime_anchors, extra_census_symbols)
    window_end_ms = (int(time.time() * 1000) // HOUR_MS) * HOUR_MS
    window_start_ms = window_end_ms - days * DAY_MS
    pb = ProgressBar("bybit_v5", len(selected_symbols) * len(SERIES_SPECS), enabled=show_progress)
    series_coverage: dict[str, dict[str, Any]] = {}
    for sm in selected_symbols:
        sym = sm["symbol"]
        series_coverage[sym] = {}
        for spec in SERIES_SPECS:
            tag = f"{sym} {spec[0]}"
            pb.set_detail(tag)
            series_coverage[sym][spec[0]] = _sync_symbol_series(root, sm, spec, window_start_ms, window_end_ms, fetch_fn)
            pb.advance(1, tag)
    pb.finish()
    min_vol_val: int | str = int(min_vol_byb_usd) if str(min_vol_byb_usd).strip().isdigit() else min_vol_byb_usd
    manifest = {
        "generated_at_utc": utc_now_iso(), "window_start_ms": window_start_ms, "window_end_ms": window_end_ms,
        "window_start_utc": utc_ms_to_iso(window_start_ms), "window_end_utc": utc_ms_to_iso(window_end_ms),
        "days": days, "min_vol_byb_usd": min_vol_val, "min_vol_byb_usd_e8": min_vol_e8, "max_symbols": max_symbols,
        "regime_anchors": regime_anchors, "extra_census_symbols": extra_census_symbols,
        "eligible_universe_ranked": eligible_ranked, "selected_symbols": selected_symbols, "series_coverage": series_coverage,
    }
    write_json_canonical(root / "census" / "download_manifest.json", manifest)
    return manifest


def _run_self_test() -> int:
    """Offline self-test verifying funding inference, merge/dedup/sort, and universe selection."""
    t0 = 1_767_225_600_000
    f_rows = [{"ts_ms": t0 + h * HOUR_MS, "funding_rate_e8": (i + 1) * 10_000} for i, h in enumerate((13, 0, 12, 8, 17))]
    inferred = infer_funding_intervals(f_rows)
    assert [r["inferred_interval_hours"] for r in inferred] == [None, 8, 4, 1, 4]
    merged = merge_dedup_sort_rows([{"ts_ms": 200, "v": 2}, {"ts_ms": 100, "v": 1}], [{"ts_ms": 300, "v": 3}, {"ts_ms": 200, "v": 22}])
    assert merged == [{"ts_ms": 100, "v": 1}, {"ts_ms": 200, "v": 22}, {"ts_ms": 300, "v": 3}]
    insts = [{"symbol": s, "contractType": ct, "quoteCoin": qc, "status": st} for s, ct, qc, st in [
        ("AAAUSDT", "LinearPerpetual", "USDT", "Trading"), ("BBBUSDT", "LinearPerpetual", "USDT", "Trading"),
        ("CCCUSDT", "LinearPerpetual", "USDT", "Trading"), ("DDDUSDT", "LinearPerpetual", "USDT", "Closed"),
        ("EEEUSDC", "LinearPerpetual", "USDC", "Trading"), ("FFFUSDT", "LinearFutures", "USDT", "Trading"),
        ("GGGUSDT", "LinearPerpetual", "USDT", "Trading"),
    ]]
    tkrs = [{"symbol": s, "turnover24h": to} for s, to in [
        ("AAAUSDT", "30000000"), ("BBBUSDT", "50000000"), ("CCCUSDT", "50000000"), ("DDDUSDT", "90000000"),
        ("EEEUSDC", "90000000"), ("FFFUSDT", "90000000"), ("GGGUSDT", "19999999.99"),
    ]]
    elig, sel = select_dynamic_universe(insts, tkrs, 20_000_000 * E8, max_symbols=2)
    assert [r["symbol"] for r in elig] == ["BBBUSDT", "CCCUSDT", "AAAUSDT"] and [r["rank"] for r in elig] == [1, 2, 3] and [r["symbol"] for r in sel] == ["BBBUSDT", "CCCUSDT"]
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        jpath = write_jsonl_canonical(tmp / "funding.jsonl", inferred)
        assert read_jsonl(jpath) == inferred and write_json_canonical(tmp / "universe.json", {"eligible": elig, "selected": sel}).exists()
    print('{"self_test": "PASS", "checks": ["infer_funding_intervals", "merge_dedup_sort_rows", "select_dynamic_universe"]}')
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Bybit V5 census and historical collector."""
    parser = argparse.ArgumentParser(description="Bybit V5 linear census and historical collector")
    for flag, kw in [
        ("--out-dir", {"default": "data_local"}), ("--days", {"type": int, "default": 365}),
        ("--min-vol-byb-usd", {"default": "20000000"}), ("--max-symbols", {"type": int, "default": 0}),
        ("--regime-anchors", {"default": DEFAULT_REGIME_ANCHORS}), ("--extra-census-symbols", {"default": ""}),
        ("--no-progress", {"action": "store_true"}), ("--self-test", {"action": "store_true"}),
    ]:
        parser.add_argument(flag, **kw)
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    manifest = run_collection(
        args.out_dir, args.days, args.min_vol_byb_usd, args.max_symbols,
        _parse_symbol_csv(args.regime_anchors), _parse_symbol_csv(args.extra_census_symbols),
        show_progress=not args.no_progress,
    )
    print(f"Bybit V5 collection complete: eligible={len(manifest['eligible_universe_ranked'])} selected={len(manifest['selected_symbols'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
