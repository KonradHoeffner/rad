from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .geo import TrackPoint, haversine_m, read_gpx, track_distance_m, write_gpx
from .model import load_activity, save_activity


class MapMatchError(RuntimeError):
    """Raised when the local routing engine cannot match a track."""


@dataclass
class MatchResult:
    points: list[TrackPoint]
    distance_km: float
    confidence: str
    legs: int
    detour_ratio: float | None
    anchors: int = 0
    method: str = "trace_route"
    removed_anchors: int = 0


def decode_polyline(encoded: str, precision: int = 6) -> list[tuple[float, float]]:
    """Decode a Google/Valhalla encoded polyline into (lat, lon) pairs."""
    coords: list[tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    factor = 10 ** precision
    while index < len(encoded):
        values: list[int] = []
        for _ in range(2):
            result = 0
            shift = 0
            while True:
                if index >= len(encoded):
                    raise ValueError("truncated encoded polyline")
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            values.append(~(result >> 1) if result & 1 else result >> 1)
        lat += values[0]
        lon += values[1]
        coords.append((lat / factor, lon / factor))
    return coords


def _cumulative_m(points: list[TrackPoint]) -> list[float]:
    out = [0.0]
    for a, b in zip(points, points[1:]):
        out.append(out[-1] + haversine_m(a.lat, a.lon, b.lat, b.lon))
    return out


def interpolate_times(points: list[TrackPoint], anchors: list[TrackPoint]) -> list[TrackPoint]:
    """Give routed points times by interpolating anchor times along the route.

    Anchors are associated with route points by a monotonic minimum-cost
    alignment. A greedy nearest-point walk is not enough for loops: the first
    anchor after the start is often also close to the route's end and would be
    snapped there, collapsing every later anchor onto the same point.
    """
    timed = [a for a in anchors if a.time is not None]
    if len(timed) < 2 or len(points) < 2:
        return points

    anchors = sorted(timed, key=lambda a: a.time)
    cumulative = _cumulative_m(points)
    m = len(anchors)
    n = len(points)

    # dp[i][j] = minimum total anchor-to-point distance for the first i+1
    # anchors when anchor i is assigned to routed point j (indices nondecreasing).
    costs = [
        [haversine_m(anchor.lat, anchor.lon, point.lat, point.lon) for point in points]
        for anchor in anchors
    ]
    prev = costs[0][:]
    parents: list[list[int]] = []
    for i in range(1, m):
        prefix_value = math.inf
        prefix_arg = 0
        parent = [0] * n
        current = [0.0] * n
        row = costs[i]
        for j in range(n):
            if prev[j] < prefix_value:
                prefix_value = prev[j]
                prefix_arg = j
            parent[j] = prefix_arg
            current[j] = prefix_value + row[j]
        parents.append(parent)
        prev = current

    index = min(range(n), key=lambda j: prev[j])
    chosen = [0] * m
    chosen[m - 1] = index
    for i in range(m - 1, 0, -1):
        index = parents[i - 1][index]
        chosen[i - 1] = index
    anchor_positions = [
        (cumulative[chosen[i]], anchors[i].time.timestamp()) for i in range(m)
    ]

    if anchor_positions[-1][0] <= anchor_positions[0][0]:
        # All anchors collapsed to the same routed point; fall back to linear time.
        first_s = anchors[0].time.timestamp()
        last_s = anchors[-1].time.timestamp()
        total = cumulative[-1] or 1.0
        times = [first_s + (last_s - first_s) * (dist / total) for dist in cumulative]
    else:
        times = []
        segment = 0
        last_segment = len(anchor_positions) - 2
        for dist in cumulative:
            if dist <= anchor_positions[0][0]:
                when = anchor_positions[0][1]
            elif dist >= anchor_positions[-1][0]:
                when = anchor_positions[-1][1]
            else:
                while segment < last_segment and anchor_positions[segment + 1][0] < dist:
                    segment += 1
                d0, t0 = anchor_positions[segment]
                d1, t1 = anchor_positions[segment + 1]
                if d1 <= d0:
                    when = t0
                else:
                    when = t0 + (t1 - t0) * ((dist - d0) / (d1 - d0))
            times.append(when)

    return [
        TrackPoint(
            lat=point.lat,
            lon=point.lon,
            ele=point.ele,
            time=datetime.fromtimestamp(when, tz=timezone.utc),
        )
        for point, when in zip(points, times)
    ]


def _post_json(url: str, endpoint_name: str, payload: dict, timeout_s: float) -> dict:
    endpoint = url.rstrip("/") + endpoint_name
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(body).get("error") or body
        except json.JSONDecodeError:
            detail = body
        raise MapMatchError(f"Valhalla HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MapMatchError(f"cannot reach Valhalla at {endpoint}: {exc}") from exc


def _request_trace_route(url: str, payload: dict, timeout_s: float) -> dict:
    return _post_json(url, "/trace_route", payload, timeout_s)


def _route_pair(
    start: TrackPoint,
    end: TrackPoint,
    url: str,
    timeout_s: float,
) -> list[TrackPoint]:
    """Route between two ordered anchors as an explicit bicycle leg."""
    payload = {
        "locations": [
            {"lat": round(start.lat, 6), "lon": round(start.lon, 6)},
            {"lat": round(end.lat, 6), "lon": round(end.lon, 6)},
        ],
        "costing": "bicycle",
        "directions_options": {"units": "kilometers", "language": "en-US"},
    }
    response = _post_json(url, "/route", payload, timeout_s)
    legs = ((response.get("trip") or {}).get("legs") or []) if isinstance(response, dict) else []
    if not legs or not isinstance(legs[0], dict) or not legs[0].get("shape"):
        raise MapMatchError("Valhalla /route returned no shape")
    try:
        decoded = decode_polyline(legs[0]["shape"], precision=6)
    except ValueError as exc:
        raise MapMatchError(f"cannot decode Valhalla shape: {exc}") from exc
    return [TrackPoint(lat=lat, lon=lon) for lat, lon in decoded]


def _implied_kmh(a: TrackPoint, b: TrackPoint, distance_m: float) -> float | None:
    if a.time is None or b.time is None:
        return None
    dt = (b.time - a.time).total_seconds()
    if dt <= 0:
        return None
    return distance_m / dt * 3.6


def _max_implied_speed(points: list[TrackPoint], skip: int | None = None) -> float:
    remaining = [p for index, p in enumerate(points) if index != skip]
    worst = 0.0
    for a, b in zip(remaining, remaining[1:]):
        speed = _implied_kmh(a, b, haversine_m(a.lat, a.lon, b.lat, b.lon))
        if speed is not None:
            worst = max(worst, speed)
    return worst


def _route_anchors(
    anchors: list[TrackPoint],
    url: str,
    timeout_s: float,
    max_speed_kmh: float = 55.0,
) -> tuple[list[TrackPoint], int, int]:
    """Fallback reconstruction: ordered road legs, dropping implausible anchors.

    Valhalla's trace_route map_snap can silently truncate sparse Timeline
    sequences. Explicit /route calls between consecutive reasonable anchors
    are more predictable. Anchors that imply impossible speeds or huge detours
    are removed iteratively, then the remaining road legs are concatenated and
    timestamps are interpolated from the retained anchors.
    """
    working = sorted(
        [a for a in anchors if a.time is not None] or list(anchors),
        key=lambda a: a.time or datetime.min.replace(tzinfo=timezone.utc),
    )
    if len(working) < 2:
        raise MapMatchError("at least two timed anchors are required")
    removed = 0
    max_removals = max(1, int(len(working) * 0.4))

    while True:
        legs: list[list[TrackPoint]] = []
        leg_distances: list[float] = []
        failure: int | None = None
        for index, (a, b) in enumerate(zip(working, working[1:])):
            if haversine_m(a.lat, a.lon, b.lat, b.lon) < 3.0:
                legs.append([TrackPoint(a.lat, a.lon), TrackPoint(b.lat, b.lon)])
                leg_distances.append(0.0)
                continue
            try:
                shape = _route_pair(a, b, url, timeout_s)
            except MapMatchError as exc:
                if "cannot reach Valhalla" in str(exc):
                    raise
                failure = index
                break
            legs.append(shape)
            leg_distances.append(track_distance_m(shape))

        if failure is not None:
            if removed >= max_removals or len(working) <= 2:
                raise MapMatchError(f"no bicycle route between anchors (leg {failure + 1})")
            # Drop whichever endpoint yields the least implausible remaining
            # sequence (the bad point itself is usually the clear winner).
            drop = min(
                (failure, failure + 1),
                key=lambda idx: _max_implied_speed(working, skip=idx),
            )
            del working[drop]
            removed += 1
            continue

        # Identify route legs whose length is incompatible with anchor timing.
        bad_leg: tuple[float, int] | None = None
        for index, (a, b) in enumerate(zip(working, working[1:])):
            route_m = leg_distances[index]
            direct_m = haversine_m(a.lat, a.lon, b.lat, b.lon)
            speed = _implied_kmh(a, b, route_m)
            issue = 0.0
            if speed is not None and speed > max_speed_kmh:
                issue = max(issue, speed / max_speed_kmh)
            if direct_m > 80.0 and route_m > direct_m * 3.0:
                issue = max(issue, route_m / direct_m)
            if issue > 1.0 and (bad_leg is None or issue > bad_leg[0]):
                bad_leg = (issue, index)

        if bad_leg is not None:
            if len(working) <= 2:
                # Only two anchors remain; retain the road route and let the
                # low confidence flag communicate the timing uncertainty.
                break
            if removed >= max_removals:
                raise MapMatchError("implausible route speed or detour after anchor cleanup")
            index = bad_leg[1]
            drop = min(
                (index, index + 1),
                key=lambda idx: _max_implied_speed(working, skip=idx),
            )
            del working[drop]
            removed += 1
            continue

        break

    routed: list[TrackPoint] = []
    for leg in legs:
        for point in leg:
            if routed and haversine_m(routed[-1].lat, routed[-1].lon, point.lat, point.lon) < 0.5:
                continue
            routed.append(TrackPoint(lat=point.lat, lon=point.lon))
    if len(routed) < 2:
        raise MapMatchError("Valhalla returned fewer than two routed points")
    return interpolate_times(routed, working), removed, len(legs)


def match_anchors(
    anchors: list[TrackPoint],
    url: str = "http://127.0.0.1:8002",
    timeout_s: float = 30.0,
    search_radius_m: int = 100,
) -> MatchResult:
    """Map-match sparse Timeline anchors to the bicycle network via Valhalla."""
    if len(anchors) < 2:
        raise MapMatchError("at least two anchors are required")
    anchor_km = track_distance_m(anchors) / 1000.0

    trace_error: str | None = None
    try:
        payload = {
            "shape": [
                {"lat": round(point.lat, 6), "lon": round(point.lon, 6)}
                for point in anchors
            ],
            "shape_match": "map_snap",
            "costing": "bicycle",
            "search_radius": search_radius_m,
            "gps_accuracy": 20,
            "breakage_distance": 5000,
            "interpolation_distance": 5,
            "shape_format": "polyline6",
            "directions_options": {"units": "kilometers", "language": "en-US"},
        }
        response = _request_trace_route(url, payload, timeout_s)
        trip = response.get("trip") if isinstance(response, dict) else None
        if not isinstance(trip, dict):
            raise MapMatchError("Valhalla response has no trip")
        legs = trip.get("legs") or []
        if not isinstance(legs, list) or not legs:
            raise MapMatchError("Valhalla returned no route legs")

        routed: list[TrackPoint] = []
        for leg in legs:
            shape = leg.get("shape") if isinstance(leg, dict) else None
            if not shape:
                continue
            try:
                decoded = decode_polyline(shape, precision=6)
            except ValueError as exc:
                raise MapMatchError(f"cannot decode Valhalla shape: {exc}") from exc
            for lat, lon in decoded:
                if routed and haversine_m(routed[-1].lat, routed[-1].lon, lat, lon) < 0.5:
                    continue
                routed.append(TrackPoint(lat=lat, lon=lon))

        if len(routed) < 2:
            raise MapMatchError("Valhalla returned fewer than two routed points")

        routed = interpolate_times(routed, anchors)
        route_km = track_distance_m(routed) / 1000.0
        detour_ratio = route_km / anchor_km if anchor_km > 0.01 else None

        # A wildly long or short routed track indicates a bad snap (e.g. sparse
        # anchors on parallel roads or an endpoint outside the tile coverage).
        if detour_ratio is not None and (detour_ratio > 3.0 or detour_ratio < 0.9):
            raise MapMatchError(
                f"implausible route distance ({route_km:.2f} km vs {anchor_km:.2f} km direct)"
            )
        if len(legs) == 1 and detour_ratio is not None and detour_ratio <= 1.35:
            confidence = "high" if len(anchors) >= 5 else "medium"
        elif len(legs) == 1 and (detour_ratio is None or detour_ratio <= 1.8):
            confidence = "medium"
        else:
            confidence = "low"
        return MatchResult(
            points=routed,
            distance_km=round(route_km, 3),
            confidence=confidence,
            legs=len(legs),
            detour_ratio=round(detour_ratio, 3) if detour_ratio is not None else None,
            anchors=len(anchors),
            method="trace_route",
        )
    except MapMatchError as exc:
        if "cannot reach Valhalla" in str(exc):
            raise
        trace_error = str(exc)

    # Fallback for traces that map_snap truncates or rejects.
    routed, removed, leg_count = _route_anchors(anchors, url, timeout_s)
    route_km = track_distance_m(routed) / 1000.0
    detour_ratio = route_km / anchor_km if anchor_km > 0.01 else None
    # The raw anchor polyline can be longer than the road route because noisy
    # points zigzag around the actual path, so a lower ratio is acceptable.
    if detour_ratio is not None and (detour_ratio > 3.5 or detour_ratio < 0.5):
        raise MapMatchError(
            f"{trace_error}; fallback route also implausible "
            f"({route_km:.2f} km vs {anchor_km:.2f} km direct)"
        )
    confidence = "low"
    if removed == 0 and leg_count <= 2 and (detour_ratio is None or detour_ratio <= 1.35):
        confidence = "medium"
    return MatchResult(
        points=routed,
        distance_km=round(route_km, 3),
        confidence=confidence,
        legs=leg_count,
        detour_ratio=round(detour_ratio, 3) if detour_ratio is not None else None,
        anchors=len(anchors) - removed,
        method="ordered_route",
        removed_anchors=removed,
    )


def _refine_one(activity_path: Path, activity: dict, url: str, timeout_s: float, radius_m: int) -> dict:
    route = activity.get("route") or {}
    gpx_path = activity_path.parent / str(route.get("file") or "")
    if not route.get("file") or not gpx_path.exists():
        raise MapMatchError("route file is missing")
    saved_anchors = (activity.get("timeline") or {}).get("anchors")
    if saved_anchors:
        anchors = [TrackPoint.from_dict(item) for item in saved_anchors]
    elif route.get("quality") == "approximate":
        # Older Timeline records did not store anchors separately; their GPX
        # still contains the sparse points.
        anchors = read_gpx(gpx_path)
    else:
        raise MapMatchError(
            "original Timeline anchors are not stored in this activity; cannot re-match"
        )
    if len(anchors) < 2:
        raise MapMatchError("fewer than two Timeline anchors are available")
    result = match_anchors(anchors, url=url, timeout_s=timeout_s, search_radius_m=radius_m)
    return {"activity_path": activity_path, "activity": activity, "gpx_path": gpx_path, "result": result}


def refine_timeline(
    root: str | Path,
    year: int = 2026,
    url: str = "http://127.0.0.1:8002",
    workers: int = 4,
    force: bool = False,
    dry_run: bool = False,
    timeout_s: float = 30.0,
    search_radius_m: int = 100,
) -> dict:
    """Replace sparse Timeline anchors with map-matched bicycle routes.

    Only Timeline activities (approximate by default, any quality with force)
    are touched. Rides that fail to match keep their existing approximate track.
    """
    root = Path(root)
    year_dir = root / "activities" / str(year)
    selected: list[tuple[Path, dict]] = []
    skipped = 0
    for path in sorted(year_dir.glob("*.yaml")) if year_dir.exists() else []:
        activity = load_activity(path)
        if activity.get("source") != "timeline":
            continue
        quality = (activity.get("route") or {}).get("quality")
        if quality == "map_matched" and not force:
            skipped += 1
            continue
        if quality not in {"approximate", "map_matched"}:
            continue
        selected.append((path, activity))

    failures: list[dict] = []
    matches: list[dict] = []
    if selected:
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            futures = {
                pool.submit(_refine_one, path, activity, url, timeout_s, search_radius_m): activity
                for path, activity in selected
            }
            for future in as_completed(futures):
                activity = futures[future]
                try:
                    matches.append(future.result())
                except Exception as exc:  # keep the fallback track on any failure
                    failures.append(
                        {"id": activity.get("id"), "error": str(exc), "error_type": type(exc).__name__}
                    )

    written = 0
    for match in sorted(matches, key=lambda item: str(item["activity"].get("id"))):
        activity = match["activity"]
        result: MatchResult = match["result"]
        if dry_run:
            written += 1
            continue
        gpx_path: Path = match["gpx_path"]
        route = activity.get("route") or {}
        write_gpx(gpx_path, result.points, name=str(activity.get("name") or f"Timeline ride {activity.get('start', '')[:10]}"))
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
        metrics = activity.get("metrics") or {}
        metrics["distance_km"] = result.distance_km
        moving_s = int(metrics.get("moving_time_s") or 0)
        metrics["avg_speed_kmh"] = (
            round(result.distance_km / (moving_s / 3600.0), 2) if moving_s else None
        )
        activity["metrics"] = metrics
        save_activity(match["activity_path"], activity)
        written += 1

    failures.sort(key=lambda item: str(item["id"]))
    return {
        "selected": len(selected),
        "written": written,
        "skipped": skipped,
        "failed": len(failures),
        "failures": failures,
    }
