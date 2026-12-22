#!/usr/bin/env python3
"""Adversarial Phase 0H-A verification suite for VORTEX-ALFA-6-UV (K_HFT=0)."""

from __future__ import annotations

import ast, gzip, json, re, socket, struct, sys, tempfile, threading, unittest
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESEARCH_DIR = REPO_ROOT.joinpath("scripts", "research")
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

from hft_l2_auditor import audit_tape  # noqa: E402
from hft_l2_recorder import HourlyTapeWriter, now_ns, parse_ob50_message, parse_ticker_message, parse_trade_message  # noqa: E402
from hft_uv_selector import compute_basis_bps_e8, compute_mid_e8, compute_range_24h_bps_e8, compute_tick_bps_e8, depth_within_bps_usd_e8, evaluate_orderbook_snapshot_e8, select_universe_offline, walk_book_bps_e8  # noqa: E402
from hft_ws_client import HftWsClient, OP_CLOSE, OP_CONT, OP_PING, OP_PONG, OP_TEXT, WsClosedError, WsError, chunk_topics, compute_accept_key, encode_frame  # noqa: E402
from v6uv_common import E8, audit_repo_hygiene, parse_e8, sha256_file, write_json_canonical  # noqa: E402

BANNED_IMPORTS = {"math", "numpy", "pandas", "scipy", "statistics"}
KNOWN_UV_TICKERS = {"ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT", "PEPEUSDT", "1000PEPEUSDT", "WIFUSDT", "SUIUSDT", "BONKUSDT", "SHIBUSDT", "AVAXUSDT", "BNBUSDT", "ADAUSDT"}


def _oracle_walk_bps_e8(levels: list[tuple[int, int]], mid_e8: int, clip_usd_e8: int, side: str) -> int | None:
    """Independent Fraction + round-half-to-even oracle for walk_book_bps_e8."""
    rem_usd, filled_qty = Fraction(clip_usd_e8, E8), Fraction(0)
    for px_e8, qty_e8 in sorted(((p, q) for p, q in levels if p > 0 and q > 0), key=lambda x: x[0], reverse=(side == "bid")):
        px, qty = Fraction(px_e8, E8), Fraction(qty_e8, E8)
        if px * qty <= rem_usd:
            filled_qty, rem_usd = filled_qty + qty, rem_usd - px * qty
        else:
            filled_qty, rem_usd = filled_qty + Fraction(round(rem_usd / px * E8), E8), Fraction(0)
            break
    if rem_usd > 0 or filled_qty <= 0:
        return None
    exec_px_e8 = round(Fraction(clip_usd_e8, E8) / filled_qty * E8)
    return round(Fraction((exec_px_e8 - mid_e8) if side == "ask" else (mid_e8 - exec_px_e8), mid_e8) * 10_000 * E8)


def _oracle_depth_usd_e8(levels: list[tuple[int, int]], mid_e8: int, band_bps_e8: int, side: str) -> int:
    """Independent Fraction oracle for depth_within_bps_usd_e8."""
    return round(sum(
        Fraction(p, E8) * Fraction(q, E8) for p, q in levels
        if p > 0 and q > 0 and round(Fraction((p - mid_e8) if side == "ask" else (mid_e8 - p), mid_e8) * 10_000 * E8) <= band_bps_e8
    ) * E8)


def _mk_inst(sym: str, *, contract: str = "LinearPerpetual", quote: str = "USDT", stype: str = "", region: str = "", tick: str = "0.01", step: str = "0.01", mn: str = "5.00") -> dict:
    return {"symbol": sym, "contractType": contract, "quoteCoin": quote, "status": "Trading", "symbolType": stype, "marketRegion": region, "fundingInterval": 480, "priceFilter": {"tickSize": tick}, "lotSizeFilter": {"qtyStep": step, "minNotionalValue": mn}}


def _mk_tick(sym: str, *, last: str = "100", bid1: str = "99.99", ask1: str = "100.01", mark: str = "100.05", idx: str = "100", hi: str = "110", lo: str = "90", prev: str = "100", to: str = "25000000", fr: str = "-0.0001") -> dict:
    return {"symbol": sym, "lastPrice": last, "bid1Price": bid1, "ask1Price": ask1, "markPrice": mark, "indexPrice": idx, "highPrice24h": hi, "lowPrice24h": lo, "prevPrice24h": prev, "turnover24h": to, "fundingRate": fr}


def _read_ws_frame(conn: socket.socket) -> tuple[bool, int, bool, bytes]:
    def _rx(n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError("Socket closed mid-frame")
            buf.extend(chunk)
        return bytes(buf)

    b1, b2 = _rx(2)
    fin, opcode, masked, plen = bool(b1 & 0x80), b1 & 0x0F, bool(b2 & 0x80), b2 & 0x7F
    if plen in (126, 127):
        plen = struct.unpack("!H" if plen == 126 else "!Q", _rx(2 if plen == 126 else 8))[0]
    mkey, pay = (_rx(4) if masked else b""), _rx(plen)
    return fin, opcode, masked, (bytes(b ^ mkey[i & 3] for i, b in enumerate(pay)) if masked else pay)


def _read_http_req(conn: socket.socket) -> dict[str, str]:
    raw = bytearray()
    while b"\r\n\r\n" not in raw:
        raw.extend(conn.recv(4096))
    return {k.strip().lower(): v.strip() for line in bytes(raw).decode("iso-8859-1").split("\r\n")[1:] if ":" in line for k, v in [line.split(":", 1)]}


class TestLayer0FractionOracle(unittest.TestCase):
    """Family 1: Independent Fraction oracle for Layer 0 selector metrics and Gates 1-6."""

    def test_fraction_oracle_metrics_and_boundary_depth(self) -> None:
        drift = 0
        checks = [
            *((compute_mid_e8(b, a), round(Fraction(b + a, 2))) for b, a in ((1, 2), (2, 3), (parse_e8("99.99"), parse_e8("100.01")))),
            *((compute_tick_bps_e8(parse_e8(t), parse_e8(m)), round(Fraction(parse_e8(t), parse_e8(m)) * 10_000 * E8)) for t, m in (("0.01", "100"), ("0.015", "100"), ("0.007", "123.455"), ("0.0005", "33.3333"))),
            *((compute_basis_bps_e8(parse_e8(m), parse_e8(i)), round(Fraction(parse_e8(m) - parse_e8(i), parse_e8(i)) * 10_000 * E8)) for m, i in (("100.05", "100"), ("99.50", "100"), ("101.2345", "99.8765"))),
            *((compute_range_24h_bps_e8(parse_e8(h), parse_e8(l), parse_e8(p)), round(Fraction(parse_e8(h) - parse_e8(l), parse_e8(p)) * 10_000 * E8)) for h, l, p in (("110", "90", "100"), ("125.75", "98.25", "103.5"))),
        ]
        for got, oracle in checks:
            drift = max(drift, abs(got - oracle)); self.assertEqual(got, oracle)
        self.assertEqual(parse_e8("-0.0001"), -10_000)

        asks = [(parse_e8("100.05"), 2 * E8), (parse_e8("100.01"), 3 * E8), (parse_e8("100.10"), 10 * E8), (parse_e8("100.10000001"), 50 * E8)]
        bids = [(parse_e8("99.95"), 2 * E8), (parse_e8("99.99"), 3 * E8), (parse_e8("99.90"), 10 * E8), (parse_e8("99.89999999"), 50 * E8)]
        mid_e8, clip_e8, band_e8 = 100 * E8, 500 * E8, 10 * E8
        for side, lvls in (("ask", asks), ("bid", bids)):
            gw, ow = walk_book_bps_e8(lvls, mid_e8, clip_e8, side), _oracle_walk_bps_e8(lvls, mid_e8, clip_e8, side)
            gd, od = depth_within_bps_usd_e8(lvls, mid_e8, band_e8, side), _oracle_depth_usd_e8(lvls, mid_e8, band_e8, side)
            drift = max(drift, abs(gw - ow), abs(gd - od)); self.assertEqual((gw, gd), (ow, od))
        self.assertEqual((depth_within_bps_usd_e8(asks, mid_e8, band_e8, "ask"), depth_within_bps_usd_e8(bids, mid_e8, band_e8, "bid")), (parse_e8("1501.13"), parse_e8("1498.87")))

        ex_bids = [(parse_e8("49.00"), parse_e8("0.24")), (parse_e8("48.824"), 20 * E8)]
        unr = round((50 - Fraction(500) / (Fraction("0.24") + (500 - Fraction("49") * Fraction("0.24")) / Fraction("48.824"))) / 50 * 10_000 * E8)
        self.assertEqual((walk_book_bps_e8(ex_bids, 50 * E8, 500 * E8, "bid"), drift), (unr, 0))
        self.assertIsNone(walk_book_bps_e8([(parse_e8("100.01"), 4 * E8)], mid_e8, clip_e8, "ask"))
        self.assertTrue(evaluate_orderbook_snapshot_e8([(99 * E8, 10 * E8)], [(101 * E8, 2 * E8)], clip_e8)["unfillable"])
        self.assertTrue(evaluate_orderbook_snapshot_e8([(100 * E8, 10 * E8)], [(100 * E8, 10 * E8)], clip_e8)["crossed"])
        self.assertTrue(evaluate_orderbook_snapshot_e8([(101 * E8, 10 * E8)], [(100 * E8, 10 * E8)], clip_e8)["crossed"])

    def test_select_universe_gates_1_to_6_anchor_and_ranking(self) -> None:
        good_bk = ([(parse_e8("99.99"), 20 * E8), (parse_e8("99.95"), 20 * E8)], [(parse_e8("100.01"), 20 * E8), (parse_e8("100.05"), 20 * E8)])
        wide_bk, thin_bk = ([(parse_e8("99.90"), 30 * E8)], [(parse_e8("100.06"), 30 * E8)]), ([(parse_e8("99.99"), 10 * E8)], [(parse_e8("100.01"), 10 * E8)])
        unfill_bk, btc_bk = ([(parse_e8("99.99"), 1 * E8)], [(parse_e8("100.01"), 1 * E8)]), ([(parse_e8("89990"), 1 * E8)], [(parse_e8("90010"), 1 * E8)])
        insts = [
            _mk_inst("BTCUSDT", tick="0.1", step="0.001", mn="10.00"), _mk_inst("G1STKUSDT", stype="stock"),
            _mk_inst("G1USUSDT", region="US"), _mk_inst("G1USDC", quote="USDC"), _mk_inst("G1FUTUSDT", contract="LinearFutures"),
            _mk_inst("G2MNUSDT", mn="5.51"), _mk_inst("G2STPUSDT", step="1", mn="5.50"), _mk_inst("G3TKUSDT", tick="0.0151", mn="5.50"),
            *(_mk_inst(s) for s in ("G4VOLUSDT", "G5POSUSDT", "G5NEGUSDT", "G6WLKUSDT", "G6DPTUSDT", "G6UNFUSDT", "UVTIEAUDT", "UVDROPUSDT")),
            _mk_inst("UVMIDUSDT", tick="0.015", mn="5.50"), _mk_inst("UVTIEBUSDT", stype="innovation"),
        ]
        t_kw = {
            "BTCUSDT": {"last": "90000", "bid1": "89999.9", "ask1": "90000.1", "mark": "90005", "idx": "90000", "hi": "91000", "lo": "89000", "prev": "90000", "to": "1000"},
            "G2STPUSDT": {"last": "5.51", "bid1": "5.50", "ask1": "5.52"}, "G4VOLUSDT": {"to": "19999999.99"},
            "G5POSUSDT": {"mark": "101.01", "idx": "100"}, "G5NEGUSDT": {"mark": "98.99", "idx": "100"},
            "UVMIDUSDT": {"hi": "112", "lo": "100"}, "UVTIEBUSDT": {"hi": "120", "lo": "100"},
            "UVTIEAUDT": {"hi": "120", "lo": "100"}, "UVDROPUSDT": {"hi": "104", "lo": "100"},
        }
        ticks = {i["symbol"]: _mk_tick(i["symbol"], **t_kw.get(i["symbol"], {})) for i in insts}
        obs = {"BTCUSDT": [btc_bk] * 3, "G6WLKUSDT": [wide_bk] * 3, "G6DPTUSDT": [thin_bk] * 3, "G6UNFUSDT": [good_bk, unfill_bk, good_bk], **{s: [good_bk] * 3 for s in ("UVMIDUSDT", "UVTIEBUSDT", "UVTIEAUDT", "UVDROPUSDT")}}
        man = select_universe_offline(insts, ticks, obs, anchor_symbol="BTCUSDT", max_uv_symbols=3)
        f = man["funnel"]
        self.assertEqual([f[k] for k in ("total_linear_instruments", "pass_gate1_native_crypto", "pass_gate2_contract_hygiene", "pass_gate3_tick_guard", "pass_gate4_turnover_24h", "pass_gate5_basis_guard", "pass_gate6_book_depth", "selected_uv_count", "selected_total")], [18, 14, 11, 10, 9, 7, 4, 3, 4])
        self.assertEqual([(s["symbol"], s["role"]) for s in man["symbols"]], [("BTCUSDT", "REGIME_ANCHOR"), ("UVTIEAUDT", "UV_CANDIDATE"), ("UVTIEBUSDT", "UV_CANDIDATE"), ("UVMIDUSDT", "UV_CANDIDATE")])
        self.assertEqual(man["symbols"][1]["funding_rate_e8"], -10_000)
        for uv in man["symbols"][1:]:
            self.assertEqual(uv["range_24h_bps_e8"], round(Fraction(uv["high24h_e8"] - uv["low24h_e8"], uv["prev24h_e8"]) * 10_000 * E8))


class TestRfc6455WsClient(unittest.TestCase):
    """Family 2: RFC 6455 key derivation, framing, chunking, and localhost mock server."""

    def test_accept_key_encode_frame_and_chunk_topics(self) -> None:
        self.assertEqual(compute_accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        m7, u7 = encode_frame(OP_TEXT, b"abc", mask=True, fin=True), encode_frame(OP_TEXT, b"x" * 125, mask=False, fin=False)
        m16, u16 = encode_frame(OP_TEXT, b"A" * 126, mask=True, fin=True), encode_frame(OP_TEXT, b"B" * 300, mask=False, fin=True)
        self.assertEqual(((m7[0], m7[1], len(m7)), (u7[0], u7[1], len(u7))), ((0x81, 0x83, 9), (0x01, 125, 127)))
        self.assertEqual(((m16[1], struct.unpack("!H", m16[2:4])[0], len(m16)), (u16[1], struct.unpack("!H", u16[2:4])[0], u16[4:])), ((0x80 | 126, 126, 134), (126, 300, b"B" * 300)))
        self.assertEqual((bytes(b ^ m7[2 + (i & 3)] for i, b in enumerate(m7[6:])), bytes(b ^ m16[4 + (i & 3)] for i, b in enumerate(m16[8:]))), (b"abc", b"A" * 126))
        self.assertEqual(([len(c) for c in chunk_topics([f"t{i}" for i in range(20)], 9)], chunk_topics([], 9)), ([9, 9, 2], []))
        with self.assertRaises(ValueError):
            chunk_topics(["t1"], 0)

    def test_mock_server_handshake_rejection_and_full_session(self) -> None:
        def _run_srv(handler) -> tuple[socket.socket, int, threading.Thread]:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.settimeout(5.0); srv.bind(("127.0.0.1", 0)); srv.listen(1)
            def _wrap() -> None:
                conn, _ = srv.accept()
                with conn:
                    conn.settimeout(5.0); handler(conn)
            t = threading.Thread(target=_wrap, daemon=True); t.start()
            return srv, srv.getsockname()[1], t

        srv_bad, port_bad, t_bad = _run_srv(lambda c: (_read_http_req(c), c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: BADKEY==\r\n\r\n")))
        c_bad = HftWsClient(f"ws://127.0.0.1:{port_bad}/ws", connect_timeout_ms=2000)
        try:
            with self.assertRaises(WsError):
                c_bad.connect()
        finally:
            c_bad.close(); t_bad.join(timeout=3.0); srv_bad.close()

        close_ready, srv_data = threading.Event(), {}
        def _ok_handler(conn: socket.socket) -> None:
            hdrs = _read_http_req(conn); srv_data["hdrs"] = hdrs
            conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {compute_accept_key(hdrs['sec-websocket-key'])}\r\n\r\n".encode("ascii"))
            srv_data["client_msg"] = _read_ws_frame(conn)
            for f in (encode_frame(OP_TEXT, b"short", mask=False, fin=True), encode_frame(OP_TEXT, b"W" * 260, mask=False, fin=True), encode_frame(OP_TEXT, b"frag1-", mask=False, fin=False), encode_frame(OP_PING, b"hb_42", mask=False, fin=True), encode_frame(OP_CONT, b"frag2", mask=False, fin=True)):
                conn.sendall(f)
            srv_data["pong"] = _read_ws_frame(conn)
            close_ready.wait(timeout=3.0)
            conn.sendall(encode_frame(OP_CLOSE, struct.pack("!H", 1000), mask=False, fin=True))
            srv_data["close_ack"] = _read_ws_frame(conn)

        srv, port, t = _run_srv(_ok_handler)
        client = HftWsClient(f"ws://127.0.0.1:{port}/v5/public/linear", connect_timeout_ms=2000)
        try:
            client.connect(); client.send_text("sub_req")
            self.assertEqual((client.recv_text(1500), client.recv_text(1500), client.recv_text(1500)), ("short", "W" * 260, "frag1-frag2"))
            self.assertIsNone(client.recv_text(timeout_ms=25))
            close_ready.set()
            with self.assertRaises(WsClosedError):
                client.recv_text(1500)
        finally:
            close_ready.set(); client.close(); t.join(timeout=3.0); srv.close()
        self.assertEqual((srv_data["hdrs"].get("sec-websocket-version"), srv_data["client_msg"], srv_data["pong"], srv_data["close_ack"][:3]), ("13", (True, OP_TEXT, True, b"sub_req"), (True, OP_PONG, True, b"hb_42"), (True, OP_CLOSE, True)))


class TestL2BookAndSparseTicker(unittest.TestCase):
    """Family 3: OB50 book reconstruction, RESYNC_SEQ_GAP, sparse tickers, and audit_tape."""

    def test_parsers_ob50_resync_trade_and_sparse_ticker(self) -> None:
        self.assertGreater(now_ns(), 1_700_000_000_000_000_000)
        st, ns = {}, 1_767_311_999_000_000_000
        steps = [
            ("delta", 5, 10, [], [], True, "RESYNC_SEQ_GAP", False),
            ("snapshot", 10, 100, [["100", "2"]], [["101", "3"]], False, "s", True),
            ("delta", 11, 101, [["100", "0"], ["99.5", "4"]], [], False, "d", True),
            ("delta", 1, 102, [["99", "1"]], [["101", "1"]], False, "s", True),
            ("delta", 2, 101, [], [], True, "RESYNC_SEQ_GAP", False),
            ("snapshot", 20, 200, [], [], False, "s", True),
            ("delta", 20, 201, [], [], True, "RESYNC_SEQ_GAP", False),
        ]
        for idx, (mtype, u, seq, b, a, exp_gap, exp_tag, exp_snap) in enumerate(steps):
            _, ev, gap = parse_ob50_message({"topic": "orderbook.50.XUSDT", "type": mtype, "cts": idx + 1, "data": {"u": u, "seq": seq, "b": b, "a": a}}, ns + idx, st)
            self.assertEqual((gap, ev[0]["event"] if gap else ev[0]["t"], st["XUSDT"]["has_snap"]), (exp_gap, exp_tag, exp_snap))
            if u == 11:
                self.assertEqual(ev[0]["b"], [[100 * E8, 0], [parse_e8("99.5"), 4 * E8]])
        sym_t, tr = parse_trade_message({"topic": "publicTrade.XUSDT", "data": [{"T": 8, "S": "Buy", "p": "100.5", "v": "0.25", "i": "t1"}, {"T": 9, "S": "Sell", "p": "100.4", "v": "0.5", "i": "t2"}]}, ns + 10)
        self.assertEqual((sym_t, tr[0]["s"], tr[1]["s"], tr[0]["px_e8"]), ("XUSDT", "B", "S", parse_e8("100.5")))
        _, tk_s = parse_ticker_message({"topic": "tickers.XUSDT", "type": "snapshot", "ts": 10, "data": {"fundingIntervalHour": "8", "fundingRate": "-0.0001", "indexPrice": "100", "markPrice": "100.05", "nextFundingTime": "1767312000000"}}, ns + 11)
        _, tk_d = parse_ticker_message({"topic": "tickers.XUSDT", "type": "delta", "ts": 11, "data": {"markPrice": "100.25", "fundingRate": "", "indexPrice": None}}, ns + 12)
        self.assertEqual(((tk_s["t"], tk_s["fr_e8"], tk_s["fi_h"]), (tk_d["t"], tk_d["mk_e8"], tk_d["fr_e8"], tk_d["ix_e8"], tk_d["fi_h"], tk_d["nf_ms"])), (("s", -10_000, 8), ("d", parse_e8("100.25"), None, None, None, None)))
        raw_json = json.dumps(tk_d, sort_keys=True, separators=(",", ":"))
        self.assertTrue('"fr_e8":null' in raw_json and '"ix_e8":null' in raw_json)

    def test_audit_tape_book_deletion_crossed_resync_and_sparse_ticker(self) -> None:
        t0, st = 1_767_311_990_000_000_000, {}
        with tempfile.TemporaryDirectory() as tmpdir:
            tape = Path(tmpdir).joinpath("tape")
            write_json_canonical(tape.joinpath("session_manifest.json"), {"clip_usd_e8": 500 * E8, "symbols": [{"symbol": "UVXUSDT", "role": "UV_CANDIDATE", "tick_size_e8": parse_e8("0.01")}]})
            w = HourlyTapeWriter(tape)
            for mtype, cts, u, seq, b, a, off in (("snapshot", 1, 1, 10, [["99.95", "10"], ["99.85", "10"]], [["100.05", "10"], ["100.15", "10"]], 0), ("delta", 2, 2, 11, [["99.95", "0"]], [["100.05", "0"]], 1_000_000_000), ("delta", 3, 3, 12, [["100.20", "5"]], [], 2_000_000_000), ("delta", 4, 4, 11, [], [], 2_500_000_000)):
                for evt in parse_ob50_message({"topic": "orderbook.50.UVXUSDT", "type": mtype, "cts": cts, "data": {"u": u, "seq": seq, "b": b, "a": a}}, t0 + off, st)[1]:
                    w.write_event("UVXUSDT", evt, t0 + off)
            w.write_event("UVXUSDT", {"ch": "ob50", "t": "d", "seq": 13, "u": 5, "ns": t0 + 2_700_000_000, "b": [[parse_e8("100.50"), E8]], "a": []}, t0 + 2_700_000_000)
            for evt in parse_ob50_message({"topic": "orderbook.50.UVXUSDT", "type": "snapshot", "cts": 5, "data": {"u": 1, "seq": 20, "b": [["99.90", "10"]], "a": [["100.10", "10"]]}}, t0 + 3_000_000_000, st)[1]:
                w.write_event("UVXUSDT", evt, t0 + 3_000_000_000)
            for mtype, ts, data, off in (("snapshot", 6, {"indexPrice": "100", "markPrice": "100.05", "fundingRate": "-0.0001"}, 3_100_000_000), ("delta", 7, {"markPrice": "102", "indexPrice": ""}, 3_200_000_000), ("delta", 8, {"indexPrice": "100"}, 3_300_000_000)):
                w.write_event("UVXUSDT", parse_ticker_message({"topic": "tickers.UVXUSDT", "type": mtype, "ts": ts, "data": data}, t0 + off)[1], t0 + off)
            w.close_all()
            uv = audit_tape(tape)["symbols"]["UVXUSDT"]
            self.assertEqual((uv["crossed_book_count"], uv["resync_gaps"], uv["ob50_snap"], uv["ob50_delta"], uv["med_spread_bps_e8"], uv["med_min_depth_10bps_usd_e8"], uv["basis_ok_ratio_e8"]), (1, 1, 2, 3, 20 * E8, 999 * E8, 33_333_333))


class TestHourlyRotationAndDeterminism(unittest.TestCase):
    """Family 4 & 5: UTC midnight gzip rotation, LF/E8 integrity, and 2x SHA-256 determinism."""

    def test_hourly_midnight_rotation_and_gzip_integrity(self) -> None:
        ns_23 = int(datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc).timestamp()) * 1_000_000_000 + 123_000_000
        ns_00, px1, px2, q1 = ns_23 + 2_333_000_000, parse_e8("46097.20"), parse_e8("46099.05"), parse_e8("0.12345678")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            w = HourlyTapeWriter(root)
            w.write_event("BTCUSDT", {"ch": "tr", "ns": ns_23, "px_e8": px1, "qty_e8": q1, "s": "B", "id": "a"}, ns_23)
            w.write_event("BTCUSDT", {"ch": "tr", "ns": ns_00, "px_e8": px2, "qty_e8": q1, "s": "S", "id": "b"}, ns_00)
            w.flush_all(); w.close_all()
            p1, p2 = root.joinpath("2026-01-01", "23", "BTCUSDT.jsonl.gz"), root.joinpath("2026-01-02", "00", "BTCUSDT.jsonl.gz")
            self.assertTrue(p1.is_file() and p2.is_file())
            drift = 0
            for path, exp_px in ((p1, px1), (p2, px2)):
                with gzip.open(path, "rb") as gz:
                    raw = gz.read()
                self.assertTrue(b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf") and raw.endswith(b"\n"))
                lines = [ln for ln in raw.decode("utf-8").splitlines() if ln]
                obj = json.loads(lines[0])
                self.assertEqual((len(lines), lines[0]), (1, json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)))
                drift = max(drift, abs(obj["px_e8"] - exp_px), abs(obj["qty_e8"] - q1))
            self.assertEqual(drift, 0)

    def test_auditor_2x_sha256_determinism_multi_hour(self) -> None:
        ns_23 = int(datetime(2026, 12, 22, 23, 59, 59, tzinfo=timezone.utc).timestamp()) * 1_000_000_000
        ns_00 = ns_23 + 2_000_000_000
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            tape = root.joinpath("tape")
            write_json_canonical(tape.joinpath("session_manifest.json"), {"clip_usd_e8": 500 * E8, "symbols": [{"symbol": "BTCUSDT", "role": "REGIME_ANCHOR", "tick_size_e8": parse_e8("0.1")}, {"symbol": "UVXUSDT", "role": "UV_CANDIDATE", "tick_size_e8": parse_e8("0.01")}]})
            w = HourlyTapeWriter(tape)
            for sym, base in (("BTCUSDT", 90000), ("UVXUSDT", 100)):
                w.write_event(sym, {"ch": "ob50", "t": "s", "seq": 1, "ns": ns_23, "b": [[(base - 1) * E8, 5 * E8]], "a": [[(base + 1) * E8, 5 * E8]]}, ns_23)
                w.write_event(sym, {"ch": "tr", "ns": ns_23 + 500_000_000, "px_e8": base * E8, "qty_e8": E8}, ns_23 + 500_000_000)
                w.write_event(sym, {"ch": "ob50", "t": "d", "seq": 2, "ns": ns_00, "b": [[(base - 1) * E8 + 50_000_000, 5 * E8]], "a": []}, ns_00)
                w.write_event(sym, {"ch": "tk", "t": "s", "ns": ns_00 + 100_000_000, "ix_e8": base * E8, "mk_e8": base * E8 + 100_000, "fr_e8": -10_000}, ns_00 + 100_000_000)
            w.close_all()
            out1, out2 = root.joinpath("run1.json"), root.joinpath("run2.json")
            res1, res2 = audit_tape(tape, out1), audit_tape(tape, out2)
            self.assertEqual((res1, sha256_file(out1)), (res2, sha256_file(out2)))
            text = out1.read_text(encoding="utf-8")
            self.assertTrue(all(leak not in text for leak in (root.name, str(root), root.as_posix())))
            self.assertEqual(res1["global"]["max_abs_drift_e8"], 0)
            self.assertTrue(all(v["max_abs_drift_e8"] == 0 for v in res1["symbols"].values()))


class TestStaticAstAndHygiene(unittest.TestCase):
    """Family 6: Zero-float AST audit, no hardcoded tickers, line limits, and repo hygiene."""

    def test_ast_zero_float_and_no_hardcoded_tickers(self) -> None:
        for mod_name in ("hft_uv_selector.py", "hft_l2_recorder.py", "hft_l2_auditor.py"):
            tree = ast.parse(RESEARCH_DIR.joinpath(mod_name).read_text(encoding="utf-8"))
            imports, fc, fl, dv = set(), 0, 0, 0
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.add(node.module.split(".")[0])
                elif isinstance(node, ast.Div):
                    dv += 1
                elif isinstance(node, ast.Constant) and isinstance(node.value, float):
                    fl += 1
                elif isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "float":
                    fc += 1
            self.assertFalse(imports & BANNED_IMPORTS, f"{mod_name} imports banned math/float lib")
            self.assertEqual((fc, fl, dv), (0, 0, 0), f"{mod_name} failed AST zero-float")

        sel_tree = ast.parse(RESEARCH_DIR.joinpath("hft_uv_selector.py").read_text(encoding="utf-8"))
        ticker_pat, prod_syms = re.compile(r"^[A-Z0-9]{2,}(USDT|USDC|USD|PERP)$"), set()
        for stmt in sel_tree.body:
            is_st = isinstance(stmt, ast.FunctionDef) and stmt.name == "_run_self_test"
            for node in ast.walk(stmt):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(node.value.upper(), KNOWN_UV_TICKERS)
                    if not is_st and ticker_pat.match(node.value):
                        prod_syms.add(node.value)
        self.assertEqual(prod_syms, {"BTCUSDT"})

    def test_repo_hygiene_and_line_limits(self) -> None:
        hyg = audit_repo_hygiene(REPO_ROOT, max_py_lines=350)
        self.assertTrue(hyg["ok"], f"Hygiene failure: {hyg}")
        self.assertTrue(all(not hyg[k] for k in ("pycache_dirs", "pyc_files", "bom_files", "crlf_files", "non_utf8_files", "oversized_py_files")))
        expected = {"scripts/research/v6uv_common.py", "scripts/research/v6uv_progress.py", "scripts/research/hft_ws_client.py", "scripts/research/hft_uv_selector.py", "scripts/research/hft_l2_recorder.py", "scripts/research/hft_l2_auditor.py", "tests/test_hft_core.py", "tests/test_phase0ha_hft_suite.py"}
        self.assertTrue(expected.issubset(set(hyg["py_line_counts"])))
        self.assertTrue(all(cnt <= 350 for cnt in hyg["py_line_counts"].values()))


if __name__ == "__main__":
    unittest.main()
