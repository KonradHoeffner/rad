from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import yaml

from rad.geo import TrackPoint, write_gpx
from rad.site import build_site
from support import make_repo


def _write_ride(root: Path, year: int, aid: str, points: list[TrackPoint]) -> None:
    year_dir = root / "activities" / str(year)
    track = year_dir / "tracks" / f"{aid}.gpx"
    write_gpx(track, points, name=aid)
    activity = {
        "schema": 1,
        "id": aid,
        "source": "strava",
        "source_id": aid,
        "name": None,
        "activity_type": "Ride",
        "start": f"{year}-05-02T10:00:00+02:00",
        "end": f"{year}-05-02T11:00:00+02:00",
        "bike": "rose",
        "bike_source": "manual",
        "route": {"file": f"tracks/{aid}.gpx", "quality": "recorded", "confidence": "high"},
        "metrics": {
            "distance_km": 1.2,
            "moving_time_s": 300,
            "elapsed_time_s": 300,
            "elevation_gain_m": None,
            "avg_speed_kmh": 14.4,
            "speed_quality": "measured",
        },
    }
    year_dir.mkdir(parents=True, exist_ok=True)
    (year_dir / f"{aid}.yaml").write_text(
        yaml.safe_dump(activity, sort_keys=False), encoding="utf-8"
    )


class SiteTests(unittest.TestCase):
    def test_build_site_includes_landing_map_and_reports_without_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            when = datetime(2026, 5, 2, 8, 0, tzinfo=timezone.utc)
            _write_ride(
                root,
                2026,
                "2026-05-02T1000-strava-1",
                [TrackPoint(51.340, 12.370, time=when), TrackPoint(51.341, 12.375, time=when)],
            )
            reports = root / "reports"
            (reports / "clusters" / "2026-all").mkdir(parents=True)
            (reports / "video").mkdir(parents=True)
            (reports / "2026.md").write_text("# Bericht 2026\n\nText.\n", encoding="utf-8")
            (reports / "plot.png").write_bytes(b"png")
            (reports / "clusters" / "2026-all" / "summary.md").write_text(
                "# Summary\n\n![Plot](../../plot.png)\n", encoding="utf-8"
            )
            (reports / "clusters" / "gallery.html").write_text(
                "<!doctype html><title>Gallery</title>", encoding="utf-8"
            )
            (reports / "video" / "draft.mp4").write_bytes(b"video")

            out = Path(tmp) / "site"
            result = build_site(root, out)

            index = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("1 Fahrten", index)
            self.assertIn("1,2 km", index)
            self.assertIn("report.html?path=reports/2026.md", index)
            self.assertIn("reports/clusters/gallery.html", index)
            self.assertIn("report.html?path=reports/clusters/2026-all/summary.md", index)

            map_html = (out / "map.html").read_text(encoding="utf-8")
            self.assertIn('fetch("data/map-data.json")', map_html)
            self.assertIn('href="index.html"', map_html)
            payload = json.loads((out / "data" / "map-data.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["rides"], 1)
            self.assertEqual(payload["rides"]["features"][0]["properties"]["bike"], "rose")

            self.assertIn("marked", (out / "report.html").read_text(encoding="utf-8"))
            self.assertTrue((out / "reports" / "2026.md").is_file())
            self.assertTrue((out / "reports" / "plot.png").is_file())
            self.assertTrue((out / "reports" / "clusters" / "gallery.html").is_file())
            self.assertTrue((out / "reports" / "clusters" / "2026-all" / "summary.md").is_file())
            self.assertFalse((out / "reports" / "video").exists())
            self.assertTrue((out / ".nojekyll").is_file())
            self.assertEqual(result["rides"], 1)
            self.assertEqual(result["reports"], 2)

    def test_build_site_refuses_repository_root_as_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(Path(tmp) / "repo")
            with self.assertRaises(ValueError):
                build_site(root, root)


if __name__ == "__main__":
    unittest.main()
