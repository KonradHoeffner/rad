from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.clusters import (
    FEATURE_PRESETS,
    PURPOSE_FEATURES,
    _summarize_variability,
    _time_weighted_speed_stats,
    extract_ride_features,
)
from rad.geo import TrackPoint, write_gpx
from rad.model import save_activity
from support import make_repo


class ClusterFeatureTests(unittest.TestCase):
    def test_extract_ride_features_and_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            year_dir = repo / "activities" / "2026"
            aid = "2026-05-01T0800-strava-1"
            t0 = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
            write_gpx(
                year_dir / "tracks" / f"{aid}.gpx",
                [
                    TrackPoint(51.34, 12.37, time=t0),
                    TrackPoint(51.345, 12.37, time=t0 + timedelta(minutes=5)),
                    TrackPoint(51.35, 12.37, time=t0 + timedelta(minutes=10)),
                ],
            )
            save_activity(
                year_dir / f"{aid}.yaml",
                {
                    "schema": 1,
                    "id": aid,
                    "source": "strava",
                    "source_id": "1",
                    "name": "Ride",
                    "activity_type": "Ride",
                    "start": "2026-05-01T08:00:00+02:00",
                    "end": "2026-05-01T08:10:00+02:00",
                    "bike": "city",
                    "bike_source": "manual",
                    "route": {"file": f"tracks/{aid}.gpx", "quality": "recorded", "confidence": "high"},
                    "metrics": {
                        "distance_km": 1.112,
                        "moving_time_s": 600,
                        "elapsed_time_s": 600,
                        "elevation_gain_m": None,
                        "avg_speed_kmh": 6.672,
                        "speed_quality": "measured",
                    },
                },
            )
            rows = extract_ride_features(repo, year=2026)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["bike"], "city")
            self.assertEqual(row["date"], "2026-05-01")
            self.assertAlmostEqual(row["start_hour"], 8.0)
            self.assertAlmostEqual(row["distance_km"], 1.112)
            self.assertAlmostEqual(row["avg_speed_kmh"], 6.672)
            self.assertGreater(row["max_speed_kmh"], 6.0)
            self.assertLess(row["max_speed_kmh"], 7.5)
            self.assertLess(row["speed_cv"], 0.01)
            self.assertAlmostEqual(row["speed_mean_kmh"], 6.67, places=1)
            self.assertIn("purpose", FEATURE_PRESETS)
            self.assertIn("speed_cv", PURPOSE_FEATURES)
            self.assertEqual(row["weekday"], 4)
            self.assertEqual(row["weekend"], 0.0)
            self.assertEqual(extract_ride_features(repo, year=2026, date_from="2026-05-02"), [])
            self.assertEqual(extract_ride_features(repo, year=2026, bikes=["road"]), [])
            near_rows = extract_ride_features(
                repo, year=2026, near=(51.345, 12.37, 1000), min_near_km=0.8
            )
            self.assertEqual(len(near_rows), 1)
            self.assertAlmostEqual(near_rows[0]["near_km"], 1.112, places=2)
            self.assertAlmostEqual(near_rows[0]["near_speed_kmh"], 6.672, places=1)
            self.assertEqual(
                extract_ride_features(
                    repo, year=2026, near=(51.345, 12.37, 1000), min_near_km=1.5
                ),
                [],
            )


class SpeedVariabilityTests(unittest.TestCase):
    def test_time_weighted_speed_variability(self):
        t0 = datetime(2026, 5, 1, 8, 0, tzinfo=timezone.utc)
        points = [
            TrackPoint(51.0, 12.0, time=t0),
            TrackPoint(51.00749, 12.0, time=t0 + timedelta(minutes=5)),
            TrackPoint(51.02997, 12.0, time=t0 + timedelta(minutes=10)),
        ]
        stats = _time_weighted_speed_stats(points)
        self.assertAlmostEqual(stats["speed_mean_kmh"], 20.0, places=1)
        self.assertAlmostEqual(stats["speed_std_kmh"], 10.0, places=1)
        self.assertAlmostEqual(stats["speed_cv"], 0.5, places=2)
        self.assertAlmostEqual(stats["slow_time_fraction"], 0.5, places=2)

    def test_variability_summary_distinguishes_between_and_within(self):
        base = {
            "distance_km": 5.0, "moving_min": 20.0, "speed_std_kmh": 4.0,
            "speed_cv": 0.4, "speed_cv_moving": 0.3, "slow_time_fraction": 0.2,
            "date": "2026-05-01",
        }
        rows = [
            {**base, "bike": "city", "avg_speed_kmh": 10.0},
            {**base, "bike": "city", "avg_speed_kmh": 20.0},
            {**base, "bike": "road", "avg_speed_kmh": 20.0},
            {**base, "bike": "road", "avg_speed_kmh": 20.0},
        ]
        summary = {item["group"]: item for item in _summarize_variability(rows, "bike")}
        self.assertAlmostEqual(summary["city"]["avg_speed_cv_between"], 0.3333, places=3)
        self.assertEqual(summary["road"]["avg_speed_cv_between"], 0.0)
        self.assertAlmostEqual(summary["city"]["within_speed_cv_median"], 0.4)


if __name__ == "__main__":
    unittest.main()
