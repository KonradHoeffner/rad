from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta

from .geo import TrackPoint, haversine_m


def movement_windows(
    points: list[TrackPoint],
    fallback_start: datetime | None = None,
    fallback_end: datetime | None = None,
    *,
    min_speed_kmh: float = 2.0,
    min_segment_m: float = 5.0,
    merge_gap_s: float = 180.0,
    min_window_m: float = 30.0,
) -> list[tuple[datetime, datetime]]:
    """Rough intervals in which a recorded track actually moved.

    Long stationary gaps (forgotten auto-pause or multi-day recordings) must not
    count as ride coverage. Falls back to start/end when there are no usable
    timed points (some synthetic fixtures and map-matched tracks).
    """
    segments: list[list] = []
    for a, b in zip(points, points[1:]):
        if a.time is None or b.time is None:
            continue
        dt = (b.time - a.time).total_seconds()
        if dt <= 0 or dt > 300:
            continue
        distance = haversine_m(a.lat, a.lon, b.lat, b.lon)
        if distance < min_segment_m:
            continue
        if distance / dt * 3.6 < min_speed_kmh:
            continue
        if segments and (a.time - segments[-1][1]).total_seconds() <= merge_gap_s:
            segments[-1][1] = b.time
            segments[-1][2] += distance
        else:
            segments.append([a.time, b.time, distance])
    windows = [
        (start, end)
        for start, end, distance in segments
        if distance >= min_window_m and end > start
    ]
    if windows:
        return windows
    if fallback_start is not None and fallback_end is not None and fallback_end > fallback_start:
        return [(fallback_start, fallback_end)]
    timed = sorted(point.time for point in points if point.time is not None)
    if len(timed) >= 2 and timed[-1] > timed[0]:
        return [(timed[0], timed[-1])]
    return []


def overlap_seconds(start: datetime, end: datetime, windows: list[tuple[datetime, datetime]]) -> float:
    total = 0.0
    for window_start, window_end in windows:
        delta = (min(end, window_end) - max(start, window_start)).total_seconds()
        if delta > 0:
            total += delta
    return total


def windows_overlap(
    first: list[tuple[datetime, datetime]],
    second: list[tuple[datetime, datetime]],
) -> float:
    total = 0.0
    for start_a, end_a in first:
        for start_b, end_b in second:
            delta = (min(end_a, end_b) - max(start_a, start_b)).total_seconds()
            if delta > 0:
                total += delta
    return total


def _interpolate(points: list[TrackPoint], when: datetime) -> tuple[float, float] | None:
    timed = [point for point in points if point.time is not None]
    if not timed or when < timed[0].time or when > timed[-1].time:
        return None
    for a, b in zip(timed, timed[1:]):
        if a.time <= when <= b.time:
            span = (b.time - a.time).total_seconds()
            if span <= 0:
                return a.lat, a.lon
            fraction = (when - a.time).total_seconds() / span
            return (
                a.lat + (b.lat - a.lat) * fraction,
                a.lon + (b.lon - a.lon) * fraction,
            )
    return None


def routes_match(
    points_a: list[TrackPoint],
    points_b: list[TrackPoint],
    windows_a: list[tuple[datetime, datetime]],
    windows_b: list[tuple[datetime, datetime]],
    *,
    tolerance_m: float = 120.0,
) -> bool:
    """Best-effort check whether two overlapping recordings show the same route."""
    sample_times: list[datetime] = []
    for start_a, end_a in windows_a:
        for start_b, end_b in windows_b:
            start = max(start_a, start_b)
            end = min(end_a, end_b)
            if end <= start:
                continue
            span = (end - start).total_seconds()
            steps = max(2, min(80, int(span // 10) + 1))
            for index in range(steps):
                sample_times.append(start + timedelta(seconds=span * index / (steps - 1)))
    if not sample_times:
        return False
    distances: list[float] = []
    for when in sample_times[:400]:
        pos_a = _interpolate(points_a, when)
        pos_b = _interpolate(points_b, when)
        if pos_a is None or pos_b is None:
            continue
        distances.append(haversine_m(pos_a[0], pos_a[1], pos_b[0], pos_b[1]))
    if len(distances) < 2:
        return False
    return statistics.median(distances) <= tolerance_m
