#!/usr/bin/env python3
"""Phase 0B deterministic K=12 ablation, placebo test, and L5 cross-audit for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse, csv, io, json, sys, tempfile
from pathlib import Path
from typing import Any

if __package__:
    from .v6uv_common import E8, median_e8, sha256_file, utc_ms_to_iso, write_json_canonical, write_jsonl_canonical, write_text_lf
    from .v6uv_progress import ProgressBar
    from .v6uv_sim_data import MS_15M, MS_1H, MS_5M, assert_zero_float_ast, build_btc_context, load_sim_datastore
    from .v6uv_signals import filter_signals_for_config, scan_all_signals
    from .v6uv_sim_engine import SimConfig, TrajectoryCache, run_portfolio_simulation
    from .v6uv_stats import compute_split_metrics, evaluate_gates_g1_g6, holm_bonferroni, run_placebo_test, select_train_candidate
else:
    from v6uv_common import E8, median_e8, sha256_file, utc_ms_to_iso, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_progress import ProgressBar
    from v6uv_sim_data import MS_15M, MS_1H, MS_5M, assert_zero_float_ast, build_btc_context, load_sim_datastore
    from v6uv_signals import filter_signals_for_config, scan_all_signals
    from v6uv_sim_engine import SimConfig, TrajectoryCache, run_portfolio_simulation
    from v6uv_stats import compute_split_metrics, evaluate_gates_g1_g6, holm_bonferroni, run_placebo_test, select_train_candidate

THETA_GRID, STOP_POLICIES, BTC_FILTERS = (20, 30, 40), ("STOP_FIJO", "BE_TRAS_TP1"), (True, False)
SLIP_GRID_BPS, CAPITAL_GRID_USD, L5_TIERS = (25, 50, 100), (200, 500, 2000), ("100", "200", "500", "1000", "2000")
CSV_FIELDS: tuple[str, ...] = (
    "config_id", "theta_pct", "stop_policy", "btc_filter", "split", "slip_bps", "initial_equity_e8",
    "n_signals", "n_trades", "n_indep_4h", "signals_skipped_dust", "win_rate_pct", "net_pnl_e8", "net_ret_pct",
    "profit_factor", "mdd_pct", "squeeze_liquidations", "t_nw", "p_two_tailed", "p_holm_oos", "max_abs_drift_e8",
)


def build_k12_grid() -> list[dict[str, Any]]:
    """Build exact K=12 ablation grid in canonical theta x stop_policy x btc_filter order."""
    return [
        {"config_id": f"P{th}_{sp}_BTC_{'ON' if bf else 'OFF'}", "theta_pct": th, "stop_policy": sp, "btc_filter": bf}
        for th in THETA_GRID for sp in STOP_POLICIES for bf in BTC_FILTERS
    ]


def _make_cfg(spec: dict[str, Any], slip_bps: int, cap_usd: int) -> SimConfig:
    return SimConfig(spec["config_id"], spec["theta_pct"], spec["stop_policy"], spec["btc_filter"], slip_bps, cap_usd * E8)


def _trade_symbol(trade: Any) -> str:
    return str(trade["symbol"] if isinstance(trade, dict) else trade.symbol)


def _unwrap_e8_int(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if not isinstance(val, dict):
        return None
    for k in ("slippage_bps_e8", "med_bps_e8", "median_bps_e8", "med_slip_bps_e8", "med_slippage_bps_e8", "med_e8", "median_e8", "bps_e8", "e8", "med", "median"):
        v = val.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    for k in sorted(val):
        kl, v = k.lower(), val[k]
        if "bin" not in kl and ("med" in kl or "p50" in kl) and "e8" in kl and isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def _side_key_rank(key: str, side: str) -> tuple[int, str]:
    kl = key.lower()
    rank = 0 if kl == side else (1 if ("med" in kl or "p50" in kl) else (3 if any(b in kl for b in ("max", "min", "p95", "p99")) else 2))
    return (rank, kl)


def _extract_tier_slip_e8(entry: dict[str, Any], side: str, tier: str) -> int | None:
    boxes: list[dict[str, Any]] = [entry]
    for k in sorted((k for k, v in entry.items() if isinstance(v, dict) and "bin" not in k.lower()), key=lambda s: (0 if "byb" in s.lower() else 1, s)):
        boxes.append(entry[k])
        boxes.extend(entry[k][sk] for sk in sorted(entry[k]) if isinstance(entry[k][sk], dict) and "bin" not in sk.lower())
    for box in boxes:
        got = _unwrap_e8_int(box[side].get(tier)) if isinstance(box.get(side), dict) else None
        if got is not None:
            return got
        if isinstance(box.get(tier), dict):
            tbox = box[tier]
            for k in sorted((k for k in tbox if "bin" not in k.lower() and side in k.lower()), key=lambda s: _side_key_rank(s, side)):
                got = _unwrap_e8_int(tbox[k])
                if got is not None:
                    return got
        for k in sorted((k for k in box if "bin" not in k.lower() and side in k.lower()), key=lambda s: _side_key_rank(s, side)):
            v = box[k]
            got = _unwrap_e8_int(v.get(tier) if isinstance(v, dict) else (v if tier in k.split("_") else None))
            if got is not None:
                return got
    return None


def _audit_l5_symbols(l5_map: dict[str, dict[str, Any]], symbols: list[str]) -> dict[str, Any]:
    sorted_syms, per_symbol, missing, spreads, min_l5s = sorted(set(symbols)), {}, [], [], []
    btc_by_tier: dict[str, list[int]] = {"500": [], "2000": []}
    for sym in sorted_syms:
        entry = l5_map.get(sym)
        if not isinstance(entry, dict):
            missing.append(sym); per_symbol[sym] = {"present_in_census": False}; continue
        sp, ml = _unwrap_e8_int(entry.get("med_spread_bps_e8")), _unwrap_e8_int(entry.get("med_min_l5_byb_e8"))
        if sp is not None: spreads.append(sp)
        if ml is not None: min_l5s.append(ml)
        b_map = {t: _extract_tier_slip_e8(entry, "buy_to_cover", t) for t in L5_TIERS}
        s_map = {t: _extract_tier_slip_e8(entry, "sell", t) for t in L5_TIERS}
        for tk in ("500", "2000"):
            if b_map[tk] is not None: btc_by_tier[tk].append(int(b_map[tk]))
        per_symbol[sym] = {"present_in_census": True, "med_spread_bps_e8": sp, "med_min_l5_byb_e8": ml, "buy_to_cover_bps_e8": b_map, "sell_bps_e8": s_map}
    agg_btc: dict[str, dict[str, Any]] = {}
    for tk in ("500", "2000"):
        vals = btc_by_tier[tk]
        med_v, max_v = median_e8(vals), (max(vals) if vals else None)
        cmp_map = {
            str(sb): {
                "sim_bps": sb, "sim_bps_e8": sb * E8,
                "median_within_assumption": (med_v <= sb * E8) if med_v is not None else None,
                "max_within_assumption": (max_v <= sb * E8) if max_v is not None else None,
                "n_exceeding_assumption": sum(1 for v in vals if v > sb * E8),
                "headroom_median_bps_e8": (sb * E8 - med_v) if med_v is not None else None,
                "headroom_max_bps_e8": (sb * E8 - max_v) if max_v is not None else None,
            } for sb in SLIP_GRID_BPS
        }
        agg_btc[tk] = {"n_valid": len(vals), "median_bps_e8": med_v, "max_bps_e8": max_v, "vs_simulated_slippage": cmp_map}
    return {
        "n_unique_symbols": len(sorted_syms), "n_in_census": len(sorted_syms) - len(missing), "missing_symbols": missing,
        "med_spread_bps_e8": median_e8(spreads), "med_min_l5_byb_e8": median_e8(min_l5s), "buy_to_cover_aggregate": agg_btc, "per_symbol": per_symbol,
    }


def _build_csv_rows(grid_specs: list[dict[str, Any]], grid_results: dict[str, Any], sig_counts: dict[tuple[str, str], int], drift_map: dict[tuple[str, str, int], int], base_cap_e8: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for g in grid_specs:
        cid = g["config_id"]
        for split in ("TRAIN", "OOS"):
            for slip in SLIP_GRID_BPS:
                m = grid_results[cid][split][str(slip)]
                rows.append({
                    "config_id": cid, "theta_pct": g["theta_pct"], "stop_policy": g["stop_policy"], "btc_filter": g["btc_filter"],
                    "split": split, "slip_bps": slip, "initial_equity_e8": base_cap_e8, "n_signals": m.get("signals_received", sig_counts[(cid, split)]),
                    "n_trades": m.get("n_trades", 0), "n_indep_4h": m.get("n_indep_4h", 0), "signals_skipped_dust": m.get("signals_skipped_dust", 0),
                    "win_rate_pct": m.get("win_rate_pct", ""), "net_pnl_e8": m.get("net_pnl_e8", 0), "net_ret_pct": m.get("net_ret_pct", ""),
                    "profit_factor": m.get("profit_factor", ""), "mdd_pct": m.get("mdd_pct", ""), "squeeze_liquidations": m.get("squeeze_liquidations", 0),
                    "t_nw": m.get("t_nw", ""), "p_two_tailed": m.get("p_two_tailed", ""), "p_holm_oos": m.get("p_holm_oos", ""),
                    "max_abs_drift_e8": drift_map[(cid, split, slip)],
                })
    rows.sort(key=lambda r: (r["config_id"], 0 if r["split"] == "TRAIN" else 1, int(r["slip_bps"])))
    return rows


def _write_summary_csv(path: str | Path, rows: list[dict[str, Any]]) -> Path:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(CSV_FIELDS), lineterminator="\n")
    writer.writeheader()
    writer.writerows({k: ("" if r.get(k) is None else r.get(k)) for k in CSV_FIELDS} for r in rows)
    return write_text_lf(path, buf.getvalue())


def run_ablation(
    data_dir: str | Path, out_json: str | Path | None = None, out_csv: str | Path | None = None,
    placebo_iters: int = 2000, placebo_seed: int = 20261221, show_progress: bool = True,
) -> dict[str, Any]:
    """Execute full Phase 0B K=12 ablation, Holm-Bonferroni, placebo, capital sensitivity, and L5 cross-audit."""
    store = load_sim_datastore(data_dir)
    btc_ctx = build_btc_context(store)
    pb_scan = ProgressBar("scan_15m", len(store.symbols), enabled=show_progress)
    scan = scan_all_signals(store, btc_ctx, progress=pb_scan)
    pb_scan.finish("DONE")

    traj_cache, grid_specs, base_cap_e8 = TrajectoryCache(), build_k12_grid(), 2000 * E8
    config_ids, spec_by_id = [g["config_id"] for g in grid_specs], {g["config_id"]: g for g in grid_specs}
    splits = (("TRAIN", store.window_start_ms, store.mid_ms), ("OOS", store.mid_ms, store.window_end_ms))
    grid_results: dict[str, dict[str, dict[str, dict[str, Any]]]] = {cid: {"TRAIN": {}, "OOS": {}} for cid in config_ids}
    sig_cache: dict[tuple[int, bool, str], list[Any]] = {}
    sig_counts, drift_map, oos_base_syms, global_max_abs_drift_e8 = {}, {}, {}, 0

    all_signals = scan.strategy_signals if hasattr(scan, "strategy_signals") else getattr(scan, "signals", [])
    pb_grid = ProgressBar("ablation_k12", 72, enabled=show_progress)
    for g in grid_specs:
        cid, theta, btc_f = g["config_id"], g["theta_pct"], g["btc_filter"]
        for split, s_start, s_end in splits:
            skey = (theta, btc_f, split)
            if skey not in sig_cache:
                sig_cache[skey] = filter_signals_for_config(all_signals, theta, btc_f, split)
            sigs = sig_cache[skey]
            sig_counts[(cid, split)] = len(sigs)
            for slip in SLIP_GRID_BPS:
                res = run_portfolio_simulation(store, btc_ctx, sigs, _make_cfg(g, slip, 2000), s_start, s_end, compute_mtm_and_g5=True, traj_cache=traj_cache)
                drift = int(res.max_abs_drift_e8)
                drift_map[(cid, split, slip)] = drift
                global_max_abs_drift_e8 = max(global_max_abs_drift_e8, drift)
                grid_results[cid][split][str(slip)] = dict(compute_split_metrics(res, split))
                if split == "OOS" and slip == 25:
                    oos_base_syms[cid] = sorted({_trade_symbol(t) for t in res.trades})
                pb_grid.advance(1, f"{cid} {split} +{slip}bp")
    pb_grid.finish("DONE")

    selection = select_train_candidate({cid: grid_results[cid]["TRAIN"]["25"] for cid in config_ids})
    cand_id = str(selection["selected_config_id"])
    p_holm_oos = holm_bonferroni({cid: grid_results[cid]["OOS"]["25"]["p_two_tailed"] for cid in config_ids}, k_total=12)
    for cid in config_ids:
        grid_results[cid]["OOS"]["25"]["p_holm_oos"] = p_holm_oos[cid]

    cs = spec_by_id[cand_id]
    cand_oos_sigs, cand_oos_base = sig_cache[(cs["theta_pct"], cs["btc_filter"], "OOS")], grid_results[cand_id]["OOS"]["25"]
    placebo_pool = getattr(scan, "placebo_pool_oos", None)
    placebo_pool = getattr(scan, "placebo_pool", []) if placebo_pool is None else placebo_pool
    pb_plac = ProgressBar("placebo_oos", placebo_iters, enabled=show_progress)
    placebo = run_placebo_test(
        store, btc_ctx, placebo_pool, _make_cfg(cs, 25, 2000), len(cand_oos_sigs), cand_oos_base["t_nw"], cand_oos_base["net_pnl_e8"],
        store.mid_ms, store.window_end_ms, n_iter=placebo_iters, seed=placebo_seed, traj_cache=traj_cache, progress=pb_plac,
    )
    pb_plac.finish("DONE")
    global_max_abs_drift_e8 = max(global_max_abs_drift_e8, int(placebo.get("max_abs_drift_e8", 0)))
    gates = evaluate_gates_g1_g6(cand_oos_base, grid_results[cand_id]["OOS"]["50"], p_holm_oos[cand_id], placebo)

    cap_sens: dict[str, dict[str, Any]] = {}
    for cap_usd in CAPITAL_GRID_USD:
        cap_res = run_portfolio_simulation(store, btc_ctx, cand_oos_sigs, _make_cfg(cs, 25, cap_usd), store.mid_ms, store.window_end_ms, compute_mtm_and_g5=True, traj_cache=traj_cache)
        cap_drift = int(cap_res.max_abs_drift_e8)
        global_max_abs_drift_e8 = max(global_max_abs_drift_e8, cap_drift)
        cm = compute_split_metrics(cap_res, "OOS")
        cap_sens[str(cap_usd)] = {
            "capital_usd": cap_usd, "initial_equity_e8": cap_usd * E8, "max_abs_drift_e8": cap_drift,
            "n_trades": cm.get("n_trades", 0), "signals_skipped_dust": cm.get("signals_skipped_dust", getattr(cap_res, "signals_skipped_dust", 0)),
            "net_pnl_e8": cm.get("net_pnl_e8", 0), "net_ret_pct": cm.get("net_ret_pct"),
            "profit_factor": cm.get("profit_factor"), "mdd_pct": cm.get("mdd_pct"), "t_nw": cm.get("t_nw"),
        }

    l5_map, all_oos_syms = store.get_l5_census(), sorted({s for syms in oos_base_syms.values() for s in syms})
    l5_audit = {
        "simulated_slippage_assumptions_bps": list(SLIP_GRID_BPS), "candidate_config_id": cand_id,
        "candidate_oos_base_2000": _audit_l5_symbols(l5_map, oos_base_syms.get(cand_id, [])),
        "all_k12_oos_base_2000": _audit_l5_symbols(l5_map, all_oos_syms),
    }
    csv_rows = _build_csv_rows(grid_specs, grid_results, sig_counts, drift_map, base_cap_e8)
    payload: dict[str, Any] = {
        "schema_version": "phase0b_ablation_v1",
        "universe": {
            "anchor_symbol": store.anchor_symbol, "window_start_ms": store.window_start_ms, "window_end_ms": store.window_end_ms,
            "mid_ms": store.mid_ms, "window_start_utc": store.window_start_utc, "window_end_utc": store.window_end_utc,
            "selected_count": store.selected_count, "pure_crypto_count": store.pure_crypto_count,
            "rejected_meta_count": store.rejected_meta_count, "rejected_binance_count": store.rejected_binance_count,
            "active_symbols_count": len(store.symbols), "active_symbols": list(store.symbols),
        },
        "scan_summary": {
            "total_signals": len(all_signals), "placebo_pool_oos_count": len(placebo_pool),
            "diagnostics": dict(getattr(scan, "diagnostics", {})),
        },
        "k12_grid": grid_specs, "base_capital_usd": 2000, "base_capital_e8": base_cap_e8,
        "slippage_grid_bps": list(SLIP_GRID_BPS), "grid_results": grid_results, "train_selection": selection,
        "selected_config_id": cand_id, "p_holm_oos": p_holm_oos, "placebo_oos": placebo, "gates_g1_g6": gates,
        "capital_sensitivity_oos": cap_sens, "l5_cross_audit": l5_audit,
        "summary_rows_count": len(csv_rows), "global_max_abs_drift_e8": global_max_abs_drift_e8,
    }
    if out_json is not None:
        write_json_canonical(out_json, payload)
    if out_csv is not None:
        _write_summary_csv(out_csv, csv_rows)
    return payload


def _build_synthetic_fixture(root: Path) -> None:
    ws, n15, syms = 1_767_225_600_000, 1536, ("ANCHOR0USDT", "ASSET1USDT")
    we = ws + n15 * MS_15M
    write_json_canonical(Path(root, "census", "download_manifest.json"), {
        "window_start_ms": ws, "window_end_ms": we, "window_start_utc": utc_ms_to_iso(ws),
        "window_end_utc": utc_ms_to_iso(we), "regime_anchors": [syms[0]], "selected_symbols": [{"symbol": s} for s in syms],
    })
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": [{
        "symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480,
        "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01", "minNotionalValue": "5"},
    } for s in syms]})
    write_json_canonical(Path(root, "census", "l5_census_report.json"), {"symbols": [{
        "symbol": s, "med_spread_bps_e8": (2 if i == 0 else 8) * E8, "med_min_l5_byb_e8": (500_000 if i == 0 else 25_000) * E8,
        "med_slippage_bps_e8": {
            "buy_to_cover": {"100": (1 + i * 3) * E8, "200": (2 + i * 5) * E8, "500": (4 + i * 10) * E8, "1000": (8 + i * 18) * E8, "2000": (15 + i * 30) * E8},
            "sell": {"100": (1 + i * 3) * E8, "200": (2 + i * 4) * E8, "500": (4 + i * 9) * E8, "1000": (8 + i * 16) * E8, "2000": (14 + i * 28) * E8},
        },
    } for i, s in enumerate(syms)]})
    def _alt_px(i: int) -> tuple[int, int]:
        for p in (240, 480, 960, 1200):
            if p <= i < p + 8: return (100 + (i - p + 1) * 7) * E8, 0
            if i == p + 8: return 146 * E8, 172 * E8
            if p + 8 < i < p + 40: return max(100 * E8, (146 - (i - p - 8) * 2) * E8), 0
        return 100 * E8, 0
    for sym in syms:
        k15, m15, i15, k5, b1h, fund, prev_c = [], [], [], [], [], [], 100 * E8
        for idx in range(n15):
            ts, (cl, whi) = ws + idx * MS_15M, ((100 * E8, 0) if sym == syms[0] else _alt_px(idx))
            op, hi, lo = prev_c, max(prev_c, cl, whi) + E8, max(E8, min(prev_c, cl) - E8)
            vol = (150_000 if cl > 110 * E8 else 15_000) * E8
            turn = (vol // E8) * (cl // E8) * E8
            k15.append({"ts_ms": ts, "open_e8": op, "high_e8": hi, "low_e8": lo, "close_e8": cl, "volume_e8": vol, "turnover_e8": turn})
            m15.append({"ts_ms": ts, "open_e8": op, "high_e8": hi, "low_e8": lo, "close_e8": cl})
            i15.append({"ts_ms": ts, "open_e8": op, "high_e8": hi, "low_e8": lo, "close_e8": (cl * 995) // 1000 if cl > 110 * E8 else cl})
            for sub in range(3):
                o5, c5 = op + ((cl - op) * sub) // 3, op + ((cl - op) * (sub + 1)) // 3
                k5.append({"ts_ms": ts + sub * MS_5M, "open_e8": o5, "high_e8": max(o5, c5) + (E8 // 2), "low_e8": max(E8, min(o5, c5) - (E8 // 2)), "close_e8": c5})
            if idx % 4 == 0:
                qv, tbs = turn * 4, (38_000_000 if cl > 110 * E8 else 60_000_000)
                b1h.append({"ts_ms": ws + (idx // 4) * MS_1H, "close_e8": cl, "quote_volume_e8": qv, "taker_buy_quote_volume_e8": (qv * tbs) // E8, "taker_buy_share_e8": tbs})
            if idx % 32 == 0:
                fund.append({"ts_ms": ts, "funding_rate_e8": 10_000, "inferred_interval_hours": 8})
            prev_c = cl
        for sub, rows in (("bybit_kline_15m", k15), ("bybit_mark_15m", m15), ("bybit_index_15m", i15), ("bybit_kline_5m", k5), ("binance_1h", b1h), ("bybit_funding", fund)):
            write_jsonl_canonical(Path(root, sub, f"{sym}.jsonl"), rows)


def _run_self_test() -> int:
    assert_zero_float_ast(__file__)
    raw = Path(__file__).read_bytes()
    lines = len(raw.decode("utf-8").splitlines())
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw and lines <= 350 and len(build_k12_grid()) == 12
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp); _build_synthetic_fixture(d)
        j1, c1, j2, c2 = Path(d, "r1.json"), Path(d, "r1.csv"), Path(d, "r2.json"), Path(d, "r2.csv")
        r1 = run_ablation(d, out_json=j1, out_csv=c1, placebo_iters=20, placebo_seed=20261221, show_progress=False)
        r2 = run_ablation(d, out_json=j2, out_csv=c2, placebo_iters=20, placebo_seed=20261221, show_progress=False)
        h1, h2, ch1, ch2 = sha256_file(j1), sha256_file(j2), sha256_file(c1), sha256_file(c2)
        assert h1 == h2 and ch1 == ch2 and r1["global_max_abs_drift_e8"] == 0 and r2["global_max_abs_drift_e8"] == 0
        assert len(r1["k12_grid"]) == 12 and r1["summary_rows_count"] == 72 and len(c1.read_text(encoding="utf-8").splitlines()) == 73
        assert b"\r" not in j1.read_bytes() and b"\r" not in c1.read_bytes() and set(r1["capital_sensitivity_oos"].keys()) == {"200", "500", "2000"}
        l5_chk = _audit_l5_symbols(load_sim_datastore(d).get_l5_census(), ["ASSET1USDT"])
        assert l5_chk["n_in_census"] == 1 and l5_chk["buy_to_cover_aggregate"]["500"]["median_bps_e8"] == 14 * E8 and l5_chk["buy_to_cover_aggregate"]["2000"]["vs_simulated_slippage"]["25"]["median_within_assumption"] is False
    print(json.dumps({"self_test": "PASS", "lines": lines, "sha256_json": h1, "sha256_csv": ch1, "global_max_abs_drift_e8": r1["global_max_abs_drift_e8"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Phase 0B K=12 ablation."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Phase 0B K=12 ablation runner")
    p.add_argument("--data-dir", default="data_local"); p.add_argument("--out-json", default="data_local/phase0b_results.json")
    p.add_argument("--out-csv", default="data_local/phase0b_summary.csv"); p.add_argument("--placebo-iters", type=int, default=2000)
    p.add_argument("--placebo-seed", type=int, default=20261221); p.add_argument("--no-progress", action="store_true"); p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    res = run_ablation(args.data_dir, out_json=args.out_json, out_csv=args.out_csv, placebo_iters=args.placebo_iters, placebo_seed=args.placebo_seed, show_progress=not args.no_progress)
    print(json.dumps({"status": "OK", "selected_config_id": res["selected_config_id"], "verdict": res["gates_g1_g6"].get("verdict"), "global_max_abs_drift_e8": res["global_max_abs_drift_e8"], "out_json": args.out_json, "out_csv": args.out_csv}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
