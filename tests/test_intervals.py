from __future__ import annotations

import json
import struct
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rad.fit import FIT_EPOCH, read_fit
from rad.intervals import import_intervals
from rad.model import load_activity
from support import make_repo, standard_bikes, write_bikes


def _fit_bytes(
    start: datetime, lat0: float = 51.33, lon0: float = 12.37, include_hr: bool = False
) -> bytes:
    def seconds(dt: datetime) -> int:
        return int((dt - FIT_EPOCH).total_seconds())

    body = bytearray()
    # Record definition: timestamp, lat, lon, distance, speed (+ optional HR).
    if include_hr:
        body += bytes([0x40 | 0, 0, 0]) + struct.pack("<HB", 20, 6)
        body += bytes([253, 4, 0x86]) + bytes([0, 4, 0x85]) + bytes([1, 4, 0x85])
        body += bytes([5, 4, 0x86]) + bytes([6, 2, 0x84]) + bytes([3, 1, 0x02])
    else:
        body += bytes([0x40 | 0, 0, 0]) + struct.pack("<HB", 20, 5)
        body += bytes([253, 4, 0x86]) + bytes([0, 4, 0x85]) + bytes([1, 4, 0x85])
        body += bytes([5, 4, 0x86]) + bytes([6, 2, 0x84])
    for index in range(4):
        stamp = seconds(start) + index * 60
        lat = int(round((lat0 + index * 0.002) / 180.0 * 2**31))
        lon = int(round((lon0 + index * 0.002) / 180.0 * 2**31))
        distance = index * 1000 * 100
        speed = 1000  # 1 m/s scaled by 1000
        if include_hr:
            body += bytes([0]) + struct.pack(
                "<IiiIHB", stamp, lat, lon, distance, speed, 100 + index * 5
            )
        else:
            body += bytes([0]) + struct.pack("<IiiIH", stamp, lat, lon, distance, speed)
    # Session definition and data.
    session_fields = 8 if include_hr else 6
    body += bytes([0x40 | 1, 0, 0]) + struct.pack("<HB", 18, session_fields)
    body += bytes([253, 4, 0x86]) + bytes([2, 4, 0x86]) + bytes([5, 1, 0x00])
    body += bytes([7, 4, 0x86]) + bytes([8, 4, 0x86]) + bytes([9, 4, 0x86])
    if include_hr:
        body += bytes([16, 1, 0x02]) + bytes([17, 1, 0x02])
    start_ts = seconds(start)
    if include_hr:
        body += bytes([1]) + struct.pack(
            "<IIBIIIBB", start_ts + 180, start_ts, 2, 180000, 170000, 300000, 111, 150
        )
    else:
        body += bytes([1]) + struct.pack(
            "<IIBIII", start_ts + 180, start_ts, 2, 180000, 170000, 300000
        )
    header = bytes([14, 0x10, 0, 0]) + struct.pack("<I", len(body)) + b".FIT" + b"\x00\x00"
    return header + bytes(body)


class IntervalsTests(unittest.TestCase):
    def test_fit_parser_reads_records_and_session(self):
        start = datetime(2026, 9, 2, 11, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ride.fit"
            path.write_bytes(_fit_bytes(start))
            parsed = read_fit(path)
        self.assertEqual(len(parsed["records"]), 4)
        self.assertAlmostEqual(parsed["records"][0]["lat"], 51.33, places=4)
        self.assertAlmostEqual(parsed["records"][0]["lon"], 12.37, places=4)
        self.assertEqual(parsed["records"][1]["timestamp"], start + timedelta(minutes=1))
        self.assertEqual(parsed["session"]["distance_m"], 3000.0)
        self.assertEqual(parsed["session"]["elapsed_time_s"], 180.0)
        self.assertEqual(parsed["session"]["timer_time_s"], 170.0)

    def test_fit_parser_and_import_preserve_heart_rate_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write_bikes(repo, standard_bikes())
            intervals_dir = repo / "imports" / "intervals"
            fit_dir = intervals_dir / "fit"
            fit_dir.mkdir(parents=True)
            start_utc = datetime(2026, 9, 2, 11, 0, tzinfo=timezone.utc)
            (fit_dir / "i200.fit").write_bytes(_fit_bytes(start_utc, include_hr=True))
            parsed = read_fit(fit_dir / "i200.fit")
            self.assertEqual([r["heart_rate"] for r in parsed["records"]], [100, 105, 110, 115])
            self.assertEqual(parsed["session"]["avg_heart_rate"], 111)
            self.assertEqual(parsed["session"]["max_heart_rate"], 150)
            metadata = {
                "activities": [{
                    "id": "i200", "source": "POLAR", "type": "Ride",
                    "start_date": "2026-09-02T11:00:00Z",
                    "start_date_local": "2026-09-02T13:00:00",
                    "distance": 3000.0, "moving_time": 170, "elapsed_time": 180,
                }],
                "gear": [],
            }
            (intervals_dir / "activities.json").write_text(json.dumps(metadata), encoding="utf-8")
            result = import_intervals(repo, year=2026)
            self.assertEqual(result["imported"], 1)
            files = list((repo / "activities" / "2026").glob("*.yaml"))
            activity = load_activity(files[0])
            self.assertEqual(activity["metrics"]["avg_heart_rate_bpm"], 111)
            self.assertEqual(activity["metrics"]["max_heart_rate_bpm"], 150)
            self.assertEqual(activity["metrics"]["heart_rate_samples"], 4)

    def test_refresh_metrics_preserves_manual_bike_and_route_extensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write_bikes(repo, standard_bikes())
            intervals_dir = repo / "imports" / "intervals"
            fit_dir = intervals_dir / "fit"
            fit_dir.mkdir(parents=True)
            start_utc = datetime(2026, 9, 2, 11, 0, tzinfo=timezone.utc)
            (fit_dir / "i201.fit").write_bytes(_fit_bytes(start_utc, include_hr=True))
            metadata = {
                "activities": [{
                    "id": "i201", "source": "POLAR", "type": "Ride",
                    "start_date": "2026-09-02T11:00:00Z",
                    "start_date_local": "2026-09-02T13:00:00",
                    "distance": 3000.0, "moving_time": 170, "elapsed_time": 180,
                }],
                "gear": [],
            }
            (intervals_dir / "activities.json").write_text(json.dumps(metadata), encoding="utf-8")
            import_intervals(repo, year=2026)
            target = next((repo / "activities" / "2026").glob("*.yaml"))
            existing = load_activity(target)
            existing["bike"] = "city"
            existing["bike_source"] = "manual"
            existing["route"]["extensions"] = [{"timeline_id": "x", "side": "prefix"}]
            existing["metrics"].pop("avg_heart_rate_bpm", None)
            existing["metrics"].pop("max_heart_rate_bpm", None)
            existing["metrics"].pop("heart_rate_samples", None)
            from rad.model import save_activity
            save_activity(target, existing)

            result = import_intervals(repo, year=2026, refresh_existing=True)
            self.assertEqual(result["refreshed"], 1)
            refreshed = load_activity(target)
            self.assertEqual(refreshed["bike"], "city")
            self.assertEqual(refreshed["bike_source"], "manual")
            self.assertEqual(refreshed["route"]["extensions"], [{"timeline_id": "x", "side": "prefix"}])
            self.assertEqual(refreshed["metrics"]["avg_heart_rate_bpm"], 111)
            self.assertEqual(
                import_intervals(repo, year=2026, refresh_existing=True)["refreshed"], 0
            )

    def test_import_intervals_writes_recorded_activity_and_raw_gear_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write_bikes(repo, standard_bikes())
            intervals_dir = repo / "imports" / "intervals"
            fit_dir = intervals_dir / "fit"
            fit_dir.mkdir(parents=True)
            start_utc = datetime(2026, 9, 2, 11, 0, tzinfo=timezone.utc)
            start_local = "2026-09-02T13:00:00"
            (fit_dir / "i100.fit").write_bytes(_fit_bytes(start_utc))
            metadata = {
                "activities": [
                    {
                        "id": "i100", "source": "POLAR", "type": "Ride",
                        "name": "School run", "start_date": "2026-09-02T11:00:00Z",
                        "start_date_local": start_local, "device_name": "POLAR_ELECTRO",
                        "external_id": "abc.fit", "file_type": "fit", "distance": 3000.0,
                        "moving_time": 170, "elapsed_time": 180,
                        "gear": {"id": "b1"},
                    },
                    {
                        "id": "i101", "source": "STRAVA", "type": "Ride",
                        "start_date_local": "2026-09-03T08:00:00",
                        "_note": "STRAVA activities are not available via the API",
                    },
                    {
                        "id": "i102", "source": "POLAR", "type": "Walk",
                        "start_date_local": "2026-09-03T09:00:00",
                    },
                    {
                        "id": "i103", "source": "POLAR", "type": "Ride",
                        "name": "HR only", "start_date_local": "2026-09-03T10:00:00",
                        "distance": 0,
                    },
                ],
                "gear": [{"id": "b1", "name": "rose"}],
            }
            (intervals_dir / "activities.json").write_text(json.dumps(metadata), encoding="utf-8")

            result = import_intervals(repo, year=2026)
            self.assertEqual(result["imported"], 1)
            self.assertEqual(result["strava_stubs"], 1)
            self.assertEqual(result["skipped_non_cycling"], 1)
            self.assertEqual(result["missing_fit"], 1)  # i103 has no FIT
            files = list((repo / "activities" / "2026").glob("*.yaml"))
            self.assertEqual(len(files), 1)
            activity = load_activity(files[0])
            self.assertEqual(activity["source"], "intervals")
            self.assertEqual(activity["source_id"], "i100")
            self.assertEqual(activity["route"]["quality"], "recorded")
            self.assertEqual(activity["bike"], "unknown")
            self.assertEqual(activity["intervals"]["gear_name"], "rose")
            self.assertEqual(activity["metrics"]["distance_km"], 3.0)
            self.assertEqual(activity["metrics"]["moving_time_s"], 170)
            self.assertEqual(activity["metrics"]["speed_quality"], "measured")

            again = import_intervals(repo, year=2026)
            self.assertEqual(again["skipped_existing"], 1)
            self.assertEqual(again["imported"], 0)


if __name__ == "__main__":
    unittest.main()
