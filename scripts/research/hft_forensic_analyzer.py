#!/usr/bin/env python3
"""Offline 360 forensic matrix analyzer and binary H1..H6 evaluator (VORTEX-6-HFT-UV)."""

from __future__ import annotations

import argparse, json, math, sys, tempfile
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from v6uv_common import E8, bps_e8, div_round_half_even, read_jsonl, write_json_canonical  # noqa: E402

_HOLD_BUCKETS: tuple[str, ...] = ("<5s", "5-18s", "18-60s", "60-300s", ">300s")
_PATHOLOGY_CODES: tuple[str, ...] = ("P1", "P2", "P3", "P4", "P5", "P6", "P7")
_GATE_IDS: tuple[str, ...] = ("H1", "H2", "H3", "H4", "H5", "H6")
_TRADE_TYPES: tuple[str, ...] = ("TRADE_CLOSED", "TRADE_CLOSE", "TRADE", "POSITION_CLOSED", "CIERRE_OPERACION_REAL")
_MDD_DAILY_MAX_E8, _MDD_TOTAL_MAX_E8, _SHOCK_GROSS_MAX_E8 = 5_000_000, 12_000_000, 6_390_000
_MS_PER_HOUR, _MS_PER_DAY = 3_600_000, 86_400_000


def _as_int(val: Any, name: str) -> int:
    if isinstance(val, (bool, float)):
        raise TypeError(f"{name} must be int (got {type(val).__name__})")
    return val if isinstance(val, int) else int(val)


def _avg_e8(vals: list[int]) -> int: return div_round_half_even(sum(vals), len(vals)) if vals else 0
def _pct(part: int, total: int) -> float: return (100.0 * part / total) if total > 0 else 0.0


def newey_west_t_stat(values: list[float]) -> tuple[float, float, int]:
    """Compute Newey-West HAC t-statistic, two-tailed normal p-value, and Bartlett lag."""
    t_len = len(values)
    if t_len < 2: return (0.0, 1.0, 0)
    lag = min(t_len - 1, max(0, math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0)))))
    mean = sum(values) / t_len
    d = [v - mean for v in values]
    gamma0 = sum(x * x for x in d) / t_len
    cov = sum((1.0 - l_i / (lag + 1.0)) * (sum(d[i] * d[i - l_i] for i in range(l_i, t_len)) / t_len) for l_i in range(1, lag + 1))
    s = gamma0 + 2.0 * cov
    if s <= 1e-18: s = gamma0
    if s <= 1e-18 or (se := math.sqrt(s / t_len)) <= 1e-18: return (0.0, 1.0, lag)
    t_nw = mean / se
    return (t_nw, min(1.0, math.erfc(abs(t_nw) / math.sqrt(2.0))), lag)


def holm_bonferroni(p_values: dict[str, float], alpha: float = 0.01, k_total: int = 8) -> dict[str, dict[str, Any]]:
    """Step-down Holm-Bonferroni multiple-hypothesis correction across k_total candidates."""
    k = max(k_total, len(p_values))
    ordered = sorted(((float(p), str(cid)) for cid, p in p_values.items()), key=lambda x: (x[0], x[1]))
    out: dict[str, dict[str, Any]] = {}; prev_adj, still_ok = 0.0, True
    for i, (p_raw, cid) in enumerate(ordered):
        thresh = alpha / (k - i)
        prev_adj = max(prev_adj, min(1.0, p_raw * (k - i)))
        passed = still_ok and (p_raw <= thresh)
        still_ok = passed
        out[cid] = {"p_raw": p_raw, "p_adj": prev_adj, "rank": i + 1, "threshold": thresh, "pass": passed}
    return out


def phipson_smyth_p(real_metric: float, placebo_metrics: list[float]) -> float:
    """Exact permutation p-value (1 + count(placebo >= real)) / (B + 1)."""
    return (1 + sum(1 for x in placebo_metrics if x >= real_metric)) / (len(placebo_metrics) + 1)


def _extract_trade_pnl(evt: dict[str, Any]) -> tuple[int, int, int, int, int, int, bool]:
    gross = _as_int(evt.get("gross_pnl_e8", 0), "gross_pnl_e8")
    fees = (_as_int(evt.get("entry_fee_e8", 0), "entry_fee_e8") + _as_int(evt.get("exit_fee_e8", 0), "exit_fee_e8")) if ("entry_fee_e8" in evt or "exit_fee_e8" in evt) else _as_int(evt.get("fees_e8", 0), "fees_e8")
    funding, net, lvr = _as_int(evt.get("funding_e8", 0), "funding_e8"), _as_int(evt.get("net_pnl_e8", 0), "net_pnl_e8"), _as_int(evt.get("lvr_settled_e8", 0), "lvr_settled_e8")
    alpha_ex = _as_int(evt["alpha_ex_lvr_e8"], "alpha_ex_lvr_e8") if "alpha_ex_lvr_e8" in evt else (net - lvr)
    return gross, fees, funding, net, lvr, alpha_ex, (gross - fees + funding == net) and (net - lvr == alpha_ex)


def _trade_ts_ms(evt: dict[str, Any], prefer_exit: bool = False) -> int | None:
    ms_k = ("exit_ms", "ts_ms", "ex_ms", "entry_ms", "open_ms") if prefer_exit else ("entry_ms", "open_ms", "ex_ms", "ts_ms", "exit_ms")
    ns_k = ("exit_ns", "ns", "entry_ns") if prefer_exit else ("entry_ns", "ns", "exit_ns")
    for k in ms_k:
        if evt.get(k) is not None: return _as_int(evt[k], k)
    for k in ns_k:
        if evt.get(k) is not None: return _as_int(evt[k], k) // 1_000_000
    return None


def _trade_hold_ms(evt: dict[str, Any]) -> int:
    for k in ("hold_ms", "hold_time_ms", "duration_ms"):
        if evt.get(k) is not None: return max(0, _as_int(evt[k], k))
    if evt.get("hold_sec") is not None: return max(0, _as_int(evt["hold_sec"], "hold_sec") * 1000)
    if evt.get("exit_ms") is not None and evt.get("entry_ms") is not None: return max(0, _as_int(evt["exit_ms"], "exit_ms") - _as_int(evt["entry_ms"], "entry_ms"))
    return max(0, (_as_int(evt["exit_ns"], "exit_ns") - _as_int(evt["entry_ns"], "entry_ns")) // 1_000_000) if (evt.get("exit_ns") is not None and evt.get("entry_ns") is not None) else 0


def _trade_net_bps_e8(evt: dict[str, Any], net_e8: int) -> int:
    for k in ("net_bps_e8", "net_pnl_bps_e8"):
        if evt.get(k) is not None: return _as_int(evt[k], k)
    for k in ("notional_e8", "entry_notional_e8"):
        if evt.get(k) is not None: n = _as_int(evt[k], k); return bps_e8(net_e8, n) if n > 0 else 0
    if evt.get("entry_px_e8") is not None and evt.get("qty_e8") is not None:
        n = div_round_half_even(_as_int(evt["entry_px_e8"], "entry_px_e8") * _as_int(evt["qty_e8"], "qty_e8"), E8); return bps_e8(net_e8, n) if n > 0 else 0
    return 0


def _is_maker_exit(evt: dict[str, Any]) -> bool:
    for k in ("exit_is_maker", "is_maker_exit", "maker_exit", "exit_maker"):
        if evt.get(k) is not None: return bool(evt[k])
    return str(evt.get("exit_liquidity") or evt.get("exit_order_type") or "").strip().upper() in ("MAKER", "POSTONLY", "POST_ONLY")


def _norm_pcode(raw: Any) -> str | None:
    s = str(raw).strip().upper()
    return s[:2] if len(s) >= 2 and s[:2] in _PATHOLOGY_CODES and (len(s) == 2 or s[2] in ("_", ":", "-")) else None


def _extract_pathologies(evt: dict[str, Any], etype_u: str) -> list[str]:
    found = [p for k in (("pathology_code", "code") if "PATHOLOGY" in etype_u else ("pathology_code",)) if evt.get(k) is not None and (p := _norm_pcode(evt[k]))]
    for key in ("patologias", "pathologies", "pathology_flags"):
        raw = evt.get(key)
        if isinstance(raw, list): found.extend(p for x in raw if (p := _norm_pcode(x)))
        elif isinstance(raw, dict): found.extend(p for k, v in raw.items() if v and (p := _norm_pcode(k)))
    return sorted(set(found))


def _event_drift_e8(evt: dict[str, Any], etype_u: str) -> int:
    drift = max((abs(_as_int(evt[dk], dk)) for dk in ("max_abs_drift_e8", "abs_drift_e8", "drift_e8") if evt.get(dk) is not None), default=0)
    if any(tag in etype_u for tag in ("PARITY", "EQUITY", "RECON")):
        if evt.get("delta_e8") is not None: drift = max(drift, abs(_as_int(evt["delta_e8"], "delta_e8")))
        if evt.get("ledger_equity_e8") is not None and evt.get("expected_equity_e8") is not None: drift = max(drift, abs(_as_int(evt["ledger_equity_e8"], "ledger_equity_e8") - _as_int(evt["expected_equity_e8"], "expected_equity_e8")))
    return drift


def analyze_vault(source: str | Path | list[dict[str, Any]]) -> dict[str, Any]:
    """Compute the 360-degree forensic matrix from a vault JSONL path or event list."""
    events = read_jsonl(source) if isinstance(source, (str, Path)) else list(source)
    event_counts: dict[str, int] = {}; max_abs_drift_e8 = gross_sum = fees_sum = funding_sum = net_sum = lvr_sum = alpha_sum = 0; all_id_ok = True
    hb_raw = {b: {"count": 0, "wins": 0, "net_e8": 0, "bps": []} for b in _HOLD_BUCKETS}; hour_raw: dict[str, dict[str, Any]] = {}
    mfe_vals: list[int] = []; eta_vals: list[int] = []; rho_vals: list[int] = []; p15_vals: list[int] = []; p60_vals: list[int] = []
    post_verdicts: dict[str, int] = {}; conc_counts: dict[int, int] = {}; shield_raw: dict[str, dict[str, int]] = {}
    ny_raw = {s: {"count": 0, "net_e8": 0, "bps": []} for s in ("NY", "NON_NY")}; path_counts = {p: 0 for p in _PATHOLOGY_CODES}
    by_sym: dict[str, dict[str, int]] = {}; intervals: list[tuple[int, int]] = []; n_trades = total_path_events = 0

    for evt in events:
        etype = str(evt.get("event_type") or "UNKNOWN"); etype_u = etype.upper()
        event_counts[etype] = event_counts.get(etype, 0) + 1
        max_abs_drift_e8 = max(max_abs_drift_e8, _event_drift_e8(evt, etype_u))
        for sk in ("slots", "open_slots", "concurrent_slots", "concurrency", "active_positions"):
            if evt.get(sk) is not None: sl = _as_int(evt[sk], sk); conc_counts[sl] = conc_counts.get(sl, 0) + 1; break
        if pcodes := _extract_pathologies(evt, etype_u):
            total_path_events += 1
            for pcode in pcodes: path_counts[pcode] += 1
        if evt.get("shield_code") or "SHIELD" in etype_u or "ESCUDO" in etype_u:
            st = shield_raw.setdefault(str(evt.get("shield_code") or "UNKNOWN_SHIELD"), {"episodes": 0, "true_shield": 0, "false_rejection": 0, "neutral_chop": 0, "saved": 0})
            st["episodes"] += 1; vu = str(evt.get("shield_verdict") or evt.get("verdict") or evt.get("outcome") or "").strip().upper()
            vkey = "true_shield" if ("TRUE_SHIELD" in vu or vu == "TS") else ("false_rejection" if ("FALSE_REJECTION" in vu or vu == "FR") else ("neutral_chop" if ("NEUTRAL_CHOP" in vu or vu == "NC") else None))
            if vkey: st[vkey] += 1
            sv_k = next((k for k in ("est_saved_usd_e8", "saved_usd_e8") if evt.get(k) is not None), None)
            st["saved"] += _as_int(evt[sv_k], sv_k) if sv_k else (-_as_int(evt["cf_pnl_e8"], "cf_pnl_e8") if evt.get("cf_pnl_e8") is not None else 0)
        if any(k in evt for k in ("post_15s_bps_e8", "post_60s_bps_e8", "post_close_verdict")) or ("POST" in etype_u and "verdict" in evt):
            if evt.get("post_15s_bps_e8") is not None: p15_vals.append(_as_int(evt["post_15s_bps_e8"], "post_15s_bps_e8"))
            if evt.get("post_60s_bps_e8") is not None: p60_vals.append(_as_int(evt["post_60s_bps_e8"], "post_60s_bps_e8"))
            if (pv := evt.get("post_close_verdict") or (evt.get("verdict") if "POST" in etype_u else None)) is not None: post_verdicts[str(pv)] = post_verdicts.get(str(pv), 0) + 1
        if not (etype_u in _TRADE_TYPES or ("gross_pnl_e8" in evt and "net_pnl_e8" in evt)): continue

        n_trades += 1; gross, fees, funding, net, lvr, alpha_ex, t_ok = _extract_trade_pnl(evt)
        gross_sum += gross; fees_sum += fees; funding_sum += funding; net_sum += net; lvr_sum += lvr; alpha_sum += alpha_ex; all_id_ok = all_id_ok and t_ok
        hold_ms, net_bps, win = _trade_hold_ms(evt), _trade_net_bps_e8(evt, net), (1 if net > 0 else 0)
        hb = hb_raw[next((k for lim, k in ((5_000, "<5s"), (18_000, "5-18s"), (60_000, "18-60s"), (300_001, "60-300s")) if hold_ms < lim), ">300s")]
        hb["count"] += 1; hb["wins"] += win; hb["net_e8"] += net; hb["bps"].append(net_bps)
        if evt.get("mfe_bps_e8") is not None:
            mfe_b = _as_int(evt["mfe_bps_e8"], "mfe_bps_e8"); mfe_vals.append(mfe_b)
            if evt.get("eta_mfe_e8") is not None: eta_vals.append(_as_int(evt["eta_mfe_e8"], "eta_mfe_e8"))
            elif mfe_b > 0: eta_vals.append(div_round_half_even(net_bps * E8, mfe_b))
        elif evt.get("eta_mfe_e8") is not None: eta_vals.append(_as_int(evt["eta_mfe_e8"], "eta_mfe_e8"))
        if evt.get("rho_tau_e8") is not None: rho_vals.append(_as_int(evt["rho_tau_e8"], "rho_tau_e8"))
        elif evt.get("t_mfe_ms") is not None and hold_ms > 0: rho_vals.append(div_round_half_even(_as_int(evt["t_mfe_ms"], "t_mfe_ms") * E8, hold_ms))
        ts_ms = _trade_ts_ms(evt)
        hr = _as_int(evt["utc_hour"], "utc_hour") % 24 if evt.get("utc_hour") is not None else ((ts_ms // _MS_PER_HOUR) % 24 if ts_ms is not None else 0)
        hs = hour_raw.setdefault(f"{hr:02d}", {"count": 0, "wins": 0, "net_e8": 0, "bps": []}); hs["count"] += 1; hs["wins"] += win; hs["net_e8"] += net; hs["bps"].append(net_bps)
        ny_flag = next((evt[k] for k in ("is_ny_session", "ny_session") if evt.get(k) is not None), None)
        sess = ("NY" if ny_flag else "NON_NY") if ny_flag is not None else (str(evt.get("session") or "").strip().upper() if str(evt.get("session") or "").strip().upper() in ("NY", "NON_NY") else ("NY" if 13 <= hr < 21 else "NON_NY"))
        ny_raw[sess]["count"] += 1; ny_raw[sess]["net_e8"] += net; ny_raw[sess]["bps"].append(net_bps)
        if evt.get("entry_ms") is not None and evt.get("exit_ms") is not None: intervals.append((_as_int(evt["entry_ms"], "entry_ms"), _as_int(evt["exit_ms"], "exit_ms")))
        sd = by_sym.setdefault(str(evt.get("symbol") or "UNKNOWN"), {"count": 0, "net_pnl_e8": 0, "wins": 0}); sd["count"] += 1; sd["net_pnl_e8"] += net; sd["wins"] += win

    if not conc_counts and intervals:
        for i, (e_ms, _) in enumerate(intervals): occ = sum(1 for j, (oe, ox) in enumerate(intervals) if oe <= e_ms < ox or j == i); conc_counts[occ] = conc_counts.get(occ, 0) + 1
    sorted_mfe = sorted(mfe_vals); n_mfe = len(sorted_mfe)
    mfe_deciles = [sorted_mfe[min(n_mfe - 1, div_round_half_even(p * (n_mfe - 1), 100))] for p in range(10, 100, 10)] if n_mfe > 0 else []
    loso_min = min(net_sum - info["net_pnl_e8"] for info in by_sym.values()) if len(by_sym) >= 2 else net_sum
    path_denom = n_trades if n_trades > 0 else total_path_events
    return {
        "total_events": len(events), "event_counts": dict(sorted(event_counts.items())),
        "parity_and_attribution": {"max_abs_drift_e8": max_abs_drift_e8, "gross_pnl_e8": gross_sum, "fees_e8": fees_sum, "funding_e8": funding_sum, "net_pnl_e8": net_sum, "lvr_settled_e8": lvr_sum, "alpha_ex_lvr_e8": alpha_sum, "identity_ok": (max_abs_drift_e8 == 0) and all_id_ok},
        "hold_buckets": {b: {"count": d["count"], "wins": d["wins"], "wr_pct": _pct(d["wins"], d["count"]), "avg_net_bps_e8": _avg_e8(d["bps"]), "total_net_e8": d["net_e8"]} for b, d in hb_raw.items()},
        "win_ceilings": {"mfe_deciles_bps_e8": mfe_deciles, "avg_eta_mfe_e8": _avg_e8(eta_vals), "avg_rho_tau_e8": _avg_e8(rho_vals), "post_close_verdicts": dict(sorted(post_verdicts.items())), "avg_post_15s_bps_e8": _avg_e8(p15_vals), "avg_post_60s_bps_e8": _avg_e8(p60_vals)},
        "cadence_and_concurrency": {"by_utc_hour": {h: {"count": d["count"], "wins": d["wins"], "net_pnl_e8": d["net_e8"], "avg_net_bps_e8": _avg_e8(d["bps"])} for h, d in sorted(hour_raw.items())}, "ny_vs_non_ny": {s: {"count": d["count"], "net_pnl_e8": d["net_e8"], "avg_net_bps_e8": _avg_e8(d["bps"])} for s, d in ny_raw.items()}, "concurrency_dist": {str(k): conc_counts[k] for k in sorted(conc_counts)}},
        "shield_precision": {sc: {**{k: st[k] for k in ("episodes", "true_shield", "false_rejection", "neutral_chop")}, "true_shield_pct": _pct(st["true_shield"], st["episodes"]), "false_rejection_pct": _pct(st["false_rejection"], st["episodes"]), "neutral_chop_pct": _pct(st["neutral_chop"], st["episodes"]), "est_saved_usd_e8": st["saved"]} for sc, st in sorted(shield_raw.items())},
        "pathologies_and_loso": {"pathology_rates": {p: {"count": path_counts[p], "pct": _pct(path_counts[p], path_denom)} for p in _PATHOLOGY_CODES}, "by_symbol": dict(sorted(by_sym.items())), "loso_min_net_e8": loso_min},
    }


def compute_profit_factor(nets_e8: list[int]) -> tuple[bool, float | None, int, int]:
    """Compute exact integer E8 PF >= 1.35 gate and exact numeric profit factor."""
    wins_e8, losses_e8 = sum(x for x in nets_e8 if x > 0), sum(-x for x in nets_e8 if x < 0)
    if losses_e8 == 0:
        return (wins_e8 > 0), (None if wins_e8 > 0 else 0.0), wins_e8, 0
    return (wins_e8 * 100 >= 135 * losses_e8), (wins_e8 / losses_e8), wins_e8, losses_e8


def evaluate_h1_h6(
    oos_trades: list[dict[str, Any]], all_k8_oos_p: dict[str, float], candidate_id: str,
    stress_net_e8: int, stress_mdd_e8: int, parity: dict[str, int], p_placebo_t_nw: float,
    p_placebo_net: float | None = None, min_oos_trades: int = 500,
) -> dict[str, Any]:
    """Evaluate mandatory Spec 08 binary H1..H6 gates returning GO or FALSADO_KILL."""
    p_pl_net = float(p_placebo_t_nw if p_placebo_net is None else p_placebo_net)
    n_trades = len(oos_trades); nets_e8 = [_as_int(t["net_pnl_e8"], "net_pnl_e8") for t in oos_trades]; net_pnl_e8 = sum(nets_e8)
    t_nw, p_nw, nw_lag = newey_west_t_stat([x / E8 for x in nets_e8])
    p_map = {str(k): float(v) for k, v in all_k8_oos_p.items()}; p_map.setdefault(candidate_id, p_nw)
    holm = holm_bonferroni(p_map, alpha=0.01, k_total=8); p_holm_k8 = float(holm[candidate_id]["p_adj"])
    pf_ge_135, pf_num, sum_wins_e8, sum_losses_e8 = compute_profit_factor(nets_e8)
    top3_cut = max(1, math.ceil(0.03 * n_trades)) if n_trades > 0 else 0
    top3_ex_net_e8 = sum(sorted(nets_e8)[:-top3_cut]) if n_trades > top3_cut else 0
    by_sym: dict[str, int] = {}; alpha_ex_lvr_sum = zlv_trades = norm_liq_cnt = shock_gross = 0
    raw_eq = next((parity[k] for k in ("initial_equity_e8", "capital_e8", "equity_base_e8") if parity.get(k) is not None), None)
    if raw_eq is None and oos_trades: raw_eq = next((oos_trades[0][k] for k in ("initial_equity_e8", "capital_e8") if oos_trades[0].get(k) is not None), None)
    eq = peak = day_peak = (base_eq := _as_int(raw_eq if raw_eq is not None else 10_000 * E8, "base_eq"))
    cur_day: int | None = None; dd_list: list[int] = []; day_dd_list: list[int] = []
    for _, t in sorted(enumerate(oos_trades), key=lambda it: (ts if (ts := _trade_ts_ms(it[1], prefer_exit=True)) is not None else it[0], it[0])):
        _, _, _, net, _, a_ex, t_ok = _extract_trade_pnl(t); reason_u = str(t.get("exit_reason") or "").strip().upper()
        sym = str(t.get("symbol") or "UNKNOWN"); by_sym[sym] = by_sym.get(sym, 0) + net; alpha_ex_lvr_sum += a_ex
        passive = _is_maker_exit(t) and not (reason_u.startswith("SL") or reason_u in ("LIQ_1_5X", "END_OF_TAPE_MTM"))
        if (("gross_pnl_e8" in t or "alpha_ex_lvr_e8" in t) and not t_ok) or bool(t.get("zero_loss_violation")) or (passive and t.get("zero_loss_respected") is False): zlv_trades += 1
        if reason_u == "LIQ_1_5X" or bool(t.get("is_liquidation")) or bool(t.get("liquidated")): norm_liq_cnt += 1
        ts_ms = _trade_ts_ms(t, prefer_exit=True); day = ts_ms // _MS_PER_DAY if ts_ms is not None else 0
        if cur_day is None or day != cur_day: cur_day, day_peak = day, eq
        eq = _as_int(t["equity_after_e8"], "equity_after_e8") if t.get("equity_after_e8") is not None else (eq + net); peak, day_peak = max(peak, eq), max(day_peak, eq)
        dd_list.append(div_round_half_even((peak - eq) * E8, peak) if peak > 0 and eq < peak else (E8 if eq < peak else 0))
        day_dd_list.append(div_round_half_even((day_peak - eq) * E8, day_peak) if day_peak > 0 and eq < day_peak else (E8 if eq < day_peak else 0))
        if "gross_pnl_e8" in t: shock_gross = max(shock_gross, div_round_half_even(max(0, -_as_int(t["gross_pnl_e8"], "gross_pnl_e8")) * E8, base_eq))
    loso_min = min(net_pnl_e8 - v for v in by_sym.values()) if len(by_sym) >= 2 else net_pnl_e8
    non_sl = [t for t in oos_trades if not ((r := str(t.get("exit_reason") or "").strip().upper()).startswith("SL") or r == "LIQ_1_5X")]
    maker_non_sl = sum(1 for t in non_sl if _is_maker_exit(t)); maker_ratio = maker_non_sl / max(1, len(non_sl))
    mdd_daily_e8 = _as_int(parity["mdd_daily_e8"], "mdd_daily_e8") if "mdd_daily_e8" in parity else max(day_dd_list, default=0)
    mdd_total_e8 = _as_int(parity["mdd_total_e8"], "mdd_total_e8") if "mdd_total_e8" in parity else max(dd_list, default=0)
    sq_mdd_dir_e8 = _as_int(parity["sq_mdd_dir_e8"], "sq_mdd_dir_e8") if "sq_mdd_dir_e8" in parity else mdd_total_e8
    sq_mdd_gross_e8 = _as_int(parity["sq_mdd_gross_e8"], "sq_mdd_gross_e8") if "sq_mdd_gross_e8" in parity else max(mdd_total_e8, shock_gross)
    normal_liqs = _as_int(parity["normal_liqs"], "normal_liqs") if "normal_liqs" in parity else norm_liq_cnt
    shock_liqs = _as_int(parity["shock_liqs"], "shock_liqs") if "shock_liqs" in parity else _as_int(parity.get("shock_liquidations", 0), "shock_liquidations")
    delta_e8, max_abs_drift_e8 = _as_int(parity.get("delta_e8", 0), "delta_e8"), _as_int(parity.get("max_abs_drift_e8", 0), "max_abs_drift_e8")
    zero_loss_violations = _as_int(parity.get("zero_loss_violations", 0), "zero_loss_violations") + zlv_trades
    h1_pass = n_trades >= min_oos_trades
    h2_pass = net_pnl_e8 > 0 and pf_ge_135 and stress_net_e8 > 0
    h3_pass = len(non_sl) > 0 and maker_ratio >= 0.80 and alpha_ex_lvr_sum > 0
    h4_pass = n_trades > 0 and top3_ex_net_e8 > 0 and loso_min > 0
    h5_pass = normal_liqs == 0 and shock_liqs == 0 and mdd_daily_e8 <= _MDD_DAILY_MAX_E8 and mdd_total_e8 <= _MDD_TOTAL_MAX_E8 and sq_mdd_dir_e8 <= _MDD_TOTAL_MAX_E8 and sq_mdd_gross_e8 <= _MDD_TOTAL_MAX_E8 and delta_e8 == 0 and max_abs_drift_e8 == 0 and zero_loss_violations == 0
    h6_pass = t_nw > 0.0 and p_holm_k8 < 0.01 and float(p_placebo_t_nw) < 0.05 and p_pl_net < 0.05
    gates = {
        "H1": {"pass": h1_pass, "n_trades_oos": n_trades, "min_oos_trades": min_oos_trades},
        "H2": {"pass": h2_pass, "net_pnl_oos_e8": net_pnl_e8, "profit_factor": pf_num, "profit_factor_ge_135": pf_ge_135, "sum_wins_e8": sum_wins_e8, "sum_losses_e8": sum_losses_e8, "stress_net_pnl_e8": stress_net_e8},
        "H3": {"pass": h3_pass, "non_sl_count": len(non_sl), "maker_non_sl_count": maker_non_sl, "maker_exit_ratio_non_sl": maker_ratio, "alpha_ex_lvr_e8": alpha_ex_lvr_sum},
        "H4": {"pass": h4_pass, "top3_cut": top3_cut, "net_pnl_ex_top3_e8": top3_ex_net_e8, "loso_min_net_e8": loso_min, "symbol_count": len(by_sym)},
        "H5": {"pass": h5_pass, "normal_liqs": normal_liqs, "shock_liqs": shock_liqs, "mdd_daily_e8": mdd_daily_e8, "mdd_total_e8": mdd_total_e8, "stress_mdd_e8": stress_mdd_e8, "sq_mdd_dir_e8": sq_mdd_dir_e8, "sq_mdd_gross_e8": sq_mdd_gross_e8, "delta_e8": delta_e8, "max_abs_drift_e8": max_abs_drift_e8, "zero_loss_violations": zero_loss_violations},
        "H6": {"pass": h6_pass, "t_nw": t_nw, "p_nw": p_nw, "nw_lag": nw_lag, "p_holm_k8": p_holm_k8, "holm": holm[candidate_id], "p_placebo_t_nw": float(p_placebo_t_nw), "p_placebo_net": p_pl_net},
    }
    return {"verdict": "GO" if all(gates[h]["pass"] for h in _GATE_IDS) else "FALSADO_KILL", "candidate_id": candidate_id, "gates_passed": sum(1 for h in _GATE_IDS if gates[h]["pass"]), "n_trades": n_trades, "net_pnl_e8": net_pnl_e8, "profit_factor": pf_num, "gates": gates, "holm_bonferroni": holm}


def _run_self_test() -> int:
    assert newey_west_t_stat([]) == (0.0, 1.0, 0) and newey_west_t_stat([5.0]) == (0.0, 1.0, 0) and newey_west_t_stat([2.0, 2.0, 2.0, 2.0]) == (0.0, 1.0, 1)
    t_alt, p_alt, lag_alt = newey_west_t_stat([1.0, 3.0] * 4)
    assert lag_alt == 2 and abs(t_alt - math.sqrt(96.0)) < 1e-11 and p_alt < 1e-12 and abs(newey_west_t_stat([1.0, 1.0, 1.0, 1.0, 3.0, 3.0, 3.0, 3.0])[0] - 4.0) < 1e-11
    hb = holm_bonferroni({"C1": 0.001, "C2": 0.0014, "C3": 0.002, "C4": 0.0017}, alpha=0.01, k_total=8)
    assert hb["C1"]["pass"] and hb["C2"]["pass"] and not hb["C4"]["pass"] and not hb["C3"]["pass"]
    hb_stop = holm_bonferroni({"A": 0.0013, "B": 0.0014}, alpha=0.01, k_total=8)
    assert not hb_stop["A"]["pass"] and not hb_stop["B"]["pass"] and abs(phipson_smyth_p(10.0, [1.0, 5.0, 10.0, 12.0, 3.0]) - 0.5) < 1e-12 and phipson_smyth_p(1.0, []) == 1.0
    t0, holds = 1_766_361_600_000, (3_000, 10_000, 30_000, 120_000, 360_000)
    evts: list[dict[str, Any]] = [
        {"event_type": "SESION_BOOT", "ts_ms": t0, "initial_equity_e8": 2_000 * E8},
        {"event_type": "COSECHA_PARCIAL_TRAMO", "symbol": "UV1USDT", "mfe_bps_e8": 200 * E8, "tp_bps_e8": 300 * E8, "kappa_e8": 50_000_000},
        *[{"event_type": "CIERRE_OPERACION_REAL", "trade_id": f"T{i}", "symbol": "UV1USDT" if i % 2 == 0 else "UV2USDT",
           "entry_ms": t0 + (14 if i < 3 else 2) * _MS_PER_HOUR + i * 1_000, "exit_ms": t0 + (14 if i < 3 else 2) * _MS_PER_HOUR + i * 1_000 + holds[i % 5],
           "hold_ms": holds[i % 5], "notional_e8": 1_000 * E8, "gross_pnl_e8": ((20 if i != 1 else -5) + 1) * E8, "entry_fee_e8": E8, "exit_fee_e8": E8, "funding_e8": E8,
           "net_pnl_e8": (20 if i != 1 else -5) * E8, "lvr_settled_e8": 3 * E8, "alpha_ex_lvr_e8": ((20 if i != 1 else -5) - 3) * E8, "mfe_bps_e8": (100 + i * 20) * E8,
           "eta_mfe_e8": 60_000_000, "rho_tau_e8": 50_000_000, "exit_reason": "TP_MAKER" if i != 1 else "SL_HARD", "is_maker_exit": i != 1,
           "concurrent_slots": (i % 2) + 1, "patologias": [f"{_PATHOLOGY_CODES[i]}_TAG", *(["P7_ADVERSE_FUNDING"] if i == 5 else [])]} for i in range(6)],
        {"event_type": "AUDITORIA_POST_CIERRE_60S", "trade_id": "T0", "post_15s_bps_e8": 5_000_000, "post_60s_bps_e8": -10_000_000, "verdict": "SAVED_BY_EXIT"},
        {"event_type": "AUDITORIA_POST_CIERRE_60S", "trade_id": "T2", "post_15s_bps_e8": 15_000_000, "post_60s_bps_e8": 30_000_000, "verdict": "OPTIMAL_CREST"},
        *[{"event_type": "AUDITORIA_ESCUDO_15S", "shield_code": "SHIELD_TOXIC", "verdict": v, "est_saved_usd_e8": s} for v, s in (("CAPITAL_SAVED_TRUE_SHIELD", 8 * E8), ("TRUE_SHIELD", 4 * E8), ("FALSE_REJECTION_OPPORTUNITY_LOST", -2 * E8), ("NEUTRAL_CHOP_FILTERED", 0))],
        {"event_type": "PARITY_SYNC_E8", "delta_e8": 0}, {"event_type": "RESUMEN_DIAGNOSTICO_SESION", "max_abs_drift_e8": 0, "net_pnl_e8": 95 * E8},
    ]
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, "vault.jsonl"); vp.write_text("\n".join(json.dumps(r, sort_keys=True) for r in evts) + "\n", encoding="utf-8"); rep = analyze_vault(vp)
    assert len(rep["event_counts"]) == 7 and rep["parity_and_attribution"]["identity_ok"] and all(rep["hold_buckets"][k]["count"] >= 1 for k in _HOLD_BUCKETS)
    assert rep["win_ceilings"]["mfe_deciles_bps_e8"] == sorted(rep["win_ceilings"]["mfe_deciles_bps_e8"]) and rep["cadence_and_concurrency"]["ny_vs_non_ny"]["NY"]["count"] == 3
    assert rep["cadence_and_concurrency"]["concurrency_dist"] == {"1": 3, "2": 3} and rep["shield_precision"]["SHIELD_TOXIC"]["true_shield_pct"] == 50.0
    assert rep["shield_precision"]["SHIELD_TOXIC"]["est_saved_usd_e8"] == 10 * E8 and all(rep["pathologies_and_loso"]["pathology_rates"][p]["count"] == 1 for p in _PATHOLOGY_CODES)
    assert rep["pathologies_and_loso"]["loso_min_net_e8"] == 35 * E8 and not analyze_vault(evts + [{"event_type": "PARITY_SYNC_E8", "delta_e8": 5}])["parity_and_attribution"]["identity_ok"]
    oos = [{"symbol": "UV1USDT" if i % 2 == 0 else "UV2USDT", "entry_ms": t0 + (i // 10) * _MS_PER_DAY + i * 10_000, "exit_ms": t0 + (i // 10) * _MS_PER_DAY + i * 10_000 + 8_000, "gross_pnl_e8": (20 if i % 5 != 1 else -5) * E8, "entry_fee_e8": E8, "exit_fee_e8": E8, "funding_e8": 0, "net_pnl_e8": (18 if i % 5 != 1 else -7) * E8, "lvr_settled_e8": 2 * E8, "alpha_ex_lvr_e8": (16 if i % 5 != 1 else -9) * E8, "exit_reason": "TP_MAKER" if i % 10 != 0 else "SL_SOFT", "exit_is_maker": True} for i in range(500)]
    _, p_oos, _ = newey_west_t_stat([t["net_pnl_e8"] / E8 for t in oos]); p_all = {"CAND_0": p_oos, **{f"CAND_{j}": 0.2 + 0.05 * j for j in range(1, 8)}}
    ok_p = {"delta_e8": 0, "max_abs_drift_e8": 0, "zero_loss_violations": 0, "sq_mdd_dir_e8": 2_000_000, "sq_mdd_gross_e8": 2_000_000, "normal_liqs": 0, "shock_liqs": 0}
    go_res = evaluate_h1_h6(oos, p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.02)
    assert go_res["verdict"] == "GO" and go_res["gates_passed"] == 6 and compute_profit_factor([134, -100])[0] is False and compute_profit_factor([135, -100])[0] is True
    pf_bad = [dict(t, gross_pnl_e8=(136 * E8 if i < 250 else -98 * E8), net_pnl_e8=(134 * E8 if i < 250 else -100 * E8), alpha_ex_lvr_e8=(132 * E8 if i < 250 else -102 * E8)) for i, t in enumerate(oos)]
    kills = {"H1": evaluate_h1_h6(oos[:499], p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.01), "H2": evaluate_h1_h6(pf_bad, p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.01), "H3": evaluate_h1_h6([dict(t, alpha_ex_lvr_e8=-E8) for t in oos], p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.01), "H4": evaluate_h1_h6([dict(t, net_pnl_e8=(5_000 * E8 if i == 0 else -E8)) for i, t in enumerate(oos)], p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.01), "H5": evaluate_h1_h6(oos, p_all, "CAND_0", 1_000 * E8, 2_000_000, {**ok_p, "sq_mdd_gross_e8": 12_000_001}, 0.01, 0.01), "H6": evaluate_h1_h6(oos, p_all, "CAND_0", 1_000 * E8, 2_000_000, ok_p, 0.01, 0.06)}
    assert all(k["verdict"] == "FALSADO_KILL" and not k["gates"][g]["pass"] for g, k in kills.items())
    print(json.dumps({"self_test": "PASS", "go_verdict": go_res["verdict"], "kill_verdict": kills["H5"]["verdict"], "schemas": 7}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="VORTEX-6-HFT-UV forensic 360 analyzer and H1..H6 evaluator")
    p.add_argument("--vault", help="Path to forensic JSONL vault"); p.add_argument("--out", help="Optional output JSON path")
    p.add_argument("--self-test", action="store_true", help="Run forensic analyzer and H1..H6 self-tests")
    args = p.parse_args(argv)
    if args.self_test: return _run_self_test()
    if args.vault:
        rep = analyze_vault(args.vault)
        if args.out: write_json_canonical(args.out, rep)
        print(json.dumps(rep["parity_and_attribution"], sort_keys=True)); return 0
    return p.print_help() or 0
if __name__ == "__main__": sys.exit(main())
