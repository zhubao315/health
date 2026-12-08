"""Tests for coros_health.quality integrity checks (§六).

All four new checks are read-only reporters: they flag pseudo-records and
never interpolate, move or rewrite values. Each test plants a synthetic
violation and asserts it is surfaced (and only it is).
"""

import unittest

from coros_health import quality as Q


def _row(date, **kwargs):
    row = {"date": date}
    for key in ("hrv_avg", "rhr", "sleep_total_min", "steps", "window_start", "stress_avg"):
        row[key] = kwargs.get(key)
    return row


class TestSensorOutliers(unittest.TestCase):
    def test_physiologically_impossible_values_are_flagged(self):
        rows = [
            _row("2025-01-01", rhr=55),
            _row("2025-01-02", rhr=210),  # impossible
            _row("2025-01-03", hrv_avg=400),  # impossible
            _row("2025-01-04", steps=-5),  # negative steps
        ]
        out = Q.sensor_outliers(rows)
        self.assertEqual(out["rhr"]["count"], 1)
        self.assertEqual(out["rhr"]["recent"][0]["value"], 210)
        self.assertEqual(out["hrv_avg"]["count"], 1)
        self.assertEqual(out["steps"]["count"], 1)

    def test_in_range_values_produce_no_report(self):
        rows = [_row(f"2025-01-{d:02d}", rhr=50 + d % 5, hrv_avg=40 + d, steps=3000 + d) for d in range(1, 10)]
        self.assertEqual(Q.sensor_outliers(rows), {})


class TestNotWornDays(unittest.TestCase):
    def test_night_triplet_missing_flags_suspected_not_worn(self):
        rows = [
            _row("2025-01-01", hrv_avg=40, rhr=55, sleep_total_min=420, steps=8000),
            _row("2025-01-02", steps=0),  # row exists, night trio all missing
            _row("2025-01-03", hrv_avg=None, rhr=55, sleep_total_min=None),  # rhr present → not worn-out flag
        ]
        out = Q.not_worn_days(rows)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["recent"], ["2025-01-02"])

    def test_partial_missing_is_not_reported(self):
        rows = [_row("2025-01-01", hrv_avg=40, rhr=None, sleep_total_min=420)]
        self.assertEqual(Q.not_worn_days(rows)["count"], 0)


class TestDaytimeSleepStarts(unittest.TestCase):
    def test_daytime_window_start_is_flagged_as_date_shift(self):
        rows = [
            _row("2025-01-01", window_start="23:10"),  # normal evening start
            _row("2025-01-02", window_start="14:30"),  # suspicious daytime start
            _row("2025-01-03", window_start="07:05"),  # morning start is fine
        ]
        out = Q.daytime_sleep_starts(rows)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["recent"][0]["date"], "2025-01-02")

    def test_missing_windows_are_skipped(self):
        rows = [_row("2025-01-01", window_start=None), _row("2025-01-02", window_start="")]
        self.assertEqual(Q.daytime_sleep_starts(rows)["count"], 0)


class TestJumpChanges(unittest.TestCase):
    def _stable_rows(self, n=40, base=45.0):
        return [
            _row(f"2025-02-{d:02d}" if d <= 28 else f"2025-03-{d - 28:02d}", hrv_avg=base + (d % 3) - 1)
            for d in range(1, n + 1)
        ]

    def test_stable_series_has_no_jumps(self):
        rows = self._stable_rows()
        out = Q.jump_changes(rows, metrics=("hrv_avg",))
        self.assertNotIn("hrv_avg", out)

    def test_spike_beyond_floor_is_flagged(self):
        rows = self._stable_rows()
        rows[20]["hrv_avg"] = 200.0  # +155 ms jump, floor is 15
        out = Q.jump_changes(rows, metrics=("hrv_avg",))
        self.assertIn("hrv_avg", out)
        dates = [h["date"] for h in out["hrv_avg"]["recent"]]
        self.assertTrue(any(dates))

    def test_sparse_series_is_skipped_not_guessed(self):
        rows = [_row("2025-01-01", hrv_avg=40), _row("2025-01-02", hrv_avg=None), _row("2025-01-03", hrv_avg=90)]
        self.assertNotIn("hrv_avg", Q.jump_changes(rows, metrics=("hrv_avg",)))


class TestAuditIntegrityBlock(unittest.TestCase):
    def test_audit_payload_carries_integrity_without_touching_data(self):
        """audit() must expose the block and remain read-only."""
        import tempfile

        from coros_health import db

        fd, path = tempfile.mkstemp(suffix=".db")
        import os

        os.close(fd)
        os.unlink(path)
        conn = db.connect(path)
        db.upsert(conn, "daily_health", [{"date": "2025-01-01", "steps": 8000, "exercise_min": 30, "stress_avg": 25}])
        db.upsert(conn, "rhr", [{"date": "2025-01-01", "rhr": 55}])
        conn.commit()
        before = conn.total_changes
        payload = Q.audit(conn, today=__import__("datetime").date(2025, 1, 2))
        self.assertIn("integrity", payload)
        self.assertEqual(set(payload["integrity"]), {"not_worn", "sensor_outliers", "daytime_sleep_starts", "jump_changes"})
        self.assertEqual(conn.total_changes, before)  # no writes
        conn.close()
        os.unlink(path)


if __name__ == "__main__":
    unittest.main()
