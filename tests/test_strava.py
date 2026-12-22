from __future__ import annotations

import csv
import tempfile
import unittest
import zipfile
from pathlib import Path

from rad.geo import TrackPoint, write_gpx
from rad.model import load_activity
from rad.strava import import_strava
from support import make_repo

HEADER = [
    "Activity ID",
    "Activity Date",
    "Activity Name",
    "Activity Type",
    "Activity Gear",
    "Filename",
    "Elapsed Time",
    "Moving Time",
    "Distance",
    "Elevation Gain",
]
ROWS = [
    ["101", "Jan 5, 2026, 9:00:00 AM", "Morning Ride", "Ride", "City bike", "activities/101.gpx", "3900", "3600", "15.0", "50"],
    ["102", "Jan 6, 2026, 6:00:00 PM", "Trainer", "VirtualRide", "Road bike", "", "1800", "1800", "12.0", "0"],
    ["103", "Jan 7, 2026, 6:00:00 PM", "Run", "Run", "", "", "1200", "1200", "5.0", "10"],
    ["104", "Dec 31, 2025, 9:00:00 AM", "Old ride", "Ride", "Road bike", "activities/101.gpx", "3600", "3600", "20.0", "100"],
    ["105", "Feb 1, 2026, 9:00:00 AM", "Mystery gear", "Ride", "Some new bike", "activities/missing.gpx", "3000", "3000", "10.0", "20"],
]


def make_strava_export(base: Path) -> Path:
    export = base / "export"
    (export / "activities").mkdir(parents=True)
    with open(export / "activities.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(ROWS)
    write_gpx(
        export / "activities" / "101.gpx",
        [
            TrackPoint(51.34, 12.37, 100.0, None),
            TrackPoint(51.341, 12.371, 102.0, None),
        ],
    )
    return export


class StravaTests(unittest.TestCase):
    def test_import_directory_filters_and_maps_gear(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = make_repo(base / "repo")
            export = make_strava_export(base)
            result = import_strava(repo, export, year=2026)
            self.assertEqual(result["rows"], 5)
            self.assertEqual(result["imported"], 3)
            self.assertEqual(result["skipped_type"], 1)
            self.assertEqual(result["skipped_year"], 1)
            self.assertEqual(result["missing_track"], 1)
            self.assertEqual(result["unmapped_gears"], ["Some new bike"])

            yaml_files = sorted((repo / "activities" / "2026").glob("*.yaml"))
            self.assertEqual(len(yaml_files), 3)
            by_source = {p.stem.rsplit("-", 1)[-1]: load_activity(p) for p in yaml_files}

            ride = by_source["101"]
            self.assertEqual(ride["source"], "strava")
            self.assertEqual(ride["bike"], "city")
            self.assertEqual(ride["bike_source"], "strava_gear")
            self.assertEqual(ride["route"]["quality"], "recorded")
            self.assertEqual(ride["metrics"]["distance_km"], 15.0)
            self.assertEqual(ride["metrics"]["moving_time_s"], 3600)
            self.assertEqual(ride["metrics"]["avg_speed_kmh"], 15.0)
            self.assertTrue((yaml_files[0].parent / ride["route"]["file"]).exists())
            self.assertEqual(ride["start"], "2026-01-05T09:00:00+01:00")

            virtual = by_source["102"]
            self.assertEqual(virtual["route"]["quality"], "virtual")
            self.assertIsNone(virtual["route"]["file"])
            self.assertEqual(virtual["bike"], "road")

            missing = by_source["105"]
            self.assertEqual(missing["route"]["quality"], "unavailable")
            self.assertEqual(missing["bike"], "unknown")
            self.assertEqual(missing["gear"], "Some new bike")

            again = import_strava(repo, export, year=2026)
            self.assertEqual(again["imported"], 0)
            self.assertEqual(again["skipped_existing"], 3)

    def test_import_zip_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = make_repo(base / "repo")
            export = make_strava_export(base)
            archive = base / "strava-export.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                for path in export.rglob("*"):
                    if path.is_file():
                        zf.write(path, Path("strava_export") / path.relative_to(export))
            result = import_strava(repo, archive, year=2026)
            self.assertEqual(result["imported"], 3)


if __name__ == "__main__":
    unittest.main()


EXTENSION_HEADER = [
    "Activity ID",
    "URL",
    "File",
    "Date (YYYY-MM-DD)",
    "Sport",
    "Date",
    "Title",
    "Time",
    "Distance",
    "Elevation",
]


def make_extension_export(base: Path) -> Path:
    export = base / "extension_export"
    export.mkdir(parents=True)
    with open(export / "activities.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(EXTENSION_HEADER)
        writer.writerow([
            "900", "https://www.strava.com/activities/900", "strava_900.gpx",
            "2026-09-02", "Ride", "Wed, 09/02/2026", "Test Runde",
            "8:20", "1.5 km", "18 m",
        ])
        writer.writerow([
            "901", "https://www.strava.com/activities/901", "strava_901.gpx",
            "2026-09-02", "Walk", "Wed, 09/02/2026", "Spaziergang",
            "20:00", "1.0 km", "5 m",
        ])
    (export / "strava_900.gpx").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<gpx creator="StravaGPX" version="1.1"
 xmlns="http://www.topografix.com/GPX/1/1"
 xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
 <trk><name>Test Runde</name><trkseg>
  <trkpt lat="51.3400000" lon="12.3700000"><ele>120.0</ele>
   <time>2026-09-02T10:00:00Z</time>
   <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>120</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions>
  </trkpt>
  <trkpt lat="51.3410000" lon="12.3710000"><ele>122.0</ele>
   <time>2026-09-02T10:05:00Z</time>
   <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>140</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions>
  </trkpt>
  <trkpt lat="51.3420000" lon="12.3720000"><ele>121.0</ele>
   <time>2026-09-02T10:10:00Z</time>
   <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>130</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions>
  </trkpt>
 </trkseg></trk>
</gpx>
""",
        encoding="utf-8",
    )
    return export


class StravaExtensionTests(unittest.TestCase):
    def test_import_extension_csv_with_hr_and_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = make_repo(base / "repo")
            export = make_extension_export(base)
            result = import_strava(repo, export, year=2026)
            self.assertEqual(result["rows"], 2)
            self.assertEqual(result["imported"], 1)
            self.assertEqual(result["skipped_type"], 1)
            self.assertEqual(result["missing_track"], 0)

            path = next((repo / "activities" / "2026").glob("*strava-900.yaml"))
            ride = load_activity(path)
            self.assertEqual(ride["id"], "2026-09-02T1200-strava-900")
            self.assertEqual(ride["name"], "Test Runde")
            self.assertEqual(ride["source_id"], "900")
            self.assertEqual(ride["route"]["quality"], "recorded")
            self.assertTrue((path.parent / ride["route"]["file"]).exists())
            metrics = ride["metrics"]
            self.assertEqual(metrics["distance_km"], 1.5)
            self.assertEqual(metrics["moving_time_s"], 500)
            self.assertEqual(metrics["elapsed_time_s"], 600)
            self.assertEqual(metrics["elevation_gain_m"], 18.0)
            self.assertEqual(metrics["avg_speed_kmh"], 10.8)
            self.assertEqual(metrics["avg_heart_rate_bpm"], 130)
            self.assertEqual(metrics["max_heart_rate_bpm"], 140)
            self.assertEqual(metrics["heart_rate_samples"], 3)

            again = import_strava(repo, export, year=2026)
            self.assertEqual(again["imported"], 0)
            self.assertEqual(again["skipped_existing"], 1)
