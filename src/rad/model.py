from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml

from .util import iso, to_local

SCHEMA_VERSION = 1
SOURCES = {"strava", "timeline", "intervals"}
ROUTE_QUALITIES = {
    "recorded",      # GPS track from a recording device (Strava)
    "map_matched",   # Timeline ride corrected against OSM bicycle routing
    "approximate",   # raw sparse Timeline anchors, not yet corrected
    "virtual",       # indoor/virtual ride, no physical route
    "unavailable",   # outdoor activity for which the export has no track
}
SPEED_QUALITIES = {"measured", "estimated"}
BIKE_SOURCES = {"strava_gear", "manual", "unknown"}


def activities_dir(root: Path, year: int | None = None) -> Path:
    base = Path(root) / "activities"
    return base / str(year) if year is not None else base


def iter_activity_paths(root: Path, year: int | None = None) -> list[Path]:
    directory = activities_dir(root, year)
    if not directory.exists():
        return []
    pattern = "*.yaml" if year is not None else "*/*.yaml"
    return sorted(
        p for p in directory.glob(pattern)
        if p.is_file()
    )


def load_activity(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: activity file is not a mapping")
    return data


def save_activity(path: str | Path, activity: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Curated activity record. Source fields are imported; bike and route\n"
        "# corrections may be edited by hand (set bike_source: manual after editing bike).\n"
    )
    text = yaml.safe_dump(
        activity,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=100,
    )
    path.write_text(header + text, encoding="utf-8")
    return path


def load_activities(root: Path, year: int | None = None) -> list[dict]:
    return [load_activity(path) for path in iter_activity_paths(root, year)]


def local_start(activity: dict) -> datetime:
    return to_local(_as_dt(activity["start"]))


def local_end(activity: dict) -> datetime:
    return to_local(_as_dt(activity["end"]))


def _as_dt(value) -> datetime:
    from .util import parse_dt

    return parse_dt(value)


def activity_id(source: str, start: datetime, source_id: str) -> str:
    """Human-readable, stable ID: local start minute + source + source ID."""
    local = to_local(start)
    return f"{local.strftime('%Y-%m-%dT%H%M')}-{source}-{source_id}"


def track_path_for(root: Path, year: int, activity_id_: str) -> Path:
    return activities_dir(root, year) / "tracks" / f"{activity_id_}.gpx"


def save_track_file(root: Path, activity_id_: str, start: datetime, text: str) -> str:
    year = to_local(start).year
    path = track_path_for(root, year, activity_id_)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return f"tracks/{activity_id_}.gpx"


def metadata_value(activity: dict) -> str:
    return iso(local_start(activity))
