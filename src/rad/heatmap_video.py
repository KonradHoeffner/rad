from __future__ import annotations

import math
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .geo import haversine_m, read_gpx, split_track_segments
from .model import load_activity, local_end, local_start
from .util import LOCAL_TZ, parse_date

EARTH_CIRCUMFERENCE_M = 40_075_016.686
MONTH_NAMES = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]
MONTH_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun",
               "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
WEEKDAY_NAMES = [
    "Montag", "Dienstag", "Mittwoch", "Donnerstag",
    "Freitag", "Samstag", "Sonntag",
]

DEFAULT_CENTER_LAT = 51.292
DEFAULT_CENTER_LON = 12.375
DEFAULT_HEIGHT_KM = 12.5
DEFAULT_WIDTH = 3840
DEFAULT_HEIGHT = 2160
DEFAULT_POSTER_LONG_EDGE = 15360  # 16K UHD long edge for zoomable posters
MAX_POSTER_TILE_ZOOM = 16  # z16 already covers 16K width at the default viewport
POSTER_ASPECT_RATIO = math.sqrt(2.0)  # DIN A / ISO paper aspect, any print size
POSTER_ORIENTATIONS = ("landscape", "portrait", "both")
DEFAULT_FPS = 30
DEFAULT_DURATION_S = 60.0
DEFAULT_HALF_LIFE_DAYS = 45.0
DEFAULT_SAMPLE_STEP_M = 10.0
DEFAULT_ZOOM = 14
DEFAULT_HEAT_SCALE = 24.0
POSTER_ROUTE_WIDTH_FACTOR = 0.7  # thinner all-time routes for zoomed poster viewing
DEFAULT_ENCODER = "hevc_nvenc"
DEFAULT_CRF = 23
ENCODER_CHOICES = ("hevc_nvenc", "h264_nvenc", "libx265", "libx264")
_ENCODER_DEFAULT_PRESETS = {
    "hevc_nvenc": "p1",
    "h264_nvenc": "p1",
    "libx265": "fast",
    "libx264": "medium",
}


def resolution_label(width: int, height: int) -> str:
    if width >= 3840 and height >= 2160:
        return "4k"
    if width >= 2560 and height >= 1440:
        return "1440p"
    if width >= 1920 and height >= 1080:
        return "1080p"
    if width >= 1280 and height >= 720:
        return "720p"
    return f"{width}x{height}"


def default_video_path(
    root: str | Path, year_label: str, width: int, height: int
) -> Path:
    label = resolution_label(width, height)
    return Path(root) / "reports" / "video" / f"{year_label}-leipzig-heatmap-{label}.mp4"


def default_poster_path(
    out_path: str | Path, year_label: str, orientation: str = "landscape"
) -> Path:
    """Poster path independent of the video resolution in ``out_path``."""
    key = str(orientation).strip().lower()
    if key not in ("landscape", "portrait"):
        raise ValueError(
            f"unsupported poster orientation {orientation!r}; choose landscape or portrait"
        )
    path = Path(out_path)
    slug = year_label.replace("–", "-")
    suffix = "-portrait" if key == "portrait" else ""
    return path.with_name(f"{slug}-leipzig-heatmap-poster{suffix}.jpg")


def default_poster_dimensions(
    orientation: str = "landscape", long_edge: int = DEFAULT_POSTER_LONG_EDGE
) -> tuple[int, int]:
    """Poster size at DIN/ISO A aspect ratio, scaled to a 16K long edge."""
    if long_edge <= 0:
        raise ValueError("poster long edge must be positive")
    key = str(orientation).strip().lower()
    short_edge = max(1, round(long_edge / POSTER_ASPECT_RATIO))
    if key == "landscape":
        return long_edge, short_edge
    if key == "portrait":
        return short_edge, long_edge
    raise ValueError(
        f"unsupported poster orientation {orientation!r}; choose landscape or portrait"
    )


def save_poster_image(image, path: str | Path) -> None:
    """Save JPEG by default (compact for git); PNG/WebP follow the suffix."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        image.save(path, format="JPEG", quality=90, subsampling=2, optimize=True)
    elif suffix == ".webp":
        image.save(path, format="WEBP", quality=95, method=6)
    else:
        image.save(path, optimize=True)


def resolve_preset(encoder: str, preset: str | None) -> str:
    if encoder not in ENCODER_CHOICES:
        raise ValueError(
            f"unsupported encoder {encoder!r}; choose from {', '.join(ENCODER_CHOICES)}"
        )
    return preset or _ENCODER_DEFAULT_PRESETS[encoder]


def build_ffmpeg_command(
    out_path: str | Path,
    *,
    width: int,
    height: int,
    fps: int,
    title: str,
    encoder: str = DEFAULT_ENCODER,
    preset: str | None = None,
    crf: int = DEFAULT_CRF,
) -> list[str]:
    """Build the rawvideo -> MP4 ffmpeg command for the selected encoder."""
    resolved_preset = resolve_preset(encoder, preset)
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-an", "-c:v", encoder, "-preset", resolved_preset,
    ]
    if encoder.endswith("_nvenc"):
        command += [
            "-tune", "ll", "-rc", "vbr", "-cq", str(crf), "-b:v", "0",
        ]
        if encoder == "hevc_nvenc":
            command += ["-tag:v", "hvc1"]
    else:
        command += ["-crf", str(crf)]
        if encoder == "libx265":
            command += ["-tag:v", "hvc1"]
    command += [
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-metadata", f"title={title}", str(out_path),
    ]
    return command


def zoom_for_dimensions(viewport: MapViewport, width: int, height: int) -> int:
    """Smallest Web-Mercator zoom whose native tiles cover width x height."""
    mx0, mx1, my0, my1 = viewport.bounds
    span_x = mx1 - mx0
    span_y = my1 - my0
    needed = max(
        width / (span_x * 256.0) if span_x > 0 else 0,
        height / (span_y * 256.0) if span_y > 0 else 0,
    )
    if needed <= 0:
        return viewport.zoom
    return max(0, min(19, math.ceil(math.log2(needed))))


def lon_to_merc_x(lon: float) -> float:
    return (lon + 180.0) / 360.0


def lat_to_merc_y(lat: float) -> float:
    lat = max(-85.05112878, min(85.05112878, lat))
    rad = math.radians(lat)
    return (1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0


def merc_x_to_lon(x: float) -> float:
    return x * 360.0 - 180.0


def merc_y_to_lat(y: float) -> float:
    n = math.pi * (1.0 - 2.0 * y)
    return math.degrees(math.atan(math.sinh(n)))


@dataclass(frozen=True)
class MapViewport:
    """A 16:9-friendly Web-Mercator viewport around a centre point."""

    center_lat: float
    center_lon: float
    height_km: float
    aspect: float = 16.0 / 9.0
    zoom: int = DEFAULT_ZOOM

    @property
    def width_km(self) -> float:
        return self.height_km * self.aspect

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """(mx0, mx1, my0, my1) in normalised Web-Mercator coordinates."""
        # At the chosen latitude, one unit of normalised Mercator coordinate
        # spans cos(lat) of the equatorial circumference in ground distance.
        metres_per_unit = EARTH_CIRCUMFERENCE_M * math.cos(math.radians(self.center_lat))
        cx = lon_to_merc_x(self.center_lon)
        cy = lat_to_merc_y(self.center_lat)
        dx = self.width_km * 1000.0 / metres_per_unit
        dy = self.height_km * 1000.0 / metres_per_unit
        return (cx - dx / 2.0, cx + dx / 2.0, cy - dy / 2.0, cy + dy / 2.0)

    @property
    def lat_lon_bounds(self) -> tuple[float, float, float, float]:
        """(south, north, west, east) in degrees."""
        mx0, mx1, my0, my1 = self.bounds
        return (
            merc_y_to_lat(my1),
            merc_y_to_lat(my0),
            merc_x_to_lon(mx0),
            merc_x_to_lon(mx1),
        )

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        """Return fractional (x, y) in [0, 1] inside the viewport."""
        mx0, mx1, my0, my1 = self.bounds
        x = (lon_to_merc_x(lon) - mx0) / (mx1 - mx0)
        y = (lat_to_merc_y(lat) - my0) / (my1 - my0)
        return x, y


def _require_video_dependencies():
    try:
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "heatmap video needs numpy and Pillow plus ffmpeg. Install the analysis extras: "
            ".venv/bin/pip install pyyaml numpy scikit-learn matplotlib pillow"
        ) from exc
    return np, Image, ImageDraw, ImageFont


def _day_coordinate(moment: datetime, year_start: date) -> float:
    """Local wall-clock days since January 1 (DST-neutral)."""
    local = moment.astimezone(LOCAL_TZ)
    day_offset = (local.date() - year_start).days
    seconds = local.hour * 3600 + local.minute * 60 + local.second + local.microsecond / 1e6
    return day_offset + seconds / 86400.0


def format_day(day: date) -> str:
    return f"{day.day}. {MONTH_NAMES[day.month - 1]} {day.year}"


def format_int_de(value: float) -> str:
    """German thousands separator (12,661 -> 12.661)."""
    return f"{int(round(value)):,}".replace(",", ".")


def format_ride_count(count: int) -> str:
    return f"{format_int_de(count)} {'Fahrt' if count == 1 else 'Fahrten'}"


def available_activity_years(root: str | Path) -> list[int]:
    """Return years that have at least one curated activity YAML."""
    base = Path(root) / "activities"
    if not base.is_dir():
        return []
    years: list[int] = []
    for entry in base.iterdir():
        if entry.is_dir() and entry.name.isdigit() and any(entry.glob("*.yaml")):
            years.append(int(entry.name))
    return sorted(years)


def resolve_year_selection(
    root: str | Path,
    year: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[int]:
    """Resolve a single year, an explicit range, or all available years."""
    if year is not None and (start_year is not None or end_year is not None):
        raise ValueError("use either year or start_year/end_year, not both")
    if start_year is not None or end_year is not None:
        if start_year is None or end_year is None:
            raise ValueError("start_year and end_year must be provided together")
        if start_year > end_year:
            raise ValueError("start_year must not be after end_year")
        return list(range(start_year, end_year + 1))
    if year is not None:
        return [int(year)]
    years = available_activity_years(root)
    if not years:
        raise ValueError("no activity years found under activities/")
    return years


def format_year_range(years: list[int]) -> str:
    if len(years) == 1:
        return str(years[0])
    return f"{years[0]}–{years[-1]}"


def month_ticks(start_date: date, end_exclusive: date) -> list[dict]:
    """Clipped month spans and labels for the animation progress rail."""
    ticks: list[dict] = []
    cursor = date(start_date.year, start_date.month, 1)
    while cursor < end_exclusive:
        if cursor.month == 12:
            next_cursor = date(cursor.year + 1, 1, 1)
        else:
            next_cursor = date(cursor.year, cursor.month + 1, 1)
        span_start = max(cursor, start_date)
        span_end = min(next_cursor, end_exclusive)
        if span_end > span_start:
            ticks.append(
                {
                    "year": cursor.year,
                    "month": cursor.month,
                    "label": MONTH_SHORT[cursor.month - 1],
                    "start": span_start,
                    "end": span_end,
                }
            )
        cursor = next_cursor
    return ticks


def format_month_range(start_date: date, end_exclusive: date) -> str:
    last = end_exclusive - timedelta(days=1)
    if start_date.year == last.year:
        if start_date == date(start_date.year, 1, 1) and last == date(last.year, 12, 31):
            return str(start_date.year)
        return (
            f"{MONTH_NAMES[start_date.month - 1]}–"
            f"{MONTH_NAMES[last.month - 1]} {start_date.year}"
        )
    return (
        f"{MONTH_NAMES[start_date.month - 1]} {start_date.year} – "
        f"{MONTH_NAMES[last.month - 1]} {last.year}"
    )


def heat_decay(previous_t: float, current_t: float, half_life_days: float) -> float:
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    if current_t <= previous_t:
        return 1.0
    return math.exp(-math.log(2.0) * (current_t - previous_t) / half_life_days)


def sample_route(
    points,
    start_day: float,
    duration_day: float,
    step_m: float = DEFAULT_SAMPLE_STEP_M,
) -> list[tuple[float, float, float]]:
    """Resample a GPX track at roughly step_m and interpolate wall-clock days.

    The return value is a list of (lat, lon, time_days) tuples. Samples are
    spaced uniformly by distance so heat intensity does not depend on how
    densely the recording device logged GPS points.
    """
    if len(points) < 2 or step_m <= 0:
        return []

    runs = [run for run in split_track_segments(points) if len(run) >= 2]
    if not runs:
        return []

    total_m = 0.0
    for run in runs:
        total_m += sum(
            haversine_m(a.lat, a.lon, b.lat, b.lon)
            for a, b in zip(run, run[1:])
        )
    if total_m <= 0:
        return []

    def time_at(distance: float) -> float:
        return start_day + duration_day * (distance / total_m)

    result: list[tuple[float, float, float]] = []
    travelled = 0.0
    next_at = step_m
    for run_index, run in enumerate(runs):
        first = run[0]
        if run_index == 0:
            result.append((first.lat, first.lon, start_day))
        else:
            result.append((first.lat, first.lon, time_at(travelled)))
        run_start = travelled
        for a, b in zip(run, run[1:]):
            distance = haversine_m(a.lat, a.lon, b.lat, b.lon)
            if distance <= 0:
                continue
            while next_at <= travelled + distance:
                fraction_on_segment = (next_at - travelled) / distance
                lat = a.lat + (b.lat - a.lat) * fraction_on_segment
                lon = a.lon + (b.lon - a.lon) * fraction_on_segment
                result.append((lat, lon, time_at(next_at)))
                next_at += step_m
            travelled += distance
        last = run[-1]
        if (
            run_index == len(runs) - 1
            and total_m - (next_at - step_m) >= step_m * 0.25
        ):
            result.append((last.lat, last.lon, start_day + duration_day))
        elif run_index < len(runs) - 1 and travelled - run_start > 0:
            # Preserve each continuous run's endpoint without bridging to the
            # next run across a discontinuity.
            if not (
                result
                and result[-1][0] == last.lat
                and result[-1][1] == last.lon
            ):
                result.append((last.lat, last.lon, time_at(travelled)))
    return result


def collect_ride_tracks(
    root: str | Path,
    years: int | list[int],
    step_m: float = DEFAULT_SAMPLE_STEP_M,
    *,
    start_date: date | None = None,
    end_exclusive: date | None = None,
) -> tuple[list[dict], list[tuple[float, float, float]], date, date]:
    """Load activities and resampled route events for one or more years.

    The animation starts on the first day of the month containing the
    earliest selected ride (so a partial first year does not waste screen time)
    and ends at the start of the year after the last selected year.
    Returns ``(rides, samples, start_date, end_exclusive)``.
    """
    root = Path(root)
    years_list = [years] if isinstance(years, int) else sorted(set(int(y) for y in years))
    records: list[dict] = []
    for year in years_list:
        for path in sorted((root / "activities" / str(year)).glob("*.yaml")):
            activity = load_activity(path)
            route = activity.get("route") or {}
            route_file = route.get("file")
            if not route_file:
                continue
            gpx_path = path.parent / str(route_file)
            if not gpx_path.exists():
                continue
            try:
                start_local = local_start(activity)
                end_local = local_end(activity)
            except Exception:
                continue
            records.append(
                {
                    "path": path,
                    "activity": activity,
                    "gpx_path": gpx_path,
                    "start_local": start_local,
                    "end_local": end_local,
                }
            )
    if start_date is None:
        if records:
            earliest = min(item["start_local"] for item in records).date()
            start_date = earliest.replace(day=1)
        else:
            start_date = date(years_list[0], 1, 1)
    if end_exclusive is None:
        end_exclusive = date(max(years_list) + 1, 1, 1)

    rides: list[dict] = []
    samples: list[tuple[float, float, float]] = []
    for record in records:
        activity = record["activity"]
        start_local = record["start_local"]
        end_local = record["end_local"]
        start_day = _day_coordinate(start_local, start_date)
        end_day = _day_coordinate(end_local, start_date)
        if end_day < start_day:
            end_day = start_day
        duration_day = end_day - start_day

        metrics = activity.get("metrics") or {}
        distance_km = metrics.get("distance_km")
        if distance_km is None:
            distance_km = 0.0
        rides.append(
            {
                "id": activity.get("id") or record["path"].stem,
                "start_day": start_day,
                "distance_km": float(distance_km),
                "start_local": start_local,
                "year": start_local.year,
            }
        )

        points = read_gpx(record["gpx_path"])
        samples.extend(sample_route(points, start_day, duration_day, step_m=step_m))

    rides.sort(key=lambda item: item["start_day"])
    samples.sort(key=lambda item: item[2])
    return rides, samples, start_date, end_exclusive


# ---------------------------------------------------------------------------
# Tile basemap


ESRI_IMAGERY_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/"
    "MapServer/tile/{zoom}/{y}/{x}"
)
ESRI_LABELS_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/"
    "World_Dark_Gray_Reference/MapServer/tile/{zoom}/{y}/{x}"
)
TILE_LAYERS = ("imagery", "labels")
IMAGERY_SATURATION = 0.42
IMAGERY_BRIGHTNESS = 0.68
IMAGERY_CONTRAST = 1.04


def _tile_url(layer: str, zoom: int, x: int, y: int) -> str:
    if layer == "imagery":
        template = ESRI_IMAGERY_URL
    elif layer == "labels":
        template = ESRI_LABELS_URL
    else:
        raise ValueError(f"unknown tile layer: {layer!r}")
    return template.format(zoom=zoom, y=y, x=x)


def _fetch_tile(url: str, destination: Path, attempts: int = 4) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "rad-personal-bike-archive/0.1 (personal use)"},
            )
            with urllib.request.urlopen(request, timeout=25) as response:
                data = response.read()
            if not data:
                raise ValueError("empty tile response")
            temporary = destination.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(destination)
            return
        except Exception as exc:  # pragma: no cover - network dependent
            last_error = exc
            time.sleep(0.35 * (attempt + 1))
    raise RuntimeError(f"could not download map tile {url}: {last_error}")


def _load_tile(
    tile_dir: Path, layer: str, zoom: int, x: int, y: int, offline: bool
) -> bytes:
    cache_path = tile_dir / layer / str(zoom) / str(x) / f"{y}.png"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_bytes()
    if offline:
        raise RuntimeError(
            f"map tile {layer} {zoom}/{x}/{y} is not cached at {cache_path} "
            "and --offline was given"
        )
    _fetch_tile(_tile_url(layer, zoom, x, y), cache_path)
    return cache_path.read_bytes()


def build_basemap(
    viewport: MapViewport,
    width: int,
    height: int,
    tile_dir: str | Path,
    offline: bool = False,
    workers: int = 16,
):
    """Fetch/cache Esri World Imagery + labels and crop them to the viewport.

    Satellite imagery is desaturated and darkened so the thermal heat layer
    stays dominant; reference labels remain legible on top.
    """
    np, Image, _, _ = _require_video_dependencies()
    from io import BytesIO

    zoom = viewport.zoom
    world_pixels = (1 << zoom) * 256
    mx0, mx1, my0, my1 = viewport.bounds
    left = mx0 * world_pixels
    right = mx1 * world_pixels
    top = my0 * world_pixels
    bottom = my1 * world_pixels

    tx_min = math.floor(left / 256)
    tx_max = math.ceil(right / 256) - 1
    ty_min = math.floor(top / 256)
    ty_max = math.ceil(bottom / 256) - 1
    tile_dir = Path(tile_dir)

    coordinates = [
        (x, y)
        for y in range(ty_min, ty_max + 1)
        for x in range(tx_min, tx_max + 1)
    ]
    jobs = [(layer, x, y) for layer in TILE_LAYERS for x, y in coordinates]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tile_data = list(
            pool.map(
                lambda job: _load_tile(tile_dir, job[0], zoom, job[1], job[2], offline),
                jobs,
            )
        )
    data_by_key = {(job[0], job[1], job[2]): data for job, data in zip(jobs, tile_data)}

    canvas = Image.new("RGBA", ((tx_max - tx_min + 1) * 256, (ty_max - ty_min + 1) * 256))
    for x, y in coordinates:
        imagery = Image.open(BytesIO(data_by_key[("imagery", x, y)])).convert("RGB")
        rgb = np.asarray(imagery, dtype=np.float32)
        luminance = (
            rgb[:, :, 0] * 0.299 + rgb[:, :, 1] * 0.587 + rgb[:, :, 2] * 0.114
        )[:, :, None]
        muted = luminance + (rgb - luminance) * IMAGERY_SATURATION
        muted = (muted - 128.0) * IMAGERY_CONTRAST + 128.0
        muted = np.clip(muted * IMAGERY_BRIGHTNESS, 0, 255).astype(np.uint8)
        base = Image.fromarray(muted, "RGB").convert("RGBA")
        labels = Image.open(BytesIO(data_by_key[("labels", x, y)])).convert("RGBA")
        tile = Image.alpha_composite(base, labels)
        canvas.alpha_composite(tile, dest=((x - tx_min) * 256, (y - ty_min) * 256))

    crop_box = (
        left - tx_min * 256,
        top - ty_min * 256,
        right - tx_min * 256,
        bottom - ty_min * 256,
    )
    image = canvas.resize((width, height), Image.Resampling.LANCZOS, box=crop_box)
    return np.asarray(image.convert("RGB"))


# ---------------------------------------------------------------------------
# Rendering helpers


def _thermal_lut(np):
    """RGBA lookup table: blue (cool) -> cyan -> green -> yellow -> red -> white."""
    stops = [
        (0.00, (24, 58, 112), 0),
        (0.08, (31, 83, 171), 115),
        (0.20, (28, 145, 222), 195),
        (0.35, (34, 211, 238), 225),
        (0.50, (104, 224, 130), 238),
        (0.65, (238, 232, 74), 245),
        (0.80, (255, 156, 44), 250),
        (0.92, (245, 70, 54), 255),
        (1.00, (255, 243, 214), 255),
    ]
    positions = np.array([item[0] for item in stops], dtype=np.float32)
    reds = np.array([item[1][0] for item in stops], dtype=np.float32)
    greens = np.array([item[1][1] for item in stops], dtype=np.float32)
    blues = np.array([item[1][2] for item in stops], dtype=np.float32)
    alphas = np.array([item[2] for item in stops], dtype=np.float32)
    x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    lut = np.empty((256, 4), dtype=np.uint8)
    lut[:, 0] = np.clip(np.interp(x, positions, reds), 0, 255).astype(np.uint8)
    lut[:, 1] = np.clip(np.interp(x, positions, greens), 0, 255).astype(np.uint8)
    lut[:, 2] = np.clip(np.interp(x, positions, blues), 0, 255).astype(np.uint8)
    lut[:, 3] = np.clip(np.interp(x, positions, alphas), 0, 255).astype(np.uint8)
    return lut


def _stamp_kernel(np, sigma: float = 1.35, radius: int = 3):
    ys, xs = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    kernel = np.exp(-(xs * xs + ys * ys) / (2.0 * sigma * sigma))
    kernel = (kernel / kernel.max()).astype(np.float32)
    return xs.ravel(), ys.ravel(), kernel.ravel()


def _scaled_stamp_kernel(
    np,
    grid_width: int,
    reference_grid_width: int = 1920,
    width_factor: float = 1.0,
):
    """Scale the heat brush with grid resolution so lines keep their visual width."""
    if width_factor <= 0:
        raise ValueError("width_factor must be positive")
    scale = max(0.25, grid_width / reference_grid_width)
    sigma = 1.35 * scale * width_factor
    radius = max(1, int(math.ceil(3.0 * scale * width_factor)))
    offsets_x, offsets_y, kernel = _stamp_kernel(np, sigma=sigma, radius=radius)
    if width_factor != 1.0:
        # Preserve line brightness when the Gaussian brush is narrower.
        kernel = (kernel / width_factor).astype(np.float32)
    return offsets_x, offsets_y, kernel


def _font_candidates(bold: bool) -> list[str]:
    if bold:
        return [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/gnu-free/FreeSansBold.ttf",
            "/usr/share/fonts/gsfonts/NimbusSans-Bold.otf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    return [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/gnu-free/FreeSans.ttf",
        "/usr/share/fonts/gsfonts/NimbusSans-Regular.otf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]


def _load_font(ImageFont, size: int, bold: bool = False):
    for candidate in _font_candidates(bold):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def edge_anchor(
    viewport: MapViewport, lat: float, lon: float, margin: float = 0.025
) -> tuple[str, float, float]:
    """Where a point's direction from map centre crosses the viewport edge."""
    x, y = viewport.project(lat, lon)
    if margin <= x <= 1.0 - margin and margin <= y <= 1.0 - margin:
        return "inside", x, y
    dx, dy = x - 0.5, y - 0.5
    tx = (0.5 - margin) / abs(dx) if abs(dx) > 1e-12 else math.inf
    ty = (0.5 - margin) / abs(dy) if abs(dy) > 1e-12 else math.inf
    factor = min(tx, ty)
    ex = 0.5 + dx * factor
    ey = 0.5 + dy * factor
    if abs(ex - margin) < 1e-6:
        side = "west"
    elif abs(ex - (1.0 - margin)) < 1e-6:
        side = "east"
    elif abs(ey - margin) < 1e-6:
        side = "north"
    else:
        side = "south"
    return side, ex, ey


def route_edge_anchor(
    viewport: MapViewport, points, far_point
) -> tuple[str, float, float, float, float]:
    """Anchor an edge tag where the route crosses the viewport nearest its far point.

    Projecting the furthest point radially can land on a completely different
    edge than the road used to leave the map; using the actual track boundary
    crossing keeps the destination tag next to the ride.
    """
    south, north, west, east = viewport.lat_lon_bounds

    def inside(point) -> bool:
        return south <= point.lat <= north and west <= point.lon <= east

    crossings: list[tuple[float, float]] = []
    for run in split_track_segments(points):
        for a, b in zip(run, run[1:]):
            if inside(a) == inside(b):
                continue
            candidates: list[tuple[float, float]] = []
            dlat = b.lat - a.lat
            dlon = b.lon - a.lon
            if abs(dlat) > 1e-12:
                for lat_edge in (south, north):
                    t = (lat_edge - a.lat) / dlat
                    if 0.0 <= t <= 1.0:
                        lon = a.lon + t * dlon
                        if west - 1e-9 <= lon <= east + 1e-9:
                            candidates.append((lat_edge, lon))
            if abs(dlon) > 1e-12:
                for lon_edge in (west, east):
                    t = (lon_edge - a.lon) / dlon
                    if 0.0 <= t <= 1.0:
                        lat = a.lat + t * dlat
                        if south - 1e-9 <= lat <= north + 1e-9:
                            candidates.append((lat, lon_edge))
            crossings.extend(candidates)

    if crossings:
        crossing = min(
            crossings,
            key=lambda point: haversine_m(
                far_point.lat, far_point.lon, point[0], point[1]
            ),
        )
    else:
        crossing = (far_point.lat, far_point.lon)
    side, x, y = edge_anchor(viewport, crossing[0], crossing[1])
    return side, x, y, crossing[0], crossing[1]


def load_edge_destinations(
    root: str | Path, years: list[int], viewport: MapViewport
) -> list[dict]:
    """Load curated destination labels for notable rides leaving the viewport."""
    import yaml

    path = Path(root) / "map_annotations.yaml"
    if not path.exists():
        return []
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = document.get("edge_exits") or []
    selected = set(years)
    labels: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        activity_id = str(entry.get("activity_id") or "").strip()
        label = str(entry.get("label") or "").strip()
        if not activity_id or not label:
            continue
        year_digits = activity_id[:4]
        if not year_digits.isdigit() or int(year_digits) not in selected:
            continue
        year = int(year_digits)
        activity_path = Path(root) / "activities" / str(year) / f"{activity_id}.yaml"
        if not activity_path.exists():
            continue
        activity = load_activity(activity_path)
        route_file = (activity.get("route") or {}).get("file")
        if not route_file:
            continue
        gpx_path = activity_path.parent / str(route_file)
        if not gpx_path.exists():
            continue
        points = read_gpx(gpx_path)
        if not points:
            continue
        valid_points = [
            point
            for run in split_track_segments(points)
            if len(run) >= 2
            for point in run
        ]
        if not valid_points:
            continue
        far = max(
            valid_points,
            key=lambda point: haversine_m(
                viewport.center_lat, viewport.center_lon, point.lat, point.lon
            ),
        )
        side, x, y, exit_lat, exit_lon = route_edge_anchor(viewport, points, far)
        labels.append(
            {
                "activity_id": activity_id,
                "label": label,
                "side": side,
                "x": x,
                "y": y,
                "exit_lat": exit_lat,
                "exit_lon": exit_lon,
            }
        )
    return labels


def _build_static_overlay(
    Image, ImageDraw, ImageFont, width: int, height: int,
    years: list[int], start_date: date, end_exclusive: date,
    half_life_days: float, lut, edge_labels: list[dict] | None = None,
    include_legend: bool = True, all_time: bool = False,
    include_timeline: bool = True, compact_panels: bool = False,
):
    """Transparent HUD layer: title panel, optional legend, progress rail, attribution."""
    np, _, _, _ = _require_video_dependencies()
    scale = min(width / DEFAULT_WIDTH, height / DEFAULT_HEIGHT)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    def s(value: float) -> int:
        return max(1, int(round(value * scale)))

    # Subtle dark gradients at the top and bottom keep labels readable.
    gradient = np.zeros((height, width, 4), dtype=np.uint8)
    top_height = s(300)
    for y in range(top_height):
        alpha = int(120 * (1.0 - y / top_height) ** 1.5)
        gradient[y, :, 3] = alpha
    bottom_height = s(380)
    for offset in range(bottom_height):
        y = height - bottom_height + offset
        alpha = int(160 * (offset / bottom_height) ** 1.3)
        gradient[y, :, 3] = alpha
    overlay = Image.alpha_composite(overlay, Image.fromarray(gradient, "RGBA"))
    draw = ImageDraw.Draw(overlay, "RGBA")

    sans_bold = _load_font(ImageFont, s(60), bold=True)
    sans_semi = _load_font(ImageFont, s(42), bold=True)
    sans = _load_font(ImageFont, s(29))
    sans_small = _load_font(ImageFont, s(21))
    sans_label = _load_font(ImageFont, s(23), bold=True)
    sans_year = _load_font(ImageFont, s(20), bold=True)

    year_label = format_year_range(years)
    span_label = format_month_range(start_date, end_exclusive)

    # Title panel (top left).
    title = f"Konrad Fahrrad Leipzig {year_label}"
    title_width = draw.textlength(title, font=sans_bold)
    panel_x, panel_y = s(80), s(64)
    if compact_panels:
        panel_w, panel_h = int(round(title_width)) + s(80), s(112)
    else:
        panel_w, panel_h = s(1430), s(190)
    draw.rounded_rectangle(
        (panel_x, panel_y, panel_x + panel_w, panel_y + panel_h),
        radius=s(28) if not compact_panels else s(20),
        fill=(8, 13, 20, 178),
    )
    draw.text(
        (s(120), s(82) if not compact_panels else s(86)),
        title,
        font=sans_bold,
        fill=(244, 247, 251, 255),
    )
    if not compact_panels and not all_time:
        subtitle = f"Fahrrad-Heatmap · {span_label} · {half_life_days:g}-Tage-Verlauf"
        draw.text((s(123), s(164)), subtitle, font=sans, fill=(203, 213, 225, 255))

    # Date / live stats panel (top right; text is drawn per frame).
    date_w = s(640) if compact_panels else s(1040)
    date_x = width - s(80) - date_w
    draw.rounded_rectangle(
        (date_x, panel_y, date_x + date_w, panel_y + panel_h),
        radius=s(28) if not compact_panels else s(20),
        fill=(8, 13, 20, 178),
    )

    if include_legend:
        # Legend panel (above the bottom progress bar, right side).
        legend_w, legend_h = s(740), s(224)
        legend_x = width - s(80) - legend_w
        legend_y = height - s(200) - s(40) - legend_h - s(28)
        draw.rounded_rectangle(
            (legend_x, legend_y, legend_x + legend_w, legend_y + legend_h),
            radius=s(24), fill=(8, 13, 20, 178),
        )
        draw.text(
            (legend_x + s(34), legend_y + s(22)),
            "Aktuelle Fahrtintensität", font=sans_label, fill=(241, 245, 249, 255),
        )
        bar_x0 = legend_x + s(34)
        bar_x1 = legend_x + legend_w - s(34)
        bar_y0 = legend_y + s(68)
        bar_h = s(24)
        # Draw a smooth legend gradient sampled from the same LUT used for heat.
        colorbar = np.zeros((bar_h, bar_x1 - bar_x0, 4), dtype=np.uint8)
        for col in range(bar_x1 - bar_x0):
            u = col / max(1, bar_x1 - bar_x0 - 1)
            # Compare over a dark surface so the legend shows the real appearance.
            rgba = lut[min(255, int(u * 255))]
            alpha = rgba[3] / 255.0
            background = np.array([28, 33, 40], dtype=np.float32)
            rgb = background * (1.0 - alpha) + rgba[:3].astype(np.float32) * alpha
            colorbar[:, col, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
            colorbar[:, col, 3] = 255
        overlay.alpha_composite(
            Image.fromarray(colorbar, "RGBA"), dest=(bar_x0, bar_y0)
        )
        draw.rounded_rectangle(
            (bar_x0, bar_y0, bar_x1, bar_y0 + bar_h),
            radius=s(8), outline=(255, 255, 255, 45), width=max(1, s(1)),
        )
        draw.text(
            (bar_x0, bar_y0 + bar_h + s(12)), "kühler / älter",
            font=sans_small, fill=(148, 163, 184, 255),
        )
        hot_label = "heißer / häufiger"
        hot_width = draw.textlength(hot_label, font=sans_small)
        draw.text(
            (bar_x1 - hot_width, bar_y0 + bar_h + s(12)), hot_label,
            font=sans_small, fill=(248, 250, 252, 255),
        )
        draw.text(
            (bar_x0, legend_y + legend_h - s(42)),
            "Einmal gefahrene Straßen kühlen aus und verschwinden.",
            font=sans_small, fill=(148, 163, 184, 255),
        )

    # Bottom progress rail panel (videos only; the poster is a still image).
    rail_x, rail_y = s(80), height - s(200)
    rail_w, rail_h = width - s(160), s(128)
    bar_left = rail_x + s(58)
    bar_right = rail_x + rail_w - s(58)
    bar_top = rail_y + s(52)
    bar_height = s(12)
    if include_timeline:
        draw.rounded_rectangle(
            (rail_x, rail_y, rail_x + rail_w, rail_y + rail_h),
            radius=s(26), fill=(8, 13, 20, 165),
        )
        total_days = max(1, (end_exclusive - start_date).days)
        draw.rounded_rectangle(
            (bar_left, bar_top, bar_right, bar_top + bar_height),
            radius=s(6), fill=(255, 255, 255, 52),
        )
        ticks = month_ticks(start_date, end_exclusive)
        for tick in ticks:
            fraction = (
                (tick["start"] - start_date).days
                + (tick["end"] - tick["start"]).days / 2.0
            ) / total_days
            label = tick["label"]
            label_width = draw.textlength(label, font=sans_small)
            lx = bar_left + fraction * (bar_right - bar_left) - label_width / 2.0
            draw.text(
                (lx, bar_top + bar_height + s(14)), label,
                font=sans_small, fill=(148, 163, 184, 255),
            )
            if tick["start"] > start_date:
                boundary = (tick["start"] - start_date).days / total_days
                bx = bar_left + boundary * (bar_right - bar_left)
                boundary_alpha = 95 if tick["month"] == 1 else 40
                draw.line(
                    (bx, bar_top - s(5), bx, bar_top + bar_height + s(5)),
                    fill=(255, 255, 255, boundary_alpha), width=max(1, s(1)),
                )
        for tick_year in sorted({tick["year"] for tick in ticks}):
            year_first = max(start_date, date(tick_year, 1, 1))
            year_last = min(end_exclusive, date(tick_year + 1, 1, 1))
            if year_last <= year_first:
                continue
            fraction = (
                ((year_first - start_date).days + (year_last - year_first).days / 2.0)
                / total_days
            )
            text = str(tick_year)
            text_width = draw.textlength(text, font=sans_year)
            tx = bar_left + fraction * (bar_right - bar_left) - text_width / 2.0
            draw.text(
                (tx, rail_y + s(15)), text,
                font=sans_year, fill=(226, 232, 240, 235),
            )

    attribution = (
        "Bilder: Esri, Maxar, Earthstar Geographics    |    "
        "Beschriftung: Esri, HERE, Garmin, © OpenStreetMap-Mitwirkende"
        f"    |    Fahrten: GPS-Aufzeichnung + Google Timeline    |    Leipzig {year_label}"
    )
    if compact_panels:
        attribution = f"{span_label}    |    {attribution}"
    draw.text(
        (s(84), height - s(58)), attribution, font=sans_small,
        fill=(203, 213, 225, 225), stroke_width=max(1, s(2)),
        stroke_fill=(5, 9, 14, 180),
    )

    # Destination tags for notable rides whose destination lies outside the viewport.
    if edge_labels:
        tag_font = _load_font(ImageFont, s(26), bold=True)
        tag_height = s(42)
        tag_pad = s(15)
        top_panels = [
            (panel_x, panel_y, panel_x + panel_w, panel_y + panel_h),
            (date_x, panel_y, date_x + date_w, panel_y + panel_h),
        ]

        def rects_overlap(a, b, pad: float = 0.0) -> bool:
            return not (
                a[2] + pad <= b[0] or a[0] - pad >= b[2]
                or a[3] + pad <= b[1] or a[1] - pad >= b[3]
            )

        for item in edge_labels:
            label = str(item.get("label") or "").strip()
            if not label:
                continue
            side = item.get("side") or "inside"
            ax = width * float(item["x"])
            ay = height * float(item["y"])
            text_width = draw.textlength(label, font=tag_font)
            pill_w = text_width + 2 * tag_pad
            if side == "north":
                px = ax - pill_w / 2.0
                py = ay + s(12)
            elif side == "south":
                px = ax - pill_w / 2.0
                bottom_guard = rail_y if include_timeline else height - s(96)
                py = bottom_guard - s(14) - tag_height
            elif side == "east":
                px = ax - s(18) - pill_w
                py = ay - tag_height / 2.0
            elif side == "west":
                px = ax + s(18)
                py = ay - tag_height / 2.0
            else:
                px = ax - pill_w / 2.0
                py = ay - tag_height / 2.0
            px = max(s(24), min(width - s(24) - pill_w, px))
            py = max(s(24), min(height - s(24) - tag_height, py))
            # Keep edge tags clear of the title and live-stats panels.
            pill = (px, py, px + pill_w, py + tag_height)
            for panel in top_panels:
                if rects_overlap(pill, panel):
                    py = panel[3] + s(18)
                    pill = (px, py, px + pill_w, py + tag_height)
            draw.rounded_rectangle(
                (px, py, px + pill_w, py + tag_height),
                radius=s(14), fill=(8, 13, 20, 215),
                outline=(251, 191, 36, 235), width=max(1, s(2)),
            )
            draw.text(
                (px + tag_pad, py + (tag_height - s(26)) / 2.0 - s(2)),
                label, font=tag_font, fill=(254, 243, 199, 255),
            )

    return overlay, {
        "date_x": date_x,
        "date_y": panel_y,
        "date_w": date_w,
        "date_h": panel_h,
        "has_timeline": include_timeline,
        "rail_x": rail_x,
        "rail_y": rail_y,
        "rail_w": rail_w,
        "bar_left": bar_left,
        "bar_right": bar_right,
        "bar_top": bar_top,
        "bar_height": bar_height,
        "scale": scale,
        "sans_bold": sans_semi,
        "sans": sans,
        "sans_small": sans_small,
    }


def _render_frame(
    np, Image, ImageDraw,
    *,
    heat,
    heat_scale: float,
    lut,
    base_image,
    static_overlay,
    layout,
    frame_width: int,
    frame_height: int,
    date_text: str | None,
    stats_text: str,
    progress: float,
):
    values = 1.0 - np.exp(-np.maximum(heat, 0.0) / heat_scale)
    indices = np.clip(values * 255.0, 0, 255).astype(np.uint8)
    heat_rgba = lut[indices]
    heat_image = Image.fromarray(heat_rgba, "RGBA").resize(
        (frame_width, frame_height), Image.Resampling.BICUBIC
    )
    frame = Image.alpha_composite(base_image, heat_image)
    frame = Image.alpha_composite(frame, static_overlay)
    draw = ImageDraw.Draw(frame, "RGBA")

    scale = layout["scale"]
    s = lambda value: max(1, int(round(value * scale)))
    right = layout["date_x"] + layout["date_w"] - s(44)
    if date_text:
        date_width = draw.textlength(date_text, font=layout["sans_bold"])
        draw.text(
            (right - date_width, layout["date_y"] + s(38)),
            date_text, font=layout["sans_bold"], fill=(248, 250, 252, 255),
        )
        stats_font = layout["sans"]
        stats_width = draw.textlength(stats_text, font=stats_font)
        draw.text(
            (right - stats_width, layout["date_y"] + s(108)),
            stats_text, font=stats_font, fill=(165, 180, 198, 255),
        )
    else:
        stats_font = layout["sans_bold"]
        stats_width = draw.textlength(stats_text, font=stats_font)
        stats_bbox = draw.textbbox((0, 0), stats_text, font=stats_font)
        stats_height = stats_bbox[3] - stats_bbox[1]
        stats_y = (
            layout["date_y"]
            + (layout["date_h"] - stats_height) / 2.0
            - stats_bbox[1]
        )
        draw.text(
            (right - stats_width, stats_y),
            stats_text, font=stats_font, fill=(248, 250, 252, 255),
        )

    if layout.get("has_timeline", True):
        bar_left = layout["bar_left"]
        bar_right = layout["bar_right"]
        bar_top = layout["bar_top"]
        bar_height = layout["bar_height"]
        clamped = max(0.0, min(1.0, progress))
        fill_width = (bar_right - bar_left) * clamped
        if fill_width >= 1:
            draw.rounded_rectangle(
                (bar_left, bar_top, bar_left + fill_width, bar_top + bar_height),
                radius=s(6), fill=(34, 211, 238, 245),
            )
            if fill_width > 8 * scale:
                draw.ellipse(
                    (bar_left + fill_width - s(10), bar_top + bar_height / 2 - s(10),
                     bar_left + fill_width + s(10), bar_top + bar_height / 2 + s(10)),
                    fill=(224, 247, 255, 255),
                )
    return frame


def _pixel_indices(viewport: MapViewport, samples, grid_width: int, grid_height: int, np):
    lats = np.fromiter((item[0] for item in samples), dtype=np.float64, count=len(samples))
    lons = np.fromiter((item[1] for item in samples), dtype=np.float64, count=len(samples))
    times = np.fromiter((item[2] for item in samples), dtype=np.float64, count=len(samples))
    mx = (lons + 180.0) / 360.0
    lat_rad = np.radians(np.clip(lats, -85.05112878, 85.05112878))
    my = (1.0 - np.log(np.tan(lat_rad) + 1.0 / np.cos(lat_rad)) / np.pi) / 2.0
    mx0, mx1, my0, my1 = viewport.bounds
    qx = (mx - mx0) / (mx1 - mx0) * grid_width
    qy = (my - my0) / (my1 - my0) * grid_height
    inside = (qx >= 0) & (qx < grid_width) & (qy >= 0) & (qy < grid_height)
    return (
        qx[inside].astype(np.int32),
        qy[inside].astype(np.int32),
        times[inside].astype(np.float64),
    )


def _final_heat_for_poster(
    np,
    viewport: MapViewport,
    samples,
    grid_width: int,
    grid_height: int,
    offsets_x,
    offsets_y,
    kernel,
    chunk_size: int = 200_000,
):
    """Directly build the un-decayed all-time heat tensor on a high-res grid."""
    heat_flat = np.zeros(grid_width * grid_height, dtype=np.float32)
    if not samples:
        return heat_flat.reshape(grid_height, grid_width)
    qx, qy, _ = _pixel_indices(viewport, samples, grid_width, grid_height, np)
    # Keep temporary scatter arrays bounded for larger high-resolution brushes.
    chunk_size = max(1, min(chunk_size, 25_000_000 // max(1, len(kernel))))
    for start in range(0, len(qx), chunk_size):
        end = min(len(qx), start + chunk_size)
        ix = qx[start:end]
        iy = qy[start:end]
        tx = ix[:, None] + offsets_x[None, :]
        ty = iy[:, None] + offsets_y[None, :]
        valid = (tx >= 0) & (tx < grid_width) & (ty >= 0) & (ty < grid_height)
        flat_indices = (ty * grid_width + tx)[valid]
        values = np.broadcast_to(kernel[None, :], (end - start, len(kernel)))[valid]
        np.add.at(heat_flat, flat_indices, values)
    return heat_flat.reshape(grid_height, grid_width)


def generate_heatmap_video(
    root: str | Path,
    year: int | None = None,
    out_path: str | Path | None = None,
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    fps: int = DEFAULT_FPS,
    duration_s: float = DEFAULT_DURATION_S,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    center_lat: float = DEFAULT_CENTER_LAT,
    center_lon: float = DEFAULT_CENTER_LON,
    height_km: float = DEFAULT_HEIGHT_KM,
    tile_zoom: int = DEFAULT_ZOOM,
    tile_dir: str | Path | None = None,
    offline: bool = False,
    step_m: float = DEFAULT_SAMPLE_STEP_M,
    heat_scale: float = DEFAULT_HEAT_SCALE,
    encoder: str = DEFAULT_ENCODER,
    crf: int = DEFAULT_CRF,
    preset: str | None = None,
    poster_path: str | Path | None = None,
    poster_width: int | None = None,
    poster_height: int | None = None,
    poster_orientation: str = "both",
    poster_only: bool = False,
    progress_callback=None,
) -> dict:
    """Render an animated heatmap video of rides accumulating over time.

    Without ``year``/``start_year``/``end_year`` all activity years found in
    the archive are included. Posters are rendered separately at very high
    resolution (16K long edge, DIN/ISO A aspect ratio) in landscape and
    portrait. With ``poster_only=True`` only posters are rendered; no ffmpeg
    encoding or video frames are produced.
    """
    np, Image, ImageDraw, ImageFont = _require_video_dependencies()
    if not poster_only and shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required to encode the heatmap video")
    if width <= 0 or height <= 0 or (not poster_only and (width % 2 or height % 2)):
        raise ValueError("video width and height must be positive even numbers for yuv420p")
    if not poster_only and (fps <= 0 or duration_s <= 0):
        raise ValueError("fps and duration_s must be positive")
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    if heat_scale <= 0:
        raise ValueError("heat_scale must be positive")
    resolved_preset = resolve_preset(encoder, preset)
    resolved_orientation = str(poster_orientation or "both").strip().lower()
    if resolved_orientation not in POSTER_ORIENTATIONS:
        raise ValueError(
            f"unsupported poster orientation {poster_orientation!r}; "
            f"choose from {', '.join(POSTER_ORIENTATIONS)}"
        )
    if (poster_width is not None or poster_height is not None) and resolved_orientation == "both":
        raise ValueError(
            "use --poster-orientation landscape|portrait with --poster-width/--poster-height"
        )
    orientations = (
        ["landscape", "portrait"]
        if resolved_orientation == "both"
        else [resolved_orientation]
    )
    poster_specs: list[dict] = []
    for orientation in orientations:
        if poster_width is not None or poster_height is not None:
            p_w, p_h = poster_width, poster_height
            if p_w is None:
                p_w = max(
                    1,
                    round(
                        p_h / POSTER_ASPECT_RATIO
                        if orientation == "landscape"
                        else p_h * POSTER_ASPECT_RATIO
                    ),
                )
            if p_h is None:
                p_h = max(
                    1,
                    round(
                        p_w * POSTER_ASPECT_RATIO
                        if orientation == "landscape"
                        else p_w / POSTER_ASPECT_RATIO
                    ),
                )
        else:
            p_w, p_h = default_poster_dimensions(orientation)
        if p_w <= 0 or p_h <= 0:
            raise ValueError("poster width and height must be positive")
        poster_specs.append(
            {"orientation": orientation, "width": p_w, "height": p_h}
        )

    root = Path(root)
    years = resolve_year_selection(root, year, start_year, end_year)
    year_label = format_year_range(years)
    out_path = (
        Path(out_path)
        if out_path
        else default_video_path(root, year_label, width, height)
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base_poster_path = Path(poster_path) if poster_path is not None else None
    for spec in poster_specs:
        if base_poster_path is None:
            spec["path"] = default_poster_path(
                out_path, year_label, spec["orientation"]
            )
        elif len(poster_specs) > 1 and spec["orientation"] == "portrait":
            spec["path"] = base_poster_path.with_name(
                f"{base_poster_path.stem}-portrait{base_poster_path.suffix}"
            )
        else:
            spec["path"] = base_poster_path
    if tile_dir is None:
        tile_dir = root / "work" / "tiles" / "esri-satellite"

    aspect = width / height
    viewport = MapViewport(
        center_lat=center_lat,
        center_lon=center_lon,
        height_km=height_km,
        aspect=aspect,
        zoom=tile_zoom,
    )

    print_progress = progress_callback or (lambda message: None)
    print_progress("Loading rides and resampling tracks…")
    rides, samples, start_date, end_exclusive = collect_ride_tracks(
        root, years, step_m=step_m
    )
    if not rides or not samples:
        raise RuntimeError(f"no tracked rides found for {year_label}")

    offsets_x, offsets_y, kernel = _stamp_kernel(np)
    lut = _thermal_lut(np)
    total_days = (end_exclusive - start_date).days
    frames = max(1, int(round(fps * duration_s)))
    start_date_value = start_date
    if poster_only:
        _, _, visible_times = _pixel_indices(
            viewport, samples, max(1, width // 2), max(1, height // 2), np
        )
        visible_samples = int(len(visible_times))
    else:
        visible_samples = 0

    if not poster_only:
        grid_width = width // 2
        grid_height = height // 2
        print_progress("Building map basemap…")
        base_rgb = build_basemap(viewport, width, height, tile_dir, offline=offline)
        base_image = Image.fromarray(base_rgb, "RGB").convert("RGBA")
        edge_labels = load_edge_destinations(root, years, viewport)
        static_overlay, layout = _build_static_overlay(
            Image, ImageDraw, ImageFont, width, height,
            years, start_date, end_exclusive, half_life_days, lut,
            edge_labels=edge_labels,
        )

        qx, qy, times = _pixel_indices(viewport, samples, grid_width, grid_height, np)
        visible_samples = int(len(times))
        heat_flat = np.zeros(grid_width * grid_height, dtype=np.float32)
        heat = heat_flat.reshape(grid_height, grid_width)

        ffmpeg_log = out_path.with_suffix(".ffmpeg.log")
        command = build_ffmpeg_command(
            out_path,
            width=width,
            height=height,
            fps=fps,
            title=f"Konrad Fahrrad Leipzig {year_label}",
            encoder=encoder,
            preset=resolved_preset,
            crf=crf,
        )
        with open(ffmpeg_log, "w", encoding="utf-8") as log_handle:
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_handle
            )
            previous_t = 0.0
            event_cursor = 0
            ride_cursor = 0
            rides_count = 0
            rides_km = 0.0
            started_at = time.monotonic()

            try:
                for frame_index in range(frames):
                    t = total_days * frame_index / max(1, frames - 1)
                    if frame_index > 0:
                        decay = heat_decay(previous_t, t, half_life_days)
                        heat *= np.float32(decay)
                    event_end = int(np.searchsorted(times, t, side="right"))
                    if event_end > event_cursor:
                        ix = qx[event_cursor:event_end]
                        iy = qy[event_cursor:event_end]
                        event_times = times[event_cursor:event_end]
                        weights = np.exp(
                            -math.log(2.0) * (t - event_times) / half_life_days
                        ).astype(np.float32)
                        tx = ix[:, None] + offsets_x[None, :]
                        ty = iy[:, None] + offsets_y[None, :]
                        valid = (
                            (tx >= 0) & (tx < grid_width) & (ty >= 0) & (ty < grid_height)
                        )
                        flat_indices = (ty * grid_width + tx)[valid]
                        values = (weights[:, None] * kernel[None, :])[valid]
                        np.add.at(heat_flat, flat_indices, values)
                        event_cursor = event_end

                    while ride_cursor < len(rides) and rides[ride_cursor]["start_day"] <= t:
                        rides_count += 1
                        rides_km += rides[ride_cursor]["distance_km"]
                        ride_cursor += 1

                    day_number = min(total_days - 1, max(0, int(math.floor(t + 1e-9))))
                    shown_date = start_date_value + timedelta(days=day_number)
                    date_text = format_day(shown_date)
                    stats_text = (
                        f"{format_int_de(rides_km)} km · {format_ride_count(rides_count)}"
                    )
                    frame = _render_frame(
                        np, Image, ImageDraw,
                        heat=heat,
                        heat_scale=heat_scale,
                        lut=lut,
                        base_image=base_image,
                        static_overlay=static_overlay,
                        layout=layout,
                        frame_width=width,
                        frame_height=height,
                        date_text=date_text,
                        stats_text=stats_text,
                        progress=t / total_days,
                    )
                    rgb = frame.convert("RGB")
                    try:
                        process.stdin.write(rgb.tobytes())
                    except BrokenPipeError as exc:
                        raise RuntimeError("ffmpeg stopped while encoding the video") from exc
                    previous_t = t

                    if progress_callback and (frame_index % max(1, fps) == 0 or frame_index == frames - 1):
                        elapsed = time.monotonic() - started_at
                        progress_callback(
                            f"Rendering frame {frame_index + 1}/{frames} "
                            f"({shown_date.isoformat()}, {elapsed:.0f}s elapsed)"
                        )
            finally:
                if process.stdin:
                    process.stdin.close()
                return_code = process.wait()

        if return_code != 0:
            error_text = ffmpeg_log.read_text(encoding="utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg failed with exit code {return_code}: {error_text}")
        try:
            ffmpeg_log.unlink()
        except OSError:
            pass

    poster_stats_text = (
        f"{format_int_de(sum(ride['distance_km'] for ride in rides))} km · "
        f"{format_ride_count(len(rides))}"
    )
    poster_results: list[dict] = []
    for spec in poster_specs:
        orientation = spec["orientation"]
        poster_width = spec["width"]
        poster_height = spec["height"]
        poster_path = spec["path"]
        if progress_callback:
            progress_callback(
                f"Rendering high-resolution {orientation} poster "
                f"{poster_width}x{poster_height}…"
            )
        poster_aspect = poster_width / poster_height
        poster_base_viewport = MapViewport(
            center_lat=center_lat,
            center_lon=center_lon,
            height_km=height_km,
            aspect=poster_aspect,
            zoom=tile_zoom,
        )
        poster_zoom = max(
            tile_zoom,
            min(
                MAX_POSTER_TILE_ZOOM,
                zoom_for_dimensions(poster_base_viewport, poster_width, poster_height),
            ),
        )
        poster_viewport = MapViewport(
            center_lat=center_lat,
            center_lon=center_lon,
            height_km=height_km,
            aspect=poster_aspect,
            zoom=poster_zoom,
        )
        # Poster heat is rendered on a quarter-width grid and upscaled bicubically;
        # the Gaussian brush scales with grid width so routes look identical at any
        # output resolution without the enormous scatter cost of a full 16K grid.
        poster_grid_width = max(1, poster_width // 4)
        poster_grid_height = max(1, poster_height // 4)
        poster_offsets_x, poster_offsets_y, poster_kernel = _scaled_stamp_kernel(
            np, poster_grid_width, width_factor=POSTER_ROUTE_WIDTH_FACTOR
        )
        poster_heat = _final_heat_for_poster(
            np,
            poster_viewport,
            samples,
            poster_grid_width,
            poster_grid_height,
            poster_offsets_x,
            poster_offsets_y,
            poster_kernel,
        )
        poster_base_rgb = build_basemap(
            poster_viewport, poster_width, poster_height, tile_dir, offline=offline
        )
        poster_base_image = Image.fromarray(poster_base_rgb, "RGB").convert("RGBA")
        poster_edge_labels = load_edge_destinations(root, years, poster_viewport)
        poster_overlay, poster_layout = _build_static_overlay(
            Image, ImageDraw, ImageFont, poster_width, poster_height,
            years, start_date, end_exclusive, half_life_days, lut,
            edge_labels=poster_edge_labels,
            include_legend=False,
            all_time=True,
            include_timeline=False,
            compact_panels=True,
        )
        poster_frame = _render_frame(
            np, Image, ImageDraw,
            heat=poster_heat,
            heat_scale=heat_scale,
            lut=lut,
            base_image=poster_base_image,
            static_overlay=poster_overlay,
            layout=poster_layout,
            frame_width=poster_width,
            frame_height=poster_height,
            date_text=None,
            stats_text=poster_stats_text,
            progress=1.0,
        )
        save_poster_image(poster_frame.convert("RGB"), poster_path)
        poster_results.append(
            {
                "path": str(poster_path),
                "orientation": orientation,
                "width": poster_width,
                "height": poster_height,
                "zoom": poster_zoom,
            }
        )
    primary_poster = poster_results[0]

    return {
        "output": None if poster_only else str(out_path),
        "poster_only": poster_only,
        "posters": poster_results,
        "poster": primary_poster["path"],
        "years": years,
        "label": year_label,
        "start_date": start_date.isoformat(),
        "end_date": (end_exclusive - timedelta(days=1)).isoformat(),
        "width": width,
        "height": height,
        "fps": fps,
        "duration_s": duration_s,
        "frames": frames,
        "encoder": encoder,
        "preset": resolved_preset,
        "crf": crf,
        "rides": len(rides),
        "distance_km": round(sum(ride["distance_km"] for ride in rides), 1),
        "samples": len(samples),
        "visible_samples": visible_samples,
        "half_life_days": half_life_days,
        "viewport": viewport,
        "poster_width": primary_poster["width"],
        "poster_height": primary_poster["height"],
        "poster_zoom": primary_poster["zoom"],
    }
