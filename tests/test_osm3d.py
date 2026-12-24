from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from rad.osm3d import (
    _build_scene_from_raw,
    build_osm_scene,
    parse_length_meters,
)


def _way(oid: int, tags: dict, coords: list[tuple[float, float]]) -> dict:
    return {
        "type": "way",
        "id": oid,
        "tags": tags,
        "geometry": [{"lat": lat, "lon": lon} for lat, lon in coords],
    }


class Osm3dTests(unittest.TestCase):
    def test_parse_length_meters(self):
        self.assertEqual(parse_length_meters("12,5 m"), 12.5)
        self.assertEqual(parse_length_meters("10"), 10.0)
        self.assertAlmostEqual(parse_length_meters("100 ft"), 30.48)
        self.assertIsNone(parse_length_meters("unknown"))

    def test_build_scene_from_raw_extrudes_real_geometry(self):
        route = [[51.3300, 12.4000], [51.3300, 12.4020], [51.3300, 12.4040]]
        raw = {
            "elements": [
                _way(
                    1,
                    {
                        "building": "apartments",
                        "height": "14",
                        "roof:shape": "gabled",
                        "building:colour": "beige",
                        "name": "Schule am Park",
                    },
                    [
                        (51.3303, 12.4005),
                        (51.3303, 12.4007),
                        (51.33025, 12.4007),
                        (51.33025, 12.4005),
                        (51.3303, 12.4005),
                    ],
                ),
                _way(
                    2,
                    {"building": "house"},
                    [
                        (51.3400, 12.4100),
                        (51.3401, 12.4101),
                        (51.3401, 12.4102),
                        (51.3400, 12.4102),
                        (51.3400, 12.4100),
                    ],
                ),
                _way(
                    3,
                    {"highway": "residential", "name": "Parkstraße"},
                    [(51.3300, 12.4005), (51.3301, 12.4010)],
                ),
                _way(4, {"railway": "tram"}, [(51.3300, 12.4010), (51.3300, 12.4030)]),
                _way(
                    5,
                    {"natural": "water"},
                    [
                        (51.3301, 12.4001),
                        (51.3301, 12.4003),
                        (51.3302, 12.4003),
                        (51.3302, 12.4001),
                        (51.3301, 12.4001),
                    ],
                ),
                {"type": "node", "id": 6, "lat": 51.33005, "lon": 12.4006, "tags": {"natural": "tree"}},
                # A tree mapped inside the building footprint must not float on its roof.
                {"type": "node", "id": 8, "lat": 51.33028, "lon": 12.4006, "tags": {"natural": "tree"}},
                {"type": "node", "id": 7, "lat": 51.3300, "lon": 12.4004, "tags": {"highway": "traffic_signals"}},
            ]
        }
        scene = _build_scene_from_raw(raw, route, corridor_m=220.0)
        self.assertEqual(len(scene["buildings"]), 1)
        building = scene["buildings"][0]
        self.assertEqual(building["rs"], 1)
        self.assertEqual(building["rh"] > 1.5, True)
        self.assertEqual(building["c"], "#d8c7a8")
        self.assertEqual(building["n"], "Schule am Park")
        self.assertGreaterEqual(len(building["p"]), 4)
        self.assertTrue(scene["roads"])
        self.assertTrue(any(road.get("n") == "Parkstraße" for road in scene["roads"]))
        self.assertTrue(scene["rails"])
        self.assertEqual(scene["rails"][0]["k"], "tram")
        self.assertEqual(len(scene["water"]), 1)
        self.assertEqual(len(scene["trees"]), 1)
        self.assertEqual(len(scene["signals"]), 1)
        self.assertIn("OpenStreetMap", scene["attribution"])

    def test_building_overlapping_route_is_dropped(self):
        route = [[51.3300, 12.4000], [51.3300, 12.4020]]
        raw = {
            "elements": [
                _way(
                    9,
                    {"building": "yes"},
                    [
                        (51.3299, 12.4005),
                        (51.3301, 12.4005),
                        (51.3301, 12.4007),
                        (51.3299, 12.4007),
                        (51.3299, 12.4005),
                    ],
                )
            ]
        }
        scene = _build_scene_from_raw(raw, route, corridor_m=220.0)
        self.assertEqual(scene["buildings"], [])

    def test_missing_cache_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(build_osm_scene(root, "cossi", [[51.33, 12.40], [51.331, 12.401]]))
            cache = root / "work" / "osm" / "cossi.json.gz"
            cache.parent.mkdir(parents=True)
            cache.write_bytes(
                gzip.compress(
                    json.dumps(
                        {
                            "elements": [
                                _way(
                                    11,
                                    {"building": "yes"},
                                    [
                                        (51.3298, 12.4002),
                                        (51.3298, 12.4004),
                                        (51.3297, 12.4004),
                                        (51.3297, 12.4002),
                                        (51.3298, 12.4002),
                                    ],
                                )
                            ]
                        }
                    ).encode("utf-8")
                )
            )
            scene = build_osm_scene(root, "cossi", [[51.3300, 12.4000], [51.3310, 12.4010]])
            self.assertIsNotNone(scene)
            self.assertEqual(len(scene["buildings"]), 1)


if __name__ == "__main__":
    unittest.main()
