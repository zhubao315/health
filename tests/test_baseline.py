"""Tests for coros_health.baseline — Personal Baseline Intelligence (§二).

Guards the semantic red lines: windows respect the single daily axis,
missing stays missing (never interpolated, never cast to 0), min_obs gates
the statistics but n/missing_pct are always reported, and the trend is a
neutral half-window delta — no good/bad judgement anywhere.
"""

import datetime
import os
import tempfile
import unittest

from coros_health import baseline as B
from coros_health import db


def _rows(dates, values):
    """Minimal daily-axis rows for pure-function tests."""
    return [{"date": d, "hrv_avg": v} for d, v in zip(dates, values)]


def _dates(end, n):
    last = datetime.date.fromisoformat(end)
    return [(last - datetime.timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


class TestWindowSlice(unittest.TestCase):
    def test_trailing_window_ends_at_newest_row(self):
        dates = _dates("2026-03-10", 40)
        rows = _rows(dates, [1.0] * 40)
        sl = B.window_slice(rows, 7)
        self.assertEqual(len(sl), 7)
        self.assertEqual(sl[0]["date"], "2026-03-04")
        self.assertEqual(sl[-1]["date"], "2026-03-10")

    def test_all_window_is_whole_history(self):
        dates = _dates("2026-03-10", 40)
        rows = _rows(dates, [1.0] * 40)
        self.assertEqual(len(B.window_slice(rows, None)), 40)


class TestMetricWindowBlock(unittest.TestCase):
    def test_constant_series_exact_statistics(self):
        dates = _dates("2026-03-10", 30)
        rows = _rows(dates, [50.0] * 30)
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 28, 20)
        self.assertEqual(blk["status"], "ok")
        self.assertEqual(blk["n"], 28)
        self.assertEqual(blk["missing_pct"], 0.0)
        self.assertEqual(blk["mean"], 50.0)
        self.assertEqual(blk["median"], 50.0)
        self.assertEqual(blk["p05"], 50.0)
        self.assertEqual(blk["p95"], 50.0)
        self.assertEqual(blk["min"], 50.0)
        self.assertEqual(blk["max"], 50.0)
        self.assertEqual(blk["current"], 50.0)
        self.assertEqual(blk["current_date"], "2026-03-10")
        self.assertEqual(blk["delta_vs_baseline"], 0.0)

    def test_insufficient_samples_report_n_but_null_statistics(self):
        dates = _dates("2026-03-10", 30)
        # newest 7 days hold 3 valid values → below min_obs 5
        values = [None] * 23 + [40.0, 40.0, None, 40.0, None, None, None]
        rows = _rows(dates, values)
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 7, 5)
        self.assertEqual(blk["status"], "insufficient")
        self.assertEqual(blk["n"], 3)
        self.assertEqual(blk["missing_pct"], round(4 / 7, 4))
        self.assertIsNone(blk["mean"])
        self.assertIsNone(blk["trend"])

    def test_missing_never_interpolated_and_counted(self):
        # 7-day window: [None, None, 40, 40, 40, 40, 40] → n=5, miss=2/7
        dates = _dates("2026-03-10", 7)
        values = [None, None, 40.0, 40.0, 40.0, 40.0, 40.0]
        rows = _rows(dates, values)
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 7, 5)
        self.assertEqual(blk["n"], 5)
        self.assertAlmostEqual(blk["missing_pct"], round(2 / 7, 4))
        self.assertEqual(blk["mean"], 40.0)  # mean of valid values only

    def test_trend_is_neutral_half_window_delta(self):
        dates = _dates("2026-03-10", 14)
        rows = _rows(dates, [10.0] * 7 + [20.0] * 7)
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 28, 5)
        self.assertEqual(blk["trend"]["direction"], "up")
        self.assertEqual(blk["trend"]["half_delta"], 10.0)
        # flat series → flat trend
        rows2 = _rows(dates, [10.0] * 14)
        blk2 = B.metric_window_block(rows2, "hrv_avg", "HRV", "ms", True, 28, 5)
        self.assertEqual(blk2["trend"]["direction"], "flat")

    def test_delta_vs_baseline_uses_full_axis_28d_baseline(self):
        # Constant 50 for 40 days, last value jumps to 80 inside the 7d window.
        dates = _dates("2026-03-10", 40)
        values = [50.0] * 39 + [80.0]
        rows = _rows(dates, values)
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 7, 5)
        # 28d trailing baseline at the current date covers days 13..40 →
        # 27×50 + 80 → 51.07…
        self.assertAlmostEqual(blk["baseline_28d"], round((27 * 50 + 80) / 28, 2))
        self.assertAlmostEqual(blk["delta_vs_baseline"], round(80 - (27 * 50 + 80) / 28, 2))

    def test_p05_p95_bracket_extremes_on_noisy_window(self):
        dates = _dates("2026-03-10", 40)
        values = list(range(40))
        rows = _rows(dates, [float(v) for v in values])
        blk = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 28, 20)
        self.assertLess(blk["p05"], blk["min"] + 2)
        self.assertGreater(blk["p95"], blk["max"] - 2)
        self.assertLessEqual(blk["p05"], blk["median"])
        self.assertGreaterEqual(blk["p95"], blk["median"])

    def test_wake_day_flag_is_carried_verbatim(self):
        dates = _dates("2026-03-10", 30)
        rows = _rows(dates, [50.0] * 30)
        wake = B.metric_window_block(rows, "hrv_avg", "HRV", "ms", True, 28, 20)
        cal = B.metric_window_block(rows, "hrv_avg", "RHR", "bpm", False, 28, 20)
        self.assertTrue(wake["wake_day_indexed"])
        self.assertFalse(cal["wake_day_indexed"])


class TestBuildFromFixtureDb(unittest.TestCase):
    """build() must work on a real fixture DB and expose every window."""

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.unlink(self.path)
        self.conn = db.connect(self.path)
        rows = []
        for i, d in enumerate(_dates("2026-03-10", 400)):
            rows.append(
                {
                    "date": d,
                    "steps": 8000 + i,
                    "exercise_min": 30,
                    "stress_avg": 30 + (i % 5),
                    "sleep_score": 80,
                    "sleep_total_min": 450,
                }
            )
        db.upsert(self.conn, "daily_health", rows)
        db.upsert(self.conn, "hrv", [{"date": r["date"], "hrv_avg": 55} for r in rows])
        db.upsert(self.conn, "rhr", [{"date": r["date"], "rhr": 52} for r in rows])
        db.upsert(self.conn, "load", [{"date": r["date"], "load_short": 300} for r in rows])
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        os.unlink(self.path)

    def test_every_metric_exposes_five_windows(self):
        out = B.build(self.conn)
        self.assertEqual(len(out), len(B.BASELINE_METRICS))
        for key, entry in out.items():
            self.assertEqual(
                set(entry["windows"]), {"7d", "28d", "90d", "365d", "all"}, key
            )
            for window, blk in entry["windows"].items():
                self.assertIn(blk["status"], {"ok", "insufficient", "no-data"})

    def test_long_history_metrics_ok_at_all_windows(self):
        out = B.build(self.conn)
        for window in ("7d", "28d", "90d", "365d", "all"):
            blk = out["steps"]["windows"][window]
            self.assertEqual(blk["status"], "ok", window)
            self.assertGreater(blk["n"], 0)

    def test_payload_includes_baseline_block(self):
        from coros_health import analytics

        payload = analytics.build(self.conn, write_metrics=False)
        self.assertIn("baseline", payload)
        self.assertIn("sleep_total_min", payload["baseline"])


if __name__ == "__main__":
    unittest.main()
