#!/usr/bin/env python3
"""Core deterministic E8, ProgressBar, AST zero-float, and hygiene tests for VORTEX-6-HFT-UV."""

from __future__ import annotations

import ast
from decimal import Decimal
from fractions import Fraction
import io
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
RESEARCH_DIR = REPO_ROOT / "scripts" / "research"
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import v6uv_common  # noqa: E402
import v6uv_progress  # noqa: E402

E8 = v6uv_common.E8
BANNED_FLOAT_IMPORTS = {"math", "numpy", "pandas", "scipy", "statistics"}
E8_CORE_FUNCS = {
    "_require_int", "div_round_half_even", "format_e8", "parse_e8",
    "mul_e8", "div_e8", "bps_e8", "median_e8", "utc_ms_to_iso", "utc_now_iso",
}


class TestE8Arithmetic(unittest.TestCase):
    """Verify exact E8 integer arithmetic against fractions.Fraction and strict float rejection."""

    def test_parse_and_format_e8_against_fraction_oracle(self) -> None:
        samples = [
            "0", "-0", "0.00001234", "-0.00002565", "46097.20", "3626250702.2697",
            "0.000000005", "0.000000015", "-0.000000005", "-0.000000015",
            "123.456789005", "123.456789015",
        ]
        max_abs_drift_e8 = 0
        for raw in samples:
            oracle = round(Fraction(raw) * E8)
            got = v6uv_common.parse_e8(raw)
            max_abs_drift_e8 = max(max_abs_drift_e8, abs(got - oracle))
            self.assertEqual(got, oracle)
            formatted = v6uv_common.format_e8(got)
            self.assertEqual(v6uv_common.parse_e8(formatted), got)
            self.assertEqual(Fraction(formatted), Fraction(got, E8))
        self.assertEqual(max_abs_drift_e8, 0)
        self.assertEqual(v6uv_common.parse_e8(42), 42 * E8)
        self.assertEqual(v6uv_common.parse_e8(Decimal("1.25000000")), 125_000_000)
        with self.assertRaises(ValueError):
            v6uv_common.parse_e8("0.000000005", strict=True)

    def test_div_mul_bps_against_fraction_oracle(self) -> None:
        div_pairs = [
            (1, 2), (3, 2), (-1, 2), (-3, 2), (5, -2),
            (-5, -2), (7, 4), (-7, 4), (10, 3), (-10, 3),
        ]
        max_abs_drift = 0
        for num, den in div_pairs:
            oracle = round(Fraction(num, den))
            got = v6uv_common.div_round_half_even(num, den)
            max_abs_drift = max(max_abs_drift, abs(got - oracle))
            self.assertEqual(got, oracle)
        self.assertEqual(max_abs_drift, 0)

        e8_pairs = [
            (150_000_000, 200_000_000), (-150_000_000, 200_000_000), (5, 2),
            (15, 2), (123_456_789, 987_654_321), (-333_333_333, 700_000_000),
        ]
        max_e8_drift = 0
        for a, b in e8_pairs:
            mul_o, div_o = round(Fraction(a * b, E8)), round(Fraction(a * E8, b))
            bps_o = round(Fraction(a * 10_000 * E8, b))
            mul_g, div_g = v6uv_common.mul_e8(a, b), v6uv_common.div_e8(a, b)
            bps_g = v6uv_common.bps_e8(a, b)
            max_e8_drift = max(max_e8_drift, abs(mul_g - mul_o), abs(div_g - div_o), abs(bps_g - bps_o))
            self.assertEqual((mul_g, div_g, bps_g), (mul_o, div_o, bps_o))
        self.assertEqual(max_e8_drift, 0)
        for fn in (v6uv_common.div_round_half_even, v6uv_common.div_e8, v6uv_common.bps_e8):
            with self.assertRaises(ZeroDivisionError):
                fn(1, 0)

    def test_strict_rejection_of_float_nan_inf_and_invalid_types(self) -> None:
        bad_parse = [
            1.25, 0.0, float("nan"), float("inf"), float("-inf"),
            Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"),
            "NaN", "nan", "Inf", "-Infinity", "", "   ", None, True, False,
        ]
        for bad in bad_parse:
            with self.assertRaises(ValueError):
                v6uv_common.parse_e8(bad)
        for bad_num in (1.0, float("nan"), float("inf"), True):
            with self.assertRaises(TypeError):
                v6uv_common.format_e8(bad_num)
            with self.assertRaises(TypeError):
                v6uv_common.div_round_half_even(bad_num, 2)
            with self.assertRaises(TypeError):
                v6uv_common.mul_e8(bad_num, E8)
            with self.assertRaises(TypeError):
                v6uv_common.div_e8(E8, bad_num)
            with self.assertRaises(TypeError):
                v6uv_common.bps_e8(bad_num, E8)


class TestProgressBar(unittest.TestCase):
    """Verify stdlib ProgressBar rendering in StringIO without float."""

    def test_progress_0_50_100_and_silent_mode(self) -> None:
        ticks = iter([0, 0, 10_000_000_000, 20_000_000_000])
        orig_ns = v6uv_progress.time.monotonic_ns
        buf = io.StringIO()
        v6uv_progress.time.monotonic_ns = lambda: next(ticks)
        try:
            pb = v6uv_progress.ProgressBar("hft_l2", 4, enabled=True, width=10, stream=buf, min_refresh_ms=0)
            pb.set_detail("init")
            pb.advance(2, "half")
            pb.finish("DONE")
            pb.advance(1, "ignored")
        finally:
            v6uv_progress.time.monotonic_ns = orig_ns
        frames = buf.getvalue().split("\r")
        self.assertEqual(len(frames), 4)
        self.assertEqual(frames[0], "")
        self.assertTrue(frames[-1].endswith("\n"))
        self.assertIn("0% (0/4) ELAPSED 00:00:00 ETA --:--:-- | init", frames[1])
        self.assertIn("50% (2/4) ELAPSED 00:00:10 ETA 00:00:10 | half", frames[2])
        self.assertIn("100% (4/4) ELAPSED 00:00:20 ETA 00:00:00 | DONE", frames[3])

        silent_buf = io.StringIO()
        pb_off = v6uv_progress.ProgressBar("silent", 3, enabled=False, stream=silent_buf)
        pb_off.set_detail("x")
        pb_off.advance(2, "y")
        pb_off.finish("DONE")
        self.assertEqual(silent_buf.getvalue(), "")


class TestAstZeroFloatAndRepoHygiene(unittest.TestCase):
    """Enforce zero-float AST rules on core modules and clean repository hygiene."""

    @staticmethod
    def _scan_node(node: ast.AST) -> tuple[int, int, int]:
        float_calls, float_consts, div_ops = 0, 0, 0
        for child in ast.walk(node):
            if isinstance(child, ast.Div):
                div_ops += 1
            elif isinstance(child, ast.Constant) and isinstance(child.value, float):
                float_consts += 1
            elif isinstance(child, ast.Call) and isinstance(child.func, (ast.Name, ast.Attribute)):
                if getattr(child.func, "id", getattr(child.func, "attr", None)) == "float":
                    float_calls += 1
        return float_calls, float_consts, div_ops

    @staticmethod
    def _imported_roots(tree: ast.Module) -> set[str]:
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        return roots

    def test_ast_zero_float_core_modules(self) -> None:
        prog_tree = ast.parse((RESEARCH_DIR / "v6uv_progress.py").read_text(encoding="utf-8"))
        self.assertFalse(self._imported_roots(prog_tree) & BANNED_FLOAT_IMPORTS)
        self.assertEqual(self._scan_node(prog_tree), (0, 0, 0))

        common_tree = ast.parse((RESEARCH_DIR / "v6uv_common.py").read_text(encoding="utf-8"))
        self.assertFalse(self._imported_roots(common_tree) & BANNED_FLOAT_IMPORTS)
        funcs = {n.name: n for n in common_tree.body if isinstance(n, ast.FunctionDef)}
        self.assertTrue(E8_CORE_FUNCS.issubset(funcs.keys()))
        for name in E8_CORE_FUNCS:
            self.assertEqual(self._scan_node(funcs[name]), (0, 0, 0), f"Float/Div in {name}")
        for stmt in common_tree.body:
            if not isinstance(stmt, ast.FunctionDef):
                self.assertEqual(self._scan_node(stmt)[:2], (0, 0))
        float_call_funcs = {n for n, fn in funcs.items() if self._scan_node(fn)[0] > 0}
        float_lit_funcs = {n for n, fn in funcs.items() if self._scan_node(fn)[1] > 0}
        self.assertTrue(float_call_funcs.issubset({"http_get_json"}))
        self.assertTrue(float_lit_funcs.issubset({"_respect_rate_limit", "http_get_json", "_run_self_test"}))

    def test_repo_hygiene(self) -> None:
        res = v6uv_common.audit_repo_hygiene(REPO_ROOT, max_py_lines=350)
        self.assertTrue(res["ok"], f"Hygiene failure: {res}")
        for key in ("pycache_dirs", "pyc_files", "bom_files", "crlf_files", "non_utf8_files", "oversized_py_files"):
            self.assertFalse(res[key], f"Unexpected {key}: {res[key]}")
        expected_py = {
            "scripts/research/v6uv_common.py",
            "scripts/research/v6uv_progress.py",
            "tests/test_hft_core.py",
        }
        self.assertTrue(expected_py.issubset(set(res["py_line_counts"].keys())))
        self.assertLessEqual(res["py_line_counts"]["tests/test_hft_core.py"], 220)


if __name__ == "__main__":
    unittest.main()
