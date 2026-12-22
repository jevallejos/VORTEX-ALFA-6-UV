#!/usr/bin/env python3
"""Deterministic E8 forensic event vault with causal counterfactual oracles for VORTEX-6-HFT-UV."""

from __future__ import annotations

import argparse, ast, json, re, sys, tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from v6uv_common import E8, bps_e8, div_round_half_even, sha256_file, write_jsonl_canonical  # noqa: E402

try:  # pragma: no cover - binds to live sibling module when present
    from hft_alpha_shields import ShieldVeto  # type: ignore[import-not-found]
except ImportError:
    @dataclass(slots=True)
    class ShieldVeto:  # type: ignore[no-redef]
        symbol: str; ts_ms: int; shield_code: str; side: int; ref_micro_e8: int
        z_e8: int = 0; r_hurst_e8: int = 0; jump_ratio_e8: int = 0

try:  # pragma: no cover - binds to live sibling module when present
    from hft_exit_portfolio import ClosedTrade  # type: ignore[import-not-found]
except ImportError:
    @dataclass(slots=True)
    class ClosedTrade:  # type: ignore[no-redef]
        symbol: str; side: int; qty_e8: int; entry_px_e8: int; exit_px_e8: int; entry_ms: int; exit_ms: int
        hold_ms: int; exit_reason: str; notional_e8: int; gross_pnl_e8: int; funding_e8: int; entry_fee_e8: int
        exit_fee_e8: int; net_pnl_e8: int; net_pnl_bps_e8: int; tp_bps_e8: int; sl_bps_e8: int
        zero_loss_px_e8: int; entry_ofi_e8: int; exit_ofi_e8: int; entry_r_hurst_e8: int; exit_r_hurst_e8: int
        curva_cinematica_15: dict[str, int | None] = field(default_factory=dict); mfe_bps_e8: int = 0
        mae_bps_e8: int = 0; t_mfe_ms: int = 0; t_mae_ms: int = 0; rho_tau_e8: int = 0; eta_mfe_e8: int = 0
        hitos_custodia: list[dict[str, Any]] = field(default_factory=list); markout_1s_bps_e8: int | None = None
        markout_5s_bps_e8: int | None = None; markout_15s_bps_e8: int | None = None; lvr_cont_e8: int = 0
        lvr_settled_e8: int = 0; alpha_ex_lvr_e8: int = 0; zero_loss_respected: bool = True
        patologias: list[str] = field(default_factory=list); ny_session: bool = False; exit_geom: str = "COMPACT"
        exit_regime_switches_count: int = 0; exit_repegs_count: int = 0

EVENT_TYPES: tuple[str, ...] = (
    "SESION_BOOT", "PARITY_SYNC_E8", "AUDITORIA_ESCUDO_15S", "COSECHA_PARCIAL_TRAMO",
    "CIERRE_OPERACION_REAL", "AUDITORIA_POST_CIERRE_60S", "RESUMEN_DIAGNOSTICO_SESION",
)
SHIELD_HORIZONS_MS: tuple[int, ...] = (5_000, 15_000, 60_000)
POST_CLOSE_HORIZONS_MS: tuple[int, ...] = (5_000, 15_000, 30_000, 60_000)
_SHIELD_DEDUP_MS, _SHIELD_TRUE_E8, _SHIELD_FALSE_E8 = 15_000, -200_000_000, 400_000_000
_POST_SAVED_15_E8, _POST_SAVED_60_E8 = -150_000_000, -250_000_000
_POST_LEFT_15_E8, _POST_LEFT_60_E8 = 300_000_000, 500_000_000
_PARITY_FIELDS: tuple[str, ...] = (
    "equity_contable_e8", "equity_mtm_e8", "delta_e8", "mdd_total_e8", "mdd_daily_e8",
    "shock_dir_pct_e8", "shock_gross_pct_e8", "sq_mdd_dir_e8", "sq_mdd_gross_e8", "shock_liquidations",
)
_TRADE_COPY_FIELDS: tuple[str, ...] = (
    "symbol", "side", "entry_ms", "exit_ms", "hold_ms", "exit_reason", "qty_e8", "entry_px_e8",
    "exit_px_e8", "notional_e8", "gross_pnl_e8", "entry_fee_e8", "exit_fee_e8", "funding_e8",
    "net_pnl_e8", "markout_1s_bps_e8", "markout_5s_bps_e8", "markout_15s_bps_e8", "lvr_cont_e8",
    "lvr_settled_e8", "alpha_ex_lvr_e8", "tp_bps_e8", "sl_bps_e8", "zero_loss_px_e8",
    "zero_loss_respected", "curva_cinematica_15", "mfe_bps_e8", "mae_bps_e8", "t_mfe_ms",
    "t_mae_ms", "rho_tau_e8", "eta_mfe_e8", "hitos_custodia", "exit_ofi_e8", "exit_r_hurst_e8", "patologias",
)


def _get_field(obj: Any, name: str) -> Any:
    return obj[name] if isinstance(obj, dict) else getattr(obj, name)


def _opt_field(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _signed_move_bps_e8(side: int, future_px_e8: int, base_px_e8: int) -> int:
    return side * bps_e8(future_px_e8 - base_px_e8, base_px_e8) if base_px_e8 > 0 else 0


class ForensicVault:
    """Deterministic E8 forensic ledger with causal counterfactual and post-close audits."""

    def __init__(
        self, session_id: str, split: str, config_id: str, params: dict[str, Any],
        initial_equity_e8: int, anchor_symbol: str, symbols: list[str],
        first_ex_ms: int, mid_ex_ms: int, last_ex_ms: int,
    ) -> None:
        self.session_id, self.split, self.config_id = str(session_id), str(split), str(config_id)
        self.initial_equity_e8, self.final_equity_e8 = int(initial_equity_e8), int(initial_equity_e8)
        self.events: list[dict[str, Any]] = []
        self._event_counts: dict[str, int] = {et: 0 for et in EVENT_TYPES}
        self._pending_shields: dict[str, list[dict[str, Any]]] = {}
        self._pending_post_close: dict[str, list[dict[str, Any]]] = {}
        self._seen_shield_keys: set[tuple[str, str, int]] = set()
        self._seq = self.trades_closed = self.shield_episodes = self.post_close_audits = 0
        self.partial_harvests = self.parity_syncs = self.max_abs_drift_e8 = 0
        self.net_pnl_e8 = self.lvr_settled_e8 = self.alpha_ex_lvr_e8 = 0
        self._emit({
            "event_type": "SESION_BOOT", "ts_ms": int(first_ex_ms), "session_id": self.session_id,
            "split": self.split, "config_id": self.config_id, "params": dict(params),
            "initial_equity_e8": self.initial_equity_e8, "anchor_symbol": str(anchor_symbol),
            "symbols": list(symbols), "first_ex_ms": int(first_ex_ms),
            "mid_ex_ms": int(mid_ex_ms), "last_ex_ms": int(last_ex_ms),
        })

    def _emit(self, evt: dict[str, Any]) -> None:
        self._event_counts[evt["event_type"]] += 1
        self.events.append(evt)

    def record_parity_sync(self, ts_ms: int, hour_idx: int, parity: dict[str, int]) -> None:
        evt: dict[str, Any] = {"event_type": "PARITY_SYNC_E8", "ts_ms": int(ts_ms), "hour_idx": int(hour_idx)}
        for k in _PARITY_FIELDS:
            evt[k] = int(parity.get(k, 0))
        self.max_abs_drift_e8 = max(self.max_abs_drift_e8, abs(evt["delta_e8"]))
        self.final_equity_e8 = evt["equity_contable_e8"]
        self.parity_syncs += 1
        self._emit(evt)

    def register_shield(self, veto: ShieldVeto, clip_usd_e8: int = 200 * E8) -> bool:
        sym, code, ts_ms = str(_get_field(veto, "symbol")), str(_get_field(veto, "shield_code")), int(_get_field(veto, "ts_ms"))
        key = (sym, code, ts_ms // _SHIELD_DEDUP_MS)
        if key in self._seen_shield_keys:
            return False
        self._seen_shield_keys.add(key)
        side, z_e8 = int(_get_field(veto, "side")), int(_get_field(veto, "z_e8"))
        self._seq += 1
        self._pending_shields.setdefault(sym, []).append({
            "seq": self._seq, "symbol": sym, "shield_code": code, "veto_ts_ms": ts_ms, "side": side,
            "eff_side": side if side != 0 else (1 if z_e8 >= 0 else -1),
            "ref_micro_e8": int(_get_field(veto, "ref_micro_e8")), "z_e8": z_e8,
            "r_hurst_e8": int(_get_field(veto, "r_hurst_e8")), "jump_ratio_e8": int(_get_field(veto, "jump_ratio_e8")),
            "clip_usd_e8": int(clip_usd_e8), "moves": {h: None for h in SHIELD_HORIZONS_MS},
        })
        return True

    def record_partial_harvest(self, harvest: dict[str, Any]) -> None:
        evt: dict[str, Any] = dict(harvest)
        for req in ("symbol", "mfe_bps_e8", "tp_bps_e8", "kappa_e8"):
            if req not in evt:
                raise KeyError(f"Missing harvest field: {req}")
        evt["event_type"] = "COSECHA_PARCIAL_TRAMO"
        evt["ts_ms"] = int(evt.get("ts_ms", evt.get("ex_ms", 0)))
        evt.setdefault("trade_id", ""); evt.setdefault("side", 0)
        evt.setdefault("stage", "HARVEST_RATCHET"); evt.setdefault("ratchet_px_e8", 0)
        evt.setdefault("unrealized_net_e8", 0)
        self.partial_harvests += 1
        self._emit(evt)

    def record_trade_close(
        self, trade: ClosedTrade, *, concurrent_slots: int = 1,
        entry_meta: dict[str, Any] | None = None, trade_id: str | None = None,
    ) -> None:
        evt: dict[str, Any] = {"event_type": "CIERRE_OPERACION_REAL"}
        for k in _TRADE_COPY_FIELDS:
            evt[k] = _get_field(trade, k)
        sym, entry_ms, exit_ms = str(evt["symbol"]), int(evt["entry_ms"]), int(evt["exit_ms"])
        exit_reason = str(evt["exit_reason"])
        raw_hr = _opt_field(trade, "utc_hour", None)
        utc_hour = int(raw_hr) if raw_hr is not None else ((entry_ms // 3_600_000) % 24)
        raw_ny = _opt_field(trade, "is_ny_session", _opt_field(trade, "ny_session", None))
        raw_mk_ex = _opt_field(trade, "is_maker_exit", None)
        raw_bps = _opt_field(trade, "net_bps_e8", _opt_field(trade, "net_pnl_bps_e8", None))
        raw_meta = _opt_field(trade, "entry_meta", None)
        sw, rp = int(_opt_field(trade, "exit_regime_switches_count", 0)), int(_opt_field(trade, "exit_repegs_count", 0))
        pats = list(evt["patologias"])
        if (sw >= 2 or rp >= 2) and "P1_CHATTERING" not in pats: pats.append("P1_CHATTERING")
        evt.update({
            "ts_ms": exit_ms, "exit_regime_switches_count": sw, "exit_repegs_count": rp, "patologias": pats,
            "trade_id": str(_opt_field(trade, "trade_id", None) or trade_id or f"{sym}_{entry_ms}_{self.trades_closed + 1}"),
            "utc_hour": utc_hour, "is_ny_session": bool(raw_ny) if raw_ny is not None else (13 <= utc_hour < 21),
            "concurrent_slots": int(_opt_field(trade, "concurrent_slots", concurrent_slots)),
            "is_maker_entry": bool(_opt_field(trade, "is_maker_entry", True)),
            "is_maker_exit": bool(raw_mk_ex) if raw_mk_ex is not None else (exit_reason not in ("SL_MARKPRICE", "LIQ_1_5X", "END_OF_TAPE_MTM")),
            "net_bps_e8": int(raw_bps) if raw_bps is not None else (bps_e8(int(evt["net_pnl_e8"]), int(evt["notional_e8"])) if int(evt["notional_e8"]) > 0 else 0),
            "entry_meta": dict(raw_meta) if raw_meta is not None else dict(entry_meta if entry_meta is not None else {"entry_ofi_e8": _opt_field(trade, "entry_ofi_e8", 0), "entry_r_hurst_e8": _opt_field(trade, "entry_r_hurst_e8", 0), "exit_geom": _opt_field(trade, "exit_geom", "")}),
        })
        self.trades_closed += 1
        self.net_pnl_e8 += int(evt["net_pnl_e8"])
        self.lvr_settled_e8 += int(evt["lvr_settled_e8"])
        self.alpha_ex_lvr_e8 += int(evt["alpha_ex_lvr_e8"])
        self._emit(evt)
        self._seq += 1
        self._pending_post_close.setdefault(sym, []).append({
            "seq": self._seq, "trade_id": evt["trade_id"], "symbol": sym, "side": int(evt["side"]),
            "exit_ms": exit_ms, "exit_px_e8": int(evt["exit_px_e8"]),
            "exit_reason": exit_reason, "posts": {h: None for h in POST_CLOSE_HORIZONS_MS},
        })

    def _resolve_shield_item(self, item: dict[str, Any], now_ms: int, micro_e8: int, force: bool) -> bool:
        moves = item["moves"]
        for h in SHIELD_HORIZONS_MS:
            if moves[h] is None and (force or now_ms >= item["veto_ts_ms"] + h):
                moves[h] = _signed_move_bps_e8(item["eff_side"], micro_e8, item["ref_micro_e8"])
        if any(moves[h] is None for h in SHIELD_HORIZONS_MS):
            return False
        m5, m15, m60 = int(moves[5_000]), int(moves[15_000]), int(moves[60_000])
        verdict = "CAPITAL_SAVED_TRUE_SHIELD" if m15 <= _SHIELD_TRUE_E8 else ("FALSE_REJECTION_OPPORTUNITY_LOST" if m15 >= _SHIELD_FALSE_E8 else "NEUTRAL_CHOP_FILTERED")
        self.shield_episodes += 1
        self._emit({
            "event_type": "AUDITORIA_ESCUDO_15S", "ts_ms": int(now_ms), "veto_ts_ms": item["veto_ts_ms"],
            "symbol": item["symbol"], "shield_code": item["shield_code"], "side": item["side"],
            "ref_micro_e8": item["ref_micro_e8"], "z_e8": item["z_e8"], "r_hurst_e8": item["r_hurst_e8"],
            "jump_ratio_e8": item["jump_ratio_e8"], "clip_usd_e8": item["clip_usd_e8"],
            "move_5s_bps_e8": m5, "move_15s_bps_e8": m15, "move_60s_bps_e8": m60,
            "est_saved_usd_e8": div_round_half_even(item["clip_usd_e8"] * (-m15), 10_000 * E8), "verdict": verdict,
        })
        return True

    def _resolve_post_item(self, item: dict[str, Any], now_ms: int, micro_e8: int, force: bool) -> bool:
        posts = item["posts"]
        for h in POST_CLOSE_HORIZONS_MS:
            if posts[h] is None and (force or now_ms >= item["exit_ms"] + h):
                posts[h] = _signed_move_bps_e8(item["side"], micro_e8, item["exit_px_e8"])
        if any(posts[h] is None for h in POST_CLOSE_HORIZONS_MS):
            return False
        p5, p15, p30, p60 = int(posts[5_000]), int(posts[15_000]), int(posts[30_000]), int(posts[60_000])
        verdict = "SAVED_BY_EXIT" if (p15 <= _POST_SAVED_15_E8 or p60 <= _POST_SAVED_60_E8) else ("PREMATURE_EXIT_LEFT_ON_TABLE" if (p15 >= _POST_LEFT_15_E8 or p60 >= _POST_LEFT_60_E8) else "OPTIMAL_CREST")
        self.post_close_audits += 1
        self._emit({
            "event_type": "AUDITORIA_POST_CIERRE_60S", "ts_ms": int(now_ms), "trade_id": item["trade_id"],
            "symbol": item["symbol"], "side": item["side"], "exit_ms": item["exit_ms"],
            "exit_px_e8": item["exit_px_e8"], "exit_reason": item["exit_reason"],
            "post_5s_bps_e8": p5, "post_15s_bps_e8": p15, "post_30s_bps_e8": p30, "post_60s_bps_e8": p60, "verdict": verdict,
        })
        return True

    def advance_oracles(self, now_ms: int, symbol: str, micro_e8: int) -> None:
        if symbol in self._pending_shields:
            rem_s = [it for it in self._pending_shields[symbol] if not self._resolve_shield_item(it, now_ms, micro_e8, False)]
            if rem_s: self._pending_shields[symbol] = rem_s
            else: self._pending_shields.pop(symbol, None)
        if symbol in self._pending_post_close:
            rem_p = [it for it in self._pending_post_close[symbol] if not self._resolve_post_item(it, now_ms, micro_e8, False)]
            if rem_p: self._pending_post_close[symbol] = rem_p
            else: self._pending_post_close.pop(symbol, None)

    def finalize(
        self, final_ms: int, last_micros: dict[str, int], final_parity: dict[str, int], out_path: str | Path | None = None,
    ) -> dict[str, Any]:
        pending_items: list[tuple[int, str, dict[str, Any]]] = []
        for items in self._pending_shields.values(): pending_items.extend((it["seq"], "S", it) for it in items)
        for items in self._pending_post_close.values(): pending_items.extend((it["seq"], "P", it) for it in items)
        for _, kind, it in sorted(pending_items, key=lambda row: row[0]):
            sym = it["symbol"]
            if kind == "S": self._resolve_shield_item(it, final_ms, int(last_micros.get(sym, it["ref_micro_e8"])), True)
            else: self._resolve_post_item(it, final_ms, int(last_micros.get(sym, it["exit_px_e8"])), True)
        self._pending_shields.clear(); self._pending_post_close.clear()
        self.record_parity_sync(final_ms, -1, final_parity)
        counts = dict(self._event_counts)
        counts["RESUMEN_DIAGNOSTICO_SESION"] += 1
        summary: dict[str, Any] = {
            "event_type": "RESUMEN_DIAGNOSTICO_SESION", "session_id": self.session_id, "split": self.split,
            "config_id": self.config_id, "ts_ms": int(final_ms), "event_counts": counts,
            "trades_closed": self.trades_closed, "shield_episodes": self.shield_episodes,
            "post_close_audits": self.post_close_audits, "partial_harvests": self.partial_harvests,
            "parity_syncs": self.parity_syncs, "max_abs_drift_e8": self.max_abs_drift_e8,
            "final_equity_e8": self.final_equity_e8, "net_pnl_e8": self.net_pnl_e8,
            "lvr_settled_e8": self.lvr_settled_e8, "alpha_ex_lvr_e8": self.alpha_ex_lvr_e8,
        }
        self._emit(summary)
        if out_path is not None:
            write_jsonl_canonical(out_path, self.events)
        return summary


def _make_trade(sym: str, side: int, entry_ms: int, exit_ms: int, exit_px_e8: int, net_pnl_e8: int) -> ClosedTrade:
    return ClosedTrade(
        symbol=sym, side=side, qty_e8=2 * E8, entry_px_e8=100 * E8, exit_px_e8=exit_px_e8,
        entry_ms=entry_ms, exit_ms=exit_ms, hold_ms=exit_ms - entry_ms, exit_reason="MFE_RATCHET_MAKER",
        notional_e8=200 * E8, gross_pnl_e8=net_pnl_e8 + 20_000_000, funding_e8=0,
        entry_fee_e8=4_000_000, exit_fee_e8=16_000_000, net_pnl_e8=net_pnl_e8, net_pnl_bps_e8=250_000_000,
        tp_bps_e8=500_000_000, sl_bps_e8=300_000_000, zero_loss_px_e8=10_005_000_000,
        entry_ofi_e8=15_000_000, exit_ofi_e8=25_000_000, entry_r_hurst_e8=55_000_000, exit_r_hurst_e8=58_000_000,
        curva_cinematica_15={"1": 20_000_000, "3": 100_000_000, "5": None},
        mfe_bps_e8=350_000_000, mae_bps_e8=-40_000_000, t_mfe_ms=1_800, t_mae_ms=300,
        rho_tau_e8=80_000_000, eta_mfe_e8=71_428_571, hitos_custodia=[{"stage": "OPEN", "ts_ms": entry_ms}],
        markout_1s_bps_e8=None, markout_5s_bps_e8=120_000_000, markout_15s_bps_e8=180_000_000,
        lvr_cont_e8=10_000_000, lvr_settled_e8=12_000_000, alpha_ex_lvr_e8=net_pnl_e8 - 12_000_000,
        zero_loss_respected=True, patologias=[], ny_session=True, exit_geom="COMPACT",
    )


def _simulate_vault(out_path: Path, t0: int) -> dict[str, Any]:
    eq0, px0 = 1_000 * E8, 100 * E8
    v = ForensicVault("S1", "TRAIN", "CFG_A", {"clip_usd_e8": 200 * E8}, eq0, "ANCHOR0USDT", ["ANCHOR0USDT", "UV1USDT", "UV2USDT"], t0, t0 + 90_000, t0 + 180_000)
    v.record_parity_sync(t0 + 1_000, 0, {"equity_contable_e8": eq0, "equity_mtm_e8": eq0, "delta_e8": 0, "mdd_total_e8": 0, "mdd_daily_e8": 0, "shock_dir_pct_e8": 0, "shock_gross_pct_e8": 0, "shock_liquidations": 0})
    assert v.register_shield(ShieldVeto("UV1USDT", t0 + 1_000, "JUMP_VETO", 1, px0, 250_000_000, 62_000_000, 310_000_000))
    assert not v.register_shield(ShieldVeto("UV1USDT", t0 + 14_000, "JUMP_VETO", 1, px0, 260_000_000, 62_000_000, 310_000_000))
    assert v.register_shield(ShieldVeto("UV1USDT", t0 + 15_000, "JUMP_VETO", 1, px0, 270_000_000, 62_000_000, 310_000_000))
    assert v.register_shield(ShieldVeto("UV2USDT", t0 + 150_000, "TOXIC_OFI", 0, px0, -200_000_000, 48_000_000, 120_000_000))
    v.record_partial_harvest({"symbol": "UV1USDT", "ex_ms": t0 + 3_000, "mfe_bps_e8": 320_000_000, "tp_bps_e8": 500_000_000, "kappa_e8": 60_000_000, "lock_bps_e8": 192_000_000})
    v.record_trade_close(_make_trade("UV1USDT", 1, t0 + 1_000, t0 + 4_000, px0, 50_000_000), trade_id="T1")
    t_ch = _make_trade("UV1USDT", 1, t0 + 12_000, t0 + 25_000, px0, 40_000_000); t_ch.exit_regime_switches_count = 2
    v.record_trade_close(t_ch)
    v.record_trade_close(_make_trade("UV2USDT", 1, t0 + 140_000, t0 + 160_000, px0, 30_000_000))
    for dt, px_e8 in (
        (6_000, 9_998_000_000), (9_000, 9_999_000_000), (16_000, 9_997_000_000), (19_000, 9_998_500_000),
        (20_000, 10_002_000_000), (30_000, 10_004_000_000), (34_000, 9_998_000_000), (40_000, 10_003_000_000),
        (55_000, 10_002_000_000), (61_000, 9_997_000_000), (64_000, 9_998_000_000), (75_000, 10_005_000_000), (85_000, 10_001_000_000),
    ):
        v.advance_oracles(t0 + dt, "UV1USDT", px_e8)
    eq_final = eq0 + 120_000_000
    return v.finalize(t0 + 180_000, {"UV1USDT": px0, "UV2USDT": 9_999_000_000}, {"equity_contable_e8": eq_final, "equity_mtm_e8": eq_final, "delta_e8": 0, "mdd_total_e8": 0, "mdd_daily_e8": 0, "shock_dir_pct_e8": 0, "shock_gross_pct_e8": 0, "shock_liquidations": 0}, out_path=out_path)


def _run_self_test() -> int:
    src = Path(__file__).read_text(encoding="utf-8")
    lines = src.splitlines()
    assert len(lines) <= 350 and not re.search(r"\bflo" + r"at\b", src)
    _flt = type((1).__truediv__(2))
    for node in ast.walk(ast.parse(src, filename=__file__)):
        assert not isinstance(node, ast.Div) and not (isinstance(node, ast.Constant) and isinstance(node.value, _flt))
    t0 = 1_766_400_000_000
    with tempfile.TemporaryDirectory() as tmpdir:
        p1, p2 = Path(tmpdir, "v1.jsonl"), Path(tmpdir, "v2.jsonl")
        s1, s2 = _simulate_vault(p1, t0), _simulate_vault(p2, t0)
        h1, h2 = sha256_file(p1), sha256_file(p2)
        assert h1 == h2 and s1 == s2 and s1["max_abs_drift_e8"] == 0
        raw_bytes = p1.read_bytes()
        assert b"\r" not in raw_bytes and not raw_bytes.startswith(b"\xef\xbb\xbf") and Path(tmpdir).name not in raw_bytes.decode("utf-8")
        rows = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines() if line.strip()]
        assert {r["event_type"] for r in rows} == set(EVENT_TYPES) and sum(s1["event_counts"].values()) == len(rows)
        shields = [r for r in rows if r["event_type"] == "AUDITORIA_ESCUDO_15S"]
        posts = [r for r in rows if r["event_type"] == "AUDITORIA_POST_CIERRE_60S"]
        assert {r["verdict"] for r in shields} == {"CAPITAL_SAVED_TRUE_SHIELD", "FALSE_REJECTION_OPPORTUNITY_LOST", "NEUTRAL_CHOP_FILTERED"}
        assert {r["verdict"] for r in posts} == {"SAVED_BY_EXIT", "PREMATURE_EXIT_LEFT_ON_TABLE", "OPTIMAL_CREST"}
        assert shields[0]["est_saved_usd_e8"] == 6_000_000 and shields[1]["est_saved_usd_e8"] == -8_000_000
        closes = [r for r in rows if r["event_type"] == "CIERRE_OPERACION_REAL"]
        assert closes[1]["exit_regime_switches_count"] == 2 and "P1_CHATTERING" in closes[1]["patologias"]
        assert all("sq_mdd_gross_e8" in r and "sq_mdd_dir_e8" in r for r in rows if r["event_type"] == "PARITY_SYNC_E8")
    print(json.dumps({"self_test": "PASS", "ast_zero_float": True, "lines": len(lines), "event_types": len(EVENT_TYPES), "max_abs_drift_e8": 0, "sha256": h1}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VORTEX-6-HFT-UV deterministic forensic event vault")
    parser.add_argument("--self-test", action="store_true", help="Run offline forensic vault self-tests")
    return _run_self_test() if parser.parse_args(argv).self_test else (parser.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
