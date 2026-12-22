from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from rad.geo import TrackPoint, read_gpx, track_distance_m
from rad.model import load_activity
from rad.reconcile import fill_from_timeline
from rad.routing import (
    MapMatchError,
    MatchResult,
    _route_anchors,
    decode_polyline,
    interpolate_times,
    refine_timeline,
)
from rad.timeline import import_timeline
from rad.validate import validate
from support import make_repo


def _pt(lat: float, lon: float) -> str:
    return f"{lat}°, {lon}°"


def _timeline_repo(repo: Path, points: list[tuple[float, float]] | None = None) -> str:
    points = points or [(51.3400, 12.3700), (51.3450, 12.3750), (51.3500, 12.3800)]
    raw = repo / "imports" / "timeline.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "semanticSegments": [
            {
                "startTime": "2026-05-02T10:00:00.000+02:00",
                "endTime": "2026-05-02T10:30:00.000+02:00",
                "timelinePath": [
                    {"point": _pt(lat, lon), "time": f"2026-05-02T10:{index * 10:02d}:00.000+02:00"}
                    for index, (lat, lon) in enumerate(points)
                ],
                "activity": {
                    "start": {"latLng": _pt(*points[0])},
                    "end": {"latLng": _pt(*points[-1])},
                    "topCandidate": {"type": "CYCLING"},
                },
            }
        ]
    }
    raw.write_text(json.dumps(doc), encoding="utf-8")
    import_timeline(repo, [raw], year=2026)
    fill_from_timeline(repo, year=2026)
    paths = list((repo / "activities" / "2026").glob("*timeline*.yaml"))
    return paths[0].stem


class RoutingTests(unittest.TestCase):
    def test_decode_polyline_precision_five(self):
        coords = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
        self.assertEqual(len(coords), 3)
        self.assertAlmostEqual(coords[0][0], 38.5, places=5)
        self.assertAlmostEqual(coords[0][1], -120.2, places=5)
        self.assertAlmostEqual(coords[2][0], 43.252, places=5)
        self.assertAlmostEqual(coords[2][1], -126.453, places=5)

    def test_interpolate_times_is_monotonic(self):
        points = [
            TrackPoint(51.3400, 12.3700),
            TrackPoint(51.3400, 12.3720),
            TrackPoint(51.3400, 12.3740),
            TrackPoint(51.3400, 12.3760),
        ]
        anchors = [
            TrackPoint(51.3400, 12.3700, time=datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)),
            TrackPoint(51.3400, 12.3760, time=datetime(2026, 5, 2, 8, 10, tzinfo=timezone.utc)),
        ]
        timed = interpolate_times(points, anchors)
        self.assertEqual(timed[0].time, anchors[0].time)
        self.assertEqual(timed[-1].time, anchors[-1].time)
        self.assertEqual(timed[2].time, datetime(2026, 5, 2, 8, 6, 40, tzinfo=timezone.utc))

    def test_interpolate_times_handles_loop_start_and_end(self):
        # A square loop starts and ends near the same point. The second anchor
        # is close to the start; greedy nearest mapping would snap it to the
        # end and collapse all later anchor times.
        points = [
            TrackPoint(51.3400, 12.3700),
            TrackPoint(51.3400, 12.3740),
            TrackPoint(51.3440, 12.3740),
            TrackPoint(51.3440, 12.3700),
            TrackPoint(51.3401, 12.3700),
        ]
        anchors = [
            TrackPoint(51.3400, 12.3700, time=datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)),
            TrackPoint(51.3400, 12.3740, time=datetime(2026, 5, 2, 8, 5, tzinfo=timezone.utc)),
            TrackPoint(51.3440, 12.3740, time=datetime(2026, 5, 2, 8, 15, tzinfo=timezone.utc)),
            TrackPoint(51.3401, 12.3700, time=datetime(2026, 5, 2, 8, 30, tzinfo=timezone.utc)),
        ]
        timed = interpolate_times(points, anchors)
        self.assertEqual(timed[1].time, anchors[1].time)
        self.assertEqual(timed[2].time, anchors[2].time)
        self.assertEqual(timed[-1].time, anchors[-1].time)
        self.assertLess(timed[2].time, timed[3].time)
        self.assertLess(timed[3].time, timed[4].time)

    def test_refine_timeline_replaces_anchors_and_keeps_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            aid = _timeline_repo(repo)
            path = repo / "activities" / "2026" / f"{aid}.yaml"
            activity = load_activity(path)
            self.assertEqual(activity["route"]["quality"], "approximate")
            self.assertEqual(activity["metrics"]["speed_quality"], "estimated")

            anchor_count = len(read_gpx(path.parent / activity["route"]["file"]))
            routed = [
                TrackPoint(51.3400, 12.3700),
                TrackPoint(51.3400, 12.3740),
                TrackPoint(51.3440, 12.3740),
                TrackPoint(51.3440, 12.3760),
                TrackPoint(51.3500, 12.3800),
            ]
            routed[0].time = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            routed[-1].time = datetime(2026, 5, 2, 8, 30, tzinfo=timezone.utc)
            expected_km = round(track_distance_m(routed) / 1000.0, 3)
            fake = MatchResult(
                points=routed,
                distance_km=expected_km,
                confidence="high",
                legs=1,
                detour_ratio=1.1,
                anchors=anchor_count,
            )
            with mock.patch("rad.routing.match_anchors", return_value=fake) as matcher:
                result = refine_timeline(repo, year=2026, workers=1)

            self.assertEqual(result["written"], 1)
            self.assertEqual(result["failed"], 0)
            self.assertEqual(matcher.call_count, 1)
            activity = load_activity(path)
            self.assertEqual(activity["route"]["quality"], "map_matched")
            self.assertEqual(activity["route"]["confidence"], "high")
            self.assertEqual(activity["route"]["routing"]["anchors"], anchor_count)
            self.assertEqual(activity["route"]["routing"]["engine"], "valhalla")
            self.assertEqual(activity["metrics"]["distance_km"], expected_km)
            self.assertEqual(activity["metrics"]["speed_quality"], "estimated")
            expected_speed = round(expected_km / (1800 / 3600.0), 2)
            self.assertEqual(activity["metrics"]["avg_speed_kmh"], expected_speed)
            self.assertEqual(len(read_gpx(path.parent / activity["route"]["file"])), 5)
            self.assertEqual(validate(repo, year=2026), [])

            with mock.patch("rad.routing.match_anchors", return_value=fake) as matcher:
                again = refine_timeline(repo, year=2026, workers=1)
            self.assertEqual(again["written"], 0)
            self.assertEqual(again["skipped"], 1)
            self.assertEqual(matcher.call_count, 0)
            self.assertEqual(load_activity(path)["metrics"]["distance_km"], expected_km)

            with mock.patch("rad.routing.match_anchors", return_value=fake) as matcher:
                forced = refine_timeline(repo, year=2026, workers=1, force=True)
            self.assertEqual(forced["written"], 1)
            self.assertEqual(matcher.call_count, 1)

    def test_failed_match_leaves_approximate_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            aid = _timeline_repo(repo)
            path = repo / "activities" / "2026" / f"{aid}.yaml"
            before_gpx = (path.parent / load_activity(path)["route"]["file"]).read_text(
                encoding="utf-8"
            )
            with mock.patch("rad.routing.match_anchors", side_effect=MapMatchError("no tiles")):
                result = refine_timeline(repo, year=2026, workers=1)
            self.assertEqual(result["written"], 0)
            self.assertEqual(result["failed"], 1)
            self.assertIn("no tiles", result["failures"][0]["error"])
            self.assertEqual(load_activity(path)["route"]["quality"], "approximate")
            self.assertEqual(
                (path.parent / load_activity(path)["route"]["file"]).read_text(encoding="utf-8"),
                before_gpx,
            )

    def test_ordered_route_fallback_drops_speed_outlier(self):
        def fake_pair(start, end, url, timeout_s):
            return [TrackPoint(start.lat, start.lon), TrackPoint(end.lat, end.lon)]

        anchors = [
            TrackPoint(51.340, 12.370, time=datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)),
            TrackPoint(51.500, 12.600, time=datetime(2026, 5, 2, 8, 5, tzinfo=timezone.utc)),
            TrackPoint(51.350, 12.380, time=datetime(2026, 5, 2, 8, 20, tzinfo=timezone.utc)),
        ]
        with mock.patch("rad.routing._route_pair", side_effect=fake_pair):
            routed, removed, legs = _route_anchors(anchors, "http://example.invalid", 5.0)
        self.assertEqual(removed, 1)
        self.assertEqual(legs, 1)
        self.assertGreaterEqual(len(routed), 2)
        self.assertLess(track_distance_m(routed) / 1000.0, 5.0)

    def test_unreachable_engine_fails_without_breaking(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            _timeline_repo(repo)
            # Nothing listens on this local port; failures are reported per ride.
            result = refine_timeline(
                repo,
                year=2026,
                url="http://127.0.0.1:9",
                workers=1,
                timeout_s=0.2,
            )
        self.assertEqual(result["written"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertTrue(result["failures"][0]["error"])


if __name__ == "__main__":
    unittest.main()
