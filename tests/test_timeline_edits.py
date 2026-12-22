from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from rad.geo import TrackPoint, read_gpx, track_distance_m, write_gpx
from rad.model import load_activity, save_activity
from rad.reconcile import fill_from_timeline
from rad.routing import MatchResult
from rad.timeline import import_timeline
from rad.timeline_edits import (
    enrich_timeline_from_edits,
    gps_points_between,
    merge_anchors,
    parse_timeline_edits,
    raw_track_length_m,
    route_fit_metrics,
)
from rad.validate import validate
from support import make_repo


def _pt(lat: float, lon: float) -> str:
    return f"{lat}°, {lon}°"


RAW_LATS = [51.3400 + 0.01 * index / 15 for index in range(16)]
RAW_LONS = [12.3700 + 0.01 * index / 15 for index in range(16)]
RAW_START_UTC = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)


def _raw_point(index: int, *, source: str = "GPS", accuracy_m: float = 8.0) -> dict:
    return {
        "lat": RAW_LATS[index],
        "lon": RAW_LONS[index],
        "time": RAW_START_UTC + timedelta(seconds=120 * index),
        "source": source,
        "accuracy_m": accuracy_m,
        "speed_mps": 1.0,
    }


def _enrichment_repo(repo: Path) -> tuple[Path, str]:
    repo = make_repo(repo)
    raw = repo / "imports" / "timeline.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    points = [(51.3400, 12.3700), (51.3450, 12.3750), (51.3500, 12.3800)]
    doc = {
        "semanticSegments": [
            {
                "startTime": "2026-05-02T10:00:00.000+02:00",
                "endTime": "2026-05-02T10:30:00.000+02:00",
                "timelinePath": [
                    {
                        "point": _pt(lat, lon),
                        "time": f"2026-05-02T10:{index * 10:02d}:00.000+02:00",
                    }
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
    activity_path = next((repo / "activities" / "2026").glob("*timeline*.yaml"))
    activity = load_activity(activity_path)
    activity["route"]["quality"] = "map_matched"
    activity["route"]["confidence"] = "low"
    activity["route"]["routing"] = {
        "engine": "valhalla",
        "costing": "bicycle",
        "method": "ordered_route",
        "anchors": 3,
        "removed_anchors": 0,
        "legs": 2,
        "detour_ratio": 1.0,
    }
    # Old route lies roughly 220 m north of the raw GPS track.
    old_points = [
        TrackPoint(lat + 0.002, lon) for lat, lon in zip(RAW_LATS, RAW_LONS)
    ]
    write_gpx(activity_path.parent / activity["route"]["file"], old_points)
    save_activity(activity_path, activity)
    return activity_path, activity["id"]


class TimelineEditsParsingTests(unittest.TestCase):
    def test_parse_timeline_edits_extracts_positions_and_ignores_other_entries(self):
        document = {
            "timelineEdits": [
                {
                    "deviceId": "1",
                    "rawSignal": {
                        "signal": {
                            "position": {
                                "point": {
                                    "latE7": 513401234,
                                    "lngE7": 123701234,
                                    "accuracyMm": 8000,
                                    "source": "GPS",
                                    "timestamp": "2026-05-02T08:02:00Z",
                                    "speedMetersPerSecond": 1.5,
                                }
                            }
                        }
                    },
                },
                {
                    "rawSignal": {
                        "signal": {
                            "position": {
                                "point": {
                                    "latE7": 513500000,
                                    "lngE7": 123800000,
                                },
                                "accuracyMm": 50000,
                                "source": "WIFI",
                                "timestamp": "2026-05-02T08:00:00Z",
                            }
                        }
                    }
                },
                {"rawSignal": {"signal": {"activityRecord": {"timestamp": "2026-05-02T08:00:00Z"}}}},
                {"rawSignal": {"signal": {"position": {"point": {"latE7": "bad"}}}}},
                "ignored",
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Timeline Edits.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            positions = parse_timeline_edits(path)
        self.assertEqual(len(positions), 2)
        self.assertEqual(positions[0]["source"], "WIFI")
        self.assertEqual(positions[1]["source"], "GPS")
        self.assertAlmostEqual(positions[1]["lat"], 51.3401234, places=6)
        self.assertAlmostEqual(positions[1]["lon"], 12.3701234, places=6)
        self.assertEqual(positions[1]["accuracy_m"], 8.0)
        self.assertEqual(positions[1]["time"], datetime(2026, 5, 2, 8, 2, tzinfo=timezone.utc))

    def test_parse_timeline_edits_rejects_invalid_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Timeline Edits.json"
            path.write_text(json.dumps({"unexpected": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_timeline_edits(path)

    def test_raw_gps_filter_and_track_length(self):
        positions = [
            _raw_point(0),
            _raw_point(1, source="WIFI"),
            _raw_point(2, accuracy_m=100.0),
            _raw_point(3),
            {**_raw_point(4), "time": RAW_START_UTC + timedelta(hours=2)},
            _raw_point(5),
        ]
        selected = gps_points_between(
            positions,
            "2026-05-02T08:00:00Z",
            "2026-05-02T08:30:00Z",
            max_accuracy_m=25.0,
        )
        self.assertEqual([point["lat"] for point in selected], [RAW_LATS[0], RAW_LATS[3], RAW_LATS[5]])
        # The 10-minute gap between indices 3 and 4 is ignored, then 4->5 is counted.
        length = raw_track_length_m(
            [
                _raw_point(0),
                _raw_point(1),
                {**_raw_point(2), "time": RAW_START_UTC + timedelta(seconds=1000)},
                {**_raw_point(3), "time": RAW_START_UTC + timedelta(seconds=1120)},
            ]
        )
        first_step = track_distance_m(
            [TrackPoint(RAW_LATS[0], RAW_LONS[0]), TrackPoint(RAW_LATS[1], RAW_LONS[1])]
        )
        second_step = track_distance_m(
            [TrackPoint(RAW_LATS[2], RAW_LONS[2]), TrackPoint(RAW_LATS[3], RAW_LONS[3])]
        )
        self.assertAlmostEqual(length, first_step + second_step, places=3)

    def test_route_fit_metrics_and_merge_anchors(self):
        route = [TrackPoint(51.3400, 12.3700), TrackPoint(51.3400, 12.3720)]
        raw = [
            {"lat": 51.3400, "lon": 12.3700},
            {"lat": 51.3400, "lon": 12.3710},
            {"lat": 51.3400, "lon": 12.3715},
            {"lat": 51.3410, "lon": 12.3710},
        ]
        fit = route_fit_metrics(route, raw)
        self.assertEqual(fit["median_m"], 0.0)
        self.assertEqual(fit["over_100m_fraction"], 0.25)
        self.assertGreater(fit["p90_m"], 70.0)
        self.assertAlmostEqual(fit["max_m"], 111.2, delta=3.0)

        base = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
        existing = [
            TrackPoint(51.3400, 12.3700, time=base),
            TrackPoint(51.3500, 12.3800, time=base + timedelta(seconds=20)),
        ]
        raw_points = [
            {"lat": 51.3400, "lon": 12.3700, "time": base},
            {"lat": 51.3450, "lon": 12.3750, "time": base + timedelta(seconds=10)},
            {"lat": 51.3500, "lon": 12.3800, "time": base + timedelta(seconds=20)},
            {"lat": 51.3550, "lon": 12.3850, "time": base + timedelta(seconds=30)},
        ]
        merged = merge_anchors(existing, raw_points)
        self.assertEqual(len(merged), 4)
        self.assertEqual(
            [point.time for point in merged],
            [
                base,
                base + timedelta(seconds=10),
                base + timedelta(seconds=20),
                base + timedelta(seconds=30),
            ],
        )


class TimelineEditsEnrichmentTests(unittest.TestCase):
    def _fake_result(self, raw_points: list[dict], distance_scale: float = 1.0) -> MatchResult:
        points = [
            TrackPoint(point["lat"], point["lon"], time=point["time"])
            for point in raw_points
        ]
        if distance_scale != 1.0:
            far = TrackPoint(51.40, 12.50)
            points = points + [far, points[0]]
        distance_km = round(track_distance_m(points) / 1000.0, 3)
        return MatchResult(
            points=points,
            distance_km=distance_km,
            confidence="high",
            legs=1,
            detour_ratio=1.05,
            anchors=len(points),
        )

    def test_enrich_applies_improvement_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            activity_path, activity_id = _enrichment_repo(repo)
            edits = repo / "imports" / "Timeline Edits.json"
            edits.write_text(
                json.dumps(
                    {
                        "timelineEdits": [
                            {
                                "rawSignal": {
                                    "signal": {
                                        "position": {
                                            "point": {
                                                "latE7": round(point["lat"] * 1e7),
                                                "lngE7": round(point["lon"] * 1e7),
                                                "accuracyMm": 8000,
                                                "source": "GPS",
                                                "timestamp": point["time"].isoformat().replace(
                                                    "+00:00", "Z"
                                                ),
                                            }
                                        }
                                    }
                                }
                            }
                            for point in (_raw_point(index) for index in range(16))
                        ]
                    }
                ),
                encoding="utf-8",
            )
            raw_points = [_raw_point(index) for index in range(16)]
            fake = self._fake_result(raw_points)
            initial_anchor_count = len(load_activity(activity_path)["timeline"]["anchors"])
            gpx_path = activity_path.parent / "tracks" / f"{activity_id}.gpx"
            before_gpx = gpx_path.read_text(encoding="utf-8")

            with mock.patch("rad.timeline_edits.match_anchors", return_value=fake) as matcher:
                dry = enrich_timeline_from_edits(
                    repo, year=2026, edits_path=edits, apply=False
                )
            self.assertEqual(dry["accepted"], 1)
            self.assertEqual(dry["applied"], 0)
            self.assertEqual(matcher.call_count, 1)
            self.assertEqual(gpx_path.read_text(encoding="utf-8"), before_gpx)
            self.assertNotIn("edits_enrichment", load_activity(activity_path)["timeline"])

            with mock.patch("rad.timeline_edits.match_anchors", return_value=fake) as matcher:
                result = enrich_timeline_from_edits(
                    repo, year=2026, edits_path=edits, apply=True
                )
            self.assertEqual(result["candidates"], 1)
            self.assertEqual(result["accepted"], 1)
            self.assertEqual(result["applied"], 1)
            self.assertEqual(result["rejected"], 0)
            self.assertEqual(matcher.call_count, 1)
            merged_anchors = matcher.call_args[0][0]
            self.assertGreater(len(merged_anchors), initial_anchor_count)
            activity = load_activity(activity_path)
            self.assertEqual(activity["route"]["confidence"], "high")
            self.assertEqual(activity["route"]["routing"]["method"], "trace_route")
            self.assertEqual(activity["route"]["routing"]["engine"], "valhalla")
            self.assertEqual(len(activity["timeline"]["anchors"]), len(merged_anchors))
            enrichment = activity["timeline"]["edits_enrichment"]
            self.assertEqual(enrichment["gps_points"], 16)
            self.assertEqual(enrichment["added_anchors"], len(merged_anchors) - initial_anchor_count)
            self.assertLess(enrichment["fit_p90_m_after"], enrichment["fit_p90_m_before"])
            self.assertEqual(activity["metrics"]["distance_km"], fake.distance_km)
            self.assertEqual(
                activity["metrics"]["avg_speed_kmh"],
                round(fake.distance_km / (1800 / 3600.0), 2),
            )
            self.assertEqual(len(read_gpx(gpx_path)), len(fake.points))
            self.assertEqual(validate(repo, year=2026), [])

            with mock.patch("rad.timeline_edits.match_anchors", return_value=fake) as matcher:
                again = enrich_timeline_from_edits(
                    repo, year=2026, edits_path=edits, apply=True
                )
            self.assertEqual(again["applied"], 0)
            self.assertEqual(again["skipped"], 1)
            self.assertEqual(matcher.call_count, 0)
            self.assertEqual(load_activity(activity_path)["metrics"]["distance_km"], fake.distance_km)

    def test_enrich_rejects_implausibly_long_or_unimproved_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            activity_path, _ = _enrichment_repo(repo)
            edits = repo / "imports" / "Timeline Edits.json"
            edits.write_text(
                json.dumps(
                    {
                        "timelineEdits": [
                            {
                                "rawSignal": {
                                    "signal": {
                                        "position": {
                                            "point": {
                                                "latE7": round(point["lat"] * 1e7),
                                                "lngE7": round(point["lon"] * 1e7),
                                                "accuracyMm": 8000,
                                                "source": "GPS",
                                                "timestamp": point["time"].isoformat().replace(
                                                    "+00:00", "Z"
                                                ),
                                            }
                                        }
                                    }
                                }
                            }
                            for point in (_raw_point(index) for index in range(16))
                        ]
                    }
                ),
                encoding="utf-8",
            )
            before_activity = activity_path.read_text(encoding="utf-8")
            before_gpx = (
                activity_path.parent
                / load_activity(activity_path)["route"]["file"]
            ).read_text(encoding="utf-8")

            too_long = self._fake_result([_raw_point(i) for i in range(16)], distance_scale=2.0)
            with mock.patch("rad.timeline_edits.match_anchors", return_value=too_long):
                result = enrich_timeline_from_edits(
                    repo, year=2026, edits_path=edits, apply=True
                )
            self.assertEqual(result["applied"], 0)
            self.assertEqual(result["rejected"], 1)
            self.assertTrue(
                any("route too long" in reason for reason in result["proposals"][0]["reasons"])
            )
            self.assertEqual(activity_path.read_text(encoding="utf-8"), before_activity)

            # A route that still lies on the old offset line gives no p90 improvement.
            old_points = [TrackPoint(lat + 0.002, lon) for lat, lon in zip(RAW_LATS, RAW_LONS)]
            unimproved = MatchResult(
                points=old_points,
                distance_km=round(track_distance_m(old_points) / 1000.0, 3),
                confidence="low",
                legs=1,
                detour_ratio=1.0,
                anchors=16,
            )
            with mock.patch("rad.timeline_edits.match_anchors", return_value=unimproved):
                result = enrich_timeline_from_edits(
                    repo, year=2026, edits_path=edits, apply=True
                )
            self.assertEqual(result["applied"], 0)
            self.assertEqual(result["rejected"], 1)
            self.assertTrue(
                any("p90 fit did not improve" in reason for reason in result["proposals"][0]["reasons"])
            )
            self.assertEqual(
                (activity_path.parent / load_activity(activity_path)["route"]["file"]).read_text(
                    encoding="utf-8"
                ),
                before_gpx,
            )


if __name__ == "__main__":
    unittest.main()
