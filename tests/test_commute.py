from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from rad.commute import (
    BaselineRouter,
    CommuteConfig,
    RideRecord,
    _baseline_geometry,
    _episode_from_chain,
    _school_stop_evidence,
    build_commute_chains,
    load_commute_config,
    sample_polyline,
    theil_sen_trend,
)
from rad.geo import TrackPoint
from rad.util import LOCAL_TZ

HOME = (51.33065, 12.40855)
IMISE = (51.3332, 12.3744)
SCHOOL = (51.2997, 12.3992)
GARDEN = (51.2830, 12.3300)


def _timestamps(start: datetime, end: datetime, count: int) -> list[datetime]:
    if count <= 1:
        return [start]
    span = (end - start).total_seconds()
    return [start + timedelta(seconds=span * i / (count - 1)) for i in range(count)]


def _ride(
    start: datetime,
    end: datetime,
    start_xy: tuple[float, float],
    end_xy: tuple[float, float],
    *,
    km: float = 10.0,
    school_visited: bool = False,
    source: str = "strava",
    ride_id: str | None = None,
) -> RideRecord:
    points = [
        TrackPoint(start_xy[0], start_xy[1], time=start),
        TrackPoint(end_xy[0], end_xy[1], time=end),
    ]
    return RideRecord(
        path=Path(f"{ride_id or start.isoformat()}.gpx"),
        id=ride_id or start.isoformat(),
        name="",
        source=source,
        start=start,
        end=end,
        km=km,
        moving_s=(end - start).total_seconds(),
        quality="recorded" if source == "strava" else "map_matched",
        points=points,
        school_visited=school_visited,
        school_min_distance_m=0.0 if school_visited else 999.0,
    )


def _at(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 9, day, hour, minute, second, tzinfo=LOCAL_TZ)


class ConfigTests(unittest.TestCase):
    def test_missing_file_uses_defaults(self):
        config = load_commute_config(Path("/nonexistent-rad-commute-test"))
        self.assertEqual(config.places["home"].lat, HOME[0])
        self.assertEqual(config.places["school"].lat, SCHOOL[0])
        self.assertEqual(config.start_time.hour, 6)
        self.assertEqual(config.end_time.hour, 9)
        self.assertEqual(config.finish_by.hour, 13)


class SchoolStopTests(unittest.TestCase):
    def test_dwell_and_endpoint_count_as_real_stop(self):
        config = load_commute_config(Path("/nonexistent-rad-commute-test"))
        school = config.places["school"]
        # Pass 250 m away: no visit.
        far = [TrackPoint(51.3018, 12.3992, time=_at(1, 7, 0))]
        visited, min_d = _school_stop_evidence(far, school, 60)
        self.assertFalse(visited)
        self.assertGreater(min_d, 200)

        # Inside the 150 m fence, but merely passing with a short timestamps span.
        passing = [
            TrackPoint(SCHOOL[0] - 0.0020, SCHOOL[1], time=_at(1, 7, 0)),
            TrackPoint(SCHOOL[0], SCHOOL[1], time=_at(1, 7, 0, 20)),
            TrackPoint(SCHOOL[0] + 0.0020, SCHOOL[1], time=_at(1, 7, 0, 40)),
        ]
        visited, _ = _school_stop_evidence(passing, school, 60)
        self.assertFalse(visited)

        dwell = [
            TrackPoint(51.3010, 12.3992, time=_at(1, 7, 0)),
            TrackPoint(51.2998, 12.3992, time=_at(1, 7, 1)),
            TrackPoint(51.2998, 12.3992, time=_at(1, 7, 2)),
            TrackPoint(51.3010, 12.3992, time=_at(1, 7, 2, 30)),
        ]
        visited, _ = _school_stop_evidence(dwell, school, 60)
        self.assertTrue(visited)

        endpoint = [
            TrackPoint(51.3300, 12.4080, time=_at(1, 7, 0)),
            TrackPoint(SCHOOL[0], SCHOOL[1], time=_at(1, 7, 20)),
        ]
        visited, _ = _school_stop_evidence(endpoint, school, 60)
        self.assertTrue(visited)


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.config = load_commute_config(Path("/nonexistent-rad-commute-test"))

    def test_split_rides_are_grouped_and_classified(self):
        rides = [
            # Day 1: home -> school -> home (two rides)
            _ride(_at(1, 7, 0), _at(1, 7, 20), HOME, SCHOOL, school_visited=True),
            _ride(_at(1, 7, 30), _at(1, 7, 55), SCHOOL, HOME, school_visited=True),
            # Day 2: home -> school -> IMISE (two rides)
            _ride(_at(2, 7, 0), _at(2, 7, 15), HOME, SCHOOL, school_visited=True),
            _ride(_at(2, 7, 20), _at(2, 7, 45), SCHOOL, IMISE),
            # Day 3: direct home -> IMISE (one ride)
            _ride(_at(3, 7, 0), _at(3, 7, 20), HOME, IMISE),
        ]
        chains = build_commute_chains(rides, self.config)
        categories = [category for category, _ in chains]
        self.assertEqual(
            categories,
            ["school_loop", "imise_via_school", "imise_direct"],
        )
        self.assertEqual([len(chain) for _, chain in chains], [2, 2, 1])

    def test_leisure_return_and_late_chains_are_excluded(self):
        rides = [
            # Generic home -> garden -> home loop, no school stop.
            _ride(_at(4, 7, 0), _at(4, 7, 20), HOME, GARDEN),
            _ride(_at(4, 7, 30), _at(4, 7, 50), GARDEN, HOME),
            # Home -> school -> home but ends after the 13:00 cutoff.
            _ride(_at(5, 7, 0), _at(5, 7, 20), HOME, SCHOOL, school_visited=True),
            _ride(_at(5, 9, 10), _at(5, 13, 10), SCHOOL, HOME, school_visited=True),
            # Return trip from IMISE to home starts outside the home geofence.
            _ride(_at(6, 7, 0), _at(6, 7, 20), IMISE, HOME),
            # Chain gap too long; ride 2 never starts near home and cannot be used.
            _ride(_at(7, 7, 0), _at(7, 7, 20), HOME, SCHOOL, school_visited=True),
            _ride(_at(7, 9, 30), _at(7, 9, 50), SCHOOL, HOME, school_visited=True),
            # Start after 09:00 is not early-morning.
            _ride(_at(8, 9, 5), _at(8, 9, 30), HOME, IMISE),
        ]
        self.assertEqual(build_commute_chains(rides, self.config), [])

    def test_endpoint_overlap_tolerance_and_join(self):
        # Second ride starts 80 m from where the first ended and overlaps 20 s.
        school_nearby = (SCHOOL[0] + 0.0007, SCHOOL[1])
        rides = [
            _ride(_at(9, 7, 0), _at(9, 7, 20), HOME, SCHOOL, school_visited=True),
            _ride(
                _at(9, 7, 19, 40),
                _at(9, 7, 45),
                school_nearby,
                IMISE,
            ),
        ]
        chains = build_commute_chains(rides, self.config)
        self.assertEqual(len(chains), 1)
        self.assertEqual(chains[0][0], "imise_via_school")


class FakeRouter:
    def __init__(self):
        self.distances = {
            "home>imise": 3.0,
            "home>school": 4.0,
            "school>imise": 5.0,
            "school>home": 4.0,
        }
        self.calls = []

    def route(self, start, end):
        key = f"{start.key}>{end.key}"
        self.calls.append(key)
        if key not in self.distances:
            raise AssertionError(f"unexpected route {key}")
        return {
            "km": self.distances[key],
            "time_s": 600.0,
            "points": [
                [start.lat, start.lon],
                [end.lat, end.lon],
            ],
        }


class EpisodeBaselineTests(unittest.TestCase):
    def setUp(self):
        self.config = load_commute_config(Path("/nonexistent-rad-commute-test"))

    def _episode(self, category, chain, actual_km):
        router = FakeRouter()
        segments = _baseline_geometry(router, self.config)
        routes = {}
        for key, points in segments.items():
            start_key, end_key = key.split(">", 1)
            routes[key] = {
                "km": router.distances[key],
                "points": points,
            }
        return _episode_from_chain(
            category,
            chain,
            router,
            self.config,
            segments,
            routes,
        )

    def test_extra_distance_uses_mandatory_stops_only(self):
        direct_ride = _ride(
            _at(1, 7, 0), _at(1, 7, 20), HOME, IMISE, km=3.5
        )
        direct = self._episode("imise_direct", [direct_ride], 3.5)
        self.assertEqual(direct.baseline_km, 3.0)
        self.assertAlmostEqual(direct.extra_km, 0.5)
        self.assertAlmostEqual(direct.extra_pct, 0.5 / 3.0 * 100)

        school_ride = _ride(
            _at(2, 7, 0), _at(2, 7, 20), HOME, SCHOOL, km=5.0, school_visited=True
        )
        imise_ride = _ride(
            _at(2, 7, 25), _at(2, 7, 45), SCHOOL, IMISE, km=5.5
        )
        via = self._episode("imise_via_school", [school_ride, imise_ride], 10.5)
        self.assertEqual(via.baseline_km, 9.0)
        self.assertAlmostEqual(via.extra_km, 1.5)

        out = _ride(
            _at(3, 7, 0), _at(3, 7, 20), HOME, SCHOOL, km=5.5, school_visited=True
        )
        back = _ride(
            _at(3, 7, 30), _at(3, 7, 50), SCHOOL, HOME, km=5.0, school_visited=True
        )
        loop = self._episode("school_loop", [out, back], 10.5)
        self.assertEqual(loop.baseline_km, 8.0)
        self.assertAlmostEqual(loop.extra_km, 2.5)
        self.assertTrue(loop.recorded)
        self.assertEqual(loop.n_rides, 2)

    def test_baseline_cache_key_is_coordinate_based(self):
        key = BaselineRouter.cache_key(
            self.config.places["home"], self.config.places["imise"]
        )
        self.assertIn("->", key)
        self.assertEqual(key.count("->"), 1)


class TrendTests(unittest.TestCase):
    def test_theil_sen_recovers_linear_rise(self):
        start = date(2025, 1, 1)
        points = [
            (start + timedelta(days=i * 18), 5.0 + 0.01 * i * 18 + (i % 3) * 0.1)
            for i in range(12)
        ]
        trend = theil_sen_trend(points, bootstrap=100)
        self.assertIsNotNone(trend)
        self.assertAlmostEqual(trend["slope_per_180d"], 1.8, delta=0.25)
        self.assertLessEqual(trend["ci_low_per_180d"], trend["slope_per_180d"])
        self.assertGreaterEqual(trend["ci_high_per_180d"], trend["slope_per_180d"])

    def test_too_few_points(self):
        self.assertIsNone(theil_sen_trend([(date(2025, 1, 1), 3.0)]))


class SamplingTests(unittest.TestCase):
    def test_sampling_does_not_bridge_gps_jumps(self):
        points = [
            TrackPoint(51.3300, 12.4000),
            TrackPoint(51.3300, 12.4004),
            # Far jump (>500 m): must start a new segment, not interpolate across.
            TrackPoint(51.3400, 12.4000),
            TrackPoint(51.3400, 12.4004),
        ]
        samples = sample_polyline(points, step_m=25.0)
        self.assertTrue(samples)
        mid_lat = (51.3300 + 51.3400) / 2.0
        self.assertTrue(all(abs(lat - mid_lat) > 0.003 for lat, _ in samples))


if __name__ == "__main__":
    unittest.main()
