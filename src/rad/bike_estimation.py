from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from .bike_model import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    _bike_class,
    _city_bike_for_day,
    _rose_key,
    compute_bike_probabilities,
)
from .bikes import BikeConfig, load_bikes
from .geo import haversine_m, read_gpx
from .model import load_activities, local_end, local_start
from .util import parse_dt, to_local


def _activity_years(root: Path, year: int | None) -> list[int]:
    if year is not None:
        return [year]
    activities_root = root / "activities"
    if not activities_root.is_dir():
        return []
    return sorted(
        int(path.name)
        for path in activities_root.iterdir()
        if path.is_dir() and path.name.isdigit()
    )


def _default_bike(config: BikeConfig, day: date) -> str | None:
    if config.default_bike in config.bikes:
        return str(config.default_bike)
    try:
        key = _rose_key(config)
    except ValueError:
        return None
    return key


def _city_bike(config: BikeConfig, day: date, activity: dict) -> str | None:
    try:
        return _city_bike_for_day(
            config,
            day,
            str(activity.get("bike") or ""),
            str(activity.get("bike_source") or ""),
        )
    except ValueError:
        return None


def _estimate_for_activity(
    activity: dict,
    config: BikeConfig,
    model_row: dict | None,
    strong_city_threshold: float,
) -> dict:
    original_bike = str(activity.get("bike") or "unknown")
    original_source = str(activity.get("bike_source") or "unknown")
    source = str(activity.get("source") or "")
    day = local_start(activity).date()

    if original_bike in config.bikes:
        return {
            "bike": original_bike,
            "bike_source": original_source,
            "estimated": False,
            "estimate_method": "",
            "curated_bike": original_bike,
            "curated_bike_source": original_source,
            "p_rose": 1.0 if _bike_class(config, original_bike) == "rose" else 0.0,
            "p_city": 1.0 if _bike_class(config, original_bike) == "city" else 0.0,
        }

    p_rose = None
    p_city = None
    if model_row is not None:
        p_rose = float(model_row.get("p_rose") or 0.0)
        p_city = float(model_row.get("p_city") or 0.0)

    bike: str | None
    method: str
    if source == "strava":
        if p_city is not None and p_city >= strong_city_threshold:
            bike = _city_bike(config, day, activity)
            method = "strava_city_classifier"
        else:
            bike = _default_bike(config, day)
            method = "strava_default_gear"
    else:
        # Google Timeline / other inferred rides: use the classifier estimate.
        if p_rose is not None:
            if p_rose >= 0.5:
                bike = _default_bike(config, day)
                method = "timeline_classifier_default"
            else:
                bike = _city_bike(config, day, activity)
                method = "timeline_classifier_city"
        else:
            bike = _city_bike(config, day, activity) or _default_bike(config, day)
            method = "timeline_city_fallback"

    if bike not in config.bikes:
        return {
            "bike": original_bike,
            "bike_source": original_source,
            "estimated": False,
            "estimate_method": "",
            "curated_bike": original_bike,
            "curated_bike_source": original_source,
            "p_rose": p_rose,
            "p_city": p_city,
        }
    return {
        "bike": bike,
        "bike_source": f"estimate:{method}",
        "estimated": True,
        "estimate_method": method,
        "curated_bike": original_bike,
        "curated_bike_source": original_source,
        "p_rose": p_rose,
        "p_city": p_city,
    }



# Same-day validation via detected full Cospudener See laps.
# If a ride on a day contains a full lake lap, other rides that are chained to
# it (contiguous time and matching endpoints, or both at home) must use the
# same bike. Only estimated bikes are adjusted; curated YAML assignments win.
LAP_CHAIN_MAX_GAP_S = 6 * 3600
LAP_CHAIN_ENDPOINT_RADIUS_M = 500.0
LAP_CHAIN_HOME_RADIUS_M = 350.0
DEFAULT_HOME_LAT = 51.33065
DEFAULT_HOME_LON = 12.40855


def _home_location(root: Path) -> tuple[float, float, float]:
    """Read the home place from commute.yaml, falling back to known defaults."""
    path = root / "commute.yaml"
    if path.exists():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            home = ((raw.get("places") or {}).get("home") or {})
            lat = float(home.get("lat", DEFAULT_HOME_LAT))
            lon = float(home.get("lon", DEFAULT_HOME_LON))
            radius = max(LAP_CHAIN_HOME_RADIUS_M, float(home.get("radius_m", 150.0)))
            return lat, lon, radius
        except (OSError, TypeError, ValueError, yaml.YAMLError):
            pass
    return DEFAULT_HOME_LAT, DEFAULT_HOME_LON, LAP_CHAIN_HOME_RADIUS_M


def _activity_dates(start: datetime, end: datetime) -> list[date]:
    first = start.date()
    last = max(first, end.date())
    if (last - first).days > 31:
        last = first + timedelta(days=31)
    result = []
    current = first
    while current <= last:
        result.append(current)
        current += timedelta(days=1)
    return result


def _route_track(
    root: Path,
    year: int,
    activity: dict,
    cache: dict[Path, list | None],
) -> list | None:
    route_file = (activity.get("route") or {}).get("file")
    if not route_file:
        return None
    route_path = Path(route_file)
    if not route_path.is_absolute():
        route_path = root / "activities" / str(year) / route_path
    key = route_path.resolve()
    if key not in cache:
        cache[key] = read_gpx(key) if key.exists() else None
    return cache[key]


def _apply_lap_chain_validation(
    root: Path,
    result: dict[str, dict],
    activities_meta: list[tuple[int, dict]],
) -> None:
    """Propagate a day's lap bike across chained same-day rides.

    A chain requires either previous end / next start within 500 m (and a gap
    up to 6 hours), or both endpoints near home. Curated (non-estimated)
    assignments are never changed. A unique strong curated bike (manual/Strava
    gear) overrides estimated bikes; otherwise the bike of the detected lap
    activity is used. Conflicting curated/lap bikes are left untouched.
    """
    if not activities_meta:
        return
    try:
        from .speed import COSPUDENER_LAP_MIN_KM, extract_cospudener_laps
    except Exception:
        return

    home_lat, home_lon, home_radius = _home_location(root)
    records: dict[str, dict] = {}
    day_records: dict[date, list[str]] = {}
    for year, activity in activities_meta:
        aid = str(activity.get("id"))
        if not aid:
            continue
        start = local_start(activity)
        if activity.get("end"):
            end = local_end(activity)
        else:
            end = start
        if end < start:
            end = start
        records[aid] = {
            "year": year,
            "activity": activity,
            "start": start,
            "end": end,
            "distance": float((activity.get("metrics") or {}).get("distance_km") or 0.0),
        }
        for day in _activity_dates(start, end):
            day_records.setdefault(day, []).append(aid)

    track_cache: dict[Path, list | None] = {}
    lap_cache: dict[str, list[dict]] = {}

    def endpoints(aid: str):
        record = records[aid]
        points = _route_track(root, record["year"], record["activity"], track_cache)
        if not points:
            return None, None
        return points[0], points[-1]

    def laps_for(aid: str) -> list[dict]:
        if aid in lap_cache:
            return lap_cache[aid]
        record = records[aid]
        laps: list[dict] = []
        if record["distance"] >= COSPUDENER_LAP_MIN_KM:
            points = _route_track(root, record["year"], record["activity"], track_cache)
            if points:
                try:
                    laps = extract_cospudener_laps(points)
                except (ValueError, RuntimeError):
                    laps = []
        lap_cache[aid] = laps
        return laps

    def lap_dates(aid: str) -> list[date]:
        dates = []
        for lap in laps_for(aid):
            start = lap.get("start")
            if not start:
                continue
            try:
                dates.append(to_local(parse_dt(start)).date())
            except (TypeError, ValueError):
                continue
        return dates

    def near_home(point) -> bool:
        if point is None:
            return False
        return (
            haversine_m(point.lat, point.lon, home_lat, home_lon)
            <= home_radius
        )

    for day in sorted(day_records):
        aids = day_records[day]
        if len(aids) < 2:
            continue
        if not any(result[aid].get("estimated") for aid in aids):
            continue
        evidence = {aid for aid in aids if day in lap_dates(aid)}
        if not evidence:
            continue
        endpoints_cache = {aid: endpoints(aid) for aid in aids}
        adjacency: dict[str, set[str]] = {aid: set() for aid in aids}
        for first in aids:
            first_end = endpoints_cache[first][1]
            if first_end is None:
                continue
            for second in aids:
                if first == second:
                    continue
                second_start = endpoints_cache[second][0]
                if second_start is None:
                    continue
                gap = (records[second]["start"] - records[first]["end"]).total_seconds()
                if gap < 0 or gap > LAP_CHAIN_MAX_GAP_S:
                    continue
                distance = haversine_m(
                    first_end.lat, first_end.lon, second_start.lat, second_start.lon
                )
                linked = distance <= LAP_CHAIN_ENDPOINT_RADIUS_M or (
                    near_home(first_end) and near_home(second_start)
                )
                if linked:
                    adjacency[first].add(second)
                    adjacency[second].add(first)
        seen: set[str] = set()
        for seed in sorted(aids):
            if seed in seen:
                continue
            stack = [seed]
            component: list[str] = []
            seen.add(seed)
            while stack:
                current = stack.pop()
                component.append(current)
                for neighbour in adjacency[current]:
                    if neighbour not in seen:
                        seen.add(neighbour)
                        stack.append(neighbour)
            lap_component = [aid for aid in component if aid in evidence]
            if not lap_component:
                continue
            lap_bikes = {result[aid]["bike"] for aid in lap_component}
            strong = set()
            for aid in component:
                assignment = result[aid]
                source = str(assignment.get("bike_source") or "")
                if not assignment.get("estimated") and not source.startswith("rule:"):
                    strong.add(assignment["bike"])
            if len(strong) > 1:
                continue
            if len(strong) == 1:
                target = next(iter(strong))
            elif len(lap_bikes) == 1:
                target = next(iter(lap_bikes))
            else:
                continue
            evidence_aid = next(
                (
                    aid
                    for aid in lap_component
                    if result[aid]["bike"] == target
                ),
                lap_component[0],
            )
            for aid in component:
                assignment = result[aid]
                if not assignment.get("estimated"):
                    continue
                previous = assignment.get("bike")
                if previous == target:
                    continue
                assignment["bike"] = target
                assignment["bike_source"] = "estimate:lap_chain_validation"
                assignment["estimate_method"] = "lap_chain_validation"
                assignment["lap_chain_activity_id"] = evidence_aid
                assignment["lap_chain_date"] = day.isoformat()
                if previous and "lap_chain_previous_bike" not in assignment:
                    assignment["lap_chain_previous_bike"] = previous


def effective_bike_map(
    root: str | Path,
    year: int | None = None,
    *,
    strong_city_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> dict[str, dict]:
    """Resolve every activity to a bike for statistics, including unknowns.

    Curated assignments (`manual`, `rule:*`, `strava_gear`) remain unchanged.
    Unknown Strava rides use Strava's reported default gear unless the
    Rose-vs-city classifier is strongly confident about a city bike. Unknown
    Google Timeline rides use the classifier's estimate. The curated YAML
    files are not modified.
    """
    root = Path(root)
    config = load_bikes(root)
    if config.issues:
        raise ValueError("bikes.yaml is invalid:\n" + "\n".join(config.issues))
    result: dict[str, dict] = {}
    activities_meta: list[tuple[int, dict]] = []
    for activity_year in _activity_years(root, year):
        activities = load_activities(root, activity_year)
        if not activities:
            continue
        rows_by_id: dict[str, dict] = {}
        try:
            scored = compute_bike_probabilities(
                root, activity_year, threshold=strong_city_threshold
            )
            rows_by_id = {
                str(row.get("id")): row for row in scored.get("rows", [])
            }
        except (ValueError, RuntimeError):
            # Too few trusted labels or no route features: deterministic
            # fallbacks still count the ride instead of dropping it.
            rows_by_id = {}
        for activity in activities:
            activity_id = str(activity.get("id"))
            result[activity_id] = _estimate_for_activity(
                activity,
                config,
                rows_by_id.get(activity_id),
                strong_city_threshold,
            )
            activities_meta.append((activity_year, activity))
    _apply_lap_chain_validation(root, result, activities_meta)
    return result
