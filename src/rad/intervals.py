from __future__ import annotations

import base64
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .bikes import BikeConfig, apply_bikes, load_bikes
from .fit import read_fit
from .geo import TrackPoint, elevation_gain_m, track_distance_m, write_gpx
from .model import SCHEMA_VERSION, activity_id, load_activity, save_activity
from .util import iso, parse_dt, round_or_none, to_local

API_BASE = "https://intervals.icu/api/v1"
ATHLETE_ID = "0"
USER_AGENT = "rad/0.1"
CYCLING_TYPES = {
    "Ride", "VirtualRide", "EBikeRide", "EMountainBikeRide",
    "GravelRide", "MountainBikeRide", "Handcycle", "Velomobile",
}
VIRTUAL_TYPES = {"VirtualRide"}


def api_key_from_env() -> str:
    key = os.environ.get("INTERVALS", "").strip()
    if not key:
        raise ValueError(
            "INTERVALS API key not found. Export INTERVALS (e.g. source ~/.zshrc.local) first."
        )
    return key


def _request(method: str, path: str, key: str, timeout_s: float = 30.0) -> bytes:
    token = base64.b64encode(f"API_KEY:{key}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        f"{API_BASE}{path}",
        method=method,
        headers={"Authorization": f"Basic {token}", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return response.read()


def _request_json(path: str, key: str, timeout_s: float = 30.0):
    return json.loads(_request("GET", path, key, timeout_s=timeout_s).decode("utf-8"))


def sync_intervals(
    root: str | Path,
    year: int = 2026,
    api_key: str | None = None,
    download_fit: bool = True,
    force: bool = False,
    timeout_s: float = 30.0,
) -> dict:
    """Fetch non-Strava activity metadata/gear from intervals.icu and download FIT files.

    Strava-sourced intervals.icu activities are returned as stubs without route
    geometry; they are recorded in metadata but never downloaded.
    """
    root = Path(root)
    key = api_key or api_key_from_env()
    target_dir = root / "imports" / "intervals"
    fit_dir = target_dir / "fit"
    target_dir.mkdir(parents=True, exist_ok=True)
    fit_dir.mkdir(parents=True, exist_ok=True)

    query = urllib.parse.urlencode({"oldest": f"{year}-01-01", "newest": f"{year}-12-31"})
    activities = _request_json(f"/athlete/{ATHLETE_ID}/activities?{query}", key, timeout_s)
    gear = _request_json(f"/athlete/{ATHLETE_ID}/gear", key, timeout_s)
    if not isinstance(activities, list):
        raise ValueError("unexpected intervals.icu activities response")
    if not isinstance(gear, list):
        gear = []

    stats = {
        "activities": len(activities),
        "strava_stubs": sum(1 for a in activities if a.get("source") == "STRAVA"),
        "non_strava": sum(1 for a in activities if a.get("source") != "STRAVA"),
        "cycling": 0,
        "non_cycling": 0,
        "downloaded": 0,
        "already_present": 0,
        "download_failed": 0,
        "errors": [],
    }
    for activity in activities:
        if activity.get("source") == "STRAVA":
            continue
        if activity.get("type") not in CYCLING_TYPES:
            stats["non_cycling"] += 1
            continue
        stats["cycling"] += 1
        if not download_fit:
            continue
        aid = str(activity.get("id") or "")
        if not aid:
            continue
        destination = fit_dir / f"{aid}.fit"
        if destination.exists() and destination.stat().st_size > 0 and not force:
            stats["already_present"] += 1
            continue
        try:
            data = _request("GET", f"/activity/{urllib.parse.quote(aid)}/file", key, timeout_s)
            if len(data) < 14 or data[8:12] != b".FIT":
                raise ValueError("response is not a FIT file")
            destination.write_bytes(data)
            stats["downloaded"] += 1
        except Exception as exc:
            stats["download_failed"] += 1
            stats["errors"].append(f"{aid}: {exc}")

    metadata = {
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "year": year,
        "athlete_id": ATHLETE_ID,
        "activities": activities,
        "gear": gear,
    }
    metadata_path = target_dir / "activities.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats["metadata_path"] = str(metadata_path)
    stats["fit_dir"] = str(fit_dir)
    return stats


def _heart_rate_metrics(
    session: dict, records: list[dict], activity_meta: dict
) -> dict:
    """Extract compact heart-rate metrics from a FIT session/records when available."""
    samples = [
        int(record["heart_rate"])
        for record in records
        if record.get("heart_rate") is not None
    ]
    avg = session.get("avg_heart_rate")
    if avg is None:
        avg = activity_meta.get("average_heartrate")
    if avg is None and samples:
        avg = sum(samples) / len(samples)
    max_hr = session.get("max_heart_rate")
    if max_hr is None:
        max_hr = activity_meta.get("max_heartrate")
    if max_hr is None and samples:
        max_hr = max(samples)
    result: dict = {}
    if avg is not None:
        result["avg_heart_rate_bpm"] = int(round(float(avg)))
    if max_hr is not None:
        result["max_heart_rate_bpm"] = int(round(float(max_hr)))
    if samples:
        result["heart_rate_samples"] = len(samples)
    return result


def import_intervals(
    root: str | Path,
    year: int | None = 2026,
    replace: bool = False,
    metadata_path: str | Path | None = None,
    fit_dir: str | Path | None = None,
    refresh_existing: bool = False,
) -> dict:
    """Import downloaded intervals.icu POLAR/device FIT rides as recorded activities.

    ``refresh_existing`` updates heart-rate metrics of already imported files from
    their FIT files while preserving curated bike assignments and route edits.
    """
    root = Path(root)
    if metadata_path is None:
        metadata_path = root / "imports" / "intervals" / "activities.json"
    metadata_path = Path(metadata_path)
    if not metadata_path.exists():
        raise FileNotFoundError(
            f"no intervals.icu metadata at {metadata_path}; run 'sync-intervals' first"
        )
    if fit_dir is None:
        fit_dir = root / "imports" / "intervals" / "fit"
    fit_dir = Path(fit_dir)
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    activities = metadata.get("activities") or []
    gear_names = {
        str(item.get("id")): item.get("name")
        for item in metadata.get("gear") or []
        if isinstance(item, dict) and item.get("id")
    }
    config: BikeConfig = load_bikes(root)
    if config.issues:
        raise ValueError("bikes.yaml is invalid:\n" + "\n".join(config.issues))

    stats = {
        "activities": 0,
        "strava_stubs": 0,
        "skipped_non_cycling": 0,
        "skipped_year": 0,
        "skipped_existing": 0,
        "refreshed": 0,
        "missing_fit": 0,
        "no_gps": 0,
        "virtual": 0,
        "imported": 0,
        "track_errors": [],
        "imported_ids": [],
        "unmapped_gears": set(),
    }
    for activity in activities:
        stats["activities"] += 1
        if activity.get("source") == "STRAVA":
            stats["strava_stubs"] += 1
            continue
        activity_type = str(activity.get("type") or "")
        if activity_type not in CYCLING_TYPES:
            stats["skipped_non_cycling"] += 1
            continue
        start_raw = activity.get("start_date") or activity.get("start_date_local")
        if not start_raw:
            continue
        start = parse_dt(start_raw)
        if year is not None and to_local(start).year != year:
            stats["skipped_year"] += 1
            continue
        source_id = str(activity.get("id") or "")
        if not source_id:
            continue
        aid = activity_id("intervals", start, source_id)
        target_yaml = root / "activities" / str(to_local(start).year) / f"{aid}.yaml"
        fit_path = fit_dir / f"{source_id}.fit"
        if target_yaml.exists() and not replace:
            stats["skipped_existing"] += 1
            if refresh_existing:
                if not fit_path.exists():
                    stats["missing_fit"] += 1
                    continue
                try:
                    existing = load_activity(target_yaml)
                    parsed = read_fit(fit_path)
                except Exception as exc:
                    stats["track_errors"].append(f"{aid}: cannot refresh HR: {exc}")
                    continue
                hr_metrics = _heart_rate_metrics(
                    parsed.get("session") or {},
                    parsed.get("records") or [],
                    activity,
                )
                metrics = existing.get("metrics")
                if isinstance(metrics, dict) and hr_metrics:
                    changed = any(
                        metrics.get(key) != value for key, value in hr_metrics.items()
                    )
                    if changed:
                        metrics.update(hr_metrics)
                        save_activity(target_yaml, existing)
                        stats["refreshed"] += 1
            continue

        if not fit_path.exists():
            stats["missing_fit"] += 1
            stats["track_errors"].append(f"{aid}: missing FIT file {fit_path.name}")
            continue
        try:
            parsed = read_fit(fit_path)
        except Exception as exc:
            stats["track_errors"].append(f"{aid}: cannot parse FIT: {exc}")
            continue

        session = parsed.get("session") or {}
        points: list[TrackPoint] = []
        for record in parsed.get("records") or []:
            lat = record.get("lat")
            lon = record.get("lon")
            timestamp = record.get("timestamp")
            if lat is None or lon is None or timestamp is None:
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            points.append(TrackPoint(float(lat), float(lon), record.get("ele"), timestamp))

        elapsed_s = int(
            session.get("elapsed_time_s")
            or activity.get("elapsed_time")
            or activity.get("moving_time")
            or 0
        )
        moving_s = int(
            session.get("timer_time_s")
            or activity.get("moving_time")
            or elapsed_s
        )
        if elapsed_s <= 0 and points:
            elapsed_s = int((points[-1].time - points[0].time).total_seconds())
        if moving_s <= 0:
            moving_s = elapsed_s
        session_distance_m = session.get("distance_m")
        distance_km = (
            float(session_distance_m) / 1000.0
            if session_distance_m not in (None, 0)
            else float(activity.get("distance") or 0.0) / 1000.0
        )
        if distance_km <= 0 and len(points) >= 2:
            distance_km = track_distance_m(points) / 1000.0
        end = start.replace(microsecond=0) + timedelta(seconds=elapsed_s)

        is_virtual = bool(activity.get("trainer")) or activity_type in VIRTUAL_TYPES
        route_rel: str | None = None
        route_quality = "virtual" if is_virtual else "unavailable"
        confidence = "n/a"
        if len(points) >= 2 and not is_virtual:
            gpx_path = target_yaml.parent / "tracks" / f"{aid}.gpx"
            write_gpx(gpx_path, points, name=str(activity.get("name") or f"Intervals ride {source_id}"))
            route_rel = f"tracks/{aid}.gpx"
            route_quality = "recorded"
            confidence = "high"
        elif is_virtual:
            stats["virtual"] += 1
        else:
            stats["no_gps"] += 1
            if distance_km <= 0:
                continue

        elevation = session.get("total_ascent_m")
        if elevation is None and points:
            elevation = elevation_gain_m(points)
        avg_speed = round(distance_km / (moving_s / 3600.0), 2) if moving_s and distance_km else None
        hr_metrics = _heart_rate_metrics(session, parsed.get("records") or [], activity)
        gear_id = (activity.get("gear") or {}).get("id") or activity.get("gear_id")
        gear_name = gear_names.get(str(gear_id)) if gear_id else None
        intervals_meta = {
            "activity_id": source_id,
            "source": activity.get("source"),
            "device_name": activity.get("device_name"),
            "external_id": activity.get("external_id"),
            "file_type": activity.get("file_type"),
            "gear_id": gear_id,
            "gear_name": gear_name,
        }
        if gear_name and not config.resolve(gear_name):
            stats["unmapped_gears"].add(str(gear_name))
        record = {
            "schema": SCHEMA_VERSION,
            "id": aid,
            "source": "intervals",
            "source_id": source_id,
            "name": activity.get("name") or None,
            "activity_type": activity_type,
            "start": iso(start),
            "end": iso(end),
            "bike": "unknown",
            "bike_source": "unknown",
            "route": {
                "file": route_rel,
                "quality": route_quality,
                "confidence": confidence,
            },
            "metrics": {
                "distance_km": round(distance_km, 3),
                "moving_time_s": moving_s,
                "elapsed_time_s": elapsed_s,
                "elevation_gain_m": round_or_none(elevation, 1),
                "avg_speed_kmh": avg_speed,
                "speed_quality": "measured",
                **hr_metrics,
            },
            "intervals": intervals_meta,
        }
        # intervals.icu gear is frequently the default/primary bike; keep it as
        # raw metadata only and assign bikes through explicit rules/manual review.
        apply_bikes(record, config, target_yaml.parent)
        save_activity(target_yaml, record)
        stats["imported"] += 1
        stats["imported_ids"].append(aid)

    stats["unmapped_gears"] = sorted(stats["unmapped_gears"])
    return stats
