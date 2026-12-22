from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .bikes import load_bikes
from .model import load_activities, local_start
from .reconcile import markdown_table
from .util import parse_dt


def _duration(seconds: float | int | None) -> str:
    if not seconds:
        return "0:00"
    total = int(round(float(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}" if hours else f"{minutes} min"


def _speed(distance_km: float, moving_s: float | int | None) -> float | None:
    if not moving_s:
        return None
    return distance_km / (float(moving_s) / 3600.0)


def compute_stats(root: str | Path, year: int = 2026) -> dict:
    root = Path(root)
    config = load_bikes(root)
    activities = sorted(
        load_activities(root, year),
        key=lambda a: parse_dt(a["start"]),
    )

    rows: list[dict] = []
    per_bike: dict[str, dict] = defaultdict(
        lambda: {
            "rides": 0,
            "distance_km": 0.0,
            "moving_time_s": 0,
            "elevation_gain_m": 0.0,
            "elevation_rides": 0,
        }
    )
    per_month: dict[str, dict] = defaultdict(
        lambda: {"rides": 0, "distance_km": 0.0, "moving_time_s": 0}
    )
    per_quality: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"rides": 0, "distance_km": 0.0}
    )
    unknown: list[dict] = []
    warnings: list[str] = []
    all_distance_km = 0.0
    all_moving_time_s = 0

    for activity in activities:
        start = local_start(activity)
        metrics = activity.get("metrics") or {}
        route = activity.get("route") or {}
        bike = activity.get("bike") or "unknown"
        distance = float(metrics.get("distance_km") or 0.0)
        moving = int(metrics.get("moving_time_s") or 0)
        elapsed = int(metrics.get("elapsed_time_s") or 0)
        elevation = metrics.get("elevation_gain_m")
        speed = _speed(distance, moving)
        all_distance_km += distance
        all_moving_time_s += moving
        resolved = bike in config.bikes
        if not resolved and bike != "unknown":
            warnings.append(
                f"{activity.get('id')}: bike {bike!r} is not registered; excluded from per-bike totals"
            )
        rows.append(
            {
                "id": activity.get("id"),
                "source": activity.get("source"),
                "source_id": activity.get("source_id"),
                "name": activity.get("name") or "",
                "activity_type": activity.get("activity_type") or "",
                "start": activity.get("start"),
                "end": activity.get("end"),
                "local_date": start.date().isoformat(),
                "local_month": start.strftime("%Y-%m"),
                "bike": bike,
                "bike_name": config.bike_name(bike) if resolved else "",
                "bike_source": activity.get("bike_source") or "",
                "distance_km": round(distance, 3),
                "moving_time_s": moving,
                "elapsed_time_s": elapsed,
                "avg_speed_kmh": round(speed, 2) if speed is not None else None,
                "elevation_gain_m": elevation if elevation is not None else None,
                "speed_quality": metrics.get("speed_quality") or "",
                "route_quality": route.get("quality") or "",
                "route_confidence": route.get("confidence") or "",
                "route_file": route.get("file") or "",
            }
        )
        month = per_month[start.strftime("%Y-%m")]
        month["rides"] += 1
        month["distance_km"] += distance
        month["moving_time_s"] += moving
        per_quality[(str(activity.get("source")), str(route.get("quality")))][
            "rides"
        ] += 1
        per_quality[(str(activity.get("source")), str(route.get("quality")))][
            "distance_km"
        ] += distance

        if not resolved:
            unknown.append(
                {
                    "id": activity.get("id"),
                    "date": start.date().isoformat(),
                    "distance_km": distance,
                    "reason": f"bike={bike!r}",
                }
            )
            continue
        bucket = per_bike[bike]
        bucket["rides"] += 1
        bucket["distance_km"] += distance
        bucket["moving_time_s"] += moving
        if elevation is not None:
            bucket["elevation_gain_m"] += float(elevation)
            bucket["elevation_rides"] += 1

    # Keep every registered bike visible, even with zero rides.
    for bike in config.bikes:
        _ = per_bike[bike]

    totals = {
        "rides": sum(b["rides"] for b in per_bike.values()),
        "distance_km": sum(b["distance_km"] for b in per_bike.values()),
        "moving_time_s": sum(b["moving_time_s"] for b in per_bike.values()),
        "unknown_rides": len(unknown),
        "all_activities": len(activities),
        "all_distance_km": all_distance_km,
        "all_moving_time_s": all_moving_time_s,
        "unknown_distance_km": all_distance_km - sum(
            b["distance_km"] for b in per_bike.values()
        ),
    }
    totals["avg_speed_kmh"] = _speed(totals["distance_km"], totals["moving_time_s"])
    totals["all_avg_speed_kmh"] = _speed(all_distance_km, all_moving_time_s)
    return {
        "year": year,
        "activities": activities,
        "rows": rows,
        "per_bike": dict(per_bike),
        "per_month": dict(sorted(per_month.items())),
        "per_quality": dict(sorted(per_quality.items())),
        "totals": totals,
        "unknown": unknown,
        "warnings": warnings,
        "bike_config": config,
    }


def _km(value: float) -> str:
    return f"{value:,.1f}".replace(",", " ")


def _num(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def render_markdown(result: dict) -> str:
    year = result["year"]
    totals = result["totals"]
    config = result["bike_config"]
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    lines = [
        f"# Bicycle statistics — {year}",
        "",
        f"Generated: {now}",
        "",
        "Average speed is distance divided by moving time across the group (not a mean of "
        "per-ride averages). Rides with an unresolved bike are excluded from per-bike and "
        "resolved totals below and listed separately; the all-activity overview includes "
        "them.",
        "",
        "## All activities",
        "",
        f"- Activities: **{totals['all_activities']}** "
        f"({totals['unknown_rides']} without a resolved bike, "
        f"{totals['unknown_distance_km']:.1f} km)",
        f"- Distance: **{_km(totals['all_distance_km'])} km**",
        f"- Moving time: **{_duration(totals['all_moving_time_s'])}**",
        f"- Average speed: **{_num(totals['all_avg_speed_kmh'])} km/h**",
        "",
        "## Totals (resolved bikes)",
        "",
        f"- Rides: **{totals['rides']}**",
        f"- Distance: **{_km(totals['distance_km'])} km**",
        f"- Moving time: **{_duration(totals['moving_time_s'])}**",
        f"- Average speed: **{_num(totals['avg_speed_kmh'])} km/h**",
        f"- Unresolved-bike rides excluded: **{totals['unknown_rides']}** "
        f"(of {totals['all_activities']} activities in {year})",
        "",
        "## Per bike",
        "",
    ]
    rows = []
    for bike in config.bikes:
        bucket = result["per_bike"].get(bike) or {
            "rides": 0,
            "distance_km": 0.0,
            "moving_time_s": 0,
            "elevation_gain_m": 0.0,
            "elevation_rides": 0,
        }
        elevation = (
            f"{_km(bucket['elevation_gain_m'])} m"
            if bucket["elevation_rides"]
            else "—"
        )
        rows.append(
            [
                config.bike_name(bike),
                str(bucket["rides"]),
                _km(bucket["distance_km"]),
                _duration(bucket["moving_time_s"]),
                _num(_speed(bucket["distance_km"], bucket["moving_time_s"])),
                elevation,
            ]
        )
    # Any per-bike key not in config (should not happen after validation).
    for bike in sorted(set(result["per_bike"]) - set(config.bikes)):
        bucket = result["per_bike"][bike]
        rows.append(
            [
                bike,
                str(bucket["rides"]),
                _km(bucket["distance_km"]),
                _duration(bucket["moving_time_s"]),
                _num(_speed(bucket["distance_km"], bucket["moving_time_s"])),
                _num(bucket["elevation_gain_m"]) if bucket["elevation_rides"] else "—",
            ]
        )
    lines.append(
        markdown_table(
            ["Bike", "Rides", "km", "Moving time", "Avg km/h", "Elevation gain"],
            rows,
        )
    )

    lines += ["", "## By month", ""]
    rows = []
    for month, bucket in result["per_month"].items():
        rows.append(
            [
                month,
                str(bucket["rides"]),
                _km(bucket["distance_km"]),
                _duration(bucket["moving_time_s"]),
                _num(_speed(bucket["distance_km"], bucket["moving_time_s"])),
            ]
        )
    lines.append(
        markdown_table(
            ["Month", "Rides", "km", "Moving time", "Avg km/h"],
            rows,
        )
    )

    lines += ["", "## Data quality", ""]
    rows = []
    for (source, quality), bucket in result["per_quality"].items():
        rows.append(
            [
                source,
                quality,
                str(bucket["rides"]),
                _km(bucket["distance_km"]),
            ]
        )
    lines.append(
        markdown_table(
            ["Source", "Route quality", "Rides", "km"],
            rows,
        )
    )

    lines += ["", "## Unresolved bikes", ""]
    rows = [
        [item["date"], item["id"], _km(item["distance_km"]), item["reason"]]
        for item in result["unknown"]
    ]
    lines.append(markdown_table(["Date", "Activity", "km", "Reason"], rows))

    if result["warnings"]:
        lines += ["", "## Warnings", ""]
        lines.extend(f"- {warning}" for warning in result["warnings"])
    lines.append("")
    return "\n".join(lines)


CSV_COLUMNS = [
    "id",
    "source",
    "source_id",
    "name",
    "activity_type",
    "start",
    "end",
    "local_date",
    "local_month",
    "bike",
    "bike_name",
    "bike_source",
    "distance_km",
    "moving_time_s",
    "elapsed_time_s",
    "avg_speed_kmh",
    "elevation_gain_m",
    "speed_quality",
    "route_quality",
    "route_confidence",
    "route_file",
]


def write_stats(root: str | Path, year: int = 2026, write: bool = True) -> dict:
    root = Path(root)
    result = compute_stats(root, year)
    report_path = root / "reports" / f"{year}.md"
    csv_path = root / "data" / f"{year}.csv"
    if write:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_markdown(result), encoding="utf-8")
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for row in result["rows"]:
                writer.writerow({key: row.get(key) for key in CSV_COLUMNS})
    result["report_path"] = str(report_path)
    result["csv_path"] = str(csv_path)
    return result
