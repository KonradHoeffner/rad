from __future__ import annotations

import hashlib
import os
import re
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Berlin")


def default_root() -> Path:
    """Repository root: $RAD_REPO or the checkout containing this package."""
    env = os.environ.get("RAD_REPO")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def parse_dt(value: str | datetime) -> datetime:
    """Parse an ISO timestamp; naive values are local Europe/Berlin time."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt


def to_local(dt: datetime) -> datetime:
    return dt.astimezone(LOCAL_TZ)


def iso(dt: datetime) -> str:
    """Second-precision ISO-8601 string with explicit UTC offset."""
    return to_local(dt).isoformat(timespec="seconds")


def parse_date(value: str | date) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def parse_hhmm(value: str) -> time:
    return time.fromisoformat(str(value))


def stable_hash(*parts: object, length: int = 10) -> str:
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:length]


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "item"


def round_or_none(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)
