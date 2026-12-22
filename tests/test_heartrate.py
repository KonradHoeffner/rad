from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rad.heartrate import (
    availability_period,
    collect_heart_rate_rides,
    linear_fit,
    pearson,
    summarize_heart_rate_rides,
)
from rad.model import save_activity
from datetime import date


def _save(root: Path, aid: str, start: str, km: float, speed: float, hr: float | None) -> None:
    metrics = {
        "distance_km": km,
        "moving_time_s": int(km / speed * 3600),
        "elapsed_time_s": int(km / speed * 3600),
        "avg_speed_kmh": speed,
        "speed_quality": "measured",
    }
    if hr is not None:
        metrics["avg_heart_rate_bpm"] = hr
        metrics["max_heart_rate_bpm"] = int(hr + 20)
        metrics["heart_rate_samples"] = 100
    save_activity(
        root / "activities" / "2026" / f"{aid}.yaml",
        {
            "schema": 1,
            "id": aid,
            "source": "intervals",
            "source_id": aid,
            "activity_type": "Ride",
            "start": start,
            "end": start,
            "bike": "unknown",
            "bike_source": "unknown",
            "route": {"file": None, "quality": "unavailable", "confidence": "n/a"},
            "metrics": metrics,
            "intervals": {"gear_name": "rose"},
        },
    )


class HeartRateTests(unittest.TestCase):
    def test_collect_filters_and_summarises_hr_rides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _save(root, "ride-b", "2026-10-25T09:00:00+01:00", 30.0, 18.0, 120)
            _save(root, "ride-a", "2026-09-10T08:00:00+02:00", 10.0, 12.0, 90)
            _save(root, "ride-no-hr", "2026-09-11T08:00:00+02:00", 5.0, 10.0, None)
            rides = collect_heart_rate_rides(root, 2026)
            self.assertEqual([r["id"] for r in rides], ["ride-a", "ride-b"])
            self.assertEqual(rides[0]["period"], "pre-outage")
            self.assertEqual(rides[1]["period"], "bbf-window")
            self.assertEqual(rides[0]["hr_per_speed_kmh"], 7.5)
            self.assertEqual(rides[0]["gear_name"], "rose")
            summary = summarize_heart_rate_rides(rides)
            self.assertEqual(summary["rides"], 2)
            self.assertEqual(summary["first_date"], "2026-09-10")
            self.assertEqual(summary["last_date"], "2026-10-25")
            self.assertEqual(summary["speed_hr_correlation"], 1.0)
            self.assertEqual(len(collect_heart_rate_rides(root, 2026, date_from="2026-10-01")), 1)

    def test_period_boundaries_and_math_helpers(self):
        self.assertEqual(availability_period(date(2026, 10, 19)), "pre-outage")
        self.assertEqual(availability_period(date(2026, 10, 20)), "bbf-window")
        self.assertEqual(availability_period(date(2026, 12, 9)), "bbf-window")
        self.assertEqual(availability_period(date(2026, 12, 10)), "post-swap")
        self.assertAlmostEqual(pearson([1, 2, 3], [2, 4, 6]), 1.0)
        intercept, slope = linear_fit([1, 2, 3], [3, 5, 7])
        self.assertAlmostEqual(intercept, 1.0)
        self.assertAlmostEqual(slope, 2.0)


if __name__ == "__main__":
    unittest.main()
