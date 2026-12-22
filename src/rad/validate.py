from __future__ import annotations

from pathlib import Path

from .bikes import load_bikes
from .geo import read_gpx
from .matching import movement_windows, overlap_seconds
from .model import (
    ROUTE_QUALITIES,
    SCHEMA_VERSION,
    SOURCES,
    SPEED_QUALITIES,
    iter_activity_paths,
    load_activity,
)
from .util import parse_dt


def _speed(distance_km: float, moving_s: float) -> float:
    return distance_km / (moving_s / 3600.0)


def validate(root: str | Path, year: int | None = 2026) -> list[str]:
    root = Path(root)
    issues: list[str] = []
    config = load_bikes(root)
    for issue in config.issues:
        issues.append(f"bikes.yaml: {issue}")

    ids: dict[str, Path] = {}
    source_ids: dict[tuple[str, str], str] = {}
    activities: list[tuple[Path, dict]] = []

    for path in iter_activity_paths(root, year):
        try:
            activity = load_activity(path)
        except Exception as exc:
            issues.append(f"{path.name}: cannot read YAML: {exc}")
            continue
        activities.append((path, activity))

    for path, activity in activities:
        aid = activity.get("id")
        label = aid or path.stem
        if not aid:
            issues.append(f"{path.name}: missing id")
        elif aid != path.stem:
            issues.append(f"{path.name}: id {aid!r} does not match filename")
        elif aid in ids:
            issues.append(f"{path.name}: duplicate id (also {ids[aid].name})")
        else:
            ids[aid] = path

        if activity.get("schema") != SCHEMA_VERSION:
            issues.append(f"{label}: schema must be {SCHEMA_VERSION}")

        source = activity.get("source")
        if source not in SOURCES:
            issues.append(f"{label}: invalid source {source!r}")
        sid = activity.get("source_id")
        if not sid:
            issues.append(f"{label}: missing source_id")
        elif (source, str(sid)) in source_ids:
            issues.append(
                f"{label}: duplicate source id {source}/{sid} (also {source_ids[(source, str(sid))]})"
            )
        else:
            source_ids[(source, str(sid))] = label

        try:
            start = parse_dt(activity["start"])
            end = parse_dt(activity["end"])
            if start.tzinfo is None or end.tzinfo is None:
                issues.append(f"{label}: start/end must include a timezone")
            elif end <= start:
                issues.append(f"{label}: end is not after start")
        except Exception as exc:
            issues.append(f"{label}: invalid start/end: {exc}")

        bike = activity.get("bike")
        if bike != "unknown" and bike not in config.bikes:
            issues.append(f"{label}: bike {bike!r} is not registered in bikes.yaml")
        bike_source = str(activity.get("bike_source") or "")
        if bike_source not in {"strava_gear", "manual", "unknown"} and not bike_source.startswith("rule:"):
            issues.append(f"{label}: invalid bike_source {bike_source!r}")
        if bike_source == "unknown" and bike != "unknown":
            issues.append(f"{label}: bike_source is unknown but bike is {bike!r}")

        route = activity.get("route") or {}
        quality = route.get("quality")
        if quality not in ROUTE_QUALITIES:
            issues.append(f"{label}: invalid route.quality {quality!r}")
        route_file = route.get("file")
        if quality in {"recorded", "map_matched", "approximate"}:
            if not route_file:
                issues.append(f"{label}: route.file is required for quality {quality!r}")
            else:
                gpx = path.parent / route_file
                if not gpx.exists():
                    issues.append(f"{label}: missing track file {route_file}")
                else:
                    try:
                        points = read_gpx(gpx)
                        if len(points) < 2:
                            issues.append(f"{label}: track has fewer than two points")
                    except Exception as exc:
                        issues.append(f"{label}: cannot parse track {route_file}: {exc}")
        elif route_file:
            issues.append(f"{label}: route.file should be empty for quality {quality!r}")

        metrics = activity.get("metrics") or {}
        distance = metrics.get("distance_km")
        moving = metrics.get("moving_time_s")
        elapsed = metrics.get("elapsed_time_s")
        if distance is None or float(distance) < 0:
            issues.append(f"{label}: invalid distance_km")
        if moving is None or int(moving) < 0:
            issues.append(f"{label}: invalid moving_time_s")
        if elapsed is not None and int(elapsed) < 0:
            issues.append(f"{label}: invalid elapsed_time_s")
        if metrics.get("speed_quality") not in SPEED_QUALITIES:
            issues.append(f"{label}: invalid speed_quality {metrics.get('speed_quality')!r}")
        for key in ("avg_heart_rate_bpm", "max_heart_rate_bpm"):
            if key in metrics:
                value = metrics[key]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not 20 <= float(value) <= 260
                ):
                    issues.append(f"{label}: invalid {key} {value!r}")
        if "heart_rate_samples" in metrics:
            samples = metrics["heart_rate_samples"]
            if (
                isinstance(samples, bool)
                or not isinstance(samples, int)
                or samples < 0
            ):
                issues.append(f"{label}: invalid heart_rate_samples {samples!r}")
        if distance is not None and moving:
            expected = _speed(float(distance), float(moving))
            recorded = metrics.get("avg_speed_kmh")
            if recorded is None or abs(float(recorded) - expected) > 0.15:
                issues.append(
                    f"{label}: avg_speed_kmh {recorded!r} does not match distance/moving time ({expected:.2f})"
                )

    # Timeline must never duplicate a recorded Strava/intervals.icu ride.
    recorded_intervals = []
    for path, activity in activities:
        if activity.get("source") not in {"strava", "intervals"}:
            continue
        try:
            start = parse_dt(activity["start"])
            end = parse_dt(activity["end"])
            points = []
            route_file = (activity.get("route") or {}).get("file")
            if route_file and (path.parent / route_file).exists():
                points = read_gpx(path.parent / route_file)
            windows = movement_windows(points, start, end)
            recorded_intervals.append(
                (
                    windows,
                    activity.get("id"),
                    activity.get("source"),
                )
            )
        except Exception:
            continue
    for _, activity in activities:
        if activity.get("source") != "timeline":
            continue
        try:
            start = parse_dt(activity["start"])
            end = parse_dt(activity["end"])
        except Exception:
            continue
        for windows, s_id, s_source in recorded_intervals:
            overlap = overlap_seconds(start, end, windows)
            if overlap > 60:
                issues.append(
                    f"{activity.get('id')}: Timeline ride overlaps {s_source} ride {s_id} by {int(overlap)} s"
                )
                break

    return issues
