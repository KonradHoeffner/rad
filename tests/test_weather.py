from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import yaml

from rad.util import LOCAL_TZ
from rad.weather import (
    DAILY_VARIABLES,
    HOURLY_VARIABLES,
    activity_date_range,
    build_daily_rows,
    classify_weather_day,
    fetch_weather,
    fit_month_fixed_effects,
    ride_weather_for_interval,
    spearman_table,
    summarize_bins,
    summarize_classes,
    summarize_ride_conditions,
    weather_day_rows,
    weather_ride_rows,
)


def _daily_values(overrides: dict | None = None) -> dict:
    values = {
        "temperature_2m_mean": 10.0,
        "temperature_2m_min": 5.0,
        "temperature_2m_max": 15.0,
        "apparent_temperature_mean": 9.0,
        "precipitation_sum": 0.0,
        "rain_sum": 0.0,
        "snowfall_sum": 0.0,
        "precipitation_hours": 0.0,
        "sunshine_duration": 4 * 3600.0,
        "daylight_duration": 12 * 3600.0,
        "shortwave_radiation_sum": 10.0,
        "wind_speed_10m_max": 15.0,
        "wind_gusts_10m_max": 25.0,
        "weather_code": 3,
        "cloud_cover_mean": 50.0,
    }
    if overrides:
        values.update(overrides)
    return values


def _payload(days: list[tuple[str, dict]]) -> dict:
    daily = {"time": []}
    for name in DAILY_VARIABLES:
        daily[name] = []
    for day_text, overrides in days:
        daily["time"].append(day_text)
        values = _daily_values(overrides)
        for name in DAILY_VARIABLES:
            daily[name].append(values[name])
    hourly = {"time": []}
    for name in HOURLY_VARIABLES:
        hourly[name] = []
    for day_text, _ in days:
        for hour in range(24):
            hourly["time"].append(f"{day_text}T{hour:02d}:00")
            hourly["temperature_2m"].append(10.0)
            hourly["apparent_temperature"].append(9.0)
            hourly["precipitation"].append(0.0)
            hourly["rain"].append(0.0)
            hourly["snowfall"].append(0.0)
            hourly["wind_speed_10m"].append(10.0)
            hourly["wind_gusts_10m"].append(20.0)
            hourly["shortwave_radiation"].append(100.0)
            hourly["sunshine_duration"].append(0.0)
            hourly["cloud_cover"].append(50.0)
            hourly["weather_code"].append(3)
            hourly["relative_humidity_2m"].append(70.0)
    return {
        "latitude": 51.35325,
        "longitude": 12.34657,
        "elevation": 115.0,
        "timezone": "Europe/Berlin",
        "daily_units": {"time": "iso8601"},
        "hourly_units": {"time": "iso8601"},
        "daily": daily,
        "hourly": hourly,
    }


def _write_ride(
    root: Path,
    ride_id: str,
    start: str,
    end: str,
    *,
    km: float,
    moving_s: float,
    source: str = "strava",
    quality: str = "recorded",
    activity_type: str = "Ride",
) -> None:
    path = root / "activities" / "2025" / f"{ride_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "schema": 1,
        "id": ride_id,
        "source": source,
        "source_id": ride_id,
        "name": "test ride",
        "activity_type": activity_type,
        "start": start,
        "end": end,
        "route": {"file": f"tracks/{ride_id}.gpx", "quality": quality},
        "metrics": {
            "distance_km": km,
            "moving_time_s": moving_s,
            "elapsed_time_s": moving_s,
            "avg_speed_kmh": km / (moving_s / 3600.0),
        },
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class WeatherParsingTests(unittest.TestCase):
    def test_classes_flags_and_daily_rows(self):
        payload = _payload(
            [
                (
                    "2025-03-09",
                    {
                        "temperature_2m_min": -1.0,
                        "precipitation_sum": 2.0,
                        "rain_sum": 0.0,
                        "snowfall_sum": 3.0,
                    },
                ),
                (
                    "2025-03-10",
                    {
                        "temperature_2m_min": -1.0,
                        "precipitation_sum": 0.5,
                        "rain_sum": 0.5,
                        "snowfall_sum": 0.0,
                    },
                ),
                (
                    "2025-03-11",
                    {
                        "precipitation_sum": 2.0,
                        "rain_sum": 2.0,
                    },
                ),
                (
                    "2025-03-12",
                    {
                        "precipitation_sum": 0.0,
                        "sunshine_duration": 9 * 3600.0,
                    },
                ),
                (
                    "2025-03-13",
                    {
                        "precipitation_sum": 0.0,
                        "sunshine_duration": 2 * 3600.0,
                    },
                ),
            ]
        )
        rows = weather_day_rows(
            payload, date(2025, 3, 9), date(2025, 3, 13)
        )
        self.assertEqual(len(rows), 5)
        self.assertEqual(
            [row["weather_class"] for row in rows],
            [
                "Snow",
                "Ice / freezing rain",
                "Rain",
                "Dry & sunny",
                "Dry & cloudy",
            ],
        )
        self.assertTrue(rows[0]["freezing_day"])
        self.assertTrue(rows[0]["ice_risk_day"])
        self.assertTrue(rows[0]["snow_day"])
        self.assertAlmostEqual(rows[3]["sunshine_fraction"], 0.75)
        self.assertFalse(rows[4]["ice_risk_day"])
        self.assertTrue(rows[2]["rain_day"])
        self.assertEqual(classify_weather_day({
            "snowfall_cm": 0.0,
            "precipitation_mm": 0.3,
            "temp_min_c": 1.0,
            "sunshine_fraction": 0.1,
        }), "Dry & cloudy")

    def test_ride_weather_interval_is_overlap_weighted(self):
        lookup = {
            "2025-03-09T07:00": {
                "temperature_2m": 10.0,
                "apparent_temperature": 8.0,
                "precipitation": 2.0,
                "rain": 2.0,
                "snowfall": 0.0,
                "wind_speed_10m": 10.0,
                "wind_gusts_10m": 20.0,
                "shortwave_radiation": 100.0,
                "sunshine_duration": 3600.0,
                "cloud_cover": 50.0,
                "relative_humidity_2m": 70.0,
            },
            "2025-03-09T08:00": {
                "temperature_2m": 20.0,
                "apparent_temperature": 18.0,
                "precipitation": 0.0,
                "rain": 0.0,
                "snowfall": 0.0,
                "wind_speed_10m": 20.0,
                "wind_gusts_10m": 30.0,
                "shortwave_radiation": 200.0,
                "sunshine_duration": 0.0,
                "cloud_cover": 30.0,
                "relative_humidity_2m": 50.0,
            },
        }
        start = datetime(2025, 3, 9, 7, 30, tzinfo=LOCAL_TZ)
        end = datetime(2025, 3, 9, 8, 30, tzinfo=LOCAL_TZ)
        weather = ride_weather_for_interval(start, end, lookup)
        self.assertAlmostEqual(weather["ride_temp_c"], 15.0)
        self.assertAlmostEqual(weather["ride_precip_mm"], 1.0)
        self.assertAlmostEqual(weather["ride_sun_fraction"], 0.5)
        self.assertAlmostEqual(weather["ride_wind_kmh"], 15.0)
        self.assertTrue(weather["ride_wet"])
        dry = ride_weather_for_interval(
            datetime(2025, 3, 9, 9, 0, tzinfo=LOCAL_TZ),
            datetime(2025, 3, 9, 10, 0, tzinfo=LOCAL_TZ),
            lookup,
        )
        self.assertIsNone(dry["ride_temp_c"])
        self.assertIsNone(dry["ride_wet"])


class DailyAggregationTests(unittest.TestCase):
    def test_build_daily_rows_includes_zero_days_and_weighted_speed(self):
        payload = _payload(
            [
                ("2025-03-09", {}),
                ("2025-03-10", {}),
                ("2025-03-11", {}),
            ]
        )
        weather_rows = weather_day_rows(
            payload, date(2025, 3, 9), date(2025, 3, 11)
        )
        rides = [
            {
                "date": date(2025, 3, 9),
                "distance_km": 10.0,
                "moving_time_s": 3600.0,
            },
            {
                "date": date(2025, 3, 9),
                "distance_km": 5.0,
                "moving_time_s": 1800.0,
            },
        ]
        rows, missing = build_daily_rows(
            weather_rows, rides, date(2025, 3, 9), date(2025, 3, 11)
        )
        self.assertEqual(missing, [])
        self.assertEqual(len(rows), 3)
        first = rows[0]
        self.assertTrue(first["active_day"])
        self.assertEqual(first["rides"], 2)
        self.assertAlmostEqual(first["distance_km"], 15.0)
        self.assertAlmostEqual(first["moving_min"], 90.0)
        self.assertAlmostEqual(first["avg_speed_kmh"], 10.0)
        self.assertFalse(rows[1]["active_day"])
        self.assertEqual(rows[1]["distance_km"], 0.0)
        self.assertIsNone(rows[1]["avg_speed_kmh"])

        temp_summary = summarize_bins(
            rows, "temp_mean_c", [("<0", -100.0, 0.0), ("≥0", 0.0, 100.0)]
        )
        warm = temp_summary[1]
        self.assertEqual(warm["n"], 3)
        self.assertAlmostEqual(warm["active_share"], 1 / 3)
        self.assertAlmostEqual(warm["median_daily_km"], 0.0)
        self.assertAlmostEqual(warm["median_active_day_km"], 15.0)
        classes = summarize_classes(rows)
        self.assertEqual(classes[0]["label"], "Dry & cloudy")

    def test_ride_conditions_are_mutually_exclusive(self):
        rides = [
            {"avg_speed_kmh": 15.0, "distance_km": 5.0, "ride_precip_mm": 0.0, "ride_snow_cm": 0.0},
            {"avg_speed_kmh": 13.0, "distance_km": 5.0, "ride_precip_mm": 1.0, "ride_snow_cm": 0.0},
            {"avg_speed_kmh": 12.0, "distance_km": 5.0, "ride_precip_mm": 0.0, "ride_snow_cm": 0.5},
        ]
        groups = summarize_ride_conditions(rides)
        self.assertEqual([group["label"] for group in groups], ["Dry", "Rain / wet", "Snow"])
        self.assertEqual([group["n"] for group in groups], [1, 1, 1])
        self.assertAlmostEqual(groups[0]["median_speed_kmh"], 15.0)


class WeatherJoinTests(unittest.TestCase):
    def test_weather_ride_rows_skip_virtual_and_join_hourly_weather(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_ride(
                root,
                "ride-1",
                "2025-03-09T07:30:00+01:00",
                "2025-03-09T08:30:00+01:00",
                km=12.0,
                moving_s=3600.0,
            )
            _write_ride(
                root,
                "ride-virtual",
                "2025-03-09T09:00:00+01:00",
                "2025-03-09T10:00:00+01:00",
                km=20.0,
                moving_s=3600.0,
                quality="virtual",
            )
            payload = _payload([("2025-03-09", {})])
            rides = weather_ride_rows(root, payload)
            self.assertEqual(len(rides), 1)
            ride = rides[0]
            self.assertEqual(ride["activity_id"], "ride-1")
            self.assertAlmostEqual(ride["avg_speed_kmh"], 12.0)
            self.assertAlmostEqual(ride["ride_temp_c"], 10.0)
            self.assertFalse(ride["ride_wet"])
            start, end = activity_date_range(root)
            self.assertEqual(start, date(2025, 3, 9))
            self.assertEqual(end, date(2025, 3, 9))

    def test_offline_cache_is_used_and_missing_cache_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "weather.json"
            payload = _payload(
                [
                    ("2025-03-09", {}),
                    ("2025-03-10", {}),
                ]
            )
            import json

            cache.write_text(json.dumps(payload), encoding="utf-8")
            loaded = fetch_weather(
                date(2025, 3, 9), date(2025, 3, 10), cache, offline=True
            )
            self.assertEqual(loaded["daily"]["time"], ["2025-03-09", "2025-03-10"])
            with self.assertRaises(RuntimeError):
                fetch_weather(
                    date(2025, 3, 9), date(2025, 3, 11), cache, offline=True
                )
            with self.assertRaises(FileNotFoundError):
                fetch_weather(
                    date(2025, 3, 9),
                    date(2025, 3, 10),
                    Path(tmp) / "missing.json",
                    offline=True,
                )
            with self.assertRaises(ValueError):
                fetch_weather(
                    date(2025, 3, 9),
                    date(2025, 3, 10),
                    cache,
                    offline=True,
                    refresh=True,
                )


class WeatherStatisticsTests(unittest.TestCase):
    def test_fit_month_fixed_effects_recovers_slope(self):
        rows = []
        for month_index in range(4):
            month = f"2025-{month_index + 1:02d}"
            for x in (0.0, 1.0, 2.0, 3.0):
                offset = month_index * 10.0
                rows.append(
                    {
                        "year_month": month,
                        "x": x,
                        "y": offset + 3.0 * x,
                    }
                )
        model = fit_month_fixed_effects(rows, "y", ["x"])
        self.assertIsNotNone(model)
        assert model is not None
        self.assertAlmostEqual(model["coefficients"][0]["estimate"], 3.0, places=6)
        self.assertAlmostEqual(model["r2"], 1.0, places=6)
        self.assertEqual(model["n"], 16)

    def test_spearman_table_ranks_perfect_monotonic_relationship(self):
        rows = [
            {"x": value, "y": value * 2.0}
            for value in range(5)
        ]
        table = spearman_table(rows, "y", [("X", "x")])
        self.assertEqual(table[0]["n"], 5)
        self.assertAlmostEqual(table[0]["rho"], 1.0)
        self.assertLess(table[0]["p_value"], 0.1)


if __name__ == "__main__":
    unittest.main()
