#!/usr/bin/env python3
"""Live Bybit V5 L2 orderbook.50, publicTrade, and tickers E8 tape recorder (Phase 0H-A)."""

from __future__ import annotations

import argparse, gzip, json, signal, sys, tempfile, threading, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from hft_ws_client import HftWsClient, WsClosedError, WsError, chunk_topics
from v6uv_common import E8, parse_e8, write_json_canonical
from v6uv_progress import ProgressBar

DEFAULT_WS_URL: str = "wss://stream.bybit.com/v5/public/linear"
PING_INTERVAL_NS, FLUSH_INTERVAL_NS, STALE_TIMEOUT_NS = 20_000_000_000, 5_000_000_000, 45_000_000_000
base_wall_ns, base_mono_ns = time.time_ns(), time.monotonic_ns()


def now_ns() -> int:
    """Return monotonic UTC nanosecond timestamp without NTP step regression."""
    return base_wall_ns + (time.monotonic_ns() - base_mono_ns)


class HourlyTapeWriter:
    """Per-symbol UTC hourly rotating gzipped canonical JSONL tape writer."""

    def __init__(self, out_dir: str | Path) -> None:
        self.out_dir = Path(out_dir)
        self._handles: dict[str, tuple[tuple[str, str], Any]] = {}

    def write_event(self, sym: str, evt: dict[str, Any], ns: int) -> None:
        """Serialize canonical event JSONL and append to sym's UTC YYYY-MM-DD/HH gzip tape."""
        dt = datetime.fromtimestamp(ns // 1_000_000_000, tz=timezone.utc)
        bucket = (dt.strftime("%Y-%m-%d"), dt.strftime("%H"))
        entry = self._handles.get(sym)
        if entry is not None and entry[0] != bucket:
            entry[1].flush()
            entry[1].close()
            entry = None
        if entry is None:
            target = self.out_dir.joinpath(bucket[0], bucket[1], f"{sym}.jsonl.gz")
            target.parent.mkdir(parents=True, exist_ok=True)
            entry = (bucket, gzip.open(target, "ab"))
            self._handles[sym] = entry
        entry[1].write((json.dumps(evt, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8"))

    def flush_all(self) -> None:
        """Flush all currently open per-symbol gzip handles."""
        for _, handle in self._handles.values():
            handle.flush()

    def close_all(self) -> None:
        """Flush and close all open per-symbol gzip handles."""
        try:
            for _, handle in list(self._handles.values()):
                try:
                    handle.flush()
                finally:
                    handle.close()
        finally:
            self._handles.clear()


def parse_ob50_message(
    msg: dict[str, Any], ns: int, book_state: dict[str, dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], bool]:
    """Parse Bybit orderbook.50 snapshot/delta into E8 events or RESYNC_SEQ_GAP meta."""
    sym, d = str(msg.get("topic", "")).rsplit(".", 1)[-1], msg["data"]
    mtype, u, seq, ex_ms = msg.get("type", ""), int(d["u"]), int(d["seq"]), int(msg.get("cts") or msg.get("ts") or 0)
    st = book_state.setdefault(sym, {"has_snap": False, "last_u": 0, "last_seq": 0})
    if mtype == "snapshot" or u == 1:
        st["has_snap"], st["last_u"], st["last_seq"], t_code = True, u, seq, "s"
    elif not st["has_snap"] or seq < st["last_seq"] or u <= st["last_u"]:
        st["has_snap"] = False
        detail = f"u={u},last_u={st['last_u']},seq={seq},last_seq={st['last_seq']}"
        return sym, [{"ch": "meta", "detail": detail, "event": "RESYNC_SEQ_GAP", "ns": ns}], True
    else:
        st["last_u"], st["last_seq"], t_code = u, seq, "d"
    asks = [[parse_e8(px), parse_e8(qty)] for px, qty in d.get("a", [])]
    bids = [[parse_e8(px), parse_e8(qty)] for px, qty in d.get("b", [])]
    return sym, [{"a": asks, "b": bids, "ch": "ob50", "ex_ms": ex_ms, "ns": ns, "seq": seq, "t": t_code, "u": u}], False


def parse_trade_message(msg: dict[str, Any], ns: int) -> tuple[str, list[dict[str, Any]]]:
    """Parse Bybit publicTrade message into canonical E8 trade events."""
    sym = str(msg.get("topic", "")).rsplit(".", 1)[-1]
    return sym, [{
        "ch": "tr", "ex_ms": int(it["T"]), "id": str(it["i"]), "ns": ns,
        "px_e8": parse_e8(it["p"]), "qty_e8": parse_e8(it["v"]), "s": "B" if it["S"] == "Buy" else "S",
    } for it in (msg.get("data") or [])]


def _opt_int(d: dict[str, Any], key: str) -> int | None:
    raw = d.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise ValueError(f"Unsupported bool value for {key}")
    return int(raw.strip() if isinstance(raw, str) else raw)

def _opt_e8(d: dict[str, Any], key: str) -> int | None:
    raw = d.get(key)
    return None if (raw is None or (isinstance(raw, str) and not raw.strip())) else parse_e8(raw)

def parse_ticker_message(msg: dict[str, Any], ns: int) -> tuple[str, dict[str, Any]]:
    """Parse Bybit tickers snapshot/delta preserving null for absent sparse fields."""
    sym, d = str(msg.get("topic", "")).rsplit(".", 1)[-1], msg.get("data") or {}
    return sym, {
        "ch": "tk", "ex_ms": int(msg.get("ts") or 0), "fi_h": _opt_int(d, "fundingIntervalHour"),
        "fr_e8": _opt_e8(d, "fundingRate"), "ix_e8": _opt_e8(d, "indexPrice"),
        "mk_e8": _opt_e8(d, "markPrice"), "nf_ms": _opt_int(d, "nextFundingTime"),
        "ns": ns, "t": "s" if msg.get("type") == "snapshot" else "d",
    }


def _load_or_select_manifest(out_path: Path, max_uv: int, anchor: str, select_first: bool, no_progress: bool) -> dict[str, Any]:
    manifest_path = out_path.joinpath("session_manifest.json")
    if not select_first:
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing {manifest_path}; pass --select-first to generate it")
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    import hft_uv_selector
    prev_mtime = manifest_path.stat().st_mtime_ns if manifest_path.exists() else None
    res = hft_uv_selector.run_live_selector(out_dir=out_path, max_uv_symbols=max_uv, anchor_symbol=anchor, no_progress=no_progress)
    if manifest_path.exists() and (prev_mtime is None or manifest_path.stat().st_mtime_ns != prev_mtime):
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(res, dict) and "topics" in res:
        return res
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"session_manifest.json missing after selector: {manifest_path}")


def _extract_symbols(manifest: dict[str, Any], topics: list[str]) -> list[str]:
    items = [str(x["symbol"] if isinstance(x, dict) else x) for x in manifest.get("symbols", [])]
    items.extend(t.rsplit(".", 1)[-1] for t in topics if "." in t)
    return list(dict.fromkeys(s for s in items if s))


def _emit_meta(writer: HourlyTapeWriter, symbols: list[str], event: str, detail: str, ns: int) -> None:
    evt = {"ch": "meta", "detail": detail, "event": event, "ns": ns}
    for sym in symbols:
        writer.write_event(sym, evt, ns)


def _connect_and_subscribe(ws_url: str, topics: list[str]) -> HftWsClient:
    client = HftWsClient(ws_url)
    try:
        client.connect()
        for batch in chunk_topics(topics, 9):
            client.send_text(json.dumps({"op": "subscribe", "args": batch}, separators=(",", ":")))
    except Exception:
        client.close()
        raise
    return client


def _process_ws_message(
    raw: str, client: HftWsClient, writer: HourlyTapeWriter, book_state: dict[str, dict[str, Any]],
) -> tuple[int, int, int]:
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        return 0, 0, 0
    if not isinstance(msg, dict) or not msg.get("topic"):
        return 0, 0, 0
    topic, ns = str(msg["topic"]), now_ns()
    if topic.startswith("orderbook.50."):
        sym, evts, need_resync = parse_ob50_message(msg, ns, book_state)
        for evt in evts:
            writer.write_event(sym, evt, ns)
        if need_resync:
            for op in ("unsubscribe", "subscribe"):
                client.send_text(json.dumps({"op": op, "args": [f"orderbook.50.{sym}"]}, separators=(",", ":")))
        return 1, len(evts), int(need_resync)
    if topic.startswith("publicTrade."):
        sym, evts = parse_trade_message(msg, ns)
    elif topic.startswith("tickers."):
        sym, evt = parse_ticker_message(msg, ns)
        evts = [evt]
    else:
        return 1, 0, 0
    for evt in evts:
        writer.write_event(sym, evt, ns)
    return 1, len(evts), 0


def _install_signals(on_sig: Any) -> dict[int, Any]:
    prev: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if sig is not None:
                prev[sig] = signal.getsignal(sig)
                signal.signal(sig, on_sig)
    return prev


def record_live(
    out_dir: str | Path, duration_sec: int = 0, max_uv_symbols: int = 10,
    anchor_symbol: str = "BTCUSDT", select_first: bool = False, no_progress: bool = False,
) -> dict[str, Any]:
    """Record live Bybit V5 L2, trades, and tickers to UTC hourly gzipped JSONL tape."""
    out_path = Path(out_dir)
    manifest = _load_or_select_manifest(out_path, max_uv_symbols, anchor_symbol, select_first, no_progress)
    topics = [str(t) for t in manifest.get("topics", [])]
    if not topics:
        raise ValueError("session_manifest.json contains no topics")
    symbols, ws_url = _extract_symbols(manifest, topics), str(manifest.get("ws_url", DEFAULT_WS_URL))
    writer, pb = HourlyTapeWriter(out_path), ProgressBar("hft_l2_recorder", max(0, int(duration_sec)), enabled=not no_progress)
    book_state, client, stop_flag, stop_reason = {}, None, False, "stopped"
    msg_cnt = evt_cnt = resync_cnt = reconn_cnt = 0

    def _on_signal(signum: int, _frame: Any) -> None:
        nonlocal stop_flag, stop_reason
        stop_flag, stop_reason = True, f"signal_{signum}"

    prev_handlers = _install_signals(_on_signal)
    start_mono = time.monotonic_ns()
    deadline_mono = (start_mono + int(duration_sec) * 1_000_000_000) if duration_sec > 0 else None
    last_msg_mono = last_ping_mono = last_flush_mono = start_mono
    last_pb_sec = -1
    try:
        _emit_meta(writer, symbols, "START", f"topics={len(topics)}", now_ns())
        evt_cnt += len(symbols)
        while not stop_flag and (deadline_mono is None or time.monotonic_ns() < deadline_mono):
            try:
                if client is None:
                    client = _connect_and_subscribe(ws_url, topics)
                    last_msg_mono = last_ping_mono = time.monotonic_ns()
                raw = client.recv_text(timeout_ms=250)
                now_mono = time.monotonic_ns()
                if raw is not None:
                    last_msg_mono = now_mono
                    m_i, e_i, r_i = _process_ws_message(raw, client, writer, book_state)
                    msg_cnt, evt_cnt, resync_cnt = msg_cnt + m_i, evt_cnt + e_i, resync_cnt + r_i
                if now_mono - last_ping_mono >= PING_INTERVAL_NS:
                    client.send_text('{"op":"ping"}')
                    last_ping_mono = now_mono
                if now_mono - last_flush_mono >= FLUSH_INTERVAL_NS:
                    writer.flush_all()
                    last_flush_mono = now_mono
                if now_mono - last_msg_mono > STALE_TIMEOUT_NS:
                    raise WsError("stale_connection_timeout")
            except (WsClosedError, WsError, OSError) as exc:
                if client is not None:
                    client.close()
                    client = None
                for st in book_state.values():
                    st["has_snap"] = False
                reconn_cnt += 1
                _emit_meta(writer, symbols, "RECONNECT", f"{type(exc).__name__}: {exc}", now_ns())
                evt_cnt += len(symbols)
                if stop_flag or (deadline_mono is not None and time.monotonic_ns() >= deadline_mono):
                    break
                time.sleep(1 if reconn_cnt <= 1 else 2)
            elapsed_sec = (time.monotonic_ns() - start_mono) // 1_000_000_000
            if elapsed_sec > last_pb_sec:
                detail = f"msgs={msg_cnt} evts={evt_cnt} rec={reconn_cnt}"
                pb.advance(elapsed_sec - max(0, last_pb_sec), detail=detail) if duration_sec > 0 else pb.set_detail(detail)
                last_pb_sec = elapsed_sec
        if not stop_flag and deadline_mono is not None and time.monotonic_ns() >= deadline_mono:
            stop_reason = "duration_elapsed"
    finally:
        if client is not None:
            client.close()
        try:
            _emit_meta(writer, symbols, "STOP", stop_reason, now_ns())
            evt_cnt += len(symbols)
            writer.flush_all()
        finally:
            writer.close_all()
            for sig, handler in prev_handlers.items():
                signal.signal(sig, handler)
            pb.finish(detail=f"msgs={msg_cnt} evts={evt_cnt} rec={reconn_cnt}")
    return {"anchor_symbol": anchor_symbol, "events_written": evt_cnt, "messages_received": msg_cnt, "out_dir": str(out_path), "reconnects": reconn_cnt, "resyncs": resync_cnt, "stop_reason": stop_reason, "symbols": symbols, "topics": topics}


def _run_self_test() -> int:
    """Offline self-test for E8 parsers, sparse ticker nulls, and hourly gzip rotation."""
    assert now_ns() >= base_wall_ns
    book_state: dict[str, dict[str, Any]] = {}
    ns0 = 1767311999_123_000_000
    sym, evts, gap = parse_ob50_message({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "cts": 1767311999100, "data": {"u": 10, "seq": 100, "b": [["46097.20", "1.5"]], "a": [["46098.00", "2.0"]]}}, ns0, book_state)
    assert sym == "BTCUSDT" and not gap and evts[0]["t"] == "s" and evts[0]["b"] == [[4609720000000, 150000000]]
    _, evts_d, gap = parse_ob50_message({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1767311999200, "data": {"u": 11, "seq": 101, "b": [["46097.25", "0"]], "a": []}}, ns0 + 1000, book_state)
    assert not gap and evts_d[0]["t"] == "d" and evts_d[0]["b"][0] == [4609725000000, 0]
    _, evts_u1, gap = parse_ob50_message({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1767311999300, "data": {"u": 1, "seq": 102, "b": [["46097.00", "1"]], "a": []}}, ns0 + 2000, book_state)
    assert not gap and evts_u1[0]["t"] == "s" and book_state["BTCUSDT"]["last_u"] == 1
    _, evts_gap, gap = parse_ob50_message({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1767311999400, "data": {"u": 5, "seq": 99, "b": [], "a": []}}, ns0 + 3000, book_state)
    assert gap and evts_gap[0]["ch"] == "meta" and evts_gap[0]["event"] == "RESYNC_SEQ_GAP" and not book_state["BTCUSDT"]["has_snap"]
    t_sym, t_evts = parse_trade_message({"topic": "publicTrade.BTCUSDT", "data": [{"T": 1767311999500, "S": "Buy", "p": "46097.20", "v": "0.25", "i": "t1"}, {"T": 1767311999600, "S": "Sell", "p": "46097.10", "v": "0.50", "i": "t2"}]}, ns0 + 4000)
    assert t_sym == "BTCUSDT" and t_evts[0]["s"] == "B" and t_evts[1]["s"] == "S" and t_evts[0]["px_e8"] == 4609720000000
    _, tk_snap = parse_ticker_message({"topic": "tickers.BTCUSDT", "type": "snapshot", "ts": 1767311999700, "data": {"fundingIntervalHour": "8", "fundingRate": "-0.00012345", "indexPrice": "46090.00", "markPrice": "46095.50", "nextFundingTime": "1767312000000"}}, ns0 + 5000)
    assert tk_snap["t"] == "s" and tk_snap["fr_e8"] == -12345 and tk_snap["fi_h"] == 8 and tk_snap["nf_ms"] == 1767312000000
    _, tk_delta = parse_ticker_message({"topic": "tickers.BTCUSDT", "type": "delta", "ts": 1767312001000, "data": {"markPrice": "46097.25", "fundingRate": ""}}, ns0 + 2_000_000_000)
    assert tk_delta["t"] == "d" and tk_delta["mk_e8"] == 46097 * E8 + 25_000_000 and tk_delta["fr_e8"] is None and tk_delta["ix_e8"] is None and tk_delta["fi_h"] is None and tk_delta["nf_ms"] is None
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        write_json_canonical(root.joinpath("sample_manifest.json"), {"topics": ["orderbook.50.BTCUSDT"]})
        writer = HourlyTapeWriter(root)
        writer.write_event("BTCUSDT", evts[0], ns0)
        writer.write_event("BTCUSDT", t_evts[0], ns0 + 4000)
        writer.write_event("BTCUSDT", tk_delta, 1767312001_000_000_000)
        writer.flush_all()
        writer.close_all()
        p1, p2 = root.joinpath("2026-01-01", "23", "BTCUSDT.jsonl.gz"), root.joinpath("2026-01-02", "00", "BTCUSDT.jsonl.gz")
        assert p1.exists() and p2.exists()
        with gzip.open(p1, "rt", encoding="utf-8") as h1, gzip.open(p2, "rt", encoding="utf-8") as h2:
            rows1 = [json.loads(line) for line in h1 if line.strip()]
            raw2 = [line.strip() for line in h2 if line.strip()]
        rows2 = [json.loads(line) for line in raw2]
        max_abs_drift_e8 = max(abs(rows1[0]["b"][0][0] - 4609720000000), abs(rows1[1]["qty_e8"] - 25_000_000), abs(rows2[0]["mk_e8"] - 4609725000000))
        assert len(rows1) == 2 and len(rows2) == 1 and '"fr_e8":null' in raw2[0] and max_abs_drift_e8 == 0
        try:
            record_live(root.joinpath("missing"), no_progress=True)
        except FileNotFoundError:
            assert "hft_uv_selector" not in sys.modules
    print(json.dumps({"self_test": "PASS", "max_abs_drift_e8": max_abs_drift_e8, "checks": ["ob50_snap_delta_u1_gap", "trade_e8", "ticker_sparse_null", "hourly_gzip_rotation", "lazy_selector"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for live L2 recorder and offline self-test."""
    p = argparse.ArgumentParser(description="Bybit V5 live L2/trade/ticker E8 tape recorder")
    p.add_argument("--out-dir", default="data_local/l2_tape")
    p.add_argument("--duration-sec", type=int, default=0)
    p.add_argument("--max-uv-symbols", type=int, default=10)
    p.add_argument("--anchor-symbol", default="BTCUSDT")
    for flag in ("--select-first", "--no-progress", "--self-test"):
        p.add_argument(flag, action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    print(json.dumps(record_live(args.out_dir, args.duration_sec, args.max_uv_symbols, args.anchor_symbol, args.select_first, args.no_progress), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
