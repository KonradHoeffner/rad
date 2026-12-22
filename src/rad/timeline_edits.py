from __future__ import annotations

import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

from .geo import TrackPoint, haversine_m, read_gpx, write_gpx
from .model import load_activity, save_activity
from .routing import match_anchors
from .util import parse_dt, stable_hash, to_local


def parse_timeline_edits(path: str | Path) -> list[dict]:
    """Extract raw position signals from a Takeout ``Timeline Edits.json``."""
    with open(path, "r", encoding="utf-8") as fh:
        document = json.load(fh)
    if isinstance(document, dict):
        entries = document.get("timelineEdits")
        if not isinstance(entries, list):
            raise ValueError(f"{path}: expected a timelineEdits list")
    elif isinstance(document, list):
        entries = document
    else:
        raise ValueError(f"{path}: expected a Timeline Edits JSON object or list")

    positions: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw = entry.get("rawSignal")
        if not isinstance(raw, dict):
            continue
        signal = raw.get("signal")
        if not isinstance(signal, dict):
            continue
        position = signal.get("position")
        if not isinstance(position, dict):
            continue
        point = position.get("point")
        if not isinstance(point, dict):
            continue
        try:
            lat = int(point["latE7"]) / 1e7
            lon = int(point["lngE7"]) / 1e7
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        timestamp = (
            point.get("timestamp")
            or position.get("timestamp")
            or raw.get("additionalTimestamp")
        )
        if not timestamp:
            continue
        try:
            when = parse_dt(timestamp)
        except (TypeError, ValueError):
            continue
        accuracy = position.get("accuracyMm")
        if accuracy is None:
            accuracy = point.get("accuracyMm")
        try:
            accuracy_m = float(accuracy) / 1000.0 if accuracy is not None else None
        except (TypeError, ValueError):
            accuracy_m = None
        speed = position.get("speedMetersPerSecond")
        if speed is None:
            speed = point.get("speedMetersPerSecond")
        try:
            speed_mps = float(speed) if speed is not None else None
        except (TypeError, ValueError):
            speed_mps = None
        source = position.get("source") or point.get("source") or ""
        positions.append(
            {
                "lat": lat,
                "lon": lon,
                "time": when,
                "source": str(source).strip().upper(),
                "accuracy_m": accuracy_m,
                "speed_mps": speed_mps,
            }
        )
    positions.sort(key=lambda item: item["time"])
    return positions


def gps_points_between(
    positions: list[dict],
    start,
    end,
    max_accuracy_m: float = 25.0,
) -> list[dict]:
    """Return accurate GPS-only raw points inside an activity interval."""
    start_dt = parse_dt(start)
    end_dt = parse_dt(end)
    return [
        point
        for point in positions
        if point.get("source") == "GPS"
        and point.get("accuracy_m") is not None
        and float(point["accuracy_m"]) <= max_accuracy_m
        and start_dt <= point["time"] <= end_dt
    ]


def raw_track_length_m(
    points: list[dict],
    max_gap_s: float = 120.0,
    max_speed_mps: float = 15.0,
) -> float:
    """Length of consecutive plausible raw GPS observations."""
    ordered = sorted(points, key=lambda item: item["time"])
    total = 0.0
    for first, second in zip(ordered, ordered[1:]):
        dt = (second["time"] - first["time"]).total_seconds()
        if dt <= 0 or dt > max_gap_s:
            continue
        distance = haversine_m(first["lat"], first["lon"], second["lat"], second["lon"])
        if distance / dt > max_speed_mps:
            continue
        total += distance
    return total


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = fraction * (len(sorted_values) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def route_fit_metrics(route_points: list[TrackPoint], raw_points: list[dict]) -> dict:
    """Distance from raw GPS observations to the nearest point of a route."""
    if not route_points or not raw_points:
        return {
            "raw_points": len(raw_points),
            "median_m": None,
            "p90_m": None,
            "max_m": None,
            "over_100m_fraction": None,
        }
    ref_lat = sum(float(point["lat"]) for point in raw_points) / len(raw_points)
    ref_lon = sum(float(point["lon"]) for point in raw_points) / len(raw_points)
    coslat = math.cos(math.radians(ref_lat))
    earth_radius_m = 6_371_008.8
    radians = math.pi / 180.0

    def project(lat: float, lon: float) -> tuple[float, float]:
        return (
            (lon - ref_lon) * radians * coslat * earth_radius_m,
            (lat - ref_lat) * radians * earth_radius_m,
        )

    route_xy = [project(point.lat, point.lon) for point in route_points]
    segments = []
    for (ax, ay), (bx, by) in zip(route_xy, route_xy[1:]):
        dx, dy = bx - ax, by - ay
        segments.append((ax, ay, dx, dy, dx * dx + dy * dy))
    distances: list[float] = []
    for raw in raw_points:
        px, py = project(float(raw["lat"]), float(raw["lon"]))
        if not segments:
            rx, ry = route_xy[0]
            distances.append(math.hypot(px - rx, py - ry))
            continue
        best = math.inf
        for ax, ay, dx, dy, length_sq in segments:
            if length_sq <= 0:
                closest_x, closest_y = ax, ay
            else:
                fraction = ((px - ax) * dx + (py - ay) * dy) / length_sq
                if fraction <= 0.0:
                    closest_x, closest_y = ax, ay
                elif fraction >= 1.0:
                    closest_x, closest_y = ax + dx, ay + dy
                else:
                    closest_x, closest_y = ax + fraction * dx, ay + fraction * dy
            distance_sq = (px - closest_x) ** 2 + (py - closest_y) ** 2
            if distance_sq < best:
                best = distance_sq
        distances.append(math.sqrt(best))
    distances.sort()
    return {
        "raw_points": len(raw_points),
        "median_m": round(statistics.median(distances), 1),
        "p90_m": round(_percentile(distances, 0.9), 1),
        "max_m": round(distances[-1], 1),
        "over_100m_fraction": round(
            sum(1 for distance in distances if distance > 100.0) / len(distances), 3
        ),
    }


def merge_anchors(
    existing: list[TrackPoint],
    raw_points: list[dict],
    min_time_diff_s: float = 1.0,
    min_distance_m: float = 5.0,
) -> list[TrackPoint]:
    """Combine existing Timeline anchors with raw GPS points without duplicates."""
    merged = sorted(
        [point for point in existing if point.time is not None],
        key=lambda point: point.time,
    )
    raw_anchors = sorted(
        [
            TrackPoint(
                lat=float(point["lat"]),
                lon=float(point["lon"]),
                time=to_local(point["time"]),
            )
            for point in raw_points
        ],
        key=lambda point: point.time,
    )
    for candidate in raw_anchors:
        duplicate = False
        for kept in merged:
            if abs((kept.time - candidate.time).total_seconds()) > min_time_diff_s:
                continue
            if haversine_m(kept.lat, kept.lon, candidate.lat, candidate.lon) <= min_distance_m:
                duplicate = True
                break
        if not duplicate:
            merged.append(candidate)
    merged.sort(key=lambda point: point.time)
    return merged


def _raw_fingerprint(raw_points: list[dict]) -> str:
    parts = [
        f"{point['time'].astimezone(timezone.utc).isoformat()}:"
        f"{float(point['lat']):.7f}:{float(point['lon']):.7f}"
        for point in raw_points
    ]
    return stable_hash(*parts, length=12)


def enrich_timeline_from_edits(
    root: str | Path,
    year: int = 2026,
    edits_path: str | Path | None = None,
    *,
    apply: bool = True,
    url: str = "http://127.0.0.1:8002",
    timeout_s: float = 60.0,
    search_radius_m: int = 100,
    min_raw_points: int = 10,
    max_accuracy_m: float = 25.0,
    min_fit_improvement: float = 0.10,
    min_p90_reduction_m: float = 3.0,
    max_route_ratio: float = 1.15,
    min_route_ratio: float = 0.85,
) -> dict:
    """Enrich existing Timeline routes with raw GPS points from Takeout edits.

    A route is only replaced when the augmented anchors fit the raw GPS track
    materially better and the resulting route length remains plausible relative
    to the raw GPS path. Existing bike labels, notes and other curated fields
    are preserved.
    """
    if edits_path is None:
        raise ValueError("edits_path is required (Takeout Timeline Edits.json)")
    root = Path(root)
    edits_path = Path(edits_path)
    positions = parse_timeline_edits(edits_path)
    gps_positions = [point for point in positions if point.get("source") == "GPS"]

    year_dir = root / "activities" / str(year)
    proposals: list[dict] = []
    failures: list[dict] = []
    summary = {
        "year": year,
        "edits_path": str(edits_path),
        "dry_run": not apply,
        "positions": len(positions),
        "gps_positions": len(gps_positions),
        "timeline_activities": 0,
        "candidates": 0,
        "accepted": 0,
        "applied": 0,
        "rejected": 0,
        "skipped": 0,
        "errors": 0,
        "proposals": proposals,
        "failures": failures,
    }

    paths = sorted(year_dir.glob("*.yaml")) if year_dir.exists() else []
    for path in paths:
        activity = load_activity(path)
        if activity.get("source") != "timeline":
            continue
        route = activity.get("route") or {}
        quality = route.get("quality")
        if quality not in {"map_matched", "approximate"}:
            continue
        timeline = activity.get("timeline") or {}
        gpx_path = path.parent / str(route.get("file") or "")
        saved_anchors = timeline.get("anchors")
        if saved_anchors:
            anchors = [TrackPoint.from_dict(item) for item in saved_anchors]
        elif quality == "approximate" and route.get("file") and gpx_path.exists():
            anchors = read_gpx(gpx_path)
        else:
            summary["skipped"] += 1
            continue
        summary["timeline_activities"] += 1

        try:
            raw_points = gps_points_between(
                positions,
                activity["start"],
                activity["end"],
                max_accuracy_m=max_accuracy_m,
            )
        except Exception as exc:
            summary["errors"] += 1
            failures.append(
                {"id": activity.get("id"), "error": str(exc), "error_type": type(exc).__name__}
            )
            continue
        if len(raw_points) < min_raw_points:
            continue
        fingerprint = _raw_fingerprint(raw_points)
        existing_meta = timeline.get("edits_enrichment") or {}
        if existing_meta.get("fingerprint") == fingerprint:
            summary["skipped"] += 1
            continue
        if not route.get("file") or not gpx_path.exists():
            summary["errors"] += 1
            failures.append(
                {
                    "id": activity.get("id"),
                    "error": "route file is missing",
                    "error_type": "FileNotFoundError",
                }
            )
            continue
        summary["candidates"] += 1
        raw_km = raw_track_length_m(raw_points) / 1000.0
        if raw_km <= 0.0:
            summary["rejected"] += 1
            proposals.append(
                {
                    "id": activity.get("id"),
                    "raw_gps_points": len(raw_points),
                    "accepted": False,
                    "applied": False,
                    "reasons": ["raw GPS path is too short"],
                }
            )
            continue
        merged = merge_anchors(anchors, raw_points)
        added_anchors = len(merged) - len(anchors)
        if added_anchors <= 0:
            summary["rejected"] += 1
            proposals.append(
                {
                    "id": activity.get("id"),
                    "raw_gps_points": len(raw_points),
                    "accepted": False,
                    "applied": False,
                    "reasons": ["no new raw anchors"],
                }
            )
            continue

        old_route_points = read_gpx(gpx_path)
        old_fit = route_fit_metrics(old_route_points, raw_points)
        try:
            result = match_anchors(
                merged,
                url=url,
                timeout_s=timeout_s,
                search_radius_m=search_radius_m,
            )
        except Exception as exc:
            summary["errors"] += 1
            failures.append(
                {"id": activity.get("id"), "error": str(exc), "error_type": type(exc).__name__}
            )
            continue
        new_fit = route_fit_metrics(result.points, raw_points)
        route_ratio = result.distance_km / raw_km if raw_km > 0 else None
        old_p90 = old_fit.get("p90_m")
        new_p90 = new_fit.get("p90_m")
        reasons: list[str] = []
        if (
            old_p90 is not None
            and new_p90 is not None
            and (
                new_p90 > old_p90 * (1.0 - min_fit_improvement) + 1e-9
                or old_p90 - new_p90 < min_p90_reduction_m
            )
        ):
            reasons.append(
                f"p90 fit did not improve enough ({old_p90:.1f} m -> {new_p90:.1f} m)"
            )
        if route_ratio is None:
            reasons.append("cannot compare route distance to raw GPS path")
        else:
            if route_ratio > max_route_ratio:
                reasons.append(
                    f"route too long vs raw GPS ({route_ratio:.2f}x > {max_route_ratio:.2f}x)"
                )
            if route_ratio < min_route_ratio:
                reasons.append(
                    f"route too short vs raw GPS ({route_ratio:.2f}x < {min_route_ratio:.2f}x)"
                )
        accepted = not reasons
        metrics = activity.get("metrics") or {}
        proposal = {
            "id": activity.get("id"),
            "activity_path": str(path),
            "raw_gps_points": len(raw_points),
            "added_anchors": added_anchors,
            "raw_track_km": round(raw_km, 3),
            "old_distance_km": metrics.get("distance_km"),
            "new_distance_km": result.distance_km,
            "route_to_raw_ratio": round(route_ratio, 3) if route_ratio is not None else None,
            "fit_before": old_fit,
            "fit_after": new_fit,
            "accepted": accepted,
            "applied": False,
            "reasons": reasons,
        }
        proposals.append(proposal)
        if not accepted:
            summary["rejected"] += 1
            continue
        summary["accepted"] += 1
        if not apply:
            continue

        write_gpx(
            gpx_path,
            result.points,
            name=str(activity.get("name") or f"Timeline ride {activity.get('start', '')[:10]}"),
        )
        route["quality"] = "map_matched"
        route["confidence"] = result.confidence
        route["routing"] = {
            "engine": "valhalla",
            "costing": "bicycle",
            "method": result.method,
            "anchors": result.anchors,
            "removed_anchors": result.removed_anchors,
            "legs": result.legs,
            "detour_ratio": result.detour_ratio,
        }
        activity["route"] = route
        timeline["anchors"] = [point.to_dict() for point in merged]
        timeline["edits_enrichment"] = {
            "source": "Google Timeline Edits (raw GPS)",
            "gps_points": len(raw_points),
            "added_anchors": added_anchors,
            "fit_median_m_before": old_fit.get("median_m"),
            "fit_p90_m_before": old_fit.get("p90_m"),
            "fit_median_m_after": new_fit.get("median_m"),
            "fit_p90_m_after": new_fit.get("p90_m"),
            "raw_track_km": round(raw_km, 3),
            "fingerprint": fingerprint,
        }
        activity["timeline"] = timeline
        metrics["distance_km"] = result.distance_km
        moving_s = int(metrics.get("moving_time_s") or 0)
        metrics["avg_speed_kmh"] = (
            round(result.distance_km / (moving_s / 3600.0), 2) if moving_s else None
        )
        activity["metrics"] = metrics
        save_activity(path, activity)
        proposal["applied"] = True
        summary["applied"] += 1

    failures.sort(key=lambda item: str(item.get("id")))
    return summary
