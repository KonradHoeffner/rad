from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .geo import TrackPoint, haversine_m, track_distance_m
from .model import SCHEMA_VERSION, activity_id
from .util import LOCAL_TZ, iso, parse_dt, stable_hash, to_local

CYCLING_TYPE = "CYCLING"


@dataclass
class TimelineResult:
    candidates: list[dict] = field(default_factory=list)
    activity_types: dict[str, int] = field(default_factory=dict)
    cycling_segments: int = 0
    source_format: str = "unknown"
    warnings: list[str] = field(default_factory=list)


def _parse_latlng(value) -> tuple[float, float] | None:
    """Parse the coordinate variants used by Google Timeline exports."""
    if value is None:
        return None
    if isinstance(value, dict):
        for key in ("latLng", "point", "location", "placeLocation"):
            if key in value:
                parsed = _parse_latlng(value[key])
                if parsed:
                    return parsed
        if "latitudeE7" in value and "longitudeE7" in value:
            return float(value["latitudeE7"]) / 1e7, float(value["longitudeE7"]) / 1e7
        if "latE7" in value and "lngE7" in value:
            return float(value["latE7"]) / 1e7, float(value["lngE7"]) / 1e7
        for lat_key, lon_key in (
            ("latitude", "longitude"),
            ("lat", "lng"),
            ("lat", "lon"),
            ("latitude", "longitude"),
        ):
            if lat_key in value and lon_key in value:
                try:
                    return float(value[lat_key]), float(value[lon_key])
                except (TypeError, ValueError):
                    return None
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if text.lower().startswith("geo:"):
            text = text[4:]
        text = text.replace("°", " ").strip()
        parts = text.split(",")
        if len(parts) < 2:
            return None
        try:
            return float(parts[0].strip()), float(parts[1].strip())
        except ValueError:
            return None
    return None


def _to_dt(value, default_tz=LOCAL_TZ) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    return dt


def _dedupe_points(points: list[TrackPoint]) -> list[TrackPoint]:
    drifted = [p for p in points if p.time is None]
    timed = sorted((p for p in points if p.time is not None), key=lambda p: p.time)
    result: list[TrackPoint] = []
    for point in timed:
        if result:
            prev = result[-1]
            dt = abs((point.time - prev.time).total_seconds())
            if (
                dt <= 2
                and round(point.lat, 6) == round(prev.lat, 6)
                and round(point.lon, 6) == round(prev.lon, 6)
            ):
                continue
        result.append(point)
    if not result:
        return drifted
    return result


def _extract_paths(segments: list[dict]) -> list[tuple[datetime, datetime, list[TrackPoint]]]:
    paths: list[tuple[datetime, datetime, list[TrackPoint]]] = []
    for segment in segments:
        if not isinstance(segment, dict) or "timelinePath" not in segment:
            continue
        seg_start = _to_dt(segment.get("startTime"))
        seg_end = _to_dt(segment.get("endTime"))
        points: list[TrackPoint] = []
        raw_points = segment.get("timelinePath") or []
        if not isinstance(raw_points, list):
            continue
        for raw in raw_points:
            if not isinstance(raw, dict):
                continue
            coords = _parse_latlng(raw.get("point", raw))
            if coords is None:
                continue
            when = _to_dt(raw.get("time"))
            if when is None and raw.get("durationMinutesOffsetFromStartTime") is not None and seg_start:
                try:
                    when = seg_start + timedelta(
                        minutes=float(raw["durationMinutesOffsetFromStartTime"])
                    )
                except (TypeError, ValueError):
                    when = None
            if when is None and seg_start and seg_end and len(raw_points) == 1:
                when = seg_start
            points.append(TrackPoint(lat=coords[0], lon=coords[1], time=when))
        if seg_start and seg_end:
            paths.append((seg_start, seg_end, points))
    return paths


def _path_points_for(
    start: datetime,
    end: datetime,
    paths: list[tuple[datetime, datetime, list[TrackPoint]]],
    slack_s: int = 120,
) -> list[TrackPoint]:
    lower = start - timedelta(seconds=slack_s)
    upper = end + timedelta(seconds=slack_s)
    collected: list[TrackPoint] = []
    for path_start, path_end, points in paths:
        for point in points:
            if point.time is not None and lower <= point.time <= upper:
                collected.append(point)
        # Some exports omit per-point timestamps but the enclosing path can be
        # assigned unambiguously when it sits wholly inside the activity.
        if points and all(p.time is None for p in points):
            if path_start >= start and path_end <= end:
                collected.extend(
                    TrackPoint(lat=p.lat, lon=p.lon, ele=p.ele) for p in points
                )
    return collected


def _attach_activity_endpoints(
    points: list[TrackPoint],
    start: datetime,
    end: datetime,
    start_coords: tuple[float, float] | None,
    end_coords: tuple[float, float] | None,
) -> list[TrackPoint]:
    """Keep Timeline path points and only use activity endpoints as anchors.

    Google often records activity start/end at the wrong place (a visit, home,
    or previous stop) even though the hourly timelinePath contains the actual
    movement. Blindly appending them creates long spurious jumps. Endpoints are
    therefore added when no path exists at all, or when they are spatially
    consistent with the nearest path point. Exact duplicates are ignored.
    """
    points = list(points)
    if len(points) < 2:
        if start_coords:
            points.append(TrackPoint(lat=start_coords[0], lon=start_coords[1], time=start))
        if end_coords:
            points.append(TrackPoint(lat=end_coords[0], lon=end_coords[1], time=end))
        return points

    def near(lat: float, lon: float, reference: TrackPoint, limit_m: float = 250.0) -> bool:
        return haversine_m(lat, lon, reference.lat, reference.lon) <= limit_m

    if start_coords:
        reference = points[0]
        distance = haversine_m(start_coords[0], start_coords[1], reference.lat, reference.lon)
        if distance > 15.0 and (reference.time is None or start <= reference.time) and near(start_coords[0], start_coords[1], reference):
            points.append(TrackPoint(lat=start_coords[0], lon=start_coords[1], time=start))
    if end_coords:
        reference = points[-1]
        distance = haversine_m(end_coords[0], end_coords[1], reference.lat, reference.lon)
        if distance > 15.0 and (reference.time is None or end >= reference.time) and near(end_coords[0], end_coords[1], reference):
            points.append(TrackPoint(lat=end_coords[0], lon=end_coords[1], time=end))
    return points


def parse_semantic_segments(
    segments: list[dict],
    source_format: str,
    max_stop_s: int = 2700,
    max_stop_distance_m: float = 150.0,
) -> TimelineResult:
    result = TimelineResult(source_format=source_format)
    paths = _extract_paths(segments)
    raw: list[dict] = []
    blockers: list[tuple[datetime, datetime]] = []

    for segment in segments:
        if not isinstance(segment, dict) or "activity" not in segment:
            continue
        activity = segment.get("activity") or {}
        if not isinstance(activity, dict):
            continue
        candidate = activity.get("topCandidate") or {}
        kind = str(candidate.get("type") or "UNKNOWN").upper()
        result.activity_types[kind] = result.activity_types.get(kind, 0) + 1
        start = _to_dt(segment.get("startTime"))
        end = _to_dt(segment.get("endTime"))
        if kind != CYCLING_TYPE:
            if start and end and end > start:
                blockers.append((start, end))
            continue
        if not start or not end or end <= start:
            result.warnings.append("skipped cycling segment without a valid time range")
            continue
        start_coords = _parse_latlng(activity.get("start"))
        end_coords = _parse_latlng(activity.get("end"))
        points = _path_points_for(start, end, paths)
        points = _attach_activity_endpoints(points, start, end, start_coords, end_coords)
        points = _dedupe_points(points)
        if len(points) < 2:
            result.warnings.append(
                f"skipped cycling segment {iso(start)}: fewer than two usable points"
            )
            continue
        distance_m = activity.get("distanceMeters")
        try:
            distance_km = float(distance_m) / 1000.0 if distance_m is not None else None
        except (TypeError, ValueError):
            distance_km = None
        raw.append(
            {
                "start": start,
                "end": end,
                "points": points,
                "distance_km": distance_km,
                "probability": candidate.get("probability"),
            }
        )

    result.cycling_segments = len(raw)
    result.candidates = _merge_and_build(
        raw,
        max_stop_s=max_stop_s,
        max_stop_distance_m=max_stop_distance_m,
        blockers=blockers,
    )
    return result


def parse_legacy_objects(
    objects: list[dict],
    max_stop_s: int = 2700,
    max_stop_distance_m: float = 150.0,
) -> TimelineResult:
    result = TimelineResult(source_format="legacy-timelineObjects")
    raw: list[dict] = []
    for obj in objects:
        if not isinstance(obj, dict) or "activitySegment" not in obj:
            continue
        segment = obj.get("activitySegment") or {}
        kind = str(segment.get("activityType") or "UNKNOWN").upper()
        result.activity_types[kind] = result.activity_types.get(kind, 0) + 1
        if kind != CYCLING_TYPE:
            continue
        duration = segment.get("duration") or {}
        start = _to_dt(duration.get("startTimestamp"))
        end = _to_dt(duration.get("endTimestamp"))
        if not start or not end or end <= start:
            result.warnings.append("skipped legacy cycling segment without a valid time range")
            continue
        points: list[TrackPoint] = []
        for waypoint in segment.get("waypoints") or []:
            coords = _parse_latlng(waypoint)
            if coords is None:
                continue
            when = _to_dt(waypoint.get("timestamp")) if isinstance(waypoint, dict) else None
            points.append(TrackPoint(lat=coords[0], lon=coords[1], time=when))
        for key, when in (
            ("startLocation", start),
            ("endLocation", end),
        ):
            coords = _parse_latlng(segment.get(key))
            if coords:
                points.append(TrackPoint(lat=coords[0], lon=coords[1], time=when))
        if any(p.time is None for p in points) and len(points) >= 2:
            # Legacy waypoints often lack timestamps: spread them over the interval.
            step = (end - start) / (len(points) - 1)
            for index, point in enumerate(points):
                if point.time is None:
                    point.time = start + step * index
        points = _dedupe_points(points)
        if len(points) < 2:
            continue
        distance_m = segment.get("distance")
        try:
            distance_km = float(distance_m) / 1000.0 if distance_m is not None else None
        except (TypeError, ValueError):
            distance_km = None
        raw.append(
            {
                "start": start,
                "end": end,
                "points": points,
                "distance_km": distance_km,
                "probability": (segment.get("confidence") or None),
            }
        )
    result.cycling_segments = len(raw)
    result.candidates = _merge_and_build(
        raw, max_stop_s=max_stop_s, max_stop_distance_m=max_stop_distance_m
    )
    return result


def _merge_and_build(
    raw: list[dict],
    max_stop_s: int = 2700,
    max_stop_distance_m: float = 150.0,
    blockers: list[tuple[datetime, datetime]] | None = None,
) -> list[dict]:
    raw = sorted(raw, key=lambda item: item["start"])
    blockers = blockers or []
    groups: list[dict] = []
    for item in raw:
        if groups:
            current = groups[-1]
            gap_s = (item["start"] - current["end"]).total_seconds()
            first = item["points"][0]
            last = current["points"][-1]
            hop_m = haversine_m(last.lat, last.lon, first.lat, first.lon)
            gap_start, gap_end = current["end"], item["start"]
            blocked = False
            if gap_end > gap_start:
                for b_start, b_end in blockers:
                    overlap = (min(gap_end, b_end) - max(gap_start, b_start)).total_seconds()
                    if overlap > 30:
                        blocked = True
                        break
            if not blocked and gap_s <= max_stop_s and hop_m <= max_stop_distance_m:
                current["end"] = max(current["end"], item["end"])
                current["points"].extend(item["points"])
                current["segments"].append(item)
                if gap_s > 0:
                    current["stop_gaps_s"].append(round(gap_s))
                continue
        groups.append(
            {
                "start": item["start"],
                "end": item["end"],
                "points": list(item["points"]),
                "segments": [item],
                "stop_gaps_s": [],
            }
        )

    candidates: list[dict] = []
    for group in groups:
        start, end = group["start"], group["end"]
        points = _dedupe_points(group["points"])
        if len(points) < 2:
            continue
        local = to_local(start)
        source_id = stable_hash(start.isoformat(), end.isoformat(), len(points))
        aid = activity_id("timeline", local, source_id)
        elapsed_s = int(round((end - start).total_seconds()))
        stop_total = sum(group["stop_gaps_s"])
        moving_estimate = max(1, elapsed_s - stop_total)
        geometry_km = track_distance_m(points) / 1000.0
        reported_values = [s["distance_km"] for s in group["segments"] if s.get("distance_km")]
        reported_km = sum(reported_values) if reported_values else None
        candidates.append(
            {
                "id": aid,
                "source_id": source_id,
                "start": iso(start),
                "end": iso(end),
                "segments": [
                    {
                        "start": iso(seg["start"]),
                        "end": iso(seg["end"]),
                        "reported_distance_km": (
                            round(seg["distance_km"], 3) if seg.get("distance_km") is not None else None
                        ),
                        "probability": seg.get("probability"),
                    }
                    for seg in group["segments"]
                ],
                "points": [p.to_dict() for p in points],
                "stop_gaps_s": group["stop_gaps_s"],
                "elapsed_time_s": elapsed_s,
                "moving_time_estimate_s": moving_estimate,
                "reported_distance_km": round(reported_km, 3) if reported_km is not None else None,
                "geometry_distance_km": round(geometry_km, 3),
            }
        )
    return candidates


def parse_timeline_file(
    path: str | Path,
    max_stop_s: int = 2700,
    max_stop_distance_m: float = 150.0,
) -> TimelineResult:
    path = Path(path).expanduser().resolve()
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)

    if isinstance(doc, dict) and "semanticSegments" in doc:
        segments = doc.get("semanticSegments") or []
        if not isinstance(segments, list):
            raise ValueError(f"{path}: semanticSegments is not a list")
        return parse_semantic_segments(
            segments, "semanticSegments", max_stop_s, max_stop_distance_m
        )
    if isinstance(doc, list):
        return parse_semantic_segments(
            doc, "json-array", max_stop_s, max_stop_distance_m
        )
    if isinstance(doc, dict) and "timelineObjects" in doc:
        objects = doc.get("timelineObjects") or []
        if not isinstance(objects, list):
            raise ValueError(f"{path}: timelineObjects is not a list")
        return parse_legacy_objects(objects, max_stop_s, max_stop_distance_m)
    raise ValueError(
        f"{path}: unrecognised Timeline JSON; expected semanticSegments, a top-level "
        "array, or legacy timelineObjects"
    )


def import_timeline(
    root: str | Path,
    paths: list[str | Path],
    year: int | None = 2026,
    max_stop_s: int = 2700,
    max_stop_distance_m: float = 150.0,
    out_path: str | Path | None = None,
) -> dict:
    root = Path(root)
    if out_path is None:
        out_path = root / "imports" / "processed" / "timeline_candidates.json"
    out_path = Path(out_path)

    combined: dict[str, dict] = {}
    type_counts: dict[str, int] = {}
    warnings: list[str] = []
    sources: list[dict] = []
    cycling_segments = 0

    for input_path in paths:
        parsed = parse_timeline_file(
            input_path,
            max_stop_s=max_stop_s,
            max_stop_distance_m=max_stop_distance_m,
        )
        sources.append(
            {
                "file": Path(input_path).name,
                "format": parsed.source_format,
            }
        )
        cycling_segments += parsed.cycling_segments
        for kind, count in parsed.activity_types.items():
            type_counts[kind] = type_counts.get(kind, 0) + count
        warnings.extend(parsed.warnings)
        for candidate in parsed.candidates:
            if year is not None and to_local(parse_dt(candidate["start"])).year != year:
                continue
            combined[candidate["id"]] = candidate

    candidates = sorted(combined.values(), key=lambda c: c["start"])
    payload = {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "sources": sources,
        "year": year,
        "candidates": candidates,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    return {
        "type_counts": dict(sorted(type_counts.items())),
        "cycling_segments": cycling_segments,
        "candidates": len(candidates),
        "candidate_ids": [c["id"] for c in candidates],
        "warnings": warnings,
        "out_path": str(out_path),
    }
