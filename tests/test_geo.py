from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from rad.geo import (
    TrackPoint,
    haversine_m,
    read_gpx,
    track_distance_m,
    write_gpx,
)
from rad.util import parse_dt


class GeoTests(unittest.TestCase):
    def test_haversine_known_distance(self):
        # Leipzig Hbf to Augustusplatz is roughly 1 km.
        distance = haversine_m(51.3455, 12.3821, 51.3388, 12.3812)
        self.assertGreater(distance, 700)
        self.assertLess(distance, 800)

    def test_gpx_roundtrip(self):
        points = [
            TrackPoint(51.34, 12.37, 110.0, datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)),
            TrackPoint(51.341, 12.372, 112.5, datetime(2026, 5, 1, 7, 1, tzinfo=timezone.utc)),
            TrackPoint(51.342, 12.374, None, None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tracks" / "test.gpx"
            write_gpx(path, points, name="Test ride")
            loaded = read_gpx(path)
        self.assertEqual(len(loaded), 3)
        self.assertAlmostEqual(loaded[0].lat, 51.34)
        self.assertAlmostEqual(loaded[1].ele, 112.5)
        self.assertEqual(loaded[0].time, points[0].time)
        self.assertIsNone(loaded[2].ele)
        self.assertGreater(track_distance_m(loaded), 200)

    def test_parse_dt_attaches_local_timezone(self):
        dt = parse_dt("2026-05-01T09:00:00")
        self.assertEqual(dt.utcoffset().total_seconds(), 7200)


if __name__ == "__main__":
    unittest.main()
