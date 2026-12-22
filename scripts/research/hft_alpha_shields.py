#!/usr/bin/env python3
"""Causal E8 Layer 0-3 alpha shields, Hawkes/VPIN estimators, and Arm-and-Fire engine."""

from __future__ import annotations

import argparse, ast, json, re, sys, tempfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_fifo_book import BookSnapshot, FifoOrder  # noqa: E402
from hft_uv_selector import compute_basis_bps_e8, compute_tick_bps_e8  # noqa: E402
from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, parse_e8  # noqa: E402

MAX_TICK_BPS_E8, MAX_WALK_BPS_E8, MIN_DEPTH_10BPS_E8 = 150_000_000, 500_000_000, 1_000 * E8
MAX_BASIS_BPS_E8, ADVERSE_FR_E8, FRICTION_BARRIER_BPS_E8 = 10_000_000_000, 100_000, 3_500_000_000
BV_PI_HALF_E8, JUMP_VETO_E8 = 157_079_633, 35_000_000
HURST_ARM_MAX_R_E8, HURST_ABORT_R_E8, HURST_NOREPEG_R_E8 = 195_884_070, 197_246_540, 200_000_000
MACRO_6H_VETO_BPS_E8, ANCHOR_OFI_VETO_E8 = 60_000_000_000, 50_000_000
DELTA_ARM_MS, ARM_Z_RETENTION_E8, TTL_MS = 1_200, 85_000_000, 3_800
LAMBDA_CRIT_E8, MICRO_DRIFT_TICKS_E8 = 300_000_000, 75_000_000
HAWKES_DECAY_20MS_E8: int = 98_019_867
ENTRY_PROFILES: dict[str, int] = {"TIGHT": 250_000_000, "MODERATE": 200_000_000}
ENTRY_QUEUE_ABORT_RATIOS: dict[str, int] = {"TIGHT": 15_000_000, "MODERATE": 20_000_000}
_EMA_ALPHA_E8, _TFI_WINDOW_MS, _VPIN_BUCKET_USD_E8, _VPIN_WINDOW = 20_000_000, 15_000, 2_000 * E8, 20
_HOUR_MS, _MACRO_LOOKBACK_MS = 3_600_000, 6 * 3_600_000


def _isqrt(n: int) -> int:
    """Exact integer floor square root without importing math."""
    if n < 0: raise ValueError("Square root requires non-negative integer")
    if n < 2: return n
    x = 1 << ((n.bit_length() + 1) >> 1)
    while (y := (x + n // x) >> 1) < x: x = y
    return x


def pow_e8(base_e8: int, exp: int) -> int:
    """Integer exponentiation by squaring in E8 fixed-point arithmetic."""
    if exp < 0: raise ValueError(f"Negative exponent not supported: {exp}")
    if exp <= 1: return E8 if exp == 0 else base_e8
    res, cur, rem = E8, base_e8, exp
    while rem > 0:
        if rem & 1: res = mul_e8(res, cur)
        rem >>= 1
        if rem > 0: cur = mul_e8(cur, cur)
    return res


def compute_rv_bv_jump_e8(prices_1s_e8: list[int]) -> tuple[int, int, int, int]:
    """Compute exact E8 (rv_e8, bv_e8, sigma_bv_bps_e8, jump_ratio_e8) from 1s prices."""
    rets = [bps_e8(prices_1s_e8[k] - prices_1s_e8[k - 1], prices_1s_e8[k - 1]) for k in range(1, len(prices_1s_e8)) if prices_1s_e8[k - 1] > 0]
    rv_e8 = sum(div_round_half_even(r * r, E8) for r in rets)
    if len(prices_1s_e8) < 3 or len(rets) < 2:
        return rv_e8, rv_e8, _isqrt(max(0, rv_e8) * E8), 0
    bv_e8 = mul_e8(BV_PI_HALF_E8, sum(div_round_half_even(abs(rets[k]) * abs(rets[k - 1]), E8) for k in range(1, len(rets))))
    return rv_e8, bv_e8, _isqrt(max(0, bv_e8) * E8), div_e8(max(0, rv_e8 - bv_e8), max(rv_e8, 1))


def compute_hurst_ratio_e8(prices_1s_e8: list[int]) -> int:
    """Compute 2s-to-1s variance ratio VR(2) in E8 as a causal Hurst regime proxy."""
    if len(prices_1s_e8) < 4: return HURST_NOREPEG_R_E8
    r1 = [bps_e8(prices_1s_e8[i] - prices_1s_e8[i - 1], prices_1s_e8[i - 1]) for i in range(1, len(prices_1s_e8)) if prices_1s_e8[i - 1] > 0]
    r2 = [bps_e8(prices_1s_e8[i] - prices_1s_e8[i - 2], prices_1s_e8[i - 2]) for i in range(2, len(prices_1s_e8)) if prices_1s_e8[i - 2] > 0]
    if not r1 or not r2: return HURST_NOREPEG_R_E8
    v1, v2 = sum((r * r) // E8 for r in r1) // len(r1), sum((r * r) // E8 for r in r2) // len(r2)
    return HURST_NOREPEG_R_E8 if v1 <= 0 else div_e8(v2, v1)


def check_layer0_live(snap: BookSnapshot, tick_size_e8: int, tk_state: dict[str, int], side: int, expected_move_bps_e8: int) -> str | None:
    """Enforce Layer 0 book validity, tick, walk, depth, basis, funding, and friction gates."""
    if side not in (1, -1): raise ValueError(f"side must be 1 or -1, got {side}")
    if not snap.valid or snap.crossed or snap.mid_e8 <= 0 or snap.best_bid_e8 <= 0 or snap.best_ask_e8 <= snap.best_bid_e8: return "C0_BOOK_INVALID"
    if tick_size_e8 <= 0 or compute_tick_bps_e8(tick_size_e8, snap.mid_e8) > MAX_TICK_BPS_E8: return "C0_TICK_BPS"
    if snap.walk_ask_bps_e8 is None or snap.walk_bid_bps_e8 is None or max(snap.walk_ask_bps_e8, snap.walk_bid_bps_e8) > MAX_WALK_BPS_E8: return "C0_WALK_BOOK"
    if snap.min_depth_10bps_usd_e8 < MIN_DEPTH_10BPS_E8: return "C0_MIN_DEPTH"
    mk_e8, ix_e8 = tk_state.get("mk_e8"), tk_state.get("ix_e8")
    if mk_e8 is not None and ix_e8 is not None and mk_e8 > 0 and ix_e8 > 0 and abs(compute_basis_bps_e8(mk_e8, ix_e8)) > MAX_BASIS_BPS_E8: return "C0_BASIS_EXTREME"
    fr_e8, fi_h = tk_state.get("fr_e8") or 0, tk_state.get("fi_h")
    if side * fr_e8 >= ADVERSE_FR_E8 or (fi_h == 1 and side * fr_e8 > 0): return "C0_ADVERSE_FUNDING"
    return "C0_FRICTION_BARRIER" if expected_move_bps_e8 < FRICTION_BARRIER_BPS_E8 else None


def evaluate_early_abort(
    side: int, order_px_e8: int, micro_e8: int, tick_size_e8: int, r_hurst_e8: int,
    q_init_e8: int, q_rem_e8: int, hawkes_opp_e8: int, age_ms: int,
    queue_abort_ratio_e8: int = 20_000_000,
) -> str | None:
    """Evaluate Layer 3 early-abort triggers on resting FIFO orders."""
    if age_ms >= TTL_MS: return "C3_TTL_EXPIRED"
    if r_hurst_e8 > HURST_ABORT_R_E8: return "C3_ABORT_HURST_REGIME"
    if q_init_e8 > 0 and q_rem_e8 < mul_e8(queue_abort_ratio_e8, q_init_e8) and hawkes_opp_e8 > LAMBDA_CRIT_E8: return "C3_ABORT_MOALLEMI_HAWKES"
    if tick_size_e8 > 0 and side * (order_px_e8 - micro_e8) > mul_e8(MICRO_DRIFT_TICKS_E8, tick_size_e8): return "C3_ABORT_MICRO_DRIFT"
    return None


def can_repeg(r_hurst_e8: int) -> bool: return r_hurst_e8 < HURST_NOREPEG_R_E8
def markout_bps_e8(side: int, fill_px_e8: int, future_micro_e8: int) -> int: return side * bps_e8(future_micro_e8 - fill_px_e8, fill_px_e8) if fill_px_e8 > 0 else 0


@dataclass(slots=True)
class EntrySignal:
    symbol: str; side: int; quote_px_e8: int; ts_ms: int; z_e8: int; dp_e8: int
    r_hurst_e8: int; jump_ratio_e8: int; sigma_bv_bps_e8: int
    x_ofi_e8: int; x_tfi_e8: int; x_geom_e8: int; vpin_e8: int; is_penny_jump: bool; micro_e8: int


@dataclass(slots=True)
class ShieldVeto:
    symbol: str; ts_ms: int; shield_code: str; side: int; ref_micro_e8: int; z_e8: int; r_hurst_e8: int; jump_ratio_e8: int


class AlphaShieldEngine:
    """Stateful causal E8 engine implementing Layers 0-3 shields and Arm-and-Fire."""

    def __init__(self, symbol: str, tick_size_e8: int, entry_profile: str = "MODERATE", bootstrap_klines: list[dict[str, Any]] | None = None) -> None:
        if entry_profile not in ENTRY_PROFILES: raise ValueError(f"Invalid entry_profile: {entry_profile!r}")
        self.symbol, self.tick_size_e8, self.entry_profile = symbol, tick_size_e8, entry_profile
        self.z_thresh_e8, self.queue_abort_ratio_e8 = ENTRY_PROFILES[entry_profile], ENTRY_QUEUE_ABORT_RATIOS[entry_profile]
        self.tk_state: dict[str, int] = {}
        self.mu_t_e8: int | None = None
        self._last_hawkes_ms: int | None = None
        self._last_tape_hour: int | None = None
        self.hawkes_buy_e8 = self.hawkes_sell_e8 = self._tfi_signed_e8 = self._tfi_total_e8 = 0
        self._vpin_cur_buy_e8 = self._vpin_cur_sell_e8 = self.vpin_e8 = self.x_tfi_e8 = 0
        self._tfi_trades: deque[tuple[int, int, int]] = deque()
        self._vpin_buckets: deque[int] = deque(maxlen=_VPIN_WINDOW)
        self._bars_1s: deque[tuple[int, int]] = deque(maxlen=61)
        self._micro_hist: deque[int] = deque(maxlen=3)
        self._anchors_6h: deque[tuple[int, int]] = deque(maxlen=48)
        for kl in sorted((bootstrap_klines or ()), key=lambda k: int(k["ts_ms"])):
            px = kl.get("c_e8") if kl.get("c_e8") is not None else kl.get("o_e8")
            if px is not None and int(px) > 0: self._anchors_6h.append((int(kl["ts_ms"]), int(px)))
        self.last_r_hurst_e8, self._arm_side, self._arm_ts_ms = HURST_NOREPEG_R_E8, 0, 0
        self.last_rv_e8 = self.last_bv_e8 = self.last_sigma_bv_bps_e8 = self.last_jump_ratio_e8 = 0
        self._counts: dict[str, int] = {"books_seen": 0, "trades_seen": 0, "tickers_seen": 0, "arms_count": 0, "signals_fired": 0, "vetoes_total": 0}
        self._veto_codes: dict[str, int] = {}

    def on_ticker(self, tk_state: dict[str, int]) -> None:
        self._counts["tickers_seen"] += 1
        for k, v in tk_state.items():
            if v is not None and not isinstance(v, bool) and isinstance(v, int): self.tk_state[k] = v

    def _decay_hawkes(self, now_ms: int) -> None:
        if self._last_hawkes_ms is None:
            self._last_hawkes_ms = now_ms
        elif (steps := max(0, (now_ms - self._last_hawkes_ms) // 20)) > 0:
            decay = pow_e8(HAWKES_DECAY_20MS_E8, steps)
            self.hawkes_buy_e8, self.hawkes_sell_e8 = mul_e8(self.hawkes_buy_e8, decay), mul_e8(self.hawkes_sell_e8, decay)
            self._last_hawkes_ms += steps * 20

    def _prune_tfi(self, now_ms: int) -> int:
        cutoff = now_ms - _TFI_WINDOW_MS
        while self._tfi_trades and self._tfi_trades[0][0] < cutoff:
            _, s_usd, t_usd = self._tfi_trades.popleft()
            self._tfi_signed_e8, self._tfi_total_e8 = self._tfi_signed_e8 - s_usd, self._tfi_total_e8 - t_usd
        self.x_tfi_e8 = div_e8(self._tfi_signed_e8, self._tfi_total_e8) if self._tfi_total_e8 > 0 else 0
        return self.x_tfi_e8

    def on_trade(self, ex_ms: int, px_e8: int, qty_e8: int, trade_side: int) -> None:
        """Update 15s X_TFI, $2,000 volume-bucket VPIN (20 buckets), and 20ms Hawkes."""
        if px_e8 <= 0 or qty_e8 <= 0 or trade_side == 0: return
        self._counts["trades_seen"] += 1
        tside, usd_e8 = (1 if trade_side > 0 else -1), mul_e8(px_e8, qty_e8)
        self._tfi_trades.append((ex_ms, tside * usd_e8, usd_e8))
        self._tfi_signed_e8, self._tfi_total_e8 = self._tfi_signed_e8 + tside * usd_e8, self._tfi_total_e8 + usd_e8
        self._prune_tfi(ex_ms)
        rem = usd_e8
        while rem > 0:
            take = min(rem, _VPIN_BUCKET_USD_E8 - (self._vpin_cur_buy_e8 + self._vpin_cur_sell_e8))
            self._vpin_cur_buy_e8, self._vpin_cur_sell_e8 = (self._vpin_cur_buy_e8 + take, self._vpin_cur_sell_e8) if tside > 0 else (self._vpin_cur_buy_e8, self._vpin_cur_sell_e8 + take)
            rem -= take
            if self._vpin_cur_buy_e8 + self._vpin_cur_sell_e8 >= _VPIN_BUCKET_USD_E8:
                self._vpin_buckets.append(abs(self._vpin_cur_buy_e8 - self._vpin_cur_sell_e8))
                self._vpin_cur_buy_e8 = self._vpin_cur_sell_e8 = 0
        if self._vpin_buckets: self.vpin_e8 = div_e8(sum(self._vpin_buckets), len(self._vpin_buckets) * _VPIN_BUCKET_USD_E8)
        self._decay_hawkes(ex_ms)
        self.hawkes_buy_e8, self.hawkes_sell_e8 = (self.hawkes_buy_e8 + E8, self.hawkes_sell_e8) if tside > 0 else (self.hawkes_buy_e8, self.hawkes_sell_e8 + E8)

    def _veto(self, ts_ms: int, code: str, side: int, micro_e8: int, z_e8: int) -> tuple[None, ShieldVeto]:
        self._arm_side = self._arm_ts_ms = 0
        self._counts["vetoes_total"] += 1
        self._veto_codes[code] = self._veto_codes.get(code, 0) + 1
        return None, ShieldVeto(self.symbol, ts_ms, code, side, micro_e8, z_e8, self.last_r_hurst_e8, self.last_jump_ratio_e8)

    def _check_shields(self, ex_ms: int, snap: BookSnapshot, eff_tk: dict[str, int], side: int, dp_e8: int, anchor_ofi_e8: int, hurst_limit: int) -> str | None:
        if (c0 := check_layer0_live(snap, self.tick_size_e8, eff_tk, side, self.last_sigma_bv_bps_e8)) is not None:
            if c0 == "C0_FRICTION_BARRIER" and self.last_jump_ratio_e8 > JUMP_VETO_E8 and _isqrt(max(0, self.last_rv_e8) * E8) >= FRICTION_BARRIER_BPS_E8: return "C1_JUMP_RATIO"
            return c0
        if self.last_jump_ratio_e8 > JUMP_VETO_E8: return "C1_JUMP_RATIO"
        if side * dp_e8 <= 0: return "C2_Z_DP_MISMATCH"
        target_ms = ex_ms - _MACRO_LOOKBACK_MS
        ret_6h = next((bps_e8(snap.micro_e8 - a_px, a_px) for a_ts, a_px in reversed(self._anchors_6h) if a_ts <= target_ms and a_px > 0), 0)
        if abs(ret_6h) >= MACRO_6H_VETO_BPS_E8 and side * ret_6h < 0: return "C2_MACRO_DRIFT"
        if side * anchor_ofi_e8 < -ANCHOR_OFI_VETO_E8: return "C2_ANCHOR_OFI"
        return "C2_HURST_REGIME" if self.last_r_hurst_e8 > hurst_limit else None

    def on_book(self, ex_ms: int, snap: BookSnapshot, tk_state: dict[str, int], anchor_ofi_e8: int = 0) -> tuple[EntrySignal | None, ShieldVeto | None]:
        """Update L2 estimators, run Layers 0-2 shields, and execute Arm-and-Fire."""
        self._counts["books_seen"] += 1
        if not snap.valid or snap.crossed or snap.mid_e8 <= 0 or snap.micro_e8 <= 0: return self._veto(ex_ms, "C0_BOOK_INVALID", 0, snap.micro_e8, 0)
        sec, hour = ex_ms // 1_000, ex_ms // _HOUR_MS
        if not self._bars_1s or sec > self._bars_1s[-1][0]: self._bars_1s.append((sec, snap.micro_e8))
        elif sec == self._bars_1s[-1][0]: self._bars_1s[-1] = (sec, snap.micro_e8)
        if (self._last_tape_hour is None or hour > self._last_tape_hour) and (not self._anchors_6h or ex_ms > self._anchors_6h[-1][0]):
            self._anchors_6h.append((ex_ms, snap.micro_e8)); self._last_tape_hour = hour
        prices = [px for _, px in self._bars_1s]
        self.last_rv_e8, self.last_bv_e8, self.last_sigma_bv_bps_e8, self.last_jump_ratio_e8 = compute_rv_bv_jump_e8(prices)
        self.last_r_hurst_e8 = compute_hurst_ratio_e8(prices)
        self.mu_t_e8 = snap.micro_e8 if self.mu_t_e8 is None else self.mu_t_e8 + mul_e8(_EMA_ALPHA_E8, snap.micro_e8 - self.mu_t_e8)
        dp_e8 = self.mu_t_e8 - snap.micro_e8
        self._micro_hist.append(snap.micro_e8)
        d2_s = (self._micro_hist[2] - 2 * self._micro_hist[1] + self._micro_hist[0]) if len(self._micro_hist) == 3 else 0
        x_tfi_e8 = self._prune_tfi(ex_ms)
        z_e8 = mul_e8(snap.x_ofi_e8 + x_tfi_e8 + snap.x_geom_e8, max(0, E8 - self.vpin_e8))
        eff_tk = {k: v for k, v in self.tk_state.items() if v is not None}
        if tk_state: eff_tk.update({k: v for k, v in tk_state.items() if v is not None})
        if self._arm_side != 0 and (ex_ms - self._arm_ts_ms > DELTA_ARM_MS or self._arm_side * z_e8 <= 0): self._arm_side = self._arm_ts_ms = 0
        if self._arm_side == 0:
            if abs(z_e8) < self.z_thresh_e8: return None, None
            side = 1 if z_e8 > 0 else -1
            if (code := self._check_shields(ex_ms, snap, eff_tk, side, dp_e8, anchor_ofi_e8, HURST_ARM_MAX_R_E8)) is not None: return self._veto(ex_ms, code, side, snap.micro_e8, z_e8)
            self._arm_side, self._arm_ts_ms = side, ex_ms
            self._counts["arms_count"] += 1
        else:
            side = self._arm_side
            if (code := self._check_shields(ex_ms, snap, eff_tk, side, dp_e8, anchor_ofi_e8, HURST_ABORT_R_E8)) is not None: return self._veto(ex_ms, code, side, snap.micro_e8, z_e8)
        if len(self._micro_hist) < 3 or side * d2_s < 0 or side * z_e8 < mul_e8(ARM_Z_RETENTION_E8, self.z_thresh_e8) or side * (snap.x_ofi_e8 + x_tfi_e8) < 0:
            return None, None
        self._arm_side = self._arm_ts_ms = 0; self._counts["signals_fired"] += 1
        is_pj = snap.spread_ticks_e8 > E8 and (snap.best_ask_e8 - snap.best_bid_e8) > self.tick_size_e8
        quote_px_e8 = (snap.best_bid_e8 + self.tick_size_e8 if is_pj else snap.best_bid_e8) if side == 1 else (snap.best_ask_e8 - self.tick_size_e8 if is_pj else snap.best_ask_e8)
        return EntrySignal(self.symbol, side, quote_px_e8, ex_ms, z_e8, dp_e8, self.last_r_hurst_e8, self.last_jump_ratio_e8, self.last_sigma_bv_bps_e8, snap.x_ofi_e8, x_tfi_e8, snap.x_geom_e8, self.vpin_e8, is_pj, snap.micro_e8), None

    def check_order_abort(self, order: FifoOrder, now_ms: int, snap: BookSnapshot) -> str | None:
        """Check Layer 3 early-abort criteria on a live PENDING_SUBMIT or RESTING FifoOrder."""
        if order.state not in ("PENDING_SUBMIT", "RESTING") or order.cancel_active_ms is not None: return None
        self._decay_hawkes(now_ms)
        hawkes_opp = self.hawkes_sell_e8 if order.side == 1 else self.hawkes_buy_e8
        micro = snap.micro_e8 if (snap.valid and not snap.crossed and snap.micro_e8 > 0) else order.px_e8
        return evaluate_early_abort(order.side, order.px_e8, micro, self.tick_size_e8, self.last_r_hurst_e8 if len(self._bars_1s) >= 4 else 0, order.queue_initial_qty_e8, order.queue_ahead_qty_e8, hawkes_opp, now_ms - order.sent_ms, self.queue_abort_ratio_e8)

    def get_diagnostics(self) -> dict[str, int]:
        return {**self._counts, "armed": 1 if self._arm_side != 0 else 0, "r_hurst_e8": self.last_r_hurst_e8, "jump_ratio_e8": self.last_jump_ratio_e8, "sigma_bv_bps_e8": self.last_sigma_bv_bps_e8, "vpin_e8": self.vpin_e8, "x_tfi_e8": self.x_tfi_e8, "hawkes_buy_e8": self.hawkes_buy_e8, "hawkes_sell_e8": self.hawkes_sell_e8, "mu_t_e8": self.mu_t_e8 or 0, **{f"veto_{k.lower()}": v for k, v in sorted(self._veto_codes.items())}}


def _mk_snap(bid_e8: int, ask_e8: int, tick_e8: int, *, valid: bool = True, walk_a: int | None = 100_000_000, walk_b: int | None = 100_000_000, depth: int = 2_000 * E8, x_ofi: int = 0, x_geom: int = 0) -> BookSnapshot:
    mid = div_round_half_even(bid_e8 + ask_e8, 2)
    return BookSnapshot(valid, False, bid_e8, ask_e8, mid, mid, bps_e8(ask_e8 - bid_e8, mid) if mid > 0 else 0, div_e8(ask_e8 - bid_e8, tick_e8) if tick_e8 > 0 else 0, walk_a, walk_b, depth, depth, depth, x_ofi, x_ofi, x_ofi, x_ofi, x_geom)


def _run_self_test() -> int:
    src = Path(__file__).read_text(encoding="utf-8")
    assert len(src.splitlines()) <= 350 and not re.search(r"\bflo" + r"at\b", src.lower())
    _flt, imports = type((1).__truediv__(2)), set()
    for node in ast.walk(ast.parse(src, filename=__file__)):
        if isinstance(node, ast.Import): imports.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module: imports.add(node.module.split(".")[0])
        assert not isinstance(node, ast.Div) and not (isinstance(node, ast.Constant) and isinstance(node.value, _flt))
    assert not (imports & {"math", "numpy", "pandas", "scipy", "statistics"}) and pow_e8(E8, 0) == E8 and pow_e8(2 * E8, 3) == 8 * E8
    assert compute_rv_bv_jump_e8([100 * E8, 101 * E8])[3] == 0 and compute_rv_bv_jump_e8([100 * E8, 100 * E8, 100 * E8, 110 * E8])[3] == E8
    osc = [parse_e8("100") if i % 2 == 0 else parse_e8("100.3") for i in range(10)]
    assert compute_rv_bv_jump_e8(osc)[3] <= JUMP_VETO_E8 and compute_rv_bv_jump_e8(osc)[2] >= FRICTION_BARRIER_BPS_E8
    assert compute_hurst_ratio_e8(osc) <= HURST_ARM_MAX_R_E8 and compute_hurst_ratio_e8([100 * E8, 101 * E8, 102 * E8, 103 * E8]) > HURST_ABORT_R_E8 and compute_hurst_ratio_e8([100 * E8] * 4) == HURST_NOREPEG_R_E8
    assert can_repeg(HURST_NOREPEG_R_E8 - 1) and not can_repeg(HURST_NOREPEG_R_E8) and markout_bps_e8(-1, 100 * E8, 99 * E8) == 100 * E8
    tk0, t0 = parse_e8("0.01"), 1_766_400_000_000
    good_tk, base = {"ix_e8": 100 * E8, "mk_e8": 100 * E8, "fr_e8": 0, "fi_h": 8}, _mk_snap(parse_e8("99.99"), parse_e8("100.01"), tk0)
    for args, code in (((_mk_snap(100 * E8, 101 * E8, tk0, valid=False), tk0, good_tk, 1, 50 * E8), "C0_BOOK_INVALID"), ((base, parse_e8("0.02"), good_tk, 1, 50 * E8), "C0_TICK_BPS"), ((_mk_snap(99 * E8, 101 * E8, tk0, walk_a=600_000_000), tk0, good_tk, 1, 50 * E8), "C0_WALK_BOOK"), ((_mk_snap(99 * E8, 101 * E8, tk0, depth=500 * E8), tk0, good_tk, 1, 50 * E8), "C0_MIN_DEPTH"), ((base, tk0, {"ix_e8": 100 * E8, "mk_e8": 102 * E8}, 1, 50 * E8), "C0_BASIS_EXTREME"), ((base, tk0, {"fr_e8": ADVERSE_FR_E8, "fi_h": 8}, 1, 50 * E8), "C0_ADVERSE_FUNDING"), ((base, tk0, {"fr_e8": -10_000, "fi_h": 1}, -1, 50 * E8), "C0_ADVERSE_FUNDING"), ((base, tk0, good_tk, 1, 30 * E8), "C0_FRICTION_BARRIER"), ((base, tk0, good_tk, 1, 40 * E8), None)):
        assert check_layer0_live(*args) == code
    eng = AlphaShieldEngine("UV1USDT", tk0, "MODERATE", [{"ts_ms": t0 - _MACRO_LOOKBACK_MS, "c_e8": parse_e8("90")}])
    eng.on_ticker(good_tk)
    for k, px in enumerate(osc[:8]): assert eng.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), {}) == (None, None)
    dip = t0 + 8_000
    assert eng.on_book(dip, _mk_snap(parse_e8("99.5"), parse_e8("99.52"), tk0, x_ofi=-150_000_000, x_geom=-50_000_000), {})[1].shield_code == "C2_Z_DP_MISMATCH"
    assert eng.on_book(dip + 100, _mk_snap(parse_e8("99.5"), parse_e8("99.52"), tk0, x_ofi=150_000_000, x_geom=50_000_000), {}, -60_000_000)[1].shield_code == "C2_ANCHOR_OFI"
    assert eng.on_book(dip + 1_100, _mk_snap(parse_e8("105.0"), parse_e8("105.02"), tk0, x_ofi=-150_000_000, x_geom=-50_000_000), {})[1].shield_code == "C1_JUMP_RATIO"
    eng2 = AlphaShieldEngine("UV1USDT", tk0, "TIGHT", [{"ts_ms": t0 - _MACRO_LOOKBACK_MS, "c_e8": parse_e8("115")}])
    for k, px in enumerate(osc[:8]): eng2.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), good_tk)
    assert eng2.on_book(dip, _mk_snap(parse_e8("99.5"), parse_e8("99.52"), tk0, x_ofi=200_000_000, x_geom=50_000_000), good_tk)[1].shield_code == "C2_MACRO_DRIFT"
    eng_h = AlphaShieldEngine("ANCHOR0USDT", tk0, "MODERATE")
    for k in range(6):
        p = parse_e8("100") + k * parse_e8("0.5")
        vh = eng_h.on_book(t0 + k * 1_000, _mk_snap(p - tk0, p + tk0, tk0, x_ofi=-150_000_000 if k == 5 else 0, x_geom=-50_000_000 if k == 5 else 0), good_tk)[1]
    assert vh is not None and vh.shield_code == "C2_HURST_REGIME"
    eng_af = AlphaShieldEngine("UV1USDT", tk0, "MODERATE")
    for k, px in enumerate(osc): eng_af.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), good_tk)
    assert eng_af.on_book(t0 + 10_000, _mk_snap(parse_e8("100.14"), parse_e8("100.16"), tk0), good_tk) == (None, None)
    assert eng_af.on_book(t0 + 10_100, _mk_snap(parse_e8("99.89"), parse_e8("99.91"), tk0, x_ofi=150_000_000, x_geom=50_000_000), good_tk) == (None, None)
    assert eng_af.get_diagnostics()["armed"] == 1
    sig, veto = eng_af.on_book(t0 + 10_500, _mk_snap(parse_e8("99.84"), parse_e8("99.87"), tk0, x_ofi=140_000_000, x_geom=40_000_000), good_tk)
    assert veto is None and sig is not None and sig.side == 1 and sig.is_penny_jump and sig.quote_px_e8 == parse_e8("99.85")
    for j in range(4): eng_af.on_trade(t0 + 10_520 + j * 5, parse_e8("99.85"), 10 * E8, -1)
    ord_r = FifoOrder("O1", "UV1USDT", 1, parse_e8("99.85"), E8, t0 + 10_500, t0 + 10_525, t0 + 14_300, "RESTING", queue_initial_qty_e8=10 * E8, queue_ahead_qty_e8=parse_e8("1.9"))
    assert eng_af.check_order_abort(ord_r, t0 + 10_550, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk0)) == "C3_ABORT_MOALLEMI_HAWKES"
    assert evaluate_early_abort(1, 100 * E8, 100 * E8, tk0, E8, 10 * E8, 2 * E8, LAMBDA_CRIT_E8 + 1, 100, ENTRY_QUEUE_ABORT_RATIOS["MODERATE"]) is None
    assert evaluate_early_abort(1, 100 * E8, 100 * E8, tk0, E8, 10 * E8, parse_e8("1.5"), LAMBDA_CRIT_E8 + 1, 100, ENTRY_QUEUE_ABORT_RATIOS["TIGHT"]) is None
    assert evaluate_early_abort(1, 100 * E8, 100 * E8, tk0, E8, 10 * E8, parse_e8("1.4"), LAMBDA_CRIT_E8 + 1, 100, ENTRY_QUEUE_ABORT_RATIOS["TIGHT"]) == "C3_ABORT_MOALLEMI_HAWKES"
    eng_t = AlphaShieldEngine("UV1USDT", tk0, "TIGHT")
    for k, px in enumerate(osc): eng_t.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), good_tk)
    assert eng_t.on_book(t0 + 10_000, _mk_snap(parse_e8("100.14"), parse_e8("100.16"), tk0, x_ofi=190_000_000, x_geom=50_000_000), good_tk) == (None, None) and eng_t.get_diagnostics()["armed"] == 0
    assert eng_t.on_book(t0 + 10_100, _mk_snap(parse_e8("99.84"), parse_e8("99.86"), tk0, x_ofi=200_000_000, x_geom=50_000_000), good_tk) == (None, None) and eng_t.get_diagnostics()["armed"] == 1
    eng_af.on_trade(t0 + 10_600, 100 * E8, 40 * E8, 1)
    assert 99_000_000 < eng_af.vpin_e8 < E8 and eng_af.x_tfi_e8 > 0 and eng_af._prune_tfi(t0 + 26_000) == 0
    eng_exp = AlphaShieldEngine("UV1USDT", tk0, "MODERATE")
    for k, px in enumerate(osc): eng_exp.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), good_tk)
    eng_exp.on_book(t0 + 10_000, _mk_snap(parse_e8("100.14"), parse_e8("100.16"), tk0), good_tk)
    eng_exp.on_book(t0 + 10_100, _mk_snap(parse_e8("99.89"), parse_e8("99.91"), tk0, x_ofi=150_000_000, x_geom=50_000_000), good_tk)
    assert eng_exp.on_book(t0 + 11_301, _mk_snap(parse_e8("99.95"), parse_e8("99.96"), tk0, x_ofi=120_000_000, x_geom=30_000_000), good_tk) == (None, None) and eng_exp.get_diagnostics()["armed"] == 0
    eng_sh = AlphaShieldEngine("UV1USDT", tk0, "MODERATE")
    for k, px in enumerate(osc): eng_sh.on_book(t0 + k * 1_000, _mk_snap(px - tk0, px + tk0, tk0), good_tk)
    eng_sh.on_book(t0 + 10_000, _mk_snap(parse_e8("100.40"), parse_e8("100.41"), tk0), good_tk)
    s_sh, v_sh = eng_sh.on_book(t0 + 10_100, _mk_snap(parse_e8("100.42"), parse_e8("100.43"), tk0, x_ofi=-150_000_000, x_geom=-50_000_000), good_tk)
    assert v_sh is None and s_sh is not None and s_sh.side == -1 and not s_sh.is_penny_jump and s_sh.quote_px_e8 == parse_e8("100.43")
    assert evaluate_early_abort(1, 100 * E8, 100 * E8, tk0, E8, 10 * E8, 5 * E8, 0, TTL_MS) == "C3_TTL_EXPIRED"
    assert evaluate_early_abort(1, 100 * E8, 100 * E8, tk0, HURST_ABORT_R_E8 + 1, 10 * E8, 5 * E8, 0, 100) == "C3_ABORT_HURST_REGIME"
    assert evaluate_early_abort(1, parse_e8("100.00"), parse_e8("99.99"), tk0, E8, 10 * E8, 5 * E8, 0, 100) == "C3_ABORT_MICRO_DRIFT"
    with tempfile.TemporaryDirectory() as td: assert Path(td).is_dir()
    print(json.dumps({"self_test": "PASS", "lines": len(src.splitlines()), "ast_zero_flt": True}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV Layer 0-3 alpha shields")
    p.add_argument("--self-test", action="store_true", help="Run offline Layer 0-3 shield self-tests")
    return _run_self_test() if p.parse_args(argv).self_test else (p.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
