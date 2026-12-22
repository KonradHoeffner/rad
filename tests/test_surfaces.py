from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.geo import TrackPoint, write_gpx
from rad.model import save_activity
from rad.surfaces import (
    analyze_surfaces,
    build_trace_payload,
    downsample_track,
    normalize_edges,
    surface_group,
)
from support import make_repo


def _track(n: int = 12) -> list[TrackPoint]:
    t = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    return [
        TrackPoint(
            51.33 + i * 0.00018,
            12.40,
            ele=120.0,
            time=t + timedelta(seconds=i * 10),
        )
        for i in range(n)
    ]


def _bikes() -> dict:
    return {
        "bikes": {
            "rose": {"name": "Rose Backroad", "type": "gravel"},
            "city": {"name": "City bike", "type": "city"},
        },
        "rules": [],
    }


class SurfaceTests(unittest.TestCase):
    def test_downsample_and_payload(self):
        points = _track()
        kept = downsample_track(points, step_m=30.0)
        self.assertGreaterEqual(len(kept), 2)
        self.assertLess(len(kept), len(points))
        self.assertEqual(kept[0], points[0])
        self.assertEqual(kept[-1], points[-1])
        payload = build_trace_payload(kept)
        self.assertEqual(payload["costing"], "bicycle")
        self.assertEqual(payload["shape_match"], "map_snap")
        self.assertIn("edge.names", payload["filters"]["attributes"])
        self.assertEqual(payload["shape"][0]["lat"], round(points[0].lat, 7))

    def test_surface_groups_and_normalize_edges(self):
        self.assertEqual(surface_group("paved_smooth"), "paved")
        self.assertEqual(surface_group("compacted"), "compacted")
        self.assertEqual(surface_group("gravel"), "unpaved")
        self.assertEqual(surface_group("dirt"), "unpaved")
        self.assertEqual(surface_group("something-new"), "unknown")
        edges = normalize_edges(
            {
                "edges": [
                    {
                        "names": ["A Straße", "B 2"],
                        "surface": "paved_smooth",
                        "length": 0.75,
                        "way_id": 1,
                    },
                    {"surface": "gravel", "length": 0.25, "way_id": 2},
                ]
            }
        )
        self.assertEqual(len(edges), 2)
        self.assertEqual(edges[0]["names"], ["A Straße", "B 2"])
        self.assertEqual(edges[0]["surface_group"], "paved")
        self.assertEqual(edges[1]["names"], [])
        self.assertEqual(edges[1]["surface_group"], "unpaved")

    def test_analyze_surfaces_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo", bikes=_bikes())
            calls = []
            response = {
                "edges": [
                    {
                        "names": ["Main Street"],
                        "surface": "paved_smooth",
                        "road_class": "secondary",
                        "use": "road",
                        "length": 0.6,
                        "way_id": 10,
                    },
                    {
                        "names": ["Main Street"],
                        "surface": "compacted",
                        "road_class": "service",
                        "use": "cycleway",
                        "length": 0.3,
                        "way_id": 11,
                    },
                    {
                        "names": [],
                        "surface": "gravel",
                        "road_class": "path",
                        "use": "path",
                        "length": 0.1,
                        "way_id": 12,
                    },
                ]
            }

            def fake_trace(base_url, payload, timeout):
                calls.append(payload)
                return response

            year_dir = repo / "activities" / "2026"
            for aid, bike, offset in (
                ("2026-05-01T0800-strava-1", "rose", 0),
                ("2026-05-02T0800-strava-2", "city", 2),
            ):
                gpx = f"tracks/{aid}.gpx"
                write_gpx(year_dir / gpx, _track())
                save_activity(
                    year_dir / f"{aid}.yaml",
                    {
                        "schema": 1,
                        "id": aid,
                        "source": "strava",
                        "source_id": aid[-1],
                        "name": "Ride",
                        "activity_type": "Ride",
                        "start": f"2026-05-0{1 + offset // 2}T08:00:00+02:00",
                        "end": f"2026-05-0{1 + offset // 2}T08:10:00+02:00",
                        "bike": bike,
                        "bike_source": "manual",
                        "route": {
                            "file": gpx,
                            "quality": "recorded",
                            "confidence": "high",
                        },
                        "metrics": {
                            "distance_km": 1.0,
                            "moving_time_s": 300,
                            "elapsed_time_s": 300,
                            "elevation_gain_m": None,
                            "avg_speed_kmh": 12.0,
                            "speed_quality": "measured",
                        },
                    },
                )
            out = repo / "reports" / "surfaces" / "2026-recorded"
            result = analyze_surfaces(
                repo,
                year=2026,
                cache_dir=repo / "work" / "surfaces",
                out_dir=out,
                trace_fn=fake_trace,
            )
            self.assertEqual(result["activities"], 2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(result["summary"]["gravel"]["rides"], 1)
            self.assertEqual(result["summary"]["city"]["rides"], 1)
            row = result["rows"][0]
            self.assertAlmostEqual(row["matched_km"], 1.0, places=3)
            self.assertAlmostEqual(row["off_paved_frac"], 0.4, places=3)
            with open(out / "surfaces.csv", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 2)
            with open(out / "streets.csv", encoding="utf-8") as fh:
                streets = {row["name"]: row for row in csv.DictReader(fh)}
            self.assertEqual(streets["Main Street"]["rides"], "2")
            self.assertIn("OSM surface enrichment", (out / "summary.md").read_text(encoding="utf-8"))

            # A second run should reuse the per-activity cache.
            result2 = analyze_surfaces(
                repo,
                year=2026,
                cache_dir=repo / "work" / "surfaces",
                out_dir=out,
                trace_fn=fake_trace,
            )
            self.assertEqual(result2["cache_hits"], 2)
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
