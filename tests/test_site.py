from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from rad.geo import TrackPoint, write_gpx
from rad.site import build_site
from support import make_repo


def _write_ride(
    root: Path,
    year: int,
    aid: str,
    points: list[TrackPoint],
    *,
    bike: str = "rose",
    bike_source: str | None = None,
    start_day: str | None = None,
    distance_km: float = 1.2,
) -> None:
    year_dir = root / "activities" / str(year)
    track = year_dir / "tracks" / f"{aid}.gpx"
    write_gpx(track, points, name=aid)
    day = start_day or f"{year}-05-02"
    activity = {
        "schema": 1,
        "id": aid,
        "source": "strava",
        "source_id": aid,
        "name": None,
        "activity_type": "Ride",
        "start": f"{day}T10:00:00+02:00",
        "end": f"{day}T11:00:00+02:00",
        "bike": bike,
        "bike_source": bike_source or ("manual" if bike != "unknown" else "unknown"),
        "route": {"file": f"tracks/{aid}.gpx", "quality": "recorded", "confidence": "high"},
        "metrics": {
            "distance_km": distance_km,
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


class SiteTests(unittest.TestCase):
    def test_build_site_includes_landing_map_and_reports_without_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            when = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            _write_ride(
                root,
                2026,
                "2026-05-02T1000-strava-1",
                [TrackPoint(51.340, 12.370, time=when), TrackPoint(51.341, 12.375, time=when)],
            )
            (root / "data").mkdir(parents=True, exist_ok=True)
            (root / "data" / "school-route.json").write_text(
                json.dumps(
                    {
                        "name": "Schulweg: Home → Werner-Vogel-Schulzentrum",
                        "length_km": 0.3,
                        "points": [
                            [51.3306, 12.4085],
                            [51.3280, 12.4040],
                            [51.3250, 12.4000],
                            [51.3220, 12.3990],
                        ],
                    }
                ),
                encoding="utf-8",
            )
            reports = root / "reports"
            (reports / "clusters" / "2026-all").mkdir(parents=True)
            (reports / "video").mkdir(parents=True)
            (reports / "2026.md").write_text("# Bericht 2026\n\nText.\n", encoding="utf-8")
            (reports / "plot.png").write_bytes(b"png")
            (reports / "clusters" / "2026-all" / "summary.md").write_text(
                "# Summary\n\n![Plot](../../plot.png)\n", encoding="utf-8"
            )
            (reports / "clusters" / "gallery.html").write_text(
                "<!doctype html><title>Gallery</title>", encoding="utf-8"
            )
            (reports / "video" / "draft.mp4").write_bytes(b"video")

            out = Path(tmp) / "site"
            result = build_site(root, out)

            index = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("1 Fahrten", index)
            self.assertIn("1,2 km", index)
            self.assertIn("report.html?path=reports/2026.md", index)
            self.assertIn("reports/clusters/gallery.html", index)
            self.assertIn("report.html?path=reports/clusters/2026-all/summary.md", index)
            self.assertIn('href="speed.html"', index)
            self.assertIn("Tempo &amp; Übersetzung", index)
            self.assertTrue((out / "speed.html").is_file())
            speed_html = (out / "speed.html").read_text(encoding="utf-8")
            self.assertIn("Tempo-Histogramm", speed_html)
            self.assertIn("Shimano Nexus 8", speed_html)
            self.assertIn("Shimano GRX 820", speed_html)
            self.assertEqual(result["speed_rides"], 1)
            self.assertIn('href="game.html"', index)
            self.assertTrue((out / "game.html").is_file())
            game_html = (out / "game.html").read_text(encoding="utf-8")
            self.assertIn("Cossi-Rennen 3D", game_html)
            self.assertIn("WHEELBASE_M", game_html)
            self.assertIn("GRIP_GRASS", game_html)
            self.assertIn("hud-lean", game_html)
            self.assertIn("mode-select", game_html)
            self.assertIn("Zweispieler-Splitscreen", game_html)
            self.assertIn("hud-p2", game_html)
            self.assertIn("Numpad8", game_html)
            self.assertIn("Numpad4", game_html)
            self.assertIn("game-gl", game_html)
            self.assertIn("data/speed-map.json", game_html)
            self.assertIn("ROSE_PALETTE", game_html)
            self.assertIn("RABENEICK_PALETTE", game_html)
            self.assertIn("aiOpponents", game_html)
            self.assertIn("initSatellite", game_html)
            self.assertIn("renderGroundViewport", game_html)
            for marker in (
                "Völkerschlachtdenkmal", "Messe-M", "Pier 1", "Belantis-Pyramide",
                "Kraftwerk", "Aussichtsturm", "inWater", "climbing", "SWIM_SIDE_SPEED",
                "drawBox3D", "cityBuildings", "trafficLights", "sideStreets", "bridges",
                "bridgeSpecs", "tram", "pedestrian", "Zebrastreifen", "Radwege",
                "crashed", "Numpad5", "brake", "terrainHeight",
                "terrainElevation", "groundHeightTexture",
                "drawPolyBuilding", "osmBuildings", "drawOsmGround",
                "drawOsmRails", "OpenStreetMap",
            ):
                self.assertIn(marker, game_html)
            game_data = json.loads((out / "data" / "cossi-game.json").read_text(encoding="utf-8"))
            self.assertIn("points", game_data)
            self.assertIn("length_km", game_data)
            self.assertIn("terrain", game_data)
            self.assertIn("landmark_elevations", game_data)
            self.assertIn("osm", game_data)
            if game_data.get("terrain"):
                self.assertEqual(game_data["terrain"]["cols"], 49)
                self.assertEqual(game_data["terrain"]["rows"], 49)
                self.assertEqual(len(game_data["terrain"]["elevations"]), 49)
            self.assertEqual(result["game_points"], len(game_data["points"]))
            self.assertIn('href="school.html"', index)
            self.assertTrue((out / "school.html").is_file())
            school_html = (out / "school.html").read_text(encoding="utf-8")
            self.assertIn("Schulweg-Rennen 3D", school_html)
            self.assertIn("Schulweg geschafft", school_html)
            self.assertIn("WHEELBASE_M", school_html)
            self.assertIn("GRIP_GRASS", school_html)
            self.assertIn("hud-lean", school_html)
            self.assertIn("mode-select", school_html)
            self.assertIn("Zweispieler-Splitscreen", school_html)
            self.assertIn("hud-p2", school_html)
            self.assertIn("Numpad8", school_html)
            self.assertIn("Numpad4", school_html)
            self.assertIn("data/school-game.json", school_html)
            self.assertIn("game-gl", school_html)
            self.assertIn("initSatellite", school_html)
            self.assertIn("renderGroundViewport", school_html)
            for marker in (
                "Völkerschlachtdenkmal", "Messe-M", "cityBuildings", "trafficLights",
                "sideStreets", "bridges", "tram", "pedestrian", "Zebrastreifen",
                "Radwege", "Schienen", "crashed", "Numpad5", "terrainHeight",
                "drawPolyBuilding", "osmBuildings", "drawOsmGround",
                "drawOsmRails", "OpenStreetMap",
            ):
                self.assertIn(marker, school_html)
            school_data = json.loads(
                (out / "data" / "school-game.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(school_data["points"]), 4)
            self.assertAlmostEqual(school_data["length_km"], 0.3)
            self.assertIn("terrain", school_data)
            self.assertIn("landmark_elevations", school_data)
            self.assertIn("osm", school_data)
            self.assertEqual(result["school_game_points"], len(school_data["points"]))

            map_html = (out / "map.html").read_text(encoding="utf-8")
            self.assertIn('fetch("data/map-data.json")', map_html)
            self.assertIn('href="index.html"', map_html)
            payload = json.loads((out / "data" / "map-data.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["rides"], 1)
            self.assertEqual(payload["rides"]["features"][0]["properties"]["bike"], "rose")

            self.assertIn("marked", (out / "report.html").read_text(encoding="utf-8"))
            self.assertTrue((out / "reports" / "2026.md").is_file())
            self.assertTrue((out / "reports" / "plot.png").is_file())
            self.assertTrue((out / "reports" / "clusters" / "gallery.html").is_file())
            self.assertTrue((out / "reports" / "clusters" / "2026-all" / "summary.md").is_file())
            self.assertFalse((out / "reports" / "video").exists())
            self.assertTrue((out / ".nojekyll").is_file())
            self.assertEqual(result["rides"], 1)
            self.assertEqual(result["reports"], 2)

    def test_build_site_dashboard_shows_active_bikes_maintenance_and_chain_km(self):
        with tempfile.TemporaryDirectory() as tmp:
            bikes = {
                "bikes": {
                    "active": {
                        "name": "Active Bike",
                        "type": "gravel",
                        "active_from": "2026-01-01",
                        "active_until": None,
                        "maintenance": {
                            "last_waxed": "2026-05-01",
                            "chain_installed": "2026-04-01",
                        },
                    },
                    "retired": {
                        "name": "Retired Bike",
                        "active_until": "2026-04-30",
                    },
                    "future": {
                        "name": "Future Bike",
                        "active_from": "2026-06-01",
                    },
                },
                "rules": [],
            }
            root = make_repo(Path(tmp) / "repo", bikes)
            points = [TrackPoint(51.340, 12.370), TrackPoint(51.341, 12.375)]
            _write_ride(
                root, 2026, "2026-03-01T1000-strava-1", points,
                bike="active", start_day="2026-03-01", distance_km=8.0,
            )
            _write_ride(
                root, 2026, "2026-04-15T1000-strava-2", points,
                bike="active", start_day="2026-04-15", distance_km=3.0,
            )
            _write_ride(
                root, 2026, "2026-05-02T1000-strava-3", points,
                bike="active", start_day="2026-05-02", distance_km=1.2,
            )
            _write_ride(
                root, 2026, "2026-01-01T1000-strava-4", points,
                bike="retired", start_day="2026-01-01", distance_km=5.0,
            )
            _write_ride(
                root, 2026, "2026-06-01T1000-strava-5", points,
                bike="future", start_day="2026-06-01", distance_km=7.0,
            )
            out = Path(tmp) / "site"
            result = build_site(root, out, as_of=date(2026, 5, 2))
            index = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("Active Bike", index)
            self.assertNotIn("Retired Bike", index)
            self.assertNotIn("Future Bike", index)
            self.assertIn("12,2 km", index)
            self.assertIn("4,2 km", index)
            self.assertIn("1,2 km", index)
            self.assertIn("01.05.2026", index)
            self.assertIn("01.04.2026", index)
            self.assertIn("02.05.2026", index)
            self.assertEqual(result["active_bikes"], 1)

    def test_build_site_counts_estimated_unknown_bikes_in_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            bikes = {
                "bikes": {
                    "active": {
                        "name": "Active Bike",
                        "type": "gravel",
                        "active_from": "2026-01-01",
                        "active_until": None,
                        "maintenance": {
                            "last_waxed": "2026-04-15",
                        },
                    },
                    "city": {"name": "City Bike", "type": "city"},
                },
                "default_bike": "active",
                "rules": [],
            }
            root = make_repo(Path(tmp) / "repo", bikes)
            points = [TrackPoint(51.340, 12.370), TrackPoint(51.341, 12.375)]
            _write_ride(
                root, 2026, "2026-04-01T1000-strava-1", points,
                bike="active", start_day="2026-04-01", distance_km=10.0,
            )
            _write_ride(
                root, 2026, "2026-04-20T1000-strava-2", points,
                bike="active", start_day="2026-04-20", distance_km=2.0,
            )
            _write_ride(
                root, 2026, "2026-04-21T1000-strava-3", points,
                bike="unknown", bike_source="unknown",
                start_day="2026-04-21", distance_km=3.0,
            )
            _write_ride(
                root, 2026, "2026-04-22T1000-timeline-4", points,
                bike="unknown", bike_source="unknown",
                start_day="2026-04-22", distance_km=1.0,
            )
            # Make timeline ride identifiable as Google Timeline.
            path = root / "activities" / "2026" / "2026-04-22T1000-timeline-4.yaml"
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            data["source"] = "timeline"
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

            out = Path(tmp) / "site"
            build_site(root, out, as_of=date(2026, 5, 2))
            index = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("Active Bike", index)
            self.assertIn("15,0 km", index)
            self.assertIn("3 Fahrten", index)
            self.assertIn("5,0 km", index)
            self.assertIn("Schätzung", index)

    def test_build_site_refuses_repository_root_as_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            with self.assertRaises(ValueError):
                build_site(root, root)


if __name__ == "__main__":
    unittest.main()
