"""Early-morning commute chains, nature-detour proxies and plots.

A commute chain starts at home between 06:00 and 09:00 local time and either
ends at IMISE (with or without a school stop) or returns home after visiting
school. Consecutive rides are joined when they touch/overlap near the previous
ride's endpoint within the configured stop gap. Distances are compared with
shortest Valhalla bicycle baselines through the mandatory stops only, so any
extra kilometres are optional detours (forest, park, Cossi, errands, ...).
"""

from __future__ import annotations

import csv
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Iterable, Sequence

import yaml

from .geo import TrackPoint, haversine_m, read_gpx, split_track_segments, track_distance_m
from .heatmap_video import MapViewport, build_basemap
from .model import iter_activity_paths, load_activity, local_end, local_start
from .routing import _post_json, decode_polyline
from .util import parse_hhmm

DEFAULT_CONFIG_PATH = "commute.yaml"
DEFAULT_OUT_DIR = Path("reports") / "commute"
DEFAULT_VALHALLA_URL = "http://127.0.0.1:8002"
DEFAULT_TILE_DIR = Path("work") / "tiles" / "esri-satellite"
DEFAULT_BASELINE_CACHE = Path("work") / "commute" / "baselines.json"
WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

CATEGORY_LABELS = {
    "imise_direct": "Home → IMISE (direct)",
    "imise_via_school": "Home → school → IMISE",
    "school_loop": "Home → school → home",
}
CATEGORY_COLORS = {
    "imise_direct": "#1f77b4",
    "imise_via_school": "#e07a1f",
    "school_loop": "#2a9d4b",
}
CATEGORY_MARKERS = {
    "imise_direct": "o",
    "imise_via_school": "o",
    "school_loop": "^",
}
CATEGORY_ORDER = ["imise_direct", "imise_via_school", "school_loop"]
BASELINE_STOPS = {
    "imise_direct": ("home", "imise"),
    "imise_via_school": ("home", "school", "imise"),
    "school_loop": ("home", "school", "home"),
}
BASELINE_VIA = {
    "imise_direct": "home > imise",
    "imise_via_school": "home > school > imise",
    "school_loop": "home > school > home",
}

DEFAULT_CONFIG = {
    "places": {
        "home": {
            "label": "Home",
            "lat": 51.33065,
            "lon": 12.40855,
            "radius_m": 150,
        },
        "imise": {
            "label": "IMISE (Härtelstraße 16-18)",
            "lat": 51.3332,
            "lon": 12.3744,
            "radius_m": 180,
        },
        "school": {
            "label": "Werner-Vogel-Schulzentrum",
            "lat": 51.2997,
            "lon": 12.3992,
            "radius_m": 150,
        },
    },
    "window": {
        "start": "06:00",
        "end": "09:00",
        "finish_by": "13:00",
        "max_stop_gap_min": 120,
        "stop_radius_m": 150,
        "school_dwell_s": 60,
    },
}


@dataclass(frozen=True)
class Place:
    key: str
    label: str
    lat: float
    lon: float
    radius_m: float


@dataclass(frozen=True)
class CommuteConfig:
    places: dict[str, Place]
    start_time: time
    end_time: time
    finish_by: time
    max_stop_gap_s: float = 7200.0
    stop_overlap_s: float = -60.0
    stop_radius_m: float = 150.0
    school_dwell_s: float = 60.0


def load_commute_config(root: str | Path, path: str | Path | None = None) -> CommuteConfig:
    """Load ``commute.yaml``, falling back to built-in defaults for missing keys."""
    root = Path(root)
    config_path = Path(path) if path is not None else root / DEFAULT_CONFIG_PATH
    raw: dict = {}
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{config_path} must contain a YAML mapping")
        raw = loaded

    raw_places = DEFAULT_CONFIG["places"]
    merged_places: dict[str, dict] = {key: dict(value) for key, value in raw_places.items()}
    for key, value in (raw.get("places") or {}).items():
        merged_places.setdefault(key, {}).update(value or {})
    places = {
        key: Place(
            key=key,
            label=str(value.get("label") or key),
            lat=float(value["lat"]),
            lon=float(value["lon"]),
            radius_m=float(value.get("radius_m", 150.0)),
        )
        for key, value in merged_places.items()
    }
    for required in ("home", "imise", "school"):
        if required not in places:
            raise ValueError(f"commute configuration is missing place {required!r}")

    window = dict(DEFAULT_CONFIG["window"])
    window.update(raw.get("window") or {})
    start_time = parse_hhmm(str(window["start"]))
    end_time = parse_hhmm(str(window["end"]))
    finish_by = parse_hhmm(str(window["finish_by"]))
    if not (start_time < end_time):
        raise ValueError("commute window start must be before end")
    return CommuteConfig(
        places=places,
        start_time=start_time,
        end_time=end_time,
        finish_by=finish_by,
        max_stop_gap_s=float(window["max_stop_gap_min"]) * 60.0,
        stop_radius_m=float(window["stop_radius_m"]),
        school_dwell_s=float(window["school_dwell_s"]),
    )


@dataclass
class RideRecord:
    path: Path
    id: str
    name: str
    source: str
    start: datetime
    end: datetime
    km: float
    moving_s: float
    quality: str
    points: list[TrackPoint]
    school_visited: bool
    school_min_distance_m: float


@dataclass
class CommuteEpisode:
    date: date
    weekday: str
    start: datetime
    end: datetime
    rides: list[RideRecord]
    category: str
    school_visited: bool
    actual_km: float
    baseline_km: float
    extra_km: float
    extra_pct: float | None
    extra_min: float | None
    moving_min: float
    duration_min: float
    avg_speed_kmh: float | None
    baseline_via: str
    recorded: bool

    @property
    def start_time(self) -> str:
        return self.start.strftime("%H:%M")

    @property
    def end_time(self) -> str:
        return self.end.strftime("%H:%M")

    @property
    def n_rides(self) -> int:
        return len(self.rides)

    @property
    def ride_ids(self) -> str:
        return ";".join(ride.id for ride in self.rides)

    @property
    def names(self) -> str:
        return " | ".join(ride.name for ride in self.rides if ride.name)

    @property
    def sources(self) -> str:
        return "+".join(sorted({ride.source for ride in self.rides}))

    @property
    def route_qualities(self) -> str:
        return "+".join(sorted({ride.quality for ride in self.rides if ride.quality}))


# ---------------------------------------------------------------------------
# Loading and chain construction


def _place_point(place: Place) -> tuple[float, float]:
    return (place.lat, place.lon)


def _point_latlon(point: TrackPoint | tuple[float, float]) -> tuple[float, float]:
    if isinstance(point, TrackPoint):
        return (point.lat, point.lon)
    return (point[0], point[1])


def _near(point: TrackPoint | tuple[float, float], place: Place, radius_m: float | None = None) -> bool:
    lat, lon = _point_latlon(point)
    return haversine_m(lat, lon, place.lat, place.lon) <= (
        place.radius_m if radius_m is None else radius_m
    )


def _distance_between(
    a: TrackPoint | tuple[float, float], b: TrackPoint | tuple[float, float]
) -> float:
    alat, alon = _point_latlon(a)
    blat, blon = _point_latlon(b)
    return haversine_m(alat, alon, blat, blon)


def _school_stop_evidence(
    points: list[TrackPoint], place: Place, dwell_s: float
) -> tuple[bool, float]:
    """Return (visited, minimum distance to school) with a real-stop guard.

    A home→school→home commute needs an actual school stop, not just a route
    passing 150 m away. Accept if the track starts/ends in the school geofence,
    or spends at least ``dwell_s`` inside it. For timestamp-less tracks only a
    close approach (<=60 m) counts.
    """
    if not points:
        return False, float("inf")
    distances = [
        haversine_m(point.lat, point.lon, place.lat, place.lon) for point in points
    ]
    min_distance = min(distances)
    inside = [point for point, d in zip(points, distances) if d <= place.radius_m]
    if not inside:
        return False, min_distance
    if _near(points[0], place) or _near(points[-1], place):
        return True, min_distance
    times = [point.time for point in inside if point.time is not None]
    if len(times) >= 2:
        span = (max(times) - min(times)).total_seconds()
        if span >= dwell_s:
            return True, min_distance
    if not any(point.time is not None for point in points) and min_distance <= 60.0:
        return True, min_distance
    return False, min_distance


def _minutes(t: time) -> float:
    return t.hour * 60.0 + t.minute + t.second / 60.0 + t.microsecond / 60_000_000.0


def load_morning_rides(
    root: str | Path, config: CommuteConfig
) -> list[RideRecord]:
    """Load candidate rides that could belong to a morning commute chain."""
    root = Path(root)
    school = config.places["school"]
    start_floor = _minutes(config.start_time) - 60.0
    finish_ceiling = _minutes(config.finish_by)
    rides: list[RideRecord] = []
    for path in iter_activity_paths(root):
        activity = load_activity(path)
        start = local_start(activity)
        end = local_end(activity)
        start_min = _minutes(start.time())
        if start_min < start_floor or start_min > finish_ceiling:
            continue
        route = activity.get("route") or {}
        route_file = route.get("file")
        if not route_file:
            continue
        track_path = path.parent / route_file
        if not track_path.exists():
            track_path = root / route_file
        if not track_path.exists():
            continue
        points = read_gpx(track_path)
        if len(points) < 2:
            continue
        metrics = activity.get("metrics") or {}
        km_value = metrics.get("distance_km")
        km = float(km_value) if km_value is not None else track_distance_m(points) / 1000.0
        moving_s_value = metrics.get("moving_time_s")
        if moving_s_value is None:
            moving_s = max(0.0, (end - start).total_seconds())
        else:
            moving_s = float(moving_s_value)
        visited, min_distance = _school_stop_evidence(
            points, school, config.school_dwell_s
        )
        rides.append(
            RideRecord(
                path=path,
                id=str(activity.get("id") or path.stem),
                name=str(activity.get("name") or ""),
                source=str(activity.get("source") or "unknown"),
                start=start,
                end=end,
                km=km,
                moving_s=moving_s,
                quality=str(route.get("quality") or ""),
                points=points,
                school_visited=visited,
                school_min_distance_m=min_distance,
            )
        )
    return rides


def _classify_chain(
    chain: list[RideRecord], config: CommuteConfig
) -> str | None:
    if not chain:
        return None
    first = chain[0]
    last = chain[-1]
    if last.end.date() != first.start.date():
        return None
    if _minutes(last.end.time()) > _minutes(config.finish_by):
        return None
    home = config.places["home"]
    imise = config.places["imise"]
    visits_school = any(ride.school_visited for ride in chain)
    if _near(last.points[-1], imise):
        return "imise_via_school" if visits_school else "imise_direct"
    if _near(last.points[-1], home) and visits_school:
        return "school_loop"
    return None


def build_commute_chains(
    rides: list[RideRecord], config: CommuteConfig
) -> list[tuple[str, list[RideRecord]]]:
    """Group per-day rides into early-morning commute chains."""
    by_day: dict[date, list[RideRecord]] = defaultdict(list)
    for ride in rides:
        by_day[ride.start.date()].append(ride)

    home = config.places["home"]
    imise = config.places["imise"]
    start_min = _minutes(config.start_time)
    end_min = _minutes(config.end_time)
    accepted: list[tuple[str, list[RideRecord]]] = []

    for day in sorted(by_day):
        day_rides = sorted(by_day[day], key=lambda ride: (ride.start, ride.id))
        used: set[int] = set()
        for index, first in enumerate(day_rides):
            if index in used:
                continue
            if not _near(first.points[0], home):
                continue
            first_min = _minutes(first.start.time())
            if not (start_min <= first_min < end_min):
                continue

            chain = [first]
            used.add(index)
            next_index = index + 1
            while True:
                previous = chain[-1]
                end_point = previous.points[-1]
                if _near(end_point, home) or _near(end_point, imise):
                    break
                if next_index >= len(day_rides):
                    break
                candidate = day_rides[next_index]
                gap_s = (candidate.start - previous.end).total_seconds()
                if gap_s < config.stop_overlap_s or gap_s > config.max_stop_gap_s:
                    break
                if _distance_between(end_point, candidate.points[0]) > config.stop_radius_m:
                    break
                chain.append(candidate)
                used.add(next_index)
                next_index += 1

            category = _classify_chain(chain, config)
            if category is not None:
                accepted.append((category, chain))
    return accepted


# ---------------------------------------------------------------------------
# Baseline routing


class BaselineRouter:
    """Fetch and cache shortest Valhalla bicycle routes between places."""

    def __init__(
        self,
        url: str = DEFAULT_VALHALLA_URL,
        cache_path: str | Path = DEFAULT_BASELINE_CACHE,
        *,
        refresh: bool = False,
        timeout_s: float = 90.0,
        costing: str = "bicycle",
    ) -> None:
        self.url = url.rstrip("/")
        self.cache_path = Path(cache_path)
        self.refresh = refresh
        self.timeout_s = timeout_s
        self.costing = costing
        self._cache: dict[str, dict] = {}
        if self.cache_path.exists() and not refresh:
            try:
                loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._cache = loaded
            except (OSError, ValueError):
                self._cache = {}

    @staticmethod
    def cache_key(start: Place, end: Place) -> str:
        return (
            f"{start.lat:.6f},{start.lon:.6f}"
            f"->{end.lat:.6f},{end.lon:.6f}"
        )

    def _save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._cache, indent=2, sort_keys=True), encoding="utf-8"
        )

    def route(self, start: Place, end: Place) -> dict:
        key = self.cache_key(start, end)
        if not self.refresh and key in self._cache:
            return self._cache[key]
        payload = {
            "locations": [
                {"lat": start.lat, "lon": start.lon},
                {"lat": end.lat, "lon": end.lon},
            ],
            "costing": self.costing,
            "units": "kilometers",
            "directions_options": {"units": "kilometers"},
        }
        data = _post_json(self.url, "/route", payload, self.timeout_s)
        try:
            leg = data["trip"]["legs"][0]
            km = float(leg["summary"]["length"])
            time_s = float(leg["summary"]["time"])
            encoded = leg["shape"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Valhalla route response for {start.key}->{end.key} was incomplete"
            ) from exc
        points = [[float(lat), float(lon)] for lat, lon in decode_polyline(encoded, 6)]
        if not points:
            raise RuntimeError(
                f"Valhalla route for {start.key}->{end.key} returned an empty shape"
            )
        result = {
            "km": km,
            "time_s": time_s,
            "points": points,
            "start": start.key,
            "end": end.key,
        }
        self._cache[key] = result
        self._save()
        return result


def _baseline_geometry(
    router, config: CommuteConfig
) -> dict[str, list[tuple[float, float]]]:
    segments: dict[str, list[tuple[float, float]]] = {}
    for category in CATEGORY_ORDER:
        stops = BASELINE_STOPS[category]
        for start_key, end_key in zip(stops, stops[1:]):
            key = f"{start_key}>{end_key}"
            if key in segments:
                continue
            route = router.route(
                config.places[start_key], config.places[end_key]
            )
            segments[key] = [
                (float(lat), float(lon)) for lat, lon in route["points"]
            ]
    return segments


def _episode_from_chain(
    category: str,
    chain: list[RideRecord],
    router,
    config: CommuteConfig,
    segments: dict[str, list[tuple[float, float]]],
    segment_routes: dict[str, dict],
) -> CommuteEpisode:
    actual_km = sum(ride.km for ride in chain)
    baseline_km = 0.0
    for start_key, end_key in zip(
        BASELINE_STOPS[category], BASELINE_STOPS[category][1:]
    ):
        key = f"{start_key}>{end_key}"
        if key not in segment_routes:
            route = router.route(
                config.places[start_key], config.places[end_key]
            )
            segment_routes[key] = route
            segments[key] = [
                (float(lat), float(lon)) for lat, lon in route["points"]
            ]
        baseline_km += float(segment_routes[key]["km"])
    extra_km = actual_km - baseline_km
    extra_pct = (extra_km / baseline_km * 100.0) if baseline_km > 0 else None
    moving_s = sum(ride.moving_s for ride in chain)
    duration_s = max(0.0, (chain[-1].end - chain[0].start).total_seconds())
    avg_speed = actual_km / (moving_s / 3600.0) if moving_s > 0 else None
    extra_min = (
        extra_km / avg_speed * 60.0
        if avg_speed is not None and avg_speed > 0
        else None
    )
    first = chain[0]
    last = chain[-1]
    return CommuteEpisode(
        date=first.start.date(),
        weekday=WEEKDAY_LABELS[first.start.weekday()],
        start=first.start,
        end=last.end,
        rides=list(chain),
        category=category,
        school_visited=any(ride.school_visited for ride in chain),
        actual_km=actual_km,
        baseline_km=baseline_km,
        extra_km=extra_km,
        extra_pct=extra_pct,
        extra_min=extra_min,
        moving_min=moving_s / 60.0,
        duration_min=duration_s / 60.0,
        avg_speed_kmh=avg_speed,
        baseline_via=BASELINE_VIA[category],
        recorded=any(ride.source == "strava" for ride in chain),
    )


def analyze_commutes(
    root: str | Path,
    config: CommuteConfig | None = None,
    router=None,
    *,
    valhalla_url: str = DEFAULT_VALHALLA_URL,
    refresh_baseline: bool = False,
) -> dict:
    root = Path(root)
    config = config or load_commute_config(root)
    if router is None:
        router = BaselineRouter(
            url=valhalla_url,
            cache_path=root / DEFAULT_BASELINE_CACHE,
            refresh=refresh_baseline,
        )
    rides = load_morning_rides(root, config)
    chains = build_commute_chains(rides, config)
    # Baseline geometry is needed for maps even if a category is absent.
    segments = _baseline_geometry(router, config)
    segment_routes: dict[str, dict] = {}
    for key in segments:
        start_key, end_key = key.split(">", 1)
        segment_routes[key] = router.route(
            config.places[start_key], config.places[end_key]
        )
    episodes = [
        _episode_from_chain(category, chain, router, config, segments, segment_routes)
        for category, chain in chains
    ]
    episodes.sort(key=lambda episode: (episode.start, episode.rides[0].id))
    return {
        "episodes": episodes,
        "config": config,
        "baseline_segments": segments,
        "rides_loaded": len(rides),
    }


# ---------------------------------------------------------------------------
# Aggregation, trends and summary


def median_or_none(values: Iterable[float]) -> float | None:
    items = [float(value) for value in values if value is not None]
    return statistics.median(items) if items else None


def _format_number(value: float | None, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "–"
    return f"{value:.{digits}f}{suffix}"


def _format_signed(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "–"
    return f"{value:+.{digits}f}"


def _theil_sen_slope(xs: list[float], ys: list[float]) -> float | None:
    slopes = [
        (ys[j] - ys[i]) / (xs[j] - xs[i])
        for i in range(len(xs))
        for j in range(i + 1, len(xs))
        if xs[j] != xs[i]
    ]
    if not slopes:
        return None
    return statistics.median(slopes)


def _theil_sen_intercept(xs: list[float], ys: list[float], slope: float) -> float:
    return statistics.median(
        y - slope * x for x, y in zip(xs, ys)
    )


def theil_sen_trend(
    points: Sequence[tuple[date, float]],
    *,
    bootstrap: int = 400,
    seed: int = 17,
    min_n: int = 4,
) -> dict | None:
    """Robust Theil–Sen slope with deterministic bootstrap 95% CI.

    Slopes are returned per day and per 180 days. ``x0`` is the first date.
    """
    cleaned = sorted(
        [(day, float(value)) for day, value in points if value is not None],
        key=lambda item: item[0],
    )
    if len(cleaned) < min_n:
        return None
    x0 = cleaned[0][0]
    xs = [float((day - x0).days) for day, _ in cleaned]
    ys = [value for _, value in cleaned]
    slope = _theil_sen_slope(xs, ys)
    if slope is None:
        return None
    intercept = _theil_sen_intercept(xs, ys, slope)
    rng = random.Random(seed)
    boot_slopes: list[float] = []
    n = len(cleaned)
    for _ in range(max(1, bootstrap)):
        indices = [rng.randrange(n) for _ in range(n)]
        bx = [xs[i] for i in indices]
        by = [ys[i] for i in indices]
        b_slope = _theil_sen_slope(bx, by)
        if b_slope is not None:
            boot_slopes.append(b_slope)
    if boot_slopes:
        boot_slopes.sort()
        lo = boot_slopes[int(0.025 * (len(boot_slopes) - 1))]
        hi = boot_slopes[int(0.975 * (len(boot_slopes) - 1))]
    else:
        lo = hi = slope
    return {
        "n": n,
        "slope_per_day": slope,
        "slope_per_180d": slope * 180.0,
        "ci_low_per_180d": lo * 180.0,
        "ci_high_per_180d": hi * 180.0,
        "intercept": intercept,
        "x0": x0,
        "start": cleaned[0][0],
        "end": cleaned[-1][0],
    }


def _rolling_median(
    episodes: list[CommuteEpisode],
    value_fn: Callable[[CommuteEpisode], float | None],
    *,
    window_days: int = 30,
    min_points: int = 3,
) -> list[tuple[date, float]]:
    points = [
        (episode.date, value)
        for episode in episodes
        for value in [value_fn(episode)]
        if value is not None
    ]
    if not points:
        return []
    points.sort(key=lambda item: item[0])
    half = timedelta(days=window_days / 2.0)
    result: list[tuple[date, float]] = []
    for day in sorted({day for day, _ in points}):
        values = [
            value
            for other_day, value in points
            if abs(other_day - day) <= half
        ]
        if len(values) >= min_points:
            result.append((day, statistics.median(values)))
    return result


def _group_summary(
    episodes: list[CommuteEpisode], group: str
) -> dict | None:
    if not episodes:
        return None
    actual_trend = theil_sen_trend(
        [(episode.date, episode.actual_km) for episode in episodes]
    )
    extra_trend = theil_sen_trend(
        [(episode.date, episode.extra_km) for episode in episodes]
    )
    return {
        "group": group,
        "n": len(episodes),
        "median_actual_km": median_or_none(e.actual_km for e in episodes),
        "median_baseline_km": median_or_none(e.baseline_km for e in episodes),
        "median_extra_km": median_or_none(e.extra_km for e in episodes),
        "median_extra_pct": median_or_none(e.extra_pct for e in episodes),
        "actual_trend": actual_trend,
        "extra_trend": extra_trend,
    }


def summarize_episodes(episodes: list[CommuteEpisode]) -> dict:
    groups = {}
    overall = _group_summary(episodes, "All chains")
    if overall:
        groups["all"] = overall
    for category in CATEGORY_ORDER:
        group_episodes = [e for e in episodes if e.category == category]
        summary = _group_summary(group_episodes, CATEGORY_LABELS[category])
        if summary:
            groups[category] = summary
    by_month: dict[tuple[int, int], list[CommuteEpisode]] = defaultdict(list)
    for episode in episodes:
        by_month[(episode.date.year, episode.date.month)].append(episode)
    matching_months = []
    years = sorted({year for year, _ in by_month})
    if 2025 in years and 2026 in years:
        for month in range(1, 13):
            first = by_month.get((2025, month), [])
            second = by_month.get((2026, month), [])
            if first and second:
                matching_months.append(
                    {
                        "month": month,
                        "n_2025": len(first),
                        "n_2026": len(second),
                        "median_actual_2025": median_or_none(
                            e.actual_km for e in first
                        ),
                        "median_actual_2026": median_or_none(
                            e.actual_km for e in second
                        ),
                        "median_extra_2025": median_or_none(
                            e.extra_km for e in first
                        ),
                        "median_extra_2026": median_or_none(
                            e.extra_km for e in second
                        ),
                    }
                )
    return {
        "n": len(episodes),
        "groups": groups,
        "matching_months": matching_months,
        "categories": dict(Counter(e.category for e in episodes)),
        "sources": dict(Counter(e.sources for e in episodes)),
        "recorded": sum(1 for e in episodes if e.recorded),
        "start": min((e.date for e in episodes), default=None),
        "end": max((e.date for e in episodes), default=None),
        "top_detours": sorted(
            episodes, key=lambda e: e.extra_km, reverse=True
        )[:5],
    }


def episode_to_row(episode: CommuteEpisode) -> dict:
    return {
        "date": episode.date.isoformat(),
        "weekday": episode.weekday,
        "start_time": episode.start_time,
        "end_time": episode.end_time,
        "duration_min": round(episode.duration_min, 1),
        "moving_min": round(episode.moving_min, 1),
        "n_rides": episode.n_rides,
        "category": episode.category,
        "school_visited": str(episode.school_visited).lower(),
        "ride_ids": episode.ride_ids,
        "names": episode.names,
        "sources": episode.sources,
        "route_qualities": episode.route_qualities,
        "recorded": str(episode.recorded).lower(),
        "actual_km": round(episode.actual_km, 3),
        "baseline_km": round(episode.baseline_km, 3),
        "extra_km": round(episode.extra_km, 3),
        "extra_pct": round(episode.extra_pct, 1) if episode.extra_pct is not None else "",
        "extra_min": round(episode.extra_min, 1) if episode.extra_min is not None else "",
        "avg_speed_kmh": round(episode.avg_speed_kmh, 2) if episode.avg_speed_kmh is not None else "",
        "baseline_via": episode.baseline_via,
    }


CSV_FIELDS = [
    "date",
    "weekday",
    "start_time",
    "end_time",
    "duration_min",
    "moving_min",
    "n_rides",
    "category",
    "school_visited",
    "ride_ids",
    "names",
    "sources",
    "route_qualities",
    "recorded",
    "actual_km",
    "baseline_km",
    "extra_km",
    "extra_pct",
    "extra_min",
    "avg_speed_kmh",
    "baseline_via",
]


def write_episodes_csv(path: str | Path, episodes: list[CommuteEpisode]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for episode in episodes:
            writer.writerow(episode_to_row(episode))
    return path


def _trend_cell(trend: dict | None) -> str:
    if not trend:
        return "–"
    return (
        f"{_format_signed(trend['slope_per_180d'])} "
        f"[{_format_signed(trend['ci_low_per_180d'])}, "
        f"{_format_signed(trend['ci_high_per_180d'])}]"
    )


def render_summary_markdown(
    episodes: list[CommuteEpisode], summary: dict
) -> str:
    lines = [
        "# Early-morning commute length and nature detours",
        "",
        "Selection: chains start at home between 06:00 and 09:00 local time, "
        "join rides whose endpoints touch/overlap (within 150 m and 120 min), "
        "end at IMISE or back home after a stop at school, and finish by 13:00 "
        "the same day. Return trips from IMISE, afternoon errands and generic "
        "home→home leisure loops are excluded.",
        "",
        f"Episodes: **{summary['n']}**"
        + (
            f" ({summary['start'].isoformat()} to {summary['end'].isoformat()})"
            if summary["start"] and summary["end"]
            else ""
        )
        + f"; recorded Strava chains: **{summary['recorded']}**; "
        "Timeline/map-matched chains supply the rest.",
        "",
        "Baseline = shortest Valhalla bicycle route through the mandatory stops "
        "(home→IMISE, home→school→IMISE, or home→school→home). Extra distance "
        "is actual ride distance minus that baseline. It is a detour proxy, not "
        "a land-cover classification: it includes forest/park loops, errands, "
        "wrong turns and GPS/map-matching noise. “Cossi” is not geocoded as a "
        "place.",
        "",
        "## By commute type",
        "",
        "| Group | n | Median actual km | Median baseline km | Median extra km | Median extra % |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key in ["all", *CATEGORY_ORDER]:
        group = summary["groups"].get(key)
        if not group:
            continue
        lines.append(
            f"| {group['group']} | {group['n']} | "
            f"{_format_number(group['median_actual_km'])} | "
            f"{_format_number(group['median_baseline_km'])} | "
            f"{_format_number(group['median_extra_km'])} | "
            f"{_format_number(group['median_extra_pct'], 1, '%')} |"
        )
    lines += [
        "",
        "## Trend over time",
        "",
        "Theil–Sen robust slope in km per 6 months (180 days), with a "
        "deterministic bootstrap 95% confidence interval in brackets. "
        "Trends are descriptive; the archive mixes 2025 Timeline map-matching "
        "with recorded Strava tracks that only start in mid-2026, and the mix "
        "of commute types changes over time.",
        "",
        "| Group | n | Actual km trend [95% CI] | Extra km trend [95% CI] |",
        "|---|---:|---:|---:|",
    ]
    for key in ["all", *CATEGORY_ORDER]:
        group = summary["groups"].get(key)
        if not group:
            continue
        lines.append(
            f"| {group['group']} | {group['n']} | "
            f"{_trend_cell(group['actual_trend'])} | "
            f"{_trend_cell(group['extra_trend'])} |"
        )
    lines += [
        "",
        "## Same-month check (2025 vs 2026)",
        "",
        "Medians in months present in both years; this partially controls for "
        "seasonality but not for the recording-source change in mid-2026.",
        "",
        "| Month | n 2025 | n 2026 | Actual 2025 km | Actual 2026 km | Extra 2025 km | Extra 2026 km |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    if summary["matching_months"]:
        for item in summary["matching_months"]:
            lines.append(
                f"| {item['month']:02d} | {item['n_2025']} | {item['n_2026']} | "
                f"{_format_number(item['median_actual_2025'])} | "
                f"{_format_number(item['median_actual_2026'])} | "
                f"{_format_number(item['median_extra_2025'])} | "
                f"{_format_number(item['median_extra_2026'])} |"
            )
    else:
        lines.append("| – | – | – | – | – | – | – |")
    lines += [
        "",
        "## Largest extra distances",
        "",
        "| Date | Category | Actual km | Baseline km | Extra km | Rides |",
        "|---|---|---:|---:|---:|---|",
    ]
    for episode in summary["top_detours"]:
        lines.append(
            f"| {episode.date.isoformat()} | {CATEGORY_LABELS[episode.category]} | "
            f"{episode.actual_km:.1f} | {episode.baseline_km:.1f} | "
            f"{episode.extra_km:.1f} | {episode.names or episode.ride_ids} |"
        )
    lines += [
        "",
        "## Map and plots",
        "",
        "### Commute length and detour distance over time",
        "",
        "![Early-morning commute length and extra distance over time]"
        "(commute_length_over_time.png)",
        "",
        "Top: actual commute length. Bottom: extra distance above the shortest "
        "Valhalla bicycle baseline through the mandatory stops. Colors show "
        "commute type, marker shape separates home→school→home loops, filled "
        "markers are recorded Strava chains and hollow markers are Timeline "
        "chains; lines show the centered 30-day rolling median and Theil–Sen "
        "trend with bootstrap 95% confidence band.",
        "",
        "### Route map and off-baseline detour heatmap",
        "",
        "![Early-morning commute route heatmap and off-baseline excursions]"
        "(commute_detour_heatmap.jpg)",
        "",
        "Left: heatmap of all early-morning commute routes on satellite imagery. "
        "Right: only route sections more than 300 m from that chain's shortest "
        "baseline route, highlighting forest/park loops and other off-baseline "
        "excursions. Dashed lines mark the baseline corridors between home, "
        "school and IMISE.",
        "",
        "Data tables: [commute_episodes.csv](commute_episodes.csv).",
        "",
        "## Caveats",
        "",
        "- Early 2025 tracks are Timeline map-matched; recorded Strava GPX only "
        "starts in late June 2026. Differences in GPS detail can affect route "
        "length and detour estimates.",
        "- Chain detection is heuristic (geofences, 150 m endpoint continuity, "
        "school dwell/stop evidence, same-day 13:00 cutoff). A chain may omit a "
        "short non-ride gap or include an errand before reaching the endpoint.",
        "- Nature detours are not identified individually; the heatmap shows "
        "off-baseline excursions (>300 m from that chain's shortest route) on "
        "satellite imagery, where forest/park loops can be inspected.",
        "",
        "Generated files: `commute_episodes.csv`, `summary.md`, "
        "`commute_length_over_time.png`, `commute_detour_heatmap.jpg`.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Plots


def _require_matplotlib():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.lines import Line2D
    except ImportError as exc:  # pragma: no cover - depends on optional extras
        raise RuntimeError(
            "commute plots need matplotlib. Install analysis extras in .venv "
            "or run with .venv/bin/python."
        ) from exc
    return mdates, plt, Line2D


def _plot_trend_line(ax, trend: dict | None, color: str, **kwargs):
    if not trend:
        return None
    start = trend["start"]
    end = trend["end"]
    x0 = trend["x0"]
    x_start = (start - x0).days
    x_end = (end - x0).days
    y_start = trend["intercept"] + trend["slope_per_day"] * x_start
    y_end = trend["intercept"] + trend["slope_per_day"] * x_end
    return ax.plot([start, end], [y_start, y_end], color=color, **kwargs)


def render_commute_plot(
    episodes: list[CommuteEpisode],
    path: str | Path,
    summary: dict | None = None,
) -> Path:
    mdates, plt, Line2D = _require_matplotlib()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = summary or summarize_episodes(episodes)

    fig, (ax_len, ax_extra) = plt.subplots(
        2,
        1,
        figsize=(12.5, 8.4),
        sharex=True,
        gridspec_kw={"height_ratios": [1.05, 1.0]},
    )
    for episode in episodes:
        category = episode.category
        color = CATEGORY_COLORS[category]
        marker = CATEGORY_MARKERS[category]
        face = color if episode.recorded else "none"
        for ax, value in (
            (ax_len, episode.actual_km),
            (ax_extra, episode.extra_km),
        ):
            ax.scatter(
                episode.date,
                value,
                s=38 if marker == "o" else 46,
                marker=marker,
                facecolors=face,
                edgecolors=color,
                linewidths=1.35,
                alpha=0.9 if episode.recorded else 0.85,
                zorder=3,
            )

    for ax, value_fn in (
        (ax_len, lambda episode: episode.actual_km),
        (ax_extra, lambda episode: episode.extra_km),
    ):
        rolling = _rolling_median(episodes, value_fn)
        if rolling:
            ax.plot(
                [day for day, _ in rolling],
                [value for _, value in rolling],
                color="#111111",
                linewidth=1.8,
                zorder=5,
                label="30-day rolling median",
            )
        trend = theil_sen_trend(
            [(episode.date, value_fn(episode)) for episode in episodes]
        )
        _plot_trend_line(
            ax,
            trend,
            "#111111",
            linewidth=1.5,
            linestyle="--",
            zorder=6,
            label="Theil–Sen trend",
        )
        if trend:
            text = (
                f"trend {_format_signed(trend['slope_per_180d'])} km/6 mo "
                f"(95% CI {_format_signed(trend['ci_low_per_180d'])} to "
                f"{_format_signed(trend['ci_high_per_180d'])}), n={trend['n']}"
            )
            ax.text(
                0.99,
                0.97,
                text,
                transform=ax.transAxes,
                ha="right",
                va="top",
                fontsize=8.5,
                bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="#cccccc", alpha=0.9),
                zorder=10,
            )
        ax.grid(True, axis="y", color="#dddddd", linewidth=0.7, alpha=0.8)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)

    ax_extra.axhline(0.0, color="#666666", linewidth=0.9, zorder=1)
    ax_len.set_ylabel("Actual commute length (km)")
    ax_extra.set_ylabel("Extra distance over shortest baseline (km)")
    ax_extra.set_xlabel("Date of early-morning commute")

    if episodes:
        min_day = min(episode.date for episode in episodes)
        max_day = max(episode.date for episode in episodes)
        pad = timedelta(days=8)
        ax_extra.set_xlim(min_day - pad, max_day + pad)
        ax_extra.xaxis.set_major_locator(mdates.MonthLocator(bymonthday=1, interval=2))
        ax_extra.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
        ax_extra.xaxis.set_minor_locator(mdates.MonthLocator())
        for label in ax_extra.get_xticklabels():
            label.set_rotation(30)
            label.set_horizontalalignment("right")
        all_values = [episode.actual_km for episode in episodes]
        extra_values = [episode.extra_km for episode in episodes]
        ax_len.set_ylim(0, max(all_values + [1.0]) * 1.12)
        extra_pad = max(0.5, (max(extra_values + [0.0]) - min(extra_values + [0.0])) * 0.08)
        ax_extra.set_ylim(
            min(min(extra_values + [0.0]), 0.0) - extra_pad,
            max(max(extra_values + [0.0]), 0.5) + extra_pad,
        )
    else:
        ax_len.text(
            0.5,
            0.5,
            "No matching early-morning commute chains",
            ha="center",
            va="center",
            transform=ax_len.transAxes,
        )

    handles = []
    for category in CATEGORY_ORDER:
        handles.append(
            Line2D(
                [0],
                [0],
                marker=CATEGORY_MARKERS[category],
                color="none",
                markerfacecolor=CATEGORY_COLORS[category],
                markeredgecolor=CATEGORY_COLORS[category],
                markersize=8,
                label=CATEGORY_LABELS[category],
            )
        )
    if episodes:
        handles.append(
            Line2D([0], [0], color="#111111", linewidth=1.8, label="30-day rolling median")
        )
        handles.append(
            Line2D([0], [0], color="#111111", linewidth=1.5, linestyle="--", label="Theil–Sen trend")
        )
    ax_len.legend(
        handles=handles,
        loc="upper left",
        ncol=2,
        fontsize=8.2,
        frameon=True,
        framealpha=0.92,
        edgecolor="#cccccc",
    )

    fig.suptitle(
        "Early-morning commute length and nature detours",
        fontsize=15,
        fontweight="bold",
        y=0.975,
    )
    date_range = (
        f"{summary['start'].isoformat()} to {summary['end'].isoformat()}"
        if summary["start"] and summary["end"]
        else "no episodes"
    )
    fig.text(
        0.5,
        0.932,
        f"Home departures 06:00–09:00 · chains finishing by 13:00 · "
        f"{summary['n']} episodes ({date_range}) · "
        f"filled = recorded Strava ({summary['recorded']}), hollow = Timeline",
        ha="center",
        va="top",
        fontsize=8.8,
        color="#444444",
    )
    fig.text(
        0.5,
        0.018,
        "Extra distance = actual ride distance − shortest Valhalla bicycle baseline through mandatory stops "
        "(home→IMISE, home→school→IMISE, home→school→home). Detour proxy, not a land-cover classification.",
        ha="center",
        va="bottom",
        fontsize=7.6,
        color="#555555",
    )
    fig.subplots_adjust(
        left=0.085, right=0.985, top=0.885, bottom=0.145, hspace=0.14
    )
    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


# ---------------------------------------------------------------------------
# Heatmap


def sample_polyline(
    points: Sequence[TrackPoint | tuple[float, float]], step_m: float = 25.0
) -> list[tuple[float, float]]:
    """Sample points along split track segments at roughly ``step_m`` spacing."""
    if not points:
        return []
    if isinstance(points[0], TrackPoint):
        segments = split_track_segments(list(points))  # type: ignore[arg-type]
    else:
        coords = [(float(lat), float(lon)) for lat, lon in points]  # type: ignore[misc]
        segments = [coords]
    samples: list[tuple[float, float]] = []
    for segment in segments:
        if len(segment) < 2:
            continue
        first_lat, first_lon = _point_latlon(segment[0])
        samples.append((first_lat, first_lon))
        next_emit = step_m
        travelled = 0.0
        for a, b in zip(segment, segment[1:]):
            alat, alon = _point_latlon(a)
            blat, blon = _point_latlon(b)
            dist = haversine_m(alat, alon, blat, blon)
            if dist <= 0:
                continue
            while next_emit <= travelled + dist:
                t = (next_emit - travelled) / dist
                samples.append(
                    (alat + (blat - alat) * t, alon + (blon - alon) * t)
                )
                next_emit += step_m
            travelled += dist
    return samples


def _episode_all_samples(episode: CommuteEpisode, step_m: float = 25.0) -> list[tuple[float, float]]:
    samples: list[tuple[float, float]] = []
    for ride in episode.rides:
        samples.extend(sample_polyline(ride.points, step_m))
    return samples


def _episode_baseline_points(
    episode: CommuteEpisode,
    baseline_segments: dict[str, list[tuple[float, float]]],
) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    stops = BASELINE_STOPS[episode.category]
    for start_key, end_key in zip(stops, stops[1:]):
        points.extend(baseline_segments.get(f"{start_key}>{end_key}", []))
    return points


def _metric_xy(
    points: Sequence[tuple[float, float]], origin_lat: float, origin_lon: float
) -> list[tuple[float, float]]:
    cos_lat = math.cos(math.radians(origin_lat))
    return [
        (
            (lon - origin_lon) * 111_320.0 * cos_lat,
            (lat - origin_lat) * 110_540.0,
        )
        for lat, lon in points
    ]


def _detour_samples(
    episodes: list[CommuteEpisode],
    baseline_segments: dict[str, list[tuple[float, float]]],
    *,
    step_m: float = 25.0,
    threshold_m: float = 300.0,
) -> list[tuple[float, float]]:
    try:
        from scipy.spatial import cKDTree
    except ImportError:  # pragma: no cover
        cKDTree = None
    all_points: list[tuple[float, float]] = [
        _point_latlon(point)
        for episode in episodes
        for ride in episode.rides
        for point in ride.points
    ] + [
        (float(lat), float(lon))
        for route in baseline_segments.values()
        for lat, lon in route
    ]
    if not all_points:
        return []
    origin_lat = statistics.mean(point[0] for point in all_points)
    origin_lon = statistics.mean(point[1] for point in all_points)
    off_baseline: list[tuple[float, float]] = []
    for episode in episodes:
        baseline_points = _episode_baseline_points(episode, baseline_segments)
        baseline_samples = sample_polyline(baseline_points, step_m)
        if not baseline_samples:
            continue
        baseline_xy = _metric_xy(baseline_samples, origin_lat, origin_lon)
        samples = _episode_all_samples(episode, step_m)
        if not samples:
            continue
        if cKDTree is not None:
            tree = cKDTree(baseline_xy)
            sample_xy = _metric_xy(samples, origin_lat, origin_lon)
            distances, _ = tree.query(sample_xy, k=1)
            for (lat, lon), distance in zip(samples, distances):
                if distance > threshold_m:
                    off_baseline.append((lat, lon))
        else:  # pragma: no cover - scipy is present in .venv
            for lat, lon in samples:
                x, y = _metric_xy([(lat, lon)], origin_lat, origin_lon)[0]
                nearest = min(
                    math.hypot(x - bx, y - by) for bx, by in baseline_xy
                )
                if nearest > threshold_m:
                    off_baseline.append((lat, lon))
    return off_baseline


def _build_viewport(
    episodes: list[CommuteEpisode],
    config: CommuteConfig,
    baseline_segments: dict[str, list[tuple[float, float]]],
    *,
    margin_m: float = 500.0,
) -> MapViewport:
    points: list[tuple[float, float]] = [
        (config.places[key].lat, config.places[key].lon)
        for key in ("home", "imise", "school")
    ]
    for route in baseline_segments.values():
        points.extend(route)
    for episode in episodes:
        for ride in episode.rides:
            for point in ride.points:
                points.append((point.lat, point.lon))
    lats = [lat for lat, _ in points]
    lons = [lon for _, lon in points]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    mid_lat = (min_lat + max_lat) / 2.0
    mid_lon = (min_lon + max_lon) / 2.0
    cos_lat = math.cos(math.radians(mid_lat))
    width_m = (max_lon - min_lon) * 111_320.0 * cos_lat + 2 * margin_m
    height_m = (max_lat - min_lat) * 110_540.0 + 2 * margin_m
    aspect = max(width_m, 1.0) / max(height_m, 1.0)
    return MapViewport(
        center_lat=mid_lat,
        center_lon=mid_lon,
        height_km=height_m / 1000.0,
        aspect=aspect,
        zoom=16,
    )


def _heat_rgba(
    samples: list[tuple[float, float]],
    viewport: MapViewport,
    width: int,
    height: int,
    plt,
):
    import numpy as np
    from scipy.ndimage import gaussian_filter

    hist = np.zeros((height, width), dtype=np.float64)
    for lat, lon in samples:
        x, y = viewport.project(lat, lon)
        px = int(x * width)
        py = int(y * height)
        if 0 <= px < width and 0 <= py < height:
            hist[py, px] += 1.0
    if not hist.any():
        return None
    blurred = gaussian_filter(hist, sigma=max(4.0, width / 150.0))
    positive = blurred[blurred > 0]
    vmax = float(np.percentile(positive, 98.0)) if positive.size else 1.0
    if vmax <= 0:
        vmax = 1.0
    normalized = np.clip(blurred / vmax, 0.0, 1.0)
    rgba = plt.get_cmap("inferno")(normalized)
    coverage = np.clip((normalized - 0.025) / 0.35, 0.0, 1.0)
    rgba[..., 3] = coverage * 0.92
    rgba[normalized <= 0.025] = 0.0
    return rgba


def render_commute_heatmap(
    episodes: list[CommuteEpisode],
    config: CommuteConfig,
    baseline_segments: dict[str, list[tuple[float, float]]],
    path: str | Path,
    *,
    root: str | Path = ".",
    offline: bool = False,
    tile_dir: str | Path | None = None,
    threshold_m: float = 300.0,
) -> tuple[Path, list[str]]:
    mdates, plt, Line2D = _require_matplotlib()
    import numpy as np
    from matplotlib.colors import Normalize
    from matplotlib.cm import ScalarMappable

    warnings: list[str] = []
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not episodes:
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.text(0.5, 0.5, "No matching early-morning commute chains", ha="center", va="center")
        ax.axis("off")
        fig.savefig(
            path, dpi=150, bbox_inches="tight", facecolor="white",
            pil_kwargs={"quality": 90, "optimize": True},
        )
        plt.close(fig)
        return path, warnings

    viewport = _build_viewport(episodes, config, baseline_segments)
    width_px = 1000
    height_px = max(350, int(round(width_px / viewport.aspect)))
    tile_path = Path(tile_dir) if tile_dir else Path(root) / DEFAULT_TILE_DIR
    try:
        basemap = build_basemap(
            viewport, width_px, height_px, tile_path, offline=offline
        )
    except Exception as exc:  # network/tile issues should not kill the report
        warnings.append(
            f"basemap unavailable, using dark fallback background: {exc}"
        )
        basemap = np.full((height_px, width_px, 3), 24, dtype=np.uint8)

    all_samples = [
        sample
        for episode in episodes
        for sample in _episode_all_samples(episode, 25.0)
    ]
    detour_samples = _detour_samples(
        episodes,
        baseline_segments,
        step_m=25.0,
        threshold_m=threshold_m,
    )

    panel_width_in = 7.4
    panel_height_in = panel_width_in / viewport.aspect
    fig, axes = plt.subplots(
        1,
        2,
        figsize=(panel_width_in * 2 + 1.1, panel_height_in + 2.35),
        gridspec_kw={"wspace": 0.04},
    )
    for ax, samples, title, subtitle in (
        (
            axes[0],
            all_samples,
            "A  All early-morning commute routes",
            f"each of {len(episodes)} chains sampled once",
        ),
        (
            axes[1],
            detour_samples,
            f"B  Off-baseline excursions (>{int(threshold_m)} m from baseline)",
            f"{len(detour_samples)} sampled off-route points from {len(episodes)} chains",
        ),
    ):
        ax.imshow(basemap, extent=(0, 1, 1, 0), origin="upper", interpolation="bilinear", zorder=1)
        rgba = _heat_rgba(samples, viewport, width_px, height_px, plt)
        if rgba is not None:
            ax.imshow(
                rgba,
                extent=(0, 1, 1, 0),
                origin="upper",
                interpolation="bilinear",
                zorder=2,
            )
        else:
            ax.text(
                0.5,
                0.55,
                "No off-baseline samples",
                ha="center",
                va="center",
                color="white",
                fontsize=10,
                transform=ax.transAxes,
                zorder=4,
            )
        # Draw shortest baseline routes in axes coordinates.
        for key, style in (
            ("home>imise", "-"),
            ("home>school", "--"),
            ("school>imise", "--"),
        ):
            route = baseline_segments.get(key)
            if not route:
                continue
            projected = [viewport.project(lat, lon) for lat, lon in route]
            ax.plot(
                [p[0] for p in projected],
                [p[1] for p in projected],
                color="#e8f7ff",
                linewidth=1.15,
                linestyle=style,
                alpha=0.8,
                zorder=5,
            )
        label_offsets = {
            "home": (10, -16),
            "imise": (-12, 16),
            "school": (-12, 16),
        }
        label_alignments = {
            "home": ("left", "center"),
            "imise": ("right", "center"),
            "school": ("right", "center"),
        }
        for key in ("home", "school", "imise"):
            place = config.places[key]
            x, y = viewport.project(place.lat, place.lon)
            ax.scatter(
                [x],
                [y],
                s=72,
                marker="o",
                facecolors="#ffd166",
                edgecolors="black",
                linewidths=1.1,
                zorder=8,
            )
            ax.annotate(
                place.label if key != "imise" else "IMISE (Härtelstraße 16–18)",
                (x, y),
                xytext=label_offsets.get(key, (8, 8)),
                textcoords="offset points",
                ha=label_alignments.get(key, ("left", "center"))[0],
                va=label_alignments.get(key, ("left", "center"))[1],
                color="white",
                fontsize=8.2,
                fontweight="bold",
                bbox=dict(
                    boxstyle="round,pad=0.25",
                    facecolor="black",
                    edgecolor="white",
                    linewidth=0.5,
                    alpha=0.68,
                ),
                zorder=9,
            )
        ax.text(
            0.5,
            1.045,
            title,
            ha="center",
            va="bottom",
            fontsize=11,
            fontweight="bold",
            transform=ax.transAxes,
        )
        ax.text(
            0.5,
            1.012,
            subtitle,
            ha="center",
            va="bottom",
            fontsize=8,
            color="#555555",
            transform=ax.transAxes,
        )
        ax.set_xlim(0, 1)
        ax.set_ylim(1, 0)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)

    fig.suptitle(
        "Early-morning commute detour heatmap",
        fontsize=15,
        fontweight="bold",
        y=0.985,
    )
    fig.text(
        0.5,
        0.948,
        f"Home departures 06:00–09:00 · chains finishing by 13:00 · "
        f"{len(episodes)} episodes · white lines: shortest bicycle baselines "
        f"(solid direct home→IMISE, dashed via school)",
        ha="center",
        va="top",
        fontsize=8.2,
        color="#444444",
    )
    fig.subplots_adjust(left=0.015, right=0.985, top=0.865, bottom=0.135, wspace=0.04)
    colorbar_ax = fig.add_axes([0.30, 0.075, 0.40, 0.017])
    sm = ScalarMappable(norm=Normalize(0, 1), cmap=plt.get_cmap("inferno"))
    colorbar = fig.colorbar(sm, cax=colorbar_ax, orientation="horizontal")
    colorbar.set_ticks([0.02, 1.0])
    colorbar.set_ticklabels(["low", "high"])
    colorbar.set_label(
        "relative overlap of sampled route points (each commute chain counted once)",
        fontsize=7.8,
        labelpad=5,
    )
    colorbar.ax.tick_params(labelsize=7.5)
    fig.text(
        0.015,
        0.012,
        "Panel B shows samples more than 300 m from that chain's own shortest baseline; includes forest/park loops, errands, turns and GPS noise. Sampling ≈25 m, each chain counted once.",
        fontsize=7.2,
        color="#555555",
        ha="left",
        va="bottom",
    )
    fig.savefig(
        path, dpi=170, bbox_inches="tight", facecolor="white",
        pil_kwargs={"quality": 90, "optimize": True},
    )
    plt.close(fig)
    return path, warnings


# ---------------------------------------------------------------------------
# CLI entry point


def generate_commute_report(
    root: str | Path,
    *,
    out_dir: str | Path | None = None,
    valhalla_url: str = DEFAULT_VALHALLA_URL,
    refresh_baseline: bool = False,
    offline: bool = False,
    config_path: str | Path | None = None,
) -> dict:
    root = Path(root)
    out = Path(out_dir) if out_dir else root / DEFAULT_OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    config = load_commute_config(root, config_path)
    result = analyze_commutes(
        root,
        config,
        valhalla_url=valhalla_url,
        refresh_baseline=refresh_baseline,
    )
    episodes: list[CommuteEpisode] = result["episodes"]
    summary = summarize_episodes(episodes)
    generated: list[str] = []

    csv_path = write_episodes_csv(out / "commute_episodes.csv", episodes)
    generated.append(str(csv_path))
    summary_path = out / "summary.md"
    summary_path.write_text(
        render_summary_markdown(episodes, summary), encoding="utf-8"
    )
    generated.append(str(summary_path))
    plot_path = render_commute_plot(
        episodes, out / "commute_length_over_time.png", summary
    )
    generated.append(str(plot_path))
    warnings: list[str] = []
    heatmap_path, heat_warnings = render_commute_heatmap(
        episodes,
        config,
        result["baseline_segments"],
        out / "commute_detour_heatmap.jpg",
        root=root,
        offline=offline,
    )
    generated.append(str(heatmap_path))
    warnings.extend(heat_warnings)
    return {
        "out_dir": str(out),
        "generated": generated,
        "warnings": warnings,
        "episodes": episodes,
        "summary": summary,
        "rides_loaded": result["rides_loaded"],
    }
