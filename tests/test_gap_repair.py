from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from rad.gap_repair import repair_recorded_gap
from rad.geo import TrackPoint, read_gpx, write_gpx
from rad.model import load_activity, save_activity
from rad.util import iso
from support import make_repo

UTC = timezone.utc


def at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 9, 2, hour, minute, second, tzinfo=UTC)


class GapRepairTests(unittest.TestCase):
    def test_repair_dry_run_apply_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_repo(base / "repo")
            ride_id = "2026-09-02T0950-strava-77"
            timeline_id = "2026-09-02T1003-timeline-abc"
            points = [
                TrackPoint(51.335, 12.365, 110.0, at(7, 50)),
                TrackPoint(51.340, 12.370, 120.0, at(8, 0)),
                TrackPoint(51.350, 12.380, 130.0, at(8, 15)),
                TrackPoint(51.355, 12.385, 125.0, at(9, 0)),
            ]
            path = root / "activities" / "2026" / f"{ride_id}.yaml"
            gpx = write_gpx(path.parent / "tracks" / f"{ride_id}.gpx", points)
            save_activity(path, {
                "schema": 1,
                "id": ride_id,
                "source": "strava",
                "source_id": "77",
                "name": "Paused ride",
                "activity_type": "Ride",
                "start": iso(at(7, 50)),
                "end": iso(at(9, 0)),
                "bike": "unknown",
                "bike_source": "unknown",
                "route": {
                    "file": f"tracks/{gpx.name}",
                    "quality": "recorded",
                    "confidence": "high",
                },
                "metrics": {
                    "distance_km": 3.0,
                    "moving_time_s": 900,
                    "elapsed_time_s": 4200,
                    "elevation_gain_m": 20.0,
                    "avg_speed_kmh": 12.0,
                    "speed_quality": "measured",
                },
            })
            timeline_points = [
                TrackPoint(51.341, 12.371, 121.0, at(8, 3)),
                TrackPoint(51.344, 12.360, 125.0, at(8, 6)),
                TrackPoint(51.347, 12.375, 126.0, at(8, 9)),
                TrackPoint(51.349, 12.379, 128.0, at(8, 12)),
            ]
            candidates = base / "candidates.json"
            candidates.write_text(json.dumps({
                "schema": 1,
                "year": 2026,
                "candidates": [{
                    "id": timeline_id,
                    "source_id": "abc",
                    "start": iso(at(8, 3)),
                    "end": iso(at(8, 12)),
                    "points": [p.to_dict() for p in timeline_points],
                }],
            }), encoding="utf-8")

            before = path.read_text(encoding="utf-8")
            dry = repair_recorded_gap(
                root, 2026, ride_id, timeline_id,
                candidates_path=candidates, dry_run=True,
            )
            self.assertTrue(dry["ok"])
            self.assertFalse(dry["already_repaired"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["repair"]["route_points_added"], 4)
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertEqual(len(read_gpx(gpx)), 4)

            applied = repair_recorded_gap(
                root, 2026, ride_id, timeline_id, candidates_path=candidates
            )
            self.assertTrue(applied["ok"])
            self.assertFalse(applied["already_repaired"])
            activity = load_activity(path)
            self.assertEqual(len(read_gpx(gpx)), 8)
            self.assertGreater(activity["metrics"]["distance_km"], 3.0)
            self.assertEqual(activity["metrics"]["moving_time_s"], 1800)
            self.assertEqual(activity["metrics"]["elapsed_time_s"], 4200)
            self.assertEqual(len(activity["route"]["gap_repairs"]), 1)
            self.assertEqual(
                activity["route"]["gap_repairs"][0]["timeline_id"], timeline_id
            )

            again = repair_recorded_gap(
                root, 2026, ride_id, timeline_id, candidates_path=candidates
            )
            self.assertTrue(again["ok"])
            self.assertTrue(again["already_repaired"])
            self.assertEqual(len(read_gpx(gpx)), 8)
            self.assertEqual(len(load_activity(path)["route"]["gap_repairs"]), 1)


if __name__ == "__main__":
    unittest.main()
