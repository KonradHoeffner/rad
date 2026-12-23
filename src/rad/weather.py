"""Historical weather enrichment and cycling-weather analysis.

Fetches daily and hourly Open-Meteo ERA5 archive data for Leipzig (cached
under gitignored ``work/weather/``), joins it to the curated ride archive and
writes reproducible CSV/Markdown/PNG reports under ``reports/weather/``.

Daily ride length uses all calendar days in the activity archive range,
including days without a recorded ride. Ride speed uses per-ride weather
weighted by the hourly overlap with the ride's local start/end window.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

from .model import iter_activity_paths, load_activity, local_end, local_start
from .util import parse_date

DEFAULT_OUT_DIR = Path("reports") / "weather"
DEFAULT_CACHE_PATH = Path("work") / "weather" / "leipzig-open-meteo.json"
WEATHER_API_URL = "https://archive-api.open-meteo.com/v1/archive"
WEATHER_LOCATION = "Leipzig"
WEATHER_LATITUDE = 51.3397
WEATHER_LONGITUDE = 12.3731
WEATHER_TIMEZONE = "Europe/Berlin"
WEATHER_SOURCE = "Open-Meteo ERA5 archive"

DAILY_VARIABLES = [
    "temperature_2m_mean",
    "temperature_2m_min",
    "temperature_2m_max",
    "apparent_temperature_mean",
    "precipitation_sum",
    "rain_sum",
    "snowfall_sum",
    "precipitation_hours",
    "sunshine_duration",
    "daylight_duration",
    "shortwave_radiation_sum",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "weather_code",
    "cloud_cover_mean",
]
HOURLY_VARIABLES = [
    "temperature_2m",
    "apparent_temperature",
    "precipitation",
    "rain",
    "snowfall",
    "wind_speed_10m",
    "wind_gusts_10m",
    "shortwave_radiation",
    "sunshine_duration",
    "cloud_cover",
    "weather_code",
    "relative_humidity_2m",
]

# Event thresholds used throughout the report. Keep the definitions literal in
# the generated summary so the classification is reproducible.
SNOW_DAY_CM = 0.1
RAIN_DAY_MM = 0.5
ICE_PRECIP_MM = 0.2
SUNNY_FRACTION = 0.5
RIDE_WET_MM = 0.1
RIDE_SNOW_CM = 0.01

WEATHER_CLASS_ORDER = [
    "Dry & sunny",
    "Dry & cloudy",
    "Rain",
    "Snow",
    "Ice / freezing rain",
]
WEATHER_CLASS_COLORS = {
    "Dry & sunny": "#e6ab02",
    "Dry & cloudy": "#9e9e9e",
    "Rain": "#4c78a8",
    "Snow": "#79b7d1",
    "Ice / freezing rain": "#7b61a8",
}
WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

TEMPERATURE_BINS = [
    ("<0 °C", -math.inf, 0.0),
    ("0–5 °C", 0.0, 5.0),
    ("5–10 °C", 5.0, 10.0),
    ("10–15 °C", 10.0, 15.0),
    ("15–20 °C", 15.0, 20.0),
    ("20–25 °C", 20.0, 25.0),
    ("≥25 °C", 25.0, math.inf),
]
PRECIPITATION_BINS = [
    ("0 mm", -math.inf, 0.1),
    ("0.1–1 mm", 0.1, 1.0),
    ("1–5 mm", 1.0, 5.0),
    ("≥5 mm", 5.0, math.inf),
]
SUNSHINE_BINS = [
    ("<0.2", -math.inf, 0.2),
    ("0.2–0.4", 0.2, 0.4),
    ("0.4–0.6", 0.4, 0.6),
    ("0.6–0.8", 0.6, 0.8),
    ("≥0.8", 0.8, math.inf),
]
WIND_BINS = [
    ("<10 km/h", -math.inf, 10.0),
    ("10–20 km/h", 10.0, 20.0),
    ("20–30 km/h", 20.0, 30.0),
    ("≥30 km/h", 30.0, math.inf),
]
RIDE_WIND_BINS = [
    ("<5 km/h", -math.inf, 5.0),
    ("5–10 km/h", 5.0, 10.0),
    ("10–15 km/h", 10.0, 15.0),
    ("15–20 km/h", 15.0, 20.0),
    ("≥20 km/h", 20.0, math.inf),
]
RIDE_RADIATION_BINS = [
    ("<50 W/m²", -math.inf, 50.0),
    ("50–150 W/m²", 50.0, 150.0),
    ("150–300 W/m²", 150.0, 300.0),
    ("≥300 W/m²", 300.0, math.inf),
]

DAILY_CORRELATION_VARIABLES = [
    ("Mean temperature", "temp_mean_c"),
    ("Minimum temperature", "temp_min_c"),
    ("Apparent temperature", "apparent_temp_c"),
    ("Precipitation", "precipitation_mm"),
    ("Rain", "rain_mm"),
    ("Snowfall", "snowfall_cm"),
    ("Sunshine fraction", "sunshine_fraction"),
    ("Solar radiation", "solar_radiation_mj_m2"),
    ("Max wind", "wind_max_kmh"),
    ("Cloud cover", "cloud_cover_pct"),
]
RIDE_CORRELATION_VARIABLES = [
    ("Ride temperature", "ride_temp_c"),
    ("Apparent temperature", "ride_apparent_c"),
    ("Ride precipitation", "ride_precip_mm"),
    ("Ride wind", "ride_wind_kmh"),
    ("Solar radiation", "ride_radiation_wm2"),
    ("Sunshine fraction", "ride_sun_fraction"),
    ("Cloud cover", "ride_cloud_pct"),
]

MODEL_LABELS = {
    "weekend": "Weekend (control)",
    "temp_10c": "Mean temperature (per 10 °C)",
    "rain_day": "Rain day (rain ≥ 0.5 mm)",
    "sunshine_fraction": "Sunshine fraction (per 1.0)",
    "wind_max_10kmh": "Daily max wind (per 10 km/h)",
    "ride_temp_10c": "Ride temperature (per 10 °C)",
    "ride_wet": "Wet ride (precip ≥ 0.1 mm)",
    "ride_wind_10kmh": "Ride wind (per 10 km/h)",
    "ride_sun_fraction": "Ride sunshine fraction (per 1.0)",
    "recorded": "Recorded Strava ride (source control)",
}

RIDE_WEATHER_EMPTY = {
    "ride_temp_c": None,
    "ride_apparent_c": None,
    "ride_precip_mm": None,
    "ride_rain_mm": None,
    "ride_snow_cm": None,
    "ride_wind_kmh": None,
    "ride_gust_kmh": None,
    "ride_radiation_wm2": None,
    "ride_sun_fraction": None,
    "ride_cloud_pct": None,
    "ride_humidity_pct": None,
    "ride_wet": None,
}


def _safe_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _median(values: Iterable[float]) -> float | None:
    vals = [float(v) for v in values if v is not None]
    return statistics.median(vals) if vals else None


def _mean(values: Iterable[float]) -> float | None:
    vals = [float(v) for v in values if v is not None]
    return statistics.mean(vals) if vals else None


def _quantile(values: Iterable[float], q: float) -> float | None:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    pos = (len(vals) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return vals[lower]
    fraction = pos - lower
    return vals[lower] * (1.0 - fraction) + vals[upper] * fraction


def activity_date_range(root: str | Path) -> tuple[date, date]:
    """Earliest and latest local activity dates in the curated archive."""
    starts: list[date] = []
    ends: list[date] = []
    for path in iter_activity_paths(Path(root)):
        activity = load_activity(path)
        starts.append(local_start(activity).date())
        ends.append(local_end(activity).date())
    if not starts:
        raise ValueError(f"no activity YAML files found under {Path(root) / 'activities'}")
    return min(starts), max(ends)


def _weather_request_params(start: date, end: date) -> dict[str, str]:
    return {
        "latitude": str(WEATHER_LATITUDE),
        "longitude": str(WEATHER_LONGITUDE),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(DAILY_VARIABLES),
        "hourly": ",".join(HOURLY_VARIABLES),
        "timezone": WEATHER_TIMEZONE,
    }


def _weather_covers(payload: dict, start: date, end: date) -> bool:
    if not isinstance(payload, dict):
        return False
    daily = payload.get("daily")
    hourly = payload.get("hourly")
    if not isinstance(daily, dict) or not isinstance(hourly, dict):
        return False
    if any(key not in daily for key in ["time", *DAILY_VARIABLES]):
        return False
    if any(key not in hourly for key in ["time", *HOURLY_VARIABLES]):
        return False
    daily_times = daily.get("time") or []
    if not daily_times:
        return False
    present = set(daily_times)
    needed: set[str] = set()
    day = start
    while day <= end:
        needed.add(day.isoformat())
        day += timedelta(days=1)
    if not needed.issubset(present):
        return False
    hourly_times = hourly.get("time") or []
    if not hourly_times:
        return False
    return (
        hourly_times[0] <= f"{start.isoformat()}T00:00"
        and hourly_times[-1] >= f"{end.isoformat()}T23:00"
    )


def fetch_weather(
    start: date,
    end: date,
    cache_path: str | Path | None = None,
    *,
    refresh: bool = False,
    offline: bool = False,
    timeout: float = 90.0,
) -> dict:
    """Load cached Open-Meteo weather or download it if needed."""
    if start > end:
        raise ValueError("weather start date must not be after end date")
    if refresh and offline:
        raise ValueError("--refresh and --offline cannot be combined")
    cache = Path(cache_path) if cache_path else None
    if cache is not None and not refresh and cache.exists():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cached = None
        if cached is not None and _weather_covers(cached, start, end):
            return cached
    if offline:
        if cache is None or not cache.exists():
            raise FileNotFoundError(
                f"offline weather requested but no cache exists at {cache}"
            )
        raise RuntimeError(
            f"offline weather cache at {cache} does not cover {start}..{end}; "
            "run once without --offline to refresh it"
        )
    url = WEATHER_API_URL + "?" + urllib.parse.urlencode(_weather_request_params(start, end))
    request = urllib.request.Request(
        url, headers={"User-Agent": "rad-weather-analysis/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(
            f"Open-Meteo request failed (HTTP {exc.code}): {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Open-Meteo weather download failed: {exc.reason}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Open-Meteo returned invalid JSON") from exc
    if not _weather_covers(payload, start, end):
        raise RuntimeError(
            f"Open-Meteo returned incomplete weather data for {start}..{end}"
        )
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


def weather_metadata(payload: dict) -> dict:
    return {
        "source": WEATHER_SOURCE,
        "provider": "Open-Meteo historical weather API (archive endpoint)",
        "location": WEATHER_LOCATION,
        "requested_latitude": WEATHER_LATITUDE,
        "requested_longitude": WEATHER_LONGITUDE,
        "grid_latitude": payload.get("latitude"),
        "grid_longitude": payload.get("longitude"),
        "elevation_m": payload.get("elevation"),
        "timezone": payload.get("timezone") or WEATHER_TIMEZONE,
        "timezone_abbreviation": payload.get("timezone_abbreviation"),
        "daily_variables": list(DAILY_VARIABLES),
        "hourly_variables": list(HOURLY_VARIABLES),
    }


def classify_weather_day(row: dict) -> str:
    """Mutually exclusive daily weather class using fixed thresholds."""
    snow = row.get("snowfall_cm") or 0.0
    precip = row.get("precipitation_mm") or 0.0
    tmin = row.get("temp_min_c")
    if snow > SNOW_DAY_CM:
        return "Snow"
    if tmin is not None and tmin <= 0.0 and precip >= ICE_PRECIP_MM:
        return "Ice / freezing rain"
    if precip >= RAIN_DAY_MM:
        return "Rain"
    if precip < ICE_PRECIP_MM and (row.get("sunshine_fraction") or 0.0) >= SUNNY_FRACTION:
        return "Dry & sunny"
    return "Dry & cloudy"


def weather_day_rows(payload: dict, start: date, end: date) -> list[dict]:
    """Extract daily weather rows for dates in ``start..end`` (inclusive)."""
    daily = payload.get("daily") or {}
    daily_times = daily.get("time") or []
    index = {str(t): i for i, t in enumerate(daily_times)}
    rows: list[dict] = []

    def value(name: str, i: int) -> float | None:
        values = daily.get(name) or []
        if i >= len(values):
            return None
        return _safe_float(values[i])

    day = start
    while day <= end:
        i = index.get(day.isoformat())
        if i is not None:
            sun_s = value("sunshine_duration", i)
            daylight_s = value("daylight_duration", i)
            sun_fraction = (
                max(0.0, min(1.0, sun_s / daylight_s))
                if sun_s is not None and daylight_s and daylight_s > 0
                else None
            )
            row = {
                "date": day,
                "temp_mean_c": value("temperature_2m_mean", i),
                "temp_min_c": value("temperature_2m_min", i),
                "temp_max_c": value("temperature_2m_max", i),
                "apparent_temp_c": value("apparent_temperature_mean", i),
                "precipitation_mm": value("precipitation_sum", i),
                "rain_mm": value("rain_sum", i),
                "snowfall_cm": value("snowfall_sum", i),
                "precipitation_hours": value("precipitation_hours", i),
                "sunshine_hours": _round(sun_s / 3600.0, 2) if sun_s is not None else None,
                "daylight_hours": _round(daylight_s / 3600.0, 2)
                if daylight_s is not None
                else None,
                "sunshine_fraction": _round(sun_fraction, 3)
                if sun_fraction is not None
                else None,
                "solar_radiation_mj_m2": value("shortwave_radiation_sum", i),
                "wind_max_kmh": value("wind_speed_10m_max", i),
                "gust_max_kmh": value("wind_gusts_10m_max", i),
                "weather_code": int(value("weather_code", i))
                if value("weather_code", i) is not None
                else None,
                "cloud_cover_pct": value("cloud_cover_mean", i),
            }
            row["weather_class"] = classify_weather_day(row)
            row["freezing_day"] = bool(
                row["temp_min_c"] is not None and row["temp_min_c"] <= 0.0
            )
            row["ice_risk_day"] = bool(
                row["freezing_day"]
                and (row["precipitation_mm"] or 0.0) >= ICE_PRECIP_MM
            )
            row["snow_day"] = bool((row["snowfall_cm"] or 0.0) > SNOW_DAY_CM)
            row["rain_day"] = bool((row["rain_mm"] or 0.0) >= RAIN_DAY_MM)
            rows.append(row)
        day += timedelta(days=1)
    return rows


def _hourly_weather_lookup(payload: dict) -> dict[str, dict[str, float | None]]:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    arrays = {name: hourly.get(name) or [] for name in HOURLY_VARIABLES}
    lookup: dict[str, dict[str, float | None]] = {}
    for i, stamp in enumerate(times):
        try:
            key = datetime.fromisoformat(str(stamp)).strftime("%Y-%m-%dT%H:00")
        except ValueError:
            continue
        lookup[key] = {
            name: arrays[name][i] if i < len(arrays[name]) else None
            for name in HOURLY_VARIABLES
        }
    return lookup


def ride_weather_for_interval(
    start_local: datetime,
    end_local: datetime,
    hourly_lookup: dict[str, dict[str, float | None]],
) -> dict[str, float | bool | None]:
    """Duration-weighted weather over a local ride interval."""
    start = start_local.replace(tzinfo=None)
    end = end_local.replace(tzinfo=None)
    if end <= start:
        return dict(RIDE_WEATHER_EMPTY)

    weighted: dict[str, float] = defaultdict(float)
    weights: dict[str, float] = defaultdict(float)
    a = start.replace(minute=0, second=0, microsecond=0)
    total_overlap_s = 0.0
    sun_seconds = 0.0
    precip_mm = 0.0
    rain_mm = 0.0
    snow_cm = 0.0
    has_precip = False
    has_sun = False

    while a < end:
        bucket = a.strftime("%Y-%m-%dT%H:00")
        b = a + timedelta(hours=1)
        overlap_s = max(
            0.0,
            (min(b, end) - max(a, start)).total_seconds(),
        )
        a = b
        if overlap_s <= 0:
            continue
        row = hourly_lookup.get(bucket)
        if row is None:
            continue
        total_overlap_s += overlap_s
        for name in [
            "temperature_2m",
            "apparent_temperature",
            "wind_speed_10m",
            "wind_gusts_10m",
            "shortwave_radiation",
            "cloud_cover",
            "relative_humidity_2m",
        ]:
            value = _safe_float(row.get(name))
            if value is not None:
                weighted[name] += value * overlap_s
                weights[name] += overlap_s
        precip_value = _safe_float(row.get("precipitation"))
        if precip_value is not None:
            has_precip = True
            precip_mm += precip_value * overlap_s / 3600.0
        rain_value = _safe_float(row.get("rain"))
        if rain_value is not None:
            rain_mm += rain_value * overlap_s / 3600.0
        snow_value = _safe_float(row.get("snowfall"))
        if snow_value is not None:
            snow_cm += snow_value * overlap_s / 3600.0
        sun_value = _safe_float(row.get("sunshine_duration"))
        if sun_value is not None:
            has_sun = True
            sun_seconds += sun_value * overlap_s / 3600.0

    if total_overlap_s <= 0:
        return dict(RIDE_WEATHER_EMPTY)

    def average(name: str) -> float | None:
        if weights[name] <= 0:
            return None
        return weighted[name] / weights[name]

    result = {
        "ride_temp_c": average("temperature_2m"),
        "ride_apparent_c": average("apparent_temperature"),
        "ride_precip_mm": precip_mm if has_precip else None,
        "ride_rain_mm": rain_mm if has_precip else None,
        "ride_snow_cm": snow_cm,
        "ride_wind_kmh": average("wind_speed_10m"),
        "ride_gust_kmh": average("wind_gusts_10m"),
        "ride_radiation_wm2": average("shortwave_radiation"),
        "ride_sun_fraction": max(0.0, min(1.0, sun_seconds / total_overlap_s))
        if has_sun
        else None,
        "ride_cloud_pct": average("cloud_cover"),
        "ride_humidity_pct": average("relative_humidity_2m"),
    }
    result["ride_wet"] = (
        bool(precip_mm >= RIDE_WET_MM) if result["ride_precip_mm"] is not None else None
    )
    return result


def weather_ride_rows(root: str | Path, payload: dict) -> list[dict]:
    """Load archived outdoor rides and join ride-time weather."""
    root = Path(root)
    lookup = _hourly_weather_lookup(payload)
    rides: list[dict] = []
    for path in iter_activity_paths(root):
        activity = load_activity(path)
        activity_type = str(activity.get("activity_type") or "Ride")
        if activity_type not in {"Ride", "Cycling"}:
            continue
        route = activity.get("route") or {}
        quality = str(route.get("quality") or "")
        if quality == "virtual":
            continue
        metrics = activity.get("metrics") or {}
        km = _safe_float(metrics.get("distance_km"))
        moving_s = _safe_float(metrics.get("moving_time_s"))
        if km is None or km <= 0 or moving_s is None or moving_s <= 0:
            continue
        start = local_start(activity)
        end = local_end(activity)
        if end <= start:
            continue
        row = {
            "activity_id": str(activity.get("id") or path.stem),
            "date": start.date(),
            "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
            "source": str(activity.get("source") or ""),
            "route_quality": quality,
            "recorded": activity.get("source") == "strava",
            "distance_km": km,
            "moving_time_s": moving_s,
            "avg_speed_kmh": km / (moving_s / 3600.0),
            "start_hour": start.hour,
            "weekend": start.weekday() >= 5,
            "year_month": start.strftime("%Y-%m"),
            "name": str(activity.get("name") or ""),
        }
        row.update(ride_weather_for_interval(start, end, lookup))
        row["ride_temp_10c"] = (
            row["ride_temp_c"] / 10.0 if row["ride_temp_c"] is not None else None
        )
        row["ride_wind_10kmh"] = (
            row["ride_wind_kmh"] / 10.0 if row["ride_wind_kmh"] is not None else None
        )
        rides.append(row)
    rides.sort(key=lambda item: (item["start"], item["activity_id"]))
    return rides


def build_daily_rows(
    weather_rows: list[dict],
    rides: list[dict],
    start: date,
    end: date,
) -> tuple[list[dict], list[str]]:
    """Build daily weather + cycling rows, including zero-ride days."""
    weather_by_date = {row["date"]: row for row in weather_rows}
    by_date: dict[date, dict[str, float | int]] = defaultdict(
        lambda: {"distance_km": 0.0, "rides": 0, "moving_s": 0.0}
    )
    for ride in rides:
        if start <= ride["date"] <= end:
            bucket = by_date[ride["date"]]
            bucket["distance_km"] += float(ride["distance_km"])
            bucket["rides"] += 1
            bucket["moving_s"] += float(ride["moving_time_s"])
    rows: list[dict] = []
    missing: list[str] = []
    day = start
    while day <= end:
        weather = weather_by_date.get(day)
        if weather is None:
            missing.append(day.isoformat())
            day += timedelta(days=1)
            continue
        bucket = by_date.get(day, {"distance_km": 0.0, "rides": 0, "moving_s": 0.0})
        moving_s = float(bucket["moving_s"])
        distance = float(bucket["distance_km"])
        row = dict(weather)
        row.update(
            {
                "weekday": day.weekday(),
                "weekday_name": WEEKDAY_LABELS[day.weekday()],
                "is_weekend": day.weekday() >= 5,
                "weekend": 1 if day.weekday() >= 5 else 0,
                "year_month": day.strftime("%Y-%m"),
                "active_day": int(bucket["rides"]) > 0,
                "rides": int(bucket["rides"]),
                "distance_km": distance,
                "moving_min": moving_s / 60.0,
                "avg_speed_kmh": distance / (moving_s / 3600.0) if moving_s > 0 else None,
                "temp_10c": (weather["temp_mean_c"] / 10.0)
                if weather["temp_mean_c"] is not None
                else None,
                "wind_max_10kmh": (weather["wind_max_kmh"] / 10.0)
                if weather["wind_max_kmh"] is not None
                else None,
            }
        )
        rows.append(row)
        day += timedelta(days=1)
    return rows, missing


def _group_stats(rows: list[dict]) -> dict:
    distances = [float(row["distance_km"]) for row in rows]
    active = [row for row in rows if row.get("active_day")]
    active_distances = [float(row["distance_km"]) for row in active]
    speeds = [
        float(row["avg_speed_kmh"])
        for row in active
        if row.get("avg_speed_kmh") is not None
    ]
    return {
        "n": len(rows),
        "active_days": len(active),
        "active_share": len(active) / len(rows) if rows else None,
        "median_daily_km": _median(distances),
        "mean_daily_km": _mean(distances),
        "median_active_day_km": _median(active_distances),
        "median_speed_kmh": _median(speeds),
        "total_km": sum(distances),
    }


def summarize_bins(
    rows: list[dict],
    value_key: str,
    bins: list[tuple[str, float, float]],
) -> list[dict]:
    result: list[dict] = []
    for label, low, high in bins:
        selected = []
        values = []
        for row in rows:
            value = row.get(value_key)
            if value is not None and low <= float(value) < high:
                selected.append(row)
                values.append(float(value))
        item = {
            "label": label,
            "low": low,
            "high": high,
            "mean_value": _mean(values),
            **_group_stats(selected),
        }
        result.append(item)
    return result


def summarize_classes(rows: list[dict]) -> list[dict]:
    result: list[dict] = []
    for label in WEATHER_CLASS_ORDER:
        selected = [row for row in rows if row.get("weather_class") == label]
        if not selected:
            continue
        result.append({"label": label, **_group_stats(selected)})
    return result


def summarize_flags(rows: list[dict]) -> list[dict]:
    flags: list[tuple[str, Callable[[dict], bool]]] = [
        ("Freezing day (min ≤ 0 °C)", lambda r: bool(r.get("freezing_day"))),
        (
            "Ice-risk day (min ≤ 0 °C & precip ≥ 0.2 mm)",
            lambda r: bool(r.get("ice_risk_day")),
        ),
        ("Snow day (snowfall > 0.1 cm)", lambda r: bool(r.get("snow_day"))),
        ("Rain day (rain ≥ 0.5 mm)", lambda r: bool(r.get("rain_day"))),
        (
            "Dry day (precip < 0.2 mm)",
            lambda r: (r.get("precipitation_mm") or 0.0) < ICE_PRECIP_MM,
        ),
        (
            "Sunny dry day (precip < 0.2 mm & sunshine ≥ 0.5)",
            lambda r: (r.get("precipitation_mm") or 0.0) < ICE_PRECIP_MM
            and (r.get("sunshine_fraction") or 0.0) >= SUNNY_FRACTION,
        ),
    ]
    result: list[dict] = []
    for label, test in flags:
        selected = [row for row in rows if test(row)]
        result.append({"label": label, **_group_stats(selected)})
    return result


def summarize_ride_bins(
    rides: list[dict],
    value_key: str,
    bins: list[tuple[str, float, float]],
) -> list[dict]:
    result: list[dict] = []
    for label, low, high in bins:
        selected = []
        values = []
        for ride in rides:
            value = ride.get(value_key)
            if value is not None and low <= float(value) < high:
                selected.append(ride)
                values.append(float(value))
        speeds = [
            float(ride["avg_speed_kmh"])
            for ride in selected
            if ride.get("avg_speed_kmh") is not None
        ]
        distances = [float(ride["distance_km"]) for ride in selected]
        result.append(
            {
                "label": label,
                "low": low,
                "high": high,
                "mean_value": _mean(values),
                "n": len(selected),
                "median_speed_kmh": _median(speeds),
                "mean_speed_kmh": _mean(speeds),
                "median_distance_km": _median(distances),
                "speed_q25_kmh": _quantile(speeds, 0.25),
                "speed_q75_kmh": _quantile(speeds, 0.75),
            }
        )
    return result


def summarize_ride_conditions(rides: list[dict]) -> list[dict]:
    conditions: list[tuple[str, Callable[[dict], bool]]] = [
        ("Dry", lambda r: (r.get("ride_snow_cm") or 0.0) <= RIDE_SNOW_CM
         and (r.get("ride_precip_mm") or 0.0) < RIDE_WET_MM
         and r.get("ride_precip_mm") is not None),
        ("Rain / wet", lambda r: (r.get("ride_snow_cm") or 0.0) <= RIDE_SNOW_CM
         and (r.get("ride_precip_mm") or 0.0) >= RIDE_WET_MM),
        ("Snow", lambda r: (r.get("ride_snow_cm") or 0.0) > RIDE_SNOW_CM),
    ]
    result: list[dict] = []
    for label, test in conditions:
        selected = [ride for ride in rides if test(ride)]
        speeds = [
            float(ride["avg_speed_kmh"])
            for ride in selected
            if ride.get("avg_speed_kmh") is not None
        ]
        distances = [float(ride["distance_km"]) for ride in selected]
        result.append(
            {
                "label": label,
                "n": len(selected),
                "median_speed_kmh": _median(speeds),
                "mean_speed_kmh": _mean(speeds),
                "speed_q25_kmh": _quantile(speeds, 0.25),
                "speed_q75_kmh": _quantile(speeds, 0.75),
                "median_distance_km": _median(distances),
            }
        )
    return result


def spearman_table(
    rows: list[dict],
    y_key: str,
    variables: list[tuple[str, str]],
) -> list[dict]:
    from scipy import stats

    result: list[dict] = []
    for label, key in variables:
        pairs = [
            (float(row[key]), float(row[y_key]))
            for row in rows
            if row.get(key) is not None and row.get(y_key) is not None
        ]
        if len(pairs) < 3:
            rho = p_value = None
        else:
            xs = [pair[0] for pair in pairs]
            ys = [pair[1] for pair in pairs]
            if len(set(xs)) < 2 or len(set(ys)) < 2:
                rho = p_value = None
            else:
                result_pair = stats.spearmanr(xs, ys)
                rho = float(result_pair.statistic)
                p_value = float(result_pair.pvalue)
        result.append(
            {
                "label": label,
                "key": key,
                "n": len(pairs),
                "rho": rho,
                "p_value": p_value,
            }
        )
    return result


def fit_month_fixed_effects(
    rows: list[dict],
    y_key: str,
    predictors: list[str],
    month_key: str = "year_month",
) -> dict | None:
    """OLS with month-year fixed effects; exploratory adjusted associations."""
    import numpy as np
    from scipy import stats

    usable = [
        row
        for row in rows
        if row.get(y_key) is not None
        and row.get(month_key)
        and all(row.get(name) is not None for name in predictors)
    ]
    if len(usable) < 3:
        return None
    months = sorted({str(row[month_key]) for row in usable})
    if len(usable) <= len(months) + len(predictors) + 1:
        return None
    features = []
    target = []
    for row in usable:
        features.append(
            [1.0 if str(row[month_key]) == month else 0.0 for month in months]
            + [float(row[name]) for name in predictors]
        )
        target.append(float(row[y_key]))
    x = np.asarray(features, dtype=float)
    y = np.asarray(target, dtype=float)
    beta, *_ = np.linalg.lstsq(x, y, rcond=None)
    residual = y - x @ beta
    n, k = x.shape
    dof = n - k
    if dof <= 0:
        return None
    residual_variance = float(residual @ residual) / dof
    covariance = residual_variance * np.linalg.pinv(x.T @ x)
    standard_errors = np.sqrt(np.maximum(np.diag(covariance), 0.0))
    sst = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float(residual @ residual) / sst if sst > 0 else None
    coefficients = []
    for index, name in enumerate(predictors):
        position = len(months) + index
        estimate = float(beta[position])
        se = float(standard_errors[position])
        if se > 0:
            t_stat = estimate / se
            p_value = float(2.0 * stats.t.sf(abs(t_stat), dof))
            critical = float(stats.t.ppf(0.975, dof))
            ci_low = estimate - critical * se
            ci_high = estimate + critical * se
        else:
            p_value = ci_low = ci_high = None
        coefficients.append(
            {
                "name": name,
                "estimate": estimate,
                "se": se,
                "p_value": p_value,
                "ci_low": ci_low,
                "ci_high": ci_high,
            }
        )
    return {
        "n": n,
        "months": len(months),
        "r2": r2,
        "coefficients": coefficients,
    }


def analyze_weather(
    root: str | Path,
    payload: dict,
    start: date,
    end: date,
) -> dict:
    weather_rows = weather_day_rows(payload, start, end)
    all_rides = weather_ride_rows(root, payload)
    rides = [ride for ride in all_rides if start <= ride["date"] <= end]
    daily_rows, missing_dates = build_daily_rows(weather_rows, rides, start, end)
    for row in daily_rows:
        # Keep derived model columns explicit for the fixed-effect helper.
        row["rain_day"] = 1 if row.get("rain_day") else 0
    for ride in rides:
        ride["recorded"] = 1 if ride.get("recorded") else 0
        ride["weekend"] = 1 if ride.get("weekend") else 0
        wet = ride.get("ride_wet")
        ride["ride_wet"] = None if wet is None else (1 if wet else 0)
    temperature_bins = summarize_bins(daily_rows, "temp_mean_c", TEMPERATURE_BINS)
    precipitation_bins = summarize_bins(
        daily_rows, "precipitation_mm", PRECIPITATION_BINS
    )
    sunshine_bins = summarize_bins(
        daily_rows, "sunshine_fraction", SUNSHINE_BINS
    )
    wind_bins = summarize_bins(daily_rows, "wind_max_kmh", WIND_BINS)
    weather_classes = summarize_classes(daily_rows)
    flag_summaries = summarize_flags(daily_rows)
    ride_temperature_bins = summarize_ride_bins(
        rides, "ride_temp_c", TEMPERATURE_BINS
    )
    ride_wind_bins = summarize_ride_bins(rides, "ride_wind_kmh", RIDE_WIND_BINS)
    ride_radiation_bins = summarize_ride_bins(
        rides, "ride_radiation_wm2", RIDE_RADIATION_BINS
    )
    ride_conditions = summarize_ride_conditions(rides)
    daily_correlations = spearman_table(
        daily_rows, "distance_km", DAILY_CORRELATION_VARIABLES
    )
    ride_correlations = spearman_table(
        rides, "avg_speed_kmh", RIDE_CORRELATION_VARIABLES
    )
    daily_model = fit_month_fixed_effects(
        daily_rows,
        "distance_km",
        [
            "weekend",
            "temp_10c",
            "rain_day",
            "sunshine_fraction",
            "wind_max_10kmh",
        ],
    )
    speed_model = fit_month_fixed_effects(
        rides,
        "avg_speed_kmh",
        [
            "weekend",
            "ride_temp_10c",
            "ride_wet",
            "ride_wind_10kmh",
            "ride_sun_fraction",
            "recorded",
        ],
    )
    sources = Counter(str(ride.get("source") or "") for ride in rides)
    qualities = Counter(str(ride.get("route_quality") or "") for ride in rides)
    active_days = [row for row in daily_rows if row["active_day"]]
    return {
        "start": start,
        "end": end,
        "metadata": weather_metadata(payload),
        "days": len(daily_rows),
        "active_days": len(active_days),
        "rides": len(rides),
        "total_km": sum(float(ride["distance_km"]) for ride in rides),
        "recorded_rides": sum(1 for ride in rides if ride["recorded"]),
        "source_counts": dict(sources),
        "quality_counts": dict(qualities),
        "missing_dates": missing_dates,
        "daily_rows": daily_rows,
        "ride_rows": rides,
        "weather_classes": weather_classes,
        "flag_summaries": flag_summaries,
        "temperature_bins": temperature_bins,
        "precipitation_bins": precipitation_bins,
        "sunshine_bins": sunshine_bins,
        "wind_bins": wind_bins,
        "ride_temperature_bins": ride_temperature_bins,
        "ride_wind_bins": ride_wind_bins,
        "ride_radiation_bins": ride_radiation_bins,
        "ride_conditions": ride_conditions,
        "daily_correlations": daily_correlations,
        "ride_correlations": ride_correlations,
        "daily_model": daily_model,
        "speed_model": speed_model,
    }


def _format_number(value: float | None, digits: int = 1, suffix: str = "") -> str:
    if value is None:
        return "–"
    return f"{float(value):.{digits}f}{suffix}"


def _format_p(value: float | None) -> str:
    if value is None:
        return "–"
    if value < 0.001:
        return "<0.001"
    return f"{value:.3f}"


def _p_inline(value: float | None) -> str:
    if value is None:
        return "p=–"
    if value < 0.001:
        return "p<0.001"
    return f"p={value:.3f}"


def _format_signed(value: float | None, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "–"
    return f"{float(value):+.{digits}f}{suffix}"


def _table_daily_groups(groups: list[dict], header: str) -> list[str]:
    lines = [
        header,
        "|---|---:|---:|---:|---:|---:|",
    ]
    for group in groups:
        lines.append(
            f"| {group['label']} | {group['n']} | "
            f"{_format_number(group['active_share'] * 100 if group['active_share'] is not None else None, 0, '%')} | "
            f"{_format_number(group['median_daily_km'])} | "
            f"{_format_number(group['median_active_day_km'])} | "
            f"{_format_number(group['mean_daily_km'])} |"
        )
    return lines


def _correlation_lines(groups: list[dict]) -> list[str]:
    lines = ["| Variable | n | Spearman ρ | p |", "|---|---:|---:|---:|"]
    for item in groups:
        lines.append(
            f"| {item['label']} | {item['n']} | "
            f"{_format_signed(item['rho'], 3)} | "
            f"{_format_p(item['p_value'])} |"
        )
    return lines


def _model_lines(model: dict | None) -> list[str]:
    if not model:
        return ["No adjusted model could be fitted (insufficient data)."]
    lines = [
        f"n = {model['n']} observations across {model['months']} month-year groups; "
        f"R² = {_format_number(model['r2'], 3)}. Coefficients are associations, not causal effects.",
        "",
        "| Term | Estimate | SE | 95% CI | p |",
        "|---|---:|---:|---:|---:|",
    ]
    for coefficient in model["coefficients"]:
        name = MODEL_LABELS.get(coefficient["name"], coefficient["name"])
        lines.append(
            f"| {name} | {_format_signed(coefficient['estimate'], 2)} | "
            f"{_format_number(coefficient['se'], 2)} | "
            f"{_format_signed(coefficient['ci_low'], 2)} to "
            f"{_format_signed(coefficient['ci_high'], 2)} | "
            f"{_format_p(coefficient['p_value'])} |"
        )
    return lines


def _find_group(groups: list[dict], label: str) -> dict | None:
    for group in groups:
        if group.get("label") == label:
            return group
    return None


def _find_correlation(groups: list[dict], label: str) -> dict | None:
    for item in groups:
        if item.get("label") == label:
            return item
    return None


def render_weather_summary(analysis: dict) -> str:
    meta = analysis["metadata"]
    start = analysis["start"]
    end = analysis["end"]
    zero_days = analysis["days"] - analysis["active_days"]
    temp_cold = _find_group(analysis["temperature_bins"], "<0 °C")
    temp_warm = _find_group(analysis["temperature_bins"], "≥25 °C")
    temp_20 = _find_group(analysis["temperature_bins"], "20–25 °C")
    sunny = _find_group(analysis["weather_classes"], "Dry & sunny")
    cloudy = _find_group(analysis["weather_classes"], "Dry & cloudy")
    rain = _find_group(analysis["weather_classes"], "Rain")
    snow = _find_group(analysis["weather_classes"], "Snow")
    ice = _find_group(analysis["weather_classes"], "Ice / freezing rain")
    freezing = _find_group(analysis["flag_summaries"], "Freezing day (min ≤ 0 °C)")
    ice_risk = _find_group(
        analysis["flag_summaries"], "Ice-risk day (min ≤ 0 °C & precip ≥ 0.2 mm)"
    )
    dry_rides = _find_group(analysis["ride_conditions"], "Dry")
    wet_rides = _find_group(analysis["ride_conditions"], "Rain / wet")
    snow_rides = _find_group(analysis["ride_conditions"], "Snow")
    temp_corr = _find_correlation(analysis["daily_correlations"], "Mean temperature")
    rain_corr = _find_correlation(analysis["daily_correlations"], "Precipitation")
    sun_corr = _find_correlation(analysis["daily_correlations"], "Sunshine fraction")
    temp_speed_corr = _find_correlation(
        analysis["ride_correlations"], "Ride temperature"
    )
    rain_speed_corr = _find_correlation(
        analysis["ride_correlations"], "Ride precipitation"
    )
    daily_model = analysis["daily_model"]
    speed_model = analysis["speed_model"]
    daily_coefs = {
        coefficient["name"]: coefficient
        for coefficient in (daily_model or {}).get("coefficients", [])
    }
    speed_coefs = {
        coefficient["name"]: coefficient
        for coefficient in (speed_model or {}).get("coefficients", [])
    }

    lines = [
        "# Historical weather and cycling in Leipzig",
        "",
        f"Weather source: **{meta['source']}** via {meta['provider']} for "
        f"{meta['location']} (requested {meta['requested_latitude']:.4f} N, "
        f"{meta['requested_longitude']:.4f} E; ERA5 grid point "
        f"{meta['grid_latitude']}, {meta['grid_longitude']}, elevation "
        f"{meta['elevation_m']} m; timezone {meta['timezone']}). Period: "
        f"**{start.isoformat()} to {end.isoformat()}**.",
        "",
        "Daily weather is the local calendar-day aggregate; ride-level weather is "
        "duration-weighted from hourly data over each ride's local start/end "
        "window. Daily ride length covers every calendar day in the activity "
        "archive period, including days with no recorded ride. Speeds are "
        "moving-time average speeds from archived ride metrics.",
        "",
        f"Data scope: **{analysis['days']} calendar days**, "
        f"**{analysis['active_days']} with at least one ride** "
        f"({analysis['active_days'] / analysis['days'] * 100:.0f}% active), "
        f"**{analysis['rides']} rides**, **{analysis['total_km']:.1f} km**. "
        f"Recorded Strava rides: {analysis['recorded_rides']}; Timeline/map-matched "
        f"supply the rest. Daily median among ride days is "
        f"**{_format_number(_median([row['distance_km'] for row in analysis['daily_rows'] if row['active_day']]))} km**; "
        f"{zero_days} calendar days have no ride.",
        "",
        "### Key findings",
        "",
    ]

    if temp_cold and temp_warm:
        lines.append(
            f"- **Temperature / daily distance:** median daily distance rises from "
            f"{_format_number(temp_cold['median_daily_km'])} km/day below 0 °C "
            f"(n={temp_cold['n']}) to "
            f"{_format_number(temp_warm['median_daily_km'])} km/day at ≥25 °C "
            f"(n={temp_warm['n']}); 20–25 °C is "
            f"{_format_number(temp_20['median_daily_km']) if temp_20 else '–'} km/day. "
            f"Spearman ρ (all calendar days) = {_format_signed(temp_corr['rho']) if temp_corr else '–'}."
        )
    if sunny and rain and snow:
        lines.append(
            f"- **Weather type / daily distance:** median daily distance is "
            f"{_format_number(sunny['median_daily_km'])} km on dry sunny days "
            f"(n={sunny['n']}), {_format_number(cloudy['median_daily_km']) if cloudy else '–'} km "
            f"on dry cloudy days (n={cloudy['n'] if cloudy else 0}), "
            f"{_format_number(rain['median_daily_km'])} km on rain days (n={rain['n']}), "
            f"and {_format_number(snow['median_daily_km'])} km on snow days (n={snow['n']})."
        )
    if ice:
        active_text = _format_number(
            ice["active_share"] * 100 if ice["active_share"] is not None else None,
            0,
            "%",
        )
        lines.append(
            f"- **Ice / freezing rain:** only {ice['n']} days fall in the "
            f"freezing-rain/ice-risk class (median {_format_number(ice['median_daily_km'])} km/day; "
            f"{active_text} active). Freezing days (min ≤ 0 °C) are more common "
            f"(n={freezing['n'] if freezing else '–'}, median "
            f"{_format_number(freezing['median_daily_km']) if freezing else '–'} km/day); "
            f"ice-risk days with precipitation ≥0.2 mm number {ice_risk['n'] if ice_risk else '–'}."
        )
    if dry_rides and wet_rides:
        lines.append(
            f"- **Rain / speed:** median moving speed is "
            f"{_format_number(dry_rides['median_speed_kmh'])} km/h on dry rides "
            f"(n={dry_rides['n']}) versus {_format_number(wet_rides['median_speed_kmh'])} km/h "
            f"on rides with rain/wet weather (n={wet_rides['n']}), a difference of "
            f"{_format_signed((wet_rides['median_speed_kmh'] or 0) - (dry_rides['median_speed_kmh'] or 0))} km/h. "
            f"Wet rides are also longer on average (median "
            f"{_format_number(wet_rides['median_distance_km'])} vs "
            f"{_format_number(dry_rides['median_distance_km'])} km dry), so the "
            f"comparison mixes ride purposes. Snow was encountered on only "
            f"{snow_rides['n'] if snow_rides else 0} rides."
        )
    if daily_model and speed_model and "temp_10c" in daily_coefs and "rain_day" in daily_coefs:
        temp_coef = daily_coefs["temp_10c"]
        rain_coef = daily_coefs["rain_day"]
        sun_coef = daily_coefs.get("sunshine_fraction")
        wet_coef = speed_coefs.get("ride_wet")
        lines.append(
            f"- **Adjusted within-month associations:** a 10 °C warmer day is "
            f"associated with {_format_signed(temp_coef['estimate'], 1)} km more daily "
            f"riding (95% CI {_format_signed(temp_coef['ci_low'], 1)} to "
            f"{_format_signed(temp_coef['ci_high'], 1)}; {_p_inline(temp_coef['p_value'])}). "
            f"A rain day is associated with {_format_signed(rain_coef['estimate'], 1)} km "
            f"(95% CI {_format_signed(rain_coef['ci_low'], 1)} to "
            f"{_format_signed(rain_coef['ci_high'], 1)}; {_p_inline(rain_coef['p_value'])}). "
            f"Sunshine is positive but less certain "
            f"({_format_signed(sun_coef['estimate'], 1) if sun_coef else '–'} km per full "
            f"sunshine-fraction unit, "
            f"{_p_inline(sun_coef['p_value']) if sun_coef else 'p=–'}). "
            f"For ride speed, wet weather is associated with "
            f"{_format_signed(wet_coef['estimate'], 2) if wet_coef else '–'} km/h "
            f"({_p_inline(wet_coef['p_value']) if wet_coef else 'p=–'}); temperature "
            f"has no clear adjusted speed association."
        )
    else:
        lines.append(
            "- Adjusted models were not available for this date range/selection; "
            "see the descriptive tables below."
        )

    lines += [
        "",
        "## Daily distance by weather class",
        "",
        "Classes are mutually exclusive in this priority order: snow "
        f"(snowfall > {SNOW_DAY_CM:g} cm), ice/freezing rain (min ≤ 0 °C and "
        f"precip ≥ {ICE_PRECIP_MM:g} mm, excluding snow), rain "
        f"(precip ≥ {RAIN_DAY_MM:g} mm), dry & sunny (precip < {ICE_PRECIP_MM:g} mm "
        f"and sunshine fraction ≥ {SUNNY_FRACTION:g}), otherwise dry & cloudy.",
        "",
        "“Median km/day” includes zero-ride days; “median km/ride day” uses only "
        "active days.",
        "",
    ]
    lines += _table_daily_groups(
        analysis["weather_classes"],
        "| Weather class | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [
        "",
        "## Daily distance by temperature",
        "",
    ]
    lines += _table_daily_groups(
        analysis["temperature_bins"],
        "| Mean temperature bin | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [
        "",
        "## Daily distance by precipitation, sunshine and wind",
        "",
        "Sunshine fraction = ERA5 sunshine duration / daylight duration. Wind is "
        "the daily maximum 10 m wind speed.",
        "",
    ]
    lines += _table_daily_groups(
        analysis["precipitation_bins"],
        "| Daily precipitation | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [""]
    lines += _table_daily_groups(
        analysis["sunshine_bins"],
        "| Sunshine fraction | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [""]
    lines += _table_daily_groups(
        analysis["wind_bins"],
        "| Daily max wind | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [
        "",
        "## Freezing, snow, rain and sun indicators (overlapping groups)",
        "",
    ]
    lines += _table_daily_groups(
        analysis["flag_summaries"],
        "| Indicator | Days | Active share | Median km/day | Median km/ride day | Mean km/day |",
    )
    lines += [
        "",
        "## Ride speed by ride-time weather",
        "",
        "Ride weather is weighted by hourly overlap with the ride's local start "
        "and end. The same ride can contain dry and wet intervals; ‘Rain / wet’ "
        f"means precipitation ≥ {RIDE_WET_MM:g} mm during the ride, and snow is "
        f"listed separately when snowfall > {RIDE_SNOW_CM:g} cm.",
        "",
        "| Ride condition | Rides | Median speed (km/h) | Mean speed (km/h) | IQR (km/h) | Median ride km |",
    ]
    for group in analysis["ride_conditions"]:
        lines.append(
            f"| {group['label']} | {group['n']} | "
            f"{_format_number(group['median_speed_kmh'])} | "
            f"{_format_number(group['mean_speed_kmh'])} | "
            f"{_format_number(group['speed_q25_kmh'])}–{_format_number(group['speed_q75_kmh'])} | "
            f"{_format_number(group['median_distance_km'])} |"
        )
    lines += [
        "",
        "### Speed by ride-time temperature",
        "",
        "| Ride temperature bin | Rides | Median speed (km/h) | Mean speed (km/h) | Median ride km |",
        "|---|---:|---:|---:|---:|",
    ]
    for group in analysis["ride_temperature_bins"]:
        if not group["n"]:
            continue
        lines.append(
            f"| {group['label']} | {group['n']} | "
            f"{_format_number(group['median_speed_kmh'])} | "
            f"{_format_number(group['mean_speed_kmh'])} | "
            f"{_format_number(group['median_distance_km'])} |"
        )
    lines += [
        "",
        "### Speed by ride-time wind and solar radiation",
        "",
        "| Ride-time bin | Rides | Median speed (km/h) | Mean speed (km/h) |",
        "|---|---:|---:|---:|",
    ]
    for group in analysis["ride_wind_bins"]:
        if not group["n"]:
            continue
        lines.append(
            f"| Wind {group['label']} | {group['n']} | "
            f"{_format_number(group['median_speed_kmh'])} | "
            f"{_format_number(group['mean_speed_kmh'])} |"
        )
    for group in analysis["ride_radiation_bins"]:
        if not group["n"]:
            continue
        lines.append(
            f"| Solar {group['label']} | {group['n']} | "
            f"{_format_number(group['median_speed_kmh'])} | "
            f"{_format_number(group['mean_speed_kmh'])} |"
        )
    lines += [
        "",
        "## Rank correlations (descriptive)",
        "",
        "Spearman rank correlations; p-values are unadjusted and observations "
        "are not independent across nearby days/seasons.",
        "",
        "### Daily distance vs daily weather",
        "",
    ]
    lines += _correlation_lines(analysis["daily_correlations"])
    lines += [
        "",
        "### Ride average speed vs ride-time weather",
        "",
    ]
    lines += _correlation_lines(analysis["ride_correlations"])
    lines += [
        "",
        "## Adjusted within-month models (exploratory)",
        "",
        "OLS with month-year fixed effects and weekday/weekend controls. These "
        "models absorb broad seasonality but cannot remove all confounding "
        "(fitness, bike availability, trip purpose, route choice, missing days). "
        "They are included as a sanity check on the raw relationships, not as "
        "causal estimates.",
        "",
        "### Daily distance (km/day)",
        "",
    ]
    lines += _model_lines(analysis["daily_model"])
    lines += [
        "",
        "### Ride average speed (km/h)",
        "",
    ]
    lines += _model_lines(analysis["speed_model"])
    lines += [
        "",
        "## Caveats and interpretation",
        "",
        f"- The activity archive starts on {start.isoformat()}; days with no "
        "recorded ride in the period are counted as 0 km, but they can reflect "
        "travel, illness, missing Timeline/Strava coverage or simply no ride, "
        "not only weather.",
        "- This is an observational archive. Warm/sunny days coincide with "
        "season, daylight, holidays, fitness and bike availability. The "
        "within-month models are a partial control, not a causal design.",
        "- Daily weather is a city-wide ERA5 grid estimate, not a measurement at "
        "the rider's exact location or exact ride hour. Ride-level speed uses "
        "hourly data weighted over each ride, but wind direction/headwind is not "
        "modelled. The precipitation-bin medians are not monotonic: the "
        "heaviest-rain bin can include long rides in wet weather, while the "
        "continuous precipitation correlation is negative.",
        "- Wet rides are longer on average than dry rides, consistent with wet "
        "rides including more commutes/longer trips rather than a random sample "
        "of ride types; the speed comparison is descriptive and adjusted only "
        "for month, weekend, source and other weather terms.",
        "- Timeline/map-matched speeds are estimated from sparse anchors; "
        "recorded Strava rides start only in mid-2026 and provide measured "
        "speeds. Source composition changed over the archive period, so speed "
        "comparisons should be read with that caveat (the speed model includes "
        "a recorded-source control).",
        "- Open-Meteo's ERA5 sunshine duration is model-derived and its "
        "absolute hours can differ from a local station; the relative sunshine "
        "contrasts and solar-radiation variable are more meaningful than the "
        "absolute sunshine-hour totals.",
        "- Snow and especially freezing-rain/ice-risk classes have small sample "
        "sizes; their medians are descriptive and uncertain.",
        "",
    ]
    if analysis["missing_dates"]:
        lines += [
            "Missing weather dates: " + ", ".join(analysis["missing_dates"]),
            "",
        ]
    return "\n".join(lines)


def write_daily_csv(path: str | Path, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "date",
        "weekday",
        "weekday_name",
        "is_weekend",
        "year_month",
        "weather_class",
        "temp_mean_c",
        "temp_min_c",
        "temp_max_c",
        "apparent_temp_c",
        "precipitation_mm",
        "rain_mm",
        "snowfall_cm",
        "precipitation_hours",
        "sunshine_hours",
        "daylight_hours",
        "sunshine_fraction",
        "solar_radiation_mj_m2",
        "wind_max_kmh",
        "gust_max_kmh",
        "cloud_cover_pct",
        "weather_code",
        "freezing_day",
        "ice_risk_day",
        "snow_day",
        "rain_day",
        "active_day",
        "rides",
        "distance_km",
        "moving_min",
        "avg_speed_kmh",
    ]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "date": row["date"].isoformat(),
                    "weekday": row["weekday"],
                    "weekday_name": row["weekday_name"],
                    "is_weekend": "1" if row["is_weekend"] else "0",
                    "year_month": row["year_month"],
                    "weather_class": row["weather_class"],
                    "temp_mean_c": _round(row["temp_mean_c"], 2),
                    "temp_min_c": _round(row["temp_min_c"], 2),
                    "temp_max_c": _round(row["temp_max_c"], 2),
                    "apparent_temp_c": _round(row["apparent_temp_c"], 2),
                    "precipitation_mm": _round(row["precipitation_mm"], 2),
                    "rain_mm": _round(row["rain_mm"], 2),
                    "snowfall_cm": _round(row["snowfall_cm"], 2),
                    "precipitation_hours": _round(row["precipitation_hours"], 1),
                    "sunshine_hours": _round(row["sunshine_hours"], 2),
                    "daylight_hours": _round(row["daylight_hours"], 2),
                    "sunshine_fraction": _round(row["sunshine_fraction"], 3),
                    "solar_radiation_mj_m2": _round(row["solar_radiation_mj_m2"], 2),
                    "wind_max_kmh": _round(row["wind_max_kmh"], 1),
                    "gust_max_kmh": _round(row["gust_max_kmh"], 1),
                    "cloud_cover_pct": _round(row["cloud_cover_pct"], 1),
                    "weather_code": row["weather_code"],
                    "freezing_day": "1" if row["freezing_day"] else "0",
                    "ice_risk_day": "1" if row["ice_risk_day"] else "0",
                    "snow_day": "1" if row["snow_day"] else "0",
                    "rain_day": "1" if row["rain_day"] else "0",
                    "active_day": "1" if row["active_day"] else "0",
                    "rides": row["rides"],
                    "distance_km": _round(row["distance_km"], 3),
                    "moving_min": _round(row["moving_min"], 2),
                    "avg_speed_kmh": _round(row["avg_speed_kmh"], 2),
                }
            )
    return path


def write_rides_csv(path: str | Path, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "activity_id",
        "date",
        "start",
        "end",
        "source",
        "route_quality",
        "recorded",
        "distance_km",
        "moving_time_s",
        "avg_speed_kmh",
        "start_hour",
        "weekend",
        "ride_temp_c",
        "ride_apparent_c",
        "ride_precip_mm",
        "ride_rain_mm",
        "ride_snow_cm",
        "ride_wind_kmh",
        "ride_gust_kmh",
        "ride_radiation_wm2",
        "ride_sun_fraction",
        "ride_cloud_pct",
        "ride_humidity_pct",
        "ride_wet",
    ]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "activity_id": row["activity_id"],
                    "date": row["date"].isoformat(),
                    "start": row["start"],
                    "end": row["end"],
                    "source": row["source"],
                    "route_quality": row["route_quality"],
                    "recorded": "1" if row["recorded"] else "0",
                    "distance_km": _round(row["distance_km"], 3),
                    "moving_time_s": int(round(row["moving_time_s"])),
                    "avg_speed_kmh": _round(row["avg_speed_kmh"], 2),
                    "start_hour": row["start_hour"],
                    "weekend": "1" if row["weekend"] else "0",
                    "ride_temp_c": _round(row["ride_temp_c"], 2),
                    "ride_apparent_c": _round(row["ride_apparent_c"], 2),
                    "ride_precip_mm": _round(row["ride_precip_mm"], 3),
                    "ride_rain_mm": _round(row["ride_rain_mm"], 3),
                    "ride_snow_cm": _round(row["ride_snow_cm"], 2),
                    "ride_wind_kmh": _round(row["ride_wind_kmh"], 1),
                    "ride_gust_kmh": _round(row["ride_gust_kmh"], 1),
                    "ride_radiation_wm2": _round(row["ride_radiation_wm2"], 1),
                    "ride_sun_fraction": _round(row["ride_sun_fraction"], 3),
                    "ride_cloud_pct": _round(row["ride_cloud_pct"], 1),
                    "ride_humidity_pct": _round(row["ride_humidity_pct"], 1),
                    "ride_wet": ""
                    if row["ride_wet"] is None
                    else ("1" if row["ride_wet"] in (1, True) else "0"),
                }
            )
    return path


def _require_matplotlib():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "weather plots need matplotlib. Install analysis extras in .venv "
            "or run with .venv/bin/python."
        ) from exc
    return plt


def _wrap_label(label: str, width: int = 11) -> str:
    if len(label) <= width:
        return label
    words = label.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if len(trial) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return "\n".join(lines)


def render_daily_distance_plot(analysis: dict, path: str | Path) -> Path:
    plt = _require_matplotlib()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    daily = analysis["daily_rows"]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8.8))
    ax = axes[0, 0]

    temps = [row["temp_mean_c"] for row in daily if row["temp_mean_c"] is not None]
    kms = [row["distance_km"] for row in daily if row["temp_mean_c"] is not None]
    ax.scatter(
        temps,
        kms,
        s=15,
        alpha=0.28,
        color="#4c78a8",
        edgecolors="none",
        label="Calendar day",
    )
    bins = [
        item
        for item in analysis["temperature_bins"]
        if item["n"] and item["mean_value"] is not None
    ]
    if bins:
        ax.plot(
            [item["mean_value"] for item in bins],
            [item["median_daily_km"] for item in bins],
            color="#d1495b",
            linewidth=2.0,
            marker="o",
            markersize=5,
            label="Median, all days",
        )
        active_bins = [
            item for item in bins if item["median_active_day_km"] is not None
        ]
        ax.plot(
            [item["mean_value"] for item in active_bins],
            [item["median_active_day_km"] for item in active_bins],
            color="#555555",
            linewidth=1.4,
            linestyle="--",
            marker="s",
            markersize=4,
            label="Median, ride days",
        )
    ax.axhline(0, color="#999999", linewidth=0.7)
    corr = _find_correlation(analysis["daily_correlations"], "Mean temperature")
    ax.text(
        0.02,
        0.97,
        f"n = {len(temps)} days; Spearman ρ = {corr['rho']:+.2f}"
        if corr and corr["rho"] is not None
        else f"n = {len(temps)} days",
        transform=ax.transAxes,
        va="top",
        fontsize=8,
        color="#333333",
    )
    ax.set_xlabel("Daily mean temperature (°C)")
    ax.set_ylabel("Daily distance (km)")
    ax.set_title("Daily ride distance vs. mean temperature")
    ax.grid(alpha=0.22)
    ax.set_axisbelow(True)
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 0.91))

    ax = axes[0, 1]
    classes = analysis["weather_classes"]
    labels = [item["label"] for item in classes]
    x = list(range(len(classes)))
    med_all = [item["median_daily_km"] or 0.0 for item in classes]
    med_active = [item["median_active_day_km"] for item in classes]
    colors = [WEATHER_CLASS_COLORS.get(label, "#8c8c8c") for label in labels]
    ax.bar(
        x,
        med_all,
        color=colors,
        edgecolor="#444444",
        linewidth=0.5,
        label="Median km/day (all days)",
    )
    ax.scatter(
        x,
        [value if value is not None else 0.0 for value in med_active],
        color="#111111",
        marker="D",
        s=24,
        zorder=4,
        label="Median km/ride day",
    )
    top = max(med_all + [value or 0.0 for value in med_active] + [1.0])
    for index, item in enumerate(classes):
        ax.text(
            index,
            max(item["median_daily_km"] or 0.0, item["median_active_day_km"] or 0.0)
            + top * 0.04,
            f"n={item['n']}; "
            f"{(item['active_share'] or 0) * 100:.0f}% active",
            ha="center",
            va="bottom",
            fontsize=7.5,
        )
    ax.set_xticks(x)
    ax.set_xticklabels([_wrap_label(label) for label in labels], fontsize=8)
    ax.set_ylabel("Distance (km/day)")
    ax.set_title("Daily distance by weather class")
    ax.set_ylim(0, top * 1.28)
    ax.grid(axis="y", alpha=0.22)
    ax.set_axisbelow(True)
    ax.legend(fontsize=7.5, loc="upper right")

    ax = axes[1, 0]
    bins = analysis["precipitation_bins"]
    x = list(range(len(bins)))
    values = [item["median_daily_km"] or 0.0 for item in bins]
    ax.bar(x, values, color="#5b8db8", edgecolor="#33556f", linewidth=0.5)
    top = max(values + [1.0])
    for index, item in enumerate(bins):
        ax.text(
            index,
            (item["median_daily_km"] or 0.0) + top * 0.04,
            f"n={item['n']}; {(item['active_share'] or 0) * 100:.0f}%",
            ha="center",
            va="bottom",
            fontsize=7.5,
        )
    ax.set_xticks(x)
    ax.set_xticklabels([item["label"] for item in bins], fontsize=8)
    ax.set_xlabel("Daily precipitation")
    ax.set_ylabel("Median daily distance (km)")
    ax.set_title("Daily distance by precipitation")
    ax.set_ylim(0, top * 1.25)
    ax.grid(axis="y", alpha=0.22)
    ax.set_axisbelow(True)

    ax = axes[1, 1]
    bins = analysis["sunshine_bins"]
    x = list(range(len(bins)))
    values = [item["median_daily_km"] or 0.0 for item in bins]
    ax.bar(x, values, color="#e6ab02", edgecolor="#8a6700", linewidth=0.5)
    top = max(values + [1.0])
    for index, item in enumerate(bins):
        ax.text(
            index,
            (item["median_daily_km"] or 0.0) + top * 0.04,
            f"n={item['n']}; {(item['active_share'] or 0) * 100:.0f}%",
            ha="center",
            va="bottom",
            fontsize=7.5,
        )
    ax.set_xticks(x)
    ax.set_xticklabels([item["label"] for item in bins], fontsize=8)
    ax.set_xlabel("Sunshine fraction (sunshine / daylight)")
    ax.set_ylabel("Median daily distance (km)")
    ax.set_title("Daily distance by sunshine fraction")
    ax.set_ylim(0, top * 1.25)
    ax.grid(axis="y", alpha=0.22)
    ax.set_axisbelow(True)

    meta = analysis["metadata"]
    fig.text(
        0.01,
        0.01,
        f"Weather: {meta['source']}, {meta['location']} grid "
        f"({meta['grid_latitude']}, {meta['grid_longitude']}), "
        f"{analysis['start'].isoformat()} to {analysis['end'].isoformat()}. "
        f"Daily distance includes zero-ride days ({analysis['days']} calendar days; "
        f"{analysis['active_days']} active). Bins show medians; n and active share "
        "are annotated.",
        fontsize=7.3,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.035, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def render_speed_weather_plot(analysis: dict, path: str | Path) -> Path:
    plt = _require_matplotlib()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rides = analysis["ride_rows"]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8.8))

    ax = axes[0, 0]
    pairs = [
        (row["ride_temp_c"], row["avg_speed_kmh"])
        for row in rides
        if row.get("ride_temp_c") is not None and row.get("avg_speed_kmh") is not None
    ]
    if pairs:
        ax.scatter(
            [pair[0] for pair in pairs],
            [pair[1] for pair in pairs],
            s=14,
            alpha=0.25,
            color="#4c78a8",
            edgecolors="none",
            label="Ride",
        )
    bins = [
        item
        for item in analysis["ride_temperature_bins"]
        if item["n"] and item["mean_value"] is not None
    ]
    if bins:
        ax.plot(
            [item["mean_value"] for item in bins],
            [item["median_speed_kmh"] for item in bins],
            color="#d1495b",
            linewidth=2.0,
            marker="o",
            markersize=5,
            label="Median by bin",
        )
    corr = _find_correlation(analysis["ride_correlations"], "Ride temperature")
    ax.text(
        0.02,
        0.97,
        f"n = {len(pairs)} rides; Spearman ρ = {corr['rho']:+.2f}"
        if corr and corr["rho"] is not None
        else f"n = {len(pairs)} rides",
        transform=ax.transAxes,
        va="top",
        fontsize=8,
        color="#333333",
    )
    ax.set_xlabel("Ride-time temperature (°C)")
    ax.set_ylabel("Average moving speed (km/h)")
    ax.set_title("Ride speed vs. ride-time temperature")
    ax.grid(alpha=0.22)
    ax.set_axisbelow(True)
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 0.91))

    ax = axes[0, 1]
    conditions = analysis["ride_conditions"]
    x = list(range(len(conditions)))
    values = [item["median_speed_kmh"] or 0.0 for item in conditions]
    errors_low = [
        max(0.0, (item["median_speed_kmh"] or 0.0) - (item["speed_q25_kmh"] or 0.0))
        for item in conditions
    ]
    errors_high = [
        max(0.0, (item["speed_q75_kmh"] or 0.0) - (item["median_speed_kmh"] or 0.0))
        for item in conditions
    ]
    colors = ["#e6ab02", "#4c78a8", "#79b7d1"][: len(conditions)]
    ax.bar(
        x,
        values,
        color=colors,
        edgecolor="#444444",
        linewidth=0.5,
        yerr=[errors_low, errors_high],
        capsize=4,
        error_kw={"ecolor": "#333333", "elinewidth": 1.0},
    )
    top = max(values + [1.0])
    for index, item in enumerate(conditions):
        ax.text(
            index,
            (item["median_speed_kmh"] or 0.0) + top * 0.05,
            f"{_format_number(item['median_speed_kmh'])} km/h\nn={item['n']}",
            ha="center",
            va="bottom",
            fontsize=7.8,
        )
    ax.set_xticks(x)
    ax.set_xticklabels([item["label"] for item in conditions], fontsize=8)
    ax.set_ylabel("Median speed (km/h)")
    ax.set_title("Ride speed by ride-time rain/snow")
    ax.set_ylim(0, top * 1.30)
    ax.grid(axis="y", alpha=0.22)
    ax.set_axisbelow(True)

    ax = axes[1, 0]
    pairs = [
        (row["ride_wind_kmh"], row["avg_speed_kmh"])
        for row in rides
        if row.get("ride_wind_kmh") is not None and row.get("avg_speed_kmh") is not None
    ]
    if pairs:
        ax.scatter(
            [pair[0] for pair in pairs],
            [pair[1] for pair in pairs],
            s=14,
            alpha=0.25,
            color="#4c78a8",
            edgecolors="none",
            label="Ride",
        )
    bins = [
        item
        for item in analysis["ride_wind_bins"]
        if item["n"] and item["mean_value"] is not None
    ]
    if bins:
        ax.plot(
            [item["mean_value"] for item in bins],
            [item["median_speed_kmh"] for item in bins],
            color="#d1495b",
            linewidth=2.0,
            marker="o",
            markersize=5,
            label="Median by bin",
        )
    corr = _find_correlation(analysis["ride_correlations"], "Ride wind")
    ax.text(
        0.02,
        0.97,
        f"n = {len(pairs)} rides; Spearman ρ = {corr['rho']:+.2f}"
        if corr and corr["rho"] is not None
        else f"n = {len(pairs)} rides",
        transform=ax.transAxes,
        va="top",
        fontsize=8,
        color="#333333",
    )
    ax.set_xlabel("Mean wind speed during ride (km/h)")
    ax.set_ylabel("Average moving speed (km/h)")
    ax.set_title("Ride speed vs. ride-time wind")
    ax.grid(alpha=0.22)
    ax.set_axisbelow(True)
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 0.91))

    ax = axes[1, 1]
    bins = analysis["ride_radiation_bins"]
    x = list(range(len(bins)))
    values = [item["median_speed_kmh"] or 0.0 for item in bins]
    ax.bar(x, values, color="#e6ab02", edgecolor="#8a6700", linewidth=0.5)
    top = max(values + [1.0])
    for index, item in enumerate(bins):
        ax.text(
            index,
            (item["median_speed_kmh"] or 0.0) + top * 0.05,
            f"{_format_number(item['median_speed_kmh'])} km/h\nn={item['n']}",
            ha="center",
            va="bottom",
            fontsize=7.8,
        )
    ax.set_xticks(x)
    ax.set_xticklabels([item["label"] for item in bins], fontsize=7.5)
    ax.set_xlabel("Ride-time solar radiation")
    ax.set_ylabel("Median speed (km/h)")
    ax.set_title("Ride speed by ride-time solar radiation")
    ax.set_ylim(0, top * 1.30)
    ax.grid(axis="y", alpha=0.22)
    ax.set_axisbelow(True)

    meta = analysis["metadata"]
    fig.text(
        0.01,
        0.01,
        f"Weather: {meta['source']}, {meta['location']} hourly data; "
        f"{analysis['rides']} rides ({analysis['recorded_rides']} recorded Strava, "
        "Timeline/map-matched supply the rest). Speed is moving-time average; "
        "Timeline speeds are estimated, so source composition is a caveat.",
        fontsize=7.3,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.035, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def generate_weather_report(
    root: str | Path,
    *,
    out_dir: str | Path | None = None,
    start: date | str | None = None,
    end: date | str | None = None,
    cache_path: str | Path | None = None,
    refresh: bool = False,
    offline: bool = False,
    timeout: float = 90.0,
) -> dict:
    root = Path(root)
    default_start, default_end = activity_date_range(root)
    start_date = parse_date(start) if start is not None else default_start
    end_date = parse_date(end) if end is not None else default_end
    if start_date > end_date:
        raise ValueError("--start must not be after --end")
    out = Path(out_dir) if out_dir else root / DEFAULT_OUT_DIR
    if not out.is_absolute():
        out = root / out
    cache = Path(cache_path) if cache_path else root / DEFAULT_CACHE_PATH
    if not cache.is_absolute():
        cache = root / cache
    payload = fetch_weather(
        start_date,
        end_date,
        cache,
        refresh=refresh,
        offline=offline,
        timeout=timeout,
    )
    analysis = analyze_weather(root, payload, start_date, end_date)
    out.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []
    generated.append(str(write_daily_csv(out / "weather_daily.csv", analysis["daily_rows"])))
    generated.append(str(write_rides_csv(out / "weather_rides.csv", analysis["ride_rows"])))
    summary_path = out / "summary.md"
    summary_path.write_text(render_weather_summary(analysis), encoding="utf-8")
    generated.append(str(summary_path))
    generated.append(
        str(
            render_daily_distance_plot(
                analysis, out / "daily_distance_by_weather.png"
            )
        )
    )
    generated.append(
        str(render_speed_weather_plot(analysis, out / "speed_by_weather.png"))
    )
    warnings: list[str] = []
    if analysis["missing_dates"]:
        warnings.append(
            f"weather missing for {len(analysis['missing_dates'])} dates "
            f"({analysis['missing_dates'][0]} .. {analysis['missing_dates'][-1]})"
        )
    return {
        "out_dir": str(out),
        "generated": generated,
        "warnings": warnings,
        "analysis": analysis,
        "cache_path": str(cache),
    }
