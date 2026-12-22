from __future__ import annotations

import csv
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.corners import analyze_corners, detect_corners
from rad.geo import TrackPoint, write_gpx
from rad.model import save_activity
from support import make_repo


def _l_track(slow_corner: bool = False) -> list[TrackPoint]:
    lat, lon = 51.0, 12.0
    lon_scale = 111_320.0 * math.cos(math.radians(lat))
    points = []
    t = datetime(2026, 5, 1, 8, 0, tzinfo=timezone.utc)
    elapsed = 0.0
    for d in range(0, 61, 10):
        if slow_corner and d >= 30:
            elapsed += 10 / (2.0 if d < 60 else 5.0)
        else:
            elapsed += 10 / 5.0
        points.append(TrackPoint(lat, lon + d / lon_scale, time=t + timedelta(seconds=elapsed)))
    for d in range(10, 61, 10):
        elapsed += 10 / (2.0 if slow_corner and d <= 30 else 5.0)
        points.append(TrackPoint(lat + d / 111_195.0, lon + 60 / lon_scale, time=t + timedelta(seconds=elapsed)))
    return points


class CornerTests(unittest.TestCase):
    def test_detects_right_angle_corner_and_speed(self):
        corners = detect_corners(_l_track(), step_m=5, window_m=15, angle_threshold_deg=25)
        self.assertEqual(len(corners), 1)
        corner = corners[0]
        self.assertAlmostEqual(corner["distance_m"], 60.0, places=1)
        self.assertAlmostEqual(corner["angle_deg"], 90.0, places=0)
        self.assertAlmostEqual(corner["corner_speed_kmh"], 18.0, places=1)
        self.assertAlmostEqual(corner["approach_speed_kmh"], 18.0, places=1)

    def test_slower_corner_reduces_corner_speed(self):
        fast = detect_corners(_l_track(), step_m=5, window_m=15)[0]
        slow = detect_corners(_l_track(slow_corner=True), step_m=5, window_m=15)[0]
        self.assertLess(slow["corner_speed_kmh"], fast["corner_speed_kmh"])

    def test_analyze_corners_writes_csv_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            year_dir = repo / "activities" / "2026"
            aid = "2026-05-01T0800-strava-1"
            write_gpx(year_dir / "tracks" / f"{aid}.gpx", _l_track())
            save_activity(
                year_dir / f"{aid}.yaml",
                {
                    "schema": 1, "id": aid, "source": "strava", "source_id": "1",
                    "name": "Ride", "activity_type": "Ride",
                    "start": "2026-05-01T08:00:00+02:00", "end": "2026-05-01T08:05:00+02:00",
                    "bike": "city", "bike_source": "manual",
                    "route": {"file": f"tracks/{aid}.gpx", "quality": "recorded", "confidence": "high"},
                    "metrics": {
                        "distance_km": 0.12, "moving_time_s": 240, "elapsed_time_s": 240,
                        "elevation_gain_m": None, "avg_speed_kmh": 1.8,
                        "speed_quality": "measured",
                    },
                },
            )
            out = repo / "reports" / "corners" / "2026"
            result = analyze_corners(repo, year=2026, out_dir=out)
            self.assertEqual(result["corners"], 1)
            group = result["summary"][0]
            self.assertEqual(group["bike"], "city")
            self.assertEqual(group["corners"], 1)
            self.assertIsNotNone(group["median_corner_to_avg"])
            with open(out / "corners.csv", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], aid)
            self.assertIn("Data-quality warning", (out / "summary.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
