from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .geo import TrackPoint, haversine_m, read_gpx, track_distance_m
from .model import load_activity, save_activity, track_path_for
from .util import iso, parse_dt, round_or_none

DEFAULT_EXTENSION_SETTINGS = {
    "min_extension_s": 120.0,
    "min_extension_km": 0.15,
    "max_boundary_distance_m": 250.0,
    "min_extension_speed_kmh": 3.0,
    "max_extension_speed_kmh": 35.0,
    "max_track_speed_kmh": 55.0,
    "min_probability": 0.7,
}


def interpolate_point_at_time(points: list[TrackPoint], when: datetime) -> TrackPoint | None:
    """Interpolate a track position at an exact timestamp, or None if outside coverage."""
    timed = [point for point in points if point.time is not None]
    if not timed:
        return None
    if when <= timed[0].time:
        if when == timed[0].time:
            return TrackPoint(timed[0].lat, timed[0].lon, timed[0].ele, when)
        return None
    if when >= timed[-1].time:
        if when == timed[-1].time:
            return TrackPoint(timed[-1].lat, timed[-1].lon, timed[-1].ele, when)
        return None
    for a, b in zip(timed, timed[1:]):
        if a.time <= when <= b.time:
            span = (b.time - a.time).total_seconds()
            if span <= 0:
                return TrackPoint(a.lat, a.lon, a.ele, when)
            fraction = (when - a.time).total_seconds() / span
            lat = a.lat + (b.lat - a.lat) * fraction
            lon = a.lon + (b.lon - a.lon) * fraction
            ele = (
                a.ele + (b.ele - a.ele) * fraction
                if a.ele is not None and b.ele is not None
                else None
            )
            return TrackPoint(lat, lon, ele, when)
    return None


def find_timeline_track(
    root: str | Path,
    year: int,
    candidate: dict,
) -> tuple[list[TrackPoint], str, str]:
    """Locate the best available geometry for a Timeline candidate.

    Preference: current activity GPX, newest archived/superseded GPX, raw anchors.
    Returns (points, quality, source_description).
    """
    root = Path(root)
    candidate_id = candidate["id"]
    paths: list[Path] = []
    current = track_path_for(root, year, candidate_id)
    if current.exists():
        paths.append(current)
    for path in root.glob(f"work/superseded/*/activities/{year}/tracks/{candidate_id}.gpx"):
        if path.exists():
            paths.append(path)
    paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths:
        try:
            points = read_gpx(path)
        except Exception:
            continue
        if len(points) >= 2 and any(p.time is not None for p in points):
            quality = "map_matched" if "superseded" in path.parts else "current"
            return points, quality, str(path.relative_to(root))
    anchors = [TrackPoint.from_dict(p) for p in candidate.get("points") or []]
    return anchors, "anchors", "timeline-anchors"


def _window_probability(candidate: dict, start: datetime, end: datetime) -> float:
    probabilities = []
    for segment in candidate.get("segments") or []:
        segment_start = parse_dt(segment["start"])
        segment_end = parse_dt(segment["end"])
        if min(end, segment_end) > max(start, segment_start):
            value = segment.get("probability")
            probabilities.append(float(value) if value is not None else 1.0)
    return min(probabilities) if probabilities else 1.0


def _max_speed_kmh(points: list[TrackPoint]) -> float:
    maximum = 0.0
    for a, b in zip(points, points[1:]):
        if a.time is None or b.time is None:
            continue
        dt = (b.time - a.time).total_seconds()
        if dt < 1:
            continue
        distance_m = haversine_m(a.lat, a.lon, b.lat, b.lon)
        if distance_m > 0:
            maximum = max(maximum, distance_m / dt * 3.6)
    return maximum


def plan_extension(
    candidate: dict,
    ride: dict,
    side: str,
    track: list[TrackPoint],
    track_quality: str,
    settings: dict | None = None,
) -> dict:
    """Plan a Timeline prefix/suffix extension for one recorded ride.

    Returns a dict with either ``ok=True`` plus extension points/metadata, or
    ``ok=False`` and a human-readable ``reason``.
    """
    cfg = {**DEFAULT_EXTENSION_SETTINGS, **(settings or {})}
    candidate_start = parse_dt(candidate["start"])
    candidate_end = parse_dt(candidate["end"])
    ride_start = parse_dt(ride["start"])
    ride_end = parse_dt(ride["end"])
    ride_points: list[TrackPoint] = ride["points"]
    if side not in {"prefix", "suffix"} or len(ride_points) < 2:
        return {"ok": False, "side": side, "reason": "invalid extension side or recorded track"}

    if side == "prefix":
        margin_s = (ride_start - candidate_start).total_seconds()
        if margin_s < cfg["min_extension_s"]:
            return {"ok": False, "side": side, "reason": f"prefix margin {margin_s:.0f} s is below threshold"}
        boundary_time = ride_start
        boundary_raw = ride_points[0]
        window_start, window_end = candidate_start, ride_start
    else:
        margin_s = (candidate_end - ride_end).total_seconds()
        if margin_s < cfg["min_extension_s"]:
            return {"ok": False, "side": side, "reason": f"suffix margin {margin_s:.0f} s is below threshold"}
        boundary_time = ride_end
        boundary_raw = ride_points[-1]
        window_start, window_end = ride_end, candidate_end

    if boundary_raw.time is None:
        return {"ok": False, "side": side, "reason": "recorded boundary has no timestamp"}
    timed_track = [point for point in track if point.time is not None]
    if not timed_track:
        return {"ok": False, "side": side, "reason": "Timeline track has no timestamps"}
    boundary_track = interpolate_point_at_time(timed_track, boundary_time)
    if boundary_track is None:
        return {"ok": False, "side": side, "reason": "Timeline track does not cover the recorded boundary time"}
    boundary_distance_m = haversine_m(
        boundary_raw.lat, boundary_raw.lon, boundary_track.lat, boundary_track.lon
    )
    if boundary_distance_m > cfg["max_boundary_distance_m"]:
        return {
            "ok": False,
            "side": side,
            "reason": f"boundary gap {boundary_distance_m:.0f} m is too large",
            "boundary_distance_m": boundary_distance_m,
        }

    def dedupe_boundary(points: list[TrackPoint], boundary: TrackPoint) -> list[TrackPoint]:
        if points and points[-1].time == boundary.time and haversine_m(
            points[-1].lat, points[-1].lon, boundary.lat, boundary.lon
        ) < 1.0:
            return points
        return points + [boundary]

    if side == "prefix":
        extension_points = [point for point in timed_track if point.time < boundary_time]
        extension_points = dedupe_boundary(extension_points, boundary_track)
        if len(extension_points) < 2:
            return {"ok": False, "side": side, "reason": "no Timeline track before recorded start"}
        ext_outer_time = extension_points[0].time
        ext_boundary = extension_points[-1]
        ext_distance_m = track_distance_m(extension_points) + haversine_m(
            ext_boundary.lat, ext_boundary.lon, boundary_raw.lat, boundary_raw.lon
        )
        extension_duration_s = (boundary_time - ext_outer_time).total_seconds()
    else:
        extension_points = [point for point in timed_track if point.time > boundary_time]
        extension_points = [boundary_track] + extension_points
        if len(extension_points) < 2:
            return {"ok": False, "side": side, "reason": "no Timeline track after recorded end"}
        ext_outer_time = extension_points[-1].time
        ext_distance_m = haversine_m(
            boundary_raw.lat, boundary_raw.lon, extension_points[0].lat, extension_points[0].lon
        ) + track_distance_m(extension_points)
        extension_duration_s = (ext_outer_time - boundary_time).total_seconds()

    if extension_duration_s <= 0:
        return {"ok": False, "side": side, "reason": "extension has no positive duration"}
    extension_km = ext_distance_m / 1000.0
    extension_speed = extension_km / (extension_duration_s / 3600.0)
    if extension_km < cfg["min_extension_km"]:
        return {"ok": False, "side": side, "reason": f"extension only {extension_km:.2f} km"}
    if not cfg["min_extension_speed_kmh"] <= extension_speed <= cfg["max_extension_speed_kmh"]:
        return {
            "ok": False,
            "side": side,
            "reason": f"implausible extension speed {extension_speed:.1f} km/h",
        }
    max_speed = _max_speed_kmh(extension_points)
    if max_speed > cfg["max_track_speed_kmh"]:
        return {
            "ok": False,
            "side": side,
            "reason": f"implausible max speed {max_speed:.0f} km/h in extension",
        }
    probability = _window_probability(candidate, window_start, window_end)
    if probability < cfg["min_probability"]:
        return {
            "ok": False,
            "side": side,
            "reason": f"low Timeline cycling probability {probability:.2f}",
        }

    return {
        "ok": True,
        "side": side,
        "candidate_id": candidate["id"],
        "ride_id": ride["id"],
        "extension_points": extension_points,
        "extension_distance_km": extension_km,
        "extension_duration_s": extension_duration_s,
        "extension_speed_kmh": extension_speed,
        "boundary_distance_m": boundary_distance_m,
        "max_speed_kmh": max_speed,
        "probability": probability,
        "track_quality": track_quality,
        "outer_time": ext_outer_time,
    }


def apply_extension_proposals(
    root: str | Path,
    year: int,
    proposals: list[dict],
) -> list[dict]:
    """Apply planned prefix/suffix extensions to recorded activity YAML/GPX files."""
    root = Path(root)
    by_ride: dict[str, list[dict]] = {}
    for proposal in proposals:
        by_ride.setdefault(proposal["ride_id"], []).append(proposal)
    applied: list[dict] = []
    for ride_id, items in sorted(by_ride.items()):
        activity_path = root / "activities" / str(year) / f"{ride_id}.yaml"
        if not activity_path.exists():
            continue
        activity = load_activity(activity_path)
        route = activity.get("route") or {}
        route_file = route.get("file")
        if not route_file:
            continue
        gpx_path = activity_path.parent / route_file
        if not gpx_path.exists():
            continue
        original_points = read_gpx(gpx_path)
        if len(original_points) < 2:
            continue
        existing_extensions = list(route.get("extensions") or [])
        existing_keys = {
            (item.get("timeline_id"), item.get("side")) for item in existing_extensions
        }
        prefix_items = sorted(
            [p for p in items if p["side"] == "prefix" and (p["candidate_id"], "prefix") not in existing_keys],
            key=lambda p: p["outer_time"],
        )
        suffix_items = sorted(
            [p for p in items if p["side"] == "suffix" and (p["candidate_id"], "suffix") not in existing_keys],
            key=lambda p: p["outer_time"],
        )
        if not prefix_items and not suffix_items:
            continue
        # Keep only one prefix and one suffix if multiple candidates conflict.
        prefix_items = prefix_items[:1]
        suffix_items = suffix_items[:1]
        new_points: list[TrackPoint] = []
        for item in prefix_items:
            new_points.extend(item["extension_points"])
        new_points.extend(original_points)
        for item in suffix_items:
            new_points.extend(item["extension_points"])
        new_extensions = existing_extensions + [
            {
                "timeline_id": item["candidate_id"],
                "side": item["side"],
                "timeline_quality": item["track_quality"],
                "extension_distance_km": round(item["extension_distance_km"], 3),
                "extension_duration_s": int(round(item["extension_duration_s"])),
                "boundary_distance_m": round(item["boundary_distance_m"], 1),
                "extension_avg_speed_kmh": round(item["extension_speed_kmh"], 1),
                "min_cycling_probability": round(item["probability"], 3),
            }
            for item in prefix_items + suffix_items
        ]
        metrics = dict(activity.get("metrics") or {})
        old_distance = float(metrics.get("distance_km") or 0.0)
        added_distance = sum(item["extension_distance_km"] for item in prefix_items + suffix_items)
        added_time = sum(item["extension_duration_s"] for item in prefix_items + suffix_items)
        new_distance = old_distance + added_distance
        old_moving = float(metrics.get("moving_time_s") or 0.0)
        old_elapsed = float(metrics.get("elapsed_time_s") or 0.0)
        new_moving = old_moving + added_time
        new_elapsed = old_elapsed + added_time
        if new_points:
            times = [point.time for point in new_points if point.time is not None]
            if times:
                activity["start"] = iso(min(times))
                activity["end"] = iso(max(times))
        metrics["distance_km"] = round(new_distance, 3)
        metrics["moving_time_s"] = int(round(new_moving))
        metrics["elapsed_time_s"] = int(round(new_elapsed))
        if new_moving > 0:
            metrics["avg_speed_kmh"] = round(new_distance / (new_moving / 3600.0), 2)
        activity["metrics"] = metrics
        route["extensions"] = new_extensions
        activity["route"] = route
        write_name = f"Recorded ride with Timeline extension {ride_id}"
        from .geo import write_gpx as _write_gpx

        _write_gpx(gpx_path, new_points, name=write_name)
        save_activity(activity_path, activity)
        applied.append(
            {
                "ride_id": ride_id,
                "source": activity.get("source"),
                "start": activity.get("start"),
                "end": activity.get("end"),
                "extensions": new_extensions[len(existing_extensions):],
                "distance_km": metrics["distance_km"],
                "moving_time_s": metrics["moving_time_s"],
            }
        )
    return applied
