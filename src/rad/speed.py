from __future__ import annotations

import array
import gzip
import html
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .bike_estimation import effective_bike_map
from .bike_model import _bike_class
from .bikes import load_bikes
from .geo import TrackPoint, haversine_m, read_gpx, split_track_segments
from .model import load_activities, local_start
from .util import LOCAL_TZ

# Rider comfort band used for "covered by gearing" and "between gears".
COMFORT_CADENCE_MIN_RPM = 80.0
COMFORT_CADENCE_MAX_RPM = 90.0

# Cospudener See full-lap extraction between Buszubringer passages.
# The old whole-ride average filter missed fast laps embedded in warm-up/cooldown rides.
# Anchor coordinates and nominal length are from the public Strava segment GPX
# "Cossi gegen Uhrzeiger proper" (segment 13701058; 2026-12-23 download).
COSPUDENER_LAT = 51.2669343
COSPUDENER_LON = 12.3338537
COSPUDENER_RADIUS_M = 2000.0
COSPUDENER_MIN_NEAR_KM = 8.0
COSPUDENER_SEGMENT_ID = "13701058"
COSPUDENER_SEGMENT_NAME = "Cossi gegen Uhrzeiger proper"
COSPUDENER_SEGMENT_LENGTH_KM = 10.829
COSPUDENER_BUSZUBRINGER_LAT = 51.28587
COSPUDENER_BUSZUBRINGER_LON = 12.345782
COSPUDENER_BUSZUBRINGER_RADIUS_M = 75.0
COSPUDENER_LAP_MIN_KM = 9.5
COSPUDENER_LAP_MAX_KM = 12.0
COSPUDENER_LAP_MIN_SPEED_KMH = 10.0
COSPUDENER_LAP_MAX_SPEED_KMH = 50.0
COSPUDENER_LAP_MAX_CENTER_M = 2500.0
COSPUDENER_LAP_MIN_CENTER_FRACTION = 0.85
COSPUDENER_ANCHOR_GAP_S = 180.0
SOLO_MIN_SPEED_KMH = 20.0
# Momentary-speed histogram: time-weighted GPX edge speeds.
MOMENTARY_MIN_SPEED_KMH = 1.0
MOMENTARY_MAX_SPEED_KMH = 60.0
MOMENTARY_MAX_GAP_S = 1800.0
MOMENTARY_SPEED_BUCKET_KMH = 0.1
HISTOGRAM_X_MAX_KMH = 60.0
# "Ohne Kreuzungsstopps": remove stop phases and roll-in/acceleration around them.
CROSSING_STOP_SPEED_KMH = 2.0
CROSSING_STOP_MIN_DURATION_S = 3.0
CROSSING_STOP_MAX_WAIT_S = 300.0
CROSSING_RESUME_SPEED_KMH = 15.0
# Estimated cycling power filter ("Leistungsfilter"):
# remove sections below 50 W (~25 % of an assumed 200 W threshold power).
POWER_FILTER_THRESHOLD_W = 50.0
POWER_THRESHOLD_REFERENCE_W = 200.0
RIDER_MASS_KG = 81.0
BACKPACK_MASS_KG = 5.0
BIKE_MASS_KG = {"rose": 10.0, "rabeneick": 17.0, "bbf": 15.0}
DEFAULT_BIKE_MASS_KG = 16.0
BIKE_CDA_M2 = {"city": 0.50, "rose": 0.36}
DEFAULT_BIKE_CDA_M2 = 0.45
AIR_DENSITY_KG_M3 = 1.2
GRAVITY_M_S2 = 9.81
# New waxed derailleur (Rose) vs old waxed Nexus hub gears (city bikes).
ROSE_DRIVETRAIN_EFFICIENCY = 0.97
CITY_DRIVETRAIN_EFFICIENCY = 0.85
DEFAULT_DRIVETRAIN_EFFICIENCY = 0.85
BIKE_DRIVETRAIN_EFFICIENCY = {
    "rose": ROSE_DRIVETRAIN_EFFICIENCY,
    "city": CITY_DRIVETRAIN_EFFICIENCY,
}
# Backwards-compatible default for the generic helper.
DRIVETRAIN_EFFICIENCY = DEFAULT_DRIVETRAIN_EFFICIENCY
POWER_SLOPE_MAX = 0.15
POWER_SLOPE_WINDOW_M = 100.0
SURFACE_CRR = {
    "paved_smooth": 0.004,
    "paved": 0.005,
    "asphalt": 0.005,
    "concrete": 0.005,
    "paved_rough": 0.006,
    "compacted": 0.007,
    "fine_gravel": 0.008,
    "gravel": 0.010,
    "dirt": 0.014,
    "ground": 0.012,
    "grass": 0.018,
    "path": 0.012,
    "sand": 0.025,
    "mud": 0.030,
    "unknown": 0.006,
}
DEFAULT_SURFACE_CRR = 0.005

# Chainrings confirmed by the owner (both city bikes 38T; Rose 40T).
# Tire widths given by the owner (ETRTO 622 mm bead seat, circumference =
# pi * (622 + 2 * width) / 1000). The 11-30/11-34 GRX cassettes are planned
# with 32 mm nominal tires; because they likely expand to ~35 mm in reality,
# 35 mm is used for their effective wheel circumference.
ETRTO_BEAD_SEAT_DIAMETER_MM = 622.0
CITY_CHAINRING_TEETH = 38
GRAVEL_CHAINRING_TEETH = 40
RABENEICK_TIRE_WIDTH_MM = 47
BBF_TIRE_WIDTH_MM = 40
ROSE_CURRENT_TIRE_WIDTH_MM = 44
ROSE_32_NOMINAL_TIRE_WIDTH_MM = 32
ROSE_32_REAL_TIRE_WIDTH_MM = 35


def wheel_circumference_m(tire_width_mm: float) -> float:
    return math.pi * (ETRTO_BEAD_SEAT_DIAMETER_MM + 2.0 * tire_width_mm) / 1000.0


RABENEICK_WHEEL_CIRCUMFERENCE_M = wheel_circumference_m(RABENEICK_TIRE_WIDTH_MM)
BBF_WHEEL_CIRCUMFERENCE_M = wheel_circumference_m(BBF_TIRE_WIDTH_MM)
ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M = wheel_circumference_m(ROSE_CURRENT_TIRE_WIDTH_MM)
ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M = wheel_circumference_m(ROSE_32_REAL_TIRE_WIDTH_MM)
CITY_WHEEL_CIRCUMFERENCE_M = RABENEICK_WHEEL_CIRCUMFERENCE_M
GRAVEL_WHEEL_CIRCUMFERENCE_M = ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M

# Verified Shimano specifications.
NEXUS_3_RATIOS = (0.733, 1.000, 1.364)
NEXUS_8_RATIOS = (0.527, 0.644, 0.748, 0.851, 1.000, 1.223, 1.419, 1.615)
GRX_10_45_COGS = (10, 12, 14, 16, 18, 21, 24, 28, 32, 36, 40, 45)
GRX_11_30_COGS = (11, 12, 13, 14, 15, 16, 17, 19, 21, 24, 27, 30)
GRX_11_34_COGS = (11, 12, 13, 14, 15, 17, 19, 21, 24, 27, 30, 34)

GEAR_CONFIGS = (
    {
        "id": "nexus3-18",
        "bike_class": "city",
        "match_bike": "bbf",
        "label": "Shimano Nexus 3 (BBF Vaasa) · 38T / 18T · 40 mm",
        "short_label": "Nexus 3 · 38/18 (BBF) · 40 mm",
        "tire_width_mm": BBF_TIRE_WIDTH_MM,
        "kind": "internal",
        "chainring": CITY_CHAINRING_TEETH,
        "cog": 18,
        "ratios": NEXUS_3_RATIOS,
        "wheel_m": BBF_WHEEL_CIRCUMFERENCE_M,
    },
    {
        "id": "nexus-16",
        "bike_class": "city",
        "match_bike_class": "city",
        "exclude_bikes": ("bbf",),
        "label": "Shimano Nexus 8 · 38T / 16T · 47 mm",
        "short_label": "Nexus 8 · 38/16 · 47 mm",
        "tire_width_mm": RABENEICK_TIRE_WIDTH_MM,
        "kind": "internal",
        "chainring": CITY_CHAINRING_TEETH,
        "cog": 16,
        "ratios": NEXUS_8_RATIOS,
        "wheel_m": RABENEICK_WHEEL_CIRCUMFERENCE_M,
    },
    {
        "id": "nexus-18",
        "bike_class": "city",
        "match_bike_class": "city",
        "exclude_bikes": ("bbf",),
        "label": "Shimano Nexus 8 · 38T / 18T · 47 mm",
        "short_label": "Nexus 8 · 38/18 · 47 mm",
        "tire_width_mm": RABENEICK_TIRE_WIDTH_MM,
        "kind": "internal",
        "chainring": CITY_CHAINRING_TEETH,
        "cog": 18,
        "ratios": NEXUS_8_RATIOS,
        "wheel_m": RABENEICK_WHEEL_CIRCUMFERENCE_M,
    },
    {
        "id": "grx-10-45",
        "bike_class": "rose",
        "label": "Shimano GRX 820 · 40T / 10–45 · 44 mm",
        "short_label": "GRX 820 · 40/10–45 · 44 mm",
        "tire_width_mm": ROSE_CURRENT_TIRE_WIDTH_MM,
        "kind": "external",
        "chainring": GRAVEL_CHAINRING_TEETH,
        "cogs": GRX_10_45_COGS,
        "wheel_m": ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
    },
    {
        "id": "grx-11-30",
        "bike_class": "rose",
        "label": "Shimano GRX 820 · 40T / 11–30 · 32 mm nominal (~35 mm real)",
        "short_label": "GRX 820 · 40/11–30 · 35 mm real",
        "tire_width_mm": ROSE_32_REAL_TIRE_WIDTH_MM,
        "tire_width_nominal_mm": ROSE_32_NOMINAL_TIRE_WIDTH_MM,
        "kind": "external",
        "chainring": GRAVEL_CHAINRING_TEETH,
        "cogs": GRX_11_30_COGS,
        "wheel_m": ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M,
    },
    {
        "id": "grx-11-34",
        "bike_class": "rose",
        "label": "Shimano GRX 820 · 40T / 11–34 · 32 mm nominal (~35 mm real)",
        "short_label": "GRX 820 · 40/11–34 · 35 mm real",
        "tire_width_mm": ROSE_32_REAL_TIRE_WIDTH_MM,
        "tire_width_nominal_mm": ROSE_32_NOMINAL_TIRE_WIDTH_MM,
        "kind": "external",
        "chainring": GRAVEL_CHAINRING_TEETH,
        "cogs": GRX_11_34_COGS,
        "wheel_m": ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M,
    },
)

BIKE_COLORS = {
    "rose": "#e4572e",
    "rabeneick": "#2e86ab",
    "bbf": "#6a994e",
    "unknown": "#9b9b9b",
}


def speed_from_metrics(distance_km: float, moving_time_s: float) -> float | None:
    if distance_km <= 0 or moving_time_s <= 0:
        return None
    return distance_km / (moving_time_s / 3600.0)


def distance_within_radius_km(
    points,
    center_lat: float = COSPUDENER_LAT,
    center_lon: float = COSPUDENER_LON,
    radius_m: float = COSPUDENER_RADIUS_M,
) -> float:
    """Return track kilometres whose segment midpoints lie inside a radius."""
    total_m = 0.0
    for segment in split_track_segments(points):
        for first, second in zip(segment, segment[1:]):
            mid_lat = (first.lat + second.lat) / 2.0
            mid_lon = (first.lon + second.lon) / 2.0
            if haversine_m(mid_lat, mid_lon, center_lat, center_lon) <= radius_m:
                total_m += haversine_m(first.lat, first.lon, second.lat, second.lon)
    return total_m / 1000.0


def _track_edge_speeds(
    points, *, max_gap_s: float = MOMENTARY_MAX_GAP_S
) -> list[tuple[float, float, float] | None]:
    """Return (speed_kmh, dt_s, distance_m) for consecutive timestamped edges."""
    edges: list[tuple[float, float, float] | None] = []
    for first, second in zip(points, points[1:]):
        if first.time is None or second.time is None:
            edges.append(None)
            continue
        dt = (second.time - first.time).total_seconds()
        if dt <= 0 or dt > max_gap_s:
            edges.append(None)
            continue
        distance_m = haversine_m(first.lat, first.lon, second.lat, second.lon)
        edges.append((distance_m / dt * 3.6, dt, distance_m))
    return edges


def _buckets_from_edges(
    edges: list[tuple[float, float, float] | None],
    *,
    min_speed_kmh: float,
    max_speed_kmh: float,
    bucket_kmh: float,
    excluded: set[int] | None = None,
) -> tuple[dict[int, float], int]:
    if bucket_kmh <= 0:
        raise ValueError("bucket_kmh must be positive")
    buckets: dict[int, float] = defaultdict(float)
    edge_count = 0
    for index, edge in enumerate(edges):
        if edge is None or (excluded is not None and index in excluded):
            continue
        speed, dt, distance_m = edge
        if distance_m <= 0 or not (min_speed_kmh <= speed <= max_speed_kmh):
            continue
        bucket = int(round(speed / bucket_kmh))
        buckets[bucket] += dt
        edge_count += 1
    return dict(buckets), edge_count


def momentary_speed_time(
    points,
    *,
    min_speed_kmh: float = MOMENTARY_MIN_SPEED_KMH,
    max_speed_kmh: float = MOMENTARY_MAX_SPEED_KMH,
    max_gap_s: float = MOMENTARY_MAX_GAP_S,
    bucket_kmh: float = MOMENTARY_SPEED_BUCKET_KMH,
) -> tuple[dict[int, float], int]:
    """Return time spent per momentary speed bucket from timestamped GPX edges.

    Consecutive track points are converted to distance/time speed. Edges with
    missing/backwards time, gaps over ``max_gap_s``, zero distance, speeds
    below ``min_speed_kmh`` (stationary/GPS drift) or above ``max_speed_kmh``
    (GPS jumps) are skipped. The result maps rounded bucket indices to seconds
    and also returns the number of contributing edges.
    """
    edges = _track_edge_speeds(points, max_gap_s=max_gap_s)
    return _buckets_from_edges(
        edges,
        min_speed_kmh=min_speed_kmh,
        max_speed_kmh=max_speed_kmh,
        bucket_kmh=bucket_kmh,
    )


def _crossing_excluded_indices(
    edges: list[tuple[float, float, float] | None],
    *,
    stop_speed_kmh: float = CROSSING_STOP_SPEED_KMH,
    stop_min_duration_s: float = CROSSING_STOP_MIN_DURATION_S,
    stop_max_wait_s: float = CROSSING_STOP_MAX_WAIT_S,
    resume_speed_kmh: float = CROSSING_RESUME_SPEED_KMH,
) -> tuple[set[int], int]:
    """Return excluded edge indices and detected stop count for crossing phases."""
    excluded: set[int] = set()
    stop_count = 0
    index = 0
    while index < len(edges):
        edge = edges[index]
        is_stop = (
            edge is not None
            and edge[2] <= 100.0
            and edge[0] <= stop_speed_kmh
        )
        if not is_stop:
            index += 1
            continue
        run_end = index
        duration = 0.0
        while run_end < len(edges):
            current = edges[run_end]
            if (
                current is None
                or current[2] > 100.0
                or current[0] > stop_speed_kmh
            ):
                break
            duration += current[1]
            run_end += 1
        if (
            stop_min_duration_s <= duration <= stop_max_wait_s
            and index > 0
            and run_end < len(edges)
        ):
            start = index
            while start > 0:
                previous = edges[start - 1]
                if previous is None or previous[0] >= resume_speed_kmh:
                    break
                start -= 1
            end = run_end
            while end < len(edges):
                following = edges[end]
                if following is None or following[0] >= resume_speed_kmh:
                    break
                end += 1
            excluded.update(range(start, end))
            stop_count += 1
        index = run_end
    return excluded, stop_count


def surface_crr(surface: str) -> float:
    key = (surface or "unknown").strip().lower()
    if key in SURFACE_CRR:
        return SURFACE_CRR[key]
    # Coarse fallback matching surfaces.surface_group.
    if key in {"paved", "asphalt", "concrete"}:
        return 0.005
    if key in {"compacted", "fine_gravel"}:
        return 0.008
    if key in {"gravel", "dirt", "ground", "grass", "path", "unpaved"}:
        return 0.012
    if key in {"sand", "mud"}:
        return 0.025
    return SURFACE_CRR["unknown"]


def estimate_cycling_power_w(
    speed_kmh: float,
    *,
    mass_kg: float,
    cda_m2: float,
    crr: float,
    slope: float = 0.0,
    efficiency: float = DRIVETRAIN_EFFICIENCY,
) -> float:
    """Estimate steady-state cycling power (W) on a slope/surface.

    Uses rolling resistance, aerodynamic drag and gravity; no acceleration
    term (GPS acceleration noise would dominate). Negative net force
    (coasting downhill) yields 0 W. ``slope`` is rise/run.
    """
    if speed_kmh <= 0:
        return 0.0
    slope = max(-POWER_SLOPE_MAX, min(POWER_SLOPE_MAX, float(slope)))
    theta = math.atan(slope)
    v = speed_kmh / 3.6
    force = (
        mass_kg * GRAVITY_M_S2 * (crr * math.cos(theta) + math.sin(theta))
        + 0.5 * AIR_DENSITY_KG_M3 * cda_m2 * v * v
    )
    if force <= 0:
        return 0.0
    return force * v / efficiency


def load_cached_surface_profile(
    root: Path, year: int, activity_id: str
) -> list[tuple[float, float]] | None:
    """Load cached Valhalla edge surfaces as (cumulative_fraction, Crr) pairs."""
    path = Path(root) / "work" / "surfaces" / str(year) / f"{activity_id}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        response = data.get("response") if isinstance(data, dict) else None
        edges = response.get("edges") if isinstance(response, dict) else None
        if not isinstance(edges, list) or not edges:
            return None
        lengths = [
            max(0.0, float(edge.get("length") or 0.0))
            for edge in edges
            if isinstance(edge, dict)
        ]
        total = sum(lengths)
        if total <= 0:
            return None
        profile = []
        cumulative = 0.0
        for edge, length in zip(edges, lengths):
            cumulative += length
            profile.append(
                (cumulative / total, surface_crr(str(edge.get("surface") or "")))
            )
        return profile
    except (OSError, ValueError, TypeError):
        return None


def _surface_crr_at(profile: list[tuple[float, float]] | None, fraction: float) -> float:
    if not profile:
        return DEFAULT_SURFACE_CRR
    target = max(0.0, min(1.0, fraction))
    low = 0
    high = len(profile) - 1
    while low < high:
        middle = (low + high) // 2
        if profile[middle][0] < target:
            low = middle + 1
        else:
            high = middle
    return profile[low][1]


def _track_cumulative_distances(points) -> list[float]:
    cumulative = [0.0]
    for first, second in zip(points, points[1:]):
        cumulative.append(
            cumulative[-1] + haversine_m(first.lat, first.lon, second.lat, second.lon)
        )
    return cumulative


# Local SRTM/Skadi HGT tiles (work/elevation/N51E012.hgt.gz) fill missing
# GPX elevation for the power estimate. Download is optional and cached outside git.
ELEVATION_TILE_DIR = Path("work") / "elevation"
HGT_TILE_SAMPLES = 3601
HGT_NODATA = -32768


def _load_hgt_tile(
    root: Path,
    tile_lat: int,
    tile_lon: int,
    cache: dict,
) -> array.array | None:
    key = (str(root), tile_lat, tile_lon)
    if key in cache:
        return cache[key]
    name = f"{'N' if tile_lat >= 0 else 'S'}{abs(tile_lat):02d}E{tile_lon:03d}"
    base = Path(root) / ELEVATION_TILE_DIR
    tile = None
    for suffix in (".hgt.gz", ".hgt"):
        path = base / f"{name}{suffix}"
        if not path.exists():
            continue
        try:
            if suffix.endswith(".gz"):
                with gzip.open(path, "rb") as handle:
                    raw = handle.read()
            else:
                raw = path.read_bytes()
            expected = HGT_TILE_SAMPLES * HGT_TILE_SAMPLES * 2
            if len(raw) != expected:
                continue
            values = array.array("h")
            values.frombytes(raw)
            if sys.byteorder == "little":
                values.byteswap()
            tile = values
            break
        except (OSError, ValueError):
            continue
    cache[key] = tile
    return tile


def _hgt_elevation_at(
    tile: array.array, tile_lat: int, tile_lon: int, lat: float, lon: float
) -> float | None:
    y = (tile_lat + 1.0 - lat) * 3600.0
    x = (lon - tile_lon) * 3600.0
    if y < 0.0 or y > 3600.0 or x < 0.0 or x > 3600.0:
        return None
    y = min(3600.0, max(0.0, y))
    x = min(3600.0, max(0.0, x))
    y0 = min(3599, int(y))
    x0 = min(3599, int(x))
    fy = y - y0
    fx = x - x0
    values = []
    for yy in (y0, y0 + 1):
        for xx in (x0, x0 + 1):
            value = tile[yy * HGT_TILE_SAMPLES + xx]
            if value == HGT_NODATA:
                value = tile[y0 * HGT_TILE_SAMPLES + x0]
            if value == HGT_NODATA:
                return None
            values.append(float(value))
    top = values[0] * (1.0 - fx) + values[1] * fx
    bottom = values[2] * (1.0 - fx) + values[3] * fx
    return top * (1.0 - fy) + bottom * fy


def fill_missing_dem_elevations(points, root: Path, tile_cache: dict | None = None):
    """Fill GPX points without elevation from cached SRTM/Skadi tiles.

    Returns ``(points, used_dem)``. Existing elevations are preserved; if no
    local tile is available, missing values stay ``None`` (flat fallback).
    """
    if not points or all(point.ele is not None for point in points):
        return points, False
    cache = tile_cache if tile_cache is not None else {}
    filled = []
    used_dem = False
    for point in points:
        if point.ele is not None:
            filled.append(point)
            continue
        tile_lat = math.floor(point.lat)
        tile_lon = math.floor(point.lon)
        tile = _load_hgt_tile(root, tile_lat, tile_lon, cache)
        elevation = (
            _hgt_elevation_at(tile, tile_lat, tile_lon, point.lat, point.lon)
            if tile is not None
            else None
        )
        if elevation is None:
            filled.append(point)
        else:
            used_dem = True
            filled.append(
                TrackPoint(
                    lat=point.lat,
                    lon=point.lon,
                    ele=elevation,
                    time=point.time,
                )
            )
    return filled, used_dem


def _edge_slopes(points, cumulative: list[float]) -> list[float]:
    """Return smoothed rise/run slopes per track edge using nearby ele points."""
    has_ele = [point.ele is not None for point in points]
    slopes = [0.0] * max(0, len(points) - 1)
    if len(points) < 2:
        return slopes
    n = len(points)
    # Two pointers for the +/- window around each edge midpoint.
    lower = [0] * n
    j = 0
    for i in range(n):
        while j < i and cumulative[i] - cumulative[j] > POWER_SLOPE_WINDOW_M:
            j += 1
        lower[i] = j
    upper = [n - 1] * n
    k = n - 1
    for i in range(n - 1, -1, -1):
        while k > i and cumulative[k] - cumulative[i] > POWER_SLOPE_WINDOW_M:
            k -= 1
        upper[i] = k
    for edge_index in range(n - 1):
        start = lower[edge_index]
        end = upper[edge_index + 1]
        if start == end:
            start = edge_index
            end = edge_index + 1
        if not (has_ele[start] and has_ele[end]):
            continue
        distance = cumulative[end] - cumulative[start]
        if distance <= 1.0:
            continue
        delta = float(points[end].ele) - float(points[start].ele)
        slopes[edge_index] = max(-POWER_SLOPE_MAX, min(POWER_SLOPE_MAX, delta / distance))
    return slopes


def momentary_speed_time_without_crossings(
    points,
    *,
    min_speed_kmh: float = MOMENTARY_MIN_SPEED_KMH,
    max_speed_kmh: float = MOMENTARY_MAX_SPEED_KMH,
    max_gap_s: float = MOMENTARY_MAX_GAP_S,
    bucket_kmh: float = MOMENTARY_SPEED_BUCKET_KMH,
    stop_speed_kmh: float = CROSSING_STOP_SPEED_KMH,
    stop_min_duration_s: float = CROSSING_STOP_MIN_DURATION_S,
    stop_max_wait_s: float = CROSSING_STOP_MAX_WAIT_S,
    resume_speed_kmh: float = CROSSING_RESUME_SPEED_KMH,
) -> tuple[dict[int, float], int, float, int]:
    """Momentary buckets excluding stops and approach/acceleration phases.

    A crossing stop is an interior run of edges at or below ``stop_speed_kmh``
    lasting ``stop_min_duration_s`` to ``stop_max_wait_s``. Around each stop,
    all consecutive edges slower than ``resume_speed_kmh`` before the stop and
    after it are excluded as well (rolling in, waiting and starting again).
    Returns ``(buckets, edge_count, excluded_histogram_seconds, stop_count)``.
    """
    edges = _track_edge_speeds(points, max_gap_s=max_gap_s)
    excluded, stop_count = _crossing_excluded_indices(
        edges,
        stop_speed_kmh=stop_speed_kmh,
        stop_min_duration_s=stop_min_duration_s,
        stop_max_wait_s=stop_max_wait_s,
        resume_speed_kmh=resume_speed_kmh,
    )
    raw, _ = _buckets_from_edges(
        edges,
        min_speed_kmh=min_speed_kmh,
        max_speed_kmh=max_speed_kmh,
        bucket_kmh=bucket_kmh,
    )
    clean, clean_edges = _buckets_from_edges(
        edges,
        min_speed_kmh=min_speed_kmh,
        max_speed_kmh=max_speed_kmh,
        bucket_kmh=bucket_kmh,
        excluded=excluded,
    )
    removed = max(0.0, sum(raw.values()) - sum(clean.values()))
    return clean, clean_edges, removed, stop_count

def is_solo_cospudener(row: dict) -> bool:
    return (
        float(row.get("speed_kmh") or 0.0) >= SOLO_MIN_SPEED_KMH
        and float(row.get("cospudener_near_km") or 0.0) >= COSPUDENER_MIN_NEAR_KM
    )


def extract_cospudener_laps(
    points,
    *,
    anchor_lat: float = COSPUDENER_BUSZUBRINGER_LAT,
    anchor_lon: float = COSPUDENER_BUSZUBRINGER_LON,
    anchor_radius_m: float = COSPUDENER_BUSZUBRINGER_RADIUS_M,
    center_lat: float = COSPUDENER_LAT,
    center_lon: float = COSPUDENER_LON,
    max_center_m: float = COSPUDENER_LAP_MAX_CENTER_M,
    min_km: float = COSPUDENER_LAP_MIN_KM,
    max_km: float = COSPUDENER_LAP_MAX_KM,
    min_speed_kmh: float = COSPUDENER_LAP_MIN_SPEED_KMH,
    max_speed_kmh: float = COSPUDENER_LAP_MAX_SPEED_KMH,
    min_center_fraction: float = COSPUDENER_LAP_MIN_CENTER_FRACTION,
    anchor_gap_s: float = COSPUDENER_ANCHOR_GAP_S,
) -> list[dict]:
    """Extract full lake laps between consecutive Buszubringer passages from GPX.

    Warm-up, cool-down and stops outside a lap do not affect the lap speed. A
    lap is the track slice between the closest points to the Strava-segment
    start/end anchor on consecutive visits to the north-shore bus feeder. This
    captures the full loop rather than cutting off the anchor radius. Plausibility
    filters keep only ~9.5–12 km loops that stay near the lake, visit all four
    quadrants around its centre, and move at bike speed.
    """
    laps: list[dict] = []
    for segment in split_track_segments(points):
        if len(segment) < 2:
            continue
        near_indices = [
            index
            for index, point in enumerate(segment)
            if point.time is not None
            and haversine_m(point.lat, point.lon, anchor_lat, anchor_lon)
            <= anchor_radius_m
        ]
        if len(near_indices) < 2:
            continue
        groups: list[list[int]] = []
        for index in near_indices:
            if not groups:
                groups.append([index])
                continue
            previous = segment[groups[-1][-1]]
            current = segment[index]
            gap_s = (current.time - previous.time).total_seconds()
            if gap_s > anchor_gap_s:
                groups.append([index])
            else:
                groups[-1].append(index)
        if len(groups) < 2:
            continue
        cumulative_m = [0.0]
        for first, second in zip(segment, segment[1:]):
            cumulative_m.append(
                cumulative_m[-1]
                + haversine_m(first.lat, first.lon, second.lat, second.lon)
            )
        for previous_group, next_group in zip(groups, groups[1:]):
            start_index = min(
                previous_group,
                key=lambda i: haversine_m(
                    segment[i].lat, segment[i].lon, anchor_lat, anchor_lon
                ),
            )
            end_index = min(
                next_group,
                key=lambda i: haversine_m(
                    segment[i].lat, segment[i].lon, anchor_lat, anchor_lon
                ),
            )
            if end_index <= start_index:
                continue
            start_point = segment[start_index]
            end_point = segment[end_index]
            if start_point.time is None or end_point.time is None:
                continue
            duration_s = (end_point.time - start_point.time).total_seconds()
            if duration_s <= 0:
                continue
            distance_km = (cumulative_m[end_index] - cumulative_m[start_index]) / 1000.0
            if not min_km <= distance_km <= max_km:
                continue
            speed_kmh = distance_km / (duration_s / 3600.0)
            if not min_speed_kmh <= speed_kmh <= max_speed_kmh:
                continue
            loop_points = segment[start_index : end_index + 1]
            near_center = sum(
                1
                for point in loop_points
                if haversine_m(point.lat, point.lon, center_lat, center_lon)
                <= max_center_m
            )
            if near_center / len(loop_points) < min_center_fraction:
                continue
            quadrants = {
                (point.lat >= center_lat, point.lon >= center_lon)
                for point in loop_points
            }
            if len(quadrants) < 4:
                continue
            total_angle = 0.0
            previous_angle = None
            for point in loop_points:
                angle = math.atan2(point.lat - center_lat, point.lon - center_lon)
                if previous_angle is not None:
                    delta = (angle - previous_angle + math.pi) % (2 * math.pi) - math.pi
                    total_angle += delta
                previous_angle = angle
            direction = "CCW" if total_angle > 0 else "CW"
            laps.append(
                {
                    "distance_km": distance_km,
                    "moving_time_s": duration_s,
                    "speed_kmh": speed_kmh,
                    "start": start_point.time.isoformat(),
                    "end": end_point.time.isoformat(),
                    "direction": direction,
                    "points": loop_points,
                }
            )
    return laps


def gear_speed_ranges(
    config: dict,
    cadence_min: float = COMFORT_CADENCE_MIN_RPM,
    cadence_max: float = COMFORT_CADENCE_MAX_RPM,
) -> list[dict]:
    """Return comfortable speed range for each gear in km/h."""
    chainring = float(config["chainring"])
    wheel_m = float(config["wheel_m"])
    ranges = []
    if config["kind"] == "internal":
        cog = float(config["cog"])
        for index, ratio in enumerate(config["ratios"], start=1):
            development = chainring / cog * float(ratio) * wheel_m
            ranges.append(
                {
                    "gear": f"Gang {index}",
                    "ratio": chainring / cog * float(ratio),
                    "development_m": development,
                    "min_kmh": development * cadence_min * 60.0 / 1000.0,
                    "max_kmh": development * cadence_max * 60.0 / 1000.0,
                    "direct": abs(float(ratio) - 1.0) < 1e-9,
                    "tooltip_gear": f"{int(chainring)}/{int(cog)} · Gang {index}",
                }
            )
    else:
        for cog in config["cogs"]:
            development = chainring / float(cog) * wheel_m
            ranges.append(
                {
                    "gear": f"{int(cog)}T",
                    "ratio": chainring / float(cog),
                    "development_m": development,
                    "min_kmh": development * cadence_min * 60.0 / 1000.0,
                    "max_kmh": development * cadence_max * 60.0 / 1000.0,
                    "tooltip_gear": f"{int(chainring)}/{int(cog)}",
                }
            )
    return sorted(ranges, key=lambda item: item["min_kmh"])


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for low, high in sorted(intervals):
        if not merged or low > merged[-1][1] + 1e-9:
            merged.append((low, high))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], high))
    return merged


def gap_intervals(merged: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return [
        (merged[index][1], merged[index + 1][0])
        for index in range(len(merged) - 1)
        if merged[index + 1][0] - merged[index][1] > 1e-9
    ]


def classify_speed(
    speed_kmh: float,
    merged: list[tuple[float, float]],
    overall_min: float,
    overall_max: float,
) -> str:
    for low, high in merged:
        if low - 1e-9 <= speed_kmh <= high + 1e-9:
            return "covered"
    if overall_min - 1e-9 <= speed_kmh <= overall_max + 1e-9:
        return "between"
    return "outside"


def coverage_stats(
    config: dict,
    speeds: list[float],
    weights: list[float] | None = None,
    cadence_min: float = COMFORT_CADENCE_MIN_RPM,
    cadence_max: float = COMFORT_CADENCE_MAX_RPM,
) -> dict:
    ranges = gear_speed_ranges(config, cadence_min, cadence_max)
    merged = merge_intervals(
        [(item["min_kmh"], item["max_kmh"]) for item in ranges]
    )
    gaps = gap_intervals(merged)
    overall_min = merged[0][0] if merged else 0.0
    overall_max = merged[-1][1] if merged else 0.0
    if weights is None:
        weights = [1.0] * len(speeds)
    counts = {"covered": 0.0, "between": 0.0, "outside": 0.0}
    for speed, weight in zip(speeds, weights):
        counts[classify_speed(speed, merged, overall_min, overall_max)] += float(weight)
    total = sum(weights)
    percentages = {
        key: (100.0 * value / total if total else 0.0)
        for key, value in counts.items()
    }
    return {
        "id": config["id"],
        "label": config["label"],
        "short_label": config["short_label"],
        "model_label": str(config["label"]).split(" · ", 1)[0],
        "bike_class": config["bike_class"],
        "ranges": ranges,
        "merged": merged,
        "gaps": gaps,
        "overall_min_kmh": overall_min,
        "overall_max_kmh": overall_max,
        "weighted": weights is not None and any(weight != 1.0 for weight in weights),
        "hours": total / 3600.0 if weights is not None else total,
        "n": total,
        "counts": counts,
        "percentages": percentages,
    }


def _row_speed_weights(row: dict) -> tuple[list[float], list[float]]:
    buckets = row.get("speed_buckets") or {}
    speeds = []
    weights = []
    for bucket, seconds in buckets.items():
        seconds = float(seconds)
        if seconds <= 0:
            continue
        speeds.append(int(bucket) * MOMENTARY_SPEED_BUCKET_KMH)
        weights.append(seconds)
    if speeds:
        return speeds, weights
    # Momentary/clean/power rows with no remaining edges contribute no time;
    # only tracks without usable GPX timestamps fall back to metrics average.
    if str(row.get("speed_source") or "").startswith("momentary"):
        return [], []
    seconds = float(row.get("moving_time_s") or 0.0) or 1.0
    return [float(row.get("speed_kmh") or 0.0)], [seconds]


def _assemble_speed_data(
    rows: list[dict],
    bike_config,
    *,
    x_max: float | None = None,
    generated_at: str | None = None,
    cadence_min_rpm: float = COMFORT_CADENCE_MIN_RPM,
    cadence_max_rpm: float = COMFORT_CADENCE_MAX_RPM,
) -> dict:
    row_weights = [(row, *_row_speed_weights(row)) for row in rows]
    all_speeds: list[float] = []
    all_weights: list[float] = []
    for _, speeds, weights in row_weights:
        all_speeds.extend(speeds)
        all_weights.extend(weights)
    all_stats = {
        config["id"]: coverage_stats(
            config, all_speeds, all_weights, cadence_min_rpm, cadence_max_rpm
        )
        for config in GEAR_CONFIGS
    }
    matching_stats = {}
    for config in GEAR_CONFIGS:
        match_bike = config.get("match_bike")
        match_class = config.get("match_bike_class") or (
            None if match_bike else config["bike_class"]
        )
        excluded = set(config.get("exclude_bikes", ()))
        class_speeds: list[float] = []
        class_weights: list[float] = []
        for row, speeds, weights in row_weights:
            if (
                (row["bike"] == match_bike if match_bike else row["bike_class"] == match_class)
                and row["bike"] not in excluded
            ):
                class_speeds.extend(speeds)
                class_weights.extend(weights)
        matching_stats[config["id"]] = coverage_stats(
            config, class_speeds, class_weights, cadence_min_rpm, cadence_max_rpm
        )
    if x_max is None:
        x_max = float(HISTOGRAM_X_MAX_KMH)
    bike_order = [*bike_config.bikes, "unknown"]
    bike_counts = Counter(row["bike"] for row in rows)
    fallback_rides = sum(
        1 for row in rows
        if str(row.get("speed_source") or "") == "metrics"
    )
    return {
        "rows": rows,
        "n": len(rows),
        "bikes": bike_counts,
        "bike_order": bike_order,
        "bike_names": {
            key: bike_config.bike_name(key) for key in bike_config.bikes
        },
        "x_max": x_max,
        "bin_width": 1.0,
        "all_coverage": all_stats,
        "matching_coverage": matching_stats,
        "momentary": True,
        "fallback_rides": fallback_rides,
        "generated_at": generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "cadence_min_rpm": cadence_min_rpm,
        "cadence_max_rpm": cadence_max_rpm,
        "assumptions": {
            "city_chainring": CITY_CHAINRING_TEETH,
            "city_wheel_m": RABENEICK_WHEEL_CIRCUMFERENCE_M,
            "gravel_chainring": GRAVEL_CHAINRING_TEETH,
            "gravel_wheel_m": ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
            "rabeneick_tire_mm": RABENEICK_TIRE_WIDTH_MM,
            "rabeneick_wheel_m": RABENEICK_WHEEL_CIRCUMFERENCE_M,
            "bbf_tire_mm": BBF_TIRE_WIDTH_MM,
            "bbf_wheel_m": BBF_WHEEL_CIRCUMFERENCE_M,
            "rose_current_tire_mm": ROSE_CURRENT_TIRE_WIDTH_MM,
            "rose_current_wheel_m": ROSE_CURRENT_WHEEL_CIRCUMFERENCE_M,
            "rose_32_nominal_tire_mm": ROSE_32_NOMINAL_TIRE_WIDTH_MM,
            "rose_32_real_tire_mm": ROSE_32_REAL_TIRE_WIDTH_MM,
            "rose_32_real_wheel_m": ROSE_32_REAL_WHEEL_CIRCUMFERENCE_M,
        },
    }


def _decimate_indices(points, spacing_m: float) -> list[int]:
    """Indices of points spaced roughly ``spacing_m`` apart, keeping last."""
    if len(points) <= 2:
        return list(range(len(points)))
    indices = [0]
    travelled = 0.0
    for index in range(1, len(points)):
        travelled += haversine_m(
            points[index - 1].lat,
            points[index - 1].lon,
            points[index].lat,
            points[index].lon,
        )
        if travelled >= spacing_m:
            indices.append(index)
            travelled = 0.0
    if indices[-1] != len(points) - 1:
        indices.append(len(points) - 1)
    return indices


def build_playback_samples(
    points, lap_speed_kmh: float, *, spacing_m: float = 30.0
) -> list[list[float]]:
    """Build compact [lat, lon, t_s, speed_kmh, cum_km] playback samples."""
    if not points:
        return []
    cumulative = [0.0]
    for first, second in zip(points, points[1:]):
        cumulative.append(
            cumulative[-1] + haversine_m(first.lat, first.lon, second.lat, second.lon)
        )
    start_time = points[0].time
    if start_time is None:
        return [
            [round(point.lat, 6), round(point.lon, 6), 0.0 * index,
             round(lap_speed_kmh, 2), round(cumulative[index] / 1000.0, 3)]
            for index, point in enumerate(points)
        ]
    samples = []
    for index in _decimate_indices(points, spacing_m):
        point = points[index]
        if point.time is None:
            continue
        low = max(0, index - 2)
        high = min(len(points) - 1, index + 2)
        speed = float(lap_speed_kmh)
        first_time = points[low].time
        last_time = points[high].time
        if first_time is not None and last_time is not None:
            dt = (last_time - first_time).total_seconds()
            dm = cumulative[high] - cumulative[low]
            if dt > 0 and dm > 0:
                speed = dm / dt * 3.6
        samples.append(
            [
                round(point.lat, 6),
                round(point.lon, 6),
                round((point.time - start_time).total_seconds(), 1),
                round(speed, 2),
                round(cumulative[index] / 1000.0, 3),
            ]
        )
    return samples


def collect_speed_data(root: str | Path) -> dict:
    root = Path(root)
    bike_config = load_bikes(root)
    activities_root = root / "activities"
    years = sorted(
        int(path.name)
        for path in activities_root.iterdir()
        if path.is_dir() and path.name.isdigit()
    ) if activities_root.is_dir() else []
    effective = effective_bike_map(root)
    rows = []
    clean_rows = []
    power_rows = []
    pending_power = []
    solo_rows = []
    map_laps = []
    crossing_removed_s = 0.0
    crossing_stops = 0
    power_surface_rides = 0
    power_elevation_rides = 0
    power_gpx_elevation_rides = 0
    power_dem_elevation_rides = 0
    power_removed_s = 0.0
    elevation_tile_cache: dict = {}
    for year in years:
        for activity in load_activities(root, year):
            metrics = activity.get("metrics") or {}
            distance = float(metrics.get("distance_km") or 0.0)
            moving = float(metrics.get("moving_time_s") or 0.0)
            speed = speed_from_metrics(distance, moving)
            if speed is None:
                continue
            assignment = effective.get(str(activity.get("id"))) or {}
            bike = str(assignment.get("bike") or activity.get("bike") or "unknown")
            bike_class = _bike_class(bike_config, bike) or "other"
            near_km = 0.0
            route_file = (activity.get("route") or {}).get("file")
            track_points = None
            if route_file:
                route_path = Path(route_file)
                if not route_path.is_absolute():
                    route_path = root / "activities" / str(year) / route_path
                if route_path.exists():
                    track_points = read_gpx(route_path)
                    if any(point.ele is not None for point in track_points):
                        power_gpx_elevation_rides += 1
                    track_points, used_dem = fill_missing_dem_elevations(
                        track_points, root, elevation_tile_cache
                    )
                    if used_dem:
                        power_dem_elevation_rides += 1
                    if distance >= min(
                        COSPUDENER_MIN_NEAR_KM, COSPUDENER_LAP_MIN_KM
                    ):
                        near_km = distance_within_radius_km(track_points)
            buckets: dict[int, float] = {}
            clean_buckets: dict[int, float] = {}
            power_edges: list[tuple[int, float, float]] = []
            if track_points is not None:
                edges = _track_edge_speeds(track_points)
                excluded, stops_count = _crossing_excluded_indices(edges)
                buckets, _ = _buckets_from_edges(
                    edges,
                    min_speed_kmh=MOMENTARY_MIN_SPEED_KMH,
                    max_speed_kmh=MOMENTARY_MAX_SPEED_KMH,
                    bucket_kmh=MOMENTARY_SPEED_BUCKET_KMH,
                )
                clean_buckets, _ = _buckets_from_edges(
                    edges,
                    min_speed_kmh=MOMENTARY_MIN_SPEED_KMH,
                    max_speed_kmh=MOMENTARY_MAX_SPEED_KMH,
                    bucket_kmh=MOMENTARY_SPEED_BUCKET_KMH,
                    excluded=excluded,
                )
                crossing_removed_s += max(
                    0.0, sum(buckets.values()) - sum(clean_buckets.values())
                )
                crossing_stops += stops_count

                activity_id = str(activity.get("id"))
                surface_profile = load_cached_surface_profile(root, year, activity_id)
                if surface_profile:
                    power_surface_rides += 1
                if any(point.ele is not None for point in track_points):
                    power_elevation_rides += 1
                cumulative = _track_cumulative_distances(track_points)
                total_m = cumulative[-1] if cumulative else 0.0
                slopes = _edge_slopes(track_points, cumulative)
                mass_kg = (
                    RIDER_MASS_KG
                    + BACKPACK_MASS_KG
                    + BIKE_MASS_KG.get(bike, DEFAULT_BIKE_MASS_KG)
                )
                cda_m2 = BIKE_CDA_M2.get(bike_class, DEFAULT_BIKE_CDA_M2)
                efficiency = BIKE_DRIVETRAIN_EFFICIENCY.get(
                    bike_class, DEFAULT_DRIVETRAIN_EFFICIENCY
                )
                for edge_index, edge in enumerate(edges):
                    if edge is None:
                        continue
                    edge_speed, edge_dt, edge_distance = edge
                    if edge_distance <= 0 or not (
                        MOMENTARY_MIN_SPEED_KMH
                        <= edge_speed
                        <= MOMENTARY_MAX_SPEED_KMH
                    ):
                        continue
                    if total_m > 0:
                        fraction = (
                            cumulative[edge_index] + cumulative[edge_index + 1]
                        ) / (2.0 * total_m)
                    else:
                        fraction = 0.0
                    crr = _surface_crr_at(surface_profile, fraction)
                    power_w = estimate_cycling_power_w(
                        edge_speed,
                        mass_kg=mass_kg,
                        cda_m2=cda_m2,
                        crr=crr,
                        slope=slopes[edge_index],
                        efficiency=efficiency,
                    )
                    if edge_index not in excluded:
                        bucket = int(round(edge_speed / MOMENTARY_SPEED_BUCKET_KMH))
                        power_edges.append((bucket, edge_dt, power_w))
            row = {
                "id": str(activity.get("id")),
                "date": local_start(activity).isoformat(),
                "source": str(activity.get("source") or ""),
                "bike": bike,
                "bike_class": bike_class,
                "estimated": bool(assignment.get("estimated")),
                "distance_km": distance,
                "moving_time_s": moving,
                "speed_kmh": round(speed, 3),
                "speed_buckets": buckets,
                "speed_source": "momentary" if buckets else "metrics",
                "cospudener_near_km": round(near_km, 3),
            }
            rows.append(row)
            clean_row = dict(row)
            clean_row["speed_buckets"] = clean_buckets
            clean_row["speed_source"] = (
                "momentary_clean" if buckets else row["speed_source"]
            )
            clean_rows.append(clean_row)
            pending_power.append((clean_row, power_edges))
            if track_points is not None and distance >= COSPUDENER_LAP_MIN_KM:
                bike_name = (
                    bike_config.bike_name(bike)
                    if bike in bike_config.bikes
                    else "Unbekannt"
                )
                for lap_index, lap in enumerate(
                    extract_cospudener_laps(track_points), start=1
                ):
                    lap_speed = float(lap["speed_kmh"])
                    lap_points = lap.get("points") or []
                    start_time = lap_points[0].time if lap_points else None
                    if start_time is not None:
                        local_dt = start_time.astimezone(LOCAL_TZ)
                        date_iso = local_dt.isoformat(timespec="seconds")
                        date_label = local_dt.strftime("%d.%m.%Y %H:%M")
                    else:
                        date_iso = str(lap["start"])
                        date_label = date_iso
                    lap_id = f"{row['id']}-lap{lap_index}"
                    map_laps.append(
                        {
                            "id": lap_id,
                            "activity_id": row["id"],
                            "lap_index": lap_index,
                            "date": date_iso,
                            "date_label": date_label,
                            "source": row["source"],
                            "name": str(activity.get("name") or ""),
                            "bike": bike,
                            "bike_key": bike,
                            "bike_name": bike_name,
                            "bike_class": bike_class,
                            "estimated": row["estimated"],
                            "distance_km": round(float(lap["distance_km"]), 3),
                            "duration_s": round(float(lap["moving_time_s"]), 1),
                            "speed_kmh": round(lap_speed, 3),
                            "direction": lap["direction"],
                            "samples": build_playback_samples(lap_points, lap_speed),
                        }
                    )
                    if lap_speed < SOLO_MIN_SPEED_KMH:
                        continue
                    lap_speed_buckets, _ = momentary_speed_time(lap_points)
                    solo_rows.append(
                        {
                            "id": lap_id,
                            "date": lap["start"],
                            "source": row["source"],
                            "bike": bike,
                            "bike_class": bike_class,
                            "estimated": row["estimated"],
                            "distance_km": round(float(lap["distance_km"]), 3),
                            "moving_time_s": round(float(lap["moving_time_s"]), 1),
                            "speed_kmh": round(lap_speed, 3),
                            "speed_buckets": lap_speed_buckets,
                            "speed_source": "momentary" if lap_speed_buckets else "metrics",
                            "cospudener_near_km": round(float(lap["distance_km"]), 3),
                            "direction": lap["direction"],
                            "lap_index": lap_index,
                            "activity_id": row["id"],
                            "name": str(activity.get("name") or ""),
                        }
                    )
    map_laps.sort(key=lambda item: item["date"], reverse=True)
    power_threshold_w = POWER_FILTER_THRESHOLD_W
    for clean_row, power_edges in pending_power:
        filtered: dict[int, float] = defaultdict(float)
        for bucket, edge_dt, power_w in power_edges:
            if power_w >= power_threshold_w:
                filtered[bucket] += edge_dt
            else:
                power_removed_s += edge_dt
        power_row = dict(clean_row)
        power_row["speed_buckets"] = dict(filtered)
        power_row["speed_source"] = (
            "momentary_power"
            if str(clean_row.get("speed_source") or "").startswith("momentary")
            else clean_row.get("speed_source")
        )
        power_rows.append(power_row)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    data = _assemble_speed_data(rows, bike_config, generated_at=generated_at)
    data["clean"] = _assemble_speed_data(
        clean_rows,
        bike_config,
        x_max=data["x_max"],
        generated_at=generated_at,
    )
    data["clean"]["fallback_rides"] = sum(
        1 for row in clean_rows
        if str(row.get("speed_source") or "") == "metrics"
    )
    data["clean"]["crossing_removed_hours"] = crossing_removed_s / 3600.0
    data["clean"]["crossing_stops"] = crossing_stops
    data["clean"]["filter"] = {
        "stop_speed_kmh": CROSSING_STOP_SPEED_KMH,
        "stop_min_duration_s": CROSSING_STOP_MIN_DURATION_S,
        "stop_max_wait_s": CROSSING_STOP_MAX_WAIT_S,
        "resume_speed_kmh": CROSSING_RESUME_SPEED_KMH,
    }
    data["power"] = _assemble_speed_data(
        power_rows,
        bike_config,
        x_max=data["x_max"],
        generated_at=generated_at,
    )
    data["power"]["fallback_rides"] = sum(
        1 for row in power_rows
        if str(row.get("speed_source") or "") == "metrics"
    )
    data["power"]["power_filter"] = {
        "threshold_w": round(power_threshold_w, 1),
        "threshold_reference_w": POWER_THRESHOLD_REFERENCE_W,
        "threshold_fraction": round(
            POWER_FILTER_THRESHOLD_W / POWER_THRESHOLD_REFERENCE_W, 4
        ),
        "removed_hours": power_removed_s / 3600.0,
        "crossing_removed_hours": crossing_removed_s / 3600.0,
        "rider_mass_kg": RIDER_MASS_KG,
        "backpack_mass_kg": BACKPACK_MASS_KG,
        "bike_mass_kg": dict(BIKE_MASS_KG),
        "default_bike_mass_kg": DEFAULT_BIKE_MASS_KG,
        "cda_m2": dict(BIKE_CDA_M2),
        "default_cda_m2": DEFAULT_BIKE_CDA_M2,
        "efficiency": dict(BIKE_DRIVETRAIN_EFFICIENCY),
        "default_efficiency": DEFAULT_DRIVETRAIN_EFFICIENCY,
        "surface_rides": power_surface_rides,
        "elevation_rides": power_elevation_rides,
        "gpx_elevation_rides": power_gpx_elevation_rides,
        "dem_elevation_rides": power_dem_elevation_rides,
    }
    data["power"]["filter"] = data["clean"]["filter"]
    data["solo"] = _assemble_speed_data(
        solo_rows,
        bike_config,
        x_max=data["x_max"],
        generated_at=generated_at,
    )
    data["solo"]["fallback_rides"] = sum(
        1 for row in solo_rows
        if str(row.get("speed_source") or "") == "metrics"
    )
    data["laps"] = data["solo"]
    data["map_laps"] = map_laps
    data["solo_filter"] = {
        "segment_id": COSPUDENER_SEGMENT_ID,
        "segment_name": COSPUDENER_SEGMENT_NAME,
        "segment_length_km": COSPUDENER_SEGMENT_LENGTH_KM,
        "anchor_lat": COSPUDENER_BUSZUBRINGER_LAT,
        "anchor_lon": COSPUDENER_BUSZUBRINGER_LON,
        "anchor_radius_m": COSPUDENER_BUSZUBRINGER_RADIUS_M,
        "center_lat": COSPUDENER_LAT,
        "center_lon": COSPUDENER_LON,
        "max_center_m": COSPUDENER_LAP_MAX_CENTER_M,
        "min_km": COSPUDENER_LAP_MIN_KM,
        "max_km": COSPUDENER_LAP_MAX_KM,
        "min_speed_kmh": SOLO_MIN_SPEED_KMH,
        "anchor_gap_s": COSPUDENER_ANCHOR_GAP_S,
    }
    return data

def build_histogram(data: dict) -> list[dict]:
    width = float(data["bin_width"])
    x_max = float(data["x_max"])
    bin_count = int(math.ceil(x_max / width))
    bins = []
    for index in range(bin_count):
        start = index * width
        end = min((index + 1) * width, x_max)
        bins.append(
            {
                "start": start,
                "end": end,
                "by_bike": defaultdict(float),
                "rides_by_bike": defaultdict(int),
                "total_hours": 0.0,
                "rides": 0,
            }
        )
    for row in data["rows"]:
        buckets = row.get("speed_buckets") or {}
        touch_hours: Counter[int] = Counter()
        if buckets:
            for bucket, seconds in buckets.items():
                speed = min(int(bucket) * MOMENTARY_SPEED_BUCKET_KMH, x_max - 1e-9)
                index = max(0, int(speed // width))
                if index >= len(bins):
                    index = len(bins) - 1
                touch_hours[index] += float(seconds) / 3600.0
        else:
            if str(row.get("speed_source") or "").startswith("momentary"):
                continue
            speed = min(float(row["speed_kmh"]), x_max - 1e-9)
            index = max(0, int(speed // width))
            if index >= len(bins):
                index = len(bins) - 1
            touch_hours[index] += float(row.get("moving_time_s") or 0.0) / 3600.0
        for index, hours in touch_hours.items():
            bins[index]["by_bike"][row["bike"]] += hours
            bins[index]["total_hours"] += hours
            bins[index]["rides_by_bike"][row["bike"]] += 1
            bins[index]["rides"] += 1
    return bins


def _fmt_num_de(value: float, decimals: int = 1) -> str:
    return f"{value:,.{decimals}f}".translate(str.maketrans({",": ".", ".": ","}))


def _fmt_pct_de(value: float) -> str:
    return f"{_fmt_num_de(value, 1)} %"


def _histogram_svg(data: dict, bins: list[dict]) -> str:
    width = 1040
    left = 218
    right = 24
    top = 22
    hist_height = 250
    row_height = 34
    row_gap = 8
    bottom_pad = 48
    plot_width = width - left - right
    x_max = float(data["x_max"])
    coverage = data["all_coverage"]
    configs = [coverage[item["id"]] for item in GEAR_CONFIGS]
    rows_top = top + hist_height + 56
    row_step = row_height + row_gap
    chart_bottom = rows_top + len(configs) * row_step - row_gap
    height = chart_bottom + bottom_pad

    def x_of(speed: float) -> float:
        return left + plot_width * max(0.0, min(speed, x_max)) / x_max

    max_hours = max((item["total_hours"] for item in bins), default=1.0) or 1.0
    target_step = max(max_hours / 5.0, 0.25)
    magnitude = 10.0 ** math.floor(math.log10(target_step))
    y_step = next(
        factor * magnitude
        for factor in (1.0, 2.0, 5.0, 10.0)
        if factor * magnitude >= target_step
    )
    y_max_hours = math.ceil(max_hours / y_step) * y_step
    y_tick_count = int(round(y_max_hours / y_step))
    hist_bottom = top + hist_height
    parts: list[str] = [
        f'<svg class="speed-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Histogramm der Momentangeschwindigkeit und Übersetzungsbereiche">',
        "<style>"
        ".speed-svg text{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;fill:#1c2430}"
        ".speed-svg .axis{font-size:11px;fill:#5b6675}"
        ".speed-svg .row-label{font-size:12px;font-weight:600}"
        ".speed-svg .grid{stroke:#e2e8ee;stroke-width:1}"
        "</style>",
    ]

    # Shared vertical grid, drawn behind everything.
    tick_step = 5.0 if x_max <= 60 else 10.0
    tick = 0.0
    while tick <= x_max + 1e-9:
        px = x_of(tick)
        parts.append(
            f'<line class="grid" x1="{px:.2f}" y1="{top}" x2="{px:.2f}" y2="{chart_bottom:.2f}"/>'
        )
        tick += tick_step

    # Histogram grid / y labels in hours of moving time.
    for tick_index in range(y_tick_count + 1):
        value = tick_index * y_step
        y = hist_bottom - (value / y_max_hours) * hist_height
        decimals = 0 if abs(value - round(value)) < 1e-9 else 1
        parts.append(
            f'<line class="grid" x1="{left}" y1="{y:.2f}" x2="{left + plot_width}" y2="{y:.2f}"/>'
        )
        parts.append(
            f'<text class="axis" x="{left - 8}" y="{y + 4:.2f}" text-anchor="end">'
            f'{_fmt_num_de(value, decimals)}</text>'
        )
    parts.append(
        f'<text class="axis" x="18" y="{top + hist_height / 2:.2f}" '
        f'transform="rotate(-90 18 {top + hist_height / 2:.2f})" text-anchor="middle">Stunden pro 1 km/h</text>'
    )

    # Stacked histogram bars by effective bike.
    bike_order = data["bike_order"]
    colors = BIKE_COLORS
    for item in bins:
        if item["total_hours"] <= 0:
            continue
        x0 = x_of(item["start"])
        x1 = x_of(item["end"])
        bar_width = max(1.0, x1 - x0 - 1.2)
        y_cursor = hist_bottom
        tooltip_parts = []
        for bike in [*bike_order, *sorted(set(item["by_bike"]) - set(bike_order))]:
            hours = item["by_bike"].get(bike, 0.0)
            if not hours:
                continue
            rides = item["rides_by_bike"].get(bike, 0)
            tooltip_parts.append(
                f"{data['bike_names'].get(bike, bike)}: {_fmt_num_de(hours, 1)} h "
                f"({rides} Fahrten)"
            )
            height_px = (hours / y_max_hours) * hist_height
            y = y_cursor - height_px
            parts.append(
                f'<rect x="{x0 + 0.6:.2f}" y="{y:.2f}" width="{bar_width:.2f}" '
                f'height="{height_px:.2f}" fill="{colors.get(bike, colors["unknown"])}">'
                f'<title>{_fmt_num_de(item["start"], 0)}–{_fmt_num_de(item["end"], 0)} km/h: '
                f'{_fmt_num_de(item["total_hours"], 1)} h Momentangeschwindigkeit '
                f'({item["rides"]} Fahrten berühren diesen Bin; {html.escape("; ".join(tooltip_parts))})</title></rect>'
            )
            y_cursor = y

    # Duplicate x-axis right under the histogram for easier reading.
    tick = 0.0
    while tick <= x_max + 1e-9:
        px = x_of(tick)
        parts.append(
            f'<text class="axis" x="{px:.2f}" y="{hist_bottom + 18:.2f}" '
            f'text-anchor="middle">{tick:g}</text>'
        )
        tick += tick_step
    parts.append(
        f'<text class="axis" x="{left + plot_width / 2:.2f}" y="{hist_bottom + 38:.2f}" '
        'text-anchor="middle">Geschwindigkeit (km/h)</text>'
    )

    # Gearing rows aligned to the same x-axis.
    for index, stats in enumerate(configs):
        row_y = rows_top + index * row_step
        short_label = next(
            item["short_label"] for item in GEAR_CONFIGS if item["id"] == stats["id"]
        )
        parts.append(
            f'<text class="row-label" x="{left - 10}" y="{row_y + row_height / 2 + 4:.2f}" '
            f'text-anchor="end">{html.escape(short_label)}</text>'
        )
        parts.append(
            f'<rect x="{left}" y="{row_y}" width="{plot_width}" height="{row_height}" '
            'rx="5" fill="#f4f6f8" stroke="#dfe4ea"/>'
        )
        for gap_low, gap_high in stats["gaps"]:
            gx0 = x_of(gap_low)
            gx1 = x_of(gap_high)
            if gx1 - gx0 < 0.5:
                continue
            parts.append(
                f'<rect x="{gx0:.2f}" y="{row_y + 1}" width="{gx1 - gx0:.2f}" '
                f'height="{row_height - 2}" fill="#d1495b" fill-opacity="0.22">'
                f'<title>Zwischen Gängen: {gap_low:.1f}–{gap_high:.1f} km/h</title></rect>'
            )
        band_color = (
            colors["rabeneick"] if stats["bike_class"] == "city" else colors["rose"]
        )
        for gear in stats["ranges"]:
            gx0 = x_of(gear["min_kmh"])
            gx1 = x_of(gear["max_kmh"])
            direct = bool(gear.get("direct"))
            fill_color = "#e8a317" if direct else band_color
            fill_opacity = "0.88" if direct else "0.42"
            stroke_opacity = "1" if direct else "0.75"
            stroke_width = "1.8" if direct else "0.7"
            direct_note = " · Direktgang (1:1, Planetensatz inaktiv)" if direct else ""
            parts.append(
                f'<rect x="{gx0:.2f}" y="{row_y + 4}" width="{max(1.0, gx1 - gx0):.2f}" '
                f'height="{row_height - 8}" rx="3" fill="{fill_color}" fill-opacity="{fill_opacity}" '
                f'stroke="{fill_color}" stroke-opacity="{stroke_opacity}" stroke-width="{stroke_width}">'
                f'<title>{html.escape(stats["model_label"])} {html.escape(gear.get("tooltip_gear") or gear["gear"])}: '
                f'{gear["min_kmh"]:.1f}–{gear["max_kmh"]:.1f} km/h bei '
                f'{data["cadence_min_rpm"]:g}–{data["cadence_max_rpm"]:g} rpm{direct_note}</title></rect>'
            )

    # Shared x-axis labels.
    tick = 0.0
    while tick <= x_max + 1e-9:
        px = x_of(tick)
        parts.append(
            f'<text class="axis" x="{px:.2f}" y="{chart_bottom + 20:.2f}" '
            f'text-anchor="middle">{tick:g}</text>'
        )
        tick += tick_step
    parts.append(
        f'<text class="axis" x="{left + plot_width / 2:.2f}" y="{height - 8}" '
        'text-anchor="middle">Geschwindigkeit (km/h)</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _render_dataset_sections(
    data: dict,
    *,
    histogram_title: str,
    description: str,
    table_title: str,
    unit: str = "Fahrten",
) -> str:
    bins = build_histogram(data)
    svg = _histogram_svg(data, bins)
    coverage = data["all_coverage"]
    matching = data["matching_coverage"]

    legend_items = []
    for bike in data["bike_order"]:
        count = data["bikes"].get(bike, 0)
        if not count:
            continue
        name = data["bike_names"].get(bike, bike)
        legend_items.append(
            f'<span class="legend-item"><i style="background:{BIKE_COLORS.get(bike, BIKE_COLORS["unknown"])}"></i>'
            f'{html.escape(str(name))} ({count})</span>'
        )
    legend_items.append(
        '<span class="legend-item"><i style="background:#e8a317"></i>Direktgang (1:1, Planetensatz inaktiv, beste Effizienz)</span>'
    )
    legend_html = "".join(legend_items)

    table_rows = []
    for config in GEAR_CONFIGS:
        stats = coverage[config["id"]]
        own = matching[config["id"]]
        own_text = (
            f'{_fmt_pct_de(own["percentages"]["covered"])} / '
            f'{_fmt_pct_de(own["percentages"]["between"])} '
            f'<small>({_fmt_num_de(own["hours"], 1)} h)</small>'
            if own["n"]
            else "—"
        )
        between_class = "warn" if stats["percentages"]["between"] >= 25 else ""
        direct = [gear["gear"] for gear in stats["ranges"] if gear.get("direct")]
        gears_text = str(len(stats["ranges"]))
        if direct:
            gears_text += f"<small>Direktgang: {html.escape(direct[0])}</small>"
        table_rows.append(
            "<tr>"
            f"<th scope=\"row\">{html.escape(stats['label'])}</th>"
            f"<td class=\"num\">{gears_text}</td>"
            f"<td class=\"num\">{_fmt_num_de(stats['overall_min_kmh'])}–"
            f"{_fmt_num_de(stats['overall_max_kmh'])} km/h</td>"
            f"<td class=\"num\">{_fmt_pct_de(stats['percentages']['covered'])}</td>"
            f"<td class=\"num {between_class}\">{_fmt_pct_de(stats['percentages']['between'])}"
            f"<small>{_fmt_num_de(stats['counts']['between'] / 3600.0, 1)} h von {_fmt_num_de(stats['hours'], 1)} h</small></td>"
            f"<td class=\"num\">{_fmt_pct_de(stats['percentages']['outside'])}</td>"
            f"<td class=\"num\">{own_text}</td>"
            "</tr>"
        )
    table_html = "\n".join(table_rows)

    best_between = min(
        (coverage[item["id"]] for item in GEAR_CONFIGS),
        key=lambda item: (item["percentages"]["between"], -item["percentages"]["covered"]),
        default=None,
    )
    best_text = ""
    if best_between:
        best_text = (
            f'Die wenigsten Zeitanteile liegen mit dieser Komfortannahme beim '
            f'{html.escape(best_between["label"])} zwischen zwei Gängen '
            f'({_fmt_pct_de(best_between["percentages"]["between"])}).'
        )
    cadence_min = f'{data["cadence_min_rpm"]:g}'
    cadence_max = f'{data["cadence_max_rpm"]:g}'
    return f"""  <section class="panel">
    <h2>{histogram_title}</h2>
    <p class="note">{description}</p>
    <div class="legend">{legend_html}</div>
    <div class="svg-wrap">
{svg}
    </div>
    <p class="note">Balken: Zeit in Stunden pro 1-km/h-Bin der Momentangeschwindigkeit aus
    GPX-Punktpaaren (≥ {MOMENTARY_MIN_SPEED_KMH:g} km/h, Lücken ≤ {MOMENTARY_MAX_GAP_S:g} s,
    Sprünge > {MOMENTARY_MAX_SPEED_KMH:g} km/h und Stillstand zählen nicht), gestapelt nach Fahrrad.
    Farbige Bänder in den Zeilen: Geschwindigkeitsbereich jedes Gangs bei
    {cadence_min}–{cadence_max} U/min. Rote Bereiche: dazwischen liegt keine Übersetzung in
    diesem Komfortbereich. Goldene Bänder: Direktgang.</p>
  </section>

  <section class="panel">
    <h2>{table_title}</h2>
    <p class="note">„Abgedeckt“ heißt: mindestens ein Gang erlaubt {cadence_min}–{cadence_max}
    U/min. „Zwischen Gängen“ heißt: die Geschwindigkeit liegt innerhalb des insgesamt
    möglichen Bereichs, aber in keiner Komfortzone. „Außerhalb“ heißt: schneller oder
    langsamer als der gesamte Komfortbereich. {best_text}</p>
    <div class="table-wrap">
    <table>
      <thead><tr>
        <th>Übersetzung</th><th>Gänge</th><th>Komfortbereich</th>
        <th>Abgedeckt</th><th>Zwischen Gängen</th><th>Außerhalb</th>
        <th>Passendes Rad: abgedeckt / zwischen</th>
      </tr></thead>
      <tbody>
{table_html}
      </tbody>
    </table>
    </div>
    <p class="note">Die Anteile sind zeitgewichtet nach Momentangeschwindigkeit; die letzte
    Spalte wertet nur Fahrten des passenden Rads aus (BBF Vaasa für Nexus 3, übrige
    Stadt-/Nexus-8-Räder für Nexus 8, Rose/Rennrad für GRX 820). Gold markierte Bänder sind
    der Direktgang (1:1, Planetensatz inaktiv, beste Effizienz).</p>
  </section>"""


def _load_segment_geometry(root: Path) -> dict:
    """Load the tracked segment geometry, with a repo-root fallback for tests."""
    candidates = [
        root / "data" / "cospudener-segment.json",
        Path(__file__).resolve().parents[2] / "data" / "cospudener-segment.json",
    ]
    for path in candidates:
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("points"):
                return payload
    return {
        "id": COSPUDENER_SEGMENT_ID,
        "name": COSPUDENER_SEGMENT_NAME,
        "length_km": COSPUDENER_SEGMENT_LENGTH_KM,
        "direction": "CCW",
        "start": {
            "lat": COSPUDENER_BUSZUBRINGER_LAT,
            "lon": COSPUDENER_BUSZUBRINGER_LON,
        },
        "points": [],
    }


def build_speed_map_payload(root: str | Path, data: dict) -> dict:
    root = Path(root)
    configs = []
    for config in GEAR_CONFIGS:
        ranges = gear_speed_ranges(
            config,
            float(data.get("cadence_min_rpm", COMFORT_CADENCE_MIN_RPM)),
            float(data.get("cadence_max_rpm", COMFORT_CADENCE_MAX_RPM)),
        )
        stats = coverage_stats(config, [])
        configs.append(
            {
                "id": config["id"],
                "label": config["label"],
                "short_label": config["short_label"],
                "model_label": str(config["label"]).split(" · ", 1)[0],
                "bike_class": config["bike_class"],
                "match_bike": config.get("match_bike"),
                "match_bike_class": config.get("match_bike_class"),
                "exclude_bikes": list(config.get("exclude_bikes", ())),
                "ranges": [
                    {
                        "gear": item["gear"],
                        "ratio": item["ratio"],
                        "development_m": item["development_m"],
                        "min_kmh": item["min_kmh"],
                        "max_kmh": item["max_kmh"],
                        "direct": bool(item.get("direct")),
                        "tooltip_gear": item.get("tooltip_gear") or item["gear"],
                    }
                    for item in ranges
                ],
                "merged": [list(item) for item in stats["merged"]],
                "gaps": [list(item) for item in stats["gaps"]],
            }
        )
    bike_names = dict(data.get("bike_names") or {})
    bike_names.setdefault("unknown", "Unbekannt")
    return {
        "generated_at": data.get("generated_at"),
        "cadence_min_rpm": data.get("cadence_min_rpm", COMFORT_CADENCE_MIN_RPM),
        "cadence_max_rpm": data.get("cadence_max_rpm", COMFORT_CADENCE_MAX_RPM),
        "segment": _load_segment_geometry(root),
        "bike_colors": BIKE_COLORS,
        "bike_names": bike_names,
        "configs": configs,
        "laps": data.get("map_laps") or [],
    }


def _render_map_panel(data: dict) -> str:
    laps = data.get("map_laps") or []
    options = []
    for lap in laps:
        label = (
            f"{lap['date_label']} · {lap['bike_name']} · "
            f"{_fmt_num_de(float(lap['speed_kmh']), 1)} km/h ({lap['direction']})"
        )
        options.append(
            f'<option value="{html.escape(str(lap["id"]))}">{html.escape(label)}</option>'
        )
    if not options:
        options.append('<option value="">Keine Runden mit GPX gefunden</option>')
    disabled = "" if laps else " disabled"
    return f"""
  <section class="panel" id="segment-map-panel">
    <h2>Cossi gegen Uhrzeiger proper — Runde auf der Karte abspielen</h2>
    <p class="note">Segment und vergangene See-Runden auf der Karte; mit Auswahl von Datum und
    Fahrrad, Abspielen und Live-Anzeige von Gang und Komfort (bei __CADENCE_MIN__–__CADENCE_MAX__ U/min).
    Die Geschwindigkeit ist die geglättete GPX-Geschwindigkeit entlang der Runde.</p>
    <div class="map-controls">
      <label>Runde <select id="lap-select"{disabled}>{''.join(options)}</select></label>
      <label>Tempo <select id="play-rate">
        <option value="1">1×</option>
        <option value="4">4×</option>
        <option value="8" selected>8×</option>
        <option value="16">16×</option>
        <option value="32">32×</option>
      </select></label>
      <button type="button" id="play-button" class="play-button"{disabled}>▶ Abspielen</button>
      <button type="button" id="lap-fullscreen-button" class="fullscreen-button">⛶ Vollbild</button>
    </div>
    <div class="map-grid">
      <div id="segment-map" class="segment-map" role="application" aria-label="Karte der Cospudener See Runde"></div>
      <div class="play-side">
        <div class="play-readout">
          <div><span>Zeit</span><strong id="play-time">–</strong></div>
          <div><span>Strecke</span><strong id="play-km">–</strong></div>
          <div><span>Tempo</span><strong id="play-speed">–</strong></div>
        </div>
        <input type="range" id="lap-progress" min="0" max="1" step="0.1" value="0"{disabled} aria-label="Fortschritt der Runde">
        <div id="gear-status" class="gear-status"></div>
      </div>
    </div>
    <p class="note" id="map-status">Kartendaten werden geladen …</p>
  </section>"""


def _render_race_map_panel(data: dict) -> str:
    laps = data.get("map_laps") or []
    disabled = "" if laps else " disabled"
    return f"""
  <section class="panel" id="cossi-race-panel">
    <h2>Cossi gegen Uhrzeiger proper — alle Runden im Rennen</h2>
    <p class="note">Dieselbe Karte, aber ohne Übersetzung: Alle {len(laps)} See-Runden
    starten gleichzeitig und werden als viele Punkte wie bei einem Rennen abgespielt.
    Rose Backroad in Violett-Tönen, Rabeneick in Blau, Dunkelblau und Schwarz.</p>
    <div class="map-controls">
      <label>Tempo <select id="race-rate">
        <option value="1">1×</option>
        <option value="4">4×</option>
        <option value="8">8×</option>
        <option value="16">16×</option>
        <option value="32" selected>32×</option>
        <option value="64">64×</option>
      </select></label>
      <button type="button" id="race-play-button" class="play-button"{disabled}>▶ Rennen starten</button>
      <button type="button" id="race-fullscreen-button" class="fullscreen-button">⛶ Vollbild</button>
    </div>
    <div class="map-grid">
      <div id="race-map" class="segment-map" role="application" aria-label="Karte aller Cospudener See Runden"></div>
      <div class="play-side">
        <div class="play-readout">
          <div><span>Zeit</span><strong id="race-time">–</strong></div>
          <div><span>Auf der Strecke</span><strong id="race-active">–</strong></div>
          <div><span>Im Ziel</span><strong id="race-finished">–</strong></div>
        </div>
        <input type="range" id="race-progress" min="0" max="1" step="0.1" value="0"{disabled} aria-label="Fortschritt des Rennens">
        <div class="race-legend">
          <span class="race-legend-item"><i class="race-swatch rose"></i>Rose Backroad (Violett-Töne)</span>
          <span class="race-legend-item"><i class="race-swatch rabeneick"></i>Rabeneick (Blau–Dunkelblau–Schwarz)</span>
        </div>
      </div>
    </div>
    <p class="note" id="race-status">Kartendaten werden geladen …</p>
  </section>"""


def render_speed_html(data: dict) -> str:
    assumptions = data["assumptions"]
    solo = data.get("laps") or data.get("solo") or data
    all_sections = _render_dataset_sections(
        data,
        histogram_title="Tempo-Histogramm und Gänge — alle Fahrten",
        description=(
            f"Zeitgewichtete Momentangeschwindigkeiten aus GPX-Punktpaaren für {data['n']} "
            "Fahrten, farbig nach Fahrradzuordnung inklusive der Schätzungen für unbekannte "
            "Fahrten. Darunter liegen die Komfort-Geschwindigkeitsbereiche der Übersetzungen "
            "auf derselben Achse. Rot markiert sind Lücken zwischen den Gängen. "
            f"Es zählen nur bewegte GPX-Abschnitte mit {MOMENTARY_MIN_SPEED_KMH:g}–"
            f"{MOMENTARY_MAX_SPEED_KMH:g} km/h, Zeitlücken ≤ {MOMENTARY_MAX_GAP_S:g} s; "
            f"Stillstand unter {MOMENTARY_MIN_SPEED_KMH:g} km/h und GPS-Sprünge über {MOMENTARY_MAX_SPEED_KMH:g} km/h werden ignoriert. "
            f"Für {data.get('fallback_rides', 0)} Fahrten ohne nutzbare GPX-Zeiten wird "
            "ersatzweise die Durchschnittsgeschwindigkeit aus den Aktivitätswerten verwendet."
        ),
        table_title="Wie oft zwischen den Gängen? — alle Fahrten",
    )
    clean = data.get("clean") or data
    clean_filter = clean.get("filter") or {}
    clean_description = (
        "Wie bei „alle Fahrten“, jedoch ohne Kreuzungsstopps samt Rollen zur Kreuzung "
        "und Anfahren danach: Als Stopp zählen zusammenhängende GPX-Abschnitte mit "
        f"höchstens {clean_filter.get('stop_speed_kmh', CROSSING_STOP_SPEED_KMH):g} km/h "
        f"über {clean_filter.get('stop_min_duration_s', CROSSING_STOP_MIN_DURATION_S):g}–"
        f"{clean_filter.get('stop_max_wait_s', CROSSING_STOP_MAX_WAIT_S):g} s im "
        "Fahrteninneren. Entfernt werden dieser Stopp sowie die unmittelbar davor und "
        "danach anschließenden Abschnitte unter "
        f"{clean_filter.get('resume_speed_kmh', CROSSING_RESUME_SPEED_KMH):g} km/h "
        "(Abbremsen/Rollen und Beschleunigen). Das entfernt "
        f"{_fmt_num_de(clean.get('crossing_removed_hours', 0.0), 1)} h an "
        f"{_fmt_num_de(clean.get('crossing_stops', 0), 0)} Stopps; es bleiben "
        f"{_fmt_num_de(clean['all_coverage']['grx-10-45']['hours'] if clean.get('all_coverage') else 0.0, 1)} h "
        "Momentangeschwindigkeit übrig. Längere Pausen über "
        f"{clean_filter.get('stop_max_wait_s', CROSSING_STOP_MAX_WAIT_S):g} s bleiben "
        "unberücksichtigt."
    )
    clean_sections = _render_dataset_sections(
        clean,
        histogram_title="Tempo-Histogramm und Gänge — ohne Kreuzungsstopps (inkl. Anfahren)",
        description=clean_description,
        table_title="Wie oft zwischen den Gängen? — ohne Kreuzungsstopps",
    )
    power = data.get("power") or clean
    power_filter = power.get("power_filter") or {}
    mass_total_city = (
        power_filter.get("rider_mass_kg", RIDER_MASS_KG)
        + power_filter.get("backpack_mass_kg", BACKPACK_MASS_KG)
        + power_filter.get("bike_mass_kg", BIKE_MASS_KG).get("rabeneick", 17.0)
    )
    mass_total_rose = (
        power_filter.get("rider_mass_kg", RIDER_MASS_KG)
        + power_filter.get("backpack_mass_kg", BACKPACK_MASS_KG)
        + power_filter.get("bike_mass_kg", BIKE_MASS_KG).get("rose", 10.0)
    )
    power_description = (
        "Vierte Variante: geschätzte Leistung aus Rollwiderstand (Reifen/Untergrund), "
        "Luftwiderstand und Steigung/Gefälle; Abschnitte unter "
        f"{_fmt_num_de(power_filter.get('threshold_w', POWER_FILTER_THRESHOLD_W), 0)} W "
        f"(≈ {_fmt_pct_de(100.0 * power_filter.get('threshold_fraction', POWER_FILTER_THRESHOLD_W / POWER_THRESHOLD_REFERENCE_W))} "
        f"einer angenommenen {_fmt_num_de(power_filter.get('threshold_reference_w', POWER_THRESHOLD_REFERENCE_W), 0)} W "
        "Schwellenleistung) werden entfernt. Angenommen: Fahrer "
        f"{_fmt_num_de(power_filter.get('rider_mass_kg', RIDER_MASS_KG), 0)} kg + "
        f"Rucksack {_fmt_num_de(power_filter.get('backpack_mass_kg', BACKPACK_MASS_KG), 0)} kg "
        f"+ Rad (Rabeneick 17 kg, BBF 15 kg, Rose 10 kg; gesamt {_fmt_num_de(mass_total_city, 0)} "
        f"bzw. {_fmt_num_de(mass_total_rose, 0)} kg), Luftwiderstand cW·A 0,50 m² (Stadt) "
        "bzw. 0,36 m² (Rose), Wirkungsgrad "
        f"{_fmt_num_de(100.0 * power_filter.get('efficiency', {}).get('city', CITY_DRIVETRAIN_EFFICIENCY), 0)} % "
        "(City/Nabenschaltung) bzw. "
        f"{_fmt_num_de(100.0 * power_filter.get('efficiency', {}).get('rose', ROSE_DRIVETRAIN_EFFICIENCY), 0)} % "
        "(Rose/Kettenschaltung, beide gewachst). Untergrund aus gecachten Valhalla-"
        f"Oberflächen ({power_filter.get('surface_rides', 0)} Fahrten mit Cache, sonst "
        "Asphalt), Steigung aus GPX-Höhen bzw. lokal gecachten SRTM/Skadi-HGT-"
        f"Kacheln (work/elevation; {power_filter.get('dem_elevation_rides', 0)} Fahrten "
        "ohne GPX-Höhen ergänzt), geglättet über ±"
        f"{POWER_SLOPE_WINDOW_M:g} m "
        f"({power_filter.get('elevation_rides', 0)} Fahrten mit Höhen, sonst flach). "
        "Die feste Schwelle liegt bei "
        f"{_fmt_num_de(power_filter.get('threshold_w', POWER_FILTER_THRESHOLD_W), 0)} W "
        f"(≈ {_fmt_num_de(100.0 * power_filter.get('threshold_fraction', POWER_FILTER_THRESHOLD_W / POWER_THRESHOLD_REFERENCE_W), 0)} % "
        f"von {_fmt_num_de(power_filter.get('threshold_reference_w', POWER_THRESHOLD_REFERENCE_W), 0)} W "
        "Schwellenleistung). Zusätzlich gelten die Kreuzungsstopp-Regeln der vorherigen "
        "Variante; entfernt "
        f"werden {_fmt_num_de(power_filter.get('removed_hours', 0.0), 1)} h, es bleiben "
        f"{_fmt_num_de(power['all_coverage']['grx-10-45']['hours'] if power.get('all_coverage') else 0.0, 1)} h."
    )
    power_sections = _render_dataset_sections(
        power,
        histogram_title=(
            "Tempo-Histogramm und Gänge — Leistungsschätzung "
            f"(≥ {_fmt_num_de(power_filter.get('threshold_w', POWER_FILTER_THRESHOLD_W), 0)} W Leistung)"
        ),
        description=power_description,
        table_title="Wie oft zwischen den Gängen? — Leistungsfilter",
    )
    solo_filter = data.get("solo_filter") or {}
    solo_description = (
        f"Zur Wiederholung nur die vollständigen Cospudener-See-Runden aus GPX, "
        f"ausgerichtet am Start-/Endpunkt des Strava-Segments "
        f"„{html.escape(str(solo_filter.get('segment_name', COSPUDENER_SEGMENT_NAME)))}“ "
        f"({html.escape(str(solo_filter.get('segment_id', COSPUDENER_SEGMENT_ID)))}, "
        f"nominell {solo_filter.get('segment_length_km', COSPUDENER_SEGMENT_LENGTH_KM):.3f} km, "
        f"gegen den Uhrzeigersinn): {solo['n']} Runden mit Rundendurchschnitt ≥ "
        f"{solo_filter.get('min_speed_kmh', SOLO_MIN_SPEED_KMH):g} km/h zwischen "
        f"aufeinanderfolgenden Passagen am nächsten Punkt zum Segment-Start "
        f"({solo_filter.get('anchor_lat', COSPUDENER_BUSZUBRINGER_LAT):.5f}, "
        f"{solo_filter.get('anchor_lon', COSPUDENER_BUSZUBRINGER_LON):.5f}, "
        f"{solo_filter.get('anchor_radius_m', COSPUDENER_BUSZUBRINGER_RADIUS_M):g} m Radius). "
        f"Warm-up, Cool-down und Pausen außerhalb der Runde zählen nicht; akzeptiert werden "
        f"{solo_filter.get('min_km', COSPUDENER_LAP_MIN_KM):g}–"
        f"{solo_filter.get('max_km', COSPUDENER_LAP_MAX_KM):g} km Runden nahe dem See "
        f"({solo_filter.get('center_lat', COSPUDENER_LAT):.4f}, "
        f"{solo_filter.get('center_lon', COSPUDENER_LON):.4f}). Die Zeiten stammen aus "
        "der Aktivitätsaufzeichnung; es ist kein direkter Strava-Segment-Effort. "
        "Histogramm und Abdeckung verwenden auch hier die Momentangeschwindigkeit aus den "
        "GPX-Punktpaaren der jeweiligen Runde."
    )
    solo_title = (
        f"Cossi gegen Uhrzeiger proper (Ø ≥ {solo_filter.get('min_speed_kmh', SOLO_MIN_SPEED_KMH):g} km/h)"
    )
    solo_sections = _render_dataset_sections(
        solo,
        histogram_title=f"{solo_title} — Tempo-Histogramm und Gänge",
        description=solo_description,
        table_title=f"{solo_title} — Wie oft zwischen den Gängen?",
        unit="Runden",
    )

    map_panel = _render_map_panel(data)
    race_panel = _render_race_map_panel(data)

    template = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Geschwindigkeit &amp; Übersetzung — Konrad Fahrrad Leipzig</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
:root { color-scheme: light; --bg:#f6f7f9; --card:#fff; --ink:#1c2430; --muted:#5b6675; --line:#dfe4ea; --accent:#2e6f95; --warn:#b23a48; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.55; }
main { max-width: 1120px; margin:0 auto; padding: 24px 20px 64px; }
.topbar { display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center; margin-bottom:18px; font-size:.9rem; }
.topbar a { color:var(--accent); text-decoration:none; }
.topbar a:hover { text-decoration:underline; }
h1 { margin:0 0 8px; font-size:clamp(1.8rem,4vw,2.6rem); line-height:1.15; }
.lead { color:var(--muted); font-size:1.05rem; margin:0 0 24px; max-width:820px; }
.panel { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px 22px; margin-top:22px; box-shadow:0 1px 2px rgba(0,0,0,.04); }
h2 { font-size:1.25rem; margin:0 0 10px; }
.legend { display:flex; flex-wrap:wrap; gap:8px 16px; font-size:.86rem; color:var(--muted); margin-bottom:8px; }
.legend-item { display:inline-flex; align-items:center; gap:6px; }
.legend-item i { width:12px; height:12px; border-radius:3px; display:inline-block; }
.svg-wrap { overflow-x:auto; }
.speed-svg { width:100%; min-width:760px; height:auto; display:block; }
table { border-collapse:collapse; width:100%; font-size:.9rem; }
th, td { border-bottom:1px solid var(--line); padding:8px 10px; text-align:left; vertical-align:top; }
thead th { background:#eef2f6; border-top:1px solid var(--line); }
td.num { white-space:nowrap; font-variant-numeric:tabular-nums; }
td small { display:block; color:var(--muted); font-size:.78rem; }
td.warn { color:var(--warn); font-weight:700; }
.table-wrap { overflow-x:auto; }
ul { margin:8px 0 0; padding-left:20px; }
li { margin:4px 0; }
.note { color:var(--muted); font-size:.86rem; margin:10px 0 0; }
.ok { color:#2e7d4f; font-weight:600; }
footer { margin-top:34px; color:var(--muted); font-size:.8rem; }
.map-controls { display:flex; flex-wrap:wrap; gap:10px 16px; align-items:end; margin:10px 0 12px; font-size:.88rem; }
.map-controls label { display:flex; flex-direction:column; gap:4px; color:var(--muted); }
.map-controls select { min-width:180px; max-width:100%; padding:6px 8px; border:1px solid var(--line); border-radius:8px; background:#fff; color:var(--ink); font:inherit; }
.map-controls label:first-child select { min-width:300px; }
.play-button { padding:8px 16px; border:0; border-radius:8px; background:var(--accent); color:#fff; font:inherit; font-weight:600; cursor:pointer; }
.play-button:disabled { opacity:.5; cursor:default; }
.fullscreen-button { padding:8px 14px; border:1px solid var(--line); border-radius:8px; background:#fff; color:var(--ink); font:inherit; font-weight:600; cursor:pointer; }
.fullscreen-button:hover { border-color:var(--accent); }
section.panel:fullscreen { width:100vw; height:100vh; margin:0; border:0; border-radius:0; padding:18px 22px; box-sizing:border-box; display:flex; flex-direction:column; overflow:auto; }
section.panel:fullscreen .map-grid { flex:1; min-height:0; grid-template-columns:minmax(0,1fr) minmax(280px,340px); }
section.panel:fullscreen .segment-map { height:100%; min-height:0; }
.map-grid { display:grid; grid-template-columns:minmax(0,1.45fr) minmax(260px,1fr); gap:14px; }
.segment-map { height:380px; border:1px solid var(--line); border-radius:10px; overflow:hidden; background:#eaf0f4; }
.play-side { display:flex; flex-direction:column; gap:10px; }
.play-readout { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; }
.play-readout > div { background:#f4f6f8; border:1px solid var(--line); border-radius:8px; padding:8px 10px; }
.play-readout span { display:block; color:var(--muted); font-size:.75rem; }
.play-readout strong { font-variant-numeric:tabular-nums; font-size:.98rem; }
#lap-progress { width:100%; accent-color:var(--accent); }
.gear-status { display:flex; flex-direction:column; gap:6px; }
.gear-heading { color:var(--muted); font-size:.8rem; font-weight:600; }
.gear-row { display:flex; flex-direction:column; gap:2px; padding:6px 8px; border:1px solid var(--line); border-radius:8px; background:#fff; }
.gear-label { font-size:.78rem; color:var(--muted); }
.gear-badge { font-size:.84rem; font-weight:600; }
.gear-badge.covered { color:#1e6b43; }
.gear-badge.between { color:#9a6700; }
.gear-badge.outside { color:var(--warn); }
.race-legend { display:flex; flex-wrap:wrap; gap:8px 16px; font-size:.82rem; color:var(--muted); }
.race-legend-item { display:inline-flex; align-items:center; gap:6px; }
.race-swatch { width:74px; height:10px; border-radius:6px; display:inline-block; border:1px solid rgba(0,0,0,.12); }
.race-swatch.rose { background:linear-gradient(90deg,#d8b4fe,#9333ea,#4c1d95); }
.race-swatch.rabeneick { background:linear-gradient(90deg,#3b82f6,#1e3a8a,#000000); }
@media (max-width:820px) { .map-grid { grid-template-columns:1fr; } }
@media (max-width:620px) { .panel { padding:16px; } }
</style>
</head>
<body>
<main>
  <nav class="topbar">
    <a href="index.html">← Übersicht &amp; Berichte</a>
    <a href="map.html">Interaktive Heatmap</a>
    <a href="report.html?path=reports/2026.md">Bericht 2026</a>
  </nav>
  <h1>Geschwindigkeit &amp; Übersetzung</h1>
  <p class="lead">Zeitgewichtete Momentangeschwindigkeiten aus GPX-Punktpaaren für __N__
  Fahrten, farbig nach Fahrradzuordnung inklusive der Schätzungen für unbekannte Fahrten.
  Darunter liegen die Komfort-Geschwindigkeitsbereiche der Übersetzungen auf derselben
  Achse. Rot markiert sind Lücken zwischen den Gängen. Zwischen „alle Fahrten“ und der
  Cossi-Auswertung folgen eine Variante ohne Kreuzungsstopps samt Rollen und Anfahren sowie
  eine vierte Auswertung mit geschätzter Leistung (Abschnitte unter 50 W, also ≈ 25 %
  einer angenommenen 200-W-Schwellenleistung, werden entfernt); danach dieselbe Auswertung
  nur für die Runden auf der
  Strava-Route „Cossi gegen Uhrzeiger proper“ (Rundenschnitt ≥ __SOLO_SPEED__ km/h, ohne
  Warm-up/Cool-down).</p>

__SECTIONS__

  <section class="panel">
    <h2>Annahmen &amp; Methode</h2>
    <ul>
      <li>Stadt-/Nexus-8-Räder (Rabeneick): Shimano Nexus 8 (Übersetzungen 0,527 bis 1,615),
      Kettenblatt __CITY_CHAINRING__ Zähne (bestätigt), 16- bzw. 18-Zähne-Ritzel hinten,
      47 mm Reifen. Reifenumfang __RABENEICK_WHEEL__ m aus Felgenmaulweite 622 mm + 2 × 47 mm.</li>
      <li>BBF Vaasa: Shimano Nexus 3 (Übersetzungen 0,733 bis 1,364), Kettenblatt
      __CITY_CHAINRING__ Zähne (bestätigt), 18-Zähne-Ritzel hinten, 40 mm Reifen.
      Reifenumfang __BBF_WHEEL__ m. Der Direktgang (1:1) ist bei Nexus 3 Gang 2 und
      bei Nexus 8 Gang 5; dort ist der Planetensatz inaktiv und die Effizienz am besten.</li>
      <li>Rose: Shimano GRX 820, Kettenblatt 40 Zähne. Aktuell 10–45 mit 44 mm Reifen,
      Reifenumfang __ROSE_CURRENT_WHEEL__ m. Die Kassetten 11–30 und 11–34 werden mit
      32 mm nominalen Reifen kalkuliert, die sich voraussichtlich auf etwa 35 mm real
      ausdehnen; dafür gilt der effektive Reifenumfang __ROSE_32_REAL_WHEEL__ m.
      Reifenumfang jeweils aus Felgenmaulweite 622 mm + 2 × Reifenbreite.</li>
      <li>Geschwindigkeit = Entwicklung × Trittfrequenz × 60 / 1000; Entwicklung =
      Kettenblatt/Ritzel × Übersetzung × Reifenumfang.</li>
      <li>Komfortbereich __CADENCE_MIN__–__CADENCE_MAX__ U/min ist eine Annahme zur
      Vergleichbarkeit, keine gemessene Trittfrequenz. Die Histogramme und Abdeckung zählen
      Momentangeschwindigkeiten aus GPX-Punktpaaren, zeitgewichtet in Stunden, nicht
      Fahrtdurchschnitte. Berücksichtigt werden bewegte Abschnitte mit
      __MOMENTARY_MIN__–__MOMENTARY_MAX__ km/h und Zeitlücken ≤ __MOMENTARY_GAP__ s;
      Stillstand unter __MOMENTARY_MIN__ km/h und GPS-Sprünge über __MOMENTARY_MAX__ km/h
      werden ausgelassen. Steigungen, Wind und Rollen beeinflussen die tatsächliche
      Trittfrequenz.</li>
      <li>„Ohne Kreuzungsstopps“ filtert Stopps mit höchstens __CROSSING_STOP_SPEED__ km/h
      über __CROSSING_STOP_MIN__–__CROSSING_STOP_MAX__ s sowie die direkt davor und danach
      anschließenden Abschnitte unter __CROSSING_RESUME__ km/h (Rollen/Abbremsen und
      Anfahren) aus den GPX-Punktpaaren heraus; die übrigen Abschnitte werden wie bei
      „alle Fahrten“ gezählt.</li>
      <li>„Leistungsschätzung“ entfernt zusätzlich alle GPX-Abschnitte, deren geschätzte
      Leistung unter __POWER_THRESHOLD_W__ W liegt (≈ __POWER_FRACTION__ % einer
      angenommenen Schwellenleistung von __POWER_REFERENCE_W__ W). Schätzung: Rollwiderstand
      je Untergrund (Valhalla-Cache, sonst
      Asphalt), Luftwiderstand (cW·A 0,50 m² Stadt / 0,36 m² Rose), Steigung aus
      GPX- bzw. SRTM/Skadi-Höhen (±100-m-Fenster, sonst flach) und Gewicht (Fahrer mit Kleidung 81 kg + Rucksack 5 kg +
      Rad: Rabeneick 17 kg, BBF 15 kg, Rose 10 kg), Wirkungsgrad __CITY_EFFICIENCY__ %
      (City/Nabenschaltung, alt) bzw. __ROSE_EFFICIENCY__ % (Rose/Kettenschaltung, neu),
      beide mit Wachs, ohne Beschleunigungsanteil; Bergab/Rollen ergibt 0 W.</li>
      <li>Cospudener See: vollständige Runden aus GPX zwischen aufeinanderfolgenden
      Passagen am Start-/Endpunkt des Strava-Segments „__SEGMENT_NAME__“
      (ID __SEGMENT_ID__, nominell __SEGMENT_LENGTH__ km, gegen den Uhrzeigersinn):
      bester Treffer im Umkreis von __ANCHOR_RADIUS__ m um
      (__ANCHOR_LAT__, __ANCHOR_LON__); Rundendistanz __MIN_KM__–__MAX_KM__ km,
      überwiegend innerhalb von __MAX_CENTER_KM__ km um den Seemittelpunkt
      (__CENTER_LAT__, __CENTER_LON__), alle vier Quadranten besucht und
      Rundenschnitt ≥ __SOLO_SPEED__ km/h. Warm-up, Cool-down und Pausen außerhalb der
      Runde gehen nicht in die Rundengeschwindigkeit ein. Die Zeiten stammen aus der
      Aktivitätsaufzeichnung, kein direkter Strava-Segment-Effort.</li>
      <li>Unbekannte Fahrten werden für die Statistik geschätzt: Strava mit Standardrad
      (Rose), außer der Klassifikator erkennt deutlich ein Stadtrad; Google-Timeline-Fahrten
      nach Klassifikator. Kuratierte Aktivitätsdateien bleiben unverändert.</li>
    </ul>
  </section>
  <footer>Erzeugt am __GENERATED__ aus dem privaten Fahrradarchiv.</footer>
</main>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
(function () {
  const select = document.getElementById('lap-select');
  const playButton = document.getElementById('play-button');
  const rateSelect = document.getElementById('play-rate');
  const progress = document.getElementById('lap-progress');
  const timeEl = document.getElementById('play-time');
  const kmEl = document.getElementById('play-km');
  const speedEl = document.getElementById('play-speed');
  const gearEl = document.getElementById('gear-status');
  const statusEl = document.getElementById('map-status');
  const fullscreenButton = document.getElementById('lap-fullscreen-button');
  const panel = document.getElementById('segment-map-panel');
  if (!select || !playButton) return;
  const fmt = (value, digits) => Number(value).toLocaleString('de-DE', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  let payload = null;
  let map = null;
  let lapLayer = null;
  let marker = null;
  let currentLap = null;
  let samples = [];
  let elapsed = 0;
  let playing = false;
  let lastFrame = 0;

  function ensureMap(segment) {
    if (map || typeof L === 'undefined') return;
    map = L.map('segment-map', {preferCanvas: true});
    map.setView([51.28587, 12.345782], 13);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap-Mitwirkende'
    }).addTo(map);
    const points = (segment && segment.points) || [];
    if (points.length > 1) {
      const segmentLayer = L.polyline(points, {color: '#2e6f95', weight: 5, opacity: 0.65, dashArray: '8 7'}).addTo(map);
      map.fitBounds(segmentLayer.getBounds(), {padding: [16, 16]});
    }
  }
  function stopPlayback() { playing = false; playButton.textContent = '▶ Abspielen'; }
  function duration() {
    if (!currentLap) return 0;
    if (currentLap.duration_s) return Number(currentLap.duration_s);
    return samples.length ? Number(samples[samples.length - 1][2]) : 0;
  }
  function formatTime(seconds) {
    const total = Math.max(0, Math.round(seconds));
    const minutes = Math.floor(total / 60);
    return minutes + ':' + String(total % 60).padStart(2, '0');
  }
  function matchingConfigs(lap) {
    if (!payload || !payload.configs) return [];
    const all = payload.configs;
    if (!lap || !lap.bike || lap.bike === 'unknown') return all;
    const exact = all.filter(cfg => cfg.match_bike && lap.bike === cfg.match_bike);
    if (exact.length) return exact;
    const byClass = all.filter(cfg => !cfg.match_bike && cfg.match_bike_class === lap.bike_class && !(cfg.exclude_bikes || []).includes(lap.bike));
    if (byClass.length) return byClass;
    return all.filter(cfg => cfg.bike_class === lap.bike_class);
  }
  function updateGear(speed, lap) {
    if (!gearEl) return;
    gearEl.innerHTML = '';
    if (!payload || !payload.configs) return;
    const configs = matchingConfigs(lap);
    const heading = document.createElement('div');
    heading.className = 'gear-heading';
    heading.textContent = (lap.bike === 'unknown' ? 'Fahrrad unbekannt – alle Übersetzungen' : 'Übersetzung für ' + lap.bike_name) + ' bei ' + fmt(speed, 1) + ' km/h';
    gearEl.appendChild(heading);
    configs.forEach(cfg => {
      const ranges = cfg.ranges || [];
      const gear = ranges.find(item => speed >= item.min_kmh - 1e-9 && speed <= item.max_kmh + 1e-9);
      let cls = 'covered';
      let text = '';
      if (gear) {
        const cadence = speed * 1000 / (gear.development_m * 60);
        const direct = gear.direct ? ' · Direktgang (1:1)' : '';
        text = 'komfortabel (80–90 U/min): ' + gear.gear + direct + ' · ' + fmt(cadence, 0) + ' U/min';
      } else if (ranges.length) {
        const distance = item => {
          if (speed < item.min_kmh) return item.min_kmh - speed;
          if (speed > item.max_kmh) return speed - item.max_kmh;
          return 0;
        };
        const nearest = ranges.slice().sort((a, b) => distance(a) - distance(b))[0];
        const inMerged = (cfg.merged || []).some(pair => speed >= pair[0] - 1e-9 && speed <= pair[1] + 1e-9);
        cls = inMerged ? 'between' : 'outside';
        const direction = speed < nearest.min_kmh ? 'zu langsam' : 'zu schnell';
        const cadence = speed * 1000 / (nearest.development_m * 60);
        text = (inMerged ? 'zwischen den Gängen' : 'außerhalb des Gangbereichs') + ': ' + direction + ' für ' + nearest.gear + ' · ' + fmt(cadence, 0) + ' U/min';
      } else {
        cls = 'outside';
        text = 'kein Gang';
      }
      const row = document.createElement('div');
      row.className = 'gear-row';
      const label = document.createElement('span');
      label.className = 'gear-label';
      label.textContent = cfg.short_label;
      const badge = document.createElement('span');
      badge.className = 'gear-badge ' + cls;
      badge.textContent = text;
      row.appendChild(label);
      row.appendChild(badge);
      gearEl.appendChild(row);
    });
  }
  function updateAt(time) {
    if (!currentLap || !samples.length) return;
    const total = duration();
    elapsed = Math.max(0, Math.min(time, total));
    let index = 0;
    while (index < samples.length - 2 && samples[index + 1][2] <= elapsed) index++;
    const first = samples[index];
    const second = samples[Math.min(index + 1, samples.length - 1)];
    const span = second[2] - first[2];
    const fraction = span > 0 ? Math.max(0, Math.min(1, (elapsed - first[2]) / span)) : 0;
    const lat = first[0] + (second[0] - first[0]) * fraction;
    const lon = first[1] + (second[1] - first[1]) * fraction;
    const speed = first[3] + (second[3] - first[3]) * fraction;
    const km = first[4] + (second[4] - first[4]) * fraction;
    if (marker) marker.setLatLng([lat, lon]);
    if (timeEl) timeEl.textContent = formatTime(elapsed);
    if (kmEl) kmEl.textContent = fmt(km, 2) + ' km';
    if (speedEl) speedEl.textContent = fmt(speed, 1) + ' km/h';
    if (progress) progress.value = String(elapsed);
    updateGear(speed, currentLap);
  }
  function selectLap(id) {
    stopPlayback();
    currentLap = ((payload && payload.laps) || []).find(lap => lap.id === id) || null;
    samples = currentLap && currentLap.samples ? currentLap.samples : [];
    if (lapLayer && map) { map.removeLayer(lapLayer); lapLayer = null; }
    if (marker && map) { map.removeLayer(marker); marker = null; }
    if (!currentLap || !samples.length) {
      statusEl.textContent = 'Keine Runde ausgewählt oder keine GPX-Punkte vorhanden.';
      playButton.disabled = true;
      return;
    }
    playButton.disabled = false;
    progress.disabled = false;
    progress.max = String(duration());
    progress.value = '0';
    if (map && typeof L !== 'undefined') {
      lapLayer = L.polyline(samples.map(point => [point[0], point[1]]), {color: '#e4572e', weight: 4, opacity: 0.9}).addTo(map);
      marker = L.circleMarker([samples[0][0], samples[0][1]], {radius: 7, color: '#fff', weight: 2, fillColor: '#e4572e', fillOpacity: 1}).addTo(map);
      map.fitBounds(lapLayer.getBounds(), {padding: [20, 20], maxZoom: 15});
    }
    statusEl.textContent = 'Runde vom ' + currentLap.date_label + ' · ' + currentLap.bike_name + ' · Ø ' + fmt(currentLap.speed_kmh, 1) + ' km/h · ' + fmt(currentLap.distance_km, 2) + ' km (' + currentLap.direction + ')';
    updateAt(0);
  }
  function frame(timestamp) {
    if (!playing) return;
    if (!lastFrame) lastFrame = timestamp;
    const dt = (timestamp - lastFrame) / 1000;
    lastFrame = timestamp;
    const rate = parseFloat(rateSelect.value || '8');
    elapsed += dt * rate;
    const total = duration();
    if (elapsed >= total) {
      updateAt(total);
      stopPlayback();
      return;
    }
    updateAt(elapsed);
    window.requestAnimationFrame(frame);
  }
  function togglePlayback() {
    if (!currentLap || !samples.length) return;
    if (playing) { stopPlayback(); return; }
    if (elapsed >= duration()) elapsed = 0;
    playing = true;
    playButton.textContent = '⏸ Pause';
    lastFrame = 0;
    window.requestAnimationFrame(frame);
  }
  function updateFullscreenLabel() {
    if (!fullscreenButton) return;
    fullscreenButton.textContent = document.fullscreenElement === panel ? '⛶ Vollbild beenden' : '⛶ Vollbild';
  }
  function toggleFullscreen() {
    if (!panel) return;
    if (document.fullscreenElement === panel) {
      if (document.exitFullscreen) document.exitFullscreen();
    } else if (panel.requestFullscreen) {
      const result = panel.requestFullscreen();
      if (result && result.catch) result.catch(() => {});
    }
  }
  if (fullscreenButton) fullscreenButton.addEventListener('click', toggleFullscreen);
  document.addEventListener('fullscreenchange', () => {
    updateFullscreenLabel();
    if (map) window.setTimeout(() => map.invalidateSize(), 60);
  });
  playButton.addEventListener('click', togglePlayback);
  select.addEventListener('change', () => selectLap(select.value));
  if (progress) progress.addEventListener('input', () => updateAt(parseFloat(progress.value || '0')));
  fetch('data/speed-map.json')
    .then(response => { if (!response.ok) throw new Error('HTTP ' + response.status); return response.json(); })
    .then(data => {
      payload = data;
      ensureMap(data.segment);
      if (data.laps && data.laps.length) {
        select.innerHTML = '';
        data.laps.forEach(lap => {
          const option = document.createElement('option');
          option.value = lap.id;
          option.textContent = lap.date_label + ' · ' + lap.bike_name + ' · ' + fmt(lap.speed_kmh, 1) + ' km/h (' + lap.direction + ')';
          select.appendChild(option);
        });
        select.disabled = false;
        progress.disabled = false;
        selectLap(data.laps[0].id);
      } else {
        statusEl.textContent = 'Keine Cospudener-Runden im Karten-Datensatz gefunden.';
      }
    })
    .catch(error => { statusEl.textContent = 'Kartendaten konnten nicht geladen werden: ' + error.message; });
})();
(function () {
  const playButton = document.getElementById('race-play-button');
  const rateSelect = document.getElementById('race-rate');
  const progress = document.getElementById('race-progress');
  const timeEl = document.getElementById('race-time');
  const activeEl = document.getElementById('race-active');
  const finishedEl = document.getElementById('race-finished');
  const statusEl = document.getElementById('race-status');
  const fullscreenButton = document.getElementById('race-fullscreen-button');
  const panel = document.getElementById('cossi-race-panel');
  if (!playButton) return;
  const fmt = (value, digits) => Number(value).toLocaleString('de-DE', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const ROSE_PALETTE = ['#e9d5ff', '#d8b4fe', '#c084fc', '#a855f7', '#9333ea', '#7e22ce', '#6b21a8', '#4c1d95', '#3b0764'];
  const RABENEICK_PALETTE = ['#3b82f6', '#1d4ed8', '#1e3a8a', '#0f172a', '#000000'];
  let map = null;
  let states = [];
  let elapsed = 0;
  let maxDuration = 0;
  let playing = false;
  let lastFrame = 0;
  function formatTime(seconds) {
    const total = Math.max(0, Math.round(seconds));
    const minutes = Math.floor(total / 60);
    return minutes + ':' + String(total % 60).padStart(2, '0');
  }
  function lapDuration(lap) {
    if (lap.duration_s) return Number(lap.duration_s);
    const samples = lap.samples || [];
    return samples.length ? Number(samples[samples.length - 1][2]) : 0;
  }
  function sampleAt(lap, time) {
    const samples = lap.samples || [];
    if (!samples.length) return null;
    if (time <= samples[0][2]) return samples[0];
    if (time >= samples[samples.length - 1][2]) return samples[samples.length - 1];
    let low = 0;
    let high = samples.length - 1;
    while (low + 1 < high) {
      const mid = (low + high) >> 1;
      if (samples[mid][2] <= time) low = mid; else high = mid;
    }
    const first = samples[low];
    const second = samples[high];
    const span = second[2] - first[2];
    const fraction = span > 0 ? Math.max(0, Math.min(1, (time - first[2]) / span)) : 0;
    return [
      first[0] + (second[0] - first[0]) * fraction,
      first[1] + (second[1] - first[1]) * fraction,
      time,
      first[3] + (second[3] - first[3]) * fraction,
      first[4] + (second[4] - first[4]) * fraction
    ];
  }
  function updateRace(time) {
    elapsed = Math.max(0, Math.min(Number(time) || 0, maxDuration));
    let active = 0;
    let finished = 0;
    states.forEach(state => {
      const position = sampleAt(state.lap, elapsed);
      if (!position) return;
      if (state.marker) state.marker.setLatLng([position[0], position[1]]);
      if (elapsed >= state.duration) finished++; else active++;
    });
    if (timeEl) timeEl.textContent = formatTime(elapsed);
    if (activeEl) activeEl.textContent = String(active);
    if (finishedEl) finishedEl.textContent = String(finished);
    if (progress) progress.value = String(elapsed);
  }
  function stopPlayback() {
    playing = false;
    playButton.textContent = '▶ Rennen starten';
  }
  function frame(timestamp) {
    if (!playing) return;
    if (!lastFrame) lastFrame = timestamp;
    const dt = (timestamp - lastFrame) / 1000;
    lastFrame = timestamp;
    const rate = parseFloat(rateSelect.value || '32');
    elapsed += dt * rate;
    if (elapsed >= maxDuration) {
      updateRace(maxDuration);
      stopPlayback();
      return;
    }
    updateRace(elapsed);
    window.requestAnimationFrame(frame);
  }
  function togglePlayback() {
    if (!states.length) return;
    if (playing) { stopPlayback(); return; }
    if (elapsed >= maxDuration) elapsed = 0;
    playing = true;
    playButton.textContent = '⏸ Pause';
    lastFrame = 0;
    window.requestAnimationFrame(frame);
  }
  function paletteColor(lap, index, count, palette) {
    if (count <= 1 || palette.length <= 1) return palette[0];
    const position = Math.round(index * (palette.length - 1) / (count - 1));
    return palette[Math.max(0, Math.min(palette.length - 1, position))];
  }
  function ensureMap(segment) {
    if (map || typeof L === 'undefined') return;
    map = L.map('race-map', {preferCanvas: true});
    map.setView([51.28587, 12.345782], 13);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap-Mitwirkende'
    }).addTo(map);
    const points = (segment && segment.points) || [];
    if (points.length > 1) {
      const segmentLayer = L.polyline(points, {color: '#2e6f95', weight: 5, opacity: 0.55, dashArray: '8 7'}).addTo(map);
      map.fitBounds(segmentLayer.getBounds(), {padding: [16, 16]});
    }
  }
  function updateFullscreenLabel() {
    if (!fullscreenButton) return;
    fullscreenButton.textContent = document.fullscreenElement === panel ? '⛶ Vollbild beenden' : '⛶ Vollbild';
  }
  function toggleFullscreen() {
    if (!panel) return;
    if (document.fullscreenElement === panel) {
      if (document.exitFullscreen) document.exitFullscreen();
    } else if (panel.requestFullscreen) {
      const result = panel.requestFullscreen();
      if (result && result.catch) result.catch(() => {});
    }
  }
  if (fullscreenButton) fullscreenButton.addEventListener('click', toggleFullscreen);
  document.addEventListener('fullscreenchange', () => {
    updateFullscreenLabel();
    if (map) window.setTimeout(() => map.invalidateSize(), 60);
  });
  playButton.addEventListener('click', togglePlayback);
  if (progress) progress.addEventListener('input', () => updateRace(parseFloat(progress.value || '0')));
  fetch('data/speed-map.json')
    .then(response => { if (!response.ok) throw new Error('HTTP ' + response.status); return response.json(); })
    .then(data => {
      ensureMap(data.segment);
      const laps = ((data && data.laps) || []).filter(lap => lap.samples && lap.samples.length);
      const roseLaps = laps.filter(lap => lap.bike === 'rose' || lap.bike_class === 'rose');
      const otherLaps = laps.filter(lap => !(lap.bike === 'rose' || lap.bike_class === 'rose'));
      const groups = [
        {items: roseLaps, palette: ROSE_PALETTE},
        {items: otherLaps, palette: RABENEICK_PALETTE}
      ];
      states = [];
      groups.forEach(group => {
        group.items.forEach((lap, index) => {
          const color = paletteColor(lap, index, group.items.length, group.palette);
          const samples = lap.samples || [];
          if (map && typeof L !== 'undefined' && samples.length > 1) {
            L.polyline(samples.map(point => [point[0], point[1]]), {color: color, weight: 1.5, opacity: 0.28}).addTo(map);
          }
          const marker = map && typeof L !== 'undefined'
            ? L.circleMarker([samples[0][0], samples[0][1]], {radius: 6, color: '#fff', weight: 1.5, fillColor: color, fillOpacity: 0.95}).addTo(map)
            : null;
          if (marker) {
            marker.bindTooltip(lap.date_label + ' · ' + lap.bike_name + ' · ' + fmt(lap.speed_kmh, 1) + ' km/h');
          }
          states.push({lap: lap, marker: marker, duration: lapDuration(lap)});
        });
      });
      maxDuration = states.reduce((max, state) => Math.max(max, state.duration), 0);
      if (progress) {
        progress.max = String(maxDuration || 1);
        progress.value = '0';
        progress.disabled = !states.length;
      }
      if (states.length) {
        playButton.disabled = false;
        updateRace(0);
        statusEl.textContent = states.length + ' Runden gleichzeitig · ' + roseLaps.length + ' Rose Backroad, ' + otherLaps.length + ' Rabeneick · Renndauer ' + formatTime(maxDuration);
      } else {
        playButton.disabled = true;
        statusEl.textContent = 'Keine Cospudener-Runden im Karten-Datensatz gefunden.';
      }
    })
    .catch(error => { statusEl.textContent = 'Kartendaten konnten nicht geladen werden: ' + error.message; });
})();
</script>
</body>
</html>
"""
    solo_filter = data.get("solo_filter") or {}
    return (
        template.replace("__N__", str(data["n"]))
        .replace(
            "__SECTIONS__",
            all_sections + "\n\n" + clean_sections + "\n\n" + power_sections
            + "\n\n" + map_panel + "\n\n" + race_panel + "\n\n" + solo_sections,
        )
        .replace("__POWER_THRESHOLD_W__", f"{POWER_FILTER_THRESHOLD_W:g}")
        .replace("__POWER_FRACTION__", f"{100.0 * POWER_FILTER_THRESHOLD_W / POWER_THRESHOLD_REFERENCE_W:g}")
        .replace("__POWER_REFERENCE_W__", f"{POWER_THRESHOLD_REFERENCE_W:g}")
        .replace("__CITY_EFFICIENCY__", f"{CITY_DRIVETRAIN_EFFICIENCY * 100:g}")
        .replace("__ROSE_EFFICIENCY__", f"{ROSE_DRIVETRAIN_EFFICIENCY * 100:g}")
        .replace("__CROSSING_STOP_SPEED__", f"{CROSSING_STOP_SPEED_KMH:g}")
        .replace("__CROSSING_STOP_MIN__", f"{CROSSING_STOP_MIN_DURATION_S:g}")
        .replace("__CROSSING_STOP_MAX__", f"{CROSSING_STOP_MAX_WAIT_S:g}")
        .replace("__CROSSING_RESUME__", f"{CROSSING_RESUME_SPEED_KMH:g}")
        .replace("__CADENCE_MIN__", f"{data['cadence_min_rpm']:g}")
        .replace("__CADENCE_MAX__", f"{data['cadence_max_rpm']:g}")
        .replace("__CITY_CHAINRING__", str(assumptions["city_chainring"]))
        .replace("__RABENEICK_WHEEL__", _fmt_num_de(assumptions["rabeneick_wheel_m"], 3))
        .replace("__BBF_WHEEL__", _fmt_num_de(assumptions["bbf_wheel_m"], 3))
        .replace("__ROSE_CURRENT_WHEEL__", _fmt_num_de(assumptions["rose_current_wheel_m"], 3))
        .replace("__ROSE_32_REAL_WHEEL__", _fmt_num_de(assumptions["rose_32_real_wheel_m"], 3))
        .replace("__SOLO_SPEED__", f"{solo_filter.get('min_speed_kmh', SOLO_MIN_SPEED_KMH):g}")
        .replace("__SEGMENT_NAME__", html.escape(str(solo_filter.get("segment_name", COSPUDENER_SEGMENT_NAME))))
        .replace("__SEGMENT_ID__", html.escape(str(solo_filter.get("segment_id", COSPUDENER_SEGMENT_ID))))
        .replace("__SEGMENT_LENGTH__", f"{solo_filter.get('segment_length_km', COSPUDENER_SEGMENT_LENGTH_KM):.3f}")
        .replace("__ANCHOR_RADIUS__", f"{solo_filter.get('anchor_radius_m', COSPUDENER_BUSZUBRINGER_RADIUS_M):g}")
        .replace("__ANCHOR_LAT__", f"{solo_filter.get('anchor_lat', COSPUDENER_BUSZUBRINGER_LAT):.5f}")
        .replace("__ANCHOR_LON__", f"{solo_filter.get('anchor_lon', COSPUDENER_BUSZUBRINGER_LON):.5f}")
        .replace("__MIN_KM__", f"{solo_filter.get('min_km', COSPUDENER_LAP_MIN_KM):g}")
        .replace("__MAX_KM__", f"{solo_filter.get('max_km', COSPUDENER_LAP_MAX_KM):g}")
        .replace("__MAX_CENTER_KM__", f"{solo_filter.get('max_center_m', COSPUDENER_LAP_MAX_CENTER_M) / 1000:g}")
        .replace("__CENTER_LAT__", f"{solo_filter.get('center_lat', COSPUDENER_LAT):.4f}")
        .replace("__CENTER_LON__", f"{solo_filter.get('center_lon', COSPUDENER_LON):.4f}")
        .replace("__MOMENTARY_MIN__", f"{MOMENTARY_MIN_SPEED_KMH:g}")
        .replace("__MOMENTARY_MAX__", f"{MOMENTARY_MAX_SPEED_KMH:g}")
        .replace("__MOMENTARY_GAP__", f"{MOMENTARY_MAX_GAP_S:g}")
        .replace("__GENERATED__", html.escape(data["generated_at"]))
    )

def write_speed_page(root: str | Path, out_path: str | Path) -> dict:
    data = collect_speed_data(root)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_speed_html(data), encoding="utf-8")
    map_path = out_path.parent / "data" / "speed-map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_payload = build_speed_map_payload(root, data)
    map_path.write_text(
        json.dumps(map_payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "path": str(out_path),
        "map_path": str(map_path),
        "rides": data["n"],
        "bytes": out_path.stat().st_size,
        "map_bytes": map_path.stat().st_size,
        "data": data,
    }
