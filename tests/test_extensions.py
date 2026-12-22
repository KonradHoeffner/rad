from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.geo import TrackPoint, read_gpx, write_gpx
from rad.model import load_activity, save_activity
from rad.reconcile import fill_from_timeline
from rad.util import parse_dt
from rad.validate import validate
from support import make_repo

LOCAL = timezone(timedelta(hours=2))


def _local(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=LOCAL)


def _recorded_ride(repo: Path, ride_id: str, source_id: str, start: str, end: str, lat_start: float, lat_end: float) -> Path:
    year_dir = repo / "activities" / "2026"
    start_dt = _local(start)
    end_dt = _local(end)
    points = [
        TrackPoint(lat_start, 12.0, time=start_dt.astimezone(timezone.utc)),
        TrackPoint(lat_end, 12.0, time=end_dt.astimezone(timezone.utc)),
    ]
    write_gpx(year_dir / "tracks" / f"{ride_id}.gpx", points)
    distance_km = abs(lat_end - lat_start) * 111.2
    moving_s = int((end_dt - start_dt).total_seconds())
    save_activity(
        year_dir / f"{ride_id}.yaml",
        {
            "schema": 1,
            "id": ride_id,
            "source": "intervals",
            "source_id": source_id,
            "name": "Recorded ride",
            "activity_type": "Ride",
            "start": start,
            "end": end,
            "bike": "unknown",
            "bike_source": "unknown",
            "route": {"file": f"tracks/{ride_id}.gpx", "quality": "recorded", "confidence": "high"},
            "metrics": {
                "distance_km": round(distance_km, 3),
                "moving_time_s": moving_s,
                "elapsed_time_s": moving_s,
                "elevation_gain_m": None,
                "avg_speed_kmh": round(distance_km / (moving_s / 3600), 2),
                "speed_quality": "measured",
            },
        },
    )
    return year_dir / f"{ride_id}.yaml"


def _candidate(
    cid: str,
    start: str,
    end: str,
    points: list[tuple[str, float]],
    probability: float = 0.95,
) -> dict:
    pts = [
        {"lat": lat, "lon": 12.0, "time": when}
        for when, lat in points
    ]
    return {
        "id": cid,
        "source_id": "x",
        "start": start,
        "end": end,
        "segments": [
            {
                "start": start,
                "end": end,
                "reported_distance_km": 3.0,
                "probability": probability,
            }
        ],
        "points": pts,
        "stop_gaps_s": [],
        "elapsed_time_s": int((parse_dt(end) - parse_dt(start)).total_seconds()),
        "moving_time_estimate_s": int((parse_dt(end) - parse_dt(start)).total_seconds()),
        "reported_distance_km": 3.0,
        "geometry_distance_km": 3.0,
    }


def _write_candidates(repo: Path, candidates: list[dict]) -> Path:
    path = repo / "imports" / "processed" / "timeline_candidates.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"candidates": candidates}), encoding="utf-8")
    return path


class TimelineExtensionTests(unittest.TestCase):
    def test_prefix_extension_prepended_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            ride_id = "2026-05-01T0820-intervals-i1"
            path = _recorded_ride(repo, ride_id, "i1", "2026-05-01T08:20:00", "2026-05-01T08:30:00", 50.998, 51.007)
            candidate = _candidate(
                "2026-05-01T0800-timeline-prefix",
                "2026-05-01T08:00:00+02:00",
                "2026-05-01T08:30:00+02:00",
                [
                    ("2026-05-01T08:00:00+02:00", 50.980),
                    ("2026-05-01T08:10:00+02:00", 50.989),
                    ("2026-05-01T08:20:00+02:00", 50.998),
                    ("2026-05-01T08:30:00+02:00", 51.007),
                ],
            )
            staged = _write_candidates(repo, [candidate])
            result = fill_from_timeline(repo, year=2026, candidates_path=staged)
            self.assertEqual(result["extensions_applied"], 1)
            self.assertEqual(result["prefix_extensions"], 1)
            self.assertEqual(result["suffix_extensions"], 0)
            activity = load_activity(path)
            route_file = activity["route"]["file"]
            points = read_gpx(path.parent / route_file)
            self.assertEqual(len(points), 5)
            self.assertEqual(points[0].time, _local("2026-05-01T08:00:00"))
            self.assertEqual(points[-1].time, _local("2026-05-01T08:30:00"))
            self.assertEqual(activity["start"], "2026-05-01T08:00:00+02:00")
            self.assertEqual(activity["route"]["extensions"][0]["side"], "prefix")
            self.assertEqual(activity["route"]["extensions"][0]["timeline_id"], candidate["id"])
            self.assertAlmostEqual(activity["metrics"]["distance_km"], 3.0, places=1)
            self.assertEqual(activity["metrics"]["moving_time_s"], 1800)
            self.assertEqual(validate(repo, 2026), [])

            again = fill_from_timeline(repo, year=2026, candidates_path=staged)
            self.assertEqual(again["extensions_applied"], 0)
            activity_again = load_activity(path)
            self.assertEqual(activity_again["metrics"], activity["metrics"])
            self.assertEqual(len(activity_again["route"]["extensions"]), 1)

    def test_suffix_extension_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            ride_id = "2026-05-01T0800-intervals-i2"
            path = _recorded_ride(repo, ride_id, "i2", "2026-05-01T08:00:00", "2026-05-01T08:10:00", 50.980, 50.989)
            candidate = _candidate(
                "2026-05-01T0800-timeline-suffix",
                "2026-05-01T08:00:00+02:00",
                "2026-05-01T08:30:00+02:00",
                [
                    ("2026-05-01T08:00:00+02:00", 50.980),
                    ("2026-05-01T08:10:00+02:00", 50.989),
                    ("2026-05-01T08:20:00+02:00", 50.998),
                    ("2026-05-01T08:30:00+02:00", 51.007),
                ],
            )
            staged = _write_candidates(repo, [candidate])
            result = fill_from_timeline(repo, year=2026, candidates_path=staged)
            self.assertEqual(result["extensions_applied"], 1)
            self.assertEqual(result["suffix_extensions"], 1)
            activity = load_activity(path)
            points = read_gpx(path.parent / activity["route"]["file"])
            self.assertEqual(len(points), 5)
            self.assertEqual(points[0].time, _local("2026-05-01T08:00:00"))
            self.assertEqual(points[-1].time, _local("2026-05-01T08:30:00"))
            self.assertEqual(activity["end"], "2026-05-01T08:30:00+02:00")
            self.assertEqual(activity["route"]["extensions"][0]["side"], "suffix")
            self.assertEqual(validate(repo, 2026), [])

    def test_candidate_spanning_two_rides_only_extends_outer_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            first_id = "2026-05-01T0820-intervals-a"
            second_id = "2026-05-01T0840-intervals-b"
            first = _recorded_ride(repo, first_id, "a", "2026-05-01T08:20:00", "2026-05-01T08:30:00", 50.998, 51.007)
            second = _recorded_ride(repo, second_id, "b", "2026-05-01T08:40:00", "2026-05-01T08:50:00", 51.016, 51.025)
            candidate = _candidate(
                "2026-05-01T0800-timeline-span",
                "2026-05-01T08:00:00+02:00",
                "2026-05-01T09:00:00+02:00",
                [
                    ("2026-05-01T08:00:00+02:00", 50.980),
                    ("2026-05-01T08:10:00+02:00", 50.989),
                    ("2026-05-01T08:20:00+02:00", 50.998),
                    ("2026-05-01T08:30:00+02:00", 51.007),
                    ("2026-05-01T08:40:00+02:00", 51.016),
                    ("2026-05-01T08:50:00+02:00", 51.025),
                    ("2026-05-01T09:00:00+02:00", 51.034),
                ],
            )
            staged = _write_candidates(repo, [candidate])
            result = fill_from_timeline(repo, year=2026, candidates_path=staged)
            self.assertEqual(result["extensions_applied"], 2)
            self.assertEqual(result["prefix_extensions"], 1)
            self.assertEqual(result["suffix_extensions"], 1)
            a = load_activity(first)
            b = load_activity(second)
            self.assertEqual([e["side"] for e in a["route"]["extensions"]], ["prefix"])
            self.assertEqual([e["side"] for e in b["route"]["extensions"]], ["suffix"])
            self.assertEqual(a["start"], "2026-05-01T08:00:00+02:00")
            self.assertEqual(a["end"], "2026-05-01T08:30:00+02:00")
            self.assertEqual(b["start"], "2026-05-01T08:40:00+02:00")
            self.assertEqual(b["end"], "2026-05-01T09:00:00+02:00")
            self.assertEqual(validate(repo, 2026), [])

    def test_low_probability_timeline_extension_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            ride_id = "2026-05-01T0820-intervals-i3"
            path = _recorded_ride(repo, ride_id, "i3", "2026-05-01T08:20:00", "2026-05-01T08:30:00", 50.998, 51.007)
            candidate = _candidate(
                "2026-05-01T0800-timeline-lowprob",
                "2026-05-01T08:00:00+02:00",
                "2026-05-01T08:30:00+02:00",
                [
                    ("2026-05-01T08:00:00+02:00", 50.980),
                    ("2026-05-01T08:10:00+02:00", 50.989),
                    ("2026-05-01T08:20:00+02:00", 50.998),
                    ("2026-05-01T08:30:00+02:00", 51.007),
                ],
                probability=0.3,
            )
            staged = _write_candidates(repo, [candidate])
            result = fill_from_timeline(repo, year=2026, candidates_path=staged)
            self.assertEqual(result["extensions_applied"], 0)
            self.assertGreaterEqual(result["rejected_extensions"], 1)
            activity = load_activity(path)
            self.assertNotIn("extensions", activity["route"])
            self.assertEqual(len(read_gpx(path.parent / activity["route"]["file"])), 2)
            report = Path(result["report_path"]).read_text(encoding="utf-8")
            self.assertIn("low Timeline cycling probability", report)


if __name__ == "__main__":
    unittest.main()
