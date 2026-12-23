from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from rad.bikes import apply_to_all, set_manual_bike
from rad.geo import TrackPoint, write_gpx
from rad.model import load_activity, save_activity
from rad.reconcile import fill_from_timeline
from rad.stats import compute_stats, write_stats
from rad.timeline import import_timeline
from rad.validate import validate
from support import make_repo, standard_bikes, write_bikes


def _pt(lat: float, lon: float) -> str:
    return f"{lat}°, {lon}°"


def _strava_activity(repo: Path, aid: str = "2026-05-01T0800-strava-500") -> None:
    year_dir = repo / "activities" / "2026"
    write_gpx(
        year_dir / "tracks" / f"{aid}.gpx",
        [TrackPoint(51.34, 12.37, 100.0), TrackPoint(51.35, 12.38, 110.0)],
    )
    save_activity(
        year_dir / f"{aid}.yaml",
        {
            "schema": 1,
            "id": aid,
            "source": "strava",
            "source_id": "500",
            "name": "Morning Ride",
            "activity_type": "Ride",
            "start": "2026-05-01T08:00:00+02:00",
            "end": "2026-05-01T09:00:00+02:00",
            "gear": "Road bike",
            "bike": "road",
            "bike_source": "strava_gear",
            "route": {
                "file": f"tracks/{aid}.gpx",
                "quality": "recorded",
                "confidence": "high",
            },
            "metrics": {
                "distance_km": 30.0,
                "moving_time_s": 3600,
                "elapsed_time_s": 3600,
                "elevation_gain_m": 100.0,
                "avg_speed_kmh": 30.0,
                "speed_quality": "measured",
            },
        },
    )


def _timeline_doc() -> dict:
    return {
        "semanticSegments": [
            # Covered by the Strava ride.
            {
                "startTime": "2026-05-01T08:00:00.000+02:00",
                "endTime": "2026-05-01T09:00:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(51.34, 12.37)},
                    "end": {"latLng": _pt(51.35, 12.38)},
                    "distanceMeters": 1500.0,
                    "topCandidate": {"type": "CYCLING"},
                },
            },
            # Short ride; should get the city bike through the rule.
            {
                "startTime": "2026-05-01T17:00:00.000+02:00",
                "endTime": "2026-05-01T17:20:00.000+02:00",
                "timelinePath": [
                    {"point": _pt(51.34, 12.37), "time": "2026-05-01T17:00:00.000+02:00"},
                    {"point": _pt(51.345, 12.375), "time": "2026-05-01T17:10:00.000+02:00"},
                    {"point": _pt(51.35, 12.38), "time": "2026-05-01T17:20:00.000+02:00"},
                ],
                "activity": {
                    "start": {"latLng": _pt(51.34, 12.37)},
                    "end": {"latLng": _pt(51.35, 12.38)},
                    "topCandidate": {"type": "CYCLING"},
                },
            },
            # Long ride with no bike rule: remains unknown.
            {
                "startTime": "2026-05-02T10:00:00.000+02:00",
                "endTime": "2026-05-02T11:00:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(50.0, 12.0)},
                    "end": {"latLng": _pt(50.2, 12.2)},
                    "topCandidate": {"type": "CYCLING"},
                },
            },
        ]
    }


class ReconcileStatsTests(unittest.TestCase):
    def test_fill_excludes_strava_overlap_and_assigns_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            _strava_activity(repo)
            raw = repo / "imports" / "Timeline.json"
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_text(json.dumps(_timeline_doc()), encoding="utf-8")
            staged = import_timeline(repo, [raw], year=2026)

            result = fill_from_timeline(repo, year=2026)
            self.assertEqual(result["candidates"], 3)
            self.assertEqual(result["written"], 2)
            self.assertEqual(result["covered_by_strava"], 1)
            self.assertEqual(result["partial_overlaps"], 0)
            self.assertEqual(result["unknown_bikes"], 1)
            self.assertTrue(Path(result["report_path"]).exists())

            timeline_files = sorted(
                p for p in (repo / "activities" / "2026").glob("*-timeline-*.yaml")
            )
            self.assertEqual(len(timeline_files), 2)
            by_bike = {
                load_activity(p)["bike_source"]: load_activity(p) for p in timeline_files
            }
            self.assertIn("rule:short-timeline", by_bike)
            self.assertEqual(by_bike["rule:short-timeline"]["bike"], "city")
            self.assertEqual(by_bike["rule:short-timeline"]["route"]["quality"], "approximate")
            self.assertEqual(by_bike["rule:short-timeline"]["metrics"]["speed_quality"], "estimated")
            self.assertIn("unknown", by_bike)

            # Idempotent rerun does not rewrite existing Timeline files.
            again = fill_from_timeline(repo, year=2026)
            self.assertEqual(again["written"], 0)
            self.assertEqual(again["existing"], 2)
            self.assertEqual(again["covered_by_strava"], 1)

            self.assertEqual(validate(repo, year=2026), [])

            stats = compute_stats(repo, 2026)
            self.assertEqual(stats["totals"]["rides"], 3)
            self.assertEqual(stats["totals"]["unknown_rides"], 0)
            self.assertEqual(stats["totals"]["estimated_rides"], 1)
            self.assertEqual(stats["per_bike"]["road"]["rides"], 1)
            self.assertEqual(stats["per_bike"]["city"]["rides"], 2)
            city_km = stats["per_bike"]["city"]["distance_km"]
            self.assertGreater(city_km, 1.3)
            total_km = sum(bucket["distance_km"] for bucket in stats["per_bike"].values())
            total_moving = sum(
                bucket["moving_time_s"] for bucket in stats["per_bike"].values()
            )
            expected_speed = total_km / (total_moving / 3600)
            self.assertAlmostEqual(stats["totals"]["avg_speed_kmh"], expected_speed, places=6)

            out = write_stats(repo, 2026)
            report = Path(out["report_path"]).read_text(encoding="utf-8")
            self.assertIn("City bike", report)
            self.assertIn("Estimated bike assignments", report)
            self.assertIn("Unresolved bikes", report)
            with open(out["csv_path"], encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 3)
            self.assertEqual({row["source"] for row in rows}, {"strava", "timeline"})
            estimated_rows = [row for row in rows if row["bike_estimated"] == "True"]
            self.assertEqual(len(estimated_rows), 1)
            self.assertEqual(estimated_rows[0]["bike"], "city")
            self.assertEqual(estimated_rows[0]["curated_bike"], "unknown")

    def test_timeline_first_then_strava_can_archive_superseded_rides(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            raw = repo / "imports" / "Timeline.json"
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_text(json.dumps(_timeline_doc()), encoding="utf-8")
            import_timeline(repo, [raw], year=2026)

            # Without Strava data every candidate is provisionally written.
            first = fill_from_timeline(repo, year=2026)
            self.assertEqual(first["strava_rides"], 0)
            self.assertEqual(first["written"], 3)
            self.assertTrue(any("no Strava rides" in w for w in first["warnings"]))
            timeline_files = sorted(
                p for p in (repo / "activities" / "2026").glob("*-timeline-*.yaml")
            )
            self.assertEqual(len(timeline_files), 3)

            # The Strava ride arrives later and covers the 08:00 Timeline ride.
            _strava_activity(repo)
            stale = fill_from_timeline(repo, year=2026)
            self.assertEqual(stale["written"], 0)
            self.assertEqual(stale["covered_by_strava"], 1)
            self.assertEqual(stale["stale_timeline"], 1)
            self.assertEqual(stale["pruned"], 0)
            self.assertTrue(any("--prune-covered" in w for w in stale["warnings"]))
            self.assertEqual(len(list((repo / "activities" / "2026").glob("*-timeline-*.yaml"))), 3)
            self.assertEqual(len(validate(repo, year=2026)), 1)

            pruned = fill_from_timeline(repo, year=2026, prune_covered=True)
            self.assertEqual(pruned["pruned"], 1)
            remaining = sorted(
                p for p in (repo / "activities" / "2026").glob("*-timeline-*.yaml")
            )
            self.assertEqual(len(remaining), 2)
            archives = list((repo / "work" / "superseded").rglob("*.yaml"))
            self.assertEqual(len(archives), 1)
            archived_tracks = list((repo / "work" / "superseded").rglob("*.gpx"))
            self.assertEqual(len(archived_tracks), 1)
            self.assertEqual(validate(repo, year=2026), [])

    def test_rule_can_correct_strava_default_bike_and_manual_wins(self):
        bikes = standard_bikes()
        bikes["rules"] = [
            {
                "id": "commute-city",
                "bike": "city",
                "when": {
                    "source": "strava",
                    "weekdays": [4],
                    "time_from": "06:00",
                    "time_to": "09:00",
                    "start_near": {"lat": 51.34, "lon": 12.37, "radius_m": 300},
                },
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo", bikes)
            _strava_activity(repo)
            result = apply_to_all(repo, 2026)
            self.assertEqual(result["changed"], 1)
            path = repo / "activities" / "2026" / "2026-05-01T0800-strava-500.yaml"
            activity = load_activity(path)
            self.assertEqual(activity["bike"], "city")
            self.assertEqual(activity["bike_source"], "rule:commute-city")

            set_manual_bike(repo, "2026-05-01T0800-strava-500", "road")
            apply_to_all(repo, 2026)
            activity = load_activity(path)
            self.assertEqual(activity["bike"], "road")
            self.assertEqual(activity["bike_source"], "manual")

    def test_rule_can_match_average_speed_range(self):
        bikes = standard_bikes()
        bikes["rules"] = [
            {
                "id": "fast-road",
                "bike": "city",
                "when": {"min_avg_speed_kmh": 25, "max_avg_speed_kmh": 35},
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo", bikes)
            _strava_activity(repo)
            apply_to_all(repo, 2026)
            activity = load_activity(
                repo / "activities" / "2026" / "2026-05-01T0800-strava-500.yaml"
            )
            self.assertEqual(activity["bike"], "city")
            self.assertEqual(activity["bike_source"], "rule:fast-road")

            bikes["rules"][0]["when"]["min_avg_speed_kmh"] = 31
            write_bikes(repo, bikes)
            apply_to_all(repo, 2026)
            activity = load_activity(
                repo / "activities" / "2026" / "2026-05-01T0800-strava-500.yaml"
            )
            self.assertEqual(activity["bike"], "road")
            self.assertEqual(activity["bike_source"], "strava_gear")

    def test_validate_catches_inconsistencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            _strava_activity(repo)
            path = repo / "activities" / "2026" / "2026-05-01T0800-strava-500.yaml"
            activity = load_activity(path)
            activity["metrics"]["avg_speed_kmh"] = 99.0
            activity["bike"] = "missing-bike"
            save_activity(path, activity)
            issues = validate(repo, 2026)
        self.assertTrue(any("not registered" in issue for issue in issues))
        self.assertTrue(any("avg_speed_kmh" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
