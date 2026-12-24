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
    HISTOGRAM_X_MAX_KMH,
    BBF_TIRE_WIDTH_MM,
    BBF_WHEEL_CIRCUMFERENCE_M,
    MOMENTARY_MAX_SPEED_KMH,
    MOMENTARY_MIN_SPEED_KMH,
    RABENEICK_TIRE_WIDTH_MM,
    RABENEICK_WHEEL_CIRCUMFERENCE_M,
    ROSE_32_NOMINAL_TIRE_WIDTH_MM,
    ROSE_32_REAL_TIRE_WIDTH_MM,
    ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M,
    ROSE_CURRENT_TIRE_WIDTH_MM,
    ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
    build_histogram,
    classify_speed,
    collect_speed_data,
    estimate_cycling_power_w,
    coverage_stats,
    distance_within_radius_km,
    extract_cospudener_laps,
    gap_intervals,
    gear_speed_ranges,
    is_solo_cospudener,
    merge_intervals,
    _hgt_elevation_at,
    fill_missing_dem_elevations,
    momentary_speed_time,
    momentary_speed_time_without_crossings,
    render_speed_html,
    speed_from_metrics,
    wheel_circumference_m,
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
        # Smallest gear: 40T / 45T with the 44 mm Rose tire circumference.
        lowest = ranges[0]
        self.assertAlmostEqual(
            lowest["development_m"],
            40 / 45 * ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
            places=6,
        )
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

    def test_tire_width_wheel_circumferences_and_gear_configs(self):
        self.assertEqual(RABENEICK_TIRE_WIDTH_MM, 47)
        self.assertEqual(BBF_TIRE_WIDTH_MM, 40)
        self.assertEqual(ROSE_CURRENT_TIRE_WIDTH_MM, 44)
        self.assertEqual(ROSE_32_NOMINAL_TIRE_WIDTH_MM, 32)
        self.assertEqual(ROSE_32_REAL_TIRE_WIDTH_MM, 35)
        for width, circumference in (
            (47, RABENEICK_WHEEL_CIRCUMFERENCE_M),
            (40, BBF_WHEEL_CIRCUMFERENCE_M),
            (44, ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M),
            (35, ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M),
        ):
            self.assertAlmostEqual(
                circumference,
                wheel_circumference_m(width),
                places=9,
            )
        by_id = {item["id"]: item for item in GEAR_CONFIGS}
        self.assertEqual(by_id["nexus3-18"]["tire_width_mm"], 40)
        self.assertEqual(by_id["nexus-16"]["tire_width_mm"], 47)
        self.assertEqual(by_id["nexus-18"]["tire_width_mm"], 47)
        self.assertEqual(by_id["grx-10-45"]["tire_width_mm"], 44)
        for config_id in ("grx-11-30", "grx-11-34"):
            self.assertEqual(by_id[config_id]["tire_width_mm"], 35)
            self.assertEqual(by_id[config_id]["tire_width_nominal_mm"], 32)
            self.assertAlmostEqual(
                by_id[config_id]["wheel_m"],
                wheel_circumference_m(35),
                places=9,
            )
        # Wider 47 mm Rabeneick tire rolls further per wheel turn than 40 mm BBF.
        self.assertGreater(
            RABENEICK_WHEEL_CIRCUMFERENCE_M,
            BBF_WHEEL_CIRCUMFERENCE_M,
        )
        # 35 mm real tire is smaller than current 44 mm Rose tire.
        self.assertLess(
            ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M,
            ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
        )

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

    def test_momentary_speed_without_crossings_removes_stop_and_ramp(self):
        start = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)

        def add_edge(points, lat, t, speed_kmh):
            # ~111.2 m per 0.001 deg latitude; 1 s edge distance = speed/3.6 m.
            step = speed_kmh / 3.6 / 111195.0
            points.append(TrackPoint(lat + step, 12.37, time=t + timedelta(seconds=1)))
            return lat + step, t + timedelta(seconds=1)

        points = [TrackPoint(51.30, 12.37, time=start)]
        lat, t = 51.30, start
        for speed in (20, 20, 10, 10, 1, 1, 1, 1, 1, 10, 10, 20, 20):
            lat, t = add_edge(points, lat, t, speed)

        raw, _ = momentary_speed_time(points)
        clean, edges, removed_s, stops = momentary_speed_time_without_crossings(points)
        self.assertEqual(stops, 1)
        self.assertEqual(edges, 4)
        self.assertAlmostEqual(removed_s, 9.0, delta=0.05)
        self.assertAlmostEqual(sum(raw.values()) - sum(clean.values()), removed_s, delta=0.05)
        self.assertAlmostEqual(sum(clean.values()), 4.0, delta=0.05)
        self.assertTrue(all(bucket * 0.1 >= 15.0 for bucket in clean))

        # A stop longer than the 300 s pause cap is not treated as a crossing stop.
        long_points = [TrackPoint(51.30, 12.37, time=start)]
        lat, t = 51.30, start
        for speed in (20, 20) + (1,) * 305 + (20, 20):
            lat, t = add_edge(long_points, lat, t, speed)
        _clean_long, _edges_long, _removed_long, long_stops = (
            momentary_speed_time_without_crossings(long_points)
        )
        self.assertEqual(long_stops, 0)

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
                "ohne Kreuzungsstopps",
                "ohne Kreuzungsstopps (inkl. Anfahren)",
                "Abbremsen/Rollen und Beschleunigen",
                "Leistungsschätzung",
                "Leistungsfilter",
                "Wirkungsgrad 85 %",
                "bzw. 97 % (Rose/Kettenschaltung",
                "beide gewachst",
                "200 W Schwellenleistung",
                "50 W",
                "Rollwiderstand",
                "Shimano Nexus 3 (BBF Vaasa) · 38T / 18T · 40 mm",
                "Shimano Nexus 8 · 38T / 16T · 47 mm",
                "Shimano Nexus 8 · 38T / 18T · 47 mm",
                "Shimano GRX 820 · 40T / 10–45 · 44 mm",
                "Shimano GRX 820 · 40T / 11–30 · 32 mm nominal (~35 mm real)",
                "Shimano GRX 820 · 40T / 11–34 · 32 mm nominal (~35 mm real)",
                "47 mm Reifen",
                "40 mm Reifen",
                "32 mm nominal",
                "35 mm real",
                "Zwischen Gängen",
                "Stunden pro 1 km/h",
                "Zeit in Stunden pro 1-km/h-Bin der Momentangeschwindigkeit",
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
                "Cossi gegen Uhrzeiger proper — alle Runden im Rennen",
                "starten gleichzeitig",
                "Violett-Tönen",
                "Rabeneick (Blau–Dunkelblau–Schwarz)",
                "Rennen starten",
                "⛶ Vollbild",
                "Vollbild beenden",
                "lap-fullscreen-button",
                "race-fullscreen-button",
                "requestFullscreen",
                "fullscreenchange",
                "invalidateSize",
                "section.panel:fullscreen",
                "ROSE_PALETTE",
                "RABENEICK_PALETTE",
            ):
                self.assertIn(text, html)

            # The speed axis is repeated directly below the histogram and at the bottom.
            self.assertEqual(html.count("Geschwindigkeit (km/h)"), 8)
            order = [
                html.index("Tempo-Histogramm und Gänge — alle Fahrten"),
                html.index("Tempo-Histogramm und Gänge — ohne Kreuzungsstopps"),
                html.index("Tempo-Histogramm und Gänge — Leistungsschätzung"),
                html.index("Cossi gegen Uhrzeiger proper — Runde auf der Karte abspielen"),
            ]
            self.assertEqual(order, sorted(order))
            self.assertLess(
                html.index("Cossi gegen Uhrzeiger proper — Runde auf der Karte abspielen"),
                html.index("Cossi gegen Uhrzeiger proper — alle Runden im Rennen"),
            )
            # Rose tooltips name the actual selected gear (40/16) instead of the cassette range.
            self.assertIn("Shimano GRX 820 40/16:", html)
            self.assertIn("Shimano GRX 820 40/30:", html)
            self.assertIn("Shimano GRX 820 40/34:", html)
            self.assertNotIn("Shimano GRX 820 · 40T / 10–45 16T", html)
            result = write_speed_page(root, Path(tmp) / "speed.html")
            self.assertEqual(result["rides"], 2)
            self.assertTrue((Path(tmp) / "speed.html").is_file())


    def test_power_estimation_depends_on_surface_slope_and_efficiency(self):
        base = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, slope=0.0
        )
        self.assertGreater(base, 20.0)
        uphill = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, slope=0.03
        )
        downhill = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, slope=-0.03
        )
        rough = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.015, slope=0.0
        )
        heavier = estimate_cycling_power_w(
            20.0, mass_kg=115.0, cda_m2=0.50, crr=0.005, slope=0.0
        )
        self.assertGreater(uphill, base)
        self.assertLess(downhill, base)
        self.assertGreater(rough, base)
        self.assertGreater(heavier, base)
        self.assertEqual(
            estimate_cycling_power_w(
                20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, slope=-0.2
            ),
            0.0,
        )
        city = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, efficiency=0.85
        )
        rose = estimate_cycling_power_w(
            20.0, mass_kg=95.0, cda_m2=0.50, crr=0.005, efficiency=0.97
        )
        self.assertGreater(city, rose)
        self.assertAlmostEqual(city / rose, 0.97 / 0.85, places=6)

    def test_momentary_speed_time_and_weighted_histogram(self):
        start = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)

        def straight(step_deg: float, seconds: float, edges: int = 10):
            result = []
            lat = 51.30
            t = start
            for _ in range(edges):
                result.append(TrackPoint(lat, 12.37, time=t))
                lat += step_deg
                t += timedelta(seconds=seconds)
            result.append(TrackPoint(lat, 12.37, time=t))
            return result

        # ~20 km/h: 0.00005 deg latitude is ~5.56 m, 1 s per edge.
        points = straight(0.00005, 1.0)
        motion, edges = momentary_speed_time(points)
        self.assertEqual(edges, 10)
        self.assertEqual(len(motion), 1)
        self.assertAlmostEqual(sum(motion.values()), 10.0, places=6)
        fast_bucket = next(iter(motion))
        self.assertAlmostEqual(fast_bucket * 0.1, 20.0, delta=0.2)

        # ~10 km/h: 0.000025 deg latitude is ~2.78 m per second.
        slow_points = straight(0.000025, 1.0)
        slow_motion, slow_edges = momentary_speed_time(slow_points)
        self.assertEqual(slow_edges, 10)
        self.assertEqual(len(slow_motion), 1)
        slow_bucket = next(iter(slow_motion))
        self.assertAlmostEqual(slow_bucket * 0.1, 10.0, delta=0.2)

        # Stationary edges and GPS jumps are excluded.
        stationary = [
            TrackPoint(51.30, 12.37, time=start),
            TrackPoint(51.30, 12.37, time=start + timedelta(seconds=30)),
        ]
        self.assertEqual(momentary_speed_time(stationary), ({}, 0))
        jump = [
            TrackPoint(51.30, 12.37, time=start),
            TrackPoint(51.40, 12.37, time=start + timedelta(seconds=1)),
        ]
        self.assertEqual(momentary_speed_time(jump), ({}, 0))
        self.assertGreaterEqual(MOMENTARY_MIN_SPEED_KMH, 1.0)
        self.assertLessEqual(MOMENTARY_MAX_SPEED_KMH, 80.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            year_dir = root / "activities" / "2026"
            year_dir.mkdir(parents=True, exist_ok=True)
            aid = "2026-06-01T1000-strava-momentary"
            write_gpx(year_dir / "tracks" / f"{aid}.gpx", points)
            activity = {
                "schema": 1,
                "id": aid,
                "source": "strava",
                "source_id": aid,
                "name": "Momentary test",
                "activity_type": "Ride",
                "start": "2026-06-01T10:00:00+02:00",
                "end": "2026-06-01T10:01:00+02:00",
                "bike": "city",
                "bike_source": "manual",
                "metrics": {
                    "distance_km": 0.056,
                    "moving_time_s": 10,
                    "elapsed_time_s": 10,
                },
                "route": {
                    "file": f"tracks/{aid}.gpx",
                    "quality": "recorded",
                    "confidence": "high",
                },
            }
            (year_dir / f"{aid}.yaml").write_text(
                yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
            )
            # Add another ride at the slow edge speed to test weighted bins.
            aid2 = "2026-06-01T1100-strava-momentary2"
            write_gpx(year_dir / "tracks" / f"{aid2}.gpx", slow_points)
            activity2 = dict(activity, id=aid2, source_id=aid2, metrics={
                "distance_km": 0.028,
                "moving_time_s": 10,
                "elapsed_time_s": 10,
            }, route={"file": f"tracks/{aid2}.gpx", "quality": "recorded", "confidence": "high"})
            (year_dir / f"{aid2}.yaml").write_text(
                yaml.safe_dump(activity2, sort_keys=False), encoding="utf-8"
            )
            data = collect_speed_data(root)
            self.assertEqual(data["fallback_rides"], 0)
            self.assertEqual(data["x_max"], HISTOGRAM_X_MAX_KMH)
            self.assertTrue(data["momentary"])
            row = next(item for item in data["rows"] if item["id"] == aid)
            self.assertEqual(row["speed_source"], "momentary")
            self.assertAlmostEqual(sum(row["speed_buckets"].values()), 10.0, delta=0.05)
            bins = build_histogram(data)
            total_hours = sum(item["total_hours"] for item in bins)
            self.assertAlmostEqual(total_hours, 20.0 / 3600.0, delta=1e-3)
            # Time-weighted coverage: coverage_stats accepts weights directly.
            config = next(item for item in GEAR_CONFIGS if item["id"] == "nexus-16")
            weighted = coverage_stats(config, [10, 20, 30, 40, 100], [1, 1, 1, 1, 1])
            self.assertEqual(weighted["n"], 5)
            self.assertAlmostEqual(weighted["hours"], 5 / 3600.0)

    def test_dem_elevation_fill_reads_cached_hgt_without_flat_side_effects(self):
        class ConstantTile:
            def __getitem__(self, index):
                return 120

        self.assertAlmostEqual(
            _hgt_elevation_at(ConstantTile(), 51, 12, 51.33, 12.37),
            120.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            no_tile = [
                TrackPoint(51.33, 12.37, time=datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc))
            ]
            filled, used = fill_missing_dem_elevations(no_tile, root)
            self.assertFalse(used)
            self.assertIsNone(filled[0].ele)
            existing = [
                TrackPoint(51.33, 12.37, ele=123.4, time=datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc))
            ]
            same, used_existing = fill_missing_dem_elevations(existing, root)
            self.assertFalse(used_existing)
            self.assertEqual(same[0].ele, 123.4)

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
                'id="cossi-race-panel"',
                'id="race-map"',
                'id="race-play-button"',
                'id="race-progress"',
                'id="race-active"',
                'id="race-finished"',
                'id="race-status"',
                'id="lap-fullscreen-button"',
                'id="race-fullscreen-button"',
                "leaflet@1.9.4",
                "data/speed-map.json",
                "komfortabel (80–90 U/min)",
                "zwischen den Gängen",
            ):
                self.assertIn(marker, html)


if __name__ == "__main__":
    unittest.main()
