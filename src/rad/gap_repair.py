from __future__ import annotations

import json
from pathlib import Path

from .extensions import find_timeline_track
from .geo import TrackPoint, haversine_m, read_gpx, track_distance_m, write_gpx
from .model import load_activity, save_activity
from .util import iso, parse_dt


def repair_recorded_gap(
    root: str | Path,
    year: int,
    ride_id: str,
    timeline_id: str,
    *,
    candidates_path: str | Path | None = None,
    dry_run: bool = False,
    min_gap_s: float = 300.0,
    min_gap_m: float = 200.0,
    max_boundary_m: float = 250.0,
) -> dict:
    """Splice a Timeline route into a long GPS gap of a recorded ride.

    This repairs auto-pause failures where a recorded GPX jumps straight across
    a missing section while Timeline kept tracking the actual route.
    """
    root = Path(root)
    activity_path = root / "activities" / str(year) / f"{ride_id}.yaml"
    if not activity_path.exists():
        raise FileNotFoundError(f"activity not found: {activity_path}")
    activity = load_activity(activity_path)
    route = activity.get("route") or {}
    route_file = route.get("file")
    if not route_file:
        raise ValueError(f"{ride_id} has no GPX route")
    gpx_path = activity_path.parent / route_file
    points = read_gpx(gpx_path)
    if len(points) < 2:
        raise ValueError(f"{ride_id} track has fewer than two points")

    existing_repairs = list(route.get("gap_repairs") or [])
    if any(item.get("timeline_id") == timeline_id for item in existing_repairs):
        return {"ok": True, "already_repaired": True, "ride_id": ride_id, "timeline_id": timeline_id}

    if candidates_path is None:
        candidates_path = root / "imports" / "processed" / "timeline_candidates.json"
    payload = json.loads(Path(candidates_path).read_text(encoding="utf-8"))
    candidate = next(
        (item for item in payload.get("candidates") or [] if item.get("id") == timeline_id),
        None,
    )
    if candidate is None:
        raise ValueError(f"Timeline candidate {timeline_id} not found in {candidates_path}")
    timeline_points, track_quality, track_source = find_timeline_track(root, year, candidate)
    timeline_points = [point for point in timeline_points if point.time is not None]
    if len(timeline_points) < 2:
        raise ValueError(f"Timeline candidate {timeline_id} has no timed track")

    best = None
    for index, (first, second) in enumerate(zip(points, points[1:])):
        if first.time is None or second.time is None:
            continue
        gap_s = (second.time - first.time).total_seconds()
        if gap_s < min_gap_s:
            continue
        gap_m = haversine_m(first.lat, first.lon, second.lat, second.lon)
        if gap_m < min_gap_m:
            continue
        interior = [
            point for point in timeline_points
            if first.time < point.time < second.time
        ]
        if len(interior) < 2:
            continue
        first_gap = haversine_m(
            first.lat, first.lon, interior[0].lat, interior[0].lon
        )
        last_gap = haversine_m(
            second.lat, second.lon, interior[-1].lat, interior[-1].lon
        )
        if first_gap > max_boundary_m or last_gap > max_boundary_m:
            continue
        repaired_path = [first] + interior + [second]
        path_m = track_distance_m(repaired_path)
        score = path_m - gap_m
        if best is None or score > best["score"]:
            best = {
                "score": score,
                "index": index,
                "first": first,
                "second": second,
                "interior": interior,
                "gap_s": gap_s,
                "gap_m": gap_m,
                "path_m": path_m,
                "boundary_first_m": first_gap,
                "boundary_last_m": last_gap,
            }
    if best is None:
        return {
            "ok": False,
            "ride_id": ride_id,
            "timeline_id": timeline_id,
            "reason": "no long GPS gap matching the Timeline route",
        }

    repair_km = best["path_m"] / 1000.0
    repair_s = best["gap_s"]
    metrics = dict(activity.get("metrics") or {})
    old_distance = float(metrics.get("distance_km") or 0.0)
    old_moving = float(metrics.get("moving_time_s") or 0.0)
    old_elapsed = float(metrics.get("elapsed_time_s") or 0.0)
    new_distance = old_distance + repair_km
    new_moving = old_moving + repair_s
    # The GPX gap already spans the missing time, so elapsed wall time is unchanged;
    # only moving time grows because the paused recording actually kept riding.
    new_elapsed = old_elapsed
    repair_entry = {
        "timeline_id": timeline_id,
        "timeline_quality": track_quality,
        "timeline_source": track_source,
        "gap_start": iso(best["first"].time),
        "gap_end": iso(best["second"].time),
        "gap_before_s": int(round(best["gap_s"])),
        "gap_before_m": round(best["gap_m"], 1),
        "repair_distance_km": round(repair_km, 3),
        "repair_duration_s": int(round(repair_s)),
        "boundary_distance_m": [
            round(best["boundary_first_m"], 1),
            round(best["boundary_last_m"], 1),
        ],
        "route_points_added": len(best["interior"]),
    }
    result = {
        "ok": True,
        "already_repaired": False,
        "dry_run": dry_run,
        "ride_id": ride_id,
        "timeline_id": timeline_id,
        "repair": repair_entry,
        "old_distance_km": round(old_distance, 3),
        "new_distance_km": round(new_distance, 3),
        "old_moving_time_s": int(round(old_moving)),
        "new_moving_time_s": int(round(new_moving)),
        "old_avg_speed_kmh": metrics.get("avg_speed_kmh"),
        "new_avg_speed_kmh": round(new_distance / (new_moving / 3600.0), 2),
    }
    if dry_run:
        return result

    new_points: list[TrackPoint] = (
        points[: best["index"] + 1] + best["interior"] + points[best["index"] + 1 :]
    )
    write_gpx(
        gpx_path,
        new_points,
        name=f"Recorded ride with Timeline gap repair {ride_id}",
    )
    metrics["distance_km"] = round(new_distance, 3)
    metrics["moving_time_s"] = int(round(new_moving))
    metrics["elapsed_time_s"] = int(round(new_elapsed))
    metrics["avg_speed_kmh"] = round(new_distance / (new_moving / 3600.0), 2)
    activity["metrics"] = metrics
    route["gap_repairs"] = existing_repairs + [repair_entry]
    activity["route"] = route
    save_activity(activity_path, activity)
    return result
