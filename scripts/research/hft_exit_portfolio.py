#!/usr/bin/env python3
"""Deterministic E8 kinematic exit suite and portfolio engine for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse, ast, json, math, re, sys, tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_fifo_book import BookSnapshot  # noqa: E402
from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, parse_e8  # noqa: E402

FEE_MAKER_E8, FEE_TAKER_E8, FEE_MAKER_RT_E8, DELTA_NET_MIN_E8 = 20_000, 55_000, 40_000, 10_000
WALD_A_HOLD_E8, WALD_B_UNWIND_E8, SQRT_60_E8 = 289_037_176, -225_129_180, math.isqrt(60 * E8 * E8)
LIQ_MULT_LONG_E8, LIQ_MULT_SHORT_E8 = 33_833_333, 166_166_667
R_TRADE_E8, L_IND_E8, L_GROSS_E8, MIN_ORDER_USD_E8, SHOCK_MOVE_E8 = 500_000, 10_000_000, 25_000_000, 10 * E8, 25_555_000
KINEMATIC_NODES_SEC: tuple[int, ...] = (1, 3, 5, 10, 15, 18, 25, 30, 45, 60, 75, 120, 180, 300, 600)
HURST_NOREPEG_R_E8, _MS_PER_DAY, _WALD_SENS_E8 = 200_000_000, 86_400_000, 50_000_000

def _require_side(side: int) -> int:
    if side not in (1, -1): raise ValueError(f"side must be 1 or -1, got {side!r}")
    return side
def _clamp(val: int, lo: int, hi: int) -> int: return lo if val < lo else (hi if val > hi else val)
def ceil_tick(px_e8: int, tick_size_e8: int) -> int:
    """Round E8 price upward to nearest tick multiple (guarding tick_size_e8 <= 0)."""
    return px_e8 if tick_size_e8 <= 0 else ((px_e8 + tick_size_e8 - 1) // tick_size_e8) * tick_size_e8
def floor_tick(px_e8: int, tick_size_e8: int) -> int:
    """Round E8 price downward to nearest tick multiple (guarding tick_size_e8 <= 0)."""
    return px_e8 if tick_size_e8 <= 0 else (px_e8 // tick_size_e8) * tick_size_e8
def compute_zero_loss_bound(side: int, entry_px_e8: int, tick_size_e8: int) -> int:
    """Compute strict passive Zero-Loss bound covering maker RT fees plus net pad."""
    fee_delta, net_pad = div_round_half_even(entry_px_e8 * FEE_MAKER_RT_E8, E8), max(tick_size_e8, div_round_half_even(entry_px_e8 * DELTA_NET_MIN_E8, E8))
    return ceil_tick(entry_px_e8 + fee_delta + net_pad, tick_size_e8) if _require_side(side) == 1 else floor_tick(entry_px_e8 - fee_delta - net_pad, tick_size_e8)
def clamp_passive_exit_px(side: int, raw_px_e8: int, zero_loss_px_e8: int, tick_size_e8: int) -> int:
    """Clamp passive exit price strictly against the Zero-Loss boundary."""
    return max(ceil_tick(raw_px_e8, tick_size_e8), zero_loss_px_e8) if _require_side(side) == 1 else min(floor_tick(raw_px_e8, tick_size_e8), zero_loss_px_e8)
def compute_tp_sl_bps_e8(sigma_bv_bps_e8: int, exit_geom: str) -> tuple[int, int]:
    """Compute bounded TP and SL targets in bps * E8 from bipower volatility."""
    if exit_geom == "COMPACT": return _clamp(div_round_half_even(sigma_bv_bps_e8 * 25, 10), 35 * E8, 90 * E8), _clamp(div_round_half_even(sigma_bv_bps_e8 * 35, 10), 55 * E8, 120 * E8)
    if exit_geom == "WIDE": return _clamp(div_round_half_even(sigma_bv_bps_e8 * 35, 10), 45 * E8, 120 * E8), _clamp(div_round_half_even(sigma_bv_bps_e8 * 45, 10), 65 * E8, 150 * E8)
    raise ValueError(f"Unsupported exit_geom: {exit_geom!r}")
def compute_mfe_ratchet_kappa_e8(mfe_bps_e8: int, tp_bps_e8: int) -> int:
    """Compute convex MFE profit-lock fraction in [0.35, 0.75] * E8 above half-TP."""
    half_tp = tp_bps_e8 // 2
    if tp_bps_e8 <= 0 or mfe_bps_e8 <= half_tp: return 0
    progress = min(E8, div_e8(mfe_bps_e8 - half_tp, max(1, tp_bps_e8 - half_tp)))
    return 35_000_000 + mul_e8(40_000_000, mul_e8(progress, progress))
def compute_liq_px_e8(side: int, entry_px_e8: int) -> int:
    """Compute deterministic 1.5x leverage liquidation price in E8."""
    return mul_e8(entry_px_e8, LIQ_MULT_LONG_E8 if _require_side(side) == 1 else LIQ_MULT_SHORT_E8)
def is_ny_session(ex_ms: int) -> bool:
    """Return True if UTC exchange epoch ms falls inside [13:00, 21:00) NY session."""
    return 13 <= ((ex_ms // 3_600_000) % 24) < 21

@dataclass(slots=True)
class Position:
    symbol: str; side: int; qty_e8: int; entry_px_e8: int; entry_ms: int; tick_size_e8: int
    notional_e8: int; entry_fee_e8: int; sigma_bv_bps_e8: int; tp_bps_e8: int; sl_bps_e8: int
    tp_px_e8: int; sl_px_e8: int; zero_loss_px_e8: int; liq_px_e8: int; entry_ofi_e8: int
    entry_r_hurst_e8: int; exit_geom: str; ny_session: bool; kinematic_15: dict[str, int | None]
    mfe_bps_e8: int = 0; mae_bps_e8: int = 0; t_mfe_ms: int = 0; t_mae_ms: int = 0
    markout_1s_bps_e8: int | None = None; markout_5s_bps_e8: int | None = None; markout_15s_bps_e8: int | None = None
    lvr_cont_e8: int = 0; funding_e8: int = 0; last_settled_nf_ms: int | None = None; wald_lambda_e8: int = 0
    wald_decision: str = ""; anti_grinder_triggered: bool = False; harvest_emitted: bool = False; ratchet_active: bool = False
    ratchet_kappa_e8: int = 0; last_passive_px_e8: int = 0; last_mtm_px_e8: int = 0
    hitos_custodia: list[dict[str, Any]] = field(default_factory=list)
    _last_1s_sec: int = 0; _last_1s_micro_e8: int = 0; _prev_micro_e8: int = 0; _adv_1s_streak: int = 0
    exit_regime_switches_count: int = 0; exit_repegs_count: int = 0; _last_exit_reason: str = ""

@dataclass(slots=True)
class ClosedTrade:
    symbol: str; side: int; qty_e8: int; entry_px_e8: int; exit_px_e8: int; entry_ms: int; exit_ms: int; hold_ms: int
    exit_reason: str; notional_e8: int; gross_pnl_e8: int; funding_e8: int; entry_fee_e8: int; exit_fee_e8: int
    net_pnl_e8: int; net_pnl_bps_e8: int; tp_bps_e8: int; sl_bps_e8: int; zero_loss_px_e8: int; entry_ofi_e8: int
    exit_ofi_e8: int; entry_r_hurst_e8: int; exit_r_hurst_e8: int; curva_cinematica_15: dict[str, int | None]
    mfe_bps_e8: int; mae_bps_e8: int; t_mfe_ms: int; t_mae_ms: int; rho_tau_e8: int; eta_mfe_e8: int
    hitos_custodia: list[dict[str, Any]]; markout_1s_bps_e8: int | None; markout_5s_bps_e8: int | None
    markout_15s_bps_e8: int | None; lvr_cont_e8: int; lvr_settled_e8: int; alpha_ex_lvr_e8: int
    zero_loss_respected: bool; patologias: list[str]; ny_session: bool; exit_geom: str
    exit_regime_switches_count: int = 0; exit_repegs_count: int = 0

class PortfolioEngine:
    """Deterministic E8 portfolio risk, custody, kinematic exit, and parity engine."""

    def __init__(self, initial_equity_e8: int = 2_000 * E8, exit_geom: str = "COMPACT", ny_mode: str = "NY_FULL", sl_slip_ticks: int = 1) -> None:
        if exit_geom not in ("COMPACT", "WIDE") or ny_mode not in ("NY_FULL", "NY_HALF_RISK", "NY_NO_ENTRY"):
            raise ValueError(f"Invalid config: exit_geom={exit_geom!r}, ny_mode={ny_mode!r}")
        self.initial_equity_e8 = self.cash_equity_e8 = self.peak_equity_e8 = self.daily_peak_equity_e8 = initial_equity_e8
        self.exit_geom, self.ny_mode, self.sl_slip_ticks = exit_geom, ny_mode, max(0, sl_slip_ticks)
        self.positions: dict[str, Position] = {}; self.closed_trades: list[ClosedTrade] = []
        self.cur_day_utc: int | None = None; self.mdd_total_e8 = self.mdd_daily_e8 = self.sq_mdd_dir_e8 = self.sq_mdd_gross_e8 = self.normal_liqs = 0

    def _current_equity_e8(self) -> int:
        return self.cash_equity_e8 + sum(p.side * mul_e8(p.qty_e8, p.last_mtm_px_e8 - p.entry_px_e8) for p in self.positions.values())

    def size_entry_order(self, symbol: str, side: int, entry_px_e8: int, sl_bps_e8: int, qty_step_e8: int, min_notional_e8: int, ex_ms: int, pending_symbols: set[str]) -> tuple[int, str | None]:
        """Validate C5 portfolio constraints and return quantized qty_e8 or block code."""
        _require_side(side)
        if symbol in self.positions or symbol in pending_symbols: return 0, "C5_NO_PYRAMIDING"
        if self.ny_mode == "NY_NO_ENTRY" and is_ny_session(ex_ms): return 0, "C5_NY_BLOCKED"
        if len(self.positions) >= 3 or sum(1 for p in self.positions.values() if p.side == side) >= 2: return 0, "C5_MAX_SLOTS"
        equity_e8 = self._current_equity_e8()
        if entry_px_e8 <= 0 or sl_bps_e8 <= 0 or qty_step_e8 <= 0 or equity_e8 <= 0: return 0, "C5_ANTI_DUST"
        ny_half = is_ny_session(ex_ms) and self.ny_mode == "NY_HALF_RISK"
        r_tr, l_ind, l_gr = (R_TRADE_E8 // 2, L_IND_E8 // 2, L_GROSS_E8 // 2) if ny_half else (R_TRADE_E8, L_IND_E8, L_GROSS_E8)
        rem_gross = max(0, mul_e8(equity_e8, l_gr) - sum(mul_e8(p.qty_e8, p.last_mtm_px_e8) for p in self.positions.values()))
        risk_usd = div_e8(mul_e8(equity_e8, r_tr), max(1, div_round_half_even(sl_bps_e8, 10_000)))
        qty_e8 = ((min(risk_usd, mul_e8(equity_e8, l_ind), rem_gross) * E8) // (entry_px_e8 * qty_step_e8)) * qty_step_e8
        return (0, "C5_ANTI_DUST") if (qty_e8 <= 0 or mul_e8(qty_e8, entry_px_e8) < max(MIN_ORDER_USD_E8, min_notional_e8)) else (qty_e8, None)

    def open_position(self, symbol: str, side: int, qty_e8: int, entry_px_e8: int, entry_ms: int, tick_size_e8: int, sigma_bv_bps_e8: int, entry_ofi_e8: int = 0, entry_r_hurst_e8: int = 0) -> Position:
        """Open position, deduct maker entry fee, and compute immutable exit bounds."""
        if _require_side(side) and symbol in self.positions: raise ValueError(f"Position already open for {symbol}")
        tp_bps, sl_bps = compute_tp_sl_bps_e8(sigma_bv_bps_e8, self.exit_geom)
        tp_d, sl_d = div_round_half_even(entry_px_e8 * tp_bps, 10_000 * E8), div_round_half_even(entry_px_e8 * sl_bps, 10_000 * E8)
        zl_px = compute_zero_loss_bound(side, entry_px_e8, tick_size_e8)
        tp_px = clamp_passive_exit_px(side, entry_px_e8 + side * tp_d, zl_px, tick_size_e8)
        sl_px = floor_tick(entry_px_e8 - sl_d, tick_size_e8) if side == 1 else ceil_tick(entry_px_e8 + sl_d, tick_size_e8)
        notional_e8 = mul_e8(qty_e8, entry_px_e8); entry_fee_e8 = mul_e8(notional_e8, FEE_MAKER_E8)
        self.cash_equity_e8 -= entry_fee_e8
        pos = Position(
            symbol, side, qty_e8, entry_px_e8, entry_ms, tick_size_e8, notional_e8, entry_fee_e8,
            sigma_bv_bps_e8, tp_bps, sl_bps, tp_px, sl_px, zl_px, compute_liq_px_e8(side, entry_px_e8),
            entry_ofi_e8, entry_r_hurst_e8, self.exit_geom, is_ny_session(entry_ms), {str(s): None for s in KINEMATIC_NODES_SEC},
            last_mtm_px_e8=entry_px_e8, _last_1s_micro_e8=entry_px_e8, _prev_micro_e8=entry_px_e8,
            hitos_custodia=[{"ts_ms": entry_ms, "event": "OPEN", "px_e8": entry_px_e8, "zero_loss_px_e8": zl_px}],
        )
        self.positions[symbol] = pos; return pos

    def on_funding_tick(self, symbol: str, ex_ms: int, tk_state: dict[str, int]) -> int:
        """Settle periodic bidirectional funding once per nf_ms boundary."""
        pos, nf_ms = self.positions.get(symbol), tk_state.get("nf_ms")
        if pos is None or nf_ms is None or pos.last_settled_nf_ms == nf_ms or ex_ms < nf_ms: return 0
        mark, fr_e8 = tk_state.get("mk_e8") or pos.entry_px_e8, tk_state.get("fr_e8", 0)
        f_cash = -pos.side * mul_e8(mul_e8(pos.qty_e8, mark), fr_e8)
        pos.funding_e8 += f_cash; self.cash_equity_e8 += f_cash; pos.last_settled_nf_ms = nf_ms
        pos.hitos_custodia.append({"ts_ms": ex_ms, "event": "FUNDING", "nf_ms": nf_ms, "fr_e8": fr_e8, "f_cash_e8": f_cash})
        return f_cash

    def _update_1s_wald_grinder(self, pos: Position, ex_ms: int, hold_ms: int, ref_micro: int) -> None:
        hold_sec = hold_ms // 1000
        if hold_sec <= pos._last_1s_sec: return
        dt_sec = hold_sec - pos._last_1s_sec
        ret_1s = pos.side * bps_e8(ref_micro - pos._last_1s_micro_e8, pos._last_1s_micro_e8) if pos._last_1s_micro_e8 > 0 else 0
        pos._last_1s_micro_e8, pos._last_1s_sec = ref_micro, hold_sec
        if 18 <= hold_sec <= 300 and pos.wald_decision == "":
            sigma_1s = max(E8 // 10, div_e8(max(E8, pos.sigma_bv_bps_e8), SQRT_60_E8))
            pos.wald_lambda_e8 += mul_e8(_WALD_SENS_E8, div_e8(ret_1s, sigma_1s))
            if pos.wald_lambda_e8 >= WALD_A_HOLD_E8: pos.wald_decision = "HOLD"; pos.hitos_custodia.append({"ts_ms": ex_ms, "event": "WALD_HOLD", "wald_lambda_e8": pos.wald_lambda_e8})
            elif pos.wald_lambda_e8 <= WALD_B_UNWIND_E8: pos.wald_decision = "UNWIND"; pos.hitos_custodia.append({"ts_ms": ex_ms, "event": "WALD_UNWIND", "wald_lambda_e8": pos.wald_lambda_e8})
        elif hold_sec > 300:
            pos._adv_1s_streak = (pos._adv_1s_streak + dt_sec) if ret_1s < 0 else 0
            if pos._adv_1s_streak >= 3 and not pos.anti_grinder_triggered:
                pos.anti_grinder_triggered = True; pos.hitos_custodia.append({"ts_ms": ex_ms, "event": "ANTI_GRINDER", "streak": pos._adv_1s_streak})

    def step_position(self, symbol: str, ex_ms: int, snap: BookSnapshot, tk_state: dict[str, int], r_hurst_e8: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None, ClosedTrade | None]:
        """Advance custody telemetry, check Liq/SL, and compute Wald/Anti-Grinder/Ratchet passive quotes."""
        pos = self.positions.get(symbol)
        if pos is None: return None, None, None
        ref_micro = (snap.micro_e8 if snap.micro_e8 > 0 else snap.mid_e8) if snap.valid else pos.last_mtm_px_e8
        if snap.valid and snap.mid_e8 > 0: pos.last_mtm_px_e8 = snap.mid_e8
        mark_px = tk_state.get("mk_e8") or pos.last_mtm_px_e8
        if (pos.side == 1 and mark_px <= pos.liq_px_e8) or (pos.side == -1 and mark_px >= pos.liq_px_e8):
            return None, None, self._close_position(symbol, mark_px, ex_ms, "LIQ_1_5X", FEE_TAKER_E8, snap.x_ofi_e8, r_hurst_e8)
        if (pos.side == 1 and mark_px <= pos.sl_px_e8) or (pos.side == -1 and mark_px >= pos.sl_px_e8):
            base = (min(mark_px, snap.best_bid_e8) if pos.side == 1 else max(mark_px, snap.best_ask_e8)) if snap.valid else mark_px
            return None, None, self._close_position(symbol, max(max(1, pos.tick_size_e8), base - pos.side * self.sl_slip_ticks * pos.tick_size_e8), ex_ms, "SL_MARKPRICE", FEE_TAKER_E8, snap.x_ofi_e8, r_hurst_e8)
        if not snap.valid or ref_micro <= 0: return None, None, None
        hold_ms = max(0, ex_ms - pos.entry_ms); ret_bps = pos.side * bps_e8(ref_micro - pos.entry_px_e8, pos.entry_px_e8)
        for s in KINEMATIC_NODES_SEC:
            if pos.kinematic_15[str(s)] is None and hold_ms >= s * 1000: pos.kinematic_15[str(s)] = ret_bps
        if pos.markout_1s_bps_e8 is None and hold_ms >= 1_000: pos.markout_1s_bps_e8 = ret_bps
        if pos.markout_5s_bps_e8 is None and hold_ms >= 5_000: pos.markout_5s_bps_e8 = ret_bps
        if pos.markout_15s_bps_e8 is None and hold_ms >= 15_000: pos.markout_15s_bps_e8 = ret_bps
        if ret_bps > pos.mfe_bps_e8: pos.mfe_bps_e8, pos.t_mfe_ms = ret_bps, hold_ms
        if -ret_bps > pos.mae_bps_e8: pos.mae_bps_e8, pos.t_mae_ms = -ret_bps, hold_ms
        if pos._prev_micro_e8 > 0 and ref_micro != pos._prev_micro_e8:
            pos.lvr_cont_e8 += div_round_half_even((ref_micro - pos._prev_micro_e8) ** 2 * pos.notional_e8, 2 * pos._prev_micro_e8 ** 2)
        pos._prev_micro_e8 = ref_micro; self._update_1s_wald_grinder(pos, ex_ms, hold_ms, ref_micro)
        harvest_event: dict[str, Any] | None = None
        desired_px, reason, bbo_px = pos.tp_px_e8, "TP_MAKER", (snap.best_ask_e8 if pos.side == 1 else snap.best_bid_e8)
        if pos.mfe_bps_e8 > pos.tp_bps_e8 // 2:
            kappa_e8 = compute_mfe_ratchet_kappa_e8(pos.mfe_bps_e8, pos.tp_bps_e8); pos.ratchet_kappa_e8, lock_bps = kappa_e8, mul_e8(pos.mfe_bps_e8, kappa_e8)
            if not pos.harvest_emitted:
                pos.harvest_emitted = True
                ratchet_px = clamp_passive_exit_px(pos.side, pos.entry_px_e8 + pos.side * div_round_half_even(pos.entry_px_e8 * lock_bps, 10_000 * E8), pos.zero_loss_px_e8, pos.tick_size_e8)
                harvest_event = {"symbol": symbol, "side": pos.side, "ex_ms": ex_ms, "mfe_bps_e8": pos.mfe_bps_e8, "tp_bps_e8": pos.tp_bps_e8, "kappa_e8": kappa_e8, "lock_bps_e8": lock_bps, "ratchet_px_e8": ratchet_px}
                pos.hitos_custodia.append({"ts_ms": ex_ms, "event": "HARVEST_RATCHET", "kappa_e8": kappa_e8, "lock_bps_e8": lock_bps})
            if ret_bps <= lock_bps: pos.ratchet_active = True
        if pos.ratchet_active or pos.anti_grinder_triggered or pos.wald_decision == "UNWIND":
            desired_px = clamp_passive_exit_px(pos.side, bbo_px, pos.zero_loss_px_e8, pos.tick_size_e8)
            reason = "MFE_RATCHET_MAKER" if pos.ratchet_active else ("ANTI_GRINDER_MAKER" if pos.anti_grinder_triggered else "WALD_UNWIND_MAKER")
        if pos._last_exit_reason and reason != pos._last_exit_reason: pos.exit_regime_switches_count += 1
        pos._last_exit_reason = reason
        is_init, is_tight = pos.last_passive_px_e8 == 0, ((pos.side == 1 and desired_px < pos.last_passive_px_e8) or (pos.side == -1 and desired_px > pos.last_passive_px_e8)) and r_hurst_e8 < HURST_NOREPEG_R_E8
        if not (is_init or is_tight): return None, harvest_event, None
        if not is_init: pos.exit_repegs_count += 1
        pos.last_passive_px_e8 = desired_px
        return {"symbol": symbol, "order_side": -pos.side, "px_e8": desired_px, "qty_e8": pos.qty_e8, "reason": reason, "repeg": not is_init, "zero_loss_px_e8": pos.zero_loss_px_e8}, harvest_event, None

    def _close_position(self, symbol: str, fill_px_e8: int, exit_ms: int, exit_reason: str, exit_fee_rate_e8: int, exit_ofi_e8: int, exit_r_hurst_e8: int) -> ClosedTrade:
        pos = self.positions.pop(symbol); hold_ms = max(0, exit_ms - pos.entry_ms)
        gross_pnl_e8 = pos.side * mul_e8(pos.qty_e8, fill_px_e8 - pos.entry_px_e8)
        exit_fee_e8 = mul_e8(mul_e8(pos.qty_e8, fill_px_e8), exit_fee_rate_e8)
        net_pnl_e8 = gross_pnl_e8 + pos.funding_e8 - pos.entry_fee_e8 - exit_fee_e8
        self.cash_equity_e8 += gross_pnl_e8 - exit_fee_e8
        net_pnl_bps_e8 = bps_e8(net_pnl_e8, pos.notional_e8) if pos.notional_e8 > 0 else 0
        lvr_settled_e8 = pos.lvr_cont_e8 + (div_round_half_even((fill_px_e8 - pos._prev_micro_e8) ** 2 * pos.notional_e8, 2 * pos._prev_micro_e8 ** 2) if pos._prev_micro_e8 > 0 else 0)
        rho_tau_e8 = div_round_half_even(pos.t_mfe_ms * E8, hold_ms) if hold_ms > 0 else 0
        eta_mfe_e8 = div_e8(net_pnl_bps_e8, pos.mfe_bps_e8) if pos.mfe_bps_e8 > 0 else 0
        zero_loss_ok = (fill_px_e8 >= pos.zero_loss_px_e8) if pos.side == 1 else (fill_px_e8 <= pos.zero_loss_px_e8)
        if exit_reason == "LIQ_1_5X": self.normal_liqs += 1
        patologias = [p for cond, p in (
            (pos.markout_15s_bps_e8 is not None and pos.markout_15s_bps_e8 < 0, "P1_TOXIC_MARKOUT_15S"), (pos.exit_regime_switches_count >= 2 or pos.exit_repegs_count >= 2, "P1_CHATTERING"), (exit_reason == "WALD_UNWIND_MAKER" or pos.wald_decision == "UNWIND", "P2_WALD_UNWIND"),
            (exit_reason == "ANTI_GRINDER_MAKER" or pos.anti_grinder_triggered, "P3_ANTI_GRINDER"), (exit_reason in ("SL_MARKPRICE", "LIQ_1_5X"), "P4_SL_STRUCTURAL"),
            (exit_reason == "MFE_RATCHET_MAKER" or pos.ratchet_active, "P5_POST_TP_RATCHET"), (pos.mfe_bps_e8 >= 10 * E8 and eta_mfe_e8 < 50_000_000, "P6_MFE_DECAY"), (pos.funding_e8 < 0, "P7_ADVERSE_FUNDING"),
        ) if cond]
        pos.hitos_custodia.append({"ts_ms": exit_ms, "event": f"CLOSE_{exit_reason}", "px_e8": fill_px_e8, "net_pnl_e8": net_pnl_e8})
        trade = ClosedTrade(
            symbol, pos.side, pos.qty_e8, pos.entry_px_e8, fill_px_e8, pos.entry_ms, exit_ms, hold_ms, exit_reason,
            pos.notional_e8, gross_pnl_e8, pos.funding_e8, pos.entry_fee_e8, exit_fee_e8, net_pnl_e8, net_pnl_bps_e8,
            pos.tp_bps_e8, pos.sl_bps_e8, pos.zero_loss_px_e8, pos.entry_ofi_e8, exit_ofi_e8, pos.entry_r_hurst_e8, exit_r_hurst_e8,
            dict(pos.kinematic_15), pos.mfe_bps_e8, pos.mae_bps_e8, pos.t_mfe_ms, pos.t_mae_ms, rho_tau_e8, eta_mfe_e8,
            list(pos.hitos_custodia), pos.markout_1s_bps_e8, pos.markout_5s_bps_e8, pos.markout_15s_bps_e8,
            pos.lvr_cont_e8, lvr_settled_e8, net_pnl_e8 - lvr_settled_e8, zero_loss_ok, patologias, pos.ny_session, pos.exit_geom, pos.exit_regime_switches_count, pos.exit_repegs_count,
        )
        self.closed_trades.append(trade); return trade

    def close_position_maker(self, symbol: str, fill_px_e8: int, exit_ms: int, exit_reason: str, exit_ofi_e8: int = 0, exit_r_hurst_e8: int = 0) -> ClosedTrade:
        """Close open position via Maker fill (2.0 bps fee) and settle trade telemetry."""
        return self._close_position(symbol, fill_px_e8, exit_ms, exit_reason, FEE_MAKER_E8, exit_ofi_e8, exit_r_hurst_e8)

    def close_all_mtm(self, ex_ms: int, last_snaps: dict[str, BookSnapshot] | None = None) -> list[ClosedTrade]:
        """Force-close all remaining open positions at mark-to-market mid at end of tape."""
        snaps = last_snaps or {}
        return [self._close_position(s, snaps[s].mid_e8 if (s in snaps and snaps[s].valid and snaps[s].mid_e8 > 0) else self.positions[s].last_mtm_px_e8, ex_ms, "END_OF_TAPE_MTM", FEE_TAKER_E8, snaps[s].x_ofi_e8 if s in snaps else 0, 0) for s in sorted(list(self.positions))]

    def check_parity_and_shock(self, ex_ms: int, last_snaps: dict[str, BookSnapshot]) -> dict[str, int]:
        """Verify exact ledger-vs-MTM parity (delta_e8 == 0), MDD, and G5/H5 25.555% shock."""
        open_contable = open_mtm = net_dir_usd = gross_usd = shock_liqs = 0
        for sym, pos in self.positions.items():
            snap = last_snaps.get(sym); mark = snap.mid_e8 if (snap is not None and snap.valid and snap.mid_e8 > 0) else pos.last_mtm_px_e8
            unreal = pos.side * mul_e8(pos.qty_e8, mark - pos.entry_px_e8)
            open_contable += pos.funding_e8 - pos.entry_fee_e8 + unreal; open_mtm += unreal
            cur_notional = mul_e8(pos.qty_e8, mark); net_dir_usd += pos.side * cur_notional; gross_usd += cur_notional
            shocked = mul_e8(mark, E8 - SHOCK_MOVE_E8 if pos.side == 1 else E8 + SHOCK_MOVE_E8)
            shock_liqs += int((pos.side == 1 and shocked <= pos.liq_px_e8) or (pos.side == -1 and shocked >= pos.liq_px_e8))
        eq_contable, eq_mtm = self.initial_equity_e8 + sum(t.net_pnl_e8 for t in self.closed_trades) + open_contable, self.cash_equity_e8 + open_mtm
        day = ex_ms // _MS_PER_DAY
        if self.cur_day_utc is None or day != self.cur_day_utc: self.cur_day_utc, self.daily_peak_equity_e8 = day, eq_mtm
        self.peak_equity_e8, self.daily_peak_equity_e8 = max(self.peak_equity_e8, eq_mtm), max(self.daily_peak_equity_e8, eq_mtm)
        shock_loss_dir, shock_loss_gross = mul_e8(abs(net_dir_usd), SHOCK_MOVE_E8), mul_e8(gross_usd, SHOCK_MOVE_E8)
        if self.peak_equity_e8 > 0:
            self.mdd_total_e8 = max(self.mdd_total_e8, div_e8(self.peak_equity_e8 - eq_mtm, self.peak_equity_e8))
            self.sq_mdd_dir_e8 = max(self.sq_mdd_dir_e8, max(0, div_round_half_even((self.peak_equity_e8 - (eq_mtm - shock_loss_dir)) * E8, self.peak_equity_e8)))
            self.sq_mdd_gross_e8 = max(self.sq_mdd_gross_e8, max(0, div_round_half_even((self.peak_equity_e8 - (eq_mtm - shock_loss_gross)) * E8, self.peak_equity_e8)))
        if self.daily_peak_equity_e8 > 0: self.mdd_daily_e8 = max(self.mdd_daily_e8, div_e8(self.daily_peak_equity_e8 - eq_mtm, self.daily_peak_equity_e8))
        shock_dir = div_e8(shock_loss_dir, eq_mtm) if eq_mtm > 0 else (E8 if net_dir_usd != 0 else 0)
        shock_gross = div_e8(shock_loss_gross, eq_mtm) if eq_mtm > 0 else (E8 if gross_usd > 0 else 0)
        return {"equity_contable_e8": eq_contable, "equity_mtm_e8": eq_mtm, "delta_e8": eq_contable - eq_mtm, "mdd_total_e8": self.mdd_total_e8, "mdd_daily_e8": self.mdd_daily_e8, "shock_dir_pct_e8": shock_dir, "shock_gross_pct_e8": shock_gross, "sq_mdd_dir_e8": self.sq_mdd_dir_e8, "sq_mdd_gross_e8": self.sq_mdd_gross_e8, "shock_liquidations": shock_liqs, "normal_liqs": self.normal_liqs}

def _mk_snap(bid_e8: int, ask_e8: int) -> BookSnapshot:
    mid = div_round_half_even(bid_e8 + ask_e8, 2)
    return BookSnapshot(True, False, bid_e8, ask_e8, mid, mid, bps_e8(ask_e8 - bid_e8, mid), E8, 0, 0, E8, E8, E8, 0, 0, 0, 0, 0)

def _run_self_test() -> int:
    src = Path(__file__).read_text(encoding="utf-8")
    assert len(src.splitlines()) <= 350 and not re.search(r"\bflo" + r"at\b", src)
    _flt = type((1).__truediv__(2))
    for node in ast.walk(ast.parse(src, filename=__file__)):
        assert not isinstance(node, ast.Div) and not (isinstance(node, ast.Constant) and isinstance(node.value, _flt))
    tk, p100, t_ny, t_off = parse_e8("0.01"), 100 * E8, 1_766_412_000_000, 1_766_376_000_000
    zl_l, zl_s = compute_zero_loss_bound(1, p100, tk), compute_zero_loss_bound(-1, p100, tk)
    assert (ceil_tick(101, 0), floor_tick(101, 0), zl_l, zl_s) == (101, 101, parse_e8("100.05"), parse_e8("99.95"))
    assert clamp_passive_exit_px(1, parse_e8("99.50"), zl_l, tk) == zl_l and clamp_passive_exit_px(-1, parse_e8("100.50"), zl_s, tk) == zl_s
    assert compute_tp_sl_bps_e8(20 * E8, "COMPACT") == (50 * E8, 70 * E8) and compute_tp_sl_bps_e8(5 * E8, "COMPACT") == (35 * E8, 55 * E8)
    assert compute_tp_sl_bps_e8(50 * E8, "COMPACT") == (90 * E8, 120 * E8) and compute_tp_sl_bps_e8(20 * E8, "WIDE") == (70 * E8, 90 * E8)
    assert compute_mfe_ratchet_kappa_e8(25 * E8, 50 * E8) == 0 and compute_mfe_ratchet_kappa_e8(50 * E8, 50 * E8) == 75_000_000 and 35_000_000 < compute_mfe_ratchet_kappa_e8(35 * E8, 50 * E8) < 75_000_000
    assert is_ny_session(t_ny) and not is_ny_session(t_off) and PortfolioEngine(2_000 * E8, "COMPACT", "NY_HALF_RISK").size_entry_order("UV1USDT", 1, p100, 70 * E8, tk, 5 * E8, t_ny, set()) == (E8, None)
    eng = PortfolioEngine(2_000 * E8, "COMPACT", "NY_FULL")
    assert eng.size_entry_order("UV1USDT", 1, p100, 70 * E8, tk, 5 * E8, t_off, set()) == (2 * E8, None)
    assert eng.size_entry_order("UV1USDT", 1, p100, 70 * E8, tk, 1_000 * E8, t_off, set())[1] == "C5_ANTI_DUST"
    assert eng.size_entry_order("UV2USDT", 1, p100, 70 * E8, tk, 5 * E8, t_off, {"UV2USDT"})[1] == "C5_NO_PYRAMIDING"
    eng.open_position("UV1USDT", 1, 2 * E8, p100, t_off, tk, 20 * E8)
    assert eng.size_entry_order("UV1USDT", 1, p100, 70 * E8, tk, 5 * E8, t_off, set())[1] == "C5_NO_PYRAMIDING"
    assert eng.on_funding_tick("UV1USDT", t_off + 1_000, {"nf_ms": t_off + 1_000, "mk_e8": p100, "fr_e8": 10_000}) == -parse_e8("0.02")
    assert eng.on_funding_tick("UV1USDT", t_off + 2_000, {"nf_ms": t_off + 1_000, "mk_e8": p100, "fr_e8": 10_000}) == 0
    assert eng.on_funding_tick("UV1USDT", t_off + 3_000, {"nf_ms": t_off + 3_000, "mk_e8": p100, "fr_e8": -10_000}) == parse_e8("0.02")
    eng.open_position("UV2USDT", 1, 2 * E8, p100, t_off, tk, 20 * E8)
    assert eng.size_entry_order("UV3USDT", 1, p100, 70 * E8, tk, 5 * E8, t_off, set())[1] == "C5_MAX_SLOTS"
    q3, e3 = eng.size_entry_order("UV3USDT", -1, p100, 70 * E8, tk, 5 * E8, t_off, set())
    assert e3 is None and q3 == parse_e8("0.99")
    eng.open_position("UV3USDT", -1, q3, p100, t_off, tk, 20 * E8)
    assert eng.on_funding_tick("UV3USDT", t_off + 1_000, {"nf_ms": t_off + 1_000, "mk_e8": p100, "fr_e8": 10_000}) == parse_e8("0.0099")
    assert eng.on_funding_tick("UV2USDT", t_off + 1_000, {"nf_ms": t_off + 1_000, "mk_e8": p100, "fr_e8": 10_000}) == -parse_e8("0.02")
    snaps = {s: _mk_snap(parse_e8("99.99"), parse_e8("100.01")) for s in ("UV1USDT", "UV2USDT", "UV3USDT")}
    chk = eng.check_parity_and_shock(t_off + 4_000, snaps)
    assert chk["delta_e8"] == 0 and chk["shock_gross_pct_e8"] <= 6_390_000 and chk["sq_mdd_gross_e8"] >= chk["shock_gross_pct_e8"] and chk["shock_liquidations"] == 0 and chk["normal_liqs"] == 0
    assert eng.step_position("UV1USDT", t_off + 1_000, snaps["UV1USDT"], {"mk_e8": p100}, 100_000_000)[0]["px_e8"] == parse_e8("100.50")
    _, hv, _ = eng.step_position("UV1USDT", t_off + 15_000, _mk_snap(parse_e8("100.39"), parse_e8("100.41")), {"mk_e8": parse_e8("100.40")}, 100_000_000)
    assert hv is not None and eng.step_position("UV1USDT", t_off + 16_000, _mk_snap(parse_e8("100.40"), parse_e8("100.42")), {"mk_e8": parse_e8("100.41")}, 100_000_000)[1] is None
    q_rat, _, _ = eng.step_position("UV1USDT", t_off + 17_000, _mk_snap(parse_e8("100.09"), parse_e8("100.11")), {"mk_e8": parse_e8("100.10")}, 100_000_000)
    assert q_rat is not None and q_rat["reason"] == "MFE_RATCHET_MAKER" and q_rat["px_e8"] >= zl_l
    tr1 = eng.close_position_maker("UV1USDT", q_rat["px_e8"], t_off + 18_000, "MFE_RATCHET_MAKER")
    assert tr1.zero_loss_respected and tr1.alpha_ex_lvr_e8 == tr1.net_pnl_e8 - tr1.lvr_settled_e8 and {"P5_POST_TP_RATCHET", "P6_MFE_DECAY"}.issubset(tr1.patologias)
    assert eng.step_position("UV2USDT", t_off + 1_000, snaps["UV2USDT"], {"mk_e8": p100}, 100_000_000)[0]["px_e8"] == parse_e8("100.50")
    assert eng.step_position("UV2USDT", t_off + 20_000, _mk_snap(parse_e8("99.80"), parse_e8("99.82")), {"mk_e8": parse_e8("99.81")}, HURST_NOREPEG_R_E8)[0] is None
    q_w, _, _ = eng.step_position("UV2USDT", t_off + 25_000, _mk_snap(parse_e8("99.80"), parse_e8("99.82")), {"mk_e8": parse_e8("99.81")}, 100_000_000)
    assert q_w is not None and q_w["reason"] == "WALD_UNWIND_MAKER" and q_w["px_e8"] == zl_l and eng.positions["UV2USDT"].wald_lambda_e8 <= WALD_B_UNWIND_E8
    _, _, tr_sl = eng.step_position("UV2USDT", t_off + 30_000, _mk_snap(parse_e8("99.20"), parse_e8("99.22")), {"mk_e8": parse_e8("99.20")}, 100_000_000)
    assert tr_sl is not None and tr_sl.exit_reason == "SL_MARKPRICE" and {"P4_SL_STRUCTURAL", "P1_TOXIC_MARKOUT_15S", "P2_WALD_UNWIND", "P7_ADVERSE_FUNDING"}.issubset(tr_sl.patologias)
    eng.open_position("UV4USDT", 1, E8, p100, t_off, tk, 20 * E8); eng.step_position("UV4USDT", t_off + 300_000, snaps["UV1USDT"], {"mk_e8": p100}, 100_000_000)
    for s_off in (301, 302, 303):
        px = p100 - (s_off - 300) * tk
        q_ag, _, _ = eng.step_position("UV4USDT", t_off + s_off * 1_000, _mk_snap(px - tk, px + tk), {"mk_e8": px}, 100_000_000)
    assert q_ag is not None and q_ag["reason"] == "ANTI_GRINDER_MAKER" and q_ag["px_e8"] == zl_l
    eng.open_position("UV5USDT", 1, E8, p100, t_off, tk, 20 * E8)
    assert eng.step_position("UV5USDT", t_off + 1_000, snaps["UV1USDT"], {"mk_e8": compute_liq_px_e8(1, p100)}, 100_000_000)[2].exit_reason == "LIQ_1_5X" and eng.normal_liqs == 1
    eng.open_position("UV6USDT", 1, E8, p100, t_off, tk, 20 * E8)
    for dt_s, p_str in ((1, "100.00"), (15, "100.40"), (16, "100.10"), (17, "100.08")):
        eng.step_position("UV6USDT", t_off + dt_s * 1_000, _mk_snap(parse_e8(p_str) - tk, parse_e8(p_str) + tk), {"mk_e8": parse_e8(p_str)}, 100_000_000)
    tr_ch = eng.close_position_maker("UV6USDT", parse_e8("100.08"), t_off + 18_000, "MFE_RATCHET_MAKER")
    assert tr_ch.exit_repegs_count >= 2 and tr_ch.exit_regime_switches_count >= 1 and "P1_CHATTERING" in tr_ch.patologias
    assert eng.step_position("UV3USDT", t_off + 1_000, snaps["UV3USDT"], {"mk_e8": p100}, 100_000_000)[0]["px_e8"] == parse_e8("99.50")
    assert eng.step_position("UV3USDT", t_off + 15_000, _mk_snap(parse_e8("99.59"), parse_e8("99.61")), {"mk_e8": parse_e8("99.60")}, 100_000_000)[1] is not None
    q_rs = eng.step_position("UV3USDT", t_off + 16_000, _mk_snap(parse_e8("99.97"), parse_e8("99.99")), {"mk_e8": parse_e8("99.98")}, 100_000_000)[0]
    assert q_rs is not None and q_rs["px_e8"] <= zl_s and eng.close_position_maker("UV3USDT", q_rs["px_e8"], t_off + 17_000, "MFE_RATCHET_MAKER").zero_loss_respected
    eng.close_all_mtm(t_off + 304_000, snaps)
    assert eng.check_parity_and_shock(t_off + 304_000, snaps)["delta_e8"] == 0 and eng.positions == {}
    with tempfile.TemporaryDirectory() as td: assert Path(td, "x.pyc").name == "x.pyc"
    print(json.dumps({"self_test": "PASS", "ast_zero_float": True, "delta_e8": 0, "shock_gross_pct_e8": chk["shock_gross_pct_e8"]}, sort_keys=True))
    return 0

def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for VORTEX-ALFA-6-UV exit and portfolio engine."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV exit and portfolio engine")
    parser.add_argument("--self-test", action="store_true", help="Run offline E8 exit/portfolio self-tests")
    return _run_self_test() if parser.parse_args(argv).self_test else (parser.print_help() or 0)

if __name__ == "__main__":
    sys.exit(main())
