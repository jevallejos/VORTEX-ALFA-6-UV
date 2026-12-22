#!/usr/bin/env python3
"""Deterministic E8 L2 FIFO replay runner for Phase 0H-B (K_HFT = 8, VORTEX-6-HFT-UV)."""

from __future__ import annotations

import argparse, calendar, copy, csv, gzip, io, json, random, sys, tempfile
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_alpha_shields import ENTRY_PROFILES, ENTRY_QUEUE_ABORT_RATIOS, AlphaShieldEngine, ShieldVeto  # noqa: E402
from hft_exit_portfolio import (  # noqa: E402
    FEE_MAKER_E8, FEE_TAKER_E8, L_IND_E8, MIN_ORDER_USD_E8, R_TRADE_E8,
    PortfolioEngine, ceil_tick, clamp_passive_exit_px, compute_liq_px_e8,
    compute_tp_sl_bps_e8, compute_zero_loss_bound, floor_tick, is_ny_session,
)
from hft_fifo_book import BookSnapshot, FifoQueueManager, L2Book, iter_tape_events, load_tape_metadata, parse_trade_side  # noqa: E402
from hft_forensic_analyzer import analyze_vault, compute_profit_factor, evaluate_h1_h6, newey_west_t_stat, phipson_smyth_p  # noqa: E402
from hft_forensic_vault import EVENT_TYPES, ForensicVault  # noqa: E402
from v6uv_common import E8, div_e8, div_round_half_even, mul_e8, parse_e8, sha256_file, write_json_canonical, write_text_lf  # noqa: E402
from v6uv_progress import ProgressBar  # noqa: E402

W0_E8, CLIP_USD_E8, DEFAULT_PLACEBO_SEED = 2_000 * E8, 200 * E8, 20261222
GRID_K8: tuple[dict[str, Any], ...] = tuple(
    {"config_id": f"K{i}_{'TIGHT' if ep == 'TIGHT' else 'MOD'}_{eg}_{'NYFULL' if ny == 'NY_FULL' else 'NYHALF'}", "entry_profile": ep, "exit_geom": eg, "ny_mode": ny, "z_thresh_e8": ENTRY_PROFILES[ep], "queue_abort_ratio_e8": ENTRY_QUEUE_ABORT_RATIOS[ep]}
    for i, (ep, eg, ny) in enumerate(((e, g, n) for e in ("TIGHT", "MODERATE") for g in ("COMPACT", "WIDE") for n in ("NY_FULL", "NY_HALF_RISK")), 1)
)


def _write_gz_events(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(path, mode="wb", mtime=0) as gz:
        gz.write(("\n".join(json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for r in rows) + "\n").encode("utf-8"))


def _lvl_book(mid_e8: int, half_sp_e8: int, tick_e8: int, bq: list[int], aq: list[int], tail_q: int | None = None) -> tuple[list[list[int]], list[list[int]]]:
    bb, ba = ((mid_e8 - half_sp_e8) // tick_e8) * tick_e8, ((mid_e8 + half_sp_e8 + tick_e8 - 1) // tick_e8) * tick_e8
    ba = bb + tick_e8 if ba <= bb else ba
    return ([[bb - i * tick_e8, q] for i, q in enumerate(bq)] + ([[bb - len(bq) * tick_e8, tail_q]] if tail_q else []), [[ba + i * tick_e8, q] for i, q in enumerate(aq)] + ([[ba + len(aq) * tick_e8, tail_q]] if tail_q else []))


def _build_uv_half(start_ms: int, end_ms: int, offset_sec: int, nf_ms: int, seq0: int, *, include_burst: bool) -> list[dict[str, Any]]:
    tk, p100, evts, seq, cur_b, cur_a = parse_e8("0.01"), 100 * E8, [], seq0, {}, {}
    def add_ob(ms: int, t: str, bids: list[list[int]], asks: list[list[int]]) -> None:
        nonlocal seq, cur_b, cur_a; seq += 1; nb, na = {px: q for px, q in bids}, {px: q for px, q in asks}
        b_out = bids if t == "s" else [[px, 0] for px in sorted(cur_b) if px not in nb] + bids
        a_out = asks if t == "s" else [[px, 0] for px in sorted(cur_a) if px not in na] + asks
        cur_b, cur_a = nb, na; evts.append({"ch": "ob50", "t": t, "seq": seq, "ex_ms": ms, "ns": ms * 1_000_000, "b": b_out, "a": a_out})
    add_tr = lambda ms, s, px, qty, tid: evts.append({"ch": "tr", "ex_ms": ms, "ns": ms * 1_000_000, "s": s, "px_e8": px, "qty_e8": qty, "id": tid})
    add_tk = lambda ms, t, mk, ix, fr=10_000: evts.append({"ch": "tk", "t": t, "ex_ms": ms, "ns": ms * 1_000_000, "mk_e8": mk, "ix_e8": ix, "fr_e8": fr, "fi_h": 8, "nf_ms": nf_ms})
    q5, q1, q15 = [5 * E8] * 5, [E8] * 5, 15 * E8
    b0, a0 = _lvl_book(p100, tk, tk, q5, q5, q15); add_ob(start_ms, "s", b0, a0); add_tk(start_ms, "s", p100, p100)
    for cyc_idx, kind in enumerate(("RATCHET", "TP")):
        t0 = start_ms + (offset_sec + cyc_idx * 200) * 1_000
        for s in range(1, 21):
            px = p100 if s % 2 == 0 else parse_e8("100.14"); add_ob(t0 + s * 1_000, "d", *_lvl_book(px, tk, tk, q5, q5, q15))
            if s <= 6 and s % 2 == 0: add_tr(t0 + s * 1_000 + 200, "B" if s % 4 == 0 else "S", px + (tk if s % 4 == 0 else -tk), 50_000_000, f"w{seq}_{s}")
        for dt, px_s, bq, aq in ((21_000, "99.65", q5, q5), (21_300, "99.47", q1, [30 * E8] * 5), (22_400, "99.47", q1, [30 * E8] * 5)):
            add_ob(t0 + dt, "d", *_lvl_book(parse_e8(px_s), tk, tk, bq, aq, q15))
        add_tr(t0 + 22_410, "B", parse_e8("99.48"), 3 * E8, f"b1_{seq}"); add_tr(t0 + 22_420, "B", parse_e8("99.48"), 3 * E8, f"b2_{seq}")
        add_ob(t0 + 22_440, "d", *_lvl_book(parse_e8("99.48"), tk, tk, [25 * E8] * 5, [10 * E8] * 5, q15))
        add_ob(t0 + 22_470, "d", *_lvl_book(parse_e8("99.49"), tk, tk, [40 * E8] * 5, q1, q15))
        add_ob(t0 + 22_500, "d", [[parse_e8("99.50"), 50 * E8], [parse_e8("99.49"), 40 * E8], [parse_e8("99.48"), 30 * E8], [parse_e8("99.47"), 25 * E8], [parse_e8("99.46"), 20 * E8], [parse_e8("99.45"), q15]], [[parse_e8("99.52"), E8], [parse_e8("99.53"), E8], [parse_e8("99.54"), E8], [parse_e8("99.55"), E8], [parse_e8("99.56"), E8], [parse_e8("99.57"), q15]])
        add_tr(t0 + 22_600, "S", parse_e8("99.51"), 8 * E8, f"fill_en_{seq}"); add_ob(t0 + 24_500, "d", *_lvl_book(parse_e8("99.75"), tk, tk, q5, q5, q15)); add_tk(t0 + 25_000, "d", parse_e8("99.75"), parse_e8("99.75"))
        if cyc_idx == 0: add_tk(nf_ms, "d", parse_e8("99.85"), parse_e8("99.85"), 10_000)
        ex_px = parse_e8("99.82") if kind == "RATCHET" else parse_e8("100.85")
        add_ob(t0 + 27_500, "d", *_lvl_book(parse_e8("100.32"), tk, tk, q5, q5, q15)); add_ob(t0 + 29_500, "d", *_lvl_book(ex_px, tk, tk, q5, q5, q15)); add_tr(t0 + 29_600, "B", ex_px + tk, 8 * E8, f"fill_{kind}_{seq}")
        for dt in (15_000, 35_000, 65_000):
            add_ob(t0 + 29_600 + dt, "d", *_lvl_book(p100, tk, tk, q5, q5, q15))
            add_tr(t0 + 29_700 + dt, "S" if dt == 35_000 else "B", p100 + (-tk if dt == 35_000 else tk), E8, f"tail_{seq}_{dt}")
    if include_burst:
        jb = start_ms + (offset_sec + 420) * 1_000
        add_ob(jb, "d", *_lvl_book(parse_e8("92.00"), tk, tk, q1, [50 * E8] * 5, q15)); add_tr(jb + 10, "B", parse_e8("92.00"), 3 * E8, f"jbs_{seq}")
        for idx, p_str in enumerate(("92.02", "92.04", "92.06")): add_ob(jb + 20 * (idx + 1), "d", *_lvl_book(parse_e8(p_str), tk, tk, [(35 + idx * 12) * E8] * 5, q1, q15))
        for dt, px_s in ((5_100, "90.50"), (15_100, "89.00"), (65_100, "99.90")): add_ob(jb + dt, "d", *_lvl_book(parse_e8(px_s), tk, tk, q5, q5, q15))
    add_ob(end_ms, "d", b0, a0); return sorted(evts, key=lambda e: (e["ex_ms"], e["ns"], e.get("seq", 0)))


def generate_synthetic_l2_tape(tape_dir: str | Path) -> Path:
    """Generate deterministic 2-hour L2 tape across Train (13:xx) and OOS (14:xx) without real tickers."""
    root = Path(tape_dir); utc = lambda h, m, s: int(calendar.timegm((2026, 12, 22, h, m, s, 0, 0, 0))) * 1000
    t_tr0, t_tr_end, t_oo0, t_oo_end = utc(13, 0, 1), utc(13, 59, 59), utc(14, 0, 0), utc(14, 59, 59)
    specs = (("ANCHOR0USDT", "REGIME_ANCHOR", parse_e8("0.1"), parse_e8("0.001"), 50_000 * E8), ("UV1USDT", "UV_CANDIDATE", parse_e8("0.01"), parse_e8("0.01"), 100 * E8), ("UV2USDT", "UV_CANDIDATE", parse_e8("0.01"), parse_e8("0.01"), 100 * E8))
    syms_man = [{"symbol": s, "role": r, "tick_size_e8": tk, "qty_step_e8": st, "min_notional_e8": 5 * E8, "funding_interval_min": 480} for s, r, tk, st, _ in specs]
    write_json_canonical(Path(root, "session_manifest.json"), {"anchor_symbol": "ANCHOR0USDT", "clip_usd_e8": CLIP_USD_E8, "symbols": syms_man, "topics": [t for s, _, _, _, _ in specs for t in (f"orderbook.50.{s}", f"publicTrade.{s}", f"tickers.{s}")]})
    write_json_canonical(Path(root, "bootstrap_context.json"), {"symbols": {s: {"funding_interval_min": 480, "last_funding_rate_e8": 10_000, "funding_history": [], "klines_1h": [{"ts_ms": t_tr0 - (24 - i) * 3_600_000, "o_e8": px, "h_e8": px, "l_e8": px, "c_e8": px, "v_e8": E8, "to_e8": px} for i in range(24)]} for s, _, _, _, px in specs}})
    b_an, a_an = _lvl_book(50_000 * E8, parse_e8("0.1"), parse_e8("0.1"), [E8] * 5, [E8] * 5)
    for h_dir, s_ms, e_ms, sq in (("13", t_tr0, t_tr_end, 1), ("14", t_oo0, t_oo_end, 1000)):
        _write_gz_events(Path(root, "2026-12-22", h_dir, "ANCHOR0USDT.jsonl.gz"), [{"ch": "ob50", "t": "s", "seq": sq, "ex_ms": s_ms, "ns": s_ms * 1_000_000, "b": b_an, "a": a_an}, {"ch": "tk", "t": "s", "ex_ms": s_ms, "ns": s_ms * 1_000_000, "mk_e8": 50_000 * E8, "ix_e8": 50_000 * E8, "fr_e8": 10_000, "fi_h": 8, "nf_ms": s_ms + 24_000}, {"ch": "ob50", "t": "d", "seq": sq + 1, "ex_ms": e_ms, "ns": e_ms * 1_000_000, "b": b_an, "a": a_an}])
        _write_gz_events(Path(root, "2026-12-22", h_dir, "UV1USDT.jsonl.gz"), _build_uv_half(s_ms, e_ms, 5, s_ms + 30_000, sq, include_burst=True))
        _write_gz_events(Path(root, "2026-12-22", h_dir, "UV2USDT.jsonl.gz"), _build_uv_half(s_ms, e_ms, 450, s_ms + 475_000, sq + 500, include_burst=False))
    return root


class _CfgRunner:
    def __init__(self, cfg: dict[str, Any], trade_syms: list[str], sym_meta: dict[str, dict[str, Any]], boot_syms: dict[str, Any], rtt_ms: int, sl_slip_ticks: int, vault: ForensicVault | None = None) -> None:
        self.cfg, self.vault, self.qm = cfg, vault, FifoQueueManager(rtt_ms=rtt_ms)
        self.portfolio = PortfolioEngine(W0_E8, cfg["exit_geom"], cfg["ny_mode"], sl_slip_ticks=sl_slip_ticks)
        self.engines = {s: AlphaShieldEngine(s, int(sym_meta[s].get("tick_size_e8") or 1_000_000), cfg["entry_profile"], boot_syms.get(s, {}).get("klines_1h")) for s in trade_syms}
        self.entry_meta: dict[str, tuple[int, int, int]] = {}; self.exit_reasons: dict[str, str] = {}; self.last_l3_ms: dict[str, int] = {}; self._last_p_sec = -1
        self.oid_seq = self.max_abs_drift_e8 = self.max_shock_gross_pct_e8 = self.max_shock_liquidations = self.max_sq_mdd_dir_e8 = self.max_sq_mdd_gross_e8 = 0
    def _next_oid(self, pfx: str) -> str:
        self.oid_seq += 1; return f"{self.cfg['config_id']}_{pfx}_{self.oid_seq}"
    def _prune_orders(self) -> None:
        for oid in [k for k, o in self.qm.orders.items() if o.state not in ("PENDING_SUBMIT", "RESTING")]:
            self.qm.orders.pop(oid, None); self.entry_meta.pop(oid, None); self.exit_reasons.pop(oid, None)
    def _cancel_role(self, sym: str, role: str, now_ms: int) -> None:
        for o in self.qm.active_orders_for(sym):
            if o.role == role: self.qm.request_cancel(o.order_id, now_ms)
    def _abort_entries(self, entries: list[Any], sym: str, now_ms: int, book: L2Book) -> None:
        eng, snap = self.engines[sym], book.last_snap
        for o in entries:
            if o.state in ("PENDING_SUBMIT", "RESTING") and o.cancel_active_ms is None and (code := eng.check_order_abort(o, now_ms, snap)) is not None:
                self.qm.request_cancel(o.order_id, now_ms)
                if self.vault is not None: self.vault.register_shield(ShieldVeto(sym, now_ms, code, o.side, snap.micro_e8 if (snap.valid and snap.micro_e8 > 0) else o.px_e8, 0, eng.last_r_hurst_e8, eng.last_jump_ratio_e8), CLIP_USD_E8)
        self.qm.advance_time(now_ms, book)
    def step_l3_20ms(self, sym: str, ex_ms: int, book: L2Book) -> None:
        entries = [o for o in self.qm.active_orders_for(sym) if o.role == "ENTRY"]
        if not entries: self.last_l3_ms[sym] = ex_ms; return
        t = self.last_l3_ms.get(sym, ex_ms) + 20
        while t <= ex_ms:
            self._abort_entries(entries, sym, t, book)
            if all(o.state not in ("PENDING_SUBMIT", "RESTING") for o in entries): break
            t += 20
        self._abort_entries(entries, sym, ex_ms, book); self.last_l3_ms[sym] = ex_ms; self._prune_orders()
    def step_pos_and_exits(self, sym: str, ex_ms: int, book: L2Book, tk_state: dict[str, int], snaps: dict[str, BookSnapshot]) -> None:
        if sym not in self.portfolio.positions: return
        self.portfolio.on_funding_tick(sym, ex_ms, tk_state)
        dq, hv, closed = self.portfolio.step_position(sym, ex_ms, book.last_snap, tk_state, self.engines[sym].last_r_hurst_e8)
        if hv is not None and self.vault is not None: self.vault.record_partial_harvest(hv)
        if closed is not None:
            self._cancel_role(sym, "EXIT", ex_ms)
            if self.vault is not None: self.vault.record_trade_close(closed, concurrent_slots=len(self.portfolio.positions) + 1)
        elif dq is not None:
            self._cancel_role(sym, "EXIT", ex_ms); oid = self._next_oid("EX")
            self.qm.submit_order(oid, sym, dq["order_side"], dq["px_e8"], dq["qty_e8"], ex_ms, ttl_duration_ms=600_000, role="EXIT"); self.exit_reasons[oid] = dq["reason"]
        if (sec := ex_ms // 1_000) > self._last_p_sec: self._last_p_sec = sec; self.check_parity(ex_ms, snaps)
    def check_parity(self, ex_ms: int, snaps: dict[str, BookSnapshot], record_hour: int | None = None) -> dict[str, int]:
        p = self.portfolio.check_parity_and_shock(ex_ms, snaps)
        self.max_abs_drift_e8 = max(self.max_abs_drift_e8, abs(p["delta_e8"]))
        self.max_shock_gross_pct_e8, self.max_shock_liquidations = max(self.max_shock_gross_pct_e8, p["shock_gross_pct_e8"]), max(self.max_shock_liquidations, p["shock_liquidations"])
        self.max_sq_mdd_dir_e8, self.max_sq_mdd_gross_e8 = max(self.max_sq_mdd_dir_e8, p["sq_mdd_dir_e8"]), max(self.max_sq_mdd_gross_e8, p["sq_mdd_gross_e8"])
        if record_hour is not None and self.vault is not None: self.vault.record_parity_sync(ex_ms, record_hour, p)
        return p


def _upd_pbar(p_bars: dict[str, list[list[int]]], sym: str, snap: BookSnapshot, ex_ms: int, px_e8: int = 0, tside: int = 0) -> None:
    if sym not in p_bars or not snap.valid: return
    sec_ms, sb = (ex_ms // 1_000) * 1_000, p_bars[sym]
    if not sb or sb[-1][0] < sec_ms: sb.append([sec_ms, snap.best_bid_e8, snap.best_ask_e8, snap.mid_e8, 0, 0])
    elif sb[-1][0] == sec_ms and tside == 0: sb[-1][1], sb[-1][2], sb[-1][3] = snap.best_bid_e8, snap.best_ask_e8, snap.mid_e8
    if tside == 1 and (sb[-1][4] == 0 or px_e8 > sb[-1][4]): sb[-1][4] = px_e8
    elif tside == -1 and (sb[-1][5] == 0 or px_e8 < sb[-1][5]): sb[-1][5] = px_e8


def _run_single_pass(
    tape_dir: str | Path, split: str, start_ms: int, end_ms: int, *, end_inclusive: bool, configs: list[dict[str, Any]], rtt_ms: int, sl_slip_ticks: int,
    manifest: dict[str, Any], bootstrap: dict[str, Any], first_ex_ms: int, mid_ex_ms: int, last_ex_ms: int, vault_cfg_id: str | None = None,
    vault_out_path: Path | None = None, warm_books: dict[str, L2Book] | None = None, warm_tk: dict[str, dict[str, int]] | None = None, collect_placebo_bars: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, dict[str, L2Book], dict[str, dict[str, int]], dict[str, list[list[int]]]]:
    sym_meta, anchor_sym = manifest.get("_symbol_map", {}), str(manifest.get("anchor_symbol") or "")
    all_syms = sorted(sym_meta)
    trade_syms = [s for s in all_syms if s != anchor_sym and sym_meta[s].get("role") != "REGIME_ANCHOR"] or all_syms
    clip_usd_e8, boot_syms = int(manifest.get("clip_usd_e8") or CLIP_USD_E8), bootstrap.get("symbols", {})
    books = copy.deepcopy(warm_books) if warm_books is not None else {s: L2Book(s, int(sym_meta[s].get("tick_size_e8") or 1_000_000), clip_usd_e8) for s in all_syms}
    tk_states = copy.deepcopy(warm_tk) if warm_tk is not None else {s: {} for s in all_syms}
    runners = [_CfgRunner(c, trade_syms, sym_meta, boot_syms, rtt_ms, sl_slip_ticks, ForensicVault(f"V6UV_{split}", split, c["config_id"], c, W0_E8, anchor_sym, all_syms, first_ex_ms, mid_ex_ms, last_ex_ms) if c["config_id"] == vault_cfg_id else None) for c in configs]
    p_bars: dict[str, list[list[int]]] = {s: [] for s in trade_syms} if collect_placebo_bars else {}
    last_hour, hour_idx = None, 0
    for ev in iter_tape_events(tape_dir, all_syms, start_ms=start_ms, end_ms=end_ms, end_inclusive=end_inclusive):
        sym, ex_ms, ch, pl = ev.symbol, ev.ex_ms, ev.ch, ev.payload
        if (book := books.get(sym)) is None: continue
        cur_hour = ex_ms // 3_600_000
        if last_hour is None: last_hour = cur_hour
        elif cur_hour > last_hour:
            snaps = {s: books[s].last_snap for s in trade_syms}
            for r in runners: r.check_parity(ex_ms, snaps, hour_idx if r.vault is not None else None)
            hour_idx, last_hour = hour_idx + 1, cur_hour
        if ch == "meta" and pl.get("event") in ("RESYNC_SEQ_GAP", "RECONNECT"): book.reset_sync()
        elif ch == "tk":
            for k in ("fi_h", "fr_e8", "ix_e8", "mk_e8", "nf_ms"):
                if pl.get(k) is not None: tk_states[sym][k] = int(pl[k])
            if sym in trade_syms:
                snaps = {s: books[s].last_snap for s in trade_syms}
                for r in runners: r.engines[sym].on_ticker(tk_states[sym]); r.step_pos_and_exits(sym, ex_ms, book, tk_states[sym], snaps)
        elif ch == "tr":
            px_e8, qty_e8, tside = int(pl["px_e8"]), int(pl["qty_e8"]), parse_trade_side(pl, book.last_snap.mid_e8)
            if collect_placebo_bars: _upd_pbar(p_bars, sym, book.last_snap, ex_ms, px_e8, tside)
            if sym in trade_syms:
                snaps = {s: books[s].last_snap for s in trade_syms}
                for r in runners:
                    r.step_l3_20ms(sym, ex_ms, book); r.engines[sym].on_trade(ex_ms, px_e8, qty_e8, tside)
                    filled = r.qm.on_trade(ex_ms, sym, px_e8, qty_e8, tside, book)
                    for fo in filled:
                        if fo.role == "EXIT" and sym in r.portfolio.positions:
                            tr = r.portfolio.close_position_maker(sym, fo.fill_px_e8, ex_ms, r.exit_reasons.get(fo.order_id, "TP_MAKER"), book.last_snap.x_ofi_e8, r.engines[sym].last_r_hurst_e8); r._cancel_role(sym, "EXIT", ex_ms); r.check_parity(ex_ms, snaps)
                            if r.vault is not None: r.vault.record_trade_close(tr, concurrent_slots=len(r.portfolio.positions) + 1)
                    for fo in filled:
                        if fo.role == "ENTRY" and sym not in r.portfolio.positions:
                            sbv, eofi, eh = r.entry_meta.get(fo.order_id, (r.engines[sym].last_sigma_bv_bps_e8, book.last_snap.x_ofi_e8, r.engines[sym].last_r_hurst_e8))
                            r.portfolio.open_position(sym, fo.side, fo.qty_e8, fo.fill_px_e8, ex_ms, int(sym_meta[sym].get("tick_size_e8") or 1_000_000), sbv, eofi, eh)
                            r.check_parity(ex_ms, snaps); r.step_pos_and_exits(sym, ex_ms, book, tk_states[sym], snaps)
                    r._prune_orders()
        elif ch == "ob50":
            snap = book.apply_ob50(pl, ex_ms)
            if collect_placebo_bars: _upd_pbar(p_bars, sym, snap, ex_ms)
            if sym in trade_syms:
                a_ofi, snaps = (books[anchor_sym].last_snap.x_ofi_e8 if (anchor_sym in books and books[anchor_sym].last_snap.valid) else 0), {s: books[s].last_snap for s in trade_syms}
                for r in runners:
                    r.step_l3_20ms(sym, ex_ms, book); r.qm.on_book_update(ex_ms, book); r.step_pos_and_exits(sym, ex_ms, book, tk_states[sym], snaps)
                    sig, veto = r.engines[sym].on_book(ex_ms, snap, tk_states[sym], anchor_ofi_e8=a_ofi)
                    pend = {o.symbol for o in r.qm.orders.values() if o.role == "ENTRY" and o.state in ("PENDING_SUBMIT", "RESTING")}
                    if veto is not None and r.vault is not None and sym not in r.portfolio.positions: r.vault.register_shield(veto, clip_usd_e8)
                    if sig is not None and sym not in r.portfolio.positions and sym not in pend:
                        same_p = sum(1 for o in r.qm.orders.values() if o.role == "ENTRY" and o.state in ("PENDING_SUBMIT", "RESTING") and o.side == sig.side)
                        if len(r.portfolio.positions) + len(pend) < 3 and sum(1 for p in r.portfolio.positions.values() if p.side == sig.side) + same_p < 2:
                            _, sl_bps = compute_tp_sl_bps_e8(sig.sigma_bv_bps_e8, r.portfolio.exit_geom)
                            qty, blk = r.portfolio.size_entry_order(sym, sig.side, sig.quote_px_e8, sl_bps, int(sym_meta[sym].get("qty_step_e8") or 1_000_000), int(sym_meta[sym].get("min_notional_e8") or 5 * E8), ex_ms, pend)
                            if qty > 0 and blk is None:
                                oid = r._next_oid("EN"); r.qm.submit_order(oid, sym, sig.side, sig.quote_px_e8, qty, ex_ms, ttl_duration_ms=3_800, role="ENTRY"); r.entry_meta[oid] = (sig.sigma_bv_bps_e8, sig.x_ofi_e8, sig.r_hurst_e8)
                    if r.vault is not None and snap.valid and snap.micro_e8 > 0: r.vault.advance_oracles(ex_ms, sym, snap.micro_e8)
                    r._prune_orders()
    snaps = {s: books[s].last_snap for s in trade_syms}; last_micros = {s: (books[s].last_snap.micro_e8 if books[s].last_snap.valid and books[s].last_snap.micro_e8 > 0 else 0) for s in trade_syms}
    results, v_sum, v_360 = [], None, None
    for r in runners:
        for s in list(r.portfolio.positions): r._cancel_role(s, "EXIT", end_ms)
        for tr in r.portfolio.close_all_mtm(end_ms, snaps):
            if r.vault is not None: r.vault.record_trade_close(tr, concurrent_slots=1)
        fp = r.check_parity(end_ms, snaps)
        if r.vault is not None:
            v_sum, v_360 = r.vault.finalize(end_ms, last_micros, fp, out_path=vault_out_path), analyze_vault(r.vault.events)
            r.max_abs_drift_e8 = max(r.max_abs_drift_e8, int(v_sum["max_abs_drift_e8"]))
        nets_e8 = [t.net_pnl_e8 for t in r.portfolio.closed_trades]; t_nw, p_nw, nw_lag = newey_west_t_stat([x / E8 for x in nets_e8]); _, pf_num, _, _ = compute_profit_factor(nets_e8)
        results.append({**r.cfg, "n_trades": len(nets_e8), "net_pnl_e8": sum(nets_e8), "profit_factor": pf_num, "t_nw": t_nw, "p_nw": p_nw, "nw_lag": nw_lag, "mdd_total_e8": fp["mdd_total_e8"], "mdd_daily_e8": fp["mdd_daily_e8"], "sq_mdd_dir_e8": r.max_sq_mdd_dir_e8, "sq_mdd_gross_e8": r.max_sq_mdd_gross_e8, "max_shock_gross_pct_e8": r.max_shock_gross_pct_e8, "max_shock_liquidations": r.max_shock_liquidations, "normal_liqs": r.portfolio.normal_liqs, "max_abs_drift_e8": r.max_abs_drift_e8, "delta_e8": fp["delta_e8"], "_tp_med_e8": sorted(t.tp_bps_e8 for t in r.portfolio.closed_trades)[len(nets_e8) // 2] if nets_e8 else 50 * E8, "_sl_med_e8": sorted(t.sl_bps_e8 for t in r.portfolio.closed_trades)[len(nets_e8) // 2] if nets_e8 else 70 * E8, "_vault_events": r.vault.events if r.vault is not None else None})
    return results, v_sum, v_360, books, tk_states, p_bars


def _run_postonly_placebo(p_bars: dict[str, list[list[int]]], sym_meta: dict[str, dict[str, Any]], tp_bps: int, sl_bps: int, sl_slip_ticks: int, ny_mode: str, n_oos: int, real_net_e8: int, real_t_nw: float, iters: int, seed: int) -> tuple[dict[str, Any], float, float]:
    pool: list[tuple[str, int, int, int]] = []
    for sym, sb in sorted(p_bars.items()):
        tk_sz, q_step, min_not = int(sym_meta[sym].get("tick_size_e8") or 1_000_000), int(sym_meta[sym].get("qty_step_e8") or 1_000_000), int(sym_meta[sym].get("min_notional_e8") or 5 * E8)
        for i in range(0, max(0, len(sb) - 2), max(1, len(sb) // 2000)):
            t0, b0, a0, _, _, _ = sb[i]
            if b0 <= 0 or a0 <= b0 or (ny_mode == "NY_NO_ENTRY" and is_ny_session(t0)): continue
            r_tr, l_ind = (R_TRADE_E8 // 2, L_IND_E8 // 2) if (is_ny_session(t0) and ny_mode == "NY_HALF_RISK") else (R_TRADE_E8, L_IND_E8)
            for side in (1, -1):
                epx = b0 if side == 1 else a0
                f_idx = next((j for j in range(i + 1, min(len(sb), i + 5)) if (side == 1 and ((sb[j][5] > 0 and sb[j][5] <= epx) or sb[j][2] <= epx)) or (side == -1 and ((sb[j][4] > 0 and sb[j][4] >= epx) or sb[j][1] >= epx))), None)
                if f_idx is None: continue
                qty = ((min(div_e8(mul_e8(W0_E8, r_tr), max(1, div_round_half_even(sl_bps, 10_000))), mul_e8(W0_E8, l_ind)) * E8) // (epx * q_step)) * q_step
                if qty <= 0 or mul_e8(qty, epx) < max(MIN_ORDER_USD_E8, min_not): continue
                tp_d, sl_d, zl_px, liq_px = div_round_half_even(epx * tp_bps, 10_000 * E8), div_round_half_even(epx * sl_bps, 10_000 * E8), compute_zero_loss_bound(side, epx, tk_sz), compute_liq_px_e8(side, epx)
                tp_px, sl_px, ex_px, ex_fee_r, ex_ms = clamp_passive_exit_px(side, epx + side * tp_d, zl_px, tk_sz), (floor_tick(epx - sl_d, tk_sz) if side == 1 else ceil_tick(epx + sl_d, tk_sz)), sb[-1][3], FEE_TAKER_E8, sb[-1][0]
                for k in range(f_idx + 1, len(sb)):
                    tk_ms, bk_b, bk_a, bk_m, hi_tr, lo_tr = sb[k]
                    if (side == 1 and bk_m <= liq_px) or (side == -1 and bk_m >= liq_px): ex_px, ex_ms = bk_m, tk_ms; break
                    if (side == 1 and bk_m <= sl_px) or (side == -1 and bk_m >= sl_px): ex_px, ex_ms = max(tk_sz, bk_m - side * sl_slip_ticks * tk_sz), tk_ms; break
                    if (side == 1 and ((hi_tr > 0 and hi_tr >= tp_px) or bk_b >= tp_px)) or (side == -1 and ((lo_tr > 0 and lo_tr <= tp_px) or bk_a <= tp_px)): ex_px, ex_fee_r, ex_ms = tp_px, FEE_MAKER_E8, tk_ms; break
                pool.append((sym, t0, ex_ms, side * mul_e8(qty, ex_px - epx) - mul_e8(mul_e8(qty, epx), FEE_MAKER_E8) - mul_e8(mul_e8(qty, ex_px), ex_fee_r)))
    rng, net_m, t_m, n_target = random.Random(seed), [], [], max(1, n_oos)
    if pool:
        for _ in range(iters):
            used: dict[str, list[tuple[int, int]]] = {}; tr_nets: list[int] = []; tries = 0
            while len(tr_nets) < n_target and tries < max(n_target * 25, 100):
                tries += 1; sym, s_ms, e_ms, net = pool[rng.randrange(len(pool))]
                if not any(not (e_ms <= a or s_ms >= b) for a, b in used.setdefault(sym, [])): used[sym].append((s_ms, e_ms)); tr_nets.append(net)
            net_m.append(sum(tr_nets) / E8); t_m.append(newey_west_t_stat([x / E8 for x in tr_nets])[0])
    real_m, p_t, p_net, s_m = real_net_e8 / E8, phipson_smyth_p(real_t_nw, t_m), phipson_smyth_p(real_net_e8 / E8, net_m), sorted(net_m)
    return {"iters": iters, "seed": seed, "ny_mode": ny_mode, "pool_size": len(pool), "real_metric": real_m, "real_t_nw": real_t_nw, "p_placebo_t_nw": p_t, "p_placebo_net": p_net, "placebo_mean": (sum(net_m) / len(net_m)) if net_m else 0.0, "placebo_median": s_m[len(s_m) // 2] if s_m else 0.0}, p_t, p_net


def run_phase0hb_pipeline(tape_dir: str | Path, out_dir: str | Path, *, placebo_iters: int = 2000, placebo_seed: int = DEFAULT_PLACEBO_SEED, no_progress: bool = False, min_train_trades: int = 250, min_oos_trades: int = 500) -> dict[str, Any]:
    """Execute full causal Train/OOS K=8 sweep, Forensic Vault, Placebo, and H1..H6 pipeline."""
    out_path = Path(out_dir); out_path.mkdir(parents=True, exist_ok=True); manifest, bootstrap, f_ms, m_ms, l_ms = load_tape_metadata(tape_dir)
    pb = ProgressBar("phase0hb_replay", 6, enabled=not no_progress); pb.set_detail("Train K=8 Base")
    tr_k8, _, _, warm_books, warm_tk, _ = _run_single_pass(tape_dir, "TRAIN", f_ms, m_ms, end_inclusive=False, configs=list(GRID_K8), rtt_ms=25, sl_slip_ticks=1, manifest=manifest, bootstrap=bootstrap, first_ex_ms=f_ms, mid_ex_ms=m_ms, last_ex_ms=l_ms)
    pb.advance(1, "Select Candidate"); qual = [r for r in tr_k8 if r["net_pnl_e8"] > 0 and r["n_trades"] >= min_train_trades]
    cand = min(qual, key=lambda r: (-r["t_nw"], -r["net_pnl_e8"], r["config_id"])) if qual else min(tr_k8, key=lambda r: (-r["net_pnl_e8"], -r["t_nw"], r["config_id"]))
    cand_cfg = next(c for c in GRID_K8 if c["config_id"] == cand["config_id"]); pb.set_detail(f"Train Vault {cand_cfg['config_id']}")
    _, tr_vsum, tr_360, _, _, _ = _run_single_pass(tape_dir, "TRAIN", f_ms, m_ms, end_inclusive=False, configs=[cand_cfg], rtt_ms=25, sl_slip_ticks=1, manifest=manifest, bootstrap=bootstrap, first_ex_ms=f_ms, mid_ex_ms=m_ms, last_ex_ms=l_ms, vault_cfg_id=cand_cfg["config_id"], vault_out_path=Path(out_path, "baul_v6uv_forense_train.jsonl"))
    pb.advance(1, "OOS K=8 + Vault")
    oos_k8, oos_vsum, oos_360, _, _, p_bars = _run_single_pass(tape_dir, "OOS", m_ms, l_ms, end_inclusive=True, configs=list(GRID_K8), rtt_ms=25, sl_slip_ticks=1, manifest=manifest, bootstrap=bootstrap, first_ex_ms=f_ms, mid_ex_ms=m_ms, last_ex_ms=l_ms, vault_cfg_id=cand_cfg["config_id"], vault_out_path=Path(out_path, "baul_v6uv_forense.jsonl"), warm_books=warm_books, warm_tk=warm_tk, collect_placebo_bars=True)
    pb.advance(1, "OOS Stress")
    oos_st, _, _, _, _, _ = _run_single_pass(tape_dir, "OOS_STRESS", m_ms, l_ms, end_inclusive=True, configs=[cand_cfg], rtt_ms=50, sl_slip_ticks=2, manifest=manifest, bootstrap=bootstrap, first_ex_ms=f_ms, mid_ex_ms=m_ms, last_ex_ms=l_ms, warm_books=warm_books, warm_tk=warm_tk)
    oos_cand, oos_stress = next(r for r in oos_k8 if r["config_id"] == cand_cfg["config_id"]), oos_st[0]; pb.advance(1, f"Placebo B={placebo_iters}")
    placebo_info, p_pl_t, p_pl_n = _run_postonly_placebo(p_bars, manifest.get("_symbol_map", {}), int(oos_cand["_tp_med_e8"]), int(oos_cand["_sl_med_e8"]), 1, cand_cfg["ny_mode"], oos_cand["n_trades"], oos_cand["net_pnl_e8"], float(oos_cand["t_nw"]), placebo_iters, placebo_seed)
    pb.advance(1, "Evaluate H1..H6"); oos_trades = [e for e in (oos_cand["_vault_events"] or []) if e.get("event_type") == "CIERRE_OPERACION_REAL"]
    zlv = sum(1 for t in oos_trades if t.get("is_maker_exit") and t.get("zero_loss_respected") is False)
    max_drift = max([int(r["max_abs_drift_e8"]) for r in (*tr_k8, *oos_k8, oos_stress)] + [int((tr_vsum or {}).get("max_abs_drift_e8", 0)), int((oos_vsum or {}).get("max_abs_drift_e8", 0))])
    parity = {"initial_equity_e8": W0_E8, "delta_e8": int(oos_cand["delta_e8"]), "max_abs_drift_e8": max_drift, "mdd_total_e8": int(oos_cand["mdd_total_e8"]), "mdd_daily_e8": int(oos_cand["mdd_daily_e8"]), "sq_mdd_dir_e8": int(oos_cand["sq_mdd_dir_e8"]), "sq_mdd_gross_e8": int(oos_cand["sq_mdd_gross_e8"]), "normal_liqs": int(oos_cand["normal_liqs"]), "shock_liqs": int(oos_cand["max_shock_liquidations"]), "zero_loss_violations": zlv}
    h1_h6 = evaluate_h1_h6(oos_trades, {r["config_id"]: float(r["p_nw"]) for r in oos_k8}, cand_cfg["config_id"], int(oos_stress["net_pnl_e8"]), int(oos_stress["mdd_total_e8"]), parity, p_pl_t, p_pl_n, min_oos_trades=min_oos_trades)
    clean = lambda rows: [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    results = {"candidate_id": cand_cfg["config_id"], "candidate_params": cand_cfg, "first_ex_ms": f_ms, "mid_ex_ms": m_ms, "last_ex_ms": l_ms, "min_train_trades": min_train_trades, "min_oos_trades": min_oos_trades, "placebo_iters": placebo_iters, "placebo_seed": placebo_seed, "train_k8": clean(tr_k8), "train_vault_summary": tr_vsum, "train_360": tr_360, "oos_k8": clean(oos_k8), "oos_stress": clean([oos_stress])[0], "oos_vault_summary": oos_vsum, "oos_360": oos_360, "placebo": placebo_info, "h1_h6": h1_h6, "verdict": h1_h6["verdict"], "max_abs_drift_e8": max_drift}
    write_json_canonical(Path(out_path, "phase0hb_results.json"), results); buf = io.StringIO(); w = csv.writer(buf, lineterminator="\n")
    w.writerow(["split", "mode", "config_id", "entry_profile", "exit_geom", "ny_mode", "selected", "n_trades", "net_pnl_e8", "profit_factor", "t_nw", "p_nw", "mdd_total_e8", "mdd_daily_e8", "sq_mdd_dir_e8", "sq_mdd_gross_e8", "max_abs_drift_e8", "verdict"])
    for sp, md, rows in (("TRAIN", "BASE_RTT25", results["train_k8"]), ("OOS", "BASE_RTT25", results["oos_k8"]), ("OOS", "STRESS_RTT50", [results["oos_stress"]])):
        for r in rows:
            pf_s = "INF" if r["profit_factor"] is None else f"{r['profit_factor']:.8f}"
            w.writerow([sp, md, r["config_id"], r["entry_profile"], r["exit_geom"], r["ny_mode"], int(r["config_id"] == cand_cfg["config_id"]), r["n_trades"], r["net_pnl_e8"], pf_s, f"{r['t_nw']:.8f}", f"{r['p_nw']:.8f}", r["mdd_total_e8"], r["mdd_daily_e8"], r["sq_mdd_dir_e8"], r["sq_mdd_gross_e8"], r["max_abs_drift_e8"], results["verdict"]])
    write_text_lf(Path(out_path, "phase0hb_summary.csv"), buf.getvalue()); pb.advance(1, results["verdict"]); pb.finish("DONE"); return results


def _run_synthetic_smoke(out_dir: str | Path, placebo_iters: int, placebo_seed: int, no_progress: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        res = run_phase0hb_pipeline(generate_synthetic_l2_tape(Path(td, "syn_tape")), out_dir, placebo_iters=placebo_iters, placebo_seed=placebo_seed, no_progress=no_progress, min_train_trades=1, min_oos_trades=1)
    return {"verdict": res["verdict"], "max_abs_drift_e8": res["max_abs_drift_e8"], "config_id": res["candidate_id"], "vault_event_counts": res["oos_vault_summary"]["event_counts"]}


def _run_self_test() -> int:
    with tempfile.TemporaryDirectory() as td:
        hashes: list[dict[str, str]] = []
        for idx in (1, 2):
            out = Path(td, f"run_{idx}")
            res = run_phase0hb_pipeline(generate_synthetic_l2_tape(Path(td, f"tape_{idx}")), out, placebo_iters=200, placebo_seed=DEFAULT_PLACEBO_SEED, no_progress=True, min_train_trades=1, min_oos_trades=1)
            assert res["max_abs_drift_e8"] == 0, f"Non-zero drift: {res['max_abs_drift_e8']}"
            for label, vsum in (("TRAIN", res["train_vault_summary"]), ("OOS", res["oos_vault_summary"])):
                missing = [et for et in EVENT_TYPES if vsum["event_counts"].get(et, 0) <= 0]
                assert not missing, f"{label} missing vault events {missing}: {vsum['event_counts']}"
            files = ("phase0hb_results.json", "phase0hb_summary.csv", "baul_v6uv_forense_train.jsonl", "baul_v6uv_forense.jsonl")
            for fn in files: assert Path(td).name not in Path(out, fn).read_text(encoding="utf-8")
            hashes.append({fn: sha256_file(Path(out, fn)) for fn in files})
        assert hashes[0] == hashes[1], f"SHA-256 mismatch: {hashes[0]} vs {hashes[1]}"
        smoke = {"self_test": "PASS", "sha256": hashes[0], "max_abs_drift_e8": 0, "config_id": res["candidate_id"], "verdict": res["verdict"], "train_event_counts": res["train_vault_summary"]["event_counts"], "oos_event_counts": res["oos_vault_summary"]["event_counts"]}
    print(json.dumps(smoke, sort_keys=True)); return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Phase 0H-B deterministic K=8 L2 FIFO replay runner")
    p.add_argument("--tape-dir", default="data_local/l2_tape"); p.add_argument("--out-dir", default="data_local/phase0hb_out")
    p.add_argument("--placebo-iters", type=int, default=None); p.add_argument("--placebo-seed", type=int, default=DEFAULT_PLACEBO_SEED)
    p.add_argument("--no-progress", action="store_true"); p.add_argument("--synthetic-smoke", action="store_true"); p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    if args.self_test: return _run_self_test()
    p_iters = args.placebo_iters if args.placebo_iters is not None else (200 if args.synthetic_smoke else 2000)
    if args.synthetic_smoke: print(json.dumps(_run_synthetic_smoke(args.out_dir, p_iters, args.placebo_seed, args.no_progress), sort_keys=True)); return 0
    res = run_phase0hb_pipeline(args.tape_dir, args.out_dir, placebo_iters=p_iters, placebo_seed=args.placebo_seed, no_progress=args.no_progress)
    print(json.dumps({"verdict": res["verdict"], "config_id": res["candidate_id"], "max_abs_drift_e8": res["max_abs_drift_e8"], "vault_event_counts": res["oos_vault_summary"]["event_counts"]}, sort_keys=True)); return 0


if __name__ == "__main__":
    sys.exit(main())
