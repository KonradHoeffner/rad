from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from rad.timeline import import_timeline, parse_timeline_file


def _pt(lat: float, lon: float) -> str:
    return f"{lat}°, {lon}°"


def semantic_export() -> dict:
    return {
        "semanticSegments": [
            {
                "startTime": "2026-05-01T08:00:00.000+02:00",
                "endTime": "2026-05-01T08:20:00.000+02:00",
                "timelinePath": [
                    {"point": _pt(51.340, 12.370), "time": "2026-05-01T08:00:00.000+02:00"},
                    {"point": _pt(51.342, 12.372), "time": "2026-05-01T08:10:00.000+02:00"},
                    {"point": _pt(51.344, 12.374), "time": "2026-05-01T08:20:00.000+02:00"},
                ],
            },
            {
                "startTime": "2026-05-01T08:00:00.000+02:00",
                "endTime": "2026-05-01T08:20:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(51.340, 12.370)},
                    "end": {"latLng": _pt(51.344, 12.374)},
                    "distanceMeters": 700.0,
                    "topCandidate": {"type": "CYCLING", "probability": 0.95},
                },
            },
            {
                "startTime": "2026-05-01T08:20:00.000+02:00",
                "endTime": "2026-05-01T08:25:00.000+02:00",
                "visit": {"topCandidate": {"placeLocation": {"latLng": _pt(51.344, 12.374)}}},
            },
            {
                "startTime": "2026-05-01T08:25:00.000+02:00",
                "endTime": "2026-05-01T08:30:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(51.344, 12.374)},
                    "end": {"latLng": _pt(51.346, 12.378)},
                    "distanceMeters": 350.0,
                    "topCandidate": {"type": "CYCLING", "probability": 0.9},
                },
            },
            {
                "startTime": "2026-05-01T09:00:00.000+02:00",
                "endTime": "2026-05-01T09:10:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(51.30, 12.30)},
                    "end": {"latLng": _pt(51.31, 12.31)},
                    "topCandidate": {"type": "WALKING", "probability": 0.8},
                },
            },
            {
                "startTime": "2026-05-01T12:00:00.000+02:00",
                "endTime": "2026-05-01T12:20:00.000+02:00",
                "activity": {
                    "start": {"latLng": _pt(51.40, 12.40)},
                    "end": {"latLng": _pt(51.41, 12.41)},
                    "distanceMeters": 1500.0,
                    "topCandidate": {"type": "CYCLING", "probability": 0.7},
                },
            },
        ]
    }


class TimelineTests(unittest.TestCase):
    def test_semantic_export_merges_short_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Timeline.json"
            path.write_text(json.dumps(semantic_export()), encoding="utf-8")
            result = parse_timeline_file(path)
        self.assertEqual(result.source_format, "semanticSegments")
        self.assertEqual(result.activity_types, {"CYCLING": 3, "WALKING": 1})
        self.assertEqual(result.cycling_segments, 3)
        self.assertEqual(len(result.candidates), 2)
        first, second = result.candidates
        self.assertEqual(first["stop_gaps_s"], [300])
        self.assertEqual(first["elapsed_time_s"], 1800)
        self.assertEqual(first["moving_time_estimate_s"], 1500)
        self.assertEqual(first["reported_distance_km"], 1.05)
        self.assertEqual(len(first["segments"]), 2)
        self.assertGreater(first["geometry_distance_km"], 0.8)
        self.assertEqual(second["stop_gaps_s"], [])

    def test_json_array_and_geo_coordinates(self):
        doc = [
            {
                "startTime": "2026-05-02T07:00:00.000+02:00",
                "endTime": "2026-05-02T07:10:00.000+02:00",
                "timelinePath": [
                    {"point": "geo:51.34,12.37", "time": "2026-05-02T07:00:00.000+02:00"},
                    {"point": "geo:51.341,12.371", "time": "2026-05-02T07:10:00.000+02:00"},
                ],
            },
            {
                "startTime": "2026-05-02T07:00:00.000+02:00",
                "endTime": "2026-05-02T07:10:00.000+02:00",
                "activity": {
                    "start": {"latLng": "geo:51.34,12.37"},
                    "end": {"latLng": "geo:51.341,12.371"},
                    "topCandidate": {"type": "CYCLING"},
                },
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "location-history.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            result = parse_timeline_file(path)
        self.assertEqual(result.source_format, "json-array")
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(len(result.candidates[0]["points"]), 2)

    def test_legacy_timeline_objects(self):
        doc = {
            "timelineObjects": [
                {
                    "activitySegment": {
                        "startLocation": {"latitudeE7": 513400000, "longitudeE7": 123700000},
                        "endLocation": {"latitudeE7": 513500000, "longitudeE7": 123800000},
                        "duration": {
                            "startTimestamp": "2026-05-03T08:00:00.000Z",
                            "endTimestamp": "2026-05-03T08:30:00.000Z",
                        },
                        "distance": 5000,
                        "activityType": "CYCLING",
                        "waypoints": [
                            {"latitudeE7": 513400000, "longitudeE7": 123700000},
                            {"latitudeE7": 513450000, "longitudeE7": 123750000},
                        ],
                    }
                },
                {
                    "placeVisit": {
                        "location": {"latitudeE7": 513500000, "longitudeE7": 123800000}
                    }
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026_MAY.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            result = parse_timeline_file(path)
        self.assertEqual(result.source_format, "legacy-timelineObjects")
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0]["reported_distance_km"], 5.0)
        # startLocation duplicates the first waypoint at the same timestamp.
        self.assertEqual(len(result.candidates[0]["points"]), 3)

    def test_unrelated_activity_endpoints_do_not_corrupt_path(self):
        doc = {
            "semanticSegments": [
                {
                    "startTime": "2026-05-04T08:00:00.000+02:00",
                    "endTime": "2026-05-04T08:40:00.000+02:00",
                    "timelinePath": [
                        {"point": _pt(51.340, 12.370), "time": "2026-05-04T08:00:00.000+02:00"},
                        {"point": _pt(51.350, 12.380), "time": "2026-05-04T08:20:00.000+02:00"},
                        {"point": _pt(51.360, 12.390), "time": "2026-05-04T08:40:00.000+02:00"},
                    ],
                },
                {
                    "startTime": "2026-05-04T08:00:00.000+02:00",
                    "endTime": "2026-05-04T08:40:00.000+02:00",
                    "activity": {
                        # Both endpoints are far away from the actual path.
                        "start": {"latLng": _pt(51.20, 12.20)},
                        "end": {"latLng": _pt(51.22, 12.22)},
                        "distanceMeters": 100.0,
                        "topCandidate": {"type": "CYCLING"},
                    },
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Timeline.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            result = parse_timeline_file(path)
        self.assertEqual(len(result.candidates), 1)
        candidate = result.candidates[0]
        self.assertEqual(len(candidate["points"]), 3)
        self.assertLess(candidate["geometry_distance_km"], 3.0)

    def test_cycling_segments_are_not_merged_across_walking(self):
        doc = {
            "semanticSegments": [
                {
                    "startTime": "2026-05-05T08:00:00.000+02:00",
                    "endTime": "2026-05-05T08:10:00.000+02:00",
                    "activity": {
                        "start": {"latLng": _pt(51.340, 12.370)},
                        "end": {"latLng": _pt(51.345, 12.375)},
                        "topCandidate": {"type": "CYCLING"},
                    },
                },
                {
                    "startTime": "2026-05-05T08:12:00.000+02:00",
                    "endTime": "2026-05-05T08:20:00.000+02:00",
                    "activity": {
                        "start": {"latLng": _pt(51.345, 12.375)},
                        "end": {"latLng": _pt(51.350, 12.380)},
                        "topCandidate": {"type": "WALKING"},
                    },
                },
                {
                    "startTime": "2026-05-05T08:22:00.000+02:00",
                    "endTime": "2026-05-05T08:32:00.000+02:00",
                    "activity": {
                        "start": {"latLng": _pt(51.345, 12.375)},
                        "end": {"latLng": _pt(51.350, 12.380)},
                        "topCandidate": {"type": "CYCLING"},
                    },
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Timeline.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            result = parse_timeline_file(path, max_stop_s=3600)
        self.assertEqual(len(result.candidates), 2)

    def test_import_stages_only_requested_year(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            path = repo / "imports" / "Timeline.json"
            path.parent.mkdir(parents=True)
            doc = semantic_export()
            # Add one 2025 ride that must be filtered out.
            doc["semanticSegments"].append(
                {
                    "startTime": "2025-05-01T10:00:00.000+02:00",
                    "endTime": "2025-05-01T10:20:00.000+02:00",
                    "activity": {
                        "start": {"latLng": _pt(51.2, 12.2)},
                        "end": {"latLng": _pt(51.21, 12.21)},
                        "topCandidate": {"type": "CYCLING"},
                    },
                }
            )
            path.write_text(json.dumps(doc), encoding="utf-8")
            result = import_timeline(repo, [path], year=2026)
            staged = json.loads(Path(result["out_path"]).read_text(encoding="utf-8"))
        self.assertEqual(result["candidates"], 2)
        self.assertEqual(len(staged["candidates"]), 2)
        self.assertTrue(all(c["start"].startswith("2026-") for c in staged["candidates"]))


if __name__ == "__main__":
    unittest.main()
