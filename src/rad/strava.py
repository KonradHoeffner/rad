from __future__ import annotations

import csv
import gzip
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from .bikes import BikeConfig, apply_bikes, load_bikes
from .geo import read_gpx
from .model import SCHEMA_VERSION, activity_id, load_activity, save_activity
from .util import LOCAL_TZ, iso, parse_dt, round_or_none, to_local

CYCLING_TYPES = {
    "Ride",
    "VirtualRide",
    "EBikeRide",
    "EMountainBikeRide",
    "GravelRide",
    "MountainBikeRide",
    "Handcycle",
    "Velomobile",
}
VIRTUAL_TYPES = {"VirtualRide"}

DATE_FORMATS = (
    "%b %d, %Y, %I:%M:%S %p",
    "%b %d, %Y %I:%M:%S %p",
    "%b %d, %Y, %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)



def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_duration(value: str) -> float | None:
    text = value.strip().lower()
    if not text:
        return None
    if text.endswith("s") and text[:-1].replace(".", "", 1).isdigit():
        return float(text[:-1])
    if ":" in text:
        parts = text.split(":")
        try:
            numbers = [float(part) for part in parts]
        except ValueError:
            return None
        total = 0.0
        for number in numbers:
            total = total * 60.0 + number
        return total
    match = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s)?", text)
    if match and any(match.groups()):
        hours, minutes, seconds = (float(x or 0) for x in match.groups())
        return hours * 3600.0 + minutes * 60.0 + seconds
    return None


def _parse_distance_km(value: str) -> float | None:
    text = value.strip().lower()
    if not text:
        return None
    match = re.match(r"([\d.,]+)\s*(km|m)?\b", text)
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    unit = match.group(2)
    if unit == "m":
        return number / 1000.0
    if unit == "km":
        return number
    # Bare numbers in Strava's extension CSV are kilometres.
    return number


def _parse_elevation_m(value: str) -> float | None:
    text = value.strip().lower()
    if not text:
        return None
    match = re.match(r"([\d.,]+)\s*(km|m)?\b", text)
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    if match.group(2) == "km":
        number *= 1000.0
    return number


def _read_gpx_heart_rate(path: Path) -> dict:
    samples: list[float] = []
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return {}
    for element in root.iter():
        if _localname(element.tag) != "trkpt":
            continue
        for child in element.iter():
            if _localname(child.tag) == "hr" and child.text:
                try:
                    value = float(child.text.strip())
                except ValueError:
                    continue
                if 20.0 <= value <= 260.0:
                    samples.append(value)
                break
    if not samples:
        return {}
    return {
        "avg_heart_rate_bpm": int(round(sum(samples) / len(samples))),
        "max_heart_rate_bpm": int(round(max(samples))),
        "heart_rate_samples": len(samples),
    }


def _cell(row: dict, *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return ""


def _float(row: dict, *names: str) -> float | None:
    value = _cell(row, *names)
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_strava_datetime(value: str) -> datetime:
    text = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=LOCAL_TZ)
        except ValueError:
            continue
    return to_local(parse_dt(text))


def _locate_export(path: Path) -> tuple[Path, tempfile.TemporaryDirectory | None, Path]:
    """Return (csv_path, tempdir_to_keep_alive, export_base_dir)."""
    path = path.expanduser().resolve()
    if path.is_dir():
        csvs = sorted(path.rglob("activities.csv"))
        if not csvs:
            raise FileNotFoundError(f"no activities.csv below {path}")
        csv_path = csvs[0]
        return csv_path, None, csv_path.parent

    if path.suffix.lower() == ".zip":
        tmp = tempfile.TemporaryDirectory(prefix="rad-strava-")
        with zipfile.ZipFile(path) as archive:
            archive.extractall(tmp.name)
        return _locate_export(Path(tmp.name))[0], tmp, Path(tmp.name)

    if path.name.casefold() == "activities.csv" or path.suffix.lower() == ".csv":
        base = path.parent
        return path, None, base
    raise ValueError(f"expected a Strava export directory, zip archive, or activities.csv: {path}")


def _find_track(base: Path, filename: str) -> Path | None:
    if not filename:
        return None
    normalized = filename.replace("\\", "/").strip("/")
    candidates = [base / normalized]
    if base.parent != base:
        candidates.append(base.parent / normalized)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    name = Path(normalized).name
    for candidate in base.rglob(name):
        if candidate.is_file():
            return candidate
    return None


def _import_track(
    source: Path,
    target_gpx: Path,
) -> tuple[bool, str | None]:
    """Copy a GPX track to target_gpx, validating that it has usable points."""
    target_gpx.parent.mkdir(parents=True, exist_ok=True)
    if source.name.endswith(".gpx.gz"):
        with gzip.open(source, "rb") as src, open(target_gpx, "wb") as dst:
            shutil.copyfileobj(src, dst)
    elif source.suffix.lower() == ".gpx":
        shutil.copyfile(source, target_gpx)
    else:
        return False, f"unsupported track format {source.name}"
    try:
        points = read_gpx(target_gpx)
    except Exception as exc:  # malformed XML in an export should not abort everything
        target_gpx.unlink(missing_ok=True)
        return False, f"could not parse {source.name}: {exc}"
    if len(points) < 2:
        target_gpx.unlink(missing_ok=True)
        return False, f"{source.name} has fewer than two track points"
    return True, None


def _is_extension_format(fieldnames: list[str] | None) -> bool:
    names = set(fieldnames or [])
    return (
        "Sport" in names
        and "File" in names
        and "Date (YYYY-MM-DD)" in names
        and "Activity Date" not in names
    )


def import_strava(
    root: str | Path,
    export_path: str | Path,
    year: int | None = 2026,
    replace: bool = False,
) -> dict:
    root = Path(root)
    config: BikeConfig = load_bikes(root)
    csv_path, tmp, base = _locate_export(Path(export_path))
    stats = {
        "rows": 0,
        "imported": 0,
        "skipped_existing": 0,
        "skipped_year": 0,
        "skipped_type": 0,
        "missing_track": 0,
        "track_errors": [],
        "unmapped_gears": set(),
        "imported_ids": [],
    }
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                raise ValueError(f"{csv_path} has no header row")
            extension_format = _is_extension_format(reader.fieldnames)
            for row in reader:
                stats["rows"] += 1
                if extension_format:
                    activity_type = _cell(row, "Sport", "Type")
                else:
                    activity_type = _cell(row, "Activity Type", "Type")
                if activity_type not in CYCLING_TYPES:
                    stats["skipped_type"] += 1
                    continue

                track_src: Path | None = None
                points = []
                elevation_m: float | None = None
                if extension_format:
                    source_id = _cell(row, "Activity ID", "Activity Id", "ID")
                    track_src = _find_track(base, _cell(row, "File"))
                    if not track_src or activity_type in VIRTUAL_TYPES:
                        stats["missing_track"] += 1
                        continue
                    try:
                        points = read_gpx(track_src)
                    except Exception as exc:
                        stats["track_errors"].append(
                            f"{source_id or track_src.name}: could not parse {track_src.name}: {exc}"
                        )
                        continue
                    timed = [point.time for point in points if point.time is not None]
                    if len(points) < 2 or len(timed) < 2:
                        stats["missing_track"] += 1
                        continue
                    start = timed[0]
                    end = timed[-1]
                    if end < start:
                        start, end = end, start
                    if year is not None and to_local(start).year != year:
                        stats["skipped_year"] += 1
                        continue
                    if not source_id:
                        source_id = start.strftime("%Y%m%d%H%M%S")
                    elapsed_s = (end - start).total_seconds()
                    moving_s = _parse_duration(_cell(row, "Time")) or elapsed_s
                    if moving_s > elapsed_s:
                        moving_s = elapsed_s
                    distance_km = _parse_distance_km(_cell(row, "Distance")) or 0.0
                    elevation_m = _parse_elevation_m(_cell(row, "Elevation"))
                    gear = ""
                else:
                    date_text = _cell(row, "Activity Date")
                    if not date_text:
                        continue
                    start = _parse_strava_datetime(date_text)
                    if year is not None and to_local(start).year != year:
                        stats["skipped_year"] += 1
                        continue
                    source_id = _cell(row, "Activity ID", "Activity Id", "ID")
                    if not source_id:
                        source_id = start.strftime("%Y%m%d%H%M%S")
                    elapsed_s = _float(row, "Elapsed Time") or 0.0
                    moving_s = _float(row, "Moving Time") or elapsed_s
                    distance_km = _float(row, "Distance") or 0.0
                    elevation_m = _float(row, "Elevation Gain")
                    end = start + timedelta(seconds=elapsed_s)
                    gear = _cell(row, "Activity Gear", "Gear")
                    track_src = _find_track(base, _cell(row, "Filename"))

                aid = activity_id("strava", start, source_id)
                target_yaml = root / "activities" / str(to_local(start).year) / f"{aid}.yaml"
                if target_yaml.exists() and not replace:
                    stats["skipped_existing"] += 1
                    continue

                resolved_gear = config.resolve(gear)
                if gear and not resolved_gear:
                    stats["unmapped_gears"].add(gear)

                route_rel: str | None = None
                route_quality = (
                    "virtual" if activity_type in VIRTUAL_TYPES else "unavailable"
                )
                confidence = "high" if activity_type not in VIRTUAL_TYPES else "n/a"
                hr_metrics: dict = {}
                if extension_format:
                    target_gpx = target_yaml.parent / "tracks" / f"{aid}.gpx"
                    ok, error = _import_track(track_src, target_gpx)
                    if ok:
                        route_rel = f"tracks/{aid}.gpx"
                        route_quality = "recorded"
                        hr_metrics = _read_gpx_heart_rate(target_gpx)
                    elif error:
                        stats["track_errors"].append(f"{aid}: {error}")
                        stats["missing_track"] += 1
                        continue
                elif track_src and activity_type not in VIRTUAL_TYPES:
                    target_gpx = target_yaml.parent / "tracks" / f"{aid}.gpx"
                    ok, error = _import_track(track_src, target_gpx)
                    if ok:
                        route_rel = f"tracks/{aid}.gpx"
                        route_quality = "recorded"
                        confidence = "high"
                    elif error:
                        stats["track_errors"].append(f"{aid}: {error}")
                elif activity_type not in VIRTUAL_TYPES:
                    stats["missing_track"] += 1

                avg_speed = None
                if moving_s and distance_km:
                    avg_speed = round(distance_km / (moving_s / 3600.0), 2)

                activity = {
                    "schema": SCHEMA_VERSION,
                    "id": aid,
                    "source": "strava",
                    "source_id": source_id,
                    "name": (
                        _cell(row, "Title") or None
                        if extension_format
                        else _cell(row, "Activity Name") or None
                    ),
                    "activity_type": activity_type,
                    "start": iso(start),
                    "end": iso(end),
                    "gear": gear or None,
                    "bike": "unknown",
                    "bike_source": "unknown",
                    "route": {
                        "file": route_rel,
                        "quality": route_quality,
                        "confidence": confidence,
                    },
                    "metrics": {
                        "distance_km": round(distance_km, 3),
                        "moving_time_s": int(round(moving_s)),
                        "elapsed_time_s": int(round(elapsed_s)),
                        "elevation_gain_m": round_or_none(elevation_m, 1),
                        "avg_speed_kmh": avg_speed,
                        "speed_quality": "measured",
                        **hr_metrics,
                    },
                }
                apply_bikes(activity, config, target_yaml.parent)
                save_activity(target_yaml, activity)
                stats["imported"] += 1
                stats["imported_ids"].append(aid)
    finally:
        if tmp is not None:
            tmp.cleanup()

    stats["unmapped_gears"] = sorted(stats["unmapped_gears"])
    return stats
