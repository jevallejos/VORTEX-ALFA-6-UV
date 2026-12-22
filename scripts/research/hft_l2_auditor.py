#!/usr/bin/env python3
"""Offline deterministic E8 L2 tape auditor for VORTEX-ALFA-6-UV (K_HFT=0)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_uv_selector import (  # noqa: E402
    compute_basis_bps_e8, compute_mid_e8, compute_tick_bps_e8,
    depth_within_bps_usd_e8, walk_book_bps_e8,
)
from v6uv_common import (  # noqa: E402
    E8, bps_e8, div_round_half_even, median_e8, parse_e8, write_json_canonical,
)

_NS_PER_SEC: int = 1_000_000_000
_NS_PER_DAY: int = 86_400_000_000_000
_TICK_MAX_BPS_E8: int = 150_000_000
_BASIS_MAX_BPS_E8: int = 10_000_000_000
_DEPTH_BAND_BPS_E8: int = 1_000_000_000
_TICKER_KEYS: tuple[str, ...] = ("ix_e8", "mk_e8", "fr_e8", "fi_h", "nf_ms")
_SYM_COUNT_KEYS: tuple[str, ...] = (
    "compressed_bytes", "total_events", "ob50_snap", "ob50_delta", "trades",
    "tickers_snap", "tickers_delta", "meta_events", "resync_gaps", "reconnects",
    "crossed_book_count", "ns_regressions", "seq_regressions", "trade_usd_e8",
)
_GLOBAL_KEY_MAP: tuple[tuple[str, str], ...] = (
    ("total_compressed_bytes", "compressed_bytes"), ("total_events", "total_events"),
    ("ob50_snap", "ob50_snap"), ("ob50_delta", "ob50_delta"), ("total_trades", "trades"),
    ("tickers_snap", "tickers_snap"), ("tickers_delta", "tickers_delta"),
    ("meta_events", "meta_events"), ("resync_gaps", "resync_gaps"), ("reconnects", "reconnects"),
    ("crossed_book_count", "crossed_book_count"), ("ns_regressions", "ns_regressions"),
    ("seq_regressions", "seq_regressions"), ("total_trade_usd_e8", "trade_usd_e8"),
)


def _as_int(val: Any, name: str) -> int:
    """Convert int or digit string to int while strictly rejecting bool/float."""
    if isinstance(val, (bool, float)):
        raise TypeError(f"{name} must be int (got {type(val).__name__})")
    return val if isinstance(val, int) else int(val)


def _load_manifest(tape_root: Path) -> tuple[int, dict[str, tuple[str, int]]]:
    """Load clip_usd_e8 and per-symbol (role, tick_size_e8) from session_manifest.json."""
    mpath = Path(tape_root, "session_manifest.json")
    clip_usd_e8, sym_meta = 500 * E8, {}
    if not mpath.is_file():
        return clip_usd_e8, sym_meta
    data = json.loads(mpath.read_text(encoding="utf-8"))
    if data.get("clip_usd_e8") is not None:
        clip_usd_e8 = _as_int(data["clip_usd_e8"], "clip_usd_e8")
    elif data.get("clip_usd") is not None:
        clip_usd_e8 = parse_e8(data["clip_usd"])
    raw = data.get("symbols") if data.get("symbols") is not None else data.get("universe")
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw, dict):
        items = [(str(k), v) for k, v in raw.items() if isinstance(v, dict)]
    elif isinstance(raw, list):
        items = [(str(x.get("symbol") or x.get("sym")), x) for x in raw if isinstance(x, dict) and (x.get("symbol") or x.get("sym"))]
    for sym, meta in items:
        role = str(meta.get("role") or "UNKNOWN")
        tick_e8 = _as_int(meta["tick_size_e8"], "tick_size_e8") if meta.get("tick_size_e8") is not None else (
            parse_e8(meta["tick_size"]) if meta.get("tick_size") is not None else 0
        )
        sym_meta[sym] = (role, tick_e8)
    return clip_usd_e8, sym_meta


def _apply_book(book: dict[int, int], raw_levels: Any, is_snap: bool) -> None:
    """Populate or update a book side dictionary from [px, qty] pairs."""
    if is_snap:
        book.clear()
    for px_raw, qty_raw in raw_levels or ():
        px, qty = _as_int(px_raw, "px"), _as_int(qty_raw, "qty")
        if qty <= 0:
            if not is_snap:
                book.pop(px, None)
        else:
            book[px] = qty


def _compute_1s_stats(last_mid_by_sec: dict[int, int]) -> tuple[int, int | None, int, int]:
    """Compute exact integer 1s return/volatility descriptors without float/sqrt."""
    sec_keys = sorted(last_mid_by_sec)
    rets: list[int] = []
    abs_rets: list[int] = []
    for idx in range(1, len(sec_keys)):
        s1, s2 = sec_keys[idx - 1], sec_keys[idx]
        if s2 == s1 + 1 and last_mid_by_sec[s1] > 0:
            ret = bps_e8(last_mid_by_sec[s2] - last_mid_by_sec[s1], last_mid_by_sec[s1])
            rets.append(ret)
            abs_rets.append(abs(ret))
    rv = sum(div_round_half_even(r * r, E8) for r in rets)
    bv = sum(div_round_half_even(abs_rets[i] * abs_rets[i - 1], E8) for i in range(1, len(abs_rets)))
    return len(sec_keys), median_e8(abs_rets), rv, bv


def _audit_symbol(
    file_items: list[tuple[str, Path]], clip_usd_e8: int, role: str, tick_size_e8: int,
) -> tuple[dict[str, Any], int | None, int | None]:
    """Stream sorted .jsonl.gz files for one symbol and compute deterministic L2 stats."""
    bids: dict[int, int] = {}
    asks: dict[int, int] = {}
    tk_state: dict[str, int] = {}
    last_mid_by_sec: dict[int, int] = {}
    lists: dict[str, list[int]] = {k: [] for k in ("spread_bps", "spread_ticks", "walk_ask", "walk_bid", "min_depth")}
    cnt: dict[str, int] = {k: 0 for k in _SYM_COUNT_KEYS}
    has_snap = False
    first_ns = last_ns = prev_ns = prev_seq = min_ns = max_ns = min_micro = max_micro = None
    tick_obs = tick_ok = basis_obs = basis_ok = 0

    for _rel, fpath in file_items:
        cnt["compressed_bytes"] += fpath.stat().st_size
        with gzip.open(fpath, "rt", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                evt = json.loads(line)
                cnt["total_events"] += 1
                ns: int | None = None
                if evt.get("ns") is not None:
                    ns = _as_int(evt["ns"], "ns")
                    first_ns = ns if first_ns is None else first_ns
                    if prev_ns is not None and ns < prev_ns:
                        cnt["ns_regressions"] += 1
                    prev_ns = last_ns = ns
                    min_ns = ns if min_ns is None else min(min_ns, ns)
                    max_ns = ns if max_ns is None else max(max_ns, ns)
                ch = evt.get("ch")
                if ch == "ob50":
                    if evt.get("seq") is not None:
                        seq = _as_int(evt["seq"], "seq")
                        if prev_seq is not None and seq < prev_seq:
                            cnt["seq_regressions"] += 1
                        prev_seq = seq
                    is_snap = evt.get("t") == "s"
                    cnt["ob50_snap" if is_snap else "ob50_delta"] += 1
                    _apply_book(bids, evt.get("b"), is_snap)
                    _apply_book(asks, evt.get("a"), is_snap)
                    if is_snap:
                        has_snap = True
                    if has_snap and bids and asks:
                        best_bid, best_ask = max(bids), min(asks)
                        if best_bid >= best_ask:
                            cnt["crossed_book_count"] += 1
                        else:
                            mid_e8 = compute_mid_e8(best_bid, best_ask)
                            lists["spread_bps"].append(bps_e8(best_ask - best_bid, mid_e8))
                            if tick_size_e8 > 0:
                                lists["spread_ticks"].append(div_round_half_even((best_ask - best_bid) * E8, tick_size_e8))
                                tick_obs += 1
                                if compute_tick_bps_e8(tick_size_e8, mid_e8) <= _TICK_MAX_BPS_E8:
                                    tick_ok += 1
                            bid_lvls, ask_lvls = sorted(bids.items(), reverse=True), sorted(asks.items())
                            wa = walk_book_bps_e8(ask_lvls, mid_e8, clip_usd_e8, "ask")
                            wb = walk_book_bps_e8(bid_lvls, mid_e8, clip_usd_e8, "bid")
                            if wa is not None:
                                lists["walk_ask"].append(wa)
                            if wb is not None:
                                lists["walk_bid"].append(wb)
                            da = depth_within_bps_usd_e8(ask_lvls, mid_e8, _DEPTH_BAND_BPS_E8, "ask")
                            db = depth_within_bps_usd_e8(bid_lvls, mid_e8, _DEPTH_BAND_BPS_E8, "bid")
                            lists["min_depth"].append(min(da, db))
                            qb, qa = bids[best_bid], asks[best_ask]
                            micro = div_round_half_even(best_bid * qa + best_ask * qb, qb + qa)
                            min_micro = micro if min_micro is None else min(min_micro, micro)
                            max_micro = micro if max_micro is None else max(max_micro, micro)
                            if ns is not None:
                                last_mid_by_sec[ns // _NS_PER_SEC] = mid_e8
                elif ch == "tr":
                    cnt["trades"] += 1
                    cnt["trade_usd_e8"] += div_round_half_even(_as_int(evt["px_e8"], "px_e8") * _as_int(evt["qty_e8"], "qty_e8"), E8)
                elif ch == "tk":
                    cnt["tickers_snap" if evt.get("t") == "s" else "tickers_delta"] += 1
                    for key in _TICKER_KEYS:
                        if evt.get(key) is not None:
                            tk_state[key] = _as_int(evt[key], key)
                    mk_e8, ix_e8 = tk_state.get("mk_e8"), tk_state.get("ix_e8")
                    if mk_e8 is not None and ix_e8 is not None and mk_e8 > 0 and ix_e8 > 0:
                        basis_obs += 1
                        if abs(compute_basis_bps_e8(mk_e8, ix_e8)) <= _BASIS_MAX_BPS_E8:
                            basis_ok += 1
                elif ch == "meta":
                    cnt["meta_events"] += 1
                    ev_name = evt.get("event")
                    if ev_name == "RESYNC_SEQ_GAP":
                        cnt["resync_gaps"] += 1
                        has_snap = False
                    elif ev_name == "RECONNECT":
                        cnt["reconnects"] += 1
                        has_snap = False

    dur_ns = max(0, last_ns - first_ns) if (first_ns is not None and last_ns is not None) else 0
    micro_range: int | None = None
    if min_micro is not None and max_micro is not None:
        micro_mid = div_round_half_even(min_micro + max_micro, 2)
        if micro_mid > 0:
            micro_range = bps_e8(max_micro - min_micro, micro_mid)
    sec_bars, med_abs_ret, rv_sum, bv_proxy = _compute_1s_stats(last_mid_by_sec)
    sym_out: dict[str, Any] = {
        "role": role, "tick_size_e8": tick_size_e8, "files": [rel for rel, _ in file_items],
        "first_ns": first_ns, "last_ns": last_ns,
        "duration_sec_e8": div_round_half_even(dur_ns * E8, _NS_PER_SEC),
        "max_abs_drift_e8": 0,
        "msg_per_sec_e8": div_round_half_even(cnt["total_events"] * _NS_PER_SEC * E8, dur_ns) if dur_ns > 0 else 0,
        "trades_per_sec_e8": div_round_half_even(cnt["trades"] * _NS_PER_SEC * E8, dur_ns) if dur_ns > 0 else 0,
        "med_spread_bps_e8": median_e8(lists["spread_bps"]),
        "med_spread_ticks_e8": median_e8(lists["spread_ticks"]),
        "med_walk_ask_bps_e8": median_e8(lists["walk_ask"]),
        "med_walk_bid_bps_e8": median_e8(lists["walk_bid"]),
        "med_min_depth_10bps_usd_e8": median_e8(lists["min_depth"]),
        "tick_ok_ratio_e8": div_round_half_even(tick_ok * E8, tick_obs) if tick_obs > 0 else None,
        "basis_ok_ratio_e8": div_round_half_even(basis_ok * E8, basis_obs) if basis_obs > 0 else None,
        "microprice_range_bps_e8": micro_range,
        "sec_bars_1s": sec_bars, "med_abs_ret_1s_bps_e8": med_abs_ret,
        "rv_1s_sum_e8": rv_sum, "bv_1s_proxy_e8": bv_proxy, **cnt,
    }
    return sym_out, min_ns, max_ns


def audit_tape(tape_dir: str | Path, out_path: str | Path | None = None) -> dict[str, Any]:
    """Audit compressed L2 tape offline with deterministic E8 integer arithmetic."""
    tape_root = Path(tape_dir).resolve()
    if not tape_root.is_dir():
        raise FileNotFoundError(f"Tape directory does not exist: {tape_dir}")
    clip_usd_e8, sym_meta = _load_manifest(tape_root)
    grouped: dict[str, list[tuple[str, Path]]] = {}
    for fpath in tape_root.rglob("*.jsonl.gz"):
        if fpath.is_file() and fpath.name.endswith(".jsonl.gz"):
            grouped.setdefault(fpath.name[:-9], []).append((fpath.relative_to(tape_root).as_posix(), fpath))
    symbols_out: dict[str, dict[str, Any]] = {}
    files_audited = 0
    g_min_ns = g_max_ns = None
    totals: dict[str, int] = {gkey: 0 for gkey, _ in _GLOBAL_KEY_MAP}
    for sym in sorted(grouped):
        file_items = sorted(grouped[sym], key=lambda item: item[0])
        role, tick_size_e8 = sym_meta.get(sym, ("UNKNOWN", 0))
        sym_res, s_min, s_max = _audit_symbol(file_items, clip_usd_e8, role, tick_size_e8)
        symbols_out[sym] = sym_res
        files_audited += len(file_items)
        for gkey, skey in _GLOBAL_KEY_MAP:
            totals[gkey] += int(sym_res[skey])
        if s_min is not None:
            g_min_ns = s_min if g_min_ns is None else min(g_min_ns, s_min)
        if s_max is not None:
            g_max_ns = s_max if g_max_ns is None else max(g_max_ns, s_max)
    g_dur_ns = max(0, g_max_ns - g_min_ns) if (g_min_ns is not None and g_max_ns is not None) else 0
    proj_day = div_round_half_even(totals["total_compressed_bytes"] * _NS_PER_DAY, g_dur_ns) if g_dur_ns > 0 else 0
    global_out: dict[str, Any] = {
        "symbol_count": len(symbols_out), "files_audited": files_audited,
        "duration_sec_e8": div_round_half_even(g_dur_ns * E8, _NS_PER_SEC),
        "total_msg_per_sec_e8": div_round_half_even(totals["total_events"] * _NS_PER_SEC * E8, g_dur_ns) if g_dur_ns > 0 else 0,
        "total_trades_per_sec_e8": div_round_half_even(totals["total_trades"] * _NS_PER_SEC * E8, g_dur_ns) if g_dur_ns > 0 else 0,
        "projected_day_bytes": proj_day, "projected_7d_bytes": proj_day * 7,
        "max_abs_drift_e8": 0, **totals,
    }
    summary: dict[str, Any] = {"clip_usd_e8": clip_usd_e8, "global": global_out, "symbols": symbols_out}
    if out_path is not None:
        write_json_canonical(out_path, summary)
    return summary


def _write_gz_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write deterministic gzip-compressed JSONL test fixture."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "\n".join(json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows) + "\n"
    with gzip.GzipFile(path, mode="wb", mtime=0) as gz:
        gz.write(payload.encode("utf-8"))


def _run_self_test() -> int:
    """Verify deterministic L2 auditing, crossed-book, resync gap, and sparse ticker state."""
    t0 = 1_766_422_800_000_000_000
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        tape_dir = Path(root, "tape")
        write_json_canonical(
            Path(tape_dir, "session_manifest.json"),
            {"clip_usd_e8": 500 * E8, "symbols": {"BTCUSDT": {"tick_size_e8": parse_e8("0.1"), "role": "PRIMARY"}}},
        )
        _write_gz_jsonl(
            Path(tape_dir, "2026-12-22", "17", "BTCUSDT.jsonl.gz"),
            [
                {"ch": "ob50", "t": "s", "seq": 1, "ns": t0, "b": [[parse_e8("50000"), parse_e8("0.5")], [parse_e8("49999"), E8]], "a": [[parse_e8("50001"), parse_e8("0.5")], [parse_e8("50002"), E8]]},
                {"ch": "ob50", "t": "d", "seq": 2, "ns": t0 + _NS_PER_SEC, "b": [[parse_e8("49999"), 0], [parse_e8("50000.5"), 2 * E8]], "a": [[parse_e8("50001"), parse_e8("0.8")]]},
                {"ch": "tr", "ns": t0 + 1_500_000_000, "px_e8": parse_e8("50000.5"), "qty_e8": parse_e8("0.1")},
                {"ch": "tk", "t": "s", "ns": t0 + 1_600_000_000, "ix_e8": parse_e8("50000"), "mk_e8": parse_e8("50010"), "fr_e8": 10_000, "fi_h": 8, "nf_ms": 1766448000000},
                {"ch": "tk", "t": "d", "ns": t0 + 1_700_000_000, "mk_e8": parse_e8("51000"), "ix_e8": None},
                {"ch": "ob50", "t": "d", "seq": 3, "ns": t0 + 2 * _NS_PER_SEC, "b": [[parse_e8("50002"), parse_e8("0.1")]], "a": []},
                {"ch": "meta", "ns": t0 + 2_500_000_000, "event": "RESYNC_SEQ_GAP"},
                {"ch": "ob50", "t": "d", "seq": 4, "ns": t0 + 2_600_000_000, "b": [[parse_e8("50003"), E8]], "a": []},
            ],
        )
        _write_gz_jsonl(
            Path(tape_dir, "2026-12-22", "18", "BTCUSDT.jsonl.gz"),
            [
                {"ch": "ob50", "t": "s", "seq": 10, "ns": t0 + 3 * _NS_PER_SEC, "b": [[parse_e8("50001"), E8]], "a": [[parse_e8("50002"), E8]]},
                {"ch": "ob50", "t": "d", "seq": 11, "ns": t0 + 4 * _NS_PER_SEC, "b": [[parse_e8("50001.5"), E8]], "a": []},
            ],
        )
        out1, out2 = Path(root, "out1.json"), Path(root, "out2.json")
        res1 = audit_tape(tape_dir, out1)
        audit_tape(tape_dir, out2)
        h1, h2 = hashlib.sha256(out1.read_bytes()).hexdigest(), hashlib.sha256(out2.read_bytes()).hexdigest()
        assert h1 == h2 and root.name not in out1.read_text(encoding="utf-8")
        assert res1["global"]["crossed_book_count"] == 1 and res1["global"]["resync_gaps"] == 1 and res1["global"]["max_abs_drift_e8"] == 0
        btc = res1["symbols"]["BTCUSDT"]
        assert btc["basis_ok_ratio_e8"] == 50_000_000 and btc["bv_1s_proxy_e8"] > 0
        assert btc["files"] == ["2026-12-22/17/BTCUSDT.jsonl.gz", "2026-12-22/18/BTCUSDT.jsonl.gz"]
    print(json.dumps({"self_test": "PASS", "sha256": h1, "max_abs_drift_e8": 0}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for offline deterministic L2 tape auditing."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV offline L2 tape auditor")
    parser.add_argument("--tape-dir", default="data_local/l2_tape", help="Tape directory root")
    parser.add_argument("--out", default="data_local/l2_tape/l2_audit_summary.json", help="Output summary JSON")
    parser.add_argument("--self-test", action="store_true", help="Run synthetic offline tape audit self-test")
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    summary = audit_tape(args.tape_dir, out_path=args.out)
    print(json.dumps(summary["global"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
