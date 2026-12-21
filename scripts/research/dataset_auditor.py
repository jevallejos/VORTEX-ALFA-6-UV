#!/usr/bin/env python3
"""Offline deterministic forensic dataset auditor for VORTEX-ALFA-6-UV Phase 0A (K = 0)."""

from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v6uv_common import E8, bps_e8, format_e8, parse_e8, read_jsonl, sha256_file, utc_ms_to_iso, write_json_canonical, write_jsonl_canonical  # noqa: E402

HOUR_MS, DAY_MS, MIN_TURNOVER_24H_E8 = 3_600_000, 86_400_000, 20_000_000 * E8
SERIES_STEPS_MS: dict[str, int | None] = {
    "bybit_kline_5m": 300_000, "bybit_kline_15m": 900_000, "bybit_kline_1h": 3_600_000,
    "bybit_mark_15m": 900_000, "bybit_mark_1h": 3_600_000, "bybit_index_15m": 900_000,
    "bybit_index_1h": 3_600_000, "bybit_funding": None, "binance_1h": 3_600_000,
}
PUMP_THRESHOLDS: tuple[tuple[str, int], ...] = (("ge_20pct", 2000 * E8), ("ge_30pct", 3000 * E8), ("ge_40pct", 4000 * E8))
M1_EXTRA_SYMBOLS: tuple[str, ...] = ("FILUSDT", "IOTXUSDT", "NMRUSDT", "RIVERUSDT", "ZETAUSDT")
RAW_KEY_ALIASES: dict[str, str] = {"minnotional": "minnotionalvalue"}

def _read_json_optional(path: Path) -> Any:
    """Read UTF-8 JSON if present, otherwise return None."""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

def _dec_str(num: int, den: int, quant: str, scale: int = 1) -> str:
    """Compute exact Decimal ratio or percentage string without float."""
    if den == 0:
        return str(Decimal("0").quantize(Decimal(quant)))
    with localcontext() as ctx:
        ctx.prec = 50
        return str(((Decimal(num) * Decimal(scale)) / Decimal(den)).quantize(Decimal(quant), rounding=ROUND_HALF_EVEN))

def _to_int_ms(val: Any) -> int | None:
    """Parse integer epoch milliseconds from int or numeric string."""
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    text = val.strip() if isinstance(val, str) else ""
    return int(text) if text and (text.isdigit() or (text[0] in "+-" and text[1:].isdigit())) else None

def _e8_drift(val: Any) -> int:
    """Verify int type and exact format_e8 -> parse_e8 round-trip."""
    if isinstance(val, bool) or not isinstance(val, int):
        raise TypeError(f"Expected int for *_e8 field, got {type(val).__name__}")
    return abs(parse_e8(format_e8(val)) - val)

def _check_snapshot_e8_drift(obj: Any) -> int:
    """Recursively verify *_e8 round-trip and raw-string cross-checks in snapshot JSON."""
    if isinstance(obj, list):
        return max((_check_snapshot_e8_drift(x) for x in obj), default=0)
    if not isinstance(obj, dict):
        return 0
    raw_map: dict[str, str] = {}
    for src in (obj, obj.get("priceFilter"), obj.get("lotSizeFilter"), obj.get("leverageFilter"), obj.get("raw")):
        if isinstance(src, dict):
            raw_map.update({rk.replace("_", "").lower(): rv.strip() for rk, rv in src.items() if not rk.endswith("_e8") and isinstance(rv, str) and rv.strip()})
    max_drift = 0
    for key, val in obj.items():
        if key.endswith("_e8") and val is not None:
            max_drift = max(max_drift, _e8_drift(val))
            base = key[:-3].replace("_", "").lower()
            rk = base if base in raw_map else RAW_KEY_ALIASES.get(base, "")
            if rk in raw_map:
                max_drift = max(max_drift, abs(parse_e8(raw_map[rk]) - val))
        elif isinstance(val, (dict, list)):
            max_drift = max(max_drift, _check_snapshot_e8_drift(val))
    return max_drift

def _extract_manifest_window(data_dir: Path) -> dict[str, Any]:
    """Read manifest window fields deterministically from census/download_manifest.json."""
    manifest = _read_json_optional(data_dir / "census" / "download_manifest.json")
    src: dict[str, Any] = {}
    if isinstance(manifest, dict):
        for cand in (manifest.get("manifest_window"), manifest.get("window"), manifest):
            if isinstance(cand, dict) and any(k in cand for k in ("window_start_ms", "start_ms", "window_end_ms", "end_ms", "days")):
                src = {**manifest, **cand}
                break
    start_ms, end_ms = _to_int_ms(src.get("window_start_ms", src.get("start_ms"))), _to_int_ms(src.get("window_end_ms", src.get("end_ms")))
    days = src.get("days") if src.get("days") is not None else ((end_ms - start_ms) // DAY_MS if start_ms is not None and end_ms is not None and end_ms >= start_ms else None)
    return {
        "days": days, "window_end_ms": end_ms, "window_start_ms": start_ms,
        "window_end_utc": src.get("window_end_utc") or (utc_ms_to_iso(end_ms) if end_ms is not None else None),
        "window_start_utc": src.get("window_start_utc") or (utc_ms_to_iso(start_ms) if start_ms is not None else None),
    }

def _infer_funding_key(row: dict[str, Any], delta_ms: int | None) -> str:
    """Resolve inferred funding interval key ('8', '4', '1', or 'null')."""
    for field in ("inferred_interval_hours", "interval_hours"):
        if field in row:
            return "null" if row[field] is None else str(row[field])
    return {HOUR_MS: "1", 4 * HOUR_MS: "4", 8 * HOUR_MS: "8"}.get(delta_ms or -1, "null")

def _is_ohlc_violation(row: dict[str, Any]) -> bool:
    """Check OHLC positivity and high/low containment in integer E8 space."""
    vals = [row.get("open_e8"), row.get("high_e8"), row.get("low_e8"), row.get("close_e8")]
    return any(isinstance(v, bool) or not isinstance(v, int) for v in vals) or vals[2] <= 0 or not (vals[2] <= vals[0] <= vals[1] and vals[2] <= vals[3] <= vals[1])

def _audit_symbol_rows(series: str, step_ms: int | None, rows: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
    """Audit timestamps, gaps, OHLC invariants, and E8 drift for one symbol file."""
    max_drift, ts_list = 0, []
    for row in rows:
        for key, val in row.items():
            if key.endswith("_e8") and val is not None:
                max_drift = max(max_drift, _e8_drift(val))
        ts_val = row.get("ts_ms")
        if isinstance(ts_val, bool) or not isinstance(ts_val, int):
            raise TypeError(f"Invalid ts_ms in {series}: {ts_val!r}")
        ts_list.append(ts_val)
    uniq_ts = sorted(set(ts_list))
    first_ts, last_ts = (uniq_ts[0], uniq_ts[-1]) if uniq_ts else (None, None)
    entry: dict[str, Any] = {
        "duplicate_count": len(ts_list) - len(uniq_ts), "first_ts_ms": first_ts, "last_ts_ms": last_ts,
        "first_utc": utc_ms_to_iso(first_ts) if first_ts is not None else None,
        "last_utc": utc_ms_to_iso(last_ts) if last_ts is not None else None,
        "max_abs_drift_e8": max_drift, "rows": len(rows),
        "strictly_monotonic": all(ts_list[i] > ts_list[i - 1] for i in range(1, len(ts_list))),
    }
    if step_ms is not None:
        diffs = [uniq_ts[i] - uniq_ts[i - 1] for i in range(1, len(uniq_ts)) if uniq_ts[i] - uniq_ts[i - 1] > step_ms]
        missing_bars = sum((d - 1) // step_ms for d in diffs)
        expected_bars = ((last_ts - first_ts) // step_ms) + 1 if first_ts is not None and last_ts is not None else 0
        entry.update({"expected_bars": expected_bars, "gap_count": len(diffs), "missing_bars": missing_bars,
                      "gap_pct_str": _dec_str(missing_bars, expected_bars, "0.0001", scale=100)})
    else:
        dist: dict[str, int] = {}
        for i, row in enumerate(rows):
            ikey = _infer_funding_key(row, (ts_list[i] - ts_list[i - 1]) if i > 0 else None)
            dist[ikey] = dist.get(ikey, 0) + 1
        entry["inferred_interval_hours_dist"] = dict(sorted(dist.items()))
        entry["large_gap_gt_8h_count"] = sum(1 for i in range(1, len(uniq_ts)) if uniq_ts[i] - uniq_ts[i - 1] > 8 * HOUR_MS)
    if any(t in series for t in ("kline", "mark", "index")) or (bool(rows) and all(k in rows[0] for k in ("open_e8", "high_e8", "low_e8", "close_e8"))):
        entry["ohlc_violations"] = sum(1 for row in rows if _is_ohlc_violation(row))
    return entry, max_drift

def _audit_series(data_dir: Path) -> tuple[dict[str, Any], int]:
    """Audit all present historical series directories sorted alphabetically."""
    out, global_drift = {}, 0
    for series, step_ms in SERIES_STEPS_MS.items():
        sdir = data_dir / series
        if not sdir.is_dir():
            continue
        symbols: dict[str, Any] = {}
        tot_rows = tot_dups = tot_gaps = tot_missing = tot_ohlc = tot_large_8h = 0
        has_ohlc = False
        for fpath in sorted(sdir.glob("*.jsonl"), key=lambda p: p.stem):
            res, drift = _audit_symbol_rows(series, step_ms, read_jsonl(fpath))
            global_drift, symbols[fpath.stem] = max(global_drift, drift), res
            tot_rows, tot_dups = tot_rows + res["rows"], tot_dups + res["duplicate_count"]
            tot_gaps, tot_missing = tot_gaps + res.get("gap_count", 0), tot_missing + res.get("missing_bars", 0)
            tot_large_8h += res.get("large_gap_gt_8h_count", 0)
            if "ohlc_violations" in res:
                has_ohlc, tot_ohlc = True, tot_ohlc + res["ohlc_violations"]
        summary: dict[str, Any] = {"step_ms": step_ms, "symbol_count": len(symbols), "symbols": symbols, "total_duplicates": tot_dups, "total_rows": tot_rows}
        if step_ms is not None:
            summary["total_gaps"], summary["total_missing_bars"] = tot_gaps, tot_missing
        else:
            summary["total_large_gaps_gt_8h"] = tot_large_8h
        if has_ohlc:
            summary["total_ohlc_violations"] = tot_ohlc
        out[series] = summary
    return out, global_drift

def _extract_instruments_list(snapshot: Any) -> list[dict[str, Any]]:
    """Extract linear instrument records from bybit_instruments_snapshot.json."""
    if isinstance(snapshot, list):
        return [x for x in snapshot if isinstance(x, dict)]
    if isinstance(snapshot, dict):
        for key in ("instruments", "all_linear", "list", "items", "rows", "symbols"):
            if isinstance(snapshot.get(key), list):
                return [x for x in snapshot[key] if isinstance(x, dict)]
        res = snapshot.get("result")
        if isinstance(res, dict) and isinstance(res.get("list"), list):
            return [x for x in res["list"] if isinstance(x, dict)]
    return []

def _audit_survivorship(data_dir: Path, window_start_ms: int | None) -> tuple[dict[str, Any], int]:
    """Audit instrument statuses, launch censoring, and delistings."""
    snap = _read_json_optional(data_dir / "census" / "bybit_instruments_snapshot.json")
    if snap is None:
        return {"present": False}, 0
    drift, instruments = _check_snapshot_e8_drift(snap), _extract_instruments_list(snap)
    all_status, usdt_status, launched_inside, usdt_total = {}, {}, [], 0
    for inst in instruments:
        status, ctype, qcoin, sym = str(inst.get("status") or "Unknown"), inst.get("contractType", inst.get("contract_type")), inst.get("quoteCoin", inst.get("quote_coin")), str(inst.get("symbol") or "")
        all_status[status] = all_status.get(status, 0) + 1
        if ctype != "LinearPerpetual" or not (qcoin == "USDT" or (qcoin is None and sym.endswith("USDT"))):
            continue
        usdt_total += 1
        usdt_status[status] = usdt_status.get(status, 0) + 1
        launch_ms = _to_int_ms(inst.get("launchTime_ms", inst.get("launch_time_ms", inst.get("launchTime"))))
        if status == "Trading" and window_start_ms is not None and launch_ms is not None and launch_ms > window_start_ms:
            launched_inside.append(sym)
    trading, closed = usdt_status.get("Trading", 0), usdt_status.get("Closed", 0)
    return {
        "all_linear_status_counts": dict(sorted(all_status.items())), "all_linear_total": len(instruments),
        "censored_fraction_str": _dec_str(len(launched_inside), trading, "0.000001"), "closed_usdt_perp_count": closed,
        "delisting_ratio_str": _dec_str(closed, trading + closed, "0.000001"), "launched_inside_window_count": len(launched_inside),
        "launched_inside_window_symbols": sorted(launched_inside), "present": True, "trading_usdt_perp_count": trading,
        "usdt_perp_status_counts": dict(sorted(usdt_status.items())), "usdt_perp_total": usdt_total,
    }, drift

def _empty_bucket() -> dict[str, int]:
    return {"contiguous_24h_bars": 0, "ge_20pct": 0, "ge_30pct": 0, "ge_40pct": 0, "turnover_ge_20m_bars": 0}

def _audit_1h_windows(data_dir: Path) -> dict[str, Any]:
    """Compute descriptive-only (K=0) 1h bars meeting 24h turnover and return thresholds."""
    kdir, totals, by_symbol, by_month = data_dir / "bybit_kline_1h", _empty_bucket(), {}, {}
    if not kdir.is_dir():
        return {"by_symbol": by_symbol, "by_utc_month": by_month, "descriptive_only": True, "totals": totals}
    for fpath in sorted(kdir.glob("*.jsonl"), key=lambda p: p.stem):
        rows, sym_b, prefix, run = read_jsonl(fpath), _empty_bucket(), [0], 0
        for row in rows:
            prefix.append(prefix[-1] + row["turnover_e8"])
        for i in range(1, len(rows)):
            run = run + 1 if rows[i]["ts_ms"] - rows[i - 1]["ts_ms"] == HOUR_MS else 0
            if i < 24 or run < 24 or rows[i]["ts_ms"] - rows[i - 24]["ts_ms"] != 24 * HOUR_MS or rows[i - 24]["close_e8"] <= 0:
                continue
            turnover_24h_e8, ret_bps_e8 = prefix[i + 1] - prefix[i - 23], bps_e8(rows[i]["close_e8"] - rows[i - 24]["close_e8"], rows[i - 24]["close_e8"])
            mon_b = by_month.setdefault(utc_ms_to_iso(rows[i]["ts_ms"])[:7], _empty_bucket())
            buckets = (totals, sym_b, mon_b)
            for b in buckets:
                b["contiguous_24h_bars"] += 1
            if turnover_24h_e8 >= MIN_TURNOVER_24H_E8:
                for b in buckets:
                    b["turnover_ge_20m_bars"] += 1
                for label, thresh in PUMP_THRESHOLDS:
                    if ret_bps_e8 >= thresh:
                        for b in buckets:
                            b[label] += 1
        by_symbol[fpath.stem] = sym_b
    return {"by_symbol": by_symbol, "by_utc_month": dict(sorted(by_month.items())), "descriptive_only": True, "totals": totals}

def _l5_brief(rec: dict[str, Any]) -> dict[str, Any]:
    """Build compact deterministic L5 summary entry for one symbol."""
    l5_e8, buy, sell = rec.get("med_min_l5_byb_e8"), rec.get("buy_to_cover") or {}, rec.get("sell") or {}
    return {
        "buy_slip_2000_bps_str": (buy.get("2000") or {}).get("slippage_bps_str"), "buy_slip_500_bps_str": (buy.get("500") or {}).get("slippage_bps_str"),
        "cohort_tags": rec.get("cohort_tags", []), "med_min_l5_byb_e8": l5_e8,
        "med_min_l5_byb_str": format_e8(l5_e8) if isinstance(l5_e8, int) else None, "med_spread_bps_e8": rec.get("med_spread_bps_e8"),
        "samples_ok": rec.get("samples_ok"), "sell_slip_2000_bps_str": (sell.get("2000") or {}).get("slippage_bps_str"),
        "sell_slip_500_bps_str": (sell.get("500") or {}).get("slippage_bps_str"), "symbol": rec.get("symbol"), "turnover24h_byb_e8": rec.get("turnover24h_byb_e8"),
    }

def _consolidate_census(data_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Consolidate L5 census report (including M1 audit & top/bottom 5) and Binance status."""
    l5 = _read_json_optional(data_dir / "census" / "l5_census_report.json")
    if isinstance(l5, dict):
        entries = l5.get("symbols") if isinstance(l5.get("symbols"), list) else []
        m1_audit = l5.get("m1_exclusive_audit") or {
            str(r.get("symbol")): _l5_brief(r) for r in sorted(entries, key=lambda x: str(x.get("symbol", "")))
            if r.get("is_m1_exclusive_audit") or "M1_EXCLUSIVE_AUDIT" in (r.get("cohort_tags") or []) or r.get("symbol") in M1_EXTRA_SYMBOLS
        }
        eligible = [r for r in entries if isinstance(r.get("med_min_l5_byb_e8"), int) and ("BYBIT_MANIFEST" in (r.get("cohort_tags") or []) or (not r.get("cohort_tags") and not r.get("is_m1_exclusive_audit")))]
        top5 = l5.get("top5_most_liquid_eligible") or [_l5_brief(r) for r in sorted(eligible, key=lambda x: (-x["med_min_l5_byb_e8"], str(x.get("symbol", ""))))[:5]]
        bot5 = l5.get("bottom5_least_liquid_eligible") or [_l5_brief(r) for r in sorted(eligible, key=lambda x: (x["med_min_l5_byb_e8"], str(x.get("symbol", ""))))[:5]]
        warn_msg = l5.get("cross_sectional_warning_message") or (l5.get("cross_sectional_warning") if isinstance(l5.get("cross_sectional_warning"), str) else "Cross-sectional live L5 snapshot only; does not represent historical depth.")
        l5_summary = {"bottom5_least_liquid_eligible": bot5, "cross_sectional_warning": warn_msg, "m1_exclusive_audit": m1_audit, "present": True, "symbols_count": l5.get("symbols_count", len(entries)), "top5_most_liquid_eligible": top5}
    else:
        l5_summary = {"bottom5_least_liquid_eligible": [], "cross_sectional_warning": "census/l5_census_report.json not found", "m1_exclusive_audit": {}, "present": False, "top5_most_liquid_eligible": []}
    bstat = _read_json_optional(data_dir / "census" / "binance_status.json")
    return l5_summary, ({**bstat, "present": True} if isinstance(bstat, dict) else {"present": False})


def audit_dataset(data_dir: Path, out_path: Path | None = None) -> dict[str, Any]:
    """Run offline deterministic forensic dataset audit (K=0) and optionally write canonical JSON."""
    root = Path(data_dir)
    manifest_window = _extract_manifest_window(root)
    series_integrity, series_drift = _audit_series(root)
    survivorship, snap_drift = _audit_survivorship(root, manifest_window["window_start_ms"])
    l5_summary, binance_summary = _consolidate_census(root)
    summary: dict[str, Any] = {
        "binance_status": binance_summary, "descriptive_1h_windows": _audit_1h_windows(root), "k_budget_used": 0,
        "l5_census_summary": l5_summary, "m_cum_v6uv": 0, "manifest_window": manifest_window,
        "max_abs_drift_e8": max(series_drift, snap_drift), "offline_only": True,
        "series_integrity": series_integrity, "survivorship_audit": survivorship,
    }
    if out_path is not None:
        write_json_canonical(out_path, summary)
    return summary


def _run_self_test() -> int:
    """Run deterministic 2x SHA-256 and exact-count offline self-test in TemporaryDirectory."""
    w_start = 1_767_225_600_000
    def bar(ts: int, close_e8: int, low_e8: int = 99 * E8) -> dict[str, int]:
        return {"ts_ms": ts, "open_e8": 100 * E8, "high_e8": max(100 * E8, close_e8), "low_e8": low_e8, "close_e8": close_e8, "turnover_e8": 1_000_000 * E8}
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir) / "data_local"
        write_json_canonical(root / "census" / "download_manifest.json", {"days": 3, "window_end_ms": w_start + 3 * DAY_MS, "window_start_ms": w_start})
        write_json_canonical(root / "census" / "bybit_instruments_snapshot.json", {"instruments": [
            {"symbol": "AAAUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "launchTime": str(w_start - DAY_MS), "priceFilter": {"tickSize": "0.1"}, "tick_size_e8": 10_000_000},
            {"symbol": "BBBUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "launchTime": str(w_start + HOUR_MS), "lotSizeFilter": {"qtyStep": "0.01", "minNotionalValue": "5"}, "qty_step_e8": 1_000_000, "min_notional_value_e8": 500_000_000},
            {"symbol": "OLDUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Closed", "launchTime": str(w_start - 10 * DAY_MS)},
            {"symbol": "NEWUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "PreLaunch", "launchTime": "0"},
            {"symbol": "BTCUSDC", "contractType": "LinearPerpetual", "quoteCoin": "USDC", "status": "Trading", "launchTime": str(w_start - DAY_MS)},
        ]})
        write_json_canonical(root / "census" / "l5_census_report.json", {"cross_sectional_warning": True, "cross_sectional_warning_message": "Snapshot-only depth", "symbols_count": 3, "symbols": [
            {"symbol": "AAAUSDT", "cohort_tags": ["BYBIT_MANIFEST"], "is_m1_exclusive_audit": False, "med_min_l5_byb_e8": 50_000 * E8, "buy_to_cover": {"500": {"slippage_bps_str": "1.00000000"}, "2000": {"slippage_bps_str": "2.00000000"}}, "sell": {}},
            {"symbol": "BBBUSDT", "cohort_tags": ["BYBIT_MANIFEST"], "is_m1_exclusive_audit": False, "med_min_l5_byb_e8": 5_000 * E8, "buy_to_cover": {"500": {"slippage_bps_str": "10.00000000"}, "2000": {"slippage_bps_str": "25.00000000"}}, "sell": {}},
            {"symbol": "RIVERUSDT", "cohort_tags": ["M1_EXCLUSIVE_AUDIT"], "is_m1_exclusive_audit": True, "med_min_l5_byb_e8": 800 * E8, "buy_to_cover": {"500": {"slippage_bps_str": "50.00000000"}, "2000": {"slippage_bps_str": "UNFILLABLE_L50"}}, "sell": {}},
        ]})
        write_json_canonical(root / "census" / "binance_status.json", {"http_status": 451, "status": "DEGRADED_GEO_451"})
        closes = {24: 120 * E8, 25: 130 * E8, 26: 140 * E8, 27: 105 * E8}
        write_jsonl_canonical(root / "bybit_kline_1h" / "AAAUSDT.jsonl", [bar(w_start + i * HOUR_MS, closes.get(i, 100 * E8), 0 if i == 27 else 99 * E8) for i in range(28)] + [bar(w_start + 29 * HOUR_MS, 100 * E8), bar(w_start + 29 * HOUR_MS, 100 * E8)])
        write_jsonl_canonical(root / "bybit_funding" / "AAAUSDT.jsonl", [
            {"ts_ms": w_start, "funding_rate_e8": 10_000, "inferred_interval_hours": None}, {"ts_ms": w_start + 8 * HOUR_MS, "funding_rate_e8": 10_000, "inferred_interval_hours": 8},
            {"ts_ms": w_start + 12 * HOUR_MS, "funding_rate_e8": 5_000, "inferred_interval_hours": 4}, {"ts_ms": w_start + 13 * HOUR_MS, "funding_rate_e8": 2_500, "inferred_interval_hours": 1},
            {"ts_ms": w_start + 29 * HOUR_MS, "funding_rate_e8": 10_000, "inferred_interval_hours": None},
        ])
        write_jsonl_canonical(root / "binance_1h" / "AAAUSDT.jsonl", [{"ts_ms": w_start, "close_e8": 100 * E8, "quote_volume_e8": 500_000 * E8, "taker_buy_share_e8": 50_000_000}])
        out1, out2 = Path(tmpdir) / "audit_1.json", Path(tmpdir) / "audit_2.json"
        s1, s2 = audit_dataset(root, out1), audit_dataset(root, out2)
        h1, h2 = sha256_file(out1), sha256_file(out2)
        assert h1 == h2 and s1 == s2 and s1["max_abs_drift_e8"] == 0 and s1["k_budget_used"] == 0 and s1["offline_only"] is True
        aaa, fnd, surv = s1["series_integrity"]["bybit_kline_1h"]["symbols"]["AAAUSDT"], s1["series_integrity"]["bybit_funding"]["symbols"]["AAAUSDT"], s1["survivorship_audit"]
        assert (aaa["gap_count"], aaa["missing_bars"], aaa["duplicate_count"], aaa["strictly_monotonic"], aaa["ohlc_violations"]) == (1, 1, 1, False, 1)
        assert fnd["large_gap_gt_8h_count"] == 1 and fnd["inferred_interval_hours_dist"] == {"1": 1, "4": 1, "8": 1, "null": 2}
        assert surv["launched_inside_window_count"] == 1 and Decimal(surv["censored_fraction_str"]) == Decimal("0.5") and surv["delisting_ratio_str"] == "0.333333"
        pumps, l5s = s1["descriptive_1h_windows"]["totals"], s1["l5_census_summary"]
        assert (pumps["ge_20pct"], pumps["ge_30pct"], pumps["ge_40pct"]) == (3, 2, 1)
        assert l5s["top5_most_liquid_eligible"][0]["symbol"] == "AAAUSDT" and l5s["bottom5_least_liquid_eligible"][0]["symbol"] == "BBBUSDT"
        assert l5s["m1_exclusive_audit"]["RIVERUSDT"]["buy_slip_2000_bps_str"] == "UNFILLABLE_L50"
    print(json.dumps({"self_test": "PASS", "sha256_run1": h1, "sha256_run2": h2, "max_abs_drift_e8": 0}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for offline deterministic dataset auditing."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Phase 0A offline deterministic dataset auditor")
    parser.add_argument("--data-dir", type=Path, default=Path("data_local"), help="Input dataset directory")
    parser.add_argument("--out", type=Path, default=Path("data_local/audit_summary.json"), help="Output summary JSON")
    parser.add_argument("--self-test", action="store_true", help="Run offline synthetic self-test")
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    summary = audit_dataset(args.data_dir, args.out)
    print(json.dumps({"audit": "PASS", "max_abs_drift_e8": summary["max_abs_drift_e8"], "out": str(args.out)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
