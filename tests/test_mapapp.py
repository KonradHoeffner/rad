from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from rad.geo import TrackPoint, write_gpx
from rad.mapapp import build_map_data, create_map_server
from support import make_repo


def _write_ride(root: Path, year: int, aid: str, start: str, points: list[TrackPoint]) -> None:
    year_dir = root / "activities" / str(year)
    track = year_dir / "tracks" / f"{aid}.gpx"
    write_gpx(track, points, name=aid)
    activity = {
        "schema": 1,
        "id": aid,
        "source": "strava",
        "source_id": aid,
        "name": None,
        "activity_type": "Ride",
        "start": start,
        "end": start,
        "bike": "rose",
        "bike_source": "strava_gear",
        "route": {"file": f"tracks/{aid}.gpx", "quality": "recorded", "confidence": "high"},
        "metrics": {
            "distance_km": 1.2,
            "moving_time_s": 300,
            "elapsed_time_s": 300,
            "elevation_gain_m": None,
            "avg_speed_kmh": 14.4,
            "speed_quality": "measured",
        },
    }
    year_dir.mkdir(parents=True, exist_ok=True)
    (year_dir / f"{aid}.yaml").write_text(
        yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
    )


class MapAppTests(unittest.TestCase):
    def test_build_map_data_filters_year_and_samples_heat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            when = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            points = [
                TrackPoint(51.340, 12.370, time=when),
                TrackPoint(51.341, 12.370, time=when),
                TrackPoint(51.342, 12.370, time=when),
            ]
            _write_ride(root, 2026, "2026-05-02T0800-strava-1", "2026-05-02T10:00:00+02:00", points)
            _write_ride(root, 2025, "2025-05-02T0800-strava-2", "2025-05-02T10:00:00+02:00", points)

            all_data = build_map_data(root, year=None, heat_spacing_m=50.0)
            one_year = build_map_data(root, year=2026, heat_spacing_m=50.0)

        self.assertEqual(all_data["summary"]["rides"], 2)
        self.assertEqual(one_year["summary"]["rides"], 1)
        feature = one_year["rides"]["features"][0]
        self.assertEqual(feature["properties"]["bike"], "rose")
        self.assertEqual(feature["geometry"]["type"], "LineString")
        self.assertGreaterEqual(len(feature["geometry"]["coordinates"]), 2)
        self.assertGreater(one_year["summary"]["heat_points"], 0)
        self.assertEqual(len(one_year["heat"]), one_year["summary"]["heat_points"])

    def test_build_map_data_splits_teleport_into_multilinestring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            t0 = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            points = [
                TrackPoint(51.3400, 12.3700, time=t0),
                TrackPoint(51.3401, 12.3700, time=t0 + timedelta(seconds=10)),
                TrackPoint(51.3600, 12.3700, time=t0 + timedelta(seconds=20)),
                TrackPoint(51.3601, 12.3700, time=t0 + timedelta(seconds=30)),
            ]
            _write_ride(
                root,
                2026,
                "2026-05-02T0800-strava-1",
                "2026-05-02T10:00:00+02:00",
                points,
            )
            data = build_map_data(root, year=2026, heat_spacing_m=20.0)

        feature = data["rides"]["features"][0]
        self.assertEqual(feature["geometry"]["type"], "MultiLineString")
        self.assertEqual(len(feature["geometry"]["coordinates"]), 2)
        self.assertTrue(all(len(line) >= 2 for line in feature["geometry"]["coordinates"]))
        self.assertTrue(
            all(
                not (51.341 < point[0] < 51.359)
                for point in data["heat"]
            )
        )

    def test_local_server_serves_page_and_map_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            when = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            _write_ride(
                root,
                2026,
                "2026-05-02T0800-strava-1",
                "2026-05-02T10:00:00+02:00",
                [TrackPoint(51.340, 12.370, time=when), TrackPoint(51.341, 12.375, time=when)],
            )
            server = create_map_server(root, year=2026, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                host, port = server.server_address[:2]
                with urllib.request.urlopen(f"http://{host}:{port}/", timeout=5) as response:
                    html = response.read().decode("utf-8")
                with urllib.request.urlopen(
                    f"http://{host}:{port}/api/map-data.json", timeout=5
                ) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

        self.assertIn("ride heatmap", html)
        self.assertIn("leaflet.heat", html)
        self.assertEqual(payload["summary"]["rides"], 1)
        self.assertEqual(payload["rides"]["features"][0]["properties"]["date"], "2026-05-02")


if __name__ == "__main__":
    unittest.main()
