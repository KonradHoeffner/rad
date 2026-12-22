from __future__ import annotations

import math
import unittest

from rad.bike_model import (
    _bike_class,
    score_bike_probabilities,
)
from rad.bikes import BikeConfig


def _config() -> BikeConfig:
    return BikeConfig(
        bikes={
            "rose": {"name": "Rose Backroad", "type": "gravel", "active_from": "2026-06-15"},
            "rabeneick": {"name": "Rabeneick", "type": "city"},
            "bbf": {"name": "BBF Vaasa", "type": "city", "active_until": "2026-12-09"},
        },
        default_bike=None,
        rules=[
            {
                "id": "before-rose",
                "bike": "rabeneick",
                "when": {"date_to": "2026-06-14"},
            },
            {
                "id": "outage-bbf",
                "bike": "bbf",
                "when": {
                    "date_from": "2026-10-20",
                    "date_to": "2026-12-09",
                    "max_distance_km": 6,
                },
            },
        ],
    )


def _row(
    activity_id: str,
    day: str,
    bike: str,
    source: str,
    km: float,
    speed: float,
    straightness: float,
    moving_min: float,
) -> dict:
    return {
        "id": activity_id,
        "date": day,
        "source": "strava",
        "bike": bike,
        "bike_source": source,
        "distance_km": km,
        "moving_min": moving_min,
        "elapsed_min": moving_min,
        "avg_speed_kmh": speed,
        "straightness": straightness,
        "log_distance": math.log(max(km, 0.1)),
        "log_duration": math.log(max(moving_min, 0.1)),
    }


def _synthetic_rows() -> list[dict]:
    rows: list[dict] = []
    for index in range(6):
        rows.append(
            _row(
                f"rose-{index}",
                f"2026-07-{index + 1:02d}",
                "rose",
                "manual",
                25.0 + index,
                24.0,
                4.0,
                60.0,
            )
        )
        rows.append(
            _row(
                f"city-{index}",
                f"2026-07-{index + 10:02d}",
                "rabeneick",
                "manual",
                3.0,
                11.0,
                1.3,
                18.0,
            )
        )
    rows.append(
        _row(
            "pre-rose-rule",
            "2026-05-01",
            "rabeneick",
            "rule:before-rose",
            8.0,
            13.0,
            2.0,
            35.0,
        )
    )
    rows.append(
        _row(
            "outage-model",
            "2026-10-21",
            "bbf",
            "rule:outage-bbf",
            3.5,
            11.0,
            1.3,
            19.0,
        )
    )
    rows.append(
        _row(
            "after-model",
            "2026-12-12",
            "unknown",
            "unknown",
            4.0,
            11.5,
            1.4,
            20.0,
        )
    )
    return rows


class BikeModelTests(unittest.TestCase):
    def test_bike_class_uses_config_types(self):
        config = _config()
        self.assertEqual(_bike_class(config, "rose"), "rose")
        self.assertEqual(_bike_class(config, "rabeneick"), "city")
        self.assertEqual(_bike_class(config, "bbf"), "city")
        self.assertIsNone(_bike_class(config, "unknown"))

    def test_probabilities_allocate_city_and_conserve_totals(self):
        rows = _synthetic_rows()
        result = score_bike_probabilities(rows, _config(), threshold=0.6)
        by_id = {row["id"]: row for row in result["rows"]}

        self.assertEqual(by_id["pre-rose-rule"]["assigned_by"], "availability")
        self.assertEqual(by_id["pre-rose-rule"]["p_rabeneick"], 1.0)
        self.assertEqual(by_id["pre-rose-rule"]["very_sure_label"], "very_sure_city")

        self.assertEqual(by_id["rose-0"]["p_rose"], 1.0)
        self.assertEqual(by_id["rose-0"]["very_sure_label"], "very_sure_rose")

        # Post-Rose modeled city-like rides get their city mass allocated to the
        # city bike that was active in that date window.
        outage = by_id["outage-model"]
        self.assertEqual(outage["assigned_by"], "model")
        self.assertAlmostEqual(outage["p_rose"] + outage["p_city"], 1.0)
        self.assertAlmostEqual(outage["p_city"], outage["p_bbf"])
        self.assertEqual(outage["p_rabeneick"], 0.0)
        self.assertGreater(outage["p_city"], 0.5)

        after = by_id["after-model"]
        self.assertEqual(after["assigned_by"], "model")
        self.assertAlmostEqual(after["p_city"], after["p_rabeneick"])
        self.assertEqual(after["p_bbf"], 0.0)
        self.assertGreater(after["p_city"], 0.5)
        self.assertEqual(after["very_sure_label"], "very_sure_city")

        total_km = sum(row["distance_km"] for row in rows)
        self.assertAlmostEqual(
            sum(bucket["expected_km"] for bucket in result["soft_totals"].values()),
            total_km,
            places=2,
        )
        self.assertAlmostEqual(
            sum(bucket["expected_rides"] for bucket in result["soft_totals"].values()),
            len(rows),
            places=2,
        )
        self.assertEqual(
            sum(bucket["rides"] for bucket in result["very_sure_totals"].values()),
            len(rows),
        )

    def test_needs_labels_from_both_classes(self):
        rows = [
            _row("only-rose", "2026-07-01", "rose", "manual", 20.0, 23.0, 3.0, 50.0)
            for _ in range(5)
        ]
        with self.assertRaises(ValueError):
            score_bike_probabilities(rows, _config())


if __name__ == "__main__":
    unittest.main()
