"""Tests for coros_health.relationships — Sleep & Training Relationship (§三).

Guards: lag 0/1/2/3 family, activity-day joins, long-activity Δ pairing,
sleep-regularity derived column, family-wide BH-FDR, sample gates, and the
reconciliation red line — the original five comparisons at lag=1 must stay
byte-identical to db.correlations() (one engine, one pairing).
"""

import datetime
import os
import tempfile
import unittest

from coros_health import db, relationships as R


def _dates(start, n):
    first = datetime.date.fromisoformat(start)
    return [(first + datetime.timedelta(days=i)).isoformat() for i in range(n)]


def _make_conn():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    conn = db.connect(path)
    dates = _dates("2025-01-01", 400)
    daily = []
    for i, d in enumerate(dates):
        daily.append(
            {
                "date": d,
                "steps": 6000 + (i * 37) % 4000,
                "exercise_min": 20 + (i * 13) % 90,
                "stress_avg": 25 + (i * 7) % 20,
                "sleep_score": 75 + (i * 3) % 15,
                "sleep_total_min": 420 + (i * 11) % 90,
            }
        )
    db.upsert(conn, "daily_health", daily)
    db.upsert(
        conn,
        "hrv",
        [{"date": d, "hrv_avg": 45 + (i * 17) % 25} for i, d in enumerate(dates)],
    )
    db.upsert(
        conn, "rhr", [{"date": d, "rhr": 50 + (i * 5) % 9} for i, d in enumerate(dates)]
    )
    db.upsert(
        conn,
        "load",
        [{"date": d, "load_short": 200 + (i * 29) % 300} for i, d in enumerate(dates)],
    )
    # sleep windows so bedtimes exist → sleep regularity is computable
    db.upsert(
        conn,
        "sleep",
        [
            {
                "date": d,
                "main_min": 430 + (i * 11) % 90,
                "window_start": f"23:{(i * 7) % 60:02d}",
                "window_end": "07:00",
            }
            for i, d in enumerate(dates)
        ],
    )
    conn.commit()
    return conn, path, dates


class TestSpecFamilies(unittest.TestCase):
    def test_daily_lag_family_covers_0_through_3(self):
        specs = R.daily_lag_specs()
        self.assertEqual(len(specs), len(db.CORRELATION_SPECS) * 4)
        lags = {lag for _, _, _, lag in specs}
        self.assertEqual(lags, {0, 1, 2, 3})
        self.assertIn("（同日）", specs[0][0])

    def test_long_activity_thresholds_are_explicit(self):
        self.assertEqual(R.LONG_DISTANCE_KM, 20.0)
        self.assertEqual(R.LONG_DURATION_MIN, 120.0)


class TestActivityDayTotals(unittest.TestCase):
    def test_same_day_activities_merge_and_sport_keys_map(self):
        conn, path, dates = _make_conn()
        db.upsert(
            conn,
            "activities",
            [
                {"label_id": "a1", "sport": "Cycling", "date": dates[0], "distance_km": 30.0, "duration_min": 60.0},
                {"label_id": "a2", "sport": "Cycling", "date": dates[0], "distance_km": 5.0, "duration_min": 15.0},
                {"label_id": "a3", "sport": "Outdoor Run", "date": dates[1], "distance_km": 10.0, "duration_min": 55.0},
                {"label_id": "a4", "sport": "Unknown Sport", "date": dates[2], "distance_km": 99.0, "duration_min": 999.0},
            ],
        )
        conn.commit()
        totals = R.activity_day_totals(conn)
        self.assertEqual(totals[dates[0]]["cyc_km"], 35.0)
        self.assertEqual(totals[dates[0]]["long_km"], 30.0)  # only the long ride counts
        self.assertEqual(totals[dates[1]]["run_min"], 55.0)
        self.assertEqual(totals[dates[1]].get("long_km", 0.0), 0.0)
        self.assertNotIn(dates[2], totals)  # unknown sport ignored
        conn.close()
        os.unlink(path)


class TestDeltaPairing(unittest.TestCase):
    def test_delta_pairs_use_y_on_D_plus_lag_minus_y_on_D(self):
        # 所有日子都参与（含 0 里程的休息日）：长距离日与休息日同轴对比。
        rows = [
            {"date": "2025-01-01", "long_km": 25.0, "hrv_avg": 40.0},
            {"date": "2025-01-02", "long_km": 0.0, "hrv_avg": 46.0},
            {"date": "2025-01-03", "long_km": 30.0, "hrv_avg": 44.0},
            {"date": "2025-01-04", "long_km": 0.0, "hrv_avg": 48.0},
        ]
        xs, ys = R._pair_delta(rows, "long_km", "hrv_avg", 1)
        self.assertEqual(xs, [25.0, 0.0, 30.0])
        self.assertEqual(ys, [6.0, -2.0, 4.0])  # 46−40, 44−46, 48−44

    def test_delta_skips_pairs_with_missing_side(self):
        rows = [
            {"date": "2025-01-01", "long_km": 25.0, "hrv_avg": 40.0},
            {"date": "2025-01-02", "long_km": 0.0, "hrv_avg": None},
        ]
        xs, ys = R._pair_delta(rows, "long_km", "hrv_avg", 1)
        self.assertEqual(xs, [])
        self.assertEqual(ys, [])


class TestBuildOnFixture(unittest.TestCase):
    def setUp(self):
        self.conn, self.path, self.dates = _make_conn()

    def tearDown(self):
        self.conn.close()
        os.unlink(self.path)

    def test_full_family_counts_and_fields(self):
        results = R.build(self.conn)
        expected = len(R.daily_lag_specs()) + len(R.EXERCISE_SPECS) + len(R.RELATIONSHIP_SPECS)
        self.assertEqual(len(results), expected)
        for r in results:
            for field in ("label", "r", "n", "ci_low", "ci_high", "lag", "spearman_rho", "p_value", "q_value_bh", "samples_ok", "min_samples"):
                self.assertIn(field, r, r["label"])

    def test_bh_family_sees_every_comparison(self):
        results = R.build(self.conn)
        # enrich() stamps the family size implicitly via q values across all
        # non-null p's; every result must carry a q (or both p and q None).
        for r in results:
            self.assertTrue(
                (r["p_value"] is None) == (r["q_value_bh"] is None),
                f"p/q mismatch for {r['label']}",
            )
            if r["p_value"] is not None:
                self.assertGreaterEqual(r["q_value_bh"], r["p_value"] - 1e-9)

    def test_sample_gate_matches_min_samples(self):
        for r in R.build(self.conn):
            self.assertEqual(r["samples_ok"], (r["n"] or 0) >= r["min_samples"])

    def test_original_five_lag1_results_match_db_correlations(self):
        """对账红线：lag=1 的原 5 组与既有引擎输出逐字段相等。"""
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM daily ORDER BY date")]
        rows = [db.decorate_row(r) for r in rows]
        R.enrich_rows(rows, self.conn)
        legacy = db.correlations(rows)
        extended = R.build(self.conn)
        legacy_by_label = {item["label"]: item for item in legacy}
        for item in extended:
            if item["lag"] != 1:
                continue
            base = item["label"].split("（")[0]
            match = next(
                (old for old_label, old in legacy_by_label.items() if old_label.startswith(base)),
                None,
            )
            if match is None:
                continue  # new comparison, not one of the original five
            for field in ("r", "n", "ci_low", "ci_high", "spearman_rho", "p_value"):
                self.assertEqual(item[field], match[field], f"{item['label']} {field}")

    def test_sleep_regularity_column_is_computed(self):
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM daily ORDER BY date")]
        rows = [db.decorate_row(r) for r in rows]
        R.enrich_rows(rows, self.conn)
        regs = [r["sleep_regularity"] for r in rows]
        self.assertTrue(any(v is not None for v in regs))
        self.assertTrue(all(v is None or 0.0 <= v <= 1.0 for v in regs))

    def test_payload_carries_relationships(self):
        payload = db.dashboard_payload(self.conn)
        self.assertIn("relationships", payload)
        self.assertGreaterEqual(len(payload["relationships"]), 20)


if __name__ == "__main__":
    unittest.main()
