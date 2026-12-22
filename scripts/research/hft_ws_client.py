#!/usr/bin/env python3
"""Minimal pure-stdlib RFC 6455 TLS WebSocket client for Bybit V5 (Phase 0H-A)."""

from __future__ import annotations

import argparse, base64, hashlib, json, os, select, socket, ssl, struct, sys, threading, time, urllib.parse
from typing import Any

WS_GUID: str = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WsError(RuntimeError):
    """Protocol or transport error in RFC 6455 WebSocket client."""


class WsClosedError(WsError):
    """Raised when the WebSocket connection has been closed."""


class _RecvTimeout(Exception):
    """Internal signal when recv_text exceeds timeout_ms without a complete frame."""


def compute_accept_key(sec_key: str) -> str:
    """Compute RFC 6455 Sec-WebSocket-Accept header value from Sec-WebSocket-Key."""
    return base64.b64encode(hashlib.sha1((sec_key.strip() + WS_GUID).encode("ascii")).digest()).decode("ascii")


def _apply_mask(payload: bytes, mask_key: bytes) -> bytes:
    """XOR-mask or unmask a payload using a 4-byte RFC 6455 masking key."""
    return bytes(b ^ mask_key[idx & 3] for idx, b in enumerate(payload))


def encode_frame(opcode: int, payload: bytes, mask: bool = True, fin: bool = True) -> bytes:
    """Encode a single RFC 6455 frame supporting 7-bit, 16-bit, and 64-bit lengths."""
    first, length, mbit = (0x80 if fin else 0x00) | (opcode & 0x0F), len(payload), (0x80 if mask else 0x00)
    if length <= 125:
        header = struct.pack("!BB", first, mbit | length)
    elif length <= 65535:
        header = struct.pack("!BBH", first, mbit | 126, length)
    else:
        header = struct.pack("!BBQ", first, mbit | 127, length)
    if not mask:
        return header + payload
    mask_key = os.urandom(4)
    return header + mask_key + _apply_mask(payload, mask_key)


def chunk_topics(topics: list[str], max_per_msg: int = 9) -> list[list[str]]:
    """Split WebSocket topic strings into batches respecting per-message limits."""
    if max_per_msg <= 0:
        raise ValueError(f"max_per_msg must be positive, got {max_per_msg}")
    return [list(topics[i : i + max_per_msg]) for i in range(0, len(topics), max_per_msg)]


def _parse_http_headers(raw_header: bytes) -> tuple[str, dict[str, str]]:
    """Parse HTTP/1.1 handshake response status line and lowercase header map."""
    lines = raw_header.decode("iso-8859-1").split("\r\n")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return (lines[0] if lines else ""), headers


class HftWsClient:
    """Minimal pure-stdlib RFC 6455 WebSocket client over TCP or TLS."""

    def __init__(self, url: str, connect_timeout_ms: int = 10000, ssl_context: ssl.SSLContext | None = None) -> None:
        self.url, self.connect_timeout_ms, self.ssl_context = url, max(1, int(connect_timeout_ms)), ssl_context
        self._sock: socket.socket | ssl.SSLSocket | None = None
        self._buf = bytearray()
        self._frag_opcode: int | None = None
        self._frag_chunks: list[bytes] = []
        self._closed, self._close_sent = False, False

    def connect(self) -> None:
        """Open TCP/TLS socket and complete RFC 6455 HTTP/1.1 Upgrade handshake."""
        parsed = urllib.parse.urlparse(self.url)
        scheme = parsed.scheme.lower()
        if scheme not in ("ws", "wss") or not parsed.hostname:
            raise WsError(f"Invalid WebSocket URL: {self.url!r}")
        host, port = parsed.hostname, parsed.port or (443 if scheme == "wss" else 80)
        path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        raw_sock = socket.create_connection((host, port), timeout=self.connect_timeout_ms / 1000.0)
        raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if scheme == "wss":
            sock: socket.socket | ssl.SSLSocket = (self.ssl_context or ssl.create_default_context()).wrap_socket(
                raw_sock, server_hostname=host
            )
        else:
            sock = raw_sock
        self._sock, self._frag_opcode, self._frag_chunks = sock, None, []
        self._buf.clear()
        self._closed, self._close_sent = False, False
        sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\nHost: {parsed.netloc}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {sec_key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        try:
            sock.sendall(req.encode("ascii"))
            raw_hdr = bytearray()
            while b"\r\n\r\n" not in raw_hdr:
                chunk = sock.recv(4096)
                if not chunk:
                    raise WsClosedError("Connection closed during WebSocket handshake")
                raw_hdr.extend(chunk)
                if len(raw_hdr) > 16384:
                    raise WsError("WebSocket handshake headers exceed 16 KiB")
            sep_idx = bytes(raw_hdr).index(b"\r\n\r\n")
            self._buf.extend(raw_hdr[sep_idx + 4 :])
            status_line, headers = _parse_http_headers(bytes(raw_hdr[:sep_idx]))
            if "101" not in status_line.split(" ", 2)[1:2]:
                raise WsError(f"Handshake rejected: {status_line!r}")
            if headers.get("upgrade", "").lower() != "websocket":
                raise WsError(f"Invalid Upgrade header: {headers.get('upgrade')!r}")
            if "upgrade" not in headers.get("connection", "").lower():
                raise WsError(f"Invalid Connection header: {headers.get('connection')!r}")
            if headers.get("sec-websocket-accept", "") != compute_accept_key(sec_key):
                raise WsError("Sec-WebSocket-Accept mismatch")
        except Exception:
            self.close()
            raise

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._sock is None or self._closed:
            raise WsClosedError("Cannot send on closed WebSocket")
        self._sock.sendall(encode_frame(opcode, payload, mask=True, fin=True))

    def send_text(self, text: str) -> None:
        """Send a masked UTF-8 RFC 6455 text frame."""
        self._send_frame(OP_TEXT, text.encode("utf-8"))

    def send_ping(self, payload: bytes = b"") -> None:
        """Send a masked RFC 6455 Ping control frame."""
        if len(payload) > 125:
            raise WsError("Ping payload exceeds 125 bytes")
        self._send_frame(OP_PING, payload)

    def send_pong(self, payload: bytes = b"") -> None:
        """Send a masked RFC 6455 Pong control frame."""
        if len(payload) > 125:
            raise WsError("Pong payload exceeds 125 bytes")
        self._send_frame(OP_PONG, payload)

    def _try_pop_frame(self) -> tuple[bool, int, bytes] | None:
        buf = self._buf
        if len(buf) < 2:
            return None
        b1, b2 = buf[0], buf[1]
        if b1 & 0x70:
            raise WsError(f"Unsupported RSV bits set: 0x{b1 & 0x70:02x}")
        fin, opcode, masked, plen, pos = bool(b1 & 0x80), b1 & 0x0F, bool(b2 & 0x80), b2 & 0x7F, 2
        if plen in (126, 127):
            ext = 2 if plen == 126 else 8
            if len(buf) < pos + ext:
                return None
            plen, pos = struct.unpack("!H" if ext == 2 else "!Q", buf[pos : pos + ext])[0], pos + ext
        mask_key = bytes(buf[pos : pos + 4]) if masked and len(buf) >= pos + 4 else b""
        if masked:
            if len(buf) < pos + 4:
                return None
            pos += 4
        if len(buf) < pos + plen:
            return None
        payload = bytes(buf[pos : pos + plen])
        del buf[: pos + plen]
        return fin, opcode, (_apply_mask(payload, mask_key) if masked else payload)

    def _fill_buffer(self, deadline_ns: int) -> None:
        if self._sock is None or self._closed:
            raise WsClosedError("WebSocket is closed")
        sock = self._sock
        if isinstance(sock, ssl.SSLSocket) and sock.pending() > 0:
            chunk = sock.recv(max(4096, sock.pending()))
            if not chunk:
                raise WsClosedError("Peer closed TLS WebSocket")
            self._buf.extend(chunk)
            return
        rem_ns = deadline_ns - time.monotonic_ns()
        if rem_ns <= 0:
            raise _RecvTimeout()
        readable, _, _ = select.select([sock], [], [], rem_ns / 1_000_000_000.0)
        if not readable:
            raise _RecvTimeout()
        sock.settimeout(max(0.05, (deadline_ns - time.monotonic_ns()) / 1_000_000_000.0))
        try:
            chunk = sock.recv(16384)
        except (TimeoutError, socket.timeout, ssl.SSLWantReadError) as exc:
            if time.monotonic_ns() >= deadline_ns:
                raise _RecvTimeout() from exc
            return
        if not chunk:
            raise WsClosedError("Peer closed WebSocket")
        self._buf.extend(chunk)

    def recv_text(self, timeout_ms: int = 250) -> str | None:
        """Receive next complete UTF-8 text message, handling Ping/Pong and fragmentation."""
        if self._sock is None or self._closed:
            raise WsClosedError("WebSocket is closed")
        deadline_ns = time.monotonic_ns() + max(0, int(timeout_ms)) * 1_000_000
        while True:
            try:
                while (frame := self._try_pop_frame()) is None:
                    self._fill_buffer(deadline_ns)
            except _RecvTimeout:
                return None
            fin, opcode, payload = frame
            if opcode >= 0x8:
                if not fin or len(payload) > 125:
                    raise WsError(f"Invalid control frame opcode=0x{opcode:x}")
                if opcode == OP_PING:
                    self.send_pong(payload)
                elif opcode == OP_CLOSE:
                    code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1000
                    if not self._close_sent:
                        try:
                            self._send_frame(OP_CLOSE, struct.pack("!H", code))
                            self._close_sent = True
                        except OSError:
                            pass
                    self._closed = True
                    raise WsClosedError(f"Peer sent Close frame (code={code})")
                elif opcode != OP_PONG:
                    raise WsError(f"Unknown control opcode: 0x{opcode:x}")
                continue
            if opcode in (OP_TEXT, OP_BINARY):
                if self._frag_opcode is not None:
                    raise WsError("New data frame while fragmented message incomplete")
                if fin:
                    if opcode == OP_TEXT:
                        return payload.decode("utf-8")
                    continue
                self._frag_opcode, self._frag_chunks = opcode, [payload]
            elif opcode == OP_CONT:
                if self._frag_opcode is None:
                    raise WsError("Unexpected continuation frame")
                self._frag_chunks.append(payload)
                if fin:
                    full, orig_op = b"".join(self._frag_chunks), self._frag_opcode
                    self._frag_opcode, self._frag_chunks = None, []
                    if orig_op == OP_TEXT:
                        return full.decode("utf-8")
            else:
                raise WsError(f"Unsupported data opcode: 0x{opcode:x}")

    def close(self) -> None:
        """Send Close frame best-effort and close underlying socket."""
        sock = self._sock
        if sock is None:
            self._closed = True
            return
        if not self._closed and not self._close_sent:
            try:
                sock.settimeout(0.5)
                sock.sendall(encode_frame(OP_CLOSE, struct.pack("!H", 1000), mask=True, fin=True))
                self._close_sent = True
            except OSError:
                pass
        self._closed, self._sock = True, None
        try:
            sock.close()
        except OSError:
            pass

def _rx_exact(conn: socket.socket, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        chunk = conn.recv(n - len(out))
        if not chunk:
            raise EOFError("Mock server EOF")
        out.extend(chunk)
    return bytes(out)

def _read_server_frame(conn: socket.socket) -> tuple[bool, int, bytes]:
    """Minimal blocking RFC 6455 frame reader for the offline mock server."""
    b1, b2 = _rx_exact(conn, 2)
    fin, opcode, masked, plen = bool(b1 & 0x80), b1 & 0x0F, bool(b2 & 0x80), b2 & 0x7F
    if plen in (126, 127):
        plen = struct.unpack("!H" if plen == 126 else "!Q", _rx_exact(conn, 2 if plen == 126 else 8))[0]
    mask_key = _rx_exact(conn, 4) if masked else b""
    payload = _rx_exact(conn, plen)
    return fin, opcode, (_apply_mask(payload, mask_key) if masked else payload)

def _run_self_test() -> int:
    """Offline self-test against ephemeral localhost RFC 6455 mock server."""
    assert [len(c) for c in chunk_topics([f"t{i}" for i in range(20)], 9)] == [9, 9, 2]
    srv_events: dict[str, Any] = {}
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]

    def server_worker() -> None:
        conn, _ = srv.accept()
        with conn:
            req = bytearray()
            while b"\r\n\r\n" not in req:
                req.extend(conn.recv(4096))
            _, hdrs = _parse_http_headers(bytes(req).split(b"\r\n\r\n", 1)[0])
            accept = compute_accept_key(hdrs["sec-websocket-key"])
            conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode("ascii"))
            fin1, op1, pay1 = _read_server_frame(conn)
            srv_events["client_msg"] = (fin1, op1, pay1.decode("utf-8"))
            for raw_f in (
                encode_frame(OP_TEXT, b"hello", mask=False, fin=True),
                encode_frame(OP_TEXT, b"M" * 300, mask=False, fin=True),
                encode_frame(OP_TEXT, b"frag1-", mask=False, fin=False),
                encode_frame(OP_PING, b"hb1", mask=False, fin=True),
                encode_frame(OP_CONT, b"frag2", mask=False, fin=True),
            ):
                conn.sendall(raw_f)
            srv_events["pong"] = _read_server_frame(conn)
            time.sleep(0.08)
            conn.sendall(encode_frame(OP_CLOSE, struct.pack("!H", 1000), mask=False, fin=True))
            srv_events["close_ack"] = _read_server_frame(conn)[:2]

    t = threading.Thread(target=server_worker, daemon=True); t.start()
    client = HftWsClient(f"ws://127.0.0.1:{port}/v5/public/linear", connect_timeout_ms=3000)
    closed_raised = False
    try:
        client.connect(); client.send_text("ping_client")
        assert client.recv_text(1000) == "hello" and client.recv_text(1000) == "M" * 300
        assert client.recv_text(1000) == "frag1-frag2" and client.recv_text(25) is None
        try:
            client.recv_text(1000)
        except WsClosedError:
            closed_raised = True
    finally:
        client.close(); t.join(timeout=3.0); srv.close()
    assert closed_raised and srv_events["client_msg"] == (True, OP_TEXT, "ping_client")
    assert srv_events["pong"] == (True, OP_PONG, b"hb1") and srv_events["close_ack"] == (True, OP_CLOSE)
    print(json.dumps({"self_test": "PASS", "checks": ["rfc6455_handshake", "7bit_16bit", "fragmented_plus_ping", "timeout_none", "pong", "close", "chunk_topics"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for hft_ws_client self-test."""
    parser = argparse.ArgumentParser(description="Pure-stdlib RFC 6455 WebSocket client")
    parser.add_argument("--self-test", action="store_true", help="Run offline mock RFC 6455 self-test")
    args = parser.parse_args(argv)
    return _run_self_test() if args.self_test else (parser.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
