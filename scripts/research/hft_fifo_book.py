#!/usr/bin/env python3
"""Deterministic E8 L2 tape streamer, orderbook reconstructor, and FIFO queue manager."""

from __future__ import annotations

import argparse, ast, gzip, heapq, json, re, sys, tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_uv_selector import compute_mid_e8, depth_within_bps_usd_e8, walk_book_bps_e8  # noqa: E402
from v6uv_common import E8, bps_e8, div_e8, div_round_half_even, mul_e8, parse_e8, write_json_canonical  # noqa: E402

CANCEL_CREDIT_MAX_E8: int = 25_000_000
WALK_CLIP_USD_E8: int = 200 * E8
DEPTH_BAND_BPS_E8: int = 1_000_000_000
OFI_WEIGHTS_E8: tuple[int, ...] = (100_000_000, 70_000_000, 50_000_000, 35_000_000, 25_000_000)
_OFI_WINDOWS_MS: tuple[int, int, int] = (500, 3_000, 15_000)


def _as_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, str):
            return int(val)
        raise TypeError(f"{name} must be int, got {type(val).__name__}")
    return val


def _extract_ex_ms(evt: dict[str, Any]) -> int:
    for k, scale in (("ex_ms", 1), ("ts_ms", 1), ("ns", 1_000_000)):
        if evt.get(k) is not None:
            return _as_int(evt[k], k) // scale
    raise ValueError("Event missing ex_ms, ts_ms, and ns")

@dataclass(slots=True)
class TapeEvent:
    ex_ms: int; ns: int; symbol: str; seq: int; ch: str; payload: dict[str, Any]

@dataclass(slots=True)
class BookSnapshot:
    valid: bool; crossed: bool; best_bid_e8: int; best_ask_e8: int; mid_e8: int; micro_e8: int
    spread_bps_e8: int; spread_ticks_e8: int; walk_ask_bps_e8: int | None; walk_bid_bps_e8: int | None
    depth_bid_10bps_usd_e8: int; depth_ask_10bps_usd_e8: int; min_depth_10bps_usd_e8: int
    x_ofi_500ms_e8: int; x_ofi_3s_e8: int; x_ofi_15s_e8: int; x_ofi_e8: int; x_geom_e8: int

@dataclass(slots=True)
class FifoOrder:
    order_id: str; symbol: str; side: int; px_e8: int; qty_e8: int
    sent_ms: int; active_ms: int; ttl_ms: int; state: str; reject_reason: str = ""
    cancel_sent_ms: int | None = None; cancel_active_ms: int | None = None
    queue_initial_qty_e8: int = 0; queue_ahead_qty_e8: int = 0; filled_qty_e8: int = 0
    fill_ms: int | None = None; fill_px_e8: int = 0; is_penny_jump: bool = False; role: str = "ENTRY"
    _last_book_qty_e8: int = 0; _traded_since_ob_e8: int = 0; _extra_traded_e8: int = 0


def _normalize_manifest_symbols(raw: Any) -> dict[str, dict[str, Any]]:
    if isinstance(raw, dict):
        return {str(s): dict(m) for s, m in raw.items() if isinstance(m, dict)}
    if isinstance(raw, list):
        return {str(x.get("symbol") or x.get("sym")): dict(x) for x in raw if isinstance(x, dict) and (x.get("symbol") or x.get("sym"))}
    return {}


def _scan_dir_bounds(files: list[Path]) -> tuple[int | None, int | None]:
    lo = hi = None
    for fpath in files:
        with gzip.open(fpath, "rt", encoding="utf-8") as handle:
            for raw_line in handle:
                if line := raw_line.strip():
                    ex_ms = _extract_ex_ms(json.loads(line))
                    lo = ex_ms if lo is None else min(lo, ex_ms)
                    hi = ex_ms if hi is None else max(hi, ex_ms)
    return lo, hi


def load_tape_metadata(tape_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any], int, int, int]:
    """Load manifest, optional bootstrap context, and exact causal 50/50 split timestamps."""
    root = Path(tape_dir).resolve()
    manifest = json.loads(Path(root, "session_manifest.json").read_text(encoding="utf-8"))
    manifest["_symbol_map"] = _normalize_manifest_symbols(manifest.get("symbols") if manifest.get("symbols") is not None else manifest.get("universe"))
    boot_path = Path(root, "bootstrap_context.json")
    bootstrap = json.loads(boot_path.read_text(encoding="utf-8")) if boot_path.is_file() else {"symbols": {}}
    by_parent: dict[str, list[Path]] = {}
    for fpath in sorted(root.rglob("*.jsonl.gz"), key=lambda p: p.relative_to(root).as_posix()):
        if fpath.is_file():
            by_parent.setdefault(fpath.parent.relative_to(root).as_posix(), []).append(fpath)
    dirs = sorted(by_parent)
    if not dirs:
        raise FileNotFoundError(f"No .jsonl.gz tape files under {root}")
    first_ex_ms = next((lo for d in dirs if (lo := _scan_dir_bounds(by_parent[d])[0]) is not None), None)
    last_ex_ms = next((hi for d in reversed(dirs) if (hi := _scan_dir_bounds(by_parent[d])[1]) is not None), None)
    if first_ex_ms is None or last_ex_ms is None:
        raise ValueError(f"Tape files under {root} contain no events")
    return manifest, bootstrap, first_ex_ms, (first_ex_ms + last_ex_ms) // 2, last_ex_ms


def parse_trade_side(evt: dict[str, Any], mid_e8: int = 0) -> int:
    """Parse aggressive trade side (+1 buy lifting ask, -1 sell hitting bid)."""
    for key in ("side", "s", "S", "aggr", "taker_side"):
        raw = evt.get(key)
        if raw is not None and raw != "":
            if isinstance(raw, int) and not isinstance(raw, bool):
                return 1 if raw > 0 else (-1 if raw < 0 else 1)
            txt = str(raw).strip().upper()
            if txt in ("BUY", "B", "1", "+1"):
                return 1
            if txt in ("SELL", "S", "-1"):
                return -1
    if mid_e8 > 0 and evt.get("px_e8") is not None:
        return 1 if _as_int(evt["px_e8"], "px_e8") >= mid_e8 else -1
    return 1


def _symbol_event_stream(
    sym: str, files: list[Path], start_ms: int | None, end_ms: int | None, end_inclusive: bool
) -> Iterator[TapeEvent]:
    for fpath in files:
        with gzip.open(fpath, "rt", encoding="utf-8") as handle:
            for raw_line in handle:
                if not (line := raw_line.strip()):
                    continue
                evt = json.loads(line)
                ex_ms = _extract_ex_ms(evt)
                if start_ms is not None and ex_ms < start_ms:
                    continue
                if end_ms is not None and (ex_ms > end_ms if end_inclusive else ex_ms >= end_ms):
                    continue
                ns = _as_int(evt["ns"], "ns") if evt.get("ns") is not None else ex_ms * 1_000_000
                seq = _as_int(evt["seq"], "seq") if evt.get("seq") is not None else 0
                yield TapeEvent(ex_ms, ns, sym, seq, str(evt.get("ch") or ""), evt)


def iter_tape_events(
    tape_dir: str | Path, symbols: Iterable[str] | None = None,
    start_ms: int | None = None, end_ms: int | None = None, *, end_inclusive: bool = False,
) -> Iterator[TapeEvent]:
    """Deterministically k-way merge per-symbol .jsonl.gz streams ordered by (ex_ms, ns, symbol, seq)."""
    root = Path(tape_dir).resolve()
    wanted = set(symbols) if symbols is not None else None
    grouped: dict[str, list[Path]] = {}
    for fpath in root.rglob("*.jsonl.gz"):
        if fpath.is_file() and fpath.name.endswith(".jsonl.gz") and (wanted is None or fpath.name[:-9] in wanted):
            grouped.setdefault(fpath.name[:-9], []).append(fpath)
    heap: list[tuple[int, int, str, int, int, TapeEvent, Iterator[TapeEvent]]] = []
    tie = 0
    for sym in sorted(grouped):
        it = _symbol_event_stream(sym, sorted(grouped[sym], key=lambda p: p.relative_to(root).as_posix()), start_ms, end_ms, end_inclusive)
        if (first := next(it, None)) is not None:
            heapq.heappush(heap, (first.ex_ms, first.ns, first.symbol, first.seq, tie, first, it))
            tie += 1
    while heap:
        _, _, _, _, _, ev, it = heapq.heappop(heap)
        yield ev
        if (nxt := next(it, None)) is not None:
            heapq.heappush(heap, (nxt.ex_ms, nxt.ns, nxt.symbol, nxt.seq, tie, nxt, it))
            tie += 1


class L2Book:
    """Exact E8 L2 orderbook reconstructor with Stoikov micro-price, walk, OFI, and Geom."""

    def __init__(self, symbol: str, tick_size_e8: int, clip_usd_e8: int = WALK_CLIP_USD_E8) -> None:
        self.symbol, self.tick_size_e8, self.clip_usd_e8 = symbol, _as_int(tick_size_e8, "tick_size_e8"), _as_int(clip_usd_e8, "clip_usd_e8")
        self.bids: dict[int, int] = {}; self.asks: dict[int, int] = {}; self.synced = False
        self._prev_top_bids: list[tuple[int, int]] = []; self._prev_top_asks: list[tuple[int, int]] = []
        self._prev_ms: int | None = None; self._ofi_win: dict[int, int] = {w: 0 for w in _OFI_WINDOWS_MS}
        self.last_snap = BookSnapshot(False, False, 0, 0, 0, 0, 0, 0, None, None, 0, 0, 0, 0, 0, 0, 0, 0)

    def reset_sync(self) -> None: self.synced = False
    def qty_at(self, side: int, px_e8: int) -> int: return self.bids.get(px_e8, 0) if side == 1 else self.asks.get(px_e8, 0)

    def _update_ofi(self, top_bids: list[tuple[int, int]], top_asks: list[tuple[int, int]], ex_ms: int) -> tuple[int, int, int, int]:
        step_e8 = 0
        if self._prev_top_bids and self._prev_top_asks and top_bids and top_asks:
            w_sum = denom = 0
            for i in range(min(len(OFI_WEIGHTS_E8), len(top_bids), len(self._prev_top_bids), len(top_asks), len(self._prev_top_asks))):
                (bp, bq), (pbp, pbq) = top_bids[i], self._prev_top_bids[i]
                (ap, aq), (pap, paq) = top_asks[i], self._prev_top_asks[i]
                db = bq if bp > pbp else ((bq - pbq) if bp == pbp else -pbq)
                da = -aq if ap < pap else ((paq - aq) if ap == pap else paq)
                w_sum += mul_e8(OFI_WEIGHTS_E8[i], db + da)
                denom += bq + aq
            if denom > 0:
                step_e8 = div_e8(w_sum, denom)
        dt = max(0, ex_ms - self._prev_ms) if self._prev_ms is not None else 0
        for w_ms in _OFI_WINDOWS_MS:
            decay = div_e8(w_ms, w_ms + dt) if self._prev_ms is not None else E8
            self._ofi_win[w_ms] = max(-5 * E8, min(5 * E8, mul_e8(self._ofi_win[w_ms], decay) + step_e8))
        self._prev_top_bids, self._prev_top_asks, self._prev_ms = top_bids[:5], top_asks[:5], ex_ms
        blend = div_round_half_even(50 * self._ofi_win[500] + 30 * self._ofi_win[3_000] + 20 * self._ofi_win[15_000], 100)
        return self._ofi_win[500], self._ofi_win[3_000], self._ofi_win[15_000], blend

    def apply_ob50(self, evt: dict[str, Any], ex_ms: int) -> BookSnapshot:
        if evt.get("t") == "s":
            self.bids.clear(); self.asks.clear(); self.synced = True
        for book, raw in ((self.bids, evt.get("b")), (self.asks, evt.get("a"))):
            for px_raw, qty_raw in raw or ():
                px, qty = _as_int(px_raw, "px"), _as_int(qty_raw, "qty")
                book.pop(px, None) if qty <= 0 else book.__setitem__(px, qty)
        if not self.synced or not self.bids or not self.asks:
            self.last_snap = BookSnapshot(False, False, 0, 0, 0, 0, 0, 0, None, None, 0, 0, 0, 0, 0, 0, 0, 0)
            return self.last_snap
        best_bid, best_ask = max(self.bids), min(self.asks)
        if best_bid >= best_ask:
            self.last_snap = BookSnapshot(False, True, best_bid, best_ask, 0, 0, 0, 0, None, None, 0, 0, 0, 0, 0, 0, 0, 0)
            return self.last_snap
        mid_e8 = compute_mid_e8(best_bid, best_ask)
        vb, va = self.bids[best_bid], self.asks[best_ask]
        micro_e8 = best_bid + mul_e8(best_ask - best_bid, div_e8(vb, vb + va))
        spread_bps, spread_ticks = bps_e8(best_ask - best_bid, mid_e8), (div_e8(best_ask - best_bid, self.tick_size_e8) if self.tick_size_e8 > 0 else 0)
        bid_lvls, ask_lvls = sorted(self.bids.items(), reverse=True), sorted(self.asks.items())
        wa, wb = walk_book_bps_e8(ask_lvls, mid_e8, self.clip_usd_e8, "ask"), walk_book_bps_e8(bid_lvls, mid_e8, self.clip_usd_e8, "bid")
        db, da = depth_within_bps_usd_e8(bid_lvls, mid_e8, DEPTH_BAND_BPS_E8, "bid"), depth_within_bps_usd_e8(ask_lvls, mid_e8, DEPTH_BAND_BPS_E8, "ask")
        o500, o3s, o15s, ofi_e8 = self._update_ofi(bid_lvls[:5], ask_lvls[:5], ex_ms)
        b10, a10 = sum(q for _, q in bid_lvls[:10]), sum(q for _, q in ask_lvls[:10])
        x_geom_e8 = div_e8(div_e8(b10 - a10, max(b10 + a10, 1)), max(spread_ticks, E8))
        self.last_snap = BookSnapshot(True, False, best_bid, best_ask, mid_e8, micro_e8, spread_bps, spread_ticks, wa, wb, db, da, min(db, da), o500, o3s, o15s, ofi_e8, x_geom_e8)
        return self.last_snap


class FifoQueueManager:
    """Conservative Limit PostOnly queue simulator with RTT latency and <=25% cancel credit."""

    def __init__(self, rtt_ms: int = 25) -> None:
        self.rtt_ms = _as_int(rtt_ms, "rtt_ms")
        self.orders: dict[str, FifoOrder] = {}

    def submit_order(self, order_id: str, symbol: str, side: int, px_e8: int, qty_e8: int, now_ms: int, ttl_duration_ms: int = 3_800, role: str = "ENTRY") -> FifoOrder:
        order = FifoOrder(order_id, symbol, side, px_e8, qty_e8, now_ms, now_ms + self.rtt_ms, now_ms + ttl_duration_ms, "PENDING_SUBMIT", role=role)
        self.orders[order_id] = order; return order
    def request_cancel(self, order_id: str, now_ms: int) -> bool:
        o = self.orders.get(order_id)
        if o is None or o.state not in ("PENDING_SUBMIT", "RESTING") or o.cancel_active_ms is not None: return False
        o.cancel_sent_ms, o.cancel_active_ms = now_ms, now_ms + self.rtt_ms; return True
    def active_orders_for(self, symbol: str) -> list[FifoOrder]:
        return [o for o in self.orders.values() if o.symbol == symbol and o.state in ("PENDING_SUBMIT", "RESTING")]

    def advance_time(self, now_ms: int, book: L2Book) -> list[FifoOrder]:
        changed, snap = [], book.last_snap
        for o in self.orders.values():
            if o.symbol != book.symbol or o.state not in ("PENDING_SUBMIT", "RESTING"):
                continue
            if o.state == "PENDING_SUBMIT" and now_ms >= o.active_ms:
                if o.cancel_active_ms is not None and now_ms >= o.cancel_active_ms:
                    o.state = "CANCELED"; changed.append(o); continue
                if snap.valid and ((o.side == 1 and o.px_e8 >= snap.best_ask_e8) or (o.side == -1 and o.px_e8 <= snap.best_bid_e8)):
                    o.state, o.reject_reason = "REJECTED", "POSTONLY_CROSS_REJECT"; changed.append(o); continue
                vis = book.qty_at(o.side, o.px_e8)
                o.state, o.queue_initial_qty_e8, o.queue_ahead_qty_e8 = "RESTING", vis, vis
                o.is_penny_jump, o._last_book_qty_e8, o._traded_since_ob_e8 = (vis == 0), vis, 0
                changed.append(o)
            if o.state == "RESTING":
                if o.cancel_active_ms is not None and now_ms >= o.cancel_active_ms:
                    o.state = "CANCELED"; changed.append(o)
                elif now_ms >= o.ttl_ms:
                    o.state = "EXPIRED"; changed.append(o)
        return changed

    def on_book_update(self, now_ms: int, book: L2Book) -> list[FifoOrder]:
        changed = self.advance_time(now_ms, book)
        for o in self.orders.values():
            if o.symbol == book.symbol and o.state == "RESTING":
                new_vis = book.qty_at(o.side, o.px_e8)
                unexplained = max(0, max(0, o._last_book_qty_e8 - new_vis) - o._traded_since_ob_e8)
                o.queue_ahead_qty_e8 = max(0, o.queue_ahead_qty_e8 - mul_e8(unexplained, CANCEL_CREDIT_MAX_E8))
                o._last_book_qty_e8, o._traded_since_ob_e8 = new_vis, 0
        return changed

    def on_trade(self, now_ms: int, symbol: str, px_e8: int, qty_e8: int, trade_side: int, book: L2Book) -> list[FifoOrder]:
        self.advance_time(now_ms, book); filled: list[FifoOrder] = []
        if qty_e8 <= 0: return filled
        for o in self.orders.values():
            if o.symbol != symbol or o.state != "RESTING": continue
            through = (o.side == 1 and px_e8 < o.px_e8) or (o.side == -1 and px_e8 > o.px_e8)
            at_lvl = px_e8 == o.px_e8 and ((o.side == 1 and trade_side == -1) or (o.side == -1 and trade_side == 1))
            if through:
                o.queue_ahead_qty_e8, o._extra_traded_e8 = 0, o.qty_e8
                o.filled_qty_e8, o.state, o.fill_ms, o.fill_px_e8 = o.qty_e8, "FILLED", now_ms, o.px_e8; filled.append(o)
            elif at_lvl:
                o._traded_since_ob_e8 += qty_e8
                if qty_e8 <= o.queue_ahead_qty_e8: o.queue_ahead_qty_e8 -= qty_e8
                else:
                    o._extra_traded_e8 += qty_e8 - o.queue_ahead_qty_e8; o.queue_ahead_qty_e8 = 0
                    if o._extra_traded_e8 >= o.qty_e8:
                        o.filled_qty_e8, o.state, o.fill_ms, o.fill_px_e8 = o.qty_e8, "FILLED", now_ms, o.px_e8; filled.append(o)
        return filled


def _run_self_test() -> int:
    src = Path(__file__).read_text(encoding="utf-8")
    assert not re.search(r"\bflo" + r"at\s*\(", src)
    _flt = type((1).__truediv__(2))
    for node in ast.walk(ast.parse(src, filename=__file__)):
        assert not isinstance(node, ast.Div) and not (isinstance(node, ast.Constant) and isinstance(node.value, _flt))
    bk = L2Book("UV1USDT", parse_e8("0.01"))
    t0 = 1_766_400_000_000
    snap = bk.apply_ob50({"t": "s", "b": [[parse_e8("100.00"), 10 * E8], [parse_e8("99.99"), 20 * E8]], "a": [[parse_e8("100.02"), 30 * E8], [parse_e8("100.03"), 20 * E8]]}, t0)
    assert snap.valid and snap.spread_ticks_e8 == 2 * E8 and snap.micro_e8 == parse_e8("100.005")
    qm = FifoQueueManager(rtt_ms=25)
    rej = qm.submit_order("O_CROSS", "UV1USDT", 1, parse_e8("100.02"), 2 * E8, t0)
    assert not qm.on_trade(t0 + 10, "UV1USDT", parse_e8("100.02"), 5 * E8, -1, bk)
    qm.advance_time(t0 + 25, bk)
    assert rej.state == "REJECTED" and rej.reject_reason == "POSTONLY_CROSS_REJECT"
    ord1 = qm.submit_order("O_BID", "UV1USDT", 1, parse_e8("100.00"), 2 * E8, t0 + 30)
    qm.advance_time(t0 + 55, bk)
    assert ord1.state == "RESTING" and ord1.queue_ahead_qty_e8 == 10 * E8
    bk.apply_ob50({"t": "d", "b": [[parse_e8("100.00"), 2 * E8]], "a": []}, t0 + 60)
    qm.on_book_update(t0 + 60, bk)
    assert ord1.queue_ahead_qty_e8 == 8 * E8
    assert not qm.on_trade(t0 + 70, "UV1USDT", parse_e8("100.00"), 8 * E8, -1, bk) and ord1.queue_ahead_qty_e8 == 0
    assert len(qm.on_trade(t0 + 80, "UV1USDT", parse_e8("100.00"), 2 * E8, -1, bk)) == 1 and ord1.state == "FILLED"
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        write_json_canonical(Path(root, "session_manifest.json"), {"anchor_symbol": "ANCHOR0USDT", "clip_usd_e8": 200 * E8, "symbols": [{"symbol": "ANCHOR0USDT", "role": "REGIME_ANCHOR", "tick_size_e8": parse_e8("0.1")}, {"symbol": "UV1USDT", "role": "UV_CANDIDATE", "tick_size_e8": parse_e8("0.01")}]})
        for sym, dt in (("UV1USDT", 5), ("ANCHOR0USDT", 0)):
            p = Path(root, "2026-12-22", "10", f"{sym}.jsonl.gz"); p.parent.mkdir(parents=True, exist_ok=True)
            with gzip.GzipFile(p, mode="wb", mtime=0) as gz:
                gz.write((json.dumps({"ch": "ob50", "t": "s", "seq": 1, "ex_ms": t0 + dt, "ns": (t0 + dt) * 1_000_000, "b": [[100 * E8, E8]], "a": [[101 * E8, E8]]}) + "\n").encode("utf-8"))
        _, _, fms, mms, lms = load_tape_metadata(root)
        assert (fms, mms, lms) == (t0, (t0 + t0 + 5) // 2, t0 + 5) and [e.symbol for e in iter_tape_events(root)] == ["ANCHOR0USDT", "UV1USDT"]
    print(json.dumps({"self_test": "PASS", "ast_zero_float": True, "micro_e8": snap.micro_e8}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VORTEX-6-HFT-UV FIFO L2 book engine")
    parser.add_argument("--self-test", action="store_true", help="Run offline FIFO L2 self-tests")
    return _run_self_test() if parser.parse_args(argv).self_test else (parser.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
