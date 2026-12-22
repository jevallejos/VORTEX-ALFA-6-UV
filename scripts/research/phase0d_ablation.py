#!/usr/bin/env python3
"""Phase 0D ablation orchestrator for M6 (Track A) and M7 (Track B) in VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse, csv, io, json, math, random, sys, tempfile
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

try:
    from v6uv_common import E8, div_round_half_even, median_e8, sha256_file, write_json_canonical, write_jsonl_canonical, write_text_lf
    from v6uv_progress import ProgressBar
    from v6uv_sim_data import MS_5M, MS_15M, MS_1H, Q4_START_MS, build_btc_context, load_sim_datastore
    from v6uv_stats import compute_split_metrics, holm_bonferroni, newey_west_t_stat, select_train_candidate
    from m6_signals import M6Signal, filter_m6_signals, load_hourly_cache, scan_m6_signals
    from m6_engine import M6_FRICTION_SCENARIOS, build_m6_configs, run_m6_simulation
    from m7_signals import precompute_m7_placebo_outcomes, scan_m7_epochs
    from m7_engine import M7_FRICTION_SCENARIOS, build_m7_configs, run_m7_placebo_iter, run_m7_simulation
except ImportError:
    from scripts.research.v6uv_common import E8, div_round_half_even, median_e8, sha256_file, write_json_canonical, write_jsonl_canonical, write_text_lf
    from scripts.research.v6uv_progress import ProgressBar
    from scripts.research.v6uv_sim_data import MS_5M, MS_15M, MS_1H, Q4_START_MS, build_btc_context, load_sim_datastore
    from scripts.research.v6uv_stats import compute_split_metrics, holm_bonferroni, newey_west_t_stat, select_train_candidate
    from scripts.research.m6_signals import M6Signal, filter_m6_signals, load_hourly_cache, scan_m6_signals
    from scripts.research.m6_engine import M6_FRICTION_SCENARIOS, build_m6_configs, run_m6_simulation
    from scripts.research.m7_signals import precompute_m7_placebo_outcomes, scan_m7_epochs
    from scripts.research.m7_engine import M7_FRICTION_SCENARIOS, build_m7_configs, run_m7_placebo_iter, run_m7_simulation

BASE_EQUITY_E8, K_CUM_V6UV = 2000 * E8, 28
CAP_TIERS_USD, L5_CLIPS, L5_ASSUMED_BPS = (200, 500, 2000), ("100", "200", "500", "1000", "2000"), (10, 20, 25, 40, 50, 100)
CSV_FIELDS = [
    "track", "config_id", "param_a", "param_b", "param_c", "split", "scenario", "slip_entry_bps", "slip_stop_bps",
    "initial_equity_e8", "n_trades", "n_indep_4h", "signals_skipped_dust", "win_rate_pct", "gross_pnl_e8",
    "total_fees_e8", "total_funding_e8", "net_pnl_e8", "net_ret_pct", "profit_factor", "mdd_pct",
    "squeeze_mdd_pct", "squeeze_liquidations", "t_nw_primary", "t_nw_trade", "t_nw_daily",
    "p_two_tailed_primary", "p_holm_cum28", "max_abs_drift_e8",
]


def _daily_returns(daily_mtm: list[tuple[int, int]]) -> list[float]:
    return [(eq1 - eq0) / float(eq0) for (_, eq0), (_, eq1) in zip(daily_mtm[:-1], daily_mtm[1:]) if eq0 > 0]


def _enrich_metrics(res: Any, split: str, track: str) -> dict[str, Any]:
    """Compute split metrics with both trade-level and daily-MTM Newey-West t-stats."""
    m = compute_split_metrics(res, split)
    d_rets = _daily_returns(res.daily_mtm_equity_e8)
    nw_d = newey_west_t_stat(d_rets)
    m["t_nw_trade"], m["p_two_tailed_trade"], m["nw_lag_trade"] = m["t_nw"], m["p_two_tailed"], m["nw_lag"]
    m["t_nw_daily"], m["p_two_tailed_daily"], m["nw_lag_daily"] = nw_d["t_nw"], nw_d["p_two_tailed"], nw_d["lag"]
    m["n_daily_returns"] = len(d_rets)
    m["squeeze_mdd_dir_e8"], m["squeeze_mdd_gross_e8"] = res.squeeze_mdd_dir_e8, res.squeeze_mdd_gross_e8
    m["squeeze_liquidations_dir"], m["squeeze_liquidations_gross"] = res.squeeze_liquidations_dir, res.squeeze_liquidations_gross
    if track == "M7":
        m["rebalance_epochs_count"], m["emergency_stops_count"] = res.rebalance_epochs_count, res.emergency_stops_count
        m["t_nw"], m["p_two_tailed"], m["nw_lag"] = m["t_nw_daily"], m["p_two_tailed_daily"], m["nw_lag_daily"]
    return m


def _dist_float(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"p05": 0.0, "p50": 0.0, "p95": 0.0, "mean": 0.0, "max": 0.0}
    ordered, n = sorted(vals), len(vals)
    def _q(q: float) -> float:
        pos = q * (n - 1)
        lo = math.floor(pos)
        return ordered[lo] + (pos - lo) * (ordered[min(n - 1, lo + 1)] - ordered[lo])
    return {"p05": _q(0.05), "p50": _q(0.50), "p95": _q(0.95), "mean": sum(ordered) / n, "max": ordered[-1]}


def _dist_e8(vals: list[int]) -> dict[str, int]:
    if not vals:
        return {"p05": 0, "p50": 0, "p95": 0, "mean": 0, "max": 0}
    ordered, n = sorted(vals), len(vals)
    def _q(qp: int) -> int:
        lo, rem = divmod(qp * (n - 1), 100)
        return ordered[lo] if (rem == 0 or lo + 1 >= n) else ordered[lo] + div_round_half_even(rem * (ordered[lo + 1] - ordered[lo]), 100)
    return {"p05": _q(5), "p50": _q(50), "p95": _q(95), "mean": div_round_half_even(sum(ordered), n), "max": ordered[-1]}


def _eval_gates_0d(oos_base: dict[str, Any], oos_stress: dict[str, Any], p_holm: float, placebo: dict[str, Any]) -> dict[str, Any]:
    """Evaluate mandatory Phase 0D G1-G6 gates and assign GO_CANDIDATE or FALSADO_KILL."""
    q3, q4 = oos_base["oos_bull_q3"], oos_base["oos_bear_q4"]
    gates = {
        "G1": {"pass": oos_base["n_indep_4h"] >= 100, "n_indep_4h": oos_base["n_indep_4h"], "min_required": 100},
        "G2": {"pass": oos_base["net_pnl_e8"] > 0 and bool(oos_base["pf_ge_135"]) and oos_stress["net_pnl_e8"] > 0, "net_pnl_e8": oos_base["net_pnl_e8"], "profit_factor": oos_base["profit_factor"], "pf_ge_135": bool(oos_base["pf_ge_135"]), "stress_net_pnl_e8": oos_stress["net_pnl_e8"]},
        "G3": {"pass": oos_base["net_pnl_ex_top3_e8"] > 0 and oos_base["loso_min_net_pnl_e8"] > 0, "net_pnl_ex_top3_e8": oos_base["net_pnl_ex_top3_e8"], "loso_min_net_pnl_e8": oos_base["loso_min_net_pnl_e8"], "loso_worst_symbol": oos_base["loso_worst_symbol"]},
        "G4": {"pass": oos_base["mdd_e8"] <= 12_000_000 and q3["mdd_e8"] <= 12_000_000 and q4["mdd_e8"] <= 12_000_000 and q3["net_ret_e8"] >= -5_000_000 and q4["net_ret_e8"] >= -5_000_000, "mdd_e8": oos_base["mdd_e8"], "bull_q3_mdd_e8": q3["mdd_e8"], "bear_q4_mdd_e8": q4["mdd_e8"], "bull_q3_net_ret_e8": q3["net_ret_e8"], "bear_q4_net_ret_e8": q4["net_ret_e8"]},
        "G5": {"pass": oos_base["squeeze_liquidations_dir"] == 0 and oos_base["squeeze_liquidations_gross"] == 0 and oos_base["squeeze_mdd_dir_e8"] <= 12_000_000 and oos_base["squeeze_mdd_gross_e8"] <= 12_000_000, "squeeze_liquidations_dir": oos_base["squeeze_liquidations_dir"], "squeeze_liquidations_gross": oos_base["squeeze_liquidations_gross"], "squeeze_mdd_dir_e8": oos_base["squeeze_mdd_dir_e8"], "squeeze_mdd_gross_e8": oos_base["squeeze_mdd_gross_e8"]},
        "G6": {"pass": oos_base["t_nw"] > 0.0 and float(p_holm) < 0.01 and float(placebo["p_placebo"]) < 0.05, "t_nw": oos_base["t_nw"], "p_holm_cum28": float(p_holm), "p_placebo": float(placebo["p_placebo"])},
    }
    passed = sum(1 for g in gates.values() if g["pass"])
    return {"gates": gates, "gates_passed": passed, "gates_total": 6, "verdict": "GO_CANDIDATE" if passed == 6 else "FALSADO_KILL"}


def _audit_l5(store: Any, trades: list[Any]) -> dict[str, Any]:
    """Cross-audit real OOS traded symbols against L5 depth census across all clips and bps tiers."""
    l5_map = store.get_l5_census()
    traded = sorted({str(tr.symbol) for tr in trades})
    present = [l5_map[s] for s in traded if s in l5_map]
    med_l5 = median_e8([int(x["med_min_l5_byb_e8"]) for x in present if x.get("med_min_l5_byb_e8") is not None])
    sides: dict[str, Any] = {}
    for side in ("buy_to_cover", "sell"):
        clips: dict[str, Any] = {}
        for clip in L5_CLIPS:
            vals = [int(e["slippage_bps_e8"]) for item in present for e in [item.get(side, {}).get(clip, {})] if e.get("status") == "FILLED" and e.get("slippage_bps_e8") is not None]
            med_v, max_v = median_e8(vals), (max(vals) if vals else None)
            vs = {str(bps): {"sim_bps": bps, "sim_bps_e8": bps * E8, "headroom_median_bps_e8": None if med_v is None else bps * E8 - med_v, "headroom_max_bps_e8": None if max_v is None else bps * E8 - max_v, "median_within_assumption": False if med_v is None else med_v <= bps * E8, "max_within_assumption": False if max_v is None else max_v <= bps * E8, "n_exceeding_assumption": sum(1 for v in vals if v > bps * E8)} for bps in L5_ASSUMED_BPS}
            clips[clip] = {"n_valid": len(vals), "median_bps_e8": med_v, "max_bps_e8": max_v, "vs_simulated_slippage": vs}
        sides[side] = clips
    return {"n_traded_symbols": len(traded), "n_present_in_l5": len(present), "missing_symbols": [s for s in traded if s not in l5_map], "traded_symbols": traded, "med_min_l5_byb_e8": med_l5, "sides": sides}


def _placebo_summary(t_vals: list[float], pnl_vals: list[int], hits_t: int, hits_p: int, obs_t: float, obs_pnl: int, n_iter: int, seed: int, max_drift: int, extra: dict[str, Any]) -> dict[str, Any]:
    return {
        **extra, "n_iter": n_iter, "seed": seed, "obs_t_nw": float(obs_t), "obs_net_pnl_e8": int(obs_pnl),
        "hits_t_nw": hits_t, "hits_net_pnl": hits_p, "p_placebo": (1 + hits_t) / (n_iter + 1),
        "p_placebo_net_pnl": (1 + hits_p) / (n_iter + 1), "max_abs_drift_e8": max_drift,
        "t_nw_dist": _dist_float(t_vals), "net_pnl_e8_dist": _dist_e8(pnl_vals),
    }


def _run_placebo_m6(store: Any, btc_ctx: Any, m6_scan: Any, cand_cfg: Any, n_sample: int, obs_t: float, obs_pnl: int, mid: int, we: int, n_iter: int, seed: int, exec_cache: dict[str, Any], traj_cache: dict[Any, Any], pb: ProgressBar) -> dict[str, Any]:
    if cand_cfg.btc_mode == "BTC_TREND":
        pool = [M6Signal(c.symbol, c.t_close_ms, c.btc_trend, c.close_e8, c.delta_stop_e8, c.er_12h_e8, c.pass_l24, c.pass_l48, c.btc_trend, True) for c in m6_scan.placebo_pool_oos if mid <= c.t_close_ms < we and c.btc_trend != 0]
    else:
        pool = [c for c in m6_scan.placebo_pool_oos if mid <= c.t_close_ms < we]
    pool_size, k, rng = len(pool), min(len(pool), max(0, int(n_sample))), random.Random(seed)
    t_vals, pnl_vals, hits_t, hits_p, max_drift = [], [], 0, 0, 0
    for i in range(n_iter):
        sampled = [pool[j] for j in sorted(rng.sample(range(pool_size), k))]
        sim = run_m6_simulation(store, btc_ctx, sampled, cand_cfg, mid, we, compute_mtm_and_g5=False, exec_cache=exec_cache, traj_cache=traj_cache)
        if sim.max_abs_drift_e8 != 0:
            raise AssertionError(f"Non-zero E8 drift in M6 placebo iter {i}: {sim.max_abs_drift_e8}")
        max_drift = max(max_drift, sim.max_abs_drift_e8)
        rets = [tr.net_pnl_e8 / float(tr.equity_before_e8) for tr in sim.trades if tr.equity_before_e8 > 0]
        t_nw, pnl = newey_west_t_stat(rets)["t_nw"], sim.net_pnl_e8
        t_vals.append(t_nw); pnl_vals.append(pnl)
        hits_t += int(t_nw >= obs_t); hits_p += int(pnl >= obs_pnl)
        pb.advance(1, f"M6 placebo {i + 1}/{n_iter}")
    return _placebo_summary(t_vals, pnl_vals, hits_t, hits_p, obs_t, obs_pnl, n_iter, seed, max_drift, {"pool_size": pool_size, "sample_size": k})


def _run_placebo_m7(store: Any, m7_scan: Any, cand_cfg: Any, cand_oos_res: Any, obs_t: float, obs_pnl: int, mid: int, we: int, n_iter: int, seed: int, pb: ProgressBar) -> dict[str, Any]:
    oos_epochs = [ep for ep in m7_scan.epochs_by_l[cand_cfg.l_mom] if mid <= ep.ts_close_ms < we and (cand_cfg.h_reb == 12 or ep.is_24h_utc)]
    outcomes = precompute_m7_placebo_outcomes(store, oos_epochs, cand_cfg.h_reb, cand_cfg.slip_entry_bps, cand_cfg.slip_stop_bps, we)
    slots_by_ts = {ts_e: (n_l, n_s) for ts_e, n_l, n_s in cand_oos_res.epoch_slot_counts}
    rng = random.Random(seed)
    t_vals, pnl_vals, hits_t, hits_p, max_drift = [], [], 0, 0, 0
    for i in range(n_iter):
        picks: list[list[tuple[str, int]]] = []
        for ep in oos_epochs:
            n_l, n_s = slots_by_ts.get(ep.ts_close_ms, (0, 0))
            elig = ep.eligible_symbols
            k = min(len(elig), n_l + n_s)
            chosen = rng.sample(elig, k)
            n_take = min(n_l, k)
            picks.append([(sym, 1) for sym in chosen[:n_take]] + [(sym, -1) for sym in chosen[n_take:]])
        daily_eq, net_pnl_e8, drift = run_m7_placebo_iter(store, oos_epochs, outcomes, cand_cfg, picks)
        if drift != 0:
            raise AssertionError(f"Non-zero E8 drift in M7 placebo iter {i}: {drift}")
        max_drift = max(max_drift, drift)
        t_nw = newey_west_t_stat(_daily_returns(daily_eq))["t_nw"]
        t_vals.append(t_nw); pnl_vals.append(net_pnl_e8)
        hits_t += int(t_nw >= obs_t); hits_p += int(net_pnl_e8 >= obs_pnl)
        pb.advance(1, f"M7 placebo {i + 1}/{n_iter}")
    return _placebo_summary(t_vals, pnl_vals, hits_t, hits_p, obs_t, obs_pnl, n_iter, seed, max_drift, {"oos_epochs_count": len(oos_epochs), "sample_slots_total": sum(n_l + n_s for _, n_l, n_s in cand_oos_res.epoch_slot_counts)})


def _csv_row(track: str, cfg: Any, params: tuple[Any, Any, Any], split: str, scen: str, slip_e: int, slip_s: int, m: dict[str, Any], p_holm_str: Any) -> dict[str, Any]:
    return {
        "track": track, "config_id": cfg.config_id, "param_a": params[0], "param_b": params[1], "param_c": params[2],
        "split": split, "scenario": scen, "slip_entry_bps": slip_e, "slip_stop_bps": slip_s,
        "initial_equity_e8": m["initial_equity_e8"], "n_trades": m["n_trades"], "n_indep_4h": m["n_indep_4h"],
        "signals_skipped_dust": m["signals_skipped_dust"], "win_rate_pct": m["win_rate_pct"], "gross_pnl_e8": m["gross_pnl_e8"],
        "total_fees_e8": m["total_fees_e8"], "total_funding_e8": m["total_funding_e8"], "net_pnl_e8": m["net_pnl_e8"],
        "net_ret_pct": m["net_ret_pct"], "profit_factor": m["profit_factor"], "mdd_pct": m["mdd_pct"],
        "squeeze_mdd_pct": m["squeeze_mdd_pct"], "squeeze_liquidations": m["squeeze_liquidations"],
        "t_nw_primary": m["t_nw"], "t_nw_trade": m["t_nw_trade"], "t_nw_daily": m["t_nw_daily"],
        "p_two_tailed_primary": m["p_two_tailed"], "p_holm_cum28": p_holm_str, "max_abs_drift_e8": m["max_abs_drift_e8"],
    }


def _run_track(
    track: str, store: Any, btc_ctx: Any, cfgs: list[Any], scenarios: tuple[tuple[str, int, int], ...],
    scan_out: Any, placebo_iters: int, seed: int, pb: ProgressBar,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    """Run 48-point grid, Train selection, Holm-28, placebo, G1-G6, sensitivity, and L5 audit for a track."""
    ws, mid, we = store.window_start_ms, store.mid_ms, store.window_end_ms
    exec_cache: dict[str, Any] = {}
    traj_cache: dict[Any, Any] = {}
    grid: dict[str, dict[str, dict[str, dict[str, Any]]]] = defaultdict(lambda: {"TRAIN": {}, "OOS": {}})
    oos_base_res, oos_sigs, max_drift = {}, {}, 0
    for cfg in cfgs:
        for split, s_ms, e_ms in (("TRAIN", ws, mid), ("OOS", mid, we)):
            if track == "M6":
                sigs = filter_m6_signals(scan_out.signals, cfg.l_brk, cfg.btc_mode, s_ms, e_ms)
                if split == "OOS":
                    oos_sigs[cfg.config_id] = sigs
            for scen, slip_e, slip_s in scenarios:
                sc_cfg = replace(cfg, slip_entry_bps=slip_e, slip_stop_bps=slip_s)
                res = run_m6_simulation(store, btc_ctx, sigs, sc_cfg, s_ms, e_ms, compute_mtm_and_g5=True, exec_cache=exec_cache, traj_cache=traj_cache) if track == "M6" else run_m7_simulation(store, btc_ctx, scan_out.epochs_by_l[cfg.l_mom], sc_cfg, s_ms, e_ms, compute_mtm_and_g5=True)
                max_drift = max(max_drift, res.max_abs_drift_e8)
                grid[cfg.config_id][split][scen] = _enrich_metrics(res, split, track)
                if split == "OOS" and scen == "BASE":
                    oos_base_res[cfg.config_id] = res
                pb.advance(1, f"{track} {cfg.config_id} {split} {scen}")
    sel = select_train_candidate({c.config_id: grid[c.config_id]["TRAIN"]["BASE"] for c in cfgs})
    cand_id = sel["selected_config_id"]
    cand_cfg = next(c for c in cfgs if c.config_id == cand_id)
    holm_map = holm_bonferroni({c.config_id: grid[c.config_id]["OOS"]["BASE"]["p_two_tailed"] for c in cfgs}, k_total=K_CUM_V6UV)
    cand_oos_base = grid[cand_id]["OOS"]["BASE"]
    placebo = _run_placebo_m6(store, btc_ctx, scan_out, cand_cfg, len(oos_sigs[cand_id]), cand_oos_base["t_nw_trade"], cand_oos_base["net_pnl_e8"], mid, we, placebo_iters, seed, exec_cache, traj_cache, pb) if track == "M6" else _run_placebo_m7(store, scan_out, cand_cfg, oos_base_res[cand_id], cand_oos_base["t_nw_daily"], cand_oos_base["net_pnl_e8"], mid, we, placebo_iters, seed, pb)
    max_drift = max(max_drift, placebo["max_abs_drift_e8"])
    gates = _eval_gates_0d(cand_oos_base, grid[cand_id]["OOS"]["STRESS"], holm_map[cand_id], placebo)
    sens: dict[str, Any] = {}
    for cap_usd in CAP_TIERS_USD:
        sc_cfg = replace(cand_cfg, initial_equity_e8=cap_usd * E8)
        s_res = run_m6_simulation(store, btc_ctx, oos_sigs[cand_id], sc_cfg, mid, we, compute_mtm_and_g5=True, exec_cache=exec_cache, traj_cache=traj_cache) if track == "M6" else run_m7_simulation(store, btc_ctx, scan_out.epochs_by_l[cand_cfg.l_mom], sc_cfg, mid, we, compute_mtm_and_g5=True)
        max_drift = max(max_drift, s_res.max_abs_drift_e8)
        sm = _enrich_metrics(s_res, "OOS", track)
        sens[str(cap_usd)] = {k: sm[k] for k in ("initial_equity_e8", "n_trades", "n_indep_4h", "signals_skipped_dust", "net_pnl_e8", "net_ret_pct", "profit_factor", "mdd_pct", "t_nw", "t_nw_trade", "t_nw_daily", "max_abs_drift_e8")} | {"capital_usd": cap_usd}
        pb.advance(1, f"{track} sens ${cap_usd}")
    rows = [
        _csv_row(track, cfg, (cfg.l_brk, cfg.btc_mode, cfg.exit_style) if track == "M6" else (cfg.l_mom, cfg.h_reb, cfg.port_mode), split, scen, se, ss, grid[cfg.config_id][split][scen], holm_map[cfg.config_id] if (split == "OOS" and scen == "BASE") else "")
        for cfg in cfgs for split in ("TRAIN", "OOS") for scen, se, ss in scenarios
    ]
    return {
        "k_track": len(cfgs), "primary_t_nw_basis": "trade" if track == "M6" else "daily_mtm",
        "scan_diagnostics": scan_out.diagnostics, "configs": [asdict(c) for c in cfgs],
        "grid_results": {cid: dict(sp_map) for cid, sp_map in grid.items()}, "train_selection": sel,
        "selected_config_id": cand_id, "p_holm_cum28": holm_map, "placebo_oos": placebo,
        "gates_g1_g6": gates, "capital_sensitivity_oos": sens, "l5_cross_audit": _audit_l5(store, oos_base_res[cand_id].trades),
    }, rows, max_drift


def run_ablation(data_dir: str | Path, out_json: str | Path, out_csv: str | Path, *, placebo_iters: int = 2000, seed: int = 20261222, quiet: bool = False) -> dict[str, Any]:
    """Execute full deterministic Phase 0D ablation for M6 and M7 and emit canonical JSON/CSV."""
    store = load_sim_datastore(data_dir)
    btc_ctx, hourly_cache = build_btc_context(store), load_hourly_cache(store)
    m6_scan, m7_scan = scan_m6_signals(store, hourly_cache), scan_m7_epochs(store, hourly_cache)
    m6_cfgs, m7_cfgs = build_m6_configs(10, 25, BASE_EQUITY_E8), build_m7_configs(10, 25, BASE_EQUITY_E8)
    total_steps = len(m6_cfgs) * 2 * len(M6_FRICTION_SCENARIOS) + len(m7_cfgs) * 2 * len(M7_FRICTION_SCENARIOS) + 2 * placebo_iters + 2 * len(CAP_TIERS_USD)
    pb = ProgressBar("phase0d_ablation", total_steps, enabled=not quiet)
    try:
        m6_res, m6_rows, d6 = _run_track("M6", store, btc_ctx, m6_cfgs, M6_FRICTION_SCENARIOS, m6_scan, placebo_iters, seed, pb)
        m7_res, m7_rows, d7 = _run_track("M7", store, btc_ctx, m7_cfgs, M7_FRICTION_SCENARIOS, m7_scan, placebo_iters, seed, pb)
    finally:
        pb.finish("DONE")
    global_drift = max(d6, d7)
    if global_drift != 0:
        raise AssertionError(f"Non-zero global_max_abs_drift_e8: {global_drift}")
    all_rows = sorted(m6_rows + m7_rows, key=lambda r: (r["track"], r["config_id"], r["split"], r["scenario"]))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader(); writer.writerows(all_rows)
    write_text_lf(out_csv, buf.getvalue())
    report = {
        "schema_version": "phase0d_ablation_v1",
        "budget": {"k_prev": 12, "k_m6": len(m6_cfgs), "k_m7": len(m7_cfgs), "k_phase0d": len(m6_cfgs) + len(m7_cfgs), "m_cum_v6uv": K_CUM_V6UV},
        "universe": {"anchor_symbol": store.anchor_symbol, "active_symbols_count": len(store.symbols), "active_symbols": list(store.symbols), "selected_count": store.selected_count, "pure_crypto_count": store.pure_crypto_count, "rejected_meta_count": store.rejected_meta_count, "rejected_binance_count": store.rejected_binance_count, "window_start_ms": store.window_start_ms, "window_end_ms": store.window_end_ms, "mid_ms": store.mid_ms},
        "global_max_abs_drift_e8": global_drift, "tracks": {"M6": m6_res, "M7": m7_res}, "summary_rows_count": len(all_rows),
    }
    write_json_canonical(out_json, report)
    return report


def _build_synthetic_fixture(root: Path) -> None:
    """Create deterministic 432h offline fixture (216h Train + 216h OOS) triggering M6 and M7."""
    ws, we = Q4_START_MS - 312 * MS_1H, Q4_START_MS + 120 * MS_1H
    syms = ["ANCHOR0USDT", "ASSET1USDT", "ASSET2USDT", "ASSET3USDT", "ASSET4USDT"]
    write_json_canonical(Path(root, "census", "download_manifest.json"), {"window_start_ms": ws, "window_end_ms": we, "window_start_utc": "2026-09-18T00:00:00Z", "window_end_utc": "2026-10-06T00:00:00Z", "regime_anchors": [syms[0]], "selected_symbols": [{"symbol": s} for s in syms]})
    write_json_canonical(Path(root, "census", "bybit_instruments_snapshot.json"), {"instruments": [{"symbol": s, "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", "marketRegion": "", "fundingInterval": 480, "priceFilter": {"tickSize": "0.01"}, "lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001", "minNotionalValue": "5"}} for s in syms]})
    clips = {c: {"filled_samples": 6, "slippage_bps_e8": (i + 1) * 50_000_000, "status": "FILLED", "unfillable_samples": 0} for i, c in enumerate(L5_CLIPS)}
    write_json_canonical(Path(root, "census", "l5_census_report.json"), {"symbols": [{"symbol": s, "med_min_l5_byb_e8": 500_000 * E8, "med_spread_bps_e8": 20_000_000, "buy_to_cover": clips, "sell": clips} for s in syms]})
    total_h, brk_hrs = (we - ws) // MS_1H, {60, 120, 185, 250, 310, 380}
    for idx, sym in enumerate(syms):
        k1h, m1h, b1h, k15, m15, k5, fund = [], [], [], [], [], [], []
        for h in range(total_h):
            t_h = ws + h * MS_1H
            if idx == 0:
                base_p = 100 * E8 + (h * 30_000_000 if h < 260 else (520 - h) * 30_000_000)
            elif idx in (1, 3):
                base_p = 100 * E8 + h * (45_000_000 if idx == 1 else 30_000_000) + (3 * E8 if h in brk_hrs else 0)
            else:
                base_p = max(15 * E8, 320 * E8 - h * (45_000_000 if idx == 2 else 30_000_000) - (3 * E8 if h in brk_hrs else 0))
            turn = 3_000_000 * E8 if h in brk_hrs else 1_200_000 * E8
            tbs = 60_000_000 if idx in (1, 3) else (40_000_000 if idx in (2, 4) else 50_000_000)
            hi_p, lo_p = base_p + E8, max(5 * E8, base_p - E8)
            k1h.append({"ts_ms": t_h, "open_e8": base_p, "high_e8": hi_p, "low_e8": lo_p, "close_e8": base_p, "volume_e8": 10_000 * E8, "turnover_e8": turn})
            m1h.append({"ts_ms": t_h, "open_e8": base_p, "high_e8": hi_p, "low_e8": lo_p, "close_e8": base_p})
            b1h.append({"ts_ms": t_h, "close_e8": base_p, "quote_volume_e8": 2_500_000 * E8, "taker_buy_quote_volume_e8": (2_500_000 * E8 * tbs) // E8, "taker_buy_share_e8": tbs})
            if h % 8 == 0:
                fund.append({"ts_ms": t_h, "funding_rate_e8": 5_000 if (idx % 2 == 0) else -5_000, "inferred_interval_hours": 8})
            for q in range(4):
                t_15 = t_h + q * MS_15M
                k15.append({"ts_ms": t_15, "open_e8": base_p, "high_e8": hi_p, "low_e8": lo_p, "close_e8": base_p, "volume_e8": 2_500 * E8, "turnover_e8": turn // 4})
                m15.append({"ts_ms": t_15, "open_e8": base_p, "high_e8": hi_p, "low_e8": lo_p, "close_e8": base_p})
            for f in range(12):
                k5.append({"ts_ms": t_h + f * MS_5M, "open_e8": base_p, "high_e8": hi_p, "low_e8": lo_p, "close_e8": base_p, "volume_e8": 800 * E8, "turnover_e8": turn // 12})
        for sub, rows in (("bybit_kline_1h", k1h), ("bybit_mark_1h", m1h), ("bybit_index_1h", m1h), ("binance_1h", b1h), ("bybit_funding", fund), ("bybit_kline_15m", k15), ("bybit_mark_15m", m15), ("bybit_index_15m", m15), ("bybit_kline_5m", k5)):
            write_jsonl_canonical(Path(root, sub, f"{sym}.jsonl"), rows)


def _run_self_test() -> int:
    """Verify full M6+M7 ablation, non-empty trades, zero E8 drift, 96 CSV rows, and 2x SHA-256 determinism."""
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp, "data")
        _build_synthetic_fixture(data_dir)
        j1, c1, j2, c2 = Path(tmp, "r1.json"), Path(tmp, "s1.csv"), Path(tmp, "r2.json"), Path(tmp, "s2.csv")
        rep1 = run_ablation(data_dir, j1, c1, placebo_iters=10, seed=20261222, quiet=True)
        rep2 = run_ablation(data_dir, j2, c2, placebo_iters=10, seed=20261222, quiet=True)
        assert rep1["global_max_abs_drift_e8"] == 0 and rep2["global_max_abs_drift_e8"] == 0
        assert rep1["summary_rows_count"] == 96 and len(c1.read_text(encoding="utf-8").splitlines()) == 97
        assert sha256_file(j1) == sha256_file(j2) and sha256_file(c1) == sha256_file(c2)
        assert b"\r" not in j1.read_bytes() and b"\r" not in c1.read_bytes()
        assert rep1["tracks"]["M6"]["placebo_oos"]["sample_size"] > 0 and rep1["tracks"]["M7"]["placebo_oos"]["sample_slots_total"] > 0
        for trk in ("M6", "M7"):
            td = rep1["tracks"][trk]
            assert td["gates_g1_g6"]["verdict"] in ("GO_CANDIDATE", "FALSADO_KILL")
            assert set(td["capital_sensitivity_oos"].keys()) == {"200", "500", "2000"}
            assert td["grid_results"][td["selected_config_id"]]["OOS"]["BASE"]["n_trades"] > 0 and td["l5_cross_audit"]["n_present_in_l5"] > 0
        print(json.dumps({"self_test": "PASS", "rows": rep1["summary_rows_count"], "m6_trades": rep1["tracks"]["M6"]["grid_results"][rep1["tracks"]["M6"]["selected_config_id"]]["OOS"]["BASE"]["n_trades"], "m7_trades": rep1["tracks"]["M7"]["grid_results"][rep1["tracks"]["M7"]["selected_config_id"]]["OOS"]["BASE"]["n_trades"], "sha256_json": sha256_file(j1), "sha256_csv": sha256_file(c1)}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Phase 0D ablation."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Phase 0D M6+M7 ablation orchestrator")
    p.add_argument("--data-dir", default="data_local"); p.add_argument("--out-json", default="data_local/phase0d_results.json")
    p.add_argument("--out-csv", default="data_local/phase0d_summary.csv"); p.add_argument("--placebo-iters", type=int, default=2000)
    p.add_argument("--seed", type=int, default=20261222); p.add_argument("--quiet", action="store_true"); p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    rep = run_ablation(args.data_dir, args.out_json, args.out_csv, placebo_iters=args.placebo_iters, seed=args.seed, quiet=args.quiet)
    print(json.dumps({"status": "OK", "global_max_abs_drift_e8": rep["global_max_abs_drift_e8"], "m6_verdict": rep["tracks"]["M6"]["gates_g1_g6"]["verdict"], "m7_verdict": rep["tracks"]["M7"]["gates_g1_g6"]["verdict"], "summary_rows_count": rep["summary_rows_count"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
