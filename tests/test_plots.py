from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from rad.climate import MONTHLY_PRECIPITATION_MM, MONTHLY_TEMPERATURE_C, SEASON_SPANS
from rad.plots import (
    monthly_totals,
    weekday_bike_totals,
    weekday_probabilistic_bike_totals,
    weekday_very_sure_totals,
)


def _activity(start: str, km: float, bike: str) -> dict:
    return {
        "start": start,
        "metrics": {"distance_km": km},
        "bike": bike,
    }


class OverviewPlotDataTests(unittest.TestCase):
    def test_monthly_and_weekday_aggregation(self):
        activities = [
            _activity("2026-01-05T08:00:00+01:00", 10.0, "rose"),   # Monday
            _activity("2026-01-05T17:00:00+01:00", 5.0, "rabeneick"),
            _activity("2026-01-11T12:00:00+01:00", 20.0, "unknown"),  # Sunday
            _activity("2026-02-02T09:00:00+01:00", 7.5, "bbf"),
        ]
        self.assertEqual(monthly_totals(activities, 2026)[1], 35.0)
        self.assertEqual(monthly_totals(activities, 2026)[2], 7.5)
        self.assertEqual(monthly_totals(activities, 2026)[3], 0.0)
        weekday = weekday_bike_totals(activities, ["rose", "rabeneick", "bbf", "unknown"], 2026)
        self.assertEqual(weekday[0]["rose"], 10.0)
        self.assertEqual(weekday[0]["rabeneick"], 5.0)
        self.assertEqual(weekday[0]["bbf"], 7.5)
        self.assertEqual(weekday[6]["unknown"], 20.0)
        self.assertEqual(len(MONTHLY_TEMPERATURE_C), 12)
        self.assertEqual(len(MONTHLY_PRECIPITATION_MM), 12)
        self.assertTrue(all(item[1] <= item[2] for item in SEASON_SPANS))

    def test_probabilistic_and_very_sure_weekday_aggregation(self):
        rows = [
            {
                "date": "2026-01-05",  # Monday
                "distance_km": 10.0,
                "p_rose": 0.9,
                "p_rabeneick": 0.1,
                "p_bbf": 0.0,
                "very_sure_label": "very_sure_rose",
            },
            {
                "date": "2026-01-06",  # Tuesday
                "distance_km": 4.0,
                "p_rose": 0.25,
                "p_rabeneick": 0.0,
                "p_bbf": 0.75,
                "very_sure_label": "unknown",
            },
        ]
        soft = weekday_probabilistic_bike_totals(
            rows, ["rose", "rabeneick", "bbf"], 2026
        )
        self.assertAlmostEqual(soft[0]["rose"], 9.0)
        self.assertAlmostEqual(soft[0]["rabeneick"], 1.0)
        self.assertAlmostEqual(soft[1]["rose"], 1.0)
        self.assertAlmostEqual(soft[1]["bbf"], 3.0)

        very_sure = weekday_very_sure_totals(rows, 2026)
        self.assertAlmostEqual(very_sure[0]["very_sure_rose"], 10.0)
        self.assertAlmostEqual(very_sure[1]["unknown"], 4.0)


if __name__ == "__main__":
    unittest.main()
