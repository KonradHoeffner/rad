from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path

import yaml

from .geo import TrackPoint, haversine_m, read_gpx
from .model import local_start
from .util import parse_date, parse_hhmm

VALID_WHEN_KEYS = {
    "source",
    "activity_type",
    "weekdays",
    "time_from",
    "time_to",
    "date_from",
    "date_to",
    "min_distance_km",
    "max_distance_km",
    "min_avg_speed_kmh",
    "max_avg_speed_kmh",
    "start_near",
    "end_near",
}


@dataclass
class BikeConfig:
    bikes: dict[str, dict] = field(default_factory=dict)
    default_bike: str | None = None
    rules: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def labels(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for key, cfg in self.bikes.items():
            mapping[key.casefold()] = key
            values = [cfg.get("name"), *(cfg.get("aliases") or [])]
            for value in values:
                if value:
                    mapping[str(value).strip().casefold()] = key
        return mapping

    def resolve(self, label: object) -> str | None:
        if not label:
            return None
        return self.labels.get(str(label).strip().casefold())

    def is_valid(self, bike: str) -> bool:
        return bike in self.bikes

    def bike_name(self, bike: str) -> str:
        if bike in self.bikes:
            return str(self.bikes[bike].get("name") or bike)
        return bike


def load_bikes(root: str | Path) -> BikeConfig:
    path = Path(root) / "bikes.yaml"
    if not path.exists():
        return BikeConfig()
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raise ValueError("bikes.yaml must be a mapping")
    bikes = raw.get("bikes") or {}
    if not isinstance(bikes, dict):
        raise ValueError("bikes.yaml: 'bikes' must be a mapping")
    rules = raw.get("rules") or []
    config = BikeConfig(
        bikes=dict(bikes),
        default_bike=raw.get("default_bike"),
        rules=list(rules),
    )
    config.issues = validate_bikes_config(config)
    return config


def validate_bikes_config(config: BikeConfig) -> list[str]:
    issues: list[str] = []
    if config.default_bike and config.default_bike not in config.bikes:
        issues.append(f"default_bike {config.default_bike!r} is not registered")
    seen: set[str] = set()
    for key, cfg in config.bikes.items():
        if not isinstance(cfg, dict):
            issues.append(f"bike {key!r} must be a mapping")
            continue
        active_from = cfg.get("active_from")
        active_until = cfg.get("active_until")
        if active_from and active_until and parse_date(active_from) > parse_date(active_until):
            issues.append(f"bike {key!r}: active_from is after active_until")
        maintenance = cfg.get("maintenance")
        if maintenance is not None:
            if not isinstance(maintenance, dict):
                issues.append(f"bike {key!r}: maintenance must be a mapping")
            else:
                for field in ("last_waxed", "chain_installed"):
                    if maintenance.get(field):
                        try:
                            parse_date(maintenance[field])
                        except (TypeError, ValueError):
                            issues.append(
                                f"bike {key!r}: maintenance.{field} is not a valid date"
                            )
    for index, rule in enumerate(config.rules):
        name = rule.get("id") or f"rules[{index}]"
        if name in seen:
            issues.append(f"duplicate rule id {name!r}")
        seen.add(name)
        bike = rule.get("bike")
        if bike not in config.bikes:
            issues.append(f"rule {name!r}: bike {bike!r} is not registered")
        when = rule.get("when") or {}
        if not isinstance(when, dict):
            issues.append(f"rule {name!r}: 'when' must be a mapping")
            continue
        unknown = set(when) - VALID_WHEN_KEYS
        if unknown:
            issues.append(f"rule {name!r}: unknown when keys: {sorted(unknown)}")
        for near_key in ("start_near", "end_near"):
            if near_key in when:
                near = when[near_key]
                if not isinstance(near, dict) or not {"lat", "lon"} <= set(near):
                    issues.append(f"rule {name!r}: {near_key} needs lat and lon")
    return issues


def _first_last_points(activity: dict, activity_dir: Path) -> tuple[TrackPoint | None, TrackPoint | None]:
    route = activity.get("route") or {}
    file = route.get("file")
    if not file:
        return None, None
    path = activity_dir / file
    if not path.exists():
        return None, None
    try:
        points = read_gpx(path)
    except Exception:
        return None, None
    if not points:
        return None, None
    return points[0], points[-1]


def _near(point: TrackPoint | None, spec: dict) -> bool:
    if point is None:
        return False
    try:
        radius = float(spec.get("radius_m", 250))
        return haversine_m(point.lat, point.lon, float(spec["lat"]), float(spec["lon"])) <= radius
    except (TypeError, ValueError, KeyError):
        return False


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def rule_matches(rule: dict, activity: dict, activity_dir: Path) -> bool:
    when = rule.get("when") or {}
    start = local_start(activity)

    if "source" in when and activity.get("source") not in _as_list(when["source"]):
        return False
    if "activity_type" in when and activity.get("activity_type") not in _as_list(when["activity_type"]):
        return False
    if "weekdays" in when and start.weekday() not in [int(x) for x in _as_list(when["weekdays"])]:
        return False
    if "date_from" in when and start.date() < parse_date(when["date_from"]):
        return False
    if "date_to" in when and start.date() > parse_date(when["date_to"]):
        return False
    if "time_from" in when and start.time() < parse_hhmm(when["time_from"]):
        return False
    if "time_to" in when and start.time() > parse_hhmm(when["time_to"]):
        return False

    metrics = activity.get("metrics") or {}
    distance = metrics.get("distance_km")
    if distance is not None:
        if "min_distance_km" in when and float(distance) < float(when["min_distance_km"]):
            return False
        if "max_distance_km" in when and float(distance) > float(when["max_distance_km"]):
            return False
    elif "min_distance_km" in when or "max_distance_km" in when:
        return False

    avg_speed = metrics.get("avg_speed_kmh")
    if avg_speed is not None:
        if "min_avg_speed_kmh" in when and float(avg_speed) < float(when["min_avg_speed_kmh"]):
            return False
        if "max_avg_speed_kmh" in when and float(avg_speed) > float(when["max_avg_speed_kmh"]):
            return False
    elif "min_avg_speed_kmh" in when or "max_avg_speed_kmh" in when:
        return False

    needs_points = "start_near" in when or "end_near" in when
    first = last = None
    if needs_points:
        first, last = _first_last_points(activity, activity_dir)
        if "start_near" in when and not _near(first, when["start_near"]):
            return False
        if "end_near" in when and not _near(last, when["end_near"]):
            return False
    return True


def apply_bikes(activity: dict, config: BikeConfig, activity_dir: Path) -> dict:
    """Assign bike by priority: manual > rules (first match) > Strava gear > unknown."""
    if activity.get("bike_source") == "manual":
        return activity

    for rule in config.rules:
        if rule_matches(rule, activity, activity_dir):
            activity["bike"] = rule["bike"]
            activity["bike_source"] = f"rule:{rule.get('id', 'unnamed')}"
            return activity

    gear = activity.get("gear")
    resolved = config.resolve(gear)
    if resolved:
        activity["bike"] = resolved
        activity["bike_source"] = "strava_gear"
        return activity

    # Keep an existing explicit non-generated assignment (e.g. legacy file without gear).
    current = activity.get("bike")
    current_source = activity.get("bike_source")
    if current and current != "unknown" and config.is_valid(current) and current_source in {"strava_gear", "manual"}:
        if current_source == "manual":
            return activity
        activity["bike"] = current
        activity["bike_source"] = "strava_gear"
        return activity

    activity["bike"] = "unknown"
    activity["bike_source"] = "unknown"
    return activity


def apply_to_all(root: str | Path, year: int | None = None) -> dict:
    from .model import iter_activity_paths, load_activity, save_activity

    root = Path(root)
    config = load_bikes(root)
    if config.issues:
        raise ValueError("bikes.yaml is invalid:\n" + "\n".join(config.issues))
    changed = 0
    total = 0
    for path in iter_activity_paths(root, year):
        activity = load_activity(path)
        total += 1
        before = (activity.get("bike"), activity.get("bike_source"))
        apply_bikes(activity, config, path.parent)
        after = (activity.get("bike"), activity.get("bike_source"))
        if before != after:
            save_activity(path, activity)
            changed += 1
    return {"total": total, "changed": changed}


def set_manual_bike(root: str | Path, activity_id: str, bike: str) -> Path:
    from .model import iter_activity_paths, load_activity, save_activity

    root = Path(root)
    config = load_bikes(root)
    if not config.is_valid(bike):
        raise ValueError(
            f"unknown bike {bike!r}; registered bikes: {', '.join(config.bikes) or '(none)'}"
        )
    matches = []
    for path in iter_activity_paths(root):
        if path.stem == activity_id:
            matches.append(path)
    if not matches:
        raise ValueError(f"no activity with id {activity_id!r}")
    if len(matches) > 1:
        raise ValueError(f"activity id {activity_id!r} is not unique")
    path = matches[0]
    activity = load_activity(path)
    activity["bike"] = bike
    activity["bike_source"] = "manual"
    save_activity(path, activity)
    return path
