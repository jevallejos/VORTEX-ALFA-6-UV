#!/usr/bin/env python3
"""Zero-dependency pure-integer stderr progress bar for VORTEX-ALFA-6-UV (K=0)."""

from __future__ import annotations

import argparse, ast, io, json, re, sys, time
from pathlib import Path
from typing import Any


def _fmt_hms(seconds: int) -> str:
    """Format non-negative integer seconds as HH:MM:SS."""
    hours, rem = divmod(max(0, int(seconds)), 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


class ProgressBar:
    """Pure-integer, stdlib-only carriage-return progress bar writing solely to stream."""

    def __init__(self, label: str, total: int, enabled: bool = True, width: int = 24, stream: Any = None, min_refresh_ms: int = 150) -> None:
        self.label, self.total, self.enabled = str(label), max(0, int(total)), bool(enabled)
        self.width, self.stream = max(1, int(width)), (sys.stderr if stream is None else stream)
        self.min_refresh_ns = max(0, int(min_refresh_ms)) * 1_000_000
        self.done, self.detail = 0, ""
        self._start_ns, self._last_render_ns, self._last_len, self._finished = time.monotonic_ns(), -1, 0, False

    def _render(self, *, final: bool = False, now_ns: int | None = None) -> None:
        if not self.enabled:
            return
        now = time.monotonic_ns() if now_ns is None else now_ns
        elapsed_ns = max(0, now - self._start_ns)
        elapsed_sec = elapsed_ns // 1_000_000_000
        if final:
            pct, filled, eta_str = 100, self.width, "00:00:00"
        elif self.total <= 0:
            pct, filled, eta_str = 0, 0, "--:--:--"
        else:
            done_c = min(self.done, self.total)
            pct, filled = (done_c * 100) // self.total, (done_c * self.width) // self.total
            eta_str = "--:--:--" if done_c <= 0 else ("00:00:00" if done_c >= self.total else _fmt_hms((elapsed_ns * (self.total - done_c)) // (done_c * 1_000_000_000)))
        bar, suffix = "#" * filled + "-" * (self.width - filled), (f" | {self.detail}" if self.detail else "")
        line = f"[{self.label}] [{bar}] {pct:3d}% ({self.done}/{self.total}) ELAPSED {_fmt_hms(elapsed_sec)} ETA {eta_str}{suffix}"
        pad, self._last_len, self._last_render_ns = " " * max(0, self._last_len - len(line)), len(line), now
        end = "\n" if final else ""
        self.stream.write(f"\r{line}{pad}{end}"); self.stream.flush()

    def advance(self, step: int = 1, detail: str = "") -> None:
        """Increment progress counter and redraw when throttle or completion triggers."""
        if self._finished:
            return
        self.done = min(self.total, self.done + max(0, int(step)))
        if detail:
            self.detail = str(detail)
        if not self.enabled:
            return
        now = time.monotonic_ns()
        if self._last_render_ns < 0 or (self.total > 0 and self.done >= self.total) or (now - self._last_render_ns >= self.min_refresh_ns):
            self._render(final=False, now_ns=now)

    def set_detail(self, detail: str = "") -> None:
        """Update active detail label and redraw immediately without incrementing done."""
        if not self._finished:
            self.detail = str(detail)
            if self.enabled:
                self._render(final=False)

    def finish(self, detail: str = "DONE") -> None:
        """Force final 100% render with space padding and trailing newline."""
        if not self._finished:
            self._finished, self.detail = True, str(detail)
            if self.total > 0:
                self.done = self.total
            if self.enabled:
                self._render(final=True)


def _run_self_test() -> int:
    """Offline self-test verifying StringIO output, HH:MM:SS ETA, silent mode, and zero floating calls."""
    ticks, orig_ns, buf = iter([0, 0, 10_000_000_000, 20_000_000_000]), time.monotonic_ns, io.StringIO()
    time.monotonic_ns = lambda: next(ticks)
    try:
        pb = ProgressBar("test_bar", 4, enabled=True, width=8, stream=buf, min_refresh_ms=0)
        pb.set_detail("SOLUSDT kline_5m"); pb.advance(2, "ETHUSDT kline_5m"); pb.finish("DONE")
    finally:
        time.monotonic_ns = orig_ns
    frames = buf.getvalue().split("\r")
    assert len(frames) == 4 and frames[0] == "" and frames[-1].endswith("\n")
    assert "0% (0/4) ELAPSED 00:00:00 ETA --:--:-- | SOLUSDT kline_5m" in frames[1] and "50% (2/4) ELAPSED 00:00:10 ETA 00:00:10 | ETHUSDT kline_5m" in frames[2]
    assert "100% (4/4) ELAPSED 00:00:20 ETA 00:00:00 | DONE" in frames[3] and len(frames[3].rstrip("\n")) >= len(frames[2]) and frames[3].rstrip("\n").endswith(" ")
    assert len(re.findall(r"\b\d{2}:\d{2}:\d{2}\b", buf.getvalue())) >= 5
    silent_buf = io.StringIO(); pb_off = ProgressBar("silent", 3, enabled=False, stream=silent_buf)
    pb_off.set_detail("X"); pb_off.advance(1, "Y"); pb_off.finish("DONE")
    assert silent_buf.getvalue() == ""
    src, bad_fn = Path(__file__).read_text(encoding="utf-8"), "flo" + "at"
    assert not re.search(rf"\b{bad_fn}\s*\(", src)
    for node in ast.walk(ast.parse(src, filename=__file__)):
        assert not isinstance(node, ast.Div)
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            assert getattr(node.func, "id", getattr(node.func, "attr", None)) != bad_fn
    print(json.dumps({"self_test": "PASS", "checks": ["progress_0_50_100", "hms_eta", "disabled_silent", "ast_zero_float"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_progress self-test."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV stdlib progress bar")
    parser.add_argument("--self-test", action="store_true", help="Run offline progress bar self-tests")
    args = parser.parse_args(argv)
    return _run_self_test() if args.self_test else (parser.print_help() or 0)


if __name__ == "__main__":
    sys.exit(main())
