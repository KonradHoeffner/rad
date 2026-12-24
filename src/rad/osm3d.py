from __future__ import annotations

import gzip
import json
import math
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

RADIUS = 6371000.0
USER_AGENT = "rad-game/1.0 (local bicycle archive; OpenStreetMap attribution)"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

FACADE_COLORS = (
    "#c9b8a1", "#b79f86", "#d8d2c8", "#a86f5a", "#8f9aa3", "#e3ddd2",
    "#9d8b7a", "#c2a27e", "#bfb6a8", "#d6c3a5", "#a99a8c", "#e0d6c6",
    "#b38f78", "#c7bba9", "#9f8873", "#d2c8bb",
)
ROOF_COLORS = ("#7b4b3a", "#5a5f66", "#6b4f3f", "#444b52", "#8a4b3a", "#3f464d", "#74523f")

NAMED_COLOR_MAP = {
    "white": "#e8e4dc", "whitesmoke": "#f0eee8", "beige": "#d8c7a8",
    "cream": "#e6dbc2", "yellow": "#d9c36a", "lightyellow": "#e8dc9e",
    "red": "#a84e43", "darkred": "#7e3a33", "brown": "#8b5e3c",
    "darkbrown": "#63432d", "grey": "#9aa0a6", "gray": "#9aa0a6",
    "lightgrey": "#c2c6ca", "lightgray": "#c2c6ca", "darkgrey": "#666c73",
    "darkgray": "#666c73", "black": "#34383d", "orange": "#c9824a",
    "pink": "#d3a3a1", "tan": "#cdb590", "maroon": "#7c3f3f",
    "silver": "#b9bfc4", "sand": "#d9c8a0", "brick": "#9c5a45",
}

DEFAULT_HEIGHTS = {
    "garage": 3.4, "garages": 3.4, "carport": 3.0, "roof": 3.0,
    "shed": 3.2, "hut": 3.2, "kiosk": 3.4, "greenhouse": 3.5,
    "house": 8.5, "detached": 8.8, "semidetached_house": 9.0,
    "bungalow": 6.8, "terrace": 9.5, "villa": 11.5,
    "residential": 14.0, "apartments": 16.0, "dormitory": 15.0,
    "commercial": 11.0, "retail": 9.5, "supermarket": 9.0,
    "office": 16.0, "industrial": 10.0, "warehouse": 9.0,
    "school": 11.5, "university": 14.0, "college": 12.0,
    "kindergarten": 6.5, "church": 15.0, "cathedral": 24.0,
    "chapel": 9.0, "hospital": 18.0, "hotel": 18.0,
    "civic": 12.0, "public": 12.0, "museum": 14.0, "theatre": 15.0,
    "train_station": 11.0, "sports_hall": 10.0, "pavilion": 5.0,
    "ruins": 6.0, "yes": 9.5,
}

HIGHWAY_WIDTHS = {
    "motorway": 12.0, "motorway_link": 7.0, "trunk": 10.0, "trunk_link": 6.5,
    "primary": 9.0, "primary_link": 6.0, "secondary": 8.0, "secondary_link": 5.5,
    "tertiary": 7.0, "tertiary_link": 5.0, "unclassified": 5.5,
    "residential": 5.8, "living_street": 5.0, "pedestrian": 4.5,
    "service": 3.8, "track": 3.0, "cycleway": 2.2, "path": 1.9,
    "footway": 1.9, "bridleway": 2.0, "steps": 1.6,
}
SKIP_HIGHWAYS = {
    "construction", "proposed", "bus_stop", "platform", "elevator",
    "corridor", "rest_area", "services", "raceway", "bus_guideway",
}


def route_bbox(points: list[list[float]], margin_m: float = 260.0) -> tuple[float, float, float, float]:
    lats = [float(p[0]) for p in points]
    lons = [float(p[1]) for p in points]
    lat_mid = (min(lats) + max(lats)) / 2.0
    dlat = margin_m / 111320.0
    dlon = margin_m / (111320.0 * max(0.1, math.cos(math.radians(lat_mid))))
    return min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon


def _overpass_query(bbox: tuple[float, float, float, float]) -> str:
    south, west, north, east = bbox
    box = f"{south:.5f},{west:.5f},{north:.5f},{east:.5f}"
    return (
        "[out:json][timeout:120];\n(\n"
        f'  way["building"]({box});\n'
        f'  relation["building"]({box});\n'
        f'  way["highway"]({box});\n'
        f'  way["railway"~"^(rail|tram|light_rail|narrow_gauge)$"]({box});\n'
        f'  way["natural"="water"]({box});\n'
        f'  relation["natural"="water"]({box});\n'
        f'  way["waterway"~"^(river|canal|stream)$"]({box});\n'
        f'  node["natural"="tree"]({box});\n'
        f'  node["highway"="traffic_signals"]({box});\n'
        ");\nout geom;"
    )


def fetch_osm_cache(
    root: str | Path,
    key: str,
    points: list[list[float]],
    *,
    refresh: bool = False,
    margin_m: float = 260.0,
    timeout: float = 150.0,
) -> dict[str, Any]:
    """Download OSM geometry around a route into work/osm/<key>.json.gz."""
    root = Path(root)
    cache_path = root / "work" / "osm" / f"{key}.json.gz"
    if cache_path.is_file() and not refresh:
        try:
            payload = json.loads(gzip.decompress(cache_path.read_bytes()).decode("utf-8"))
            return {"path": str(cache_path), "elements": len(payload.get("elements") or []), "cached": True}
        except (OSError, ValueError):
            pass
    query = _overpass_query(route_bbox(points, margin_m=margin_m))
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_error: Exception | None = None
    raw: bytes | None = None
    for url in OVERPASS_URLS:
        try:
            request = urllib.request.Request(
                url, data=data, headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
            if raw:
                break
        except Exception as exc:  # network errors fall through to next mirror
            last_error = exc
    if raw is None:
        raise RuntimeError(f"Overpass fetch failed: {last_error}")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload.get("elements"), list):
        raise RuntimeError("Overpass response has no elements")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(gzip.compress(raw, compresslevel=6))
    return {"path": str(cache_path), "elements": len(payload["elements"]), "cached": False}


def _load_cache(root: Path, key: str) -> dict[str, Any] | None:
    path = root / "work" / "osm" / f"{key}.json.gz"
    if not path.is_file():
        return None
    try:
        payload = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _projector(points: list[list[float]]):
    lat0_deg = float(points[0][0])
    lon0 = float(points[0][1])
    cos_lat = max(0.1, math.cos(math.radians(lat0_deg)))

    def project(lat: float, lon: float) -> tuple[float, float]:
        x = (lon - lon0) * math.pi / 180.0 * RADIUS * cos_lat
        y = (lat - lat0_deg) * math.pi / 180.0 * RADIUS
        return x, y

    return project


class _Corridor:
    """Fast nearest-route distance using a coarse spatial hash of route points."""

    def __init__(self, points: list[list[float]], project, cell_m: float = 80.0):
        self.cell = cell_m
        self.grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for p in points:
            x, y = project(float(p[0]), float(p[1]))
            key = (int(math.floor(x / cell_m)), int(math.floor(y / cell_m)))
            self.grid.setdefault(key, []).append((x, y))

    def distance(self, x: float, y: float) -> float:
        cx = int(math.floor(x / self.cell))
        cy = int(math.floor(y / self.cell))
        best = float("inf")
        # Route points are ~25 m apart; checking 3 rings covers >240 m.
        for gx in range(cx - 3, cx + 4):
            for gy in range(cy - 3, cy + 4):
                for px, py in self.grid.get((gx, gy), ()):
                    dx = x - px
                    dy = y - py
                    d2 = dx * dx + dy * dy
                    if d2 < best:
                        best = d2
        return math.sqrt(best)


def _parse_number(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", ".").lower()
    digits = []
    started = False
    for ch in text:
        if ch.isdigit() or ch == ".":
            digits.append(ch)
            started = True
        elif started:
            break
    if not digits:
        return None
    try:
        return float("".join(digits))
    except ValueError:
        return None


def parse_length_meters(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    number = _parse_number(text)
    if number is None:
        return None
    if "ft" in text or "feet" in text or "'" in text:
        return number * 0.3048
    return number


def _color_from_tag(value: object, fallback: str) -> str:
    if not value:
        return fallback
    text = str(value).strip().lower()
    if text.startswith("#") and len(text) in (4, 7):
        if len(text) == 4:
            return "#" + "".join(ch * 2 for ch in text[1:])
        return text
    name = text.replace(" ", "").replace("-", "").replace("_", "")
    for key, color in NAMED_COLOR_MAP.items():
        if key.replace(" ", "").replace("-", "").replace("_", "") == name:
            return color
    return fallback


def _stable(value: int, salt: int) -> float:
    x = (int(value) * 2654435761 + salt * 40503) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 1274126177) & 0xFFFFFFFF
    return (x & 0xFFFF) / 65535.0


def _ring_area(points: list[tuple[float, float]]) -> float:
    area = 0.0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _dp_open(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        ax, ay = points[first]
        bx, by = points[last]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy) or 1.0
        best_i, best_d = -1, tolerance
        for i in range(first + 1, last):
            px, py = points[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > best_d:
                best_d, best_i = d, i
        if best_i >= 0:
            keep[best_i] = True
            stack.append((first, best_i))
            stack.append((best_i, last))
    return [points[i] for i in range(len(points)) if keep[i]]


def _simplify(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    if len(points) <= 4 or tolerance <= 0:
        return points
    closed = points[0] == points[-1]
    if not closed:
        return _dp_open(points, tolerance)
    ring = points[:-1]
    if len(ring) <= 3:
        return points
    start = ring[0]
    far = max(
        range(1, len(ring)),
        key=lambda i: (ring[i][0] - start[0]) ** 2 + (ring[i][1] - start[1]) ** 2,
    )
    arc1 = _dp_open(ring[: far + 1], tolerance)
    arc2 = _dp_open(ring[far:] + [ring[0]], tolerance)
    merged = arc1 + arc2[1:]
    return merged


def _join_members(geometries: list[list[dict[str, float]]]) -> list[list[tuple[float, float]]]:
    segments = [
        [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
        for geom in geometries
    ]
    segments = [seg for seg in segments if len(seg) >= 2]

    def close(a, b) -> bool:
        return abs(a[0] - b[0]) < 1e-7 and abs(a[1] - b[1]) < 1e-7

    rings: list[list[tuple[float, float]]] = []
    while segments:
        seg = segments.pop(0)
        merged = True
        while merged:
            merged = False
            for i, other in enumerate(segments):
                if close(seg[-1], other[0]):
                    seg = seg + other[1:]
                elif close(seg[-1], other[-1]):
                    seg = seg + list(reversed(other))[1:]
                elif close(seg[0], other[-1]):
                    seg = other[:-1] + seg
                elif close(seg[0], other[0]):
                    seg = list(reversed(other))[:-1] + seg
                else:
                    continue
                segments.pop(i)
                merged = True
                break
        if len(seg) >= 3:
            rings.append(seg)
    return rings


def _element_rings(element: dict[str, Any]) -> list[list[dict[str, float]]]:
    etype = element.get("type")
    if etype == "way":
        geom = element.get("geometry")
        return [geom] if isinstance(geom, list) and len(geom) >= 2 else []
    if etype == "relation":
        outer: list[list[dict[str, float]]] = []
        for member in element.get("members") or []:
            if member.get("type") != "way":
                continue
            role = member.get("role") or ""
            geom = member.get("geometry")
            if role in ("inner", "enclave"):
                continue
            if isinstance(geom, list) and len(geom) >= 2:
                outer.append(geom)
        return outer
    return []


def _parse_building(element: dict[str, Any], project, corridor: _Corridor, corridor_m: float) -> dict[str, Any] | None:
    tags = element.get("tags") or {}
    if not tags.get("building") and not tags.get("building:part"):
        return None
    rings = _element_rings(element)
    if not rings:
        return None
    # Convert outer rings, choose the largest one for relation multipolygons.
    best_ring = None
    best_area = 0.0
    for geom in rings:
        coords = [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
        if len(coords) < 3:
            continue
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        area = abs(_ring_area(coords))
        if area > best_area:
            best_area, best_ring = area, coords
    if best_ring is None:
        return None
    xy = [project(lat, lon) for lat, lon in best_ring]
    if xy[0] == xy[-1]:
        xy = xy[:-1]
    if len(xy) < 3:
        return None
    cx = sum(p[0] for p in xy) / len(xy)
    cy = sum(p[1] for p in xy) / len(xy)
    dist = corridor.distance(cx, cy)
    if dist > corridor_m:
        # Keep a large building if any corner reaches the corridor edge.
        if not (dist < corridor_m + 45 and min(corridor.distance(x, y) for x, y in xy) < corridor_m):
            return None
    xs = [p[0] for p in xy]
    ys = [p[1] for p in xy]
    area = abs(_ring_area(xy))
    if area < 4.0:
        return None
    simplified = _simplify(xy + [xy[0]], 0.35)
    if len(simplified) >= 4 and simplified[0] == simplified[-1]:
        simplified = simplified[:-1]
    if len(simplified) < 3:
        simplified = xy
    oid = int(element.get("id") or 0)
    btype = str(tags.get("building") or tags.get("building:part") or "yes").lower()
    height = parse_length_meters(tags.get("height"))
    levels = _parse_number(tags.get("building:levels"))
    if height is None and levels is not None and levels > 0:
        height = levels * 3.1 + 1.2
    if height is None:
        height = DEFAULT_HEIGHTS.get(btype, DEFAULT_HEIGHTS["yes"])
        height *= 0.82 + 0.36 * _stable(oid, 1)
    min_h = parse_length_meters(tags.get("min_height")) or 0.0
    height = max(2.4, min(160.0, float(height)))
    min_h = max(0.0, min(min_h, height - 2.0))
    height -= min_h

    width_x = max(xs) - min(xs)
    width_y = max(ys) - min(ys)
    min_dim = max(2.4, min(width_x, width_y))
    roof_tag = str(tags.get("roof:shape") or "").lower()
    if roof_tag in ("gabled", "gable", "saltbox"):
        roof_style = 1
    elif roof_tag in ("hipped", "half-hipped", "side_hipped", "mansard"):
        roof_style = 2
    elif roof_tag in ("pyramidal", "cone", "dome", "round", "onion"):
        roof_style = 3
    elif roof_tag in ("flat", "skillion", "shed"):
        roof_style = 0
    else:
        if btype in ("house", "detached", "semidetached_house", "terrace", "villa", "farmhouse", "bungalow"):
            roof_style = 1
        elif btype in ("church", "cathedral", "chapel"):
            roof_style = 1
        elif btype in ("apartments", "residential", "dormitory") and height < 22:
            roof_style = 2
        else:
            roof_style = 0
    if height < 4.2:
        roof_style = 0
    if roof_style == 0:
        roof_h = 0.0
        wall_h = height
    else:
        if roof_style == 3:
            roof_h = max(2.0, min(10.0, min_dim * 0.42))
        elif roof_style == 1:
            roof_h = max(1.8, min(6.5, min_dim * 0.30))
        else:
            roof_h = max(1.6, min(5.5, min_dim * 0.25))
        wall_h = max(2.2, height - roof_h)

    fill = FACADE_COLORS[int(abs(oid)) % len(FACADE_COLORS)]
    roof_fill = ROOF_COLORS[(int(abs(oid)) // 7) % len(ROOF_COLORS)]
    color = _color_from_tag(tags.get("building:colour"), fill)
    roof_color = _color_from_tag(tags.get("roof:colour"), roof_fill)
    name = str(tags.get("name") or "").strip()
    notable_name = ""
    if name and len(name) <= 46:
        tokens = name.lower()
        if (
            height >= 16.0
            or tags.get("tourism")
            or tags.get("historic")
            or tags.get("amenity") in ("school", "university", "college", "place_of_worship", "hospital", "museum")
            or any(word in tokens for word in ("schule", "kirche", "rathaus", "museum", "denkmal", "stadion", "turm", "messe", "schulzentrum"))
        ):
            notable_name = name
    return {
        "p": [[round(x, 1), round(y, 1)] for x, y in simplified],
        "h": round(wall_h, 1),
        "rh": round(roof_h, 1),
        "rs": roof_style,
        "c": color,
        "r": roof_color,
        "x": round(cx, 1),
        "y": round(cy, 1),
        "box": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
        **({"n": notable_name} if notable_name else {}),
    }


def _clip_polyline(points: list[tuple[float, float]], corridor: _Corridor, corridor_m: float, min_len: float = 2) -> list[list[tuple[float, float]]]:
    runs: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for x, y in points:
        inside = corridor.distance(x, y) <= corridor_m
        if inside:
            current.append((x, y))
        else:
            if len(current) >= min_len:
                runs.append(current)
            current = []
    if len(current) >= min_len:
        runs.append(current)
    return runs


def _point_in_polygon(x: float, y: float, poly: list[list[float]]) -> bool:
    inside = False
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        if ((y1 > y) != (y2 > y)) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _build_scene_from_raw(payload: dict[str, Any], points: list[list[float]], *, corridor_m: float = 230.0) -> dict[str, Any]:
    project = _projector(points)
    corridor = _Corridor(points, project)
    buildings: list[dict[str, Any]] = []
    route_xy_raw = [project(float(p[0]), float(p[1])) for p in points if len(p) >= 2]
    route_xy = []
    for i, point in enumerate(route_xy_raw):
        route_xy.append(point)
        if i + 1 < len(route_xy_raw):
            nx, ny = route_xy_raw[i + 1]
            dx, dy = nx - point[0], ny - point[1]
            steps = max(1, int(math.hypot(dx, dy) / 5.0))
            for k in range(1, steps):
                route_xy.append((point[0] + dx * k / steps, point[1] + dy * k / steps))
    roads: list[dict[str, Any]] = []
    rails: list[dict[str, Any]] = []
    water: list[dict[str, Any]] = []
    trees: list[list[float]] = []
    signals: list[list[float]] = []
    seen_canopy: set[tuple[int, int]] = set()

    elements = payload.get("elements") or []
    for element in elements:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags") or {}
        etype = element.get("type")
        if etype == "node":
            lat = element.get("lat")
            lon = element.get("lon")
            geometry = element.get("geometry")
            if (lat is None or lon is None) and isinstance(geometry, list) and geometry:
                lat, lon = geometry[0].get("lat"), geometry[0].get("lon")
            if lat is None or lon is None:
                continue
            x, y = project(float(lat), float(lon))
            if tags.get("natural") == "tree":
                if corridor.distance(x, y) <= 180.0:
                    tree_key = (round(x * 2.0), round(y * 2.0))
                    if tree_key not in seen_canopy:
                        seen_canopy.add(tree_key)
                        trees.append([round(x, 1), round(y, 1)])
            elif tags.get("highway") == "traffic_signals":
                if corridor.distance(x, y) <= corridor_m:
                    signals.append([round(x, 1), round(y, 1)])
            continue
        if etype not in ("way", "relation"):
            continue
        if tags.get("building") or tags.get("building:part"):
            building = _parse_building(element, project, corridor, corridor_m)
            if building:
                # Never let a footprint overlap the actual route centerline.
                minx, miny, maxx, maxy = building["box"]
                poly = building["p"]
                overlaps_route = False
                for rx, ry in route_xy:
                    if rx < minx - 0.5 or rx > maxx + 0.5 or ry < miny - 0.5 or ry > maxy + 0.5:
                        continue
                    inside = False
                    for i in range(len(poly)):
                        x1, y1 = poly[i]
                        x2, y2 = poly[(i + 1) % len(poly)]
                        if ((y1 > ry) != (y2 > ry)) and rx < (x2 - x1) * (ry - y1) / (y2 - y1) + x1:
                            inside = not inside
                    if inside:
                        overlaps_route = True
                        break
                if not overlaps_route:
                    buildings.append(building)
            continue
        if tags.get("highway"):
            highway = str(tags.get("highway") or "").lower()
            if highway in SKIP_HIGHWAYS:
                continue
            width = HIGHWAY_WIDTHS.get(highway, 4.5)
            rings = _element_rings(element)
            if not rings:
                continue
            road_name = str(tags.get("name") or "").strip()[:80]
            for geom in rings:
                coords = [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
                if len(coords) < 2:
                    continue
                xy = [project(lat, lon) for lat, lon in coords]
                for run in _clip_polyline(xy, corridor, corridor_m + 20.0):
                    run = _simplify(run, 1.1)
                    if len(run) >= 2:
                        road = {
                            "p": [[round(x, 1), round(y, 1)] for x, y in run],
                            "w": round(width, 1),
                            "k": highway,
                        }
                        if road_name:
                            road["n"] = road_name
                        roads.append(road)
            continue
        if tags.get("railway") in ("rail", "tram", "light_rail", "narrow_gauge"):
            kind = str(tags.get("railway"))
            width = 3.2 if kind == "rail" else (2.6 if kind == "tram" else 2.8)
            rings = _element_rings(element)
            for geom in rings or []:
                coords = [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
                if len(coords) < 2:
                    continue
                xy = [project(lat, lon) for lat, lon in coords]
                for run in _clip_polyline(xy, corridor, corridor_m + 20.0):
                    run = _simplify(run, 0.9)
                    if len(run) >= 2:
                        rails.append({
                            "p": [[round(x, 1), round(y, 1)] for x, y in run],
                            "w": round(width, 1),
                            "k": kind,
                        })
            continue
        if tags.get("natural") == "water":
            for geom in _element_rings(element):
                coords = [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
                if len(coords) < 3:
                    continue
                if coords[0] != coords[-1]:
                    coords.append(coords[0])
                xy = [project(lat, lon) for lat, lon in coords]
                xs = [p[0] for p in xy]
                ys = [p[1] for p in xy]
                # Keep water bodies that intersect or surround the route corridor.
                cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                if corridor.distance(cx, cy) > corridor_m * 2.2:
                    if min(corridor.distance(x, y) for x, y in xy) > corridor_m:
                        continue
                simplified = _simplify(xy, 1.5)
                if len(simplified) >= 4:
                    water.append({
                        "p": [[round(x, 1), round(y, 1)] for x, y in simplified],
                        "k": "water",
                    })
            continue
        if tags.get("waterway") in ("river", "canal", "stream"):
            for geom in _element_rings(element):
                coords = [(float(pt["lat"]), float(pt["lon"])) for pt in geom if "lat" in pt and "lon" in pt]
                if len(coords) < 2:
                    continue
                xy = [project(lat, lon) for lat, lon in coords]
                for run in _clip_polyline(xy, corridor, corridor_m + 20.0):
                    if len(run) >= 2:
                        water.append({
                            "p": [[round(x, 1), round(y, 1)] for x, y in run],
                            "k": "river",
                            "w": 7.0 if tags.get("waterway") == "river" else 4.0,
                        })

    buildings.sort(key=lambda b: (b["x"], b["y"]))
    # Trees inside building footprints should never be rendered through a roof.
    if buildings and trees:
        def tree_in_building(tree: list[float]) -> bool:
            tx, ty = tree[0], tree[1]
            for building in buildings:
                minx, miny, maxx, maxy = building["box"]
                if tx < minx - 0.6 or tx > maxx + 0.6 or ty < miny - 0.6 or ty > maxy + 0.6:
                    continue
                if _point_in_polygon(tx, ty, building["p"]):
                    return True
            return False

        trees = [tree for tree in trees if not tree_in_building(tree)]
    trees.sort(key=lambda t: (t[0], t[1]))
    if len(trees) > 1800:
        trees = trees[:1800]
    return {
        "attribution": "© OpenStreetMap-Mitwirkende (ODbL)",
        "source": "OpenStreetMap via Overpass API",
        "buildings": buildings,
        "roads": roads,
        "rails": rails,
        "water": water,
        "trees": trees,
        "signals": signals,
    }


def build_osm_scene(root: str | Path, key: str, points: list[list[float]], *, corridor_m: float = 230.0) -> dict[str, Any] | None:
    """Load cached OSM geometry and build the compact local scene, or return None."""
    root = Path(root)
    if len(points) < 2:
        return None
    payload = _load_cache(root, key)
    if payload is None:
        return None
    try:
        scene = _build_scene_from_raw(payload, points, corridor_m=corridor_m)
    except Exception:
        return None
    if not any(scene.get(field) for field in ("buildings", "roads", "rails", "water", "trees", "signals")):
        return None
    return scene
