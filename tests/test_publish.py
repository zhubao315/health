"""Tests for coros_health.publish — the public whitelist layer (§五).

Guards: private keys never leak into the public payload, the trend layer is
coarser than the raw series by construction, aggregates match the raw daily
rows through the same metrics helpers, and the whole layer is read-only.
"""

import json
import tempfile
import unittest
from pathlib import Path

from coros_health import publish as P


def _daily():
    rows = []
    # 60 days across two months, one metric with a hole in the middle
    for i in range(60):
        month_day = i + 1
        day = f"2025-10-{month_day:02d}" if month_day <= 31 else f"2025-11-{month_day - 31:02d}"
        rows.append(
            {
                "date": day,
                "sleep_total_min": 450 if i != 10 else None,
                "sleep_score": 80,
                "hrv_avg": 40 + (i % 7),
                "rhr": 52,
                "stress_avg": 30,
                "steps": 8000 + i * 10,
                "exercise_min": 30,
                "load_short": 300,
            }
        )
    return rows


def _full_payload():
    return {
        "generated_at": "2025-12-01T00:00:00+00:00",
        "daily": _daily(),
        "body": [{"date": "2025-10-01", "weight_kg": 70.0}],
        "snapshot": {"fitness": {"secret": True}},
        "series": {"hrv": {"mean_7d": [1] * 60}},
        "activities_recent": [{"sport": "Cycling", "location": "somewhere"}],
        "latest": {"steps": {"value": 8000, "date": "2025-11-29"}},
        "coverage": {"daily_health": {"rows": 60}},
        "correlations": [{"label": "x", "r": 0.1}],
        "relationships": [{"label": "y"}],
        "baseline": {"hrv_avg": {}},
        "insights": {"weekly": []},
        "training": [{"week": "2025-W40"}],
    }


class TestRemovedKeys(unittest.TestCase):
    def test_private_categories_cover_raw_and_detail(self):
        removed = P.removed_keys(P.load_whitelist())
        for key in ("daily", "body", "snapshot", "series", "activities_recent"):
            self.assertIn(key, removed)

    def test_public_categories_stay(self):
        whitelist = P.load_whitelist()
        public_keys = set()
        for category in whitelist["categories"].values():
            if category.get("publish"):
                public_keys.update(category["keys"])
        for key in ("latest", "correlations", "relationships", "baseline", "insights"):
            self.assertIn(key, public_keys)
        self.assertFalse(public_keys & P.removed_keys(whitelist))


class TestBuildPublicPayload(unittest.TestCase):
    def test_no_private_key_survives(self):
        public = P.build_public_payload(_full_payload())
        for key in ("daily", "body", "snapshot", "series", "activities_recent"):
            self.assertNotIn(key, public, f"{key} leaked into the public payload")

    def test_exposure_marker_and_provenance(self):
        public = P.build_public_payload(_full_payload())
        self.assertEqual(public["exposure"], "public")
        self.assertEqual(public["whitelist_version"], 1)

    def test_public_aggregates_pass_through_unchanged(self):
        full = _full_payload()
        public = P.build_public_payload(full)
        self.assertEqual(public["latest"], full["latest"])
        self.assertEqual(public["correlations"], full["correlations"])
        self.assertEqual(public["relationships"], full["relationships"])
        self.assertEqual(public["baseline"], full["baseline"])
        self.assertEqual(public["training"], full["training"])

    def test_weekly_rows_are_coarser_and_complete(self):
        public = P.build_public_payload(_full_payload())
        weeks = public["daily_weekly"]
        self.assertLess(len(weeks), len(_daily()))  # strictly coarser
        self.assertTrue(all(w["week_start"] for w in weeks))
        # every metric present on every week
        for key in P.TREND_METRICS:
            self.assertTrue(all(key in w for w in weeks))

    def test_weekly_mean_matches_manual_for_a_full_week(self):
        public = P.build_public_payload(_full_payload())
        week = public["daily_weekly"][1]  # a full ISO week, no holes
        values = [r["hrv_avg"] for r in _daily() if r["date"] >= week["week_start"]]
        expected = sum(values[:7]) / 7
        self.assertAlmostEqual(week["hrv_avg"], round(expected, 2))

    def test_monthly_missing_pct_reflects_the_hole(self):
        public = P.build_public_payload(_full_payload())
        october = next(m for m in public["daily_monthly"] if m["month"] == "2025-10")
        # day 11 (sleep hole) is inside October
        self.assertEqual(october["sleep_total_min"]["n"], 30)  # 31 days − 1 hole
        self.assertAlmostEqual(october["sleep_total_min"]["missing_pct"], round(1 / 31, 4))
        self.assertEqual(october["days"], 31)

    def test_sparse_series_stays_none_not_zero(self):
        payload = _full_payload()
        payload["daily"] = [
            {"date": f"2025-10-{d:02d}", "hrv_avg": 40 if d in (1, 2) else None}
            for d in range(1, 11)
        ]
        public = P.build_public_payload(payload)
        for week in public["daily_weekly"]:
            if week["hrv_avg"] is not None:
                # only the 1–2 Oct week can have a value (2 < min 3 → None)
                self.fail("sparse series must not produce an aggregate")


class TestWritePublic(unittest.TestCase):
    def test_write_roundtrip_and_source_untouched(self):
        payload = _full_payload()
        snapshot = json.dumps(payload, sort_keys=True)
        fd, path = tempfile.mkstemp(suffix=".json")
        import os

        os.close(fd)
        os.unlink(path)
        try:
            P.write_public(payload, out_path=path)
            written = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertEqual(written["exposure"], "public")
            self.assertNotIn("daily", written)
            # the input payload object is never mutated
            self.assertEqual(json.dumps(payload, sort_keys=True), snapshot)
        finally:
            Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
