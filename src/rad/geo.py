from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .util import LOCAL_TZ, parse_dt

EARTH_RADIUS_M = 6_371_008.8
GPX_NS = "http://www.topografix.com/GPX/1/1"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


@dataclass
class TrackPoint:
    lat: float
    lon: float
    ele: float | None = None
    time: datetime | None = None

    def to_dict(self) -> dict:
        out: dict = {"lat": round(self.lat, 7), "lon": round(self.lon, 7)}
        if self.ele is not None:
            out["ele"] = round(self.ele, 1)
        if self.time is not None:
            out["time"] = self.time.isoformat(timespec="seconds")
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "TrackPoint":
        return cls(
            lat=float(data["lat"]),
            lon=float(data["lon"]),
            ele=float(data["ele"]) if data.get("ele") is not None else None,
            time=parse_dt(data["time"]) if data.get("time") else None,
        )


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def track_distance_m(points: list[TrackPoint]) -> float:
    return sum(
        haversine_m(a.lat, a.lon, b.lat, b.lon)
        for a, b in zip(points, points[1:])
    )


def split_track_segments(
    points: list[TrackPoint],
    *,
    max_speed_kmh: float = 100.0,
    max_jump_m: float = 500.0,
    max_gap_s: float = 120.0,
    min_gap_jump_m: float = 40.0,
) -> list[list[TrackPoint]]:
    """Split a track at GPS/recording discontinuities.

    Multi-day recordings and broken exports can contain straight jumps between
    unrelated positions. Drawing or interpolating those edges produces route
    lines through buildings. An edge is cut when it is longer than
    ``max_jump_m``, goes backwards in time, exceeds ``max_speed_kmh``, jumps
    more than ``min_gap_jump_m`` at a zero or long (> ``max_gap_s``) time gap.
    Distance-only jumps are still detected when points have no usable
    timestamps (e.g. Timeline GPX).
    """
    if not points:
        return []

    times = [getattr(point, "time", None) for point in points]
    timing_usable = any(
        a is not None and b is not None and b != a
        for a, b in zip(times, times[1:])
    )

    runs: list[list[TrackPoint]] = [[points[0]]]
    for index in range(1, len(points)):
        a = points[index - 1]
        b = points[index]
        distance = haversine_m(a.lat, a.lon, b.lat, b.lon)
        cut = distance > max_jump_m
        if not cut and timing_usable:
            ta = times[index - 1]
            tb = times[index]
            if ta is not None and tb is not None:
                dt = (tb - ta).total_seconds()
                if dt < 0:
                    cut = True
                elif dt == 0:
                    cut = distance > min_gap_jump_m
                else:
                    cut = (
                        distance / dt * 3.6 > max_speed_kmh
                        or (dt > max_gap_s and distance > min_gap_jump_m)
                    )
        if cut:
            runs.append([b])
        else:
            runs[-1].append(b)
    return runs


def elevation_gain_m(points: list[TrackPoint], noise_m: float = 1.0) -> float | None:
    eles = [p.ele for p in points if p.ele is not None]
    if len(eles) < 2:
        return None
    gain = 0.0
    ref = eles[0]
    for ele in eles[1:]:
        delta = ele - ref
        if abs(delta) >= noise_m:
            if delta > 0:
                gain += delta
            ref = ele
    return round(gain, 1)


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_gpx(path: str | Path) -> list[TrackPoint]:
    """Read track points from a GPX file (all trkseg elements, in order)."""
    tree = ET.parse(path)
    root = tree.getroot()
    points: list[TrackPoint] = []
    for element in root.iter():
        if _localname(element.tag) != "trkpt":
            continue
        lat = float(element.attrib["lat"])
        lon = float(element.attrib["lon"])
        ele = None
        when = None
        for child in element:
            name = _localname(child.tag)
            if name == "ele" and child.text:
                ele = float(child.text.strip())
            elif name == "time" and child.text:
                text = child.text.strip()
                if text.endswith("Z"):
                    text = text[:-1] + "+00:00"
                when = parse_dt(text)
        points.append(TrackPoint(lat=lat, lon=lon, ele=ele, time=when))
    return points


def write_gpx(
    path: str | Path,
    points: list[TrackPoint],
    name: str | None = None,
) -> Path:
    """Write a GPX 1.1 track. Timestamps are emitted in UTC."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.register_namespace("", GPX_NS)
    ET.register_namespace("xsi", XSI_NS)
    gpx = ET.Element(
        f"{{{GPX_NS}}}gpx",
        {
            "version": "1.1",
            "creator": "rad",
            f"{{{XSI_NS}}}schemaLocation": (
                f"{GPX_NS} http://www.topografix.com/GPX/1/1/gpx.xsd"
            ),
        },
    )
    metadata = ET.SubElement(gpx, f"{{{GPX_NS}}}metadata")
    if name:
        ET.SubElement(metadata, f"{{{GPX_NS}}}name").text = name
    ET.SubElement(metadata, f"{{{GPX_NS}}}time").text = datetime.now(
        timezone.utc
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    trk = ET.SubElement(gpx, f"{{{GPX_NS}}}trk")
    if name:
        ET.SubElement(trk, f"{{{GPX_NS}}}name").text = name
    trkseg = ET.SubElement(trk, f"{{{GPX_NS}}}trkseg")
    for point in points:
        trkpt = ET.SubElement(
            trkseg,
            f"{{{GPX_NS}}}trkpt",
            {"lat": f"{point.lat:.7f}", "lon": f"{point.lon:.7f}"},
        )
        if point.ele is not None:
            ET.SubElement(trkpt, f"{{{GPX_NS}}}ele").text = f"{point.ele:.1f}"
        if point.time is not None:
            when = point.time
            if when.tzinfo is None:
                when = when.replace(tzinfo=LOCAL_TZ)
            when_utc = when.astimezone(timezone.utc).replace(microsecond=0)
            ET.SubElement(trkpt, f"{{{GPX_NS}}}time").text = (
                when_utc.isoformat().replace("+00:00", "Z")
            )
    tree = ET.ElementTree(gpx)
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return path
