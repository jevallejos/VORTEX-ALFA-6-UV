#!/usr/bin/env python3
"""Shared deterministic E8 arithmetic, HTTP client, and LF I/O utilities for VORTEX-ALFA-6-UV."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any, Iterable
import urllib.error
import urllib.parse
import urllib.request

E8: int = 100_000_000
DEC_E8: Decimal = Decimal(E8)
USER_AGENT: str = "VORTEX-ALFA-6-UV/0A (+readonly-research)"
_RATE_LOCK = threading.Lock()
_HOST_LAST_REQ: dict[str, float] = {}


def _require_int(value: Any, name: str) -> int:
    """Validate that value is an integer and not a bool or float."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be int (not bool/float), got {type(value).__name__}")
    return value


def div_round_half_even(num: int, den: int) -> int:
    """Exact integer division with IEEE 754 round-half-to-even (no float)."""
    num = _require_int(num, "num")
    den = _require_int(den, "den")
    if den == 0:
        raise ZeroDivisionError("Division by zero in div_round_half_even")
    if den < 0:
        num, den = -num, -den
    sign = -1 if num < 0 else 1
    anum = -num if num < 0 else num
    quotient, remainder = divmod(anum, den)
    twice_rem = remainder * 2
    if twice_rem > den or (twice_rem == den and (quotient & 1) == 1):
        quotient += 1
    return sign * quotient


def format_e8(val_e8: int) -> str:
    """Format an E8-scaled integer into a canonical 8-decimal string without float."""
    val_e8 = _require_int(val_e8, "val_e8")
    sign = "-" if val_e8 < 0 else ""
    aval = -val_e8 if val_e8 < 0 else val_e8
    whole, frac = divmod(aval, E8)
    return f"{sign}{whole}.{frac:08d}"


def parse_e8(raw_str: Any, *, strict: bool = False) -> int:
    """Parse exact decimal text into an E8-scaled integer with zero round-trip drift."""
    if raw_str is None or isinstance(raw_str, (bool, float)):
        raise ValueError(f"Unsupported E8 input type: {type(raw_str).__name__}")
    if isinstance(raw_str, int):
        text = str(raw_str)
    elif isinstance(raw_str, Decimal):
        if not raw_str.is_finite():
            raise ValueError(f"Non-finite Decimal input: {raw_str!r}")
        text = str(raw_str)
    elif isinstance(raw_str, str):
        text = raw_str.strip()
    else:
        raise ValueError(f"Unsupported E8 input type: {type(raw_str).__name__}")
    if not text:
        raise ValueError("Empty string cannot be parsed as E8")
    with localcontext() as ctx:
        ctx.prec = max(50, len(text) + 20)
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal string for E8: {raw_str!r}") from exc
        if not dec.is_finite():
            raise ValueError(f"Non-finite E8 input: {raw_str!r}")
        scaled = dec * DEC_E8
        rounded = scaled.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN)
        if strict and scaled != rounded:
            raise ValueError(f"Precision beyond 1e-8 rejected in strict mode: {raw_str!r}")
        val = int(rounded)
        if Decimal(format_e8(val)) * DEC_E8 != Decimal(val):
            raise ValueError(f"E8 round-trip verification failed for {raw_str!r}")
        return val


def mul_e8(a: int, b: int) -> int:
    """Multiply two E8 integers returning an E8 integer (round-half-to-even)."""
    return div_round_half_even(_require_int(a, "a") * _require_int(b, "b"), E8)


def div_e8(num: int, den: int) -> int:
    """Divide two E8-scaled integers returning an E8 integer."""
    return div_round_half_even(_require_int(num, "num") * E8, _require_int(den, "den"))


def bps_e8(num: int, den: int) -> int:
    """Compute (num / den) in basis points scaled by E8 (1 bp = 10^8)."""
    return div_round_half_even(_require_int(num, "num") * 10_000 * E8, _require_int(den, "den"))


def median_e8(values: list[int]) -> int | None:
    """Exact median over E8 integers using integer half-to-even averaging."""
    if not values:
        return None
    cleaned = sorted(_require_int(v, "values[]") for v in values)
    mid = len(cleaned) // 2
    if len(cleaned) % 2 == 1:
        return cleaned[mid]
    return div_round_half_even(cleaned[mid - 1] + cleaned[mid], 2)


def _respect_rate_limit(host: str, min_interval_sec: float) -> None:
    """Enforce per-host minimum request interval using monotonic time."""
    if min_interval_sec <= 0:
        return
    with _RATE_LOCK:
        now = time.monotonic()
        last = _HOST_LAST_REQ.get(host)
        wait = (min_interval_sec - (now - last)) if last is not None else 0.0
        if wait > 0:
            time.sleep(wait)
        _HOST_LAST_REQ[host] = time.monotonic()


def _parse_json_safe(raw_text: str) -> Any:
    """Best-effort JSON parse returning None when body is not valid JSON."""
    if not raw_text:
        return None
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        return None


def http_get_json(
    url: str,
    timeout: int = 15,
    retries: int = 4,
    min_interval_sec: float = 0.12,
) -> dict[str, Any]:
    """Perform GET JSON request with exponential backoff and non-fatal 451/403 handling."""
    host = urllib.parse.urlparse(url).netloc
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    max_attempts = max(1, retries + 1)
    last_status: int | None = None
    last_data: Any = None
    last_error = ""
    for attempt in range(max_attempts):
        _respect_rate_limit(host, min_interval_sec)
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return {"ok": True, "status": int(resp.status), "data": data, "error": "", "url": url}
        except urllib.error.HTTPError as exc:
            last_status = int(exc.code)
            raw_err = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            last_data = _parse_json_safe(raw_err)
            last_error = f"HTTP {last_status}: {exc.reason} {raw_err[:240]}".strip()
            if last_status in (400, 403, 404, 451):
                return {"ok": False, "status": last_status, "data": last_data, "error": last_error, "url": url}
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            delay = 0.5 * (2**attempt)
            if retry_after and retry_after.isdigit():
                delay = max(delay, float(int(retry_after)))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_status, last_data = None, None
            last_error = f"{type(exc).__name__}: {exc}"
            delay = 0.5 * (2**attempt)
        if attempt + 1 < max_attempts:
            time.sleep(min(delay, 16.0))
    return {"ok": False, "status": last_status, "data": last_data, "error": last_error, "url": url}


def write_text_lf(path: str | Path, text: str) -> Path:
    """Atomically write UTF-8 without BOM using pure LF line endings."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(normalized)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def write_json_canonical(path: str | Path, obj: Any) -> Path:
    """Write deterministically sorted, 2-space indented JSON with pure LF ending."""
    return write_text_lf(path, json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


def write_jsonl_canonical(path: str | Path, rows: Iterable[dict[str, Any]]) -> Path:
    """Write canonical compact JSONL with sorted keys and pure LF endings."""
    lines = [json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for r in rows]
    return write_text_lf(path, ("\n".join(lines) + "\n") if lines else "")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Read UTF-8 JSONL rows ignoring blank lines."""
    with open(path, "r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def sha256_file(path: str | Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 Z format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_ms_to_iso(ts_ms: int) -> str:
    """Convert integer UTC epoch milliseconds to ISO-8601 Z string without float."""
    sec, ms = divmod(_require_int(ts_ms, "ts_ms"), 1000)
    dt = datetime.fromtimestamp(sec, tz=timezone.utc)
    if ms == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{ms:03d}Z"


def audit_repo_hygiene(root: str | Path, max_py_lines: int = 350) -> dict[str, Any]:
    """Audit repo for UTF-8 without BOM, pure LF, zero __pycache__/.pyc, and .py line limit."""
    root_path = Path(root).resolve()
    pycache_dirs, pyc_files, bom_files, crlf_files, non_utf8_files = [], [], [], [], []
    oversized_py_files: dict[str, int] = {}
    py_line_counts: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "data_local"))
        cur_dir = Path(dirpath)
        for dname in dirnames:
            if dname == "__pycache__":
                pycache_dirs.append((cur_dir / dname).relative_to(root_path).as_posix())
        for fname in sorted(filenames):
            fpath = cur_dir / fname
            rel = fpath.relative_to(root_path).as_posix()
            if fname.endswith((".pyc", ".pyo")):
                pyc_files.append(rel)
                continue
            raw = fpath.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                bom_files.append(rel)
            if b"\r" in raw:
                crlf_files.append(rel)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                non_utf8_files.append(rel)
                continue
            if fname.endswith(".py"):
                lines = len(text.splitlines())
                py_line_counts[rel] = lines
                if lines > max_py_lines:
                    oversized_py_files[rel] = lines
    ok = not (pycache_dirs or pyc_files or bom_files or crlf_files or non_utf8_files or oversized_py_files)
    return {
        "ok": ok,
        "pycache_dirs": pycache_dirs,
        "pyc_files": pyc_files,
        "bom_files": bom_files,
        "crlf_files": crlf_files,
        "non_utf8_files": non_utf8_files,
        "oversized_py_files": oversized_py_files,
        "py_line_counts": py_line_counts,
    }


def _run_self_test() -> int:
    """Verify exact E8 conversions (max_abs_drift_e8 == 0) and canonical LF writes."""
    cases = [
        ("0", 0),
        ("0.00001234", 1_234),
        ("-0.00002565", -2_565),
        ("46097.20", 4_609_720_000_000),
        ("3626250702.2697", 362_625_070_226_970_000),
        ("0.000000005", 0),
        ("0.000000015", 2),
    ]
    max_abs_drift_e8 = 0
    for raw, expected in cases:
        parsed = parse_e8(raw)
        max_abs_drift_e8 = max(max_abs_drift_e8, abs(parsed - expected))
        assert parsed == expected and parse_e8(format_e8(parsed)) == parsed
    for bad in ("", "   ", "NaN", "nan", "Inf", "-Infinity", None, True, 1.25):
        try:
            parse_e8(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for {bad!r}")
    assert mul_e8(200_000_000, 150_000_000) == 300_000_000
    assert div_e8(100_000_000, 200_000_000) == 50_000_000
    assert bps_e8(15_000_000, 100_000_000_000) == 150_000_000
    assert median_e8([10, 30, 20]) == 20 and median_e8([10, 20, 30, 40]) == 25
    assert utc_ms_to_iso(1767225600000) == "2026-01-01T00:00:00Z"
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        jpath = write_json_canonical(root / "sample.json", {"b": 1, "a": 2})
        lpath = write_jsonl_canonical(root / "rows.jsonl", [{"ts_ms": 2, "v": 1}, {"ts_ms": 1, "v": 2}])
        assert b"\r" not in jpath.read_bytes() and not jpath.read_bytes().startswith(b"\xef\xbb\xbf")
        assert len(read_jsonl(lpath)) == 2 and len(sha256_file(jpath)) == 64
        hyg = audit_repo_hygiene(root)
        assert hyg["ok"], f"Hygiene check failed: {hyg}"
    print(json.dumps({"self_test": "PASS", "max_abs_drift_e8": max_abs_drift_e8}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for v6uv_common self-test."""
    parser = argparse.ArgumentParser(description="VORTEX-ALFA-6-UV shared E8/IO utilities")
    parser.add_argument("--self-test", action="store_true", help="Run offline E8 and I/O self-tests")
    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
