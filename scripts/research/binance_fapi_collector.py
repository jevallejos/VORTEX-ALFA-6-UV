#!/usr/bin/env python3
"""Binance USD-M Futures 1h kline collector with E8 parsing and 451/403 degradation."""

from __future__ import annotations

import argparse, contextlib, io, json, sys, tempfile, time, urllib.error, urllib.parse
from pathlib import Path
from typing import Any, Callable, Iterable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from v6uv_common import div_e8, http_get_json, parse_e8, read_jsonl, utc_ms_to_iso, utc_now_iso, write_json_canonical, write_jsonl_canonical  # noqa: E402
from v6uv_progress import ProgressBar  # noqa: E402

BINANCE_FAPI_KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
HOUR_MS = 3_600_000
DAY_MS = 86_400_000
MAX_LIMIT = 1500


def _normalize_symbols(symbols: Iterable[str]) -> list[str]:
    """Normalize and deduplicate symbol names while preserving order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        sym = str(raw).strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def _parse_kline_row(raw: Any) -> dict[str, int]:
    """Convert one Binance Futures kline array into canonical E8 schema."""
    if not isinstance(raw, (list, tuple)) or len(raw) < 11:
        raise ValueError(f"Malformed Binance kline entry: {raw!r}")
    if isinstance(raw[0], (bool, float)):
        raise ValueError(f"Invalid kline open timestamp type: {type(raw[0]).__name__}")
    ts_ms = int(raw[0])
    close_e8 = parse_e8(str(raw[4]))
    quote_vol_e8 = parse_e8(str(raw[7]))
    taker_buy_qvol_e8 = parse_e8(str(raw[10]))
    share_e8 = div_e8(taker_buy_qvol_e8, quote_vol_e8) if quote_vol_e8 > 0 else 0
    return {
        "ts_ms": ts_ms, "close_e8": close_e8, "quote_volume_e8": quote_vol_e8,
        "taker_buy_quote_volume_e8": taker_buy_qvol_e8, "taker_buy_share_e8": share_e8,
    }


def _build_klines_url(symbol: str, start_ms: int, end_ms: int, limit: int = MAX_LIMIT) -> str:
    """Build Binance Futures 1h klines GET URL with canonical parameter order."""
    params = {"symbol": symbol, "interval": "1h", "startTime": str(start_ms), "endTime": str(end_ms), "limit": str(limit)}
    return f"{BINANCE_FAPI_KLINES_URL}?{urllib.parse.urlencode(params)}"


def _missing_ranges(by_ts: dict[int, dict[str, int]], window_start_ms: int, window_end_ms: int) -> list[tuple[int, int]]:
    """Return uncached inclusive [start_ms, end_ms] intervals needed to cover the window."""
    end_incl, last_open = window_end_ms - 1, window_end_ms - HOUR_MS
    if not by_ts:
        return [(window_start_ms, end_incl)]
    min_ts, max_ts = min(by_ts), max(by_ts)
    if min_ts <= window_start_ms and max_ts >= last_open:
        return []
    ranges: list[tuple[int, int]] = []
    if min_ts > window_start_ms and window_start_ms <= min(min_ts - 1, end_incl):
        ranges.append((window_start_ms, min(min_ts - 1, end_incl)))
    if max_ts < last_open and max(window_start_ms, max_ts + HOUR_MS) <= end_incl:
        ranges.append((max(window_start_ms, max_ts + HOUR_MS), end_incl))
    return ranges


def _classify_http_failure(http_status: Any, error_msg: str) -> tuple[str, str, int | None, str]:
    """Classify non-ok HTTP/network result into (kind, status_label, http_status, error)."""
    if http_status == 451:
        return ("DEGRADED", "DEGRADED_GEO_451", 451, error_msg or "HTTP 451: Geo-blocked")
    if http_status == 403:
        return ("DEGRADED", "DEGRADED_HTTP_403", 403, error_msg or "HTTP 403: Forbidden")
    if http_status is None:
        return ("DEGRADED", "DEGRADED_NETWORK", None, error_msg or "Persistent network failure")
    if http_status == 400:
        return ("SYMBOL_400", "SYMBOL_400", 400, error_msg or "HTTP 400: Symbol unavailable")
    code = http_status if isinstance(http_status, int) else None
    label = f"DEGRADED_HTTP_{code}" if code is not None else "DEGRADED_NETWORK"
    return ("DEGRADED", label, code, error_msg or f"HTTP failure: {http_status}")


def _safe_fetch(fetch_fn: Callable[[str], dict[str, Any]], url: str) -> dict[str, Any]:
    """Invoke fetch_fn converting raw network exceptions into standard error dicts."""
    try:
        return fetch_fn(url)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "status": None, "data": None, "error": f"{type(exc).__name__}: {exc}", "url": url}


def _fetch_range(
    symbol: str, range_start_ms: int, range_end_ms: int, fetch_fn: Callable[[str], dict[str, Any]]
) -> tuple[dict[int, dict[str, int]], dict[str, Any]]:
    """Paginate forward across one inclusive [range_start_ms, range_end_ms] range."""
    fetched: dict[int, dict[str, int]] = {}
    cursor, had_200 = range_start_ms, False
    while cursor <= range_end_ms:
        resp = _safe_fetch(fetch_fn, _build_klines_url(symbol, cursor, range_end_ms, MAX_LIMIT))
        if not resp.get("ok"):
            kind, label, code, msg = _classify_http_failure(resp.get("status"), str(resp.get("error") or ""))
            return fetched, {"kind": kind, "status": label, "http_status": code, "error": msg, "had_200": had_200}
        raw_rows = resp.get("data")
        if not isinstance(raw_rows, list):
            msg = f"Unexpected klines payload for {symbol}: {type(raw_rows).__name__}"
            return fetched, {"kind": "DEGRADED", "status": "DEGRADED_NETWORK", "http_status": resp.get("status"), "error": msg, "had_200": had_200}
        had_200 = True
        if not raw_rows:
            break
        max_raw_ts: int | None = None
        for item in raw_rows:
            row = _parse_kline_row(item)
            ts_ms = row["ts_ms"]
            max_raw_ts = ts_ms if max_raw_ts is None or ts_ms > max_raw_ts else max_raw_ts
            if range_start_ms <= ts_ms <= range_end_ms:
                fetched[ts_ms] = row
        if max_raw_ts is None or max_raw_ts < cursor or max_raw_ts + HOUR_MS <= cursor:
            break
        cursor = max_raw_ts + HOUR_MS
    return fetched, {"kind": "OK", "status": "OK", "http_status": 200, "error": "", "had_200": had_200}


def _load_existing_rows(sym_path: Path) -> dict[int, dict[str, int]]:
    """Read existing JSONL rows indexed by ts_ms if file exists."""
    if not sym_path.exists():
        return {}
    return {int(row["ts_ms"]): row for row in read_jsonl(sym_path)}


def collect_binance_1h(
    out_dir: str | Path,
    symbols: Iterable[str],
    window_start_ms: int,
    window_end_ms: int,
    fetch_fn: Callable[[str], dict[str, Any]] = http_get_json,
    show_progress: bool = False,
) -> dict[str, Any]:
    """Collect Binance Futures 1h klines idempotently with resilient 451/403/network degradation."""
    if isinstance(window_start_ms, bool) or not isinstance(window_start_ms, int):
        raise TypeError("window_start_ms must be int")
    if isinstance(window_end_ms, bool) or not isinstance(window_end_ms, int):
        raise TypeError("window_end_ms must be int")
    if window_end_ms <= window_start_ms:
        raise ValueError(f"window_end_ms ({window_end_ms}) must be > window_start_ms ({window_start_ms})")

    out_root, req_symbols = Path(out_dir), _normalize_symbols(symbols)
    symbols_ok, symbols_unavailable, row_counts = [], [], {}
    degraded: dict[str, Any] | None = None
    any_http_200 = False
    pb = ProgressBar("binance_1h", len(req_symbols), enabled=show_progress)

    for sym in req_symbols:
        pb.set_detail(sym)
        sym_path = out_root / "binance_1h" / f"{sym}.jsonl"
        by_ts = _load_existing_rows(sym_path)
        ranges = _missing_ranges(by_ts, window_start_ms, window_end_ms)
        if not ranges:
            symbols_ok.append(sym)
            row_counts[sym] = len(by_ts)
            pb.advance(1, f"{sym} [CACHED]")
            continue

        sym_failed_kind, fetched_count = "OK", 0
        for r_start, r_end in ranges:
            chunk, meta = _fetch_range(sym, r_start, r_end, fetch_fn)
            any_http_200 = any_http_200 or bool(meta["had_200"])
            if chunk:
                by_ts.update(chunk)
                fetched_count += len(chunk)
            if meta["kind"] == "DEGRADED":
                sym_failed_kind, degraded = "DEGRADED", meta
                break
            if meta["kind"] == "SYMBOL_400":
                sym_failed_kind = "SYMBOL_400"
                symbols_unavailable.append({"symbol": sym, "http_status": 400, "error": meta["error"]})
                if pb.enabled:
                    pb.stream.write("\n")
                print(f"[WARN] Binance symbol unavailable ({sym}): {meta['error']}", file=sys.stderr)
                break

        if sym_failed_kind == "DEGRADED":
            if fetched_count > 0:
                write_jsonl_canonical(sym_path, [by_ts[ts] for ts in sorted(by_ts)])
            assert degraded is not None
            pb.finish(f"{sym} [{degraded['status']}]")
            print(f"[WARN] Binance collection degraded ({degraded['status']}): {degraded['error']}", file=sys.stderr)
            break
        if sym_failed_kind == "SYMBOL_400":
            pb.advance(1, f"{sym} [UNAVAILABLE]")
        if sym_failed_kind == "OK":
            sorted_rows = [by_ts[ts] for ts in sorted(by_ts)]
            write_jsonl_canonical(sym_path, sorted_rows)
            symbols_ok.append(sym)
            row_counts[sym] = len(sorted_rows)
            pb.advance(1, sym)
    pb.finish()

    if degraded is not None:
        final_status, final_http_status, final_error = str(degraded["status"]), degraded["http_status"], str(degraded["error"])
    elif symbols_unavailable and symbols_ok:
        final_status, final_http_status = "PARTIAL_OK", (200 if any_http_200 else None)
        final_error = f"{len(symbols_unavailable)} symbol(s) unavailable (HTTP 400)"
    elif symbols_unavailable:
        final_status, final_http_status, final_error = "DEGRADED_ALL_UNAVAILABLE", 400, "All requested symbols returned HTTP 400"
    else:
        final_status, final_http_status, final_error = "OK", (200 if any_http_200 else None), ""

    payload = {
        "status": final_status, "http_status": final_http_status, "timestamp_utc": utc_now_iso(),
        "error": final_error, "symbols_requested": req_symbols, "symbols_ok": symbols_ok,
        "symbols_unavailable": symbols_unavailable, "window_start_ms": window_start_ms,
        "window_end_ms": window_end_ms, "window_start_utc": utc_ms_to_iso(window_start_ms),
        "window_end_utc": utc_ms_to_iso(window_end_ms), "row_counts": row_counts,
    }
    write_json_canonical(out_root / "census" / "binance_status.json", payload)
    return payload


def _resolve_symbols_and_window(symbols_arg: str, days_arg: int | None, manifest_arg: str) -> tuple[list[str], int, int]:
    """Resolve target symbol list and [window_start_ms, window_end_ms) from CLI/manifest."""
    manifest_path = Path(manifest_arg)
    manifest: dict[str, Any] | None = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None
    if symbols_arg.strip():
        symbols = _normalize_symbols(symbols_arg.split(","))
    else:
        if manifest is None:
            raise FileNotFoundError(f"Manifest not found and --symbols is empty: {manifest_path}")
        raw_selected = manifest.get("selected_symbols", [])
        if not isinstance(raw_selected, list):
            raise ValueError("Manifest field 'selected_symbols' must be a list")
        symbols = _normalize_symbols(item.get("symbol", "") if isinstance(item, dict) else str(item) for item in raw_selected)

    days = int(days_arg) if days_arg is not None else (int(manifest["days"]) if manifest and manifest.get("days") is not None else 365)
    if days <= 0:
        raise ValueError(f"--days must be positive, got {days}")
    window_end_ms = int(manifest["window_end_ms"]) if manifest and manifest.get("window_end_ms") is not None else (int(time.time() * 1000) // HOUR_MS) * HOUR_MS
    if days_arg is None and manifest is not None and manifest.get("days") is None and manifest.get("window_start_ms") is not None:
        window_start_ms = int(manifest["window_start_ms"])
    else:
        window_start_ms = window_end_ms - days * DAY_MS
    return symbols, window_start_ms, window_end_ms


def _run_self_test() -> int:
    """Offline tests for HTTP 451/403/network/400 degradation, E8 klines, and resumability."""
    w_end = 1_767_225_600_000
    w_start = w_end - 3 * HOUR_MS

    def _kline(ts: int, close: str, qvol: str, tvol: str) -> list[Any]:
        return [ts, close, close, close, close, "1", ts + HOUR_MS - 1, qvol, 10, "0.5", tvol, "0"]

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        d451, orig_http = root / "case_451", globals()["http_get_json"]
        globals()["http_get_json"] = lambda u: {"ok": False, "status": 451, "data": None, "error": "HTTP 451 Geo", "url": u}
        cli_out, cli_err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(cli_out), contextlib.redirect_stderr(cli_err):
                rc_451 = main(["--out-dir", str(d451), "--days", "1", "--symbols", "BTCUSDT,ETHUSDT"])
        finally:
            globals()["http_get_json"] = orig_http
        status_451_path = d451 / "census" / "binance_status.json"
        status_451 = json.loads(status_451_path.read_text(encoding="utf-8"))
        assert rc_451 == 0 and status_451["status"] == "DEGRADED_GEO_451" and status_451["http_status"] == 451
        assert status_451["symbols_requested"] == ["BTCUSDT", "ETHUSDT"] and status_451["symbols_ok"] == []
        assert "DEGRADED_GEO_451" in cli_err.getvalue() and "DEGRADED_GEO_451" in cli_out.getvalue()
        raw_451 = status_451_path.read_bytes()
        assert b"\r" not in raw_451 and not raw_451.startswith(b"\xef\xbb\xbf")

        with contextlib.redirect_stderr(io.StringIO()):
            res_403 = collect_binance_1h(root / "case_403", ["BTCUSDT"], w_start, w_end, fetch_fn=lambda u: {"ok": False, "status": 403, "data": None, "error": "403", "url": u})
            res_net = collect_binance_1h(root / "case_net", ["BTCUSDT"], w_start, w_end, fetch_fn=lambda u: {"ok": False, "status": None, "data": None, "error": "Net", "url": u})
        assert res_403["status"] == "DEGRADED_HTTP_403" and res_403["http_status"] == 403
        assert res_net["status"] == "DEGRADED_NETWORK" and res_net["http_status"] is None

        t0, t1, t2 = w_start, w_start + HOUR_MS, w_start + 2 * HOUR_MS
        calls = 0

        def _fake_ok_and_400(url: str) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if "symbol=NOSYMBOL" in url:
                return {"ok": False, "status": 400, "data": {"code": -1121}, "error": "Invalid symbol", "url": url}
            if f"startTime={t0}" in url:
                return {"ok": True, "status": 200, "data": [_kline(t1, "46100.50", "0", "0"), _kline(t0, "46097.20", "1000.00", "250.00")], "error": "", "url": url}
            return {"ok": True, "status": 200, "data": [_kline(t0, "46097.20", "1000.00", "250.00"), _kline(t2, "46200.00", "3.0", "1.0")], "error": "", "url": url}

        d_ok = root / "case_ok"
        with contextlib.redirect_stderr(io.StringIO()):
            res_ok = collect_binance_1h(d_ok, ["BTCUSDT", "NOSYMBOL"], w_start, w_end, fetch_fn=_fake_ok_and_400)
        assert calls == 3 and res_ok["status"] == "PARTIAL_OK" and res_ok["symbols_ok"] == ["BTCUSDT"]
        assert len(res_ok["symbols_unavailable"]) == 1 and res_ok["symbols_unavailable"][0]["symbol"] == "NOSYMBOL"
        btc_path = d_ok / "binance_1h" / "BTCUSDT.jsonl"
        btc_rows = read_jsonl(btc_path)
        assert [r["ts_ms"] for r in btc_rows] == [t0, t1, t2]
        assert btc_rows[0] == {"ts_ms": t0, "close_e8": 4_609_720_000_000, "quote_volume_e8": 100_000_000_000, "taker_buy_quote_volume_e8": 25_000_000_000, "taker_buy_share_e8": 25_000_000}
        assert btc_rows[1]["taker_buy_share_e8"] == 0 and btc_rows[2]["taker_buy_share_e8"] == 33_333_333
        assert b"\r" not in btc_path.read_bytes()

        res_cached = collect_binance_1h(d_ok, ["BTCUSDT"], w_start, w_end, fetch_fn=lambda u: (_ for _ in ()).throw(AssertionError(f"Unexpected call: {u}")))
        assert res_cached["status"] == "OK" and res_cached["symbols_ok"] == ["BTCUSDT"]
        mpath = root / "download_manifest.json"
        write_json_canonical(mpath, {"selected_symbols": ["BTCUSDT"], "days": 7, "window_end_ms": w_end})
        syms, ws, we = _resolve_symbols_and_window("", None, str(mpath))
        assert syms == ["BTCUSDT"] and we == w_end and ws == w_end - 7 * DAY_MS

    print(json.dumps({"self_test": "PASS", "cases": ["451", "403", "network", "kline_e8_partial", "cached", "manifest"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Binance Futures 1h collector."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Binance Futures 1h kline collector")
    parser.add_argument("--out-dir", default="data_local", help="Output directory (default: data_local)")
    parser.add_argument("--days", type=int, default=None, help="Lookback days (default: 365, or manifest days)")
    parser.add_argument("--symbols", default="", help="Comma-separated symbols (overrides Bybit manifest)")
    parser.add_argument("--from-bybit-manifest", default="data_local/census/download_manifest.json", help="Path to Bybit download_manifest.json")
    parser.add_argument("--no-progress", action="store_true", help="Disable stderr progress bar")
    parser.add_argument("--self-test", action="store_true", help="Run offline self-tests")
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    try:
        symbols, window_start_ms, window_end_ms = _resolve_symbols_and_window(args.symbols, args.days, args.from_bybit_manifest)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    summary = collect_binance_1h(args.out_dir, symbols, window_start_ms, window_end_ms, fetch_fn=http_get_json, show_progress=not args.no_progress)
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
