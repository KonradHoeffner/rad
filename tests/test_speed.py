from __future__ import annotations

import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from rad.geo import TrackPoint, write_gpx
from rad.speed import (
    COSPUDENER_LAT,
    COSPUDENER_LON,
    GEAR_CONFIGS,
    build_histogram,
    classify_speed,
    collect_speed_data,
    coverage_stats,
    distance_within_radius_km,
    extract_cospudener_laps,
    gap_intervals,
    gear_speed_ranges,
    is_solo_cospudener,
    merge_intervals,
    render_speed_html,
    riding_motion_from_points,
    speed_from_metrics,
    write_speed_page,
)
from support import make_repo


def _write_simple_ride(
    root: Path,
    year: int,
    aid: str,
    *,
    bike: str,
    source: str,
    distance_km: float,
    moving_time_s: float,
) -> None:
    year_dir = root / "activities" / str(year)
    year_dir.mkdir(parents=True, exist_ok=True)
    activity = {
        "schema": 1,
        "id": aid,
        "source": source,
        "source_id": aid,
        "name": None,
        "activity_type": "Ride",
        "start": f"{year}-06-01T10:00:00+02:00",
        "end": f"{year}-06-01T11:00:00+02:00",
        "bike": bike,
        "bike_source": "manual" if bike != "unknown" else "unknown",
        "metrics": {
            "distance_km": distance_km,
            "moving_time_s": moving_time_s,
            "elapsed_time_s": moving_time_s,
        },
    }
    (year_dir / f"{aid}.yaml").write_text(
        yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
    )


class SpeedTests(unittest.TestCase):
    def test_speed_formula(self):
        self.assertEqual(speed_from_metrics(20.0, 3600), 20.0)
        self.assertEqual(speed_from_metrics(1.0, 300), 12.0)
        self.assertIsNone(speed_from_metrics(0.0, 300))
        self.assertIsNone(speed_from_metrics(10.0, 0))

    def test_gear_speed_ranges_are_consistent(self):
        config = next(item for item in GEAR_CONFIGS if item["id"] == "grx-10-45")
        ranges = gear_speed_ranges(config)
        self.assertEqual(len(ranges), 12)
        # Smallest gear: 40T / 45T with 2.20 m circumference.
        lowest = ranges[0]
        self.assertAlmostEqual(lowest["development_m"], 40 / 45 * 2.20, places=6)
        self.assertAlmostEqual(lowest["min_kmh"], lowest["development_m"] * 80 * 60 / 1000)
        self.assertAlmostEqual(lowest["max_kmh"], lowest["development_m"] * 90 * 60 / 1000)

        nexus16 = next(item for item in GEAR_CONFIGS if item["id"] == "nexus-16")
        nexus18 = next(item for item in GEAR_CONFIGS if item["id"] == "nexus-18")
        ranges16 = gear_speed_ranges(nexus16)
        ranges18 = gear_speed_ranges(nexus18)
        self.assertEqual(len(ranges16), 8)
        self.assertEqual(len(ranges18), 8)
        self.assertAlmostEqual(ranges16[0]["ratio"], 38 / 16 * 0.527)
        self.assertAlmostEqual(ranges18[0]["ratio"], 38 / 18 * 0.527)
        self.assertTrue(ranges16[4]["direct"])
        self.assertEqual(ranges16[4]["gear"], "Gang 5")
        # The 18T cog shifts every gear to a lower speed.
        for low16, low18 in zip(ranges16, ranges18):
            self.assertGreater(low16["min_kmh"], low18["min_kmh"])

        nexus3 = next(item for item in GEAR_CONFIGS if item["id"] == "nexus3-18")
        ranges3 = gear_speed_ranges(nexus3)
        self.assertEqual([item["gear"] for item in ranges3], ["Gang 1", "Gang 2", "Gang 3"])
        self.assertEqual([item["direct"] for item in ranges3], [False, True, False])
        self.assertAlmostEqual(ranges3[0]["ratio"], 38 / 18 * 0.733)

    def test_merge_gaps_and_coverage_classification(self):
        merged = merge_intervals([(10, 20), (18, 24), (30, 35)])
        self.assertEqual(merged, [(10, 24), (30, 35)])
        self.assertEqual(gap_intervals(merged), [(24, 30)])
        self.assertEqual(classify_speed(15, merged, 10, 35), "covered")
        self.assertEqual(classify_speed(27, merged, 10, 35), "between")
        self.assertEqual(classify_speed(5, merged, 10, 35), "outside")
        self.assertEqual(classify_speed(40, merged, 10, 35), "outside")

        config = next(item for item in GEAR_CONFIGS if item["id"] == "nexus-16")
        stats = coverage_stats(config, [5.0, 15.0, 25.0, 100.0])
        self.assertEqual(stats["n"], 4)
        self.assertEqual(sum(stats["counts"].values()), 4)
        self.assertAlmostEqual(sum(stats["percentages"].values()), 100.0)

    def test_cospudener_distance_and_solo_filter(self):
        near = [
            TrackPoint(COSPUDENER_LAT, COSPUDENER_LON),
            TrackPoint(COSPUDENER_LAT + 0.001, COSPUDENER_LON),
        ]
        far = [TrackPoint(51.34, 12.37), TrackPoint(51.341, 12.371)]
        self.assertGreater(distance_within_radius_km(near), 0.05)
        self.assertEqual(distance_within_radius_km(far), 0.0)
        self.assertTrue(is_solo_cospudener({"speed_kmh": 20.0, "cospudener_near_km": 8.0}))
        self.assertFalse(is_solo_cospudener({"speed_kmh": 19.9, "cospudener_near_km": 8.0}))
        self.assertFalse(is_solo_cospudener({"speed_kmh": 20.0, "cospudener_near_km": 7.9}))

    def test_extract_cospudener_laps_isolates_full_loop(self):
        center_lat, center_lon = COSPUDENER_LAT, COSPUDENER_LON
        lat_radius, lon_radius = 0.016, 0.024
        start = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
        points = []
        step_count = 180
        for index in range(step_count + 1):
            theta = math.pi / 2 + 2 * math.pi * index / step_count
            points.append(
                TrackPoint(
                    center_lat + lat_radius * math.sin(theta),
                    center_lon + lon_radius * math.cos(theta),
                    time=start + timedelta(seconds=index * 7.2),
                )
            )
        laps = extract_cospudener_laps(
            points,
            anchor_lat=center_lat + lat_radius,
            anchor_lon=center_lon,
            anchor_radius_m=100.0,
            center_lat=center_lat,
            center_lon=center_lon,
            max_center_m=3000.0,
        )
        self.assertEqual(len(laps), 1)
        self.assertEqual(laps[0]["direction"], "CCW")
        self.assertAlmostEqual(laps[0]["speed_kmh"], 30.1, delta=0.1)
        self.assertGreater(laps[0]["distance_km"], 10.0)
        self.assertLess(laps[0]["moving_time_s"], 1300.0)

    def test_page_contains_histogram_gearing_and_between_gear_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            _write_simple_ride(
                root, 2026, "2026-06-01T1000-strava-1",
                bike="city", source="strava", distance_km=4.0, moving_time_s=1200,
            )
            _write_simple_ride(
                root, 2026, "2026-06-01T1100-strava-2",
                bike="road", source="strava", distance_km=20.0, moving_time_s=3600,
            )
            data = collect_speed_data(root)
            self.assertEqual(data["n"], 2)
            self.assertEqual(data["bikes"]["city"], 1)
            self.assertEqual(data["bikes"]["road"], 1)

            html = render_speed_html(data)
            for text in (
                "Tempo-Histogramm",
                "Shimano Nexus 3 (BBF Vaasa) · 38T / 18T",
                "Shimano Nexus 8 · 38T / 16T",
                "Shimano Nexus 8 · 38T / 18T",
                "Shimano GRX 820 · 40T / 10–45",
                "Shimano GRX 820 · 40T / 11–30",
                "Shimano GRX 820 · 40T / 11–34",
                "Zwischen Gängen",
                "Stunden pro 1 km/h",
                "Bewegungszeit in Stunden pro 1-km/h-Bin",
                "80–90 U/min",
                "Komfort-Geschwindigkeitsbereiche",
                "Direktgang (1:1, Planetensatz inaktiv, beste Effizienz)",
                "Direktgang: Gang 2",
                "Direktgang: Gang 5",
                "Cossi gegen Uhrzeiger proper (Ø ≥ 20 km/h)",
                "Cossi gegen Uhrzeiger proper",
                "13701058",
                "10.829 km",
                "51.28587",
                "12.34578",
                "Warm-up, Cool-down und Pausen außerhalb der Runde zählen nicht",
                "kein direkter Strava-Segment-Effort",
            ):
                self.assertIn(text, html)

            # The speed axis is repeated directly below the histogram and at the bottom.
            self.assertEqual(html.count("Geschwindigkeit (km/h)"), 4)
            # Rose tooltips name the actual selected gear (40/16) instead of the cassette range.
            self.assertIn("Shimano GRX 820 40/16:", html)
            self.assertIn("Shimano GRX 820 40/30:", html)
            self.assertIn("Shimano GRX 820 40/34:", html)
            self.assertNotIn("Shimano GRX 820 · 40T / 10–45 16T", html)
            result = write_speed_page(root, Path(tmp) / "speed.html")
            self.assertEqual(result["rides"], 2)
            self.assertTrue((Path(tmp) / "speed.html").is_file())


    def test_riding_motion_filter_fixes_slow_outliers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            year_dir = root / "activities" / "2026"
            year_dir.mkdir(parents=True, exist_ok=True)
            aid = "2026-06-01T1000-strava-slow"
            points = [
                TrackPoint(
                    51.30 + index * 0.00095,
                    12.37,
                    time=datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
                    + timedelta(seconds=index * 24),
                )
                for index in range(221)
            ]
            write_gpx(year_dir / "tracks" / f"{aid}.gpx", points)
            distance = 221 * 0.00095 * 111.195
            activity = {
                "schema": 1,
                "id": aid,
                "source": "strava",
                "source_id": aid,
                "name": "Slow multi-day recording",
                "activity_type": "Ride",
                "start": "2026-06-01T10:00:00+02:00",
                "end": "2026-06-01T20:00:00+02:00",
                "bike": "city",
                "bike_source": "manual",
                "metrics": {
                    "distance_km": distance,
                    "moving_time_s": 36000,
                    "elapsed_time_s": 36000,
                },
                "route": {
                    "file": f"tracks/{aid}.gpx",
                    "quality": "approximate",
                    "confidence": "low",
                },
            }
            (year_dir / f"{aid}.yaml").write_text(
                yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
            )
            motion = riding_motion_from_points(points)
            self.assertIsNotNone(motion)
            motion_km, motion_s = motion
            self.assertAlmostEqual(motion_km, distance, delta=0.5)
            self.assertAlmostEqual(motion_s, 220 * 24, delta=1)

            data = collect_speed_data(root)
            self.assertEqual(data["slow_adjusted_rides"], 1)
            row = data["rows"][0]
            self.assertEqual(row["speed_source"], "gpx_riding")
            self.assertLess(row["raw_speed_kmh"], 3.0)
            self.assertGreater(row["speed_kmh"], 14.0)
            self.assertAlmostEqual(row["moving_time_s"], 220 * 24, delta=1)
            bins = build_histogram(data)
            slow_hours = sum(
                item["total_hours"] for item in bins if item["start"] <= 3.0
            )
            self.assertAlmostEqual(slow_hours, 0.0, places=6)

    def test_map_payload_contains_lap_playback_and_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            segment_path = Path(__file__).resolve().parents[1] / "data" / "cospudener-segment.json"
            segment = json.loads(segment_path.read_text(encoding="utf-8"))
            start = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
            points = [
                TrackPoint(
                    float(lat),
                    float(lon),
                    time=start + timedelta(seconds=index * 3.2),
                )
                for index, (lat, lon) in enumerate(segment["points"])
            ]
            aid = "2026-06-01T1000-strava-lap"
            _write_simple_ride(
                root, 2026, aid,
                bike="city", source="strava",
                distance_km=10.829, moving_time_s=1360,
            )
            year_dir = root / "activities" / "2026"
            (year_dir / f"{aid}.yaml").write_text(
                yaml.safe_dump(
                    {
                        "schema": 1,
                        "id": aid,
                        "source": "strava",
                        "source_id": aid,
                        "name": "Lake lap",
                        "activity_type": "Ride",
                        "start": "2026-06-01T10:00:00+02:00",
                        "end": "2026-06-01T10:30:00+02:00",
                        "bike": "city",
                        "bike_source": "manual",
                        "metrics": {
                            "distance_km": 10.829,
                            "moving_time_s": 1360,
                            "elapsed_time_s": 1800,
                        },
                        "route": {
                            "file": f"tracks/{aid}.gpx",
                            "quality": "recorded",
                            "confidence": "high",
                        },
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            write_gpx(year_dir / "tracks" / f"{aid}.gpx", points)
            data = collect_speed_data(root)
            self.assertEqual(len(data["map_laps"]), 1)
            lap = data["map_laps"][0]
            self.assertEqual(lap["bike"], "city")
            self.assertGreater(len(lap["samples"]), 100)
            self.assertGreater(lap["duration_s"], 1000)
            result = write_speed_page(root, Path(tmp) / "site" / "speed.html")
            map_path = Path(tmp) / "site" / "data" / "speed-map.json"
            self.assertEqual(Path(result["map_path"]), map_path)
            payload = json.loads(map_path.read_text(encoding="utf-8"))
            self.assertGreater(len(payload["segment"]["points"]), 100)
            self.assertEqual(len(payload["laps"]), 1)
            self.assertEqual(payload["cadence_min_rpm"], 80)
            self.assertEqual(payload["cadence_max_rpm"], 90)
            config_ids = {item["id"] for item in payload["configs"]}
            self.assertIn("nexus-16", config_ids)
            self.assertIn("grx-10-45", config_ids)
            self.assertTrue(
                any(gear.get("direct") for item in payload["configs"] for gear in item["ranges"])
            )
            html = result["path"] and Path(result["path"]).read_text(encoding="utf-8")
            for marker in (
                'id="segment-map"',
                'id="lap-select"',
                'id="play-button"',
                'id="lap-progress"',
                'id="gear-status"',
                "leaflet@1.9.4",
                "data/speed-map.json",
                "komfortabel (80–90 U/min)",
                "zwischen den Gängen",
            ):
                self.assertIn(marker, html)


if __name__ == "__main__":
    unittest.main()
