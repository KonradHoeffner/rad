from __future__ import annotations

import csv
import hashlib
import json
import math
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

from .bikes import load_bikes
from .geo import TrackPoint, haversine_m, read_gpx
from .model import iter_activity_paths, load_activity, local_start
from .util import parse_date

SURFACE_ATTRIBUTES = [
    "edge.names",
    "edge.surface",
    "edge.road_class",
    "edge.length",
    "edge.begin_shape_index",
    "edge.end_shape_index",
    "edge.way_id",
    "edge.use",
]

# Coarse classes for comparing terrain exposure between bikes. Valhalla emits
# values such as paved_smooth, paved, compacted, gravel, dirt, path and unknown.
SURFACE_GROUPS = {
    "paved": "paved",
    "paved_smooth": "paved",
    "paved_rough": "paved",
    "asphalt": "paved",
    "concrete": "paved",
    "compacted": "compacted",
    "fine_gravel": "compacted",
    "gravel": "unpaved",
    "dirt": "unpaved",
    "ground": "unpaved",
    "grass": "unpaved",
    "sand": "unpaved",
    "mud": "unpaved",
    "path": "unpaved",
    "unpaved": "unpaved",
    "impassable": "unpaved",
}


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


def downsample_track(
    points: list[TrackPoint], step_m: float = 20.0
) -> list[TrackPoint]:
    """Greedy spatial downsample for Valhalla map matching.

    Stationary GPS jitter at home (several multi-day Strava recordings contain
    long pauses) produces very few points because movement must exceed step_m.
    """
    if step_m <= 0:
        raise ValueError("step_m must be positive")
    if len(points) <= 2:
        return list(points)
    kept = [points[0]]
    last = points[0]
    for point in points[1:]:
        if haversine_m(last.lat, last.lon, point.lat, point.lon) >= step_m:
            kept.append(point)
            last = point
    if kept[-1] is not points[-1]:
        kept.append(points[-1])
    return kept


def build_trace_payload(
    shape_points: list[TrackPoint],
    costing: str = "bicycle",
    shape_match: str = "map_snap",
) -> dict:
    return {
        "shape": [
            {"lat": round(point.lat, 7), "lon": round(point.lon, 7)}
            for point in shape_points
        ],
        "costing": costing,
        "shape_match": shape_match,
        "units": "kilometers",
        "filters": {"attributes": SURFACE_ATTRIBUTES, "action": "include"},
    }


def request_trace_attributes(
    base_url: str,
    payload: dict,
    timeout: float = 90.0,
) -> dict:
    url = base_url.rstrip("/") + "/trace_attributes"
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(
            f"Valhalla trace_attributes failed ({exc.code}): {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach Valhalla at {base_url}: {exc.reason}"
        ) from exc


def _names(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return [str(value)]


def normalize_edges(response: dict) -> list[dict]:
    raw_edges = response.get("edges")
    if not isinstance(raw_edges, list):
        raise ValueError("Valhalla response has no edges list")
    edges: list[dict] = []
    for raw in raw_edges:
        if not isinstance(raw, dict):
            continue
        try:
            length_km = float(raw.get("length") or 0.0)
        except (TypeError, ValueError):
            length_km = 0.0
        surface = str(raw.get("surface") or "unknown").strip().lower()
        edges.append(
            {
                "names": _names(raw.get("names")),
                "surface": surface,
                "surface_group": surface_group(surface),
                "road_class": str(raw.get("road_class") or "unknown"),
                "use": str(raw.get("use") or "unknown"),
                "way_id": raw.get("way_id"),
                "length_km": length_km,
            }
        )
    return edges


def surface_group(surface: str) -> str:
    return SURFACE_GROUPS.get((surface or "unknown").strip().lower(), "unknown")


def _trace_signature(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _cached_edges(
    points: list[TrackPoint],
    cache_path: Path,
    base_url: str,
    step_m: float,
    costing: str,
    refresh: bool,
    timeout: float,
    trace_fn,
) -> tuple[list[dict], int, bool]:
    shape_points = downsample_track(points, step_m=step_m)
    payload = build_trace_payload(shape_points, costing=costing)
    signature = _trace_signature(payload)
    if not refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("signature") == signature:
                return normalize_edges(cached["response"]), len(shape_points), True
        except (json.JSONDecodeError, KeyError, OSError, ValueError):
            pass
    response = trace_fn(base_url, payload, timeout)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "signature": signature,
                "step_m": step_m,
                "shape_points": len(shape_points),
                "response": response,
            }
        ),
        encoding="utf-8",
    )
    return normalize_edges(response), len(shape_points), False


def summarize_edges(edges: list[dict]) -> dict:
    totals = {"paved": 0.0, "compacted": 0.0, "unpaved": 0.0, "unknown": 0.0}
    raw_surfaces: dict[str, float] = defaultdict(float)
    for edge in edges:
        length = float(edge.get("length_km") or 0.0)
        if length <= 0:
            continue
        group = edge.get("surface_group") or surface_group(edge.get("surface", ""))
        totals[group if group in totals else "unknown"] += length
        raw_surfaces[str(edge.get("surface") or "unknown")] += length
    matched_km = sum(totals.values())
    frac = {
        f"{key}_frac": (value / matched_km if matched_km else 0.0)
        for key, value in totals.items()
    }
    return {
        "matched_km": matched_km,
        "paved_km": totals["paved"],
        "compacted_km": totals["compacted"],
        "unpaved_km": totals["unpaved"],
        "unknown_km": totals["unknown"],
        "off_paved_frac": (
            (totals["compacted"] + totals["unpaved"]) / matched_km
            if matched_km
            else 0.0
        ),
        "raw_surfaces": dict(raw_surfaces),
        **frac,
    }


def _normalize_names(names: list[str]) -> str:
    if not names:
        return "(unnamed)"
    return names[0].strip() or "(unnamed)"


def analyze_surfaces(
    root: str | Path,
    year: int | None = 2026,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    sources: list[str] | None = None,
    bikes: list[str] | None = None,
    step_m: float = 20.0,
    base_url: str = "http://127.0.0.1:8002",
    costing: str = "bicycle",
    cache_dir: str | Path | None = None,
    out_dir: str | Path | None = None,
    refresh: bool = False,
    timeout: float = 90.0,
    trace_fn=request_trace_attributes,
) -> dict:
    """Map-match recorded tracks to Valhalla edges and summarise surfaces."""
    root = Path(root)
    start_day = parse_date(date_from) if isinstance(date_from, str) else date_from
    end_day = parse_date(date_to) if isinstance(date_to, str) else date_to
    source_filter = set(sources) if sources else None
    bike_filter = set(bikes) if bikes else None
    bike_config = load_bikes(root)
    cache_root = Path(cache_dir) if cache_dir else root / "work" / "surfaces"
    if out_dir is None:
        range_label = str(year) if year else "all"
        out_dir = root / "reports" / "surfaces" / f"{range_label}-recorded"
    out_dir = Path(out_dir)

    rows: list[dict] = []
    street_totals: dict[str, dict] = defaultdict(
        lambda: {
            "total_km": 0.0,
            "rides": 0,
            "rose_rides": 0,
            "city_rides": 0,
            "surfaces": defaultdict(float),
        }
    )
    warnings: list[str] = []
    cache_hits = 0

    for path in iter_activity_paths(root, year):
        activity = load_activity(path)
        start = local_start(activity)
        day = start.date()
        if start_day is not None and day < start_day:
            continue
        if end_day is not None and day > end_day:
            continue
        source = activity.get("source") or ""
        if source_filter and source not in source_filter:
            continue
        bike_key = activity.get("bike") or "unknown"
        if bike_filter and bike_key not in bike_filter:
            continue
        route = activity.get("route") or {}
        route_file = route.get("file")
        gpx_path = path.parent / str(route_file or "")
        if not route_file or not gpx_path.exists():
            continue
        points = read_gpx(gpx_path)
        if len(points) < 2:
            continue
        activity_id = str(activity.get("id") or path.stem)
        cache_path = cache_root / str(year or day.year) / f"{activity_id}.json"
        try:
            edges, shape_points, hit = _cached_edges(
                points, cache_path, base_url, step_m, costing, refresh, timeout, trace_fn
            )
        except (RuntimeError, OSError, ValueError) as exc:
            warnings.append(f"{activity_id}: Valhalla map-match failed ({exc})")
            continue
        if hit:
            cache_hits += 1
        if not edges:
            warnings.append(f"{activity_id}: Valhalla returned no edges")
            continue
        summary = summarize_edges(edges)
        if summary["matched_km"] <= 0:
            warnings.append(f"{activity_id}: no usable edge lengths")
            continue
        metrics = activity.get("metrics") or {}
        distance_km = float(metrics.get("distance_km") or 0.0)
        matched = summary["matched_km"]
        ratio = matched / distance_km if distance_km > 0 else None
        if ratio is not None and not (0.75 <= ratio <= 1.25):
            warnings.append(
                f"{activity_id}: matched length {matched:.2f} km differs from "
                f"recorded {distance_km:.2f} km (ratio {ratio:.2f})"
            )
        bike_info = bike_config.bikes.get(bike_key, {})
        bike_type = str(bike_info.get("type") or "unknown")
        if bike_type == "gravel":
            bike_class = "gravel"
        elif bike_type == "city":
            bike_class = "city"
        else:
            bike_class = "unknown"
        moving_s = float(metrics.get("moving_time_s") or 0.0)
        avg_speed = float(
            metrics.get("avg_speed_kmh")
            or (distance_km / (moving_s / 3600.0) if moving_s else 0.0)
        )
        rows.append(
            {
                "id": activity_id,
                "date": day.isoformat(),
                "time": start.strftime("%H:%M"),
                "start": start.isoformat(),
                "source": source,
                "bike": bike_key,
                "bike_type": bike_type,
                "bike_class": bike_class,
                "bike_source": activity.get("bike_source") or "unknown",
                "name": activity.get("name") or "",
                "distance_km": round(distance_km, 3),
                "matched_km": round(matched, 3),
                "match_ratio": round(ratio, 3) if ratio is not None else None,
                "moving_min": round(moving_s / 60.0, 2),
                "avg_speed_kmh": round(avg_speed, 2),
                "paved_km": round(summary["paved_km"], 3),
                "compacted_km": round(summary["compacted_km"], 3),
                "unpaved_km": round(summary["unpaved_km"], 3),
                "unknown_km": round(summary["unknown_km"], 3),
                "paved_frac": round(summary["paved_frac"], 4),
                "compacted_frac": round(summary["compacted_frac"], 4),
                "unpaved_frac": round(summary["unpaved_frac"], 4),
                "unknown_frac": round(summary["unknown_frac"], 4),
                "off_paved_frac": round(summary["off_paved_frac"], 4),
                "edges": len(edges),
                "shape_points": shape_points,
            }
        )
        seen_streets: set[str] = set()
        for edge in edges:
            length = float(edge.get("length_km") or 0.0)
            if length <= 0:
                continue
            name = _normalize_names(edge.get("names") or [])
            entry = street_totals[name]
            entry["total_km"] += length
            entry["surfaces"][edge.get("surface_group") or "unknown"] += length
            if name not in seen_streets:
                seen_streets.add(name)
                entry["rides"] += 1
                if bike_class == "gravel":
                    entry["rose_rides"] += 1
                elif bike_class == "city":
                    entry["city_rides"] += 1

    street_rows: list[dict] = []
    for name, entry in street_totals.items():
        total = float(entry["total_km"])
        surfaces = dict(entry["surfaces"])
        dominant = (
            max(surfaces, key=surfaces.get) if surfaces else "unknown"
        )
        street_rows.append(
            {
                "name": name,
                "total_km": round(total, 3),
                "rides": int(entry["rides"]),
                "rose_rides": int(entry["rose_rides"]),
                "city_rides": int(entry["city_rides"]),
                "paved_pct": round(100 * surfaces.get("paved", 0.0) / total, 2)
                if total
                else 0.0,
                "compacted_pct": round(
                    100 * surfaces.get("compacted", 0.0) / total, 2
                )
                if total
                else 0.0,
                "unpaved_pct": round(100 * surfaces.get("unpaved", 0.0) / total, 2)
                if total
                else 0.0,
                "unknown_pct": round(100 * surfaces.get("unknown", 0.0) / total, 2)
                if total
                else 0.0,
                "dominant_surface": dominant,
                "raw_surfaces": "|".join(
                    f"{key}:{value:.3f}" for key, value in sorted(surfaces.items())
                ),
            }
        )
    street_rows.sort(key=lambda row: (-row["total_km"], row["name"]))

    groups: dict[str, dict] = {}
    for key in ("gravel", "city", "unknown"):
        subset = [row for row in rows if row["bike_class"] == key]
        if not subset:
            continue
        groups[key] = {
            "rides": len(subset),
            "median_distance_km": round(
                _percentile([row["distance_km"] for row in subset], 0.5), 2
            ),
            "median_speed_kmh": round(
                _percentile([row["avg_speed_kmh"] for row in subset], 0.5), 2
            ),
            "median_off_paved_frac": round(
                _percentile([row["off_paved_frac"] for row in subset], 0.5), 3
            ),
            "median_unpaved_frac": round(
                _percentile([row["unpaved_frac"] for row in subset], 0.5), 3
            ),
            "median_paved_frac": round(
                _percentile([row["paved_frac"] for row in subset], 0.5), 3
            ),
            "rides_with_any_unpaved": sum(
                1 for row in subset if row["unpaved_km"] > 0.05
            ),
            "rides_with_any_compacted": sum(
                1 for row in subset if row["compacted_km"] > 0.05
            ),
        }
    by_bike: dict[str, dict] = {}
    for bike_key in sorted({row["bike"] for row in rows}):
        subset = [row for row in rows if row["bike"] == bike_key]
        by_bike[bike_key] = {
            "rides": len(subset),
            "bike_type": subset[0]["bike_type"],
            "median_distance_km": round(
                _percentile([row["distance_km"] for row in subset], 0.5), 2
            ),
            "median_avg_speed_kmh": round(
                _percentile([row["avg_speed_kmh"] for row in subset], 0.5), 2
            ),
            "median_off_paved_frac": round(
                _percentile([row["off_paved_frac"] for row in subset], 0.5), 3
            ),
            "median_unpaved_frac": round(
                _percentile([row["unpaved_frac"] for row in subset], 0.5), 3
            ),
            "rides_with_any_unpaved": sum(
                1 for row in subset if row["unpaved_km"] > 0.05
            ),
            "rides_with_any_compacted": sum(
                1 for row in subset if row["compacted_km"] > 0.05
            ),
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_ride_csv(out_dir / "surfaces.csv", rows)
    _write_street_csv(out_dir / "streets.csv", street_rows)
    _write_summary(
        out_dir / "summary.md",
        rows=rows,
        street_rows=street_rows,
        groups=groups,
        by_bike=by_bike,
        warnings=warnings,
        year=year,
        sources=sorted(source_filter) if source_filter else None,
        step_m=step_m,
        cache_hits=cache_hits,
    )
    return {
        "activities": len(rows),
        "edges": sum(row["edges"] for row in rows),
        "streets": len(street_rows),
        "summary": groups,
        "by_bike": by_bike,
        "rows": rows,
        "street_rows": street_rows,
        "warnings": warnings,
        "out_dir": str(out_dir),
        "cache_dir": str(cache_root),
        "cache_hits": cache_hits,
        "generated": [
            str(out_dir / "summary.md"),
            str(out_dir / "surfaces.csv"),
            str(out_dir / "streets.csv"),
        ],
    }


RIDE_COLUMNS = [
    "id",
    "date",
    "time",
    "start",
    "source",
    "bike",
    "bike_type",
    "bike_class",
    "bike_source",
    "name",
    "distance_km",
    "matched_km",
    "match_ratio",
    "moving_min",
    "avg_speed_kmh",
    "paved_km",
    "compacted_km",
    "unpaved_km",
    "unknown_km",
    "paved_frac",
    "compacted_frac",
    "unpaved_frac",
    "unknown_frac",
    "off_paved_frac",
    "edges",
    "shape_points",
]

STREET_COLUMNS = [
    "name",
    "total_km",
    "rides",
    "rose_rides",
    "city_rides",
    "paved_pct",
    "compacted_pct",
    "unpaved_pct",
    "unknown_pct",
    "dominant_surface",
    "raw_surfaces",
]


def _write_ride_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=RIDE_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_street_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=STREET_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_summary(
    path: Path,
    rows: list[dict],
    street_rows: list[dict],
    groups: dict[str, dict],
    by_bike: dict[str, dict],
    warnings: list[str],
    year: int | None,
    sources: list[str] | None,
    step_m: float,
    cache_hits: int,
) -> None:
    lines = [
        "# OSM surface enrichment",
        "",
        f"- Activities map-matched: {len(rows)}",
        f"- Edge records: {sum(row['edges'] for row in rows)}",
        f"- Named street/way keys: {len(street_rows)}",
        f"- Valhalla downsample step: {step_m:g} m",
        f"- Cache hits: {cache_hits}",
    ]
    if sources:
        lines.append(f"- Sources included: {', '.join(sources)}")
    lines.extend(
        [
            "",
            "Surfaces come from Valhalla `trace_attributes` (`costing=bicycle`, "
            "`shape_match=map_snap`). Grouped classes are `paved` "
            "(paved/paved_smooth/paved_rough), `compacted` and `unpaved` "
            "(gravel/dirt/path/ground/...); `off-paved` combines compacted and "
            "unpaved. Edge lengths are snapped route lengths, so they can differ "
            "slightly from recorded distance.",
            "",
            "## By bike class",
            "",
            "| class | rides | median km | median avg km/h | median off-paved frac | median unpaved frac | any unpaved | any compacted |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for key in ("gravel", "city", "unknown"):
        if key not in groups:
            continue
        group = groups[key]
        lines.append(
            f"| {key} | {group['rides']} | {group['median_distance_km']} | "
            f"{group['median_speed_kmh']} | {group['median_off_paved_frac']:.3f} | "
            f"{group['median_unpaved_frac']:.3f} | "
            f"{group['rides_with_any_unpaved']} | "
            f"{group['rides_with_any_compacted']} |"
        )
    lines.extend(
        [
            "",
            "## By bike key",
            "",
            "| bike | type | rides | median km | median avg km/h | median off-paved frac | median unpaved frac | any unpaved | any compacted |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for key, row in by_bike.items():
        lines.append(
            f"| {key} | {row['bike_type']} | {row['rides']} | "
            f"{row['median_distance_km']} | {row['median_avg_speed_kmh']} | "
            f"{row['median_off_paved_frac']:.3f} | "
            f"{row['median_unpaved_frac']:.3f} | "
            f"{row['rides_with_any_unpaved']} | "
            f"{row['rides_with_any_compacted']} |"
        )
    lines.extend(
        [
            "",
            "## Most-used named ways",
            "",
            "| way | total km | rides | rose rides | city rides | paved % | compacted % | unpaved % | dominant |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for street in street_rows[:30]:
        lines.append(
            f"| {street['name']} | {street['total_km']:.1f} | {street['rides']} | "
            f"{street['rose_rides']} | {street['city_rides']} | "
            f"{street['paved_pct']:.1f} | {street['compacted_pct']:.1f} | "
            f"{street['unpaved_pct']:.1f} | {street['dominant_surface']} |"
        )
    if warnings:
        lines.extend(["", "## Data-quality warnings", ""])
        lines.extend(f"- {warning}" for warning in warnings[:50])
        if len(warnings) > 50:
            lines.append(f"- ... and {len(warnings) - 50} more (see console)")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
