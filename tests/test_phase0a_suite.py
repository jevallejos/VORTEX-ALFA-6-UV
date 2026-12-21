#!/usr/bin/env python3
"""Adversarial QA, Red-Team & Determinism suite for VORTEX-ALFA-6-UV Phase 0A (K=0)."""

from __future__ import annotations

import ast, contextlib, hashlib, io, json, re, sys, tempfile, unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
RESEARCH_DIR = REPO_ROOT / "scripts" / "research"
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import binance_fapi_collector, bybit_v5_collector, dataset_auditor, l5_orderbook_census, v6uv_common, v6uv_progress  # noqa: E402

E8, HOUR_MS, DAY_MS = 100_000_000, 3_600_000, 86_400_000
BANNED_TICKERS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "FILUSDT", "IOTXUSDT", "NMRUSDT", "RIVERUSDT", "ZETAUSDT")


def _frac_round_e8(val: Fraction) -> int:
    """Independent Fraction-based round-half-to-even E8 oracle."""
    return round(val * E8)


def _walk_book_oracle(levels: list[tuple[str, str]], target_usd: int, mid: Fraction, side: str) -> tuple[dict[str, int | str | None], int | None]:
    """Independent exact rational orderbook-walking oracle using fractions.Fraction."""
    rem, filled_usd, total_qty, consumed = Fraction(target_usd), Fraction(0), Fraction(0), 0
    for p_str, q_str in levels:
        if rem <= 0:
            break
        p, q = Fraction(p_str), Fraction(q_str)
        if p <= 0 or q <= 0:
            continue
        consumed += 1
        lvl_usd = p * q
        take_usd = lvl_usd if lvl_usd <= rem else rem
        filled_usd += take_usd
        total_qty += take_usd / p
        rem -= take_usd
    if rem > 0 or total_qty <= 0:
        return {"status": "UNFILLABLE_L50", "slippage_bps_e8": None, "vwap_e8": None, "filled_usd_e8": round(filled_usd * E8), "levels_consumed": consumed}, None
    vwap = filled_usd / total_qty
    vwap_e8 = _frac_round_e8(vwap)
    vwap_q = Fraction(vwap_e8, E8)
    delta_q = (vwap_q - mid) if side == "buy_to_cover" else (mid - vwap_q)
    delta_exact = (vwap - mid) if side == "buy_to_cover" else (mid - vwap)
    return (
        {"status": "FILLED", "slippage_bps_e8": _frac_round_e8((delta_q / mid) * 10_000), "vwap_e8": vwap_e8, "filled_usd_e8": round(filled_usd * E8), "levels_consumed": consumed},
        _frac_round_e8((delta_exact / mid) * 10_000),
    )


def _bar_e8(ts_ms: int, close_e8: int, open_e8: int | None = None, turnover_e8: int = 1_000_000 * E8) -> dict[str, int]:
    """Construct a valid synthetic OHLCV row in E8 integer space."""
    o = close_e8 if open_e8 is None else open_e8
    return {"ts_ms": ts_ms, "open_e8": o, "high_e8": max(o, close_e8), "low_e8": min(o, close_e8), "close_e8": close_e8, "volume_e8": 100 * E8, "turnover_e8": turnover_e8}


class TestExactE8Arithmetic(unittest.TestCase):
    """Group 1: Exact E8 arithmetic, half-to-even ties, large turnovers, and strict rejections."""

    def test_parse_format_and_zero_drift(self) -> None:
        cases = [
            ("0", 0, "0.00000000"), ("0.00001234", 1_234, "0.00001234"), ("-0.00002565", -2_565, "-0.00002565"),
            ("3626250702.2697", 362_625_070_226_970_000, "3626250702.26970000"),
            ("9876543210.12345678", 987_654_321_012_345_678, "9876543210.12345678"),
            ("0.000000025", 2, "0.00000002"), ("0.000000035", 4, "0.00000004"), ("-0.000000035", -4, "-0.00000004"),
        ]
        max_drift = 0
        for raw, expected_int, canonical in cases:
            oracle = _frac_round_e8(Fraction(raw))
            self.assertEqual(oracle, expected_int)
            parsed = v6uv_common.parse_e8(raw)
            formatted = v6uv_common.format_e8(parsed)
            self.assertEqual((parsed, formatted), (oracle, canonical))
            max_drift = max(max_drift, abs(v6uv_common.parse_e8(formatted) - parsed))
        self.assertEqual(max_drift, 0)
        self.assertNotEqual(int(float("9876543210.12345678") * E8), 987_654_321_012_345_678)

    def test_div_round_half_even_mul_div_bps_against_fraction_oracle(self) -> None:
        ties = [(1, 2, 0), (3, 2, 2), (5, 2, 2), (7, 2, 4), (-1, 2, 0), (-3, 2, -2), (-5, 2, -2), (3, -2, -2), (-3, -2, 2), (5, 3, 2), (4, 3, 1)]
        for num, den, exp in ties:
            self.assertEqual(v6uv_common.div_round_half_even(num, den), round(Fraction(num, den)))
            self.assertEqual(v6uv_common.div_round_half_even(num, den), exp)
        with self.assertRaises(ZeroDivisionError):
            v6uv_common.div_round_half_even(1, 0)
        for a, b in [(123_456_789, 987_654_321), (-25_000_000, 333_333_333), (362_625_070_226_970_000, 150_000_000)]:
            self.assertEqual(v6uv_common.mul_e8(a, b), round(Fraction(a * b, E8)))
            self.assertEqual(v6uv_common.div_e8(a, b), round(Fraction(a * E8, b)))
            self.assertEqual(v6uv_common.bps_e8(a, b), round(Fraction(a * 10_000 * E8, b)))

    def test_strict_rejection_of_non_finite_and_invalid_types(self) -> None:
        bad_parse = [
            "NaN", "nan", "sNaN", "Inf", "-Infinity", "", "   ", None, True, False, 1.25,
            float("nan"), float("inf"), Decimal("NaN"), Decimal("sNaN"), Decimal("Inf"), Decimal("-Infinity"),
        ]
        for bad in bad_parse:
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                v6uv_common.parse_e8(bad)
        with self.assertRaises(ValueError):
            v6uv_common.parse_e8("0.000000005", strict=True)
        for bad_int in (True, False, 1.25, None, "100"):
            for fn in (v6uv_common.format_e8, lambda x: v6uv_common.mul_e8(x, E8), lambda x: v6uv_common.div_e8(E8, x), lambda x: v6uv_common.bps_e8(x, E8), lambda x: v6uv_common.div_round_half_even(x, 2)):
                with self.assertRaises((ValueError, TypeError)):
                    fn(bad_int)


class TestDynamicFundingInference(unittest.TestCase):
    """Group 2: Dynamic fundingIntervalHour sorting, dedup, and 8h->4h->1h->4h transition."""

    def test_unsorted_with_duplicates_and_interval_transitions(self) -> None:
        t0 = 1_767_225_600_000
        existing = [{"ts_ms": t0 + 13 * HOUR_MS, "funding_rate_e8": -2_565}, {"ts_ms": t0, "funding_rate_e8": 1_000}, {"ts_ms": t0 + 12 * HOUR_MS, "funding_rate_e8": 2_000}]
        incoming = [{"ts_ms": t0 + 17 * HOUR_MS, "funding_rate_e8": 3_000}, {"ts_ms": t0 + 8 * HOUR_MS, "funding_rate_e8": 1_500}, {"ts_ms": t0 + 12 * HOUR_MS, "funding_rate_e8": 2_222}]
        inferred = bybit_v5_collector.infer_funding_intervals(bybit_v5_collector.merge_dedup_sort_rows(existing, incoming))
        ts_seq = [r["ts_ms"] for r in inferred]
        self.assertEqual(ts_seq, [t0 + h * HOUR_MS for h in (0, 8, 12, 13, 17)])
        self.assertTrue(all(ts_seq[i] > ts_seq[i - 1] for i in range(1, len(ts_seq))))
        self.assertEqual([r["inferred_interval_hours"] for r in inferred], [None, 8, 4, 1, 4])
        self.assertEqual(inferred[2]["funding_rate_e8"], 2_222)
        direct = bybit_v5_collector.infer_funding_intervals([{"ts_ms": t0 + h * HOUR_MS, "funding_rate_e8": 0} for h in (17, 8, 0, 13, 12)])
        self.assertEqual([r["inferred_interval_hours"] for r in direct], [None, 8, 4, 1, 4])


class TestDedupOrderAndGapCounting(unittest.TestCase):
    """Group 3: Deduplication, strict ordering, and exact gap counting on 5m, 15m, and 1h."""

    def test_merge_dedup_and_exact_gap_metrics_across_timeframes(self) -> None:
        t0 = 1_767_225_600_000
        specs = [
            ("bybit_kline_5m", 300_000, "SYM5M", [0, 1, 2, 5, 6, 9], 10, 2, 4, "40.0000"),
            ("bybit_kline_15m", 900_000, "SYM15M", [0, 1, 2, 4, 5, 6, 7], 8, 1, 1, "12.5000"),
            ("bybit_kline_1h", 3_600_000, "SYM1H", [0, 1, 4, 5, 6, 7, 8, 9], 10, 1, 2, "20.0000"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder, step_ms, sym, offsets, *_rest in specs:
                existing = [_bar_e8(t0 + k * step_ms, 100 * E8) for k in reversed(offsets)]
                incoming = [_bar_e8(t0 + offsets[1] * step_ms, 105 * E8), _bar_e8(t0 + offsets[-1] * step_ms, 101 * E8)]
                merged = bybit_v5_collector.merge_dedup_sort_rows(existing, incoming)
                self.assertEqual([r["ts_ms"] for r in merged], [t0 + k * step_ms for k in offsets])
                self.assertEqual(merged[1]["close_e8"], 105 * E8)
                v6uv_common.write_jsonl_canonical(root / folder / f"{sym}.jsonl", merged)
            v6uv_common.write_jsonl_canonical(root / "bybit_kline_5m" / "RAW5M.jsonl", [_bar_e8(t0 + k * 300_000, 100 * E8) for k in (4, 0, 2, 0)])
            audit = dataset_auditor.audit_dataset(root)
            for folder, _step, sym, offsets, exp_bars, exp_gaps, exp_missing, exp_pct in specs:
                s_rep = audit["series_integrity"][folder]["symbols"][sym]
                self.assertTrue(s_rep["strictly_monotonic"])
                self.assertEqual((s_rep["duplicate_count"], s_rep["rows"]), (0, len(offsets)))
                self.assertEqual((s_rep["expected_bars"], s_rep["gap_count"], s_rep["missing_bars"], s_rep["gap_pct_str"]), (exp_bars, exp_gaps, exp_missing, exp_pct))
            raw_rep = audit["series_integrity"]["bybit_kline_5m"]["symbols"]["RAW5M"]
            self.assertFalse(raw_rep["strictly_monotonic"])
            self.assertEqual((raw_rep["duplicate_count"], raw_rep["expected_bars"], raw_rep["gap_count"], raw_rep["missing_bars"], raw_rep["gap_pct_str"]), (1, 5, 2, 2, "40.0000"))


class TestIndependentBookWalking(unittest.TestCase):
    """Group 4: Closed-form L5/L50 book-walking verified against independent Fraction oracle."""

    def test_snapshot_and_walk_book_against_fraction_oracle(self) -> None:
        raw_asks = [("125.00", "4.0"), ("50.00", "2.0"), ("200.00", "3.0"), ("80.00", "5.0"), ("100.00", "5.0"), ("62.50", "2.4"), ("0.00", "10.0")]
        raw_bids = [("20.00", "20.0"), ("40.00", "3.0"), ("16.00", "25.0"), ("32.00", "5.0"), ("25.00", "10.0"), ("10.00", "0.0")]
        sorted_asks = sorted([(p, q) for p, q in raw_asks if Fraction(p) > 0 and Fraction(q) > 0], key=lambda x: Fraction(x[0]))
        sorted_bids = sorted([(p, q) for p, q in raw_bids if Fraction(p) > 0 and Fraction(q) > 0], key=lambda x: Fraction(x[0]), reverse=True)
        snap = l5_orderbook_census.analyze_orderbook_snapshot({"a": raw_asks, "b": raw_bids})
        best_bid, best_ask = Fraction("40.00"), Fraction("50.00")
        mid = (best_bid + best_ask) / 2
        bid_l1, ask_l1 = Fraction("40.00") * Fraction("3.0"), Fraction("50.00") * Fraction("2.0")
        bid_l5 = sum(Fraction(p) * Fraction(q) for p, q in sorted_bids[:5])
        ask_l5 = sum(Fraction(p) * Fraction(q) for p, q in sorted_asks[:5])
        self.assertEqual(snap["mid_e8"], _frac_round_e8(mid))
        self.assertEqual((snap["bid_l1_usd_e8"], snap["ask_l1_usd_e8"]), (_frac_round_e8(bid_l1), _frac_round_e8(ask_l1)))
        self.assertEqual((snap["bid_l5_usd_e8"], snap["ask_l5_usd_e8"], snap["min_l5_usd_e8"]), (_frac_round_e8(bid_l5), _frac_round_e8(ask_l5), _frac_round_e8(min(bid_l5, ask_l5))))
        self.assertEqual(snap["spread_bps_e8"], _frac_round_e8(((best_ask - best_bid) / mid) * 10_000))
        for tier in (100, 200, 500, 1000, 2000):
            exp_buy, cont_buy = _walk_book_oracle(sorted_asks, tier, mid, "buy_to_cover")
            exp_sell, cont_sell = _walk_book_oracle(sorted_bids, tier, mid, "sell")
            self.assertEqual(snap["buy_to_cover"][str(tier)], exp_buy)
            self.assertEqual(snap["sell"][str(tier)], exp_sell)
            if cont_buy is not None:
                self.assertLessEqual(abs(snap["buy_to_cover"][str(tier)]["slippage_bps_e8"] - cont_buy), 200)
            if cont_sell is not None:
                self.assertLessEqual(abs(snap["sell"][str(tier)]["slippage_bps_e8"] - cont_sell), 200)
        self.assertEqual((snap["sell"]["2000"]["status"], snap["buy_to_cover"]["2000"]["status"]), ("UNFILLABLE_L50", "FILLED"))
        unfill_buy = l5_orderbook_census.simulate_walk_book([(50 * E8, 2 * E8)], 500 * E8, 45 * E8, "buy_to_cover")
        self.assertEqual(unfill_buy, {"status": "UNFILLABLE_L50", "slippage_bps_e8": None, "vwap_e8": None, "filled_usd_e8": 100 * E8, "levels_consumed": 1})


class TestBinanceHttp451Degradation(unittest.TestCase):
    """Group 5: Graceful HTTP 451 degradation and exact 1h taker_buy_share_e8 conversion."""

    def test_main_http_451_degrades_with_zero_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            mock_451 = lambda url: {"ok": False, "status": 451, "data": None, "error": "HTTP 451: Restricted location", "url": url}
            with patch.object(binance_fapi_collector, "http_get_json", side_effect=mock_451):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = binance_fapi_collector.main(["--out-dir", str(out_dir), "--days", "1", "--symbols", "BTCUSDT,ETHUSDT"])
            self.assertEqual(rc, 0)
            status_path = out_dir / "census" / "binance_status.json"
            raw = status_path.read_bytes()
            self.assertNotIn(b"\r", raw)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual((payload["status"], payload["http_status"], payload["symbols_ok"]), ("DEGRADED_GEO_451", 451, []))

    def test_valid_1h_payload_exact_taker_buy_share_e8(self) -> None:
        t0 = 1_767_225_600_000
        t1, t2, w_end = t0 + HOUR_MS, t0 + 2 * HOUR_MS, t0 + 3 * HOUR_MS
        klines = [
            [t1, "10.00", "11.00", "9.50", "10.25", "100", t1 + HOUR_MS - 1, "0", 1, "0", "0", "0"],
            [t0, "120.00", "125.00", "119.00", "123.45", "10", t0 + HOUR_MS - 1, "1000.00", 5, "3", "375.00", "0"],
            [t2, "10.25", "12.00", "10.00", "11.50", "50", t2 + HOUR_MS - 1, "7.0", 2, "1", "3.0", "0"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            res = binance_fapi_collector.collect_binance_1h(out_dir, ["ETHUSDT"], t0, w_end, fetch_fn=lambda u: {"ok": True, "status": 200, "data": klines, "error": "", "url": u})
            self.assertEqual(res["status"], "OK")
            rows = v6uv_common.read_jsonl(out_dir / "binance_1h" / "ETHUSDT.jsonl")
            self.assertEqual([r["ts_ms"] for r in rows], [t0, t1, t2])
            self.assertEqual(rows[0]["close_e8"], _frac_round_e8(Fraction("123.45")))
            self.assertEqual(rows[0]["taker_buy_share_e8"], _frac_round_e8(Fraction("375.00") / Fraction("1000.00")))
            self.assertEqual(rows[1]["taker_buy_share_e8"], 0)
            self.assertEqual(rows[2]["taker_buy_share_e8"], _frac_round_e8(Fraction(3, 7)))


class TestDeterministicAudit2xSha256(unittest.TestCase):
    """Group 6: Complete synthetic dataset audit with 2x SHA-256 determinism & exact counts."""

    def test_audit_dataset_2x_sha256_survivorship_and_pumps(self) -> None:
        w_start = 1_767_225_600_000
        w_end = w_start + 3 * DAY_MS
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data_local"
            v6uv_common.write_json_canonical(root / "census" / "download_manifest.json", {"days": 3, "window_start_ms": w_start, "window_end_ms": w_end})
            v6uv_common.write_json_canonical(root / "census" / "bybit_instruments_snapshot.json", {"instruments": [
                {"symbol": "ALPHAUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "launchTime": str(w_start - 5 * DAY_MS), "priceFilter": {"tickSize": "0.05"}, "tick_size_e8": 5_000_000},
                {"symbol": "BETAUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "launchTime": str(w_start + 2 * HOUR_MS), "lotSizeFilter": {"qtyStep": "0.1", "minNotionalValue": "10"}, "qty_step_e8": 10_000_000, "min_notional_value_e8": 1_000_000_000},
                {"symbol": "GAMMAUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Trading", "launchTime": str(w_start)},
                {"symbol": "DEADUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "Closed", "launchTime": str(w_start - 20 * DAY_MS)},
                {"symbol": "SOONUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "status": "PreLaunch", "launchTime": "0"},
                {"symbol": "SOLUSDC", "contractType": "LinearPerpetual", "quoteCoin": "USDC", "status": "Trading", "launchTime": str(w_start - 5 * DAY_MS)},
            ]})
            v6uv_common.write_json_canonical(root / "census" / "l5_census_report.json", {"cross_sectional_warning": True, "cross_sectional_warning_message": "Snapshot only", "symbols_count": 2, "symbols": [
                {"symbol": "ALPHAUSDT", "cohort_tags": ["BYBIT_MANIFEST"], "is_m1_exclusive_audit": False, "med_min_l5_byb_e8": 40_000 * E8, "buy_to_cover": {"500": {"slippage_bps_str": "2.00000000"}}, "sell": {}},
                {"symbol": "NMRUSDT", "cohort_tags": ["M1_EXCLUSIVE_AUDIT"], "is_m1_exclusive_audit": True, "med_min_l5_byb_e8": 500 * E8, "buy_to_cover": {"500": {"slippage_bps_str": "UNFILLABLE_L50"}}, "sell": {}},
            ]})
            v6uv_common.write_json_canonical(root / "census" / "binance_status.json", {"http_status": 451, "status": "DEGRADED_GEO_451"})
            v6uv_common.write_jsonl_canonical(root / "bybit_kline_5m" / "ALPHAUSDT.jsonl", [_bar_e8(w_start + k * 300_000, 50 * E8) for k in (0, 1, 2, 4, 5, 6)])
            v6uv_common.write_jsonl_canonical(root / "bybit_kline_15m" / "ALPHAUSDT.jsonl", [_bar_e8(w_start + k * 900_000, 50 * E8) for k in range(4)])
            # Bars 0..27: base close=50; bars 1..4 turnover=5M, bars 5..27 turnover=0.5M; bar 27 (+50%) has 16.5M < 20M so excluded.
            closes = {24: 60 * E8, 25: 65 * E8, 26: 70 * E8, 27: 75 * E8}
            k1h = [_bar_e8(w_start + i * HOUR_MS, closes.get(i, 50 * E8), 50 * E8, (5_000_000 if 1 <= i <= 4 else 500_000) * E8) for i in range(28)]
            v6uv_common.write_jsonl_canonical(root / "bybit_kline_1h" / "ALPHAUSDT.jsonl", k1h)
            v6uv_common.write_jsonl_canonical(root / "bybit_mark_1h" / "ALPHAUSDT.jsonl", [_bar_e8(w_start + k * HOUR_MS, 50 * E8) for k in range(4)])
            v6uv_common.write_jsonl_canonical(root / "bybit_index_1h" / "ALPHAUSDT.jsonl", [_bar_e8(w_start + k * HOUR_MS, 50 * E8) for k in range(4)])
            f_rows = bybit_v5_collector.infer_funding_intervals([{"ts_ms": w_start + h * HOUR_MS, "funding_rate_e8": 10_000} for h in (0, 8, 12, 13, 17, 29)])
            v6uv_common.write_jsonl_canonical(root / "bybit_funding" / "ALPHAUSDT.jsonl", f_rows)
            v6uv_common.write_jsonl_canonical(root / "binance_1h" / "ALPHAUSDT.jsonl", [{"ts_ms": w_start, "close_e8": 50 * E8, "quote_volume_e8": 100_000 * E8, "taker_buy_share_e8": 50_000_000}])
            out1, out2 = Path(tmp) / "audit_1.json", Path(tmp) / "audit_2.json"
            s1, s2 = dataset_auditor.audit_dataset(root, out1), dataset_auditor.audit_dataset(root, out2)
            h1, h2 = hashlib.sha256(out1.read_bytes()).hexdigest(), hashlib.sha256(out2.read_bytes()).hexdigest()
            self.assertEqual((h1, h1), (h2, v6uv_common.sha256_file(out1)))
            self.assertEqual(s1, s2)
            self.assertEqual((s1["max_abs_drift_e8"], s1["k_budget_used"], s1["m_cum_v6uv"]), (0, 0, 0))
            surv = s1["survivorship_audit"]
            self.assertEqual(surv["all_linear_status_counts"], {"Closed": 1, "PreLaunch": 1, "Trading": 4})
            self.assertEqual(surv["usdt_perp_status_counts"], {"Closed": 1, "PreLaunch": 1, "Trading": 3})
            self.assertEqual((surv["launched_inside_window_count"], surv["launched_inside_window_symbols"]), (1, ["BETAUSDT"]))
            self.assertEqual((surv["trading_usdt_perp_count"], surv["closed_usdt_perp_count"]), (3, 1))
            self.assertEqual((surv["censored_fraction_str"], surv["delisting_ratio_str"]), ("0.333333", "0.250000"))
            pumps = s1["descriptive_1h_windows"]["totals"]
            self.assertEqual((pumps["contiguous_24h_bars"], pumps["turnover_ge_20m_bars"]), (4, 3))
            self.assertEqual((pumps["ge_20pct"], pumps["ge_30pct"], pumps["ge_40pct"]), (3, 2, 1))
            self.assertEqual(s1["series_integrity"]["bybit_kline_5m"]["symbols"]["ALPHAUSDT"]["missing_bars"], 1)
            self.assertEqual(s1["series_integrity"]["bybit_funding"]["symbols"]["ALPHAUSDT"]["large_gap_gt_8h_count"], 1)


class TestHygieneAndAstSecurityAudit(unittest.TestCase):
    """Group 7: Repository hygiene and AST verification for zero hardcoded tickers or float() calls."""

    @staticmethod
    def _extract_func(path: Path, func_name: str) -> tuple[ast.FunctionDef, str]:
        src = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src, filename=str(path))):
            if isinstance(node, ast.FunctionDef) and node.name == func_name:
                return node, (ast.get_source_segment(src, node) or "")
        raise AssertionError(f"Function {func_name} not found in {path}")

    def test_repo_hygiene_clean(self) -> None:
        hyg = v6uv_common.audit_repo_hygiene(REPO_ROOT, max_py_lines=350)
        self.assertTrue(hyg["ok"], f"Repository hygiene failure: {hyg}")
        for key in ("bom_files", "crlf_files", "non_utf8_files", "pycache_dirs", "pyc_files"):
            self.assertEqual(hyg[key], [])
        self.assertEqual(hyg["oversized_py_files"], {})

    def test_ast_no_hardcoded_tickers_and_no_float_calls(self) -> None:
        fn_node, seg = self._extract_func(RESEARCH_DIR / "bybit_v5_collector.py", "select_dynamic_universe")
        ticker_pat = re.compile(r"^[A-Z0-9]+(?:USDT|USDC)$")
        for node in ast.walk(fn_node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                val = node.value.upper()
                self.assertNotIn(val, BANNED_TICKERS)
                if val not in ("USDT", "USDC"):
                    self.assertIsNone(ticker_pat.match(val), f"Ticker literal in select_dynamic_universe: {val}")
        for sym in BANNED_TICKERS:
            self.assertNotIn(sym, seg)
        targets = [
            (RESEARCH_DIR / "v6uv_common.py", "parse_e8"),
            (RESEARCH_DIR / "l5_orderbook_census.py", "simulate_walk_book"),
            (RESEARCH_DIR / "l5_orderbook_census.py", "analyze_orderbook_snapshot"),
            (RESEARCH_DIR / "bybit_v5_collector.py", "select_dynamic_universe"),
            (RESEARCH_DIR / "v6uv_progress.py", None),
        ]
        for fpath, fname in targets:
            if fname is None:
                fseg = fpath.read_text(encoding="utf-8")
                fnode: ast.AST = ast.parse(fseg, filename=str(fpath))
            else:
                fnode, fseg = self._extract_func(fpath, fname)
            label = f"{fpath.name}:{fname or '<module>'}"
            self.assertNotRegex(fseg, r"\bfloat\s*\(", f"float() call found in {label}")
            for node in ast.walk(fnode):
                if isinstance(node, ast.Call):
                    callee = node.func
                    is_float = (isinstance(callee, ast.Name) and callee.id == "float") or (isinstance(callee, ast.Attribute) and callee.attr == "float")
                    self.assertFalse(is_float, f"AST float() call found in {label}")

    def test_progress_bar_deterministic_stderr_and_silent(self) -> None:
        buf, ticks = io.StringIO(), iter([0, 0, 10_000_000_000, 20_000_000_000])
        with patch.object(v6uv_progress.time, "monotonic_ns", side_effect=lambda: next(ticks)):
            pb = v6uv_progress.ProgressBar("bybit_v5", 4, enabled=True, width=8, stream=buf, min_refresh_ms=0)
            pb.set_detail("SOLUSDT kline_5m")
            pb.advance(2, "ETHUSDT kline_5m")
            pb.finish("DONE")
        frames = buf.getvalue().split("\r")
        self.assertEqual((len(frames), frames[0], frames[-1].endswith("\n")), (4, "", True))
        self.assertIn("0% (0/4) ELAPSED 00:00:00 ETA --:--:-- | SOLUSDT kline_5m", frames[1])
        self.assertIn("50% (2/4) ELAPSED 00:00:10 ETA 00:00:10 | ETHUSDT kline_5m", frames[2])
        self.assertIn("100% (4/4) ELAPSED 00:00:20 ETA 00:00:00 | DONE", frames[3])
        silent = io.StringIO()
        pb_off = v6uv_progress.ProgressBar("silent", 2, enabled=False, stream=silent)
        pb_off.set_detail("BTCUSDT"); pb_off.advance(1, "BTCUSDT"); pb_off.finish("DONE")
        self.assertEqual(silent.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
