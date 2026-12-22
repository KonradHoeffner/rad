from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path

from .geo import haversine_m, read_gpx
from .model import iter_activity_paths, load_activity
from .util import parse_date, parse_dt, to_local


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return float(ordered[lower])
    weight = index - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def _resample(points, step_m: float) -> tuple[list[float], list[float], list[float | None], float]:
    """Return local x/y (metres), timestamps (epoch seconds) and total length."""
    if len(points) < 2:
        return [], [], [], 0.0
    lat0 = points[0].lat
    lon0 = points[0].lon
    xy = []
    for point in points:
        x = (point.lon - lon0) * 111_320.0 * math.cos(math.radians(lat0))
        y = (point.lat - lat0) * 111_195.0
        xy.append((x, y))
    cumulative = [0.0]
    for (x1, y1), (x2, y2) in zip(xy, xy[1:]):
        cumulative.append(cumulative[-1] + math.hypot(x2 - x1, y2 - y1))
    total = cumulative[-1]
    if total < step_m * 2:
        return [], [], [], total
    count = int(total / step_m) + 1
    xs, ys, times = [], [], []
    segment = 0
    for index in range(count):
        target = index * step_m
        while segment + 1 < len(cumulative) and cumulative[segment + 1] < target:
            segment += 1
        if segment + 1 >= len(cumulative):
            frac = 1.0
        else:
            span = cumulative[segment + 1] - cumulative[segment]
            frac = (target - cumulative[segment]) / span if span > 0 else 0.0
        if segment + 1 < len(xy):
            x = xy[segment][0] + (xy[segment + 1][0] - xy[segment][0]) * frac
            y = xy[segment][1] + (xy[segment + 1][1] - xy[segment][1]) * frac
        else:
            x, y = xy[segment]
        a = points[segment]
        b = points[segment + 1] if segment + 1 < len(points) else points[segment]
        if a.time is not None and b.time is not None:
            stamp = a.time.timestamp() + (b.time.timestamp() - a.time.timestamp()) * frac
        elif a.time is not None:
            stamp = a.time.timestamp()
        elif b.time is not None:
            stamp = b.time.timestamp()
        else:
            stamp = None
        xs.append(x)
        ys.append(y)
        times.append(stamp)
    return xs, ys, times, total


def detect_corners(
    points,
    step_m: float = 5.0,
    window_m: float = 15.0,
    angle_threshold_deg: float = 25.0,
    merge_m: float = 15.0,
) -> list[dict]:
    """Detect corners on a GPS track and estimate speed through each corner.

    Geometry and speed use a distance-resampled version of the track. A corner
    is a local maximum of heading change between the track ``window_m`` before
    and after a point, above ``angle_threshold_deg``. Nearby detections are
    merged into one corner at the sharpest apex.
    """
    if step_m <= 0 or window_m <= 0:
        raise ValueError("step_m and window_m must be positive")
    xs, ys, times, total = _resample(points, step_m)
    if not xs:
        return []
    span = max(1, int(round(window_m / step_m)))
    if len(xs) < 2 * span + 1:
        return []

    turns = [0.0] * len(xs)
    for index in range(span, len(xs) - span):
        heading_before = math.atan2(ys[index] - ys[index - span], xs[index] - xs[index - span])
        heading_after = math.atan2(ys[index + span] - ys[index], xs[index + span] - xs[index])
        delta = (heading_after - heading_before + math.pi) % (2 * math.pi) - math.pi
        turns[index] = abs(math.degrees(delta))

    candidates = []
    for index in range(1, len(turns) - 1):
        if turns[index] < angle_threshold_deg:
            continue
        if turns[index] < turns[index - 1] or turns[index] < turns[index + 1]:
            continue
        if candidates and (index - candidates[-1][0]) * step_m < merge_m:
            if turns[index] > turns[candidates[-1][0]]:
                candidates[-1] = (index, turns[index])
        else:
            candidates.append((index, turns[index]))

    def speed_between(start: int, end: int) -> float | None:
        if start < 0 or end >= len(times) or end <= start:
            return None
        t0, t1 = times[start], times[end]
        if t0 is None or t1 is None or t1 <= t0:
            return None
        return (end - start) * step_m / (t1 - t0) * 3.6

    result = []
    for index, angle in candidates:
        corner_speed = speed_between(max(0, index - span), min(len(xs) - 1, index + span))
        approach_speed = speed_between(max(0, index - 3 * span), max(1, index - span))
        # Prefer nearest original point to the resampled apex in local coordinates.
        origin = points[0]
        apex_x, apex_y = xs[index], ys[index]
        best_point = points[0]
        best_d2 = float("inf")
        cos_lat = math.cos(math.radians(origin.lat))
        for point in points:
            px = (point.lon - origin.lon) * 111_320.0 * cos_lat
            py = (point.lat - origin.lat) * 111_195.0
            d2 = (px - apex_x) ** 2 + (py - apex_y) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_point = point
        result.append(
            {
                "distance_m": round(index * step_m, 1),
                "lat": best_point.lat,
                "lon": best_point.lon,
                "angle_deg": round(angle, 2),
                "corner_speed_kmh": round(corner_speed, 2) if corner_speed is not None else None,
                "approach_speed_kmh": round(approach_speed, 2) if approach_speed is not None else None,
            }
        )
    return result


def _nearest_anchor_m(lat: float, lon: float, anchors: list[dict]) -> float | None:
    if not anchors:
        return None
    return min(haversine_m(lat, lon, float(a["lat"]), float(a["lon"])) for a in anchors)


def analyze_corners(
    root: str | Path,
    year: int | None = None,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    bikes: list[str] | None = None,
    sources: list[str] | None = None,
    step_m: float = 5.0,
    window_m: float = 15.0,
    angle_threshold_deg: float = 25.0,
    out_dir: str | Path | None = None,
) -> dict:
    """Detect corners across activities and summarise cornering-speed ratios."""
    root = Path(root)
    if date_from is not None and not isinstance(date_from, date):
        date_from = parse_date(date_from)
    if date_to is not None and not isinstance(date_to, date):
        date_to = parse_date(date_to)
    bike_filter = set(bikes) if bikes else None
    source_filter = set(sources) if sources else None
    rows: list[dict] = []
    activity_count = 0
    for path in iter_activity_paths(root, year):
        activity = load_activity(path)
        day = to_local(parse_dt(activity["start"])).date()
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        bike = activity.get("bike") or "unknown"
        if bike_filter and bike not in bike_filter:
            continue
        source = activity.get("source") or ""
        if source_filter and source not in source_filter:
            continue
        route = activity.get("route") or {}
        route_file = route.get("file")
        gpx_path = path.parent / str(route_file or "")
        if not route_file or not gpx_path.exists():
            continue
        points = read_gpx(gpx_path)
        if len(points) < 3:
            continue
        metrics = activity.get("metrics") or {}
        avg_speed = float(metrics.get("avg_speed_kmh") or 0.0)
        anchors = (activity.get("timeline") or {}).get("anchors") or []
        detected = detect_corners(
            points, step_m=step_m, window_m=window_m,
            angle_threshold_deg=angle_threshold_deg,
        )
        activity_count += 1
        for corner in detected:
            corner_speed = corner["corner_speed_kmh"]
            approach = corner["approach_speed_kmh"]
            nearest_anchor = _nearest_anchor_m(corner["lat"], corner["lon"], anchors)
            rows.append(
                {
                    "id": activity.get("id"),
                    "date": day.isoformat(),
                    "bike": bike,
                    "source": activity.get("source") or "",
                    "route_quality": route.get("quality") or "",
                    "lat": corner["lat"],
                    "lon": corner["lon"],
                    "distance_m": corner["distance_m"],
                    "angle_deg": corner["angle_deg"],
                    "corner_speed_kmh": corner_speed,
                    "approach_speed_kmh": approach,
                    "ride_avg_speed_kmh": round(avg_speed, 2),
                    "corner_to_avg_ratio": round(corner_speed / avg_speed, 4) if corner_speed is not None and avg_speed > 0 else None,
                    "corner_to_approach_ratio": round(corner_speed / approach, 4) if corner_speed is not None and approach not in (None, 0) else None,
                    "nearest_anchor_m": round(nearest_anchor, 1) if nearest_anchor is not None else None,
                }
            )

    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["bike"], []).append(row)
    summary = []
    for name in sorted(groups):
        group = groups[name]
        ratios = [r["corner_to_avg_ratio"] for r in group if r["corner_to_avg_ratio"] is not None]
        approach_ratios = [r["corner_to_approach_ratio"] for r in group if r["corner_to_approach_ratio"] is not None]
        anchors = [r["nearest_anchor_m"] for r in group if r["nearest_anchor_m"] is not None]
        summary.append(
            {
                "bike": name,
                "activities": len({r["id"] for r in group}),
                "corners": len(group),
                "corners_per_activity": round(len(group) / max(1, len({r["id"] for r in group})), 1),
                "median_angle_deg": round(_percentile([r["angle_deg"] for r in group], 0.5), 1),
                "median_corner_speed_kmh": round(_percentile([r["corner_speed_kmh"] for r in group if r["corner_speed_kmh"] is not None], 0.5), 2),
                "median_corner_to_avg": round(_percentile(ratios, 0.5), 3) if ratios else None,
                "ratio_iqr": round(_percentile(ratios, 0.75) - _percentile(ratios, 0.25), 3) if ratios else None,
                "ratio_p10": round(_percentile(ratios, 0.1), 3) if ratios else None,
                "ratio_p90": round(_percentile(ratios, 0.9), 3) if ratios else None,
                "median_corner_to_approach": round(_percentile(approach_ratios, 0.5), 3) if approach_ratios else None,
                "median_nearest_anchor_m": round(_percentile(anchors, 0.5), 1) if anchors else None,
                "share_corners_within_30m_of_anchor": round(len([d for d in anchors if d <= 30.0]) / len(group), 3) if anchors else None,
            }
        )

    out_dir = Path(out_dir) if out_dir else root / "reports" / "corners" / str(year or "all")
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "corners.csv"
    fieldnames = [
        "id", "date", "bike", "source", "route_quality", "lat", "lon", "distance_m",
        "angle_deg", "corner_speed_kmh", "approach_speed_kmh", "ride_avg_speed_kmh",
        "corner_to_avg_ratio", "corner_to_approach_ratio", "nearest_anchor_m",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "# Corner detection and cornering-speed analysis",
        "",
        f"- Activities analysed: {activity_count}",
        f"- Corners detected: {len(rows)}",
        f"- Parameters: step {step_m} m, heading window {window_m} m, angle threshold {angle_threshold_deg}°",
        "",
        "A corner is a local maximum of heading change above the angle threshold.",
        "Corner speed is the average speed over ±window around the apex; approach",
        "speed is over the 15–30 m before the apex. `corner/avg` is corner speed",
        "divided by whole-ride average speed; `corner/approach` is a braking proxy",
        "(well below 1 means slowing down for the corner).",
        "",
        "| bike | activities | corners | corners/activity | median corner speed km/h | corner/avg median | corner/avg IQR | corner/avg p10–p90 | corner/approach median | median nearest anchor m | corners within 30 m of anchor |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in summary:
        lines.append(
            f"| {item['bike']} | {item['activities']} | {item['corners']} | {item['corners_per_activity']} | "
            f"{item['median_corner_speed_kmh']} | {item['median_corner_to_avg']} | {item['ratio_iqr']} | "
            f"{item['ratio_p10']}–{item['ratio_p90']} | {item['median_corner_to_approach']} | "
            f"{item['median_nearest_anchor_m']} | "
            f"{round(item['share_corners_within_30m_of_anchor'] * 100) if item['share_corners_within_30m_of_anchor'] is not None else 'n/a'}% |"
        )
    has_timeline = any(row["source"] == "timeline" for row in rows)
    lines += ["", "## Data-quality warning", ""]
    if has_timeline:
        lines += [
            "For Google Timeline rides, track positions are routed map-matched geometry but",
            "timestamps are interpolated between sparse Timeline anchors. Corner speed",
            "estimated here for Timeline rides therefore reflects the anchor-segment speed",
            "much more than real braking into/out of a bend. Use recorded tracks (Strava or",
            "intervals.icu) for a trustworthy cornering analysis; filter them with",
            "`--source strava,intervals`.",
        ]
    else:
        lines += [
            "All analysed routes are recorded tracks (GPS timestamps measured by the",
            "recording device). Corner speeds are direct measurements over the track",
            "geometry and timestamps, subject only to GPS noise.",
        ]
    lines += ["", "Sources included: " + ", ".join(sorted({row["source"] for row in rows}) or {"none"}), ""]
    summary_path = out_dir / "summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "activities": activity_count,
        "corners": len(rows),
        "summary": summary,
        "out_dir": str(out_dir),
        "generated": [str(csv_path), str(summary_path)],
        "rows": rows,
    }
