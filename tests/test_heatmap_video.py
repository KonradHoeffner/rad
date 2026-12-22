from __future__ import annotations

import tempfile
import unittest
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from rad.heatmap_video import (
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LON,
    DEFAULT_ENCODER,
    DEFAULT_HEIGHT_KM,
    MapViewport,
    _day_coordinate,
    build_ffmpeg_command,
    default_poster_dimensions,
    default_poster_path,
    default_video_path,
    edge_anchor,
    load_edge_destinations,
    format_day,
    format_month_range,
    format_year_range,
    heat_decay,
    month_ticks,
    resolution_label,
    resolve_year_selection,
    route_edge_anchor,
    sample_route,
    zoom_for_dimensions,
)


@dataclass
class _Point:
    lat: float
    lon: float
    time: datetime | None = None


class HeatmapVideoHelperTests(unittest.TestCase):
    def test_day_coordinate_and_heat_decay(self):
        start = date(2026, 1, 1)
        moment = datetime(2026, 3, 29, 12, 0, tzinfo=timezone(timedelta(hours=2)))
        # Local wall-clock day 87 (Jan 31 + Feb 28 + Mar 28) plus half a day,
        # independent of the UTC offset / DST transition.
        self.assertAlmostEqual(_day_coordinate(moment, start), 87.5, places=6)
        self.assertEqual(heat_decay(10.0, 10.0, 45.0), 1.0)
        self.assertAlmostEqual(heat_decay(0.0, 45.0, 45.0), 0.5, places=9)
        with self.assertRaises(ValueError):
            heat_decay(0.0, 1.0, 0.0)

    def test_sample_route_spacing_and_timing(self):
        points = [_Point(51.0, 12.0), _Point(51.0018, 12.0)]
        samples = sample_route(points, start_day=5.0, duration_day=0.25, step_m=50.0)
        self.assertGreaterEqual(len(samples), 4)
        self.assertAlmostEqual(samples[0][2], 5.0)
        self.assertLessEqual(samples[-1][2], 5.25 + 1e-9)
        times = [item[2] for item in samples]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(item[0] >= 51.0 and item[1] == 12.0 for item in samples))

    def test_sample_route_does_not_interpolate_across_gps_jump(self):
        t0 = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
        points = [
            _Point(51.0000, 12.0, t0),
            _Point(51.0018, 12.0, t0 + timedelta(seconds=60)),
            _Point(51.0200, 12.0, t0 + timedelta(seconds=61)),
            _Point(51.0218, 12.0, t0 + timedelta(seconds=120)),
        ]
        samples = sample_route(points, start_day=5.0, duration_day=0.25, step_m=50.0)
        self.assertTrue(any(item[0] < 51.002 for item in samples))
        self.assertTrue(any(item[0] > 51.019 for item in samples))
        self.assertTrue(
            all(not (51.0025 < item[0] < 51.0195) for item in samples)
        )
        times = [item[2] for item in samples]
        self.assertEqual(times, sorted(times))

    def test_viewport_projection_round_trip(self):
        viewport = MapViewport(center_lat=51.325, center_lon=12.380, height_km=15.5)
        cx, cy = viewport.project(51.325, 12.380)
        self.assertAlmostEqual(cx, 0.5, places=6)
        self.assertAlmostEqual(cy, 0.5, places=6)
        south, north, west, east = viewport.lat_lon_bounds
        self.assertLess(south, 51.325)
        self.assertGreater(north, 51.325)
        self.assertLess(west, 12.380)
        self.assertGreater(east, 12.380)
        x0, y1 = viewport.project(south, west)
        x1, y0 = viewport.project(north, east)
        self.assertAlmostEqual(x0, 0.0, places=6)
        self.assertAlmostEqual(x1, 1.0, places=6)
        self.assertAlmostEqual(y0, 0.0, places=6)
        self.assertAlmostEqual(y1, 1.0, places=6)

    def test_month_ticks_and_range_labels(self):
        start = date(2025, 4, 1)
        end = date(2027, 1, 1)
        ticks = month_ticks(start, end)
        self.assertEqual(len(ticks), 21)
        self.assertEqual((ticks[0]["year"], ticks[0]["month"]), (2025, 4))
        self.assertEqual((ticks[-1]["year"], ticks[-1]["month"]), (2026, 12))
        self.assertEqual(format_month_range(start, end), "April 2025 – Dezember 2026")
        self.assertEqual(format_day(date(2026, 12, 31)), "31. Dezember 2026")
        self.assertEqual(format_month_range(date(2026, 1, 1), date(2027, 1, 1)), "2026")
        self.assertEqual(format_year_range([2025, 2026]), "2025–2026")
        self.assertEqual(format_year_range([2026]), "2026")

    def test_default_viewport_includes_cospudener_see_and_trims_far_north(self):
        viewport = MapViewport(
            center_lat=DEFAULT_CENTER_LAT,
            center_lon=DEFAULT_CENTER_LON,
            height_km=DEFAULT_HEIGHT_KM,
        )
        south, north, west, east = viewport.lat_lon_bounds
        # Southern shore of Cospudener See is ~51.2489 N; it sits just above
        # the bottom progress rail (top at ~0.907 of frame height) without a big gap.
        self.assertLess(south, 51.25)
        self.assertGreater(south, 51.22)
        shore_y = viewport.project(51.2489158, 12.375)[1]
        self.assertGreater(shore_y, 0.87)
        self.assertLess(shore_y, 0.90)
        # Tight framing: northern Leipzig rides reach near the top, but empty
        # far-north area above ~51.36 is cropped away.
        self.assertGreater(north, 51.34)
        self.assertLess(north, 51.355)
        self.assertLess(west, 12.25)
        self.assertGreater(east, 12.50)

    def test_resolution_naming_and_ffmpeg_encoder_commands(self):
        self.assertEqual(resolution_label(1920, 1080), "1080p")
        self.assertEqual(resolution_label(3840, 2160), "4k")
        self.assertEqual(resolution_label(2560, 1440), "1440p")
        with tempfile.TemporaryDirectory() as tmp:
            path = default_video_path(tmp, "2025–2026", 1920, 1080)
        self.assertEqual(path.name, "2025–2026-leipzig-heatmap-1080p.mp4")
        self.assertEqual(
            default_poster_path(path, "2025–2026").name,
            "2025-2026-leipzig-heatmap-poster.jpg",
        )
        self.assertEqual(
            default_poster_path(path, "2025–2026", "portrait").name,
            "2025-2026-leipzig-heatmap-poster-portrait.jpg",
        )
        with self.assertRaises(ValueError):
            default_poster_path(path, "2025–2026", "both")
        self.assertEqual(default_poster_dimensions("landscape"), (15360, 10861))
        self.assertEqual(default_poster_dimensions("portrait"), (10861, 15360))
        self.assertEqual(default_poster_dimensions("landscape", 3000), (3000, 2121))
        with self.assertRaises(ValueError):
            default_poster_dimensions("both")
        self.assertEqual(DEFAULT_ENCODER, "hevc_nvenc")

        nvenc = build_ffmpeg_command(
            "/tmp/out.mp4", width=1920, height=1080, fps=30, title="test"
        )
        self.assertIn("hevc_nvenc", nvenc)
        self.assertEqual(nvenc[nvenc.index("-preset") + 1], "p1")
        self.assertEqual(nvenc[nvenc.index("-cq") + 1], "23")
        self.assertIn("-tag:v", nvenc)
        self.assertIn("hvc1", nvenc)
        self.assertIn("-tune", nvenc)

        x264 = build_ffmpeg_command(
            "/tmp/out.mp4", width=1280, height=720, fps=30, title="test",
            encoder="libx264", crf=19,
        )
        self.assertIn("libx264", x264)
        self.assertEqual(x264[x264.index("-preset") + 1], "medium")
        self.assertEqual(x264[x264.index("-crf") + 1], "19")
        self.assertNotIn("-cq", x264)

    def test_poster_tile_zoom_scales_with_resolution(self):
        viewport = MapViewport(
            center_lat=DEFAULT_CENTER_LAT,
            center_lon=DEFAULT_CENTER_LON,
            height_km=DEFAULT_HEIGHT_KM,
        )
        self.assertLessEqual(zoom_for_dimensions(viewport, 1920, 1080), 14)
        self.assertEqual(zoom_for_dimensions(viewport, 3840, 2160), 15)
        self.assertGreaterEqual(zoom_for_dimensions(viewport, 7680, 4320), 16)
        self.assertGreaterEqual(zoom_for_dimensions(viewport, 15360, 8640), 16)

    def test_edge_anchor_and_curated_edge_labels(self):
        viewport = MapViewport(
            center_lat=DEFAULT_CENTER_LAT,
            center_lon=DEFAULT_CENTER_LON,
            height_km=DEFAULT_HEIGHT_KM,
        )
        side, x, y = edge_anchor(viewport, DEFAULT_CENTER_LAT, DEFAULT_CENTER_LON)
        self.assertEqual(side, "inside")
        self.assertAlmostEqual(x, 0.5, places=6)
        self.assertAlmostEqual(y, 0.5, places=6)
        # Direction from map centre decides which edge the tag is pinned to.
        self.assertEqual(edge_anchor(viewport, 50.996, 12.447)[0], "south")
        self.assertEqual(edge_anchor(viewport, 51.364, 12.726)[0], "east")
        self.assertEqual(edge_anchor(viewport, 51.455, 11.942)[0], "north")
        _, east_x, _ = edge_anchor(viewport, 51.364, 12.726)
        self.assertAlmostEqual(east_x, 0.975, places=6)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track = root / "activities" / "2026" / "tracks"
            track.mkdir(parents=True)
            activity_id = "2026-01-01T1200-timeline-test"
            (root / "activities" / "2026" / f"{activity_id}.yaml").write_text(
                "schema: 1\nroute:\n  file: tracks/2026-01-01T1200-timeline-test.gpx\n",
                encoding="utf-8",
            )
            track_points = "".join(
                f'<trkpt lat="{51.300 + index * 0.004:.3f}" lon="12.375"/>'
                for index in range(51)
            )
            (track / f"{activity_id}.gpx").write_text(
                '<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1">'
                f"<trk><trkseg>{track_points}</trkseg></trk></gpx>",
                encoding="utf-8",
            )
            (root / "map_annotations.yaml").write_text(
                "edge_exits:\n"
                f"  - activity_id: {activity_id}\n"
                "    label: Test destination\n"
                "  - activity_id: 2025-01-01T1000-timeline-old\n"
                "    label: Other year\n",
                encoding="utf-8",
            )
            labels = load_edge_destinations(root, [2026], viewport)
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0]["label"], "Test destination")
        self.assertEqual(labels[0]["side"], "north")
        self.assertGreater(labels[0]["exit_lat"], 51.34)
        self.assertLess(labels[0]["exit_lat"], 51.36)
        self.assertAlmostEqual(labels[0]["x"], 0.5, places=6)
        # Winding route: tag follows the actual boundary crossing, not the
        # radial direction of the furthest point.
        waypoints = [
            _Point(51.292, 12.375),
            _Point(51.345, 12.300),
            _Point(51.400, 11.950),
        ]
        route = [waypoints[0]]
        for start, end, count in zip(waypoints, waypoints[1:], (20, 60)):
            for step in range(1, count + 1):
                t = step / count
                route.append(
                    _Point(
                        start.lat + (end.lat - start.lat) * t,
                        start.lon + (end.lon - start.lon) * t,
                    )
                )
        side2, x2, _, exit_lat2, _ = route_edge_anchor(viewport, route, route[-1])
        self.assertEqual(side2, "north")
        self.assertGreater(exit_lat2, 51.345)
        self.assertLess(exit_lat2, 51.35)
        self.assertGreater(x2, 0.15)

    def test_year_selection_and_available_years(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "activities" / "2025").mkdir(parents=True)
            (root / "activities" / "2026").mkdir(parents=True)
            (root / "activities" / "2024").mkdir(parents=True)
            (root / "activities" / "2025" / "a.yaml").write_text("schema: 1\n")
            (root / "activities" / "2026" / "b.yaml").write_text("schema: 1\n")
            self.assertEqual(resolve_year_selection(root), [2025, 2026])
            self.assertEqual(resolve_year_selection(root, year=2026), [2026])
            self.assertEqual(
                resolve_year_selection(root, start_year=2025, end_year=2026),
                [2025, 2026],
            )
            with self.assertRaises(ValueError):
                resolve_year_selection(root, year=2026, start_year=2025)
            with self.assertRaises(ValueError):
                resolve_year_selection(root, start_year=2025)
            with self.assertRaises(ValueError):
                resolve_year_selection(root, start_year=2026, end_year=2025)


if __name__ == "__main__":
    unittest.main()
