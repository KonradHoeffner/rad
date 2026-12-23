from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from rad.bike_estimation import _estimate_for_activity, effective_bike_map
from rad.bikes import BikeConfig
from rad.geo import TrackPoint, write_gpx
from support import make_repo, standard_bikes


def _config() -> BikeConfig:
    return BikeConfig(
        bikes={
            "rose": {"name": "Rose Backroad", "type": "gravel", "active_from": "2026-06-15"},
            "rabeneick": {"name": "Rabeneick", "type": "city"},
        },
        default_bike="rose",
        rules=[],
    )


def _activity(
    *,
    source: str = "strava",
    day: str = "2026-07-10",
    bike: str = "unknown",
    bike_source: str = "unknown",
) -> dict:
    return {
        "id": f"{day}T1000-{source}-1",
        "source": source,
        "start": f"{day}T10:00:00+02:00",
        "bike": bike,
        "bike_source": bike_source,
    }


def _chain_bikes() -> dict:
    return {
        "bikes": {
            "rose": {
                "name": "Rose Backroad",
                "type": "gravel",
                "aliases": ["Rose"],
                "active_from": "2026-06-15",
            },
            "rabeneick": {
                "name": "Rabeneick",
                "type": "city",
                "aliases": ["Rabeneick"],
            },
            "bbf": {
                "name": "BBF Vaasa",
                "type": "city",
                "aliases": ["BBF"],
            },
        },
        "default_bike": "rose",
        "rules": [],
    }


def _lap_points(start: datetime, *, include_home_tail: bool = False) -> list[TrackPoint]:
    segment_path = Path(__file__).resolve().parents[1] / "data" / "cospudener-segment.json"
    segment = json.loads(segment_path.read_text(encoding="utf-8"))
    points = [
        TrackPoint(
            float(lat),
            float(lon),
            time=start + timedelta(seconds=index * 3.2),
        )
        for index, (lat, lon) in enumerate(segment["points"])
    ]
    if include_home_tail:
        home_lat, home_lon = 51.33065, 12.40855
        base_lat, base_lon = points[-1].lat, points[-1].lon
        tail_start = points[-1].time
        for index in range(1, 101):
            fraction = index / 100
            points.append(
                TrackPoint(
                    base_lat + (home_lat - base_lat) * fraction,
                    base_lon + (home_lon - base_lon) * fraction,
                    time=tail_start + timedelta(seconds=index * 4),
                )
            )
    return points


def _write_route_activity(
    root: Path,
    aid: str,
    *,
    start: str,
    end: str,
    bike: str,
    bike_source: str,
    source: str,
    distance_km: float,
    moving_time_s: float,
    points: list[TrackPoint] | None = None,
) -> None:
    year_dir = root / "activities" / "2026"
    year_dir.mkdir(parents=True, exist_ok=True)
    route = None
    if points:
        route_file = f"tracks/{aid}.gpx"
        write_gpx(year_dir / route_file, points)
        route = {"file": route_file, "quality": "recorded", "confidence": "high"}
    activity = {
        "schema": 1,
        "id": aid,
        "source": source,
        "source_id": aid,
        "name": "Test ride",
        "activity_type": "Ride",
        "start": start,
        "end": end,
        "bike": bike,
        "bike_source": bike_source,
        "metrics": {
            "distance_km": distance_km,
            "moving_time_s": moving_time_s,
            "elapsed_time_s": moving_time_s,
        },
    }
    if route:
        activity["route"] = route
    (year_dir / f"{aid}.yaml").write_text(
        yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
    )


class BikeEstimationTests(unittest.TestCase):
    def test_curated_assignment_is_preserved(self):
        result = _estimate_for_activity(
            _activity(bike="rabeneick", bike_source="manual"),
            _config(),
            None,
            0.9,
        )
        self.assertEqual(result["bike"], "rabeneick")
        self.assertFalse(result["estimated"])
        self.assertEqual(result["curated_bike"], "rabeneick")

    def test_unknown_strava_uses_default_gear_unless_strongly_city(self):
        config = _config()
        default = _estimate_for_activity(
            _activity(source="strava"),
            config,
            {"p_rose": 0.25, "p_city": 0.75},
            0.9,
        )
        self.assertEqual(default["bike"], "rose")
        self.assertEqual(default["estimate_method"], "strava_default_gear")
        self.assertTrue(default["estimated"])

        city = _estimate_for_activity(
            _activity(source="strava"),
            config,
            {"p_rose": 0.05, "p_city": 0.95},
            0.9,
        )
        self.assertEqual(city["bike"], "rabeneick")
        self.assertEqual(city["estimate_method"], "strava_city_classifier")
        self.assertTrue(city["estimated"])
        self.assertEqual(city["bike_source"], "estimate:strava_city_classifier")

    def test_unknown_timeline_uses_classifier_estimate(self):
        config = _config()
        fast = _estimate_for_activity(
            _activity(source="timeline"),
            config,
            {"p_rose": 0.7, "p_city": 0.3},
            0.9,
        )
        self.assertEqual(fast["bike"], "rose")
        self.assertEqual(fast["estimate_method"], "timeline_classifier_default")

        slow = _estimate_for_activity(
            _activity(source="timeline"),
            config,
            {"p_rose": 0.2, "p_city": 0.8},
            0.9,
        )
        self.assertEqual(slow["bike"], "rabeneick")
        self.assertEqual(slow["estimate_method"], "timeline_classifier_city")

    def test_effective_map_falls_back_without_training_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            year_dir = root / "activities" / "2026"
            year_dir.mkdir(parents=True)
            activities = [
                {
                    **_activity(source="strava", bike="city", bike_source="manual"),
                    "name": "Morning Ride",
                },
                {
                    **_activity(source="strava"),
                    "id": "2026-07-10T1100-strava-2",
                },
                {
                    **_activity(source="timeline", day="2026-07-11"),
                    "id": "2026-07-11T1000-timeline-1",
                },
            ]
            for activity in activities:
                (year_dir / f"{activity['id']}.yaml").write_text(
                    yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
                )
            result = effective_bike_map(root, 2026)
            curated = result[activities[0]["id"]]
            self.assertEqual(curated["bike"], "city")
            self.assertFalse(curated["estimated"])

            strava = result[activities[1]["id"]]
            self.assertEqual(strava["bike"], "road")
            self.assertEqual(strava["estimate_method"], "strava_default_gear")
            self.assertTrue(strava["estimated"])

            timeline = result[activities[2]["id"]]
            self.assertEqual(timeline["bike"], "city")
            self.assertTrue(timeline["estimated"])


    def test_lap_chain_validation_propagates_to_estimated_rides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo", _chain_bikes())
            lap_start_utc = datetime(2026, 7, 10, 8, 0, tzinfo=timezone.utc)
            lap_points = _lap_points(lap_start_utc, include_home_tail=True)
            anchor = (lap_points[0].lat, lap_points[0].lon)
            # Lap is curated Rabeneick; before ride is unknown Strava (default
            # Rose) ending at the lap start; after ride is unknown Timeline
            # starting at home after the lap activity ends at home.
            before_pts = [
                TrackPoint(anchor[0] + 0.01, anchor[1], time=datetime(2026, 7, 10, 7, 30, tzinfo=timezone.utc)),
                TrackPoint(anchor[0], anchor[1], time=datetime(2026, 7, 10, 7, 50, tzinfo=timezone.utc)),
            ]
            after_pts = [
                TrackPoint(51.33065, 12.40855, time=datetime(2026, 7, 10, 13, 30, tzinfo=timezone.utc)),
                TrackPoint(51.325, 12.405, time=datetime(2026, 7, 10, 14, 0, tzinfo=timezone.utc)),
            ]
            _write_route_activity(
                root, "2026-07-10T0930-before",
                start="2026-07-10T09:30:00+02:00", end="2026-07-10T09:50:00+02:00",
                bike="unknown", bike_source="unknown", source="strava",
                distance_km=3.0, moving_time_s=1200, points=before_pts,
            )
            _write_route_activity(
                root, "2026-07-10T1000-lap",
                start="2026-07-10T10:00:00+02:00", end="2026-07-10T10:35:00+02:00",
                bike="rabeneick", bike_source="manual", source="strava",
                distance_km=12.0, moving_time_s=1300, points=lap_points,
            )
            _write_route_activity(
                root, "2026-07-10T1530-after",
                start="2026-07-10T15:30:00+02:00", end="2026-07-10T16:00:00+02:00",
                bike="unknown", bike_source="unknown", source="strava",
                distance_km=4.0, moving_time_s=1800, points=after_pts,
            )
            result = effective_bike_map(root, 2026)
            for aid in ("2026-07-10T0930-before", "2026-07-10T1530-after"):
                self.assertEqual(result[aid]["bike"], "rabeneick")
                self.assertTrue(result[aid]["estimated"])
                self.assertEqual(result[aid]["estimate_method"], "lap_chain_validation")
                self.assertEqual(
                    result[aid]["bike_source"], "estimate:lap_chain_validation"
                )
                self.assertEqual(
                    result[aid]["lap_chain_activity_id"], "2026-07-10T1000-lap"
                )
                self.assertEqual(result[aid]["lap_chain_previous_bike"], "rose")
            self.assertEqual(result["2026-07-10T1000-lap"]["bike"], "rabeneick")
            self.assertFalse(result["2026-07-10T1000-lap"]["estimated"])

    def test_lap_chain_validation_respects_curated_rides_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo", _chain_bikes())
            lap_start_utc = datetime(2026, 7, 10, 8, 0, tzinfo=timezone.utc)
            lap_points = _lap_points(lap_start_utc)
            anchor = (lap_points[0].lat, lap_points[0].lon)
            # Curated manual rule ride chained to lap must not be overwritten;
            # an estimated ride chained to it receives the manual bike.
            tail_pts = [
                TrackPoint(anchor[0], anchor[1], time=datetime(2026, 7, 10, 8, 30, tzinfo=timezone.utc)),
                TrackPoint(anchor[0] + 0.004, anchor[1], time=datetime(2026, 7, 10, 8, 45, tzinfo=timezone.utc)),
            ]
            _write_route_activity(
                root, "2026-07-10T1000-lap",
                start="2026-07-10T10:00:00+02:00", end="2026-07-10T10:30:00+02:00",
                bike="unknown", bike_source="unknown", source="strava",
                distance_km=10.8, moving_time_s=1300, points=lap_points,
            )
            _write_route_activity(
                root, "2026-07-10T1030-manual",
                start="2026-07-10T10:30:00+02:00", end="2026-07-10T10:45:00+02:00",
                bike="rose", bike_source="manual", source="strava",
                distance_km=1.0, moving_time_s=900, points=tail_pts,
            )
            _write_route_activity(
                root, "2026-07-10T1100-estimated",
                start="2026-07-10T11:00:00+02:00", end="2026-07-10T11:15:00+02:00",
                bike="unknown", bike_source="unknown", source="timeline",
                distance_km=1.0, moving_time_s=900, points=tail_pts,
            )
            result = effective_bike_map(root, 2026)
            self.assertEqual(result["2026-07-10T1030-manual"]["bike"], "rose")
            self.assertFalse(result["2026-07-10T1030-manual"]["estimated"])
            self.assertEqual(result["2026-07-10T1100-estimated"]["bike"], "rose")
            self.assertEqual(
                result["2026-07-10T1100-estimated"]["estimate_method"],
                "lap_chain_validation",
            )
            # The lap itself was estimated rose and stays rose.
            self.assertEqual(result["2026-07-10T1000-lap"]["bike"], "rose")


if __name__ == "__main__":
    unittest.main()
