#!/usr/bin/env python3
"""Statistical inference, train selection, placebo Monte Carlo, and G1-G6 gates for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
import random
import sys
from types import SimpleNamespace
from typing import Any

try:
    from v6uv_common import E8, div_e8, div_round_half_even, format_e8, write_text_lf
    from v6uv_sim_data import MS_4H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore
except ImportError:
    from scripts.research.v6uv_common import E8, div_e8, div_round_half_even, format_e8, write_text_lf
    from scripts.research.v6uv_sim_data import MS_4H, Q3_START_MS, Q4_START_MS, BtcContext, SimDataStore

_SIM_RUNNER: Any = None


def _resolve_sim_fn() -> Any:
    """Resolve run_portfolio_simulation lazily from v6uv_sim_engine."""
    if _SIM_RUNNER is not None:
        return _SIM_RUNNER
    try:
        from v6uv_sim_engine import run_portfolio_simulation
    except ImportError:
        from scripts.research.v6uv_sim_engine import run_portfolio_simulation
    return run_portfolio_simulation


def count_indep_4h(entry_ts_list: list[int], window_ms: int = MS_4H) -> tuple[int, int]:
    """Count independent episodes by fixed-window clustering (primary) and inter-entry gap."""
    if not entry_ts_list:
        return (0, 0)
    ordered = sorted(int(ts) for ts in entry_ts_list)
    n_win, cluster_start, n_gap, prev_ts = 1, ordered[0], 1, ordered[0]
    for ts in ordered[1:]:
        if ts - cluster_start >= window_ms:
            n_win, cluster_start = n_win + 1, ts
        n_gap += int(ts - prev_ts >= window_ms)
        prev_ts = ts
    return (n_win, n_gap)


def newey_west_t_stat(returns: list[float]) -> dict[str, Any]:
    """Compute Newey-West HAC t-statistic using Bartlett lag floor(4 * (T/100)^(2/9))."""
    n = len(returns)
    if n <= 1:
        return {"t_nw": 0.0, "p_two_tailed": 1.0, "lag": 0, "mean": float(returns[0]) if n == 1 else 0.0, "se": 0.0}
    lag = min(n - 1, max(0, math.floor(4.0 * ((n / 100.0) ** (2.0 / 9.0)))))
    mu = sum(returns) / n
    e = [r - mu for r in returns]
    gamma_0 = sum(x * x for x in e) / n
    omega = gamma_0 + 2.0 * sum(
        (1.0 - k / (lag + 1.0)) * (sum(e[t] * e[t - k] for t in range(k, n)) / n) for k in range(1, lag + 1)
    )
    if omega <= 0.0:
        return {"t_nw": 0.0, "p_two_tailed": 1.0, "lag": lag, "mean": mu, "se": 0.0}
    se = math.sqrt(omega / n)
    t_nw = mu / se
    return {"t_nw": t_nw, "p_two_tailed": math.erfc(abs(t_nw) / math.sqrt(2.0)), "lag": lag, "mean": mu, "se": se}


def holm_bonferroni(p_map: dict[str, float], k_total: int = 12) -> dict[str, float]:
    """Compute step-down Holm-Bonferroni adjusted p-values across family size k_total."""
    ordered = sorted((float(p), cid) for cid, p in p_map.items())
    adj: dict[str, float] = {}
    prev = 0.0
    for i, (p_i, cid) in enumerate(ordered):
        prev = min(1.0, max(prev, (k_total - i) * p_i))
        adj[cid] = prev
    return adj


def _profit_factor(trades: list[Any]) -> tuple[int, int, float, bool]:
    wins_e8 = sum(t.net_pnl_e8 for t in trades if t.net_pnl_e8 > 0)
    losses_e8 = sum(-t.net_pnl_e8 for t in trades if t.net_pnl_e8 < 0)
    if losses_e8 > 0:
        return (wins_e8, losses_e8, wins_e8 / losses_e8, wins_e8 * 100 >= 135 * losses_e8)
    return (wins_e8, 0, 999.0 if wins_e8 > 0 else 0.0, wins_e8 > 0)


def _closed_mdd_e8(trades: list[Any], init_eq_e8: int) -> int:
    if not trades or init_eq_e8 <= 0:
        return 0
    eq, peak, mdd = init_eq_e8, init_eq_e8, 0
    for tr in sorted(trades, key=lambda t: (t.exit_ts_ms, t.entry_ts_ms)):
        eq += tr.net_pnl_e8
        if eq > peak:
            peak = eq
        elif peak > 0:
            mdd = max(mdd, E8 if eq <= 0 else div_e8(peak - eq, peak))
    return mdd


def _subperiod_metrics(sub_trades: list[Any], init_eq_e8: int, mtm_mdd_e8: int) -> dict[str, Any]:
    pnl_e8 = sum(t.net_pnl_e8 for t in sub_trades)
    n_indep, _ = count_indep_4h([t.entry_ts_ms for t in sub_trades])
    ret_e8 = div_e8(pnl_e8, init_eq_e8) if init_eq_e8 > 0 else 0
    mdd_e8 = max(int(mtm_mdd_e8), _closed_mdd_e8(sub_trades, init_eq_e8))
    _, _, pf, _ = _profit_factor(sub_trades)
    return {
        "n_trades": len(sub_trades), "n_indep_4h": n_indep, "net_pnl_e8": pnl_e8,
        "net_ret_e8": ret_e8, "net_ret_pct": round(ret_e8 / 1e6, 6),
        "mdd_e8": mdd_e8, "mdd_pct": round(mdd_e8 / 1e6, 6), "profit_factor": pf,
    }


def _regime_breakdown(trades: list[Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for label in ("BULL", "NEUTRAL", "BEAR"):
        sub = [t for t in trades if getattr(t, "btc_regime_30d", "NEUTRAL") == label]
        n, wins, (_, _, pf, _) = len(sub), sum(1 for t in sub if t.net_pnl_e8 > 0), _profit_factor(sub)
        out[label] = {"n_trades": n, "net_pnl_e8": sum(t.net_pnl_e8 for t in sub), "win_rate_pct": (100.0 * wins / n) if n > 0 else 0.0, "profit_factor": pf}
    return out


def compute_split_metrics(res: Any, split: str) -> dict[str, Any]:
    """Compute performance, robustness, LOSO, and NW HAC statistics for a SimResult split."""
    trades = res.trades
    n_trades = len(trades)
    rets = [tr.net_pnl_e8 / float(tr.equity_before_e8) for tr in trades if tr.equity_before_e8 > 0]
    nw = newey_west_t_stat(rets)
    n_indep_4h, n_indep_4h_gap = count_indep_4h([tr.entry_ts_ms for tr in trades])
    sum_wins_e8, sum_losses_e8, pf, pf_ge_135 = _profit_factor(trades)
    wins = sum(1 for t in trades if t.net_pnl_e8 > 0)
    win_rate_pct = (100.0 * wins / n_trades) if n_trades > 0 else 0.0
    net_ret_e8 = div_e8(res.net_pnl_e8, res.initial_equity_e8) if res.initial_equity_e8 > 0 else 0
    if n_trades > 0:
        sorted_pnls = sorted((t.net_pnl_e8 for t in trades), reverse=True)
        net_pnl_ex_top3_e8 = sum(sorted_pnls[max(1, (n_trades * 3 + 99) // 100):])
        sym_pnl: dict[str, int] = defaultdict(int)
        for tr in trades:
            sym_pnl[tr.symbol] += tr.net_pnl_e8
        loso_min_net_pnl_e8, loso_worst_symbol = min((res.net_pnl_e8 - p, s) for s, p in sym_pnl.items())
        symbols_traded_count = len(sym_pnl)
    else:
        net_pnl_ex_top3_e8, loso_min_net_pnl_e8, loso_worst_symbol, symbols_traded_count = 0, 0, "", 0
    metrics: dict[str, Any] = {
        "split": split, "initial_equity_e8": res.initial_equity_e8, "final_equity_e8": res.final_equity_e8,
        "gross_pnl_e8": res.gross_pnl_e8, "total_fees_e8": res.total_fees_e8, "total_funding_e8": res.total_funding_e8,
        "net_pnl_e8": res.net_pnl_e8, "net_pnl_str": format_e8(res.net_pnl_e8),
        "net_ret_e8": net_ret_e8, "net_ret_pct": round(net_ret_e8 / 1e6, 6),
        "n_trades": n_trades, "n_indep_4h": n_indep_4h, "n_indep_4h_gap": n_indep_4h_gap,
        "sum_wins_e8": sum_wins_e8, "sum_losses_e8": sum_losses_e8, "profit_factor": pf, "pf_ge_135": pf_ge_135,
        "win_rate_pct": win_rate_pct, "mdd_e8": res.mdd_e8, "mdd_pct": round(res.mdd_e8 / 1e6, 6),
        "net_pnl_ex_top3_e8": net_pnl_ex_top3_e8, "loso_min_net_pnl_e8": loso_min_net_pnl_e8,
        "loso_worst_symbol": loso_worst_symbol, "symbols_traded_count": symbols_traded_count,
        "t_nw": nw["t_nw"], "nw_lag": nw["lag"], "p_two_tailed": nw["p_two_tailed"],
        "squeeze_mdd_e8": res.squeeze_mdd_e8, "squeeze_mdd_pct": round(res.squeeze_mdd_e8 / 1e6, 6),
        "squeeze_max_instant_loss_e8": res.squeeze_max_instant_loss_e8, "squeeze_liquidations": res.squeeze_liquidations,
        "normal_liquidations": res.normal_liquidations, "signals_received": res.signals_received,
        "signals_filled": res.signals_filled, "signals_skipped_dust": res.signals_skipped_dust,
        "signals_skipped_risk": res.signals_skipped_risk, "max_abs_drift_e8": res.max_abs_drift_e8,
    }
    if split == "OOS":
        q3 = [tr for tr in trades if Q3_START_MS <= tr.entry_ts_ms < Q4_START_MS]
        q4 = [tr for tr in trades if Q4_START_MS <= tr.entry_ts_ms]
        metrics["oos_bull_q3"] = _subperiod_metrics(q3, res.initial_equity_e8, res.mdd_bull_q3_e8)
        metrics["oos_bear_q4"] = _subperiod_metrics(q4, res.initial_equity_e8, res.mdd_bear_q4_e8)
        metrics["btc_30d_regimes"] = _regime_breakdown(trades)
    return metrics


def select_train_candidate(train_metrics: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Select the single candidate strictly on Train H1 metrics."""
    if not train_metrics:
        raise ValueError("train_metrics cannot be empty")
    qual = [(cid, m) for cid, m in train_metrics.items() if m["net_pnl_e8"] > 0 and m["n_indep_4h"] >= 50]
    if qual:
        cid, m = max(qual, key=lambda it: (it[1]["t_nw"], it[1]["net_pnl_e8"], it[0]))
    else:
        cid, m = max(train_metrics.items(), key=lambda it: (it[1]["net_pnl_e8"], it[1]["t_nw"], it[0]))
    return {"selected_config_id": cid, "train_filter_met": bool(qual), "qualifying_count": len(qual), "train_metrics": m}


def _dist_float(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"p05": 0.0, "p50": 0.0, "p95": 0.0, "mean": 0.0, "max": 0.0}
    ordered, m = sorted(vals), len(vals)
    def _q(q: float) -> float:
        pos = q * (m - 1)
        lo = math.floor(pos)
        return ordered[lo] + (pos - lo) * (ordered[min(m - 1, lo + 1)] - ordered[lo])
    return {"p05": _q(0.05), "p50": _q(0.50), "p95": _q(0.95), "mean": sum(ordered) / m, "max": ordered[-1]}


def _dist_e8(vals: list[int]) -> dict[str, int]:
    if not vals:
        return {"p05": 0, "p50": 0, "p95": 0, "mean": 0, "max": 0}
    ordered, m = sorted(vals), len(vals)
    def _q(q_pct: int) -> int:
        lo, rem = divmod(q_pct * (m - 1), 100)
        return ordered[lo] if (rem == 0 or lo + 1 >= m) else ordered[lo] + div_round_half_even(rem * (ordered[lo + 1] - ordered[lo]), 100)
    return {"p05": _q(5), "p50": _q(50), "p95": _q(95), "mean": div_round_half_even(sum(ordered), m), "max": ordered[-1]}


def run_placebo_test(
    store: SimDataStore, btc_ctx: BtcContext, placebo_pool_oos: list[Any], cand_cfg: Any,
    n_sample_signals: int, obs_t_nw: float, obs_net_pnl_e8: int, mid_ms: int, window_end_ms: int,
    *, n_iter: int = 2000, seed: int = 20261221, traj_cache: Any = None, progress: Any = None,
) -> dict[str, Any]:
    """Run Monte Carlo placebo test with Phipson-Smyth finite-sample p-values."""
    sim_fn = _resolve_sim_fn()
    filtered = [c for c in placebo_pool_oos if (not cand_cfg.btc_filter or not c.btc_blocked)]
    pool_size, k, rng = len(filtered), min(len(filtered), max(0, int(n_sample_signals))), random.Random(seed)
    t_vals: list[float] = []
    pnl_vals: list[int] = []
    hits_t_nw, hits_pnl, max_drift = 0, 0, 0
    for i in range(n_iter):
        sampled = [filtered[j] for j in sorted(rng.sample(range(pool_size), k))]
        sim = sim_fn(store, btc_ctx, sampled, cand_cfg, mid_ms, window_end_ms, compute_mtm_and_g5=False, traj_cache=traj_cache)
        if sim.max_abs_drift_e8 != 0:
            raise AssertionError(f"Non-zero E8 drift in placebo iter {i}: {sim.max_abs_drift_e8}")
        max_drift = max(max_drift, sim.max_abs_drift_e8)
        rets = [tr.net_pnl_e8 / float(tr.equity_before_e8) for tr in sim.trades if tr.equity_before_e8 > 0]
        t_nw, pnl_e8 = newey_west_t_stat(rets)["t_nw"], sim.net_pnl_e8
        t_vals.append(t_nw); pnl_vals.append(pnl_e8)
        hits_t_nw += int(t_nw >= obs_t_nw); hits_pnl += int(pnl_e8 >= obs_net_pnl_e8)
        if progress is not None:
            progress.advance(1, detail=f"iter {i + 1}/{n_iter} hits={hits_t_nw}")
    return {
        "n_iter": n_iter, "seed": seed, "pool_size": pool_size, "sample_size": k,
        "obs_t_nw": float(obs_t_nw), "obs_net_pnl_e8": int(obs_net_pnl_e8),
        "hits_t_nw": hits_t_nw, "hits_net_pnl": hits_pnl,
        "p_placebo": (1 + hits_t_nw) / (n_iter + 1), "p_placebo_net_pnl": (1 + hits_pnl) / (n_iter + 1),
        "max_abs_drift_e8": max_drift, "t_nw_dist": _dist_float(t_vals), "net_pnl_e8_dist": _dist_e8(pnl_vals),
    }


def evaluate_gates_g1_g6(
    oos_base: dict[str, Any], oos_stress: dict[str, Any], p_holm_oos: float, placebo_res: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate mandatory OOS gates G1-G6 and produce GO or FALSADO_KILL verdict."""
    q3 = oos_base["oos_bull_q3"]
    gates = {
        "G1": {"pass": oos_base["n_indep_4h"] >= 100, "n_indep_4h": oos_base["n_indep_4h"], "min_required": 100},
        "G2": {"pass": oos_base["net_pnl_e8"] > 0 and bool(oos_base["pf_ge_135"]) and oos_stress["net_pnl_e8"] > 0, "net_pnl_e8": oos_base["net_pnl_e8"], "profit_factor": oos_base["profit_factor"], "pf_ge_135": bool(oos_base["pf_ge_135"]), "stress_net_pnl_e8": oos_stress["net_pnl_e8"]},
        "G3": {"pass": oos_base["net_pnl_ex_top3_e8"] > 0 and oos_base["loso_min_net_pnl_e8"] > 0, "net_pnl_ex_top3_e8": oos_base["net_pnl_ex_top3_e8"], "loso_min_net_pnl_e8": oos_base["loso_min_net_pnl_e8"], "loso_worst_symbol": oos_base["loso_worst_symbol"]},
        "G4": {"pass": oos_base["mdd_e8"] <= 12_000_000 and q3["mdd_e8"] <= 12_000_000 and q3["net_ret_e8"] >= -5_000_000, "mdd_e8": oos_base["mdd_e8"], "bull_q3_mdd_e8": q3["mdd_e8"], "bull_q3_net_ret_e8": q3["net_ret_e8"]},
        "G5": {"pass": oos_base["squeeze_liquidations"] == 0 and oos_base["squeeze_mdd_e8"] <= 12_000_000, "squeeze_liquidations": oos_base["squeeze_liquidations"], "squeeze_mdd_e8": oos_base["squeeze_mdd_e8"]},
        "G6": {"pass": oos_base["t_nw"] > 0.0 and float(p_holm_oos) < 0.01 and float(placebo_res["p_placebo"]) < 0.05, "t_nw": oos_base["t_nw"], "p_holm_oos": float(p_holm_oos), "p_placebo": float(placebo_res["p_placebo"])},
    }
    passed = sum(1 for g in gates.values() if g["pass"])
    return {"gates": gates, "gates_passed": passed, "gates_total": 6, "verdict": "GO" if passed == 6 else "FALSADO_KILL"}


def _run_self_test() -> int:
    """Verify count_indep_4h, NW HAC, Holm-Bonferroni, metrics, selection, placebo, and G1-G6."""
    assert count_indep_4h([]) == (0, 0) and count_indep_4h([1000]) == (1, 1)
    assert count_indep_4h([4 * MS_4H, 0, MS_4H // 2, MS_4H, 3 * MS_4H // 2, 2 * MS_4H]) == (4, 2)
    assert newey_west_t_stat([])["p_two_tailed"] == 1.0 and newey_west_t_stat([0.05])["mean"] == 0.05
    assert newey_west_t_stat([0.02, 0.02, 0.02])["t_nw"] == 0.0
    xs = [0.01, 0.03, 0.02, 0.04]
    nw4, e4 = newey_west_t_stat(xs), [x - 0.025 for x in xs]
    om4 = sum(v * v for v in e4) / 4.0 + sum(e4[t] * e4[t - 1] for t in range(1, 4)) / 4.0
    assert nw4["lag"] == 1 and abs(nw4["t_nw"] - 0.025 / math.sqrt(om4 / 4.0)) < 1e-12
    assert abs(nw4["p_two_tailed"] - math.erfc(abs(nw4["t_nw"]) / math.sqrt(2.0))) < 1e-12
    ac = [0.02 + (0.01 if (i // 4) % 2 == 0 else -0.008) for i in range(40)]
    nw_ac, mu_ac = newey_west_t_stat(ac), sum(ac) / len(ac)
    assert 0.0 < nw_ac["t_nw"] < mu_ac / math.sqrt(sum((v - mu_ac) ** 2 for v in ac) / (len(ac) ** 2))
    hb = holm_bonferroni({"C1": 0.0005, "C2": 0.0051, "C3": 0.005, "C4": 0.2}, k_total=12)
    assert abs(hb["C1"] - 0.006) < 1e-12 and abs(hb["C3"] - 0.055) < 1e-12 and abs(hb["C2"] - 0.055) < 1e-12 and hb["C4"] == 1.0
    tr_list = [SimpleNamespace(symbol="ASSET1USDT", entry_ts_ms=Q3_START_MS + i * MS_4H, exit_ts_ms=Q3_START_MS + (i + 1) * MS_4H, equity_before_e8=1000 * E8, net_pnl_e8=15 * E8 if i % 3 else -10 * E8, btc_regime_30d="BULL" if i < 6 else "BEAR") for i in range(12)] + [SimpleNamespace(symbol="ASSET2USDT", entry_ts_ms=Q4_START_MS + i * MS_4H, exit_ts_ms=Q4_START_MS + (i + 1) * MS_4H, equity_before_e8=1000 * E8, net_pnl_e8=12 * E8, btc_regime_30d="NEUTRAL") for i in range(6)]
    net_sum = sum(t.net_pnl_e8 for t in tr_list)
    sim_res = SimpleNamespace(
        initial_equity_e8=1000 * E8, final_equity_e8=1000 * E8 + net_sum, net_pnl_e8=net_sum, gross_pnl_e8=net_sum + 2 * E8,
        total_fees_e8=2 * E8, total_funding_e8=0, max_abs_drift_e8=0, trades=tr_list, mdd_e8=3_000_000,
        mdd_bull_q3_e8=2_000_000, mdd_bear_q4_e8=1_000_000, squeeze_mdd_e8=4_000_000, squeeze_max_instant_loss_e8=1_000_000,
        squeeze_liquidations=0, normal_liquidations=0, signals_received=20, signals_filled=18, signals_skipped_dust=1, signals_skipped_risk=1,
    )
    m_oos = compute_split_metrics(sim_res, "OOS")
    assert m_oos["n_trades"] == 18 and m_oos["pf_ge_135"] and m_oos["loso_min_net_pnl_e8"] > 0 and m_oos["net_pnl_ex_top3_e8"] > 0
    assert m_oos["oos_bull_q3"]["n_trades"] == 12 and m_oos["oos_bear_q4"]["n_trades"] == 6 and m_oos["btc_30d_regimes"]["BULL"]["n_trades"] == 6
    assert compute_split_metrics(SimpleNamespace(**{**sim_res.__dict__, "trades": [], "net_pnl_e8": 0, "final_equity_e8": 1000 * E8}), "Train")["n_indep_4h"] == 0
    sel1 = select_train_candidate({"A": {"t_nw": 2.0, "net_pnl_e8": 100, "n_indep_4h": 55}, "B": {"t_nw": 3.0, "net_pnl_e8": 50, "n_indep_4h": 40}})
    assert sel1["selected_config_id"] == "A" and sel1["train_filter_met"] and sel1["qualifying_count"] == 1
    sel2 = select_train_candidate({"A": {"t_nw": 2.0, "net_pnl_e8": -10, "n_indep_4h": 60}, "B": {"t_nw": 1.0, "net_pnl_e8": 5, "n_indep_4h": 10}})
    assert sel2["selected_config_id"] == "B" and not sel2["train_filter_met"]
    global _SIM_RUNNER
    adv_calls: list[int] = []
    prog, pool = SimpleNamespace(advance=lambda step=1, detail="": adv_calls.append(step)), [SimpleNamespace(btc_blocked=(i % 5 == 0), val=i) for i in range(15)]
    def _mock_sim(_st: Any, _bc: Any, sigs: list[Any], _cfg: Any, _s: int, _e: int, **_kw: Any) -> Any:
        trs = [SimpleNamespace(net_pnl_e8=(c.val - 6) * E8, equity_before_e8=100 * E8) for c in sigs]
        return SimpleNamespace(trades=trs, net_pnl_e8=sum(t.net_pnl_e8 for t in trs), max_abs_drift_e8=0)
    try:
        _SIM_RUNNER = _mock_sim
        pl = run_placebo_test(None, None, pool, SimpleNamespace(btc_filter=True), 6, 4.0, 50 * E8, Q3_START_MS, Q4_START_MS, n_iter=19, seed=7, progress=prog)  # type: ignore[arg-type]
        pl2 = run_placebo_test(None, None, pool, SimpleNamespace(btc_filter=True), 6, 4.0, 50 * E8, Q3_START_MS, Q4_START_MS, n_iter=19, seed=7)  # type: ignore[arg-type]
    finally:
        _SIM_RUNNER = None
    assert pl == pl2 and pl["pool_size"] == 12 and pl["sample_size"] == 6 and len(adv_calls) == 19
    assert abs(pl["p_placebo"] - (1 + pl["hits_t_nw"]) / 20.0) < 1e-12 and pl["max_abs_drift_e8"] == 0
    assert pl["t_nw_dist"]["p05"] <= pl["t_nw_dist"]["p50"] <= pl["t_nw_dist"]["p95"] <= pl["t_nw_dist"]["max"]
    assert pl["net_pnl_e8_dist"]["p05"] <= pl["net_pnl_e8_dist"]["p50"] <= pl["net_pnl_e8_dist"]["p95"] <= pl["net_pnl_e8_dist"]["max"]
    base_ok = {**m_oos, "n_indep_4h": 120, "t_nw": 3.5, "mdd_e8": 8_000_000, "oos_bull_q3": {"mdd_e8": 7_000_000, "net_ret_e8": 2_000_000}}
    stress_ok, pl_ok = {"net_pnl_e8": 10 * E8}, {"p_placebo": 0.01}
    g_go = evaluate_gates_g1_g6(base_ok, stress_ok, 0.005, pl_ok)
    assert g_go["verdict"] == "GO" and g_go["gates_passed"] == 6 and g_go["gates_total"] == 6
    for fail_args in [
        ({**base_ok, "n_indep_4h": 99}, stress_ok, 0.005, pl_ok), (base_ok, {"net_pnl_e8": 0}, 0.005, pl_ok),
        ({**base_ok, "loso_min_net_pnl_e8": 0}, stress_ok, 0.005, pl_ok), ({**base_ok, "oos_bull_q3": {"mdd_e8": 7_000_000, "net_ret_e8": -5_000_001}}, stress_ok, 0.005, pl_ok),
        ({**base_ok, "squeeze_liquidations": 1}, stress_ok, 0.005, pl_ok), ({**base_ok, "t_nw": -4.0}, stress_ok, 0.001, pl_ok),
        (base_ok, stress_ok, 0.01, pl_ok), (base_ok, stress_ok, 0.005, {"p_placebo": 0.05}),
    ]:
        g_fail = evaluate_gates_g1_g6(*fail_args)
        assert g_fail["verdict"] == "FALSADO_KILL" and g_fail["gates_passed"] == 5
    assert callable(write_text_lf)
    print(json.dumps({"self_test": "PASS", "module": "v6uv_stats", "verdict_go": g_go["verdict"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_stats self-test."""
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV statistical inference and G1-G6 gates")
    p.add_argument("--self-test", action="store_true", help="Run offline statistical self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
