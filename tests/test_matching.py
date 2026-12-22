from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.geo import TrackPoint, write_gpx
from rad.matching import movement_windows, overlap_seconds, routes_match, windows_overlap
from rad.model import load_activity, save_activity
from rad.reconcile import fill_from_timeline
from rad.util import iso
from support import make_repo

UTC = timezone.utc


def at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 9, 2, hour, minute, second, tzinfo=UTC)


def write_recorded(root: Path, aid: str, source: str, points: list[TrackPoint], **overrides) -> Path:
    path = root / "activities" / "2026" / f"{aid}.yaml"
    gpx = write_gpx(path.parent / "tracks" / f"{aid}.gpx", points)
    times = [p.time for p in points if p.time]
    start = overrides.get("start") or iso(min(times))
    end = overrides.get("end") or iso(max(times))
    distance = overrides.get("distance_km", 0.2)
    moving = overrides.get("moving_time_s", 120)
    activity = {
        "schema": 1,
        "id": aid,
        "source": source,
        "source_id": aid.rsplit("-", 1)[-1],
        "name": "Test",
        "activity_type": "Ride",
        "start": start,
        "end": end,
        "bike": "unknown",
        "bike_source": "unknown",
        "route": {
            "file": f"tracks/{gpx.name}",
            "quality": "recorded",
            "confidence": "high",
        },
        "metrics": {
            "distance_km": distance,
            "moving_time_s": moving,
            "elapsed_time_s": int((max(times) - min(times)).total_seconds()),
            "elevation_gain_m": 0.0,
            "avg_speed_kmh": round(distance / (moving / 3600.0), 2),
            "speed_quality": "measured",
        },
    }
    save_activity(path, activity)
    return path


class MatchingTests(unittest.TestCase):
    def test_movement_windows_exclude_long_stationary_gap(self):
        points = [
            TrackPoint(51.340, 12.370, None, at(8, 0)),
            TrackPoint(51.341, 12.370, None, at(8, 2)),
            TrackPoint(51.341, 12.370, None, at(8, 4)),
            TrackPoint(51.350, 12.370, None, at(8, 20)),
            TrackPoint(51.351, 12.370, None, at(8, 22)),
        ]
        windows = movement_windows(points)
        self.assertEqual(len(windows), 2)
        self.assertEqual(windows[0][0], at(8, 0))
        self.assertEqual(windows[0][1], at(8, 2))
        self.assertEqual(windows[1][0], at(8, 20))
        self.assertEqual(windows[1][1], at(8, 22))
        self.assertEqual(overlap_seconds(at(8, 3), at(8, 19), windows), 0)
        self.assertEqual(overlap_seconds(at(8, 0), at(8, 1, 30), windows), 90)
        self.assertGreater(windows_overlap(windows, [(at(8, 1), at(8, 21))]), 60)
        fallback = movement_windows(
            [TrackPoint(51.34, 12.37), TrackPoint(51.35, 12.38)],
            at(8, 0),
            at(9, 0),
        )
        self.assertEqual(fallback, [(at(8, 0), at(9, 0))])

    def test_routes_match_checks_spatial_proximity(self):
        times = [at(8, 0) + timedelta(seconds=i * 30) for i in range(5)]
        a = [TrackPoint(51.34 + i * 0.001, 12.37, None, t) for i, t in enumerate(times)]
        b = [TrackPoint(p.lat + 0.00005, p.lon, None, p.time) for p in a]
        far = [TrackPoint(p.lat + 0.01, p.lon, None, p.time) for p in a]
        wa = movement_windows(a)
        wb = movement_windows(b)
        wf = movement_windows(far)
        self.assertTrue(routes_match(a, b, wa, wb))
        self.assertFalse(routes_match(a, far, wa, wf))

    def test_fill_uses_active_windows_and_prunes_duplicate_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            points = [
                TrackPoint(51.340, 12.370, 120.0, at(8, 0)),
                TrackPoint(51.341, 12.370, 121.0, at(8, 2)),
                TrackPoint(51.341, 12.370, 121.0, at(8, 30)),
            ]
            strava_path = write_recorded(
                root, "2026-09-02T1000-strava-1", "strava", points,
                start="2026-09-02T10:00:00+02:00", end="2026-09-02T10:30:00+02:00",
            )
            interval_path = write_recorded(
                root, "2026-09-02T1000-intervals-i1", "intervals", points[:2],
                start="2026-09-02T10:00:00+02:00", end="2026-09-02T10:02:00+02:00",
            )
            timeline_points = [
                {"lat": 51.350, "lon": 12.380, "time": iso(at(8, 10))},
                {"lat": 51.351, "lon": 12.381, "time": iso(at(8, 20))},
            ]
            candidates = Path(tmp) / "candidates.json"
            candidates.write_text(json.dumps({
                "schema": 1,
                "year": 2026,
                "candidates": [{
                    "id": "2026-09-02T1010-timeline-abc",
                    "source_id": "abc",
                    "start": "2026-09-02T10:10:00+02:00",
                    "end": "2026-09-02T10:20:00+02:00",
                    "elapsed_time_s": 600,
                    "moving_time_estimate_s": 600,
                    "reported_distance_km": 1.0,
                    "geometry_distance_km": 1.0,
                    "segments": [{
                        "start": "2026-09-02T10:10:00+02:00",
                        "end": "2026-09-02T10:20:00+02:00",
                        "probability": 1.0,
                    }],
                    "points": timeline_points,
                }],
            }), encoding="utf-8")
            result = fill_from_timeline(
                root, year=2026, candidates_path=candidates, prune_covered=True
            )
            self.assertEqual(result["written"], 1)
            self.assertEqual(result["covered_by_strava"], 0)
            self.assertEqual(result["recorded_superseded"], 1)
            self.assertEqual(result["recorded_pruned"], 1)
            self.assertEqual(result["intervals_superseded"], 1)
            self.assertEqual(result["recorded_rides"], 1)
            self.assertTrue(strava_path.exists())
            self.assertFalse(interval_path.exists())
            archived = list((root / "work" / "superseded").glob("**/2026-09-02T1000-intervals-i1.yaml"))
            self.assertEqual(len(archived), 1)
            self.assertTrue((root / "activities" / "2026" / "2026-09-02T1010-timeline-abc.yaml").exists())


if __name__ == "__main__":
    unittest.main()
