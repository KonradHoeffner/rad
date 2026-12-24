from __future__ import annotations

import array
import gzip
import json
import math
import sys
from pathlib import Path

from .geo import TrackPoint
from .osm3d import build_osm_scene


# Self-contained DEM helpers so the local game branch works without the
# newer speed-page code from master. Tiles live under gitignored
# work/elevation/N51E012.hgt(.gz).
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
    """Fill GPX points without elevation from cached SRTM/Skadi tiles."""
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


def _elevated_route_points(root: Path, points: list[list[float]]) -> list[list[float]]:
    """Attach DEM elevations to a list of [lat, lon] pairs when tiles are cached."""
    elevations = [0.0] * len(points)
    if points:
        try:
            track = [TrackPoint(lat, lon) for lat, lon in points]
            filled, _ = fill_missing_dem_elevations(track, root)
            elevations = [
                round(float(point.ele), 2) if point.ele is not None else 0.0
                for point in filled
            ]
        except Exception:
            elevations = [0.0] * len(points)
    return [
        [round(lat, 7), round(lon, 7), elev]
        for (lat, lon), elev in zip(points, elevations)
    ]


def _parse_route_points(raw_points: object) -> list[list[float]]:
    if not isinstance(raw_points, list):
        return []
    return [
        [float(item[0]), float(item[1])]
        for item in raw_points
        if isinstance(item, (list, tuple)) and len(item) >= 2
    ]


def _terrain_grid(
    root: Path,
    elevated_points: list[list[float]],
    *,
    margin_m: float = 320.0,
    cols: int = 49,
    rows: int = 49,
) -> dict | None:
    """Sample cached DEM elevations on a regular grid for true 3D terrain."""
    if len(elevated_points) < 2:
        return None
    lat0_deg = float(elevated_points[0][0])
    lon0 = float(elevated_points[0][1])
    lats = [float(p[0]) for p in elevated_points]
    lons = [float(p[1]) for p in elevated_points]
    radius = 6371000.0
    lat0 = math.radians(lat0_deg)
    cos_lat = max(0.1, math.cos(lat0))
    dlat = margin_m / 111320.0
    dlon = margin_m / (111320.0 * cos_lat)
    lat_min, lat_max = min(lats) - dlat, max(lats) + dlat
    lon_min, lon_max = min(lons) - dlon, max(lons) + dlon
    min_x = (lon_min - lon0) * math.pi / 180.0 * radius * cos_lat
    max_x = (lon_max - lon0) * math.pi / 180.0 * radius * cos_lat
    min_y = (lat_min - lat0_deg) * math.pi / 180.0 * radius
    max_y = (lat_max - lat0_deg) * math.pi / 180.0 * radius
    fallback = sum(float(p[2]) for p in elevated_points) / len(elevated_points)
    tile_cache: dict = {}
    elevations: list[list[float]] = []
    for row in range(rows):
        y = min_y + (max_y - min_y) * row / max(1, rows - 1)
        lat = lat0_deg + y / radius * 180.0 / math.pi
        grid_row: list[float] = []
        for col in range(cols):
            x = min_x + (max_x - min_x) * col / max(1, cols - 1)
            lon = lon0 + x / (radius * cos_lat) * 180.0 / math.pi
            elevation = None
            if _load_hgt_tile is not None and _hgt_elevation_at is not None:
                try:
                    tile_lat = math.floor(lat)
                    tile_lon = math.floor(lon)
                    tile = _load_hgt_tile(root, tile_lat, tile_lon, tile_cache)
                    if tile is not None:
                        elevation = _hgt_elevation_at(tile, tile_lat, tile_lon, lat, lon)
                except Exception:
                    elevation = None
            grid_row.append(round(float(elevation) if elevation is not None else fallback, 1))
        elevations.append(grid_row)
    return {
        "minX": round(min_x, 2),
        "maxX": round(max_x, 2),
        "minY": round(min_y, 2),
        "maxY": round(max_y, 2),
        "cols": cols,
        "rows": rows,
        "elevations": elevations,
    }


LANDMARK_COORDS: dict[str, tuple[float, float]] = {
    "Pier 1": (51.28625, 12.34525),
    "Aussichtsturm": (51.2866, 12.3374),
    "Belantis-Pyramide": (51.2440, 12.4250),
    "Kraftwerk Lippendorf": (51.1760, 12.3650),
    "Messe-M": (51.3966, 12.3965),
    "Völkerschlachtdenkmal": (51.3127, 12.4133),
    "Werner-Vogel-Schulzentrum": (51.299734, 12.399028),
}


def _landmark_elevations(root: Path) -> dict[str, float]:
    """Sample cached DEM heights for distant landmarks so they sit correctly."""
    cache: dict = {}
    result: dict[str, float] = {}
    for label, (lat, lon) in LANDMARK_COORDS.items():
        try:
            tile_lat, tile_lon = math.floor(lat), math.floor(lon)
            tile = _load_hgt_tile(root, tile_lat, tile_lon, cache)
            if tile is not None:
                value = _hgt_elevation_at(tile, tile_lat, tile_lon, lat, lon)
                if value is not None:
                    result[label] = round(float(value), 1)
        except Exception:
            continue
    return result


def build_game_route(root: str | Path) -> dict:
    """Build the Cossi lap route (with DEM elevation if cached) for the 3D game."""
    root = Path(root)
    segment_path = root / "data" / "cospudener-segment.json"
    points: list[list[float]] = []
    length_km = 10.829
    name = "Cossi gegen Uhrzeiger proper"
    start = None
    if segment_path.is_file():
        try:
            segment = json.loads(segment_path.read_text(encoding="utf-8"))
            points = _parse_route_points(segment.get("points"))
            length_km = float(segment.get("length_km") or length_km)
            name = str(segment.get("name") or name)
            start = segment.get("start")
        except (OSError, ValueError, TypeError):
            points = []

    elevated = _elevated_route_points(root, points)
    return {
        "name": name,
        "length_km": length_km,
        "start": start,
        "points": elevated,
        "terrain": _terrain_grid(root, elevated),
        "landmark_elevations": _landmark_elevations(root),
        "osm": build_osm_scene(root, "cossi", elevated, corridor_m=220.0),
    }


def build_school_route(root: str | Path) -> dict:
    """Build the home -> Werner-Vogel-Schulzentrum route for the 3D game."""
    root = Path(root)
    route_path = root / "data" / "school-route.json"
    fallback_path = root / "work" / "commute" / "baselines.json"
    raw_route = None
    if route_path.is_file():
        try:
            raw_route = json.loads(route_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raw_route = None
    if raw_route is None and fallback_path.is_file():
        try:
            baselines = json.loads(fallback_path.read_text(encoding="utf-8"))
            raw_route = baselines.get("51.330650,12.408550->51.299700,12.399200")
        except (OSError, ValueError, TypeError):
            raw_route = None

    points: list[list[float]] = []
    length_km = 4.56
    name = "Schulweg: Home → Werner-Vogel-Schulzentrum"
    start = None
    end = None
    if isinstance(raw_route, dict):
        points = _parse_route_points(raw_route.get("points"))
        try:
            length_km = float(raw_route.get("length_km") or raw_route.get("km") or length_km)
        except (ValueError, TypeError):
            pass
        name = str(raw_route.get("name") or name)
        start = raw_route.get("start")
        end = raw_route.get("end")
    if start is None and points:
        start = points[0]
    if end is None and points:
        end = points[-1]
    elevated = _elevated_route_points(root, points)
    return {
        "name": name,
        "length_km": length_km,
        "start": start,
        "end": end,
        "points": elevated,
        "terrain": _terrain_grid(root, elevated),
        "landmark_elevations": _landmark_elevations(root),
        "osm": build_osm_scene(root, "school", elevated, corridor_m=220.0),
    }


def build_satellite_ground(
    root: str | Path,
    points: list[list[float]],
    output_path: str | Path,
    url: str,
    *,
    margin_m: float = 320.0,
    max_size: int = 2048,
    zoom: int = 17,
) -> dict | None:
    """Compose a compact cached Esri satellite orthophoto for a route.

    Returns Web-Mercator-aligned metadata for the 3D game or ``None`` when
    cached tiles or Pillow are unavailable (the game then keeps its procedural
    ground). The world bounds use the same local equirectangular projection as
    the JavaScript route builder (origin at the first route point).
    """
    if len(points) < 2:
        return None
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        tile_dir = Path(root) / "work" / "tiles" / "esri-satellite" / "imagery"
        lat0_deg = float(points[0][0])
        lon0 = float(points[0][1])
        lats = [float(p[0]) for p in points]
        lons = [float(p[1]) for p in points]
        radius = 6371000.0
        lat0 = math.radians(lat0_deg)
        cos_lat = max(0.1, math.cos(lat0))
        dlat = margin_m / 111320.0
        dlon = margin_m / (111320.0 * cos_lat)
        lat_min, lat_max = min(lats) - dlat, max(lats) + dlat
        lon_min, lon_max = min(lons) - dlon, max(lons) + dlon
        min_x = (lon_min - lon0) * math.pi / 180.0 * radius * cos_lat
        max_x = (lon_max - lon0) * math.pi / 180.0 * radius * cos_lat
        min_y = (lat_min - lat0_deg) * math.pi / 180.0 * radius
        max_y = (lat_max - lat0_deg) * math.pi / 180.0 * radius

        world_px = (1 << zoom) * 256
        def tile_x(lon: float) -> float:
            return (lon + 180.0) / 360.0 * world_px
        def tile_y(lat: float) -> float:
            r = math.radians(lat)
            return (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * world_px
        left, right = tile_x(lon_min), tile_x(lon_max)
        top, bottom = tile_y(lat_max), tile_y(lat_min)
        tx_min, tx_max = math.floor(left / 256), math.ceil(right / 256) - 1
        ty_min, ty_max = math.floor(top / 256), math.ceil(bottom / 256) - 1
        cached = []
        for x in range(tx_min, tx_max + 1):
            for y in range(ty_min, ty_max + 1):
                tile_path = tile_dir / str(zoom) / str(x) / f"{y}.png"
                if not tile_path.is_file() or tile_path.stat().st_size == 0:
                    return None
                cached.append((x, y, tile_path))
        cols = tx_max - tx_min + 1
        rows = ty_max - ty_min + 1
        mosaic = Image.new("RGB", (cols * 256, rows * 256))
        for x, y, tile_path in cached:
            with Image.open(tile_path) as tile:
                mosaic.paste(tile.convert("RGB"), ((x - tx_min) * 256, (y - ty_min) * 256))
        crop = (
            left - tx_min * 256,
            top - ty_min * 256,
            right - tx_min * 256,
            bottom - ty_min * 256,
        )
        crop_w = max(1.0, right - left)
        crop_h = max(1.0, bottom - top)
        def pow2_nearest(value: float) -> int:
            value = max(128.0, min(float(max_size), value))
            low = 1
            while low * 2 <= value:
                low *= 2
            high = min(max_size, low * 2)
            return int(low if value - low <= high - value else high)
        if crop_w >= crop_h:
            out_w = pow2_nearest(max_size)
            out_h = pow2_nearest(out_w * crop_h / crop_w)
        else:
            out_h = pow2_nearest(max_size)
            out_w = pow2_nearest(out_h * crop_w / crop_h)
        image = mosaic.resize((out_w, out_h), Image.Resampling.LANCZOS, box=crop)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(output_path, "JPEG", quality=82, optimize=True)
        return {
            "url": url,
            "width": out_w,
            "height": out_h,
            "zoom": zoom,
            "attribution": "Esri World Imagery",
            "bounds": {
                "minX": round(min_x, 2),
                "maxX": round(max_x, 2),
                "minY": round(min_y, 2),
                "maxY": round(max_y, 2),
            },
        }
    except Exception:
        return None


def _fmt_km(length_km: float) -> str:
    text = f"{length_km:.3f}".rstrip("0")
    whole, _, frac = text.partition(".")
    if len(frac) < 2:
        frac = frac.ljust(2, "0")
    return f"{whole},{frac[:3]}"


_GENERIC_START_TEXT = (
    "Einzelspieler mit Pfeiltasten oder Zweispieler-Splitscreen (links Pfeiltasten, "
    "rechts Nummernblock 8/2/4/6, 5 bremst). Bremsen: ↓ bzw. Numpad 5. "
    "Über 200 W Dauerleistung leert sich die W′-Reserve, darunter füllt sie sich wieder auf."
)

GAME_KINDS: dict[str, dict[str, str]] = {
    "cossi": {
        "page_title": "Cossi-Rennen 3D — Konrad Fahrrad Leipzig",
        "heading": "Cossi-Rennen 3D",
        "lead": (
            "Eine Runde „Cossi gegen Uhrzeiger proper“ ({km} km) in 3D:\n"
            "  mit den Pfeiltasten steuern, das Tempo einteilen und die Ausdauerreserve W′\n"
            "  über die Runde bringen. Wer zu hart anfährt, muss locker fahren, um wieder\n"
            "  Energie zu tanken."
        ),
        "canvas_label": "3D-Ansicht der Cossi-Runde",
        "start_title": "Bereit für eine Runde um den Cossi-See?",
        "intro_text": (
            "Starte am Buszubringer, umrunde den See gegen den Uhrzeigersinn\n"
            "          und manage deine Leistung: Über 200 W Dauerleistung leert sich die W′-Reserve,\n"
            "          darunter füllt sie sich wieder auf."
        ),
        "start_text": _GENERIC_START_TEXT,
        "goal_text": "Ziel: {km} km. Bei leerer W′-Reserve geht nur noch ~140 W (Bonk).",
        "water_legend": '      <span><i style="background:#2f6690"></i>Cossi-See</span>\n',
        "grass_label": "Ufer / Gras",
        "elevation_source": "Cossi-Höhendaten",
        "map_sentence": "Die Karte zeigt die Position auf der Runde und den See im Inneren.",
        "route_name": "Cossi gegen Uhrzeiger proper",
        "route_phrase": "eine Runde Cossi gegen Uhrzeiger proper",
        "finish_title": "Runde geschafft!",
        "finished_hint": "Runde beendet · mit R oder „Noch einmal“ neu starten",
        "scene": "lake",
        "data_url": "data/cossi-game.json",
        "ai_data_url": "data/speed-map.json",
        "ai_legend": (
            '      <span><i style="background:linear-gradient(90deg,#e9d5ff,#4c1d95)"></i>'
            'KI-Gegner (GPX-Runden)</span>\n'
        ),
        "ai_note": (
            "<li><strong>KI-Gegner aus GPX-Runden:</strong> Die 38 aufgezeichneten "
            "Cossi-Runden aus dem Gleichzeitig-Rennen fahren als KI mit – Rose in "
            "Violett-Tönen, Rabeneick in Blau, Dunkelblau und Schwarz. Im "
            "Zweispieler-Splitscreen sind beide Spieler auf der Strecke und der "
            "Minikarte sichtbar.</li>"
        ),
        "ground_note": (
            "Der 3D-Hintergrund nutzt ein aus dem Tile-Cache gerendertes "
            "Esri-Satellitenbild der Cossi-Strecke (bei fehlenden Kacheln "
            "prozedurale Landschaft als Fallback)."
        ),
        "world_note": (
            "<li><strong>Gebäude &amp; Wahrzeichen am Cossi:</strong> Am Ufer stehen "
            "die Pier 1 mit Holzdeck, der Aussichtsturm, Brücken über den "
            "Buszubringer und am Horizont die Belantis-Pyramide, das Messe-M, "
            "das Völkerschlachtdenkmal und das Kraftwerk mit Kühlturm und "
            "Schornsteinen zu sehen. Gebäude, Straßen, Wege und Bäume stammen "
            "aus echten OpenStreetMap-Daten (© OpenStreetMap-Mitwirkende); "
            "Terrain, Gebäude und Fahrzeuge sitzen auf realen DEM-Höhen.</li>"
        ),
        "swim_note": (
            "<li><strong>See &amp; Ufer:</strong> Wer auf der Seeseite über die "
            "Uferkante lenkt, fällt ins Wasser. Dort schwimmt man langsam mit "
            "←/→ zurück ans Ufer und ↑/↓ vor oder zurück; am Ufer klettert man "
            "nach kurzer Zeit wieder auf die Straße.</li>"
        ),
    },
    "school": {
        "page_title": "Schulweg-Rennen 3D — Konrad Fahrrad Leipzig",
        "heading": "Schulweg-Rennen 3D",
        "lead": (
            "Unser Schulweg von zu Hause zum Werner-Vogel-Schulzentrum ({km} km) in 3D:\n"
            "  mit den Pfeiltasten steuern, das Tempo einteilen und die Ausdauerreserve W′\n"
            "  über die Strecke bringen. Wer zu hart anfährt, muss locker fahren, um wieder\n"
            "  Energie zu tanken."
        ),
        "canvas_label": "3D-Ansicht des Schulwegs",
        "start_title": "Bereit für den Schulweg?",
        "intro_text": (
            "Starte zu Hause und fahre den Schulweg zum Werner-Vogel-Schulzentrum.\n"
            "          Über 200 W Dauerleistung leert sich die W′-Reserve, darunter füllt sie sich wieder auf."
        ),
        "start_text": _GENERIC_START_TEXT,
        "goal_text": "Ziel: {km} km. Bei leerer W′-Reserve geht nur noch ~140 W (Bonk).",
        "water_legend": "",
        "grass_label": "Grün / Rand",
        "elevation_source": "Höhendaten des Schulwegs",
        "map_sentence": "Die Karte zeigt die Position auf dem Schulweg.",
        "route_name": "Schulweg: Home → Werner-Vogel-Schulzentrum",
        "route_phrase": "unser Schulweg",
        "finish_title": "Schulweg geschafft!",
        "finished_hint": "Schulweg beendet · mit R oder „Noch einmal“ neu starten",
        "scene": "school",
        "data_url": "data/school-game.json",
        "ai_data_url": "",
        "ai_legend": "",
        "ai_note": "",
        "ground_note": (
            "Der 3D-Hintergrund nutzt ein aus dem Tile-Cache gerendertes "
            "Esri-Satellitenbild des Schulwegs (bei fehlenden Kacheln "
            "prozedurale Landschaft als Fallback)."
        ),
        "world_note": (
            "<li><strong>Stadtleben auf dem Schulweg:</strong> Entlang der Straße "
            "stehen Stadtgebäude mit Fassaden und Fenstern, Brücken, das "
            "Völkerschlachtdenkmal und das Messe-M am Horizont; Autos, "
            "Straßenbahn, Bus, Fußgänger und Ampeln beleben die Fahrt, "
            "dazu Radwege, Seitenstraßen, Schienen und Zebrastreifen. "
            "Gebäude, Straßen, Schienen, Wege und Bäume stammen aus echten "
            "OpenStreetMap-Daten (© OpenStreetMap-Mitwirkende). Alles nutzt reale "
            "DEM-Höhen, auf dem Schulweg stehen "
            "keine erfundenen Bäume. Wer in ein Gebäude fährt, stürzt vom Rad "
            "und steigt nach kurzer Pause automatisch wieder auf.</li>"
        ),
        "swim_note": "",
    },
}


def game_html(kind: str = "cossi", length_km: float | None = None) -> str:
    cfg = GAME_KINDS.get(kind, GAME_KINDS["cossi"])
    km_text = _fmt_km(
        float(length_km)
        if length_km is not None
        else (4.56 if cfg["scene"] == "school" else 10.829)
    )
    page = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PAGE_TITLE__</title>
<style>
:root { color-scheme: dark; --bg:#101722; --card:#182231; --ink:#eef2f7; --muted:#9fb0c4; --line:#2c3a4d; --accent:#b388ff; --green:#5fd38d; --amber:#f2c14e; --red:#ff6b6b; }
* { box-sizing:border-box; }
body { margin:0; background:radial-gradient(circle at top,#1b2940 0,#101722 55%); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.5; }
main { max-width:1180px; margin:0 auto; padding:22px 20px 40px; }
.topbar { display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center; margin-bottom:16px; font-size:.9rem; }
.topbar a { color:var(--accent); text-decoration:none; }
.topbar a:hover { text-decoration:underline; }
h1 { margin:0 0 8px; font-size:clamp(1.8rem,4vw,2.6rem); line-height:1.15; }
.lead { color:var(--muted); font-size:1.02rem; margin:0 0 18px; max-width:850px; }
.panel { background:rgba(24,34,49,.92); border:1px solid var(--line); border-radius:16px; padding:18px; margin-top:18px; box-shadow:0 10px 30px rgba(0,0,0,.3); }
.game-toolbar { display:flex; flex-wrap:wrap; gap:10px 14px; align-items:end; margin-bottom:12px; font-size:.88rem; color:var(--muted); }
.game-toolbar label { display:flex; flex-direction:column; gap:4px; }
.game-toolbar label.hidden { display:none; }
.game-toolbar select { padding:7px 10px; border:1px solid var(--line); border-radius:8px; background:#0f1724; color:var(--ink); font:inherit; }
.btn { padding:8px 14px; border:1px solid var(--line); border-radius:9px; background:#223149; color:var(--ink); font:inherit; font-weight:650; cursor:pointer; }
.btn:hover { border-color:var(--accent); }
.btn.primary { background:var(--accent); border-color:var(--accent); color:#171020; }
.game-stage { position:relative; height:clamp(420px,62vh,740px); border-radius:12px; overflow:hidden; border:1px solid var(--line); background:#8db8df; }
#game-gl, #game-canvas { position:absolute; inset:0; width:100%; height:100%; display:block; }
#game-gl { z-index:0; }
#game-canvas { z-index:1; }
.game-huds { position:absolute; inset:0; display:flex; pointer-events:none; z-index:2; }
.player-hud { position:relative; flex:1 1 0; min-width:0; }
.player-hud.hidden { display:none; }
.game-hud { position:absolute; left:12px; top:12px; display:flex; flex-wrap:wrap; gap:8px; pointer-events:none; max-width:calc(100% - 24px); }
.hud-block { display:flex; gap:14px; background:rgba(11,17,27,.66); border:1px solid rgba(255,255,255,.16); border-radius:10px; padding:7px 11px; backdrop-filter:blur(4px); }
.hud-block div { display:flex; flex-direction:column; min-width:64px; }
.hud-block span { color:#c6d3e3; font-size:.68rem; text-transform:uppercase; letter-spacing:.04em; }
.hud-block strong { font-size:1rem; font-variant-numeric:tabular-nums; }
.hud-power strong { color:#d9c2ff; }
.hud-street div { min-width:150px; max-width:260px; }
.hud-street strong { color:#ffe29a; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.stamina-wrap { position:absolute; left:12px; bottom:12px; right:12px; background:rgba(11,17,27,.72); border:1px solid rgba(255,255,255,.16); border-radius:10px; padding:8px 12px; backdrop-filter:blur(4px); }
.stamina-head { display:flex; justify-content:space-between; gap:12px; font-size:.78rem; color:#d6e0ec; }
.stamina-head strong { font-variant-numeric:tabular-nums; }
.stamina-bar { height:12px; margin-top:5px; border-radius:99px; background:#2a3546; overflow:hidden; }
.stamina-bar i { display:block; height:100%; width:100%; border-radius:99px; background:linear-gradient(90deg,#37b26c,#7ce39e); transition:background .2s; }
.stamina-hint { margin-top:5px; font-size:.72rem; color:#c6d3e3; }
.game-overlay { position:absolute; inset:0; z-index:3; display:flex; align-items:center; justify-content:center; background:rgba(7,11,18,.58); padding:20px; }
.game-overlay.hidden { display:none; }
.overlay-card { width:min(560px,100%); background:rgba(18,27,42,.96); border:1px solid #3a4e69; border-radius:14px; padding:20px 22px; box-shadow:0 18px 50px rgba(0,0,0,.5); }
.overlay-card h2 { margin:0 0 8px; font-size:1.35rem; }
.overlay-card p { margin:8px 0; color:#c8d5e4; font-size:.92rem; }
.overlay-card ul { margin:10px 0 12px; padding-left:20px; color:#c8d5e4; font-size:.9rem; }
.overlay-card li { margin:3px 0; }
.overlay-card .keys { display:flex; flex-wrap:wrap; gap:6px; margin:10px 0; }
kbd { display:inline-block; padding:2px 7px; border:1px solid #4b607d; border-bottom-width:2px; border-radius:6px; background:#0f1724; color:#eef2f7; font:inherit; font-size:.82rem; }
.controls-row { display:flex; flex-wrap:wrap; gap:10px; align-items:center; }
.game-note { color:var(--muted); font-size:.84rem; margin:10px 0 0; }
.method-list { margin:8px 0 0; padding-left:20px; color:#cfdae8; font-size:.9rem; }
.method-list li { margin:5px 0; }
.legend-row { display:flex; flex-wrap:wrap; gap:8px 18px; margin:8px 0 0; font-size:.84rem; color:var(--muted); }
.legend-row i { display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:5px; vertical-align:-1px; }
#game-panel:fullscreen { width:100vw; height:100vh; margin:0; border:0; border-radius:0; padding:12px; display:flex; flex-direction:column; background:#101722; }
#game-panel:fullscreen .game-stage { flex:1; height:auto; min-height:0; }
@media (max-width:700px) {
  .game-stage { height:62vh; min-height:400px; }
  .hud-block { gap:9px; padding:6px 8px; }
  .hud-block strong { font-size:.86rem; }
  .hud-block div { min-width:50px; }
  .player-hud .hud-block { gap:7px; padding:5px 7px; }
  .player-hud .hud-block strong { font-size:.8rem; }
  .player-hud .hud-block div { min-width:44px; }
  .player-hud .stamina-wrap { left:6px; right:6px; bottom:6px; padding:6px 8px; }
}
</style>
</head>
<body>
<main>
  <nav class="topbar">
    <a href="index.html">← Übersicht &amp; Berichte</a>
    <a href="speed.html">Tempo &amp; Übersetzung</a>
    <a href="map.html">Interaktive Heatmap</a>
    <a href="game.html">Cossi-Rennen 3D</a>
    <a href="school.html">Schulweg-Rennen 3D</a>
  </nav>
  <h1>__HEADING__</h1>
  <p class="lead">__LEAD__</p>

  <section class="panel" id="game-panel">
    <div class="game-toolbar">
      <label>Modus <select id="mode-select">
        <option value="single">Einzelspieler</option>
        <option value="two">Zweispieler-Splitscreen</option>
      </select></label>
      <label>Fahrrad <select id="bike-select">
        <option value="rose">Rose Backroad (links, Pfeiltasten)</option>
        <option value="rabeneick">Rabeneick (links, Pfeiltasten)</option>
      </select></label>
      <label id="bike2-label" class="hidden">Fahrrad 2 <select id="bike2-select">
        <option value="rose">Rose Backroad (rechts, Nummernblock)</option>
        <option value="rabeneick">Rabeneick (rechts, Nummernblock)</option>
      </select></label>
      <button type="button" class="btn primary" id="game-start-button">▶ Rennen starten</button>
      <button type="button" class="btn" id="game-reset-button">↺ Neu starten</button>
      <button type="button" class="btn" id="game-fullscreen-button">⛶ Vollbild</button>
    </div>
    <div class="game-stage">
      <canvas id="game-gl" aria-hidden="true"></canvas>
      <canvas id="game-canvas" aria-label="__CANVAS_LABEL__"></canvas>
      <div class="game-huds">
        <div class="player-hud" id="hud-p1">
          <div class="game-hud">
            <div class="hud-block hud-street">
              <div><span>Straße</span><strong id="hud-street">Unbenannt</strong></div>
            </div>
            <div class="hud-block">
              <div><span>Zeit</span><strong id="hud-time">0:00</strong></div>
              <div><span>Strecke</span><strong id="hud-dist">0,00 km</strong></div>
              <div><span>Tempo</span><strong id="hud-speed">0,0 km/h</strong></div>
            </div>
            <div class="hud-block hud-power">
              <div><span>Leistung</span><strong id="hud-power">0 W</strong></div>
              <div><span>Vorgabe</span><strong id="hud-target">0 W</strong></div>
              <div><span>Schräglage</span><strong id="hud-lean">0°</strong></div>
            </div>
          </div>
          <div class="stamina-wrap">
            <div class="stamina-head"><span>Ausdauerreserve W′</span><strong id="hud-wbal">18,0 / 18,0 kJ</strong></div>
            <div class="stamina-bar"><i id="wbal-bar"></i></div>
            <div class="stamina-hint" id="hud-hint">Losfahren mit ↑ · unter 200 W erholt sich die Reserve</div>
          </div>
        </div>
        <div class="player-hud hidden" id="hud-p2">
          <div class="game-hud">
            <div class="hud-block hud-street">
              <div><span>Straße</span><strong id="hud2-street">Unbenannt</strong></div>
            </div>
            <div class="hud-block">
              <div><span>Zeit</span><strong id="hud2-time">0:00</strong></div>
              <div><span>Strecke</span><strong id="hud2-dist">0,00 km</strong></div>
              <div><span>Tempo</span><strong id="hud2-speed">0,0 km/h</strong></div>
            </div>
            <div class="hud-block hud-power">
              <div><span>Leistung</span><strong id="hud2-power">0 W</strong></div>
              <div><span>Vorgabe</span><strong id="hud2-target">0 W</strong></div>
              <div><span>Schräglage</span><strong id="hud2-lean">0°</strong></div>
            </div>
          </div>
          <div class="stamina-wrap">
            <div class="stamina-head"><span>Ausdauerreserve W′</span><strong id="hud2-wbal">18,0 / 18,0 kJ</strong></div>
            <div class="stamina-bar"><i id="wbal2-bar"></i></div>
            <div class="stamina-hint" id="hud2-hint">Nummernblock: 8 treten · 5 bremsen · 2 Leistung runter · 4/6 lenken</div>
          </div>
        </div>
      </div>
      <div class="game-overlay" id="game-overlay">
        <div class="overlay-card">
          <h2 id="overlay-title">__START_TITLE__</h2>
          <p id="overlay-text">__INTRO_TEXT__</p>
          <ul>
            <li>Spieler 1: <kbd>↑</kbd> treten &nbsp; <kbd>↓</kbd> bremsen &nbsp; <kbd>←</kbd> <kbd>→</kbd> lenken</li>
            <li>Spieler 2 (Splitscreen): <kbd>8</kbd> treten &nbsp; <kbd>5</kbd> bremsen &nbsp; <kbd>2</kbd> Leistung runter &nbsp; <kbd>4</kbd> <kbd>6</kbd> lenken (Nummernblock)</li>
            <li>Wendekreis &amp; Grip beachten &nbsp; <kbd>R</kbd> neu starten</li>
            <li>__GOAL_TEXT__</li>
          </ul>
          <div class="controls-row">
            <button type="button" class="btn primary" id="overlay-start-button">▶ Rennen starten</button>
          </div>
        </div>
      </div>
    </div>
    <p class="game-note" id="game-status">Streckendaten werden geladen …</p>
    <div class="legend-row">
      <span><i style="background:#b388ff"></i>Rose Backroad</span>
      <span><i style="background:#3b82f6"></i>Rabeneick</span>
__WATER_LEGEND____AI_LEGEND__      <span><i style="background:#5f8f4b"></i>__GRASS_LABEL__</span>
    </div>
  </section>

  <section class="panel">
    <h2>Ausdauer &amp; Physik</h2>
    <ul class="method-list">
      <li><strong>Dauerleistung (CP): 200 W.</strong> Darüber leert sich die anaerobe Reserve W′
      (18 kJ) linear mit der Mehrleistung; darunter erholt sie sich wieder. Bei leerer Reserve
      sinkt die mögliche Leistung auf etwa 140 W, bis man locker genug fährt.</li>
      <li><strong>Realistische Fahrphysik:</strong> Rollwiderstand (Asphalt, im Gras deutlich
      höher), Luftwiderstand, Steigung aus den __ELEVATION_SOURCE__ und Gewicht. Rose Backroad:
      96 kg Systemgewicht, cW·A 0,36 m², 97 % Wirkungsgrad; Rabeneick: 103 kg, 0,50 m², 85 %.
      Beide mit Wachs wie in der Leistungsschätzung auf der Tempeseite.</li>
      <li><strong>Zweispieler-Splitscreen:</strong> Im Modus „Zweispieler-Splitscreen“ fahren
      beide Fahrräder gleichzeitig in geteilter 3D-Ansicht (links Spieler 1, rechts
      Spieler 2). Spieler 1 steuert mit den Pfeiltasten, Spieler 2 mit dem Nummernblock
      (8 treten, 5 bremsen, 2 Leistung senken, 4/6 lenken). Jeder hat eigene Leistung,
      W′-Reserve und Fahrradwahl; wer zuerst im Ziel ist, gewinnt.</li>
      __AI_NOTE__
      <li><strong>Steuerung &amp; Fahrverhalten:</strong> ↑ erhöht die Tretleistung, ↓ bremst
      (und senkt die Vorgabe), ←/→ lenkt. Der Lenkwinkel ist begrenzt (Radstand 1,08 m,
      maximaler Einschlag ca. 29° → kleinster Wendekreis ca. 4 m Durchmesser bei Schrittempo);
      bei Tempo begrenzt die Reibung (μ ≈ 0,85 auf Asphalt, 0,45 im Gras) die Querbeschleunigung.
      Zu schnelles oder zu scharfes Lenken lässt das Rad über die Vorderräder hinausrutschen:
      es verliert Grip und Tempo und trägt nach außen. Wer über 3,2 m hinaus ins Gras fährt,
      verliert durch höheren Rollwiderstand zusätzlich Tempo. Die Karte zeigt die Position
      __MAP_SENTENCE__</li>
      <li><strong>Satellitenbild-Untergrund:</strong> __GROUND_NOTE__</li>
      __WORLD_NOTE__
      __SWIM_NOTE__
    </ul>
  </section>
</main>
<script>
(function () {
  const canvas = document.getElementById('game-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const glCanvas = document.getElementById('game-gl');
  let gl = null;
  let groundProgram = null;
  let groundTexture = null;
  let groundHeightTexture = null;
  let groundTerrainMeta = null;
  let groundTerrainRange = null;
  let groundUniforms = null;
  let groundMeta = null;
  let satelliteReady = false;
  const overlay = document.getElementById('game-overlay');
  const overlayTitle = document.getElementById('overlay-title');
  const overlayText = document.getElementById('overlay-text');
  const startButton = document.getElementById('game-start-button');
  const overlayStart = document.getElementById('overlay-start-button');
  const resetButton = document.getElementById('game-reset-button');
  const fullscreenButton = document.getElementById('game-fullscreen-button');
  const bikeSelect = document.getElementById('bike-select');
  const modeSelect = document.getElementById('mode-select');
  const bike2Select = document.getElementById('bike2-select');
  const bike2Label = document.getElementById('bike2-label');
  const hudP2 = document.getElementById('hud-p2');
  const panel = document.getElementById('game-panel');
  const statusEl = document.getElementById('game-status');
  const hudStreet = document.getElementById('hud-street');
  const hudTime = document.getElementById('hud-time');
  const hudDist = document.getElementById('hud-dist');
  const hudSpeed = document.getElementById('hud-speed');
  const hudPower = document.getElementById('hud-power');
  const hudTarget = document.getElementById('hud-target');
  const hudLean = document.getElementById('hud-lean');
  const hudWbal = document.getElementById('hud-wbal');
  const wbalBar = document.getElementById('wbal-bar');
  const hudHint = document.getElementById('hud-hint');
  const hudRefs1 = {
    street: hudStreet, time: hudTime, dist: hudDist, speed: hudSpeed, power: hudPower,
    target: hudTarget, lean: hudLean, wbal: hudWbal, bar: wbalBar, hint: hudHint
  };
  const hudRefs2 = {
    street: document.getElementById('hud2-street'),
    time: document.getElementById('hud2-time'),
    dist: document.getElementById('hud2-dist'),
    speed: document.getElementById('hud2-speed'),
    power: document.getElementById('hud2-power'),
    target: document.getElementById('hud2-target'),
    lean: document.getElementById('hud2-lean'),
    wbal: document.getElementById('hud2-wbal'),
    bar: document.getElementById('wbal2-bar'),
    hint: document.getElementById('hud2-hint')
  };

  const GAME_CONFIG = __GAME_CONFIG__;

  const CP = 200.0;
  const W_MAX = 18000.0;
  const GRAVITY = 9.81;
  const RHO = 1.2;
  const ROAD_HALF = 3.2;
  const BIKE_COLORS = { rose: '#b388ff', rabeneick: '#3b82f6' };
  const ROSE_PALETTE = ['#e9d5ff','#d8b4fe','#c084fc','#a855f7','#9333ea','#7e22ce','#6b21a8','#4c1d95','#3b0764'];
  const RABENEICK_PALETTE = ['#3b82f6','#1d4ed8','#1e3a8a','#0f172a','#000000'];
  const BIKES = {
    rose: { name: 'Rose Backroad', mass: 96.0, cda: 0.36, eff: 0.97, crr: 0.005 },
    rabeneick: { name: 'Rabeneick', mass: 103.0, cda: 0.50, eff: 0.85, crr: 0.005 }
  };
  const STEP = 5.0;
  const MAX_DIST = 230.0;
  // Realistic bicycle geometry and grip: max steering lock gives ~2 m turning
  // radius at walking pace; at speed lateral grip (mu*g) limits the yaw rate.
  const WHEELBASE_M = 1.08;
  const MAX_STEER_ANGLE = Math.PI * 0.16;
  const STEER_RATE = 1.4;
  const STEER_RETURN_RATE = 2.8;
  const GRIP_ASPHALT = 0.85;
  const GRIP_GRASS = 0.45;
  const LAKE_EDGE = ROAD_HALF + 0.35;
  const SWIM_SIDE_SPEED = 1.35;
  const SWIM_CLIMB_TIME = 1.6;
  const keys = {};
  let route = null;
  let camera = { W: 1000, H: 560, dpr: 1 };
  let lastFrame = 0;
  let state = 'loading';
  let twoPlayer = false;
  let bike = BIKES.rose;
  let bikeKey = 'rose';
  let bike2 = BIKES.rose;
  let bike2Key = 'rose';
  let sim = null;
  let sim2 = null;
  let aiOpponents = [];
  let raceClock = 0;
  let ambientClock = 0;

  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
  function fmt1(value) { return Number(value).toLocaleString('de-DE', {minimumFractionDigits: 1, maximumFractionDigits: 1}); }
  function fmt2(value) { return Number(value).toLocaleString('de-DE', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
  function wrapAngle(angle) {
    while (angle > Math.PI) angle -= Math.PI * 2;
    while (angle < -Math.PI) angle += Math.PI * 2;
    return angle;
  }
  function formatTime(seconds) {
    const total = Math.max(0, Math.round(seconds));
    const m = Math.floor(total / 60);
    return m + ':' + String(total % 60).padStart(2, '0');
  }

  function paletteColor(index, count, palette) {
    if (!palette || palette.length === 0) return '#ffffff';
    if (count <= 1 || palette.length <= 1) return palette[0];
    const position = Math.round(index * (palette.length - 1) / (count - 1));
    return palette[Math.max(0, Math.min(palette.length - 1, position))];
  }

  function buildAiOpponents(payload) {
    if (!route || !payload || !Array.isArray(payload.laps)) return [];
    const roseLaps = [];
    const otherLaps = [];
    for (const lap of payload.laps) {
      if (lap.bike === 'rose' || lap.bike_class === 'rose') roseLaps.push(lap);
      else otherLaps.push(lap);
    }
    const result = [];
    let laneCounter = 0;
    function addGroup(laps, palette) {
      laps.forEach((lap, index) => {
        const samples = (lap.samples || []).map(sample => {
          const elapsed = Number(sample[2]) || 0;
          const kmValue = Number(sample[4]);
          const meters = Number.isFinite(kmValue)
            ? kmValue * 1000
            : (Number(lap.distance_km || 0) * 1000 *
               (elapsed / Math.max(1, Number(lap.duration_s) || 1)));
          return [elapsed, Math.max(0, meters)];
        }).filter(item => Number.isFinite(item[0]) && Number.isFinite(item[1]));
        if (samples.length === 0) return;
        samples.sort((a, b) => a[0] - b[0]);
        const maxS = Math.max(samples[samples.length - 1][1], 1);
        const scale = route.lengthM / maxS;
        samples.forEach(item => { item[1] = Math.min(route.lengthM, item[1] * scale); });
        const duration = Math.max(samples[samples.length - 1][0], Number(lap.duration_s) || 1);
        const lateral = ((laneCounter % 7) - 3) * 0.72;
        laneCounter++;
        result.push({
          id: lap.id || lap.activity_id || ('ai-' + result.length),
          name: lap.date_label || lap.date || 'KI',
          color: paletteColor(index, laps.length, palette),
          samples,
          duration,
          lateral
        });
      });
    }
    addGroup(roseLaps, ROSE_PALETTE);
    addGroup(otherLaps, RABENEICK_PALETTE);
    return result;
  }

  function aiPositionAt(ai, t) {
    const samples = ai.samples;
    if (!samples || samples.length === 0) return 0;
    if (t <= samples[0][0]) return samples[0][1];
    const last = samples[samples.length - 1];
    if (t >= last[0]) return last[1];
    let lo = 0;
    let hi = samples.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (samples[mid][0] <= t) lo = mid;
      else hi = mid;
    }
    const a = samples[lo];
    const b = samples[hi];
    const span = (b[0] - a[0]) || 1;
    const f = clamp((t - a[0]) / span, 0, 1);
    return a[1] + (b[1] - a[1]) * f;
  }

  function loadAiOpponents() {
    aiOpponents = [];
    raceClock = 0;
    if (!GAME_CONFIG.aiDataUrl) return;
    fetch(GAME_CONFIG.aiDataUrl)
      .then(response => {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .then(payload => {
        aiOpponents = buildAiOpponents(payload);
        if (statusEl && route) {
          statusEl.textContent = route.name + ' · ' + fmt2(route.lengthM / 1000) + ' km' +
            (aiOpponents.length ? ' · ' + aiOpponents.length + ' KI-Gegner (GPX-Runden)' : '') +
            ' · Pfeiltasten (bzw. Nummernblock in Zweispieler) · mit Enter oder ↑ starten';
        }
      })
      .catch(() => { aiOpponents = []; });
  }

  function buildRoute(raw) {
    const pts = (raw.points || []);
    if (pts.length < 3) return null;
    const R = 6371000.0;
    const lat0 = pts[0][0] * Math.PI / 180;
    const lon0 = pts[0][1];
    const world = pts.map(p => ({
      lat: p[0], lon: p[1], ele: Number(p[2] || 0),
      x: (p[1] - lon0) * Math.PI / 180 * R * Math.cos(lat0),
      y: (p[0] - pts[0][0]) * Math.PI / 180 * R
    }));
    const cumulative = [0];
    for (let i = 1; i < world.length; i++) {
      const dx = world[i].x - world[i - 1].x;
      const dy = world[i].y - world[i - 1].y;
      cumulative.push(cumulative[i - 1] + Math.hypot(dx, dy));
    }
    const total = cumulative[cumulative.length - 1];
    if (total < 10) return null;
    const dense = [];
    let seg = 0;
    for (let s = 0; s <= total + 1e-6; s += STEP) {
      const dist = Math.min(s, total);
      while (seg < cumulative.length - 2 && cumulative[seg + 1] < dist) seg++;
      const span = cumulative[seg + 1] - cumulative[seg] || 1;
      const f = clamp((dist - cumulative[seg]) / span, 0, 1);
      const a = world[seg], b = world[seg + 1];
      dense.push({
        x: a.x + (b.x - a.x) * f,
        y: a.y + (b.y - a.y) * f,
        ele: a.ele + (b.ele - a.ele) * f,
        s: dist
      });
    }
    if (dense[dense.length - 1].s < total - 1e-3) {
      const last = world[world.length - 1];
      dense.push({x: last.x, y: last.y, ele: last.ele, s: total});
    }
    for (let i = 0; i < dense.length; i++) {
      const prev = dense[Math.max(0, i - 1)];
      const next = dense[Math.min(dense.length - 1, i + 1)];
      const dx = next.x - prev.x, dy = next.y - prev.y;
      dense[i].heading = Math.atan2(dy, dx);
      const e0 = dense[Math.max(0, i - 3)], e1 = dense[Math.min(dense.length - 1, i + 3)];
      const ds = e1.s - e0.s;
      dense[i].slope = ds > 1 ? clamp((e1.ele - e0.ele) / ds, -0.08, 0.08) : 0;
    }
    for (let i = 0; i < dense.length; i++) {
      const prev = dense[Math.max(0, i - 5)];
      const next = dense[Math.min(dense.length - 1, i + 5)];
      const ds = next.s - prev.s;
      dense[i].curvature = ds > 2 ? wrapAngle(next.heading - prev.heading) / ds : 0;
    }
    const osm = raw.osm || null;
    // Resolve the named OSM street for every 5 m route sample so the HUD can
    // show the current road (per player in split-screen).
    const namedRoadSegments = [];
    if (osm && Array.isArray(osm.roads)) {
      const unnamedKinds = new Set(['footway', 'steps', 'path', 'track', 'proposed', 'raceway']);
      for (const road of osm.roads) {
        if (!road || !road.n || unnamedKinds.has(String(road.k || '').toLowerCase())) continue;
        if (!Array.isArray(road.p) || road.p.length < 2) continue;
        const roadName = String(road.n).trim();
        if (!roadName) continue;
        for (let i = 0; i + 1 < road.p.length; i++) {
          const p0 = road.p[i], p1 = road.p[i + 1];
          namedRoadSegments.push({
            x1: p0[0], y1: p0[1], x2: p1[0], y2: p1[1],
            minx: Math.min(p0[0], p1[0]), maxx: Math.max(p0[0], p1[0]),
            miny: Math.min(p0[1], p1[1]), maxy: Math.max(p0[1], p1[1]),
            n: roadName
          });
        }
      }
    }
    const STREET_MAX_DIST = 75.0;
    function nearestStreetName(x, y, preferred) {
      let bestName = '';
      let bestScore = Infinity;
      const maxD2 = STREET_MAX_DIST * STREET_MAX_DIST;
      for (let i = 0; i < namedRoadSegments.length; i++) {
        const seg = namedRoadSegments[i];
        if (x < seg.minx - STREET_MAX_DIST || x > seg.maxx + STREET_MAX_DIST ||
            y < seg.miny - STREET_MAX_DIST || y > seg.maxy + STREET_MAX_DIST) continue;
        const dx = seg.x2 - seg.x1, dy = seg.y2 - seg.y1;
        const len2 = dx * dx + dy * dy;
        let t = len2 > 0 ? ((x - seg.x1) * dx + (y - seg.y1) * dy) / len2 : 0;
        t = Math.max(0, Math.min(1, t));
        const px = seg.x1 + dx * t, py = seg.y1 + dy * t;
        const d2 = (x - px) * (x - px) + (y - py) * (y - py);
        if (d2 > maxD2) continue;
        const score = seg.n === preferred ? d2 * 0.8 : d2;
        if (score < bestScore) {
          bestScore = score;
          bestName = seg.n;
        }
      }
      return bestName || 'Unbenannt';
    }
    if (namedRoadSegments.length) {
      let previousStreet = '';
      for (let i = 0; i < dense.length; i++) {
        const name = nearestStreetName(dense[i].x, dense[i].y, previousStreet);
        dense[i].street = name;
        if (name !== 'Unbenannt') previousStreet = name;
      }
    } else {
      for (let i = 0; i < dense.length; i++) dense[i].street = 'Unbenannt';
    }
    let area = 0;
    for (let i = 0; i < world.length; i++) {
      const a = world[i], b = world[(i + 1) % world.length];
      area += a.x * b.y - b.x * a.y;
    }
    const lakeSide = area > 0 ? -1 : 1;
    const hasLake = GAME_CONFIG.scene === 'lake';
    const minEle = Math.min.apply(null, dense.map(p => p.ele));
    const terrain = raw.terrain || null;
    const landmarkElevations = raw.landmark_elevations || {};
    const osmBuildings = [];
    function terrainHeight(x, y) {
      if (terrain && terrain.elevations && terrain.cols > 1 && terrain.rows > 1) {
        const fx = (x - terrain.minX) / Math.max(terrain.maxX - terrain.minX, 1) * (terrain.cols - 1);
        const fy = (y - terrain.minY) / Math.max(terrain.maxY - terrain.minY, 1) * (terrain.rows - 1);
        if (fx >= 0 && fx <= terrain.cols - 1 && fy >= 0 && fy <= terrain.rows - 1) {
          const c0 = Math.floor(fx), r0 = Math.floor(fy);
          const c1 = Math.min(terrain.cols - 1, c0 + 1);
          const r1 = Math.min(terrain.rows - 1, r0 + 1);
          const tx = fx - c0, ty = fy - r0;
          const h00 = terrain.elevations[r0][c0];
          const h10 = terrain.elevations[r0][c1];
          const h01 = terrain.elevations[r1][c0];
          const h11 = terrain.elevations[r1][c1];
          return (h00 * (1 - tx) + h10 * tx) * (1 - ty) +
            (h01 * (1 - tx) + h11 * tx) * ty;
        }
      }
      return minEle;
    }
    function landmarkElevation(label, x, y) {
      if (Number.isFinite(landmarkElevations[label])) return landmarkElevations[label];
      return terrainHeight(x, y);
    }
    const trees = [];
    if (osm && Array.isArray(osm.trees) && osm.trees.length) {
      for (let i = 0; i < osm.trees.length; i++) {
        const tx = osm.trees[i][0], ty = osm.trees[i][1];
        const r1 = Math.abs(Math.sin(tx * 0.137 + ty * 0.291) * 43758.5453) % 1;
        const r2 = Math.abs(Math.sin(i * 78.233 + tx * 0.11) * 12543.123) % 1;
        trees.push({
          x: tx, y: ty, ele: terrainHeight(tx, ty),
          height: 5.4 + r2 * 4.7,
          shade: r1 > 0.5 ? 0 : 1
        });
      }
    } else if (hasLake) {
      for (let i = 8; i < dense.length - 4; i += 7) {
        const p = dense[i];
        const r1 = Math.abs(Math.sin(i * 12.9898) * 43758.5453) % 1;
        const r2 = Math.abs(Math.sin(i * 78.233) * 12543.123) % 1;
        const treeSide = -lakeSide;
        const offset = treeSide * (7.5 + r1 * 18.0);
        const nx = Math.sin(p.heading), ny = -Math.cos(p.heading);
        const tx = p.x + nx * offset, ty = p.y + ny * offset;
        trees.push({
          x: tx, y: ty, ele: terrainHeight(tx, ty),
          height: 4.6 + r2 * 4.2,
          shade: r1 > 0.5 ? 0 : 1
        });
      }
    }
    function seeded(i, k) {
      const v = Math.sin(i * 12.9898 + k * 78.233) * 43758.5453;
      return v - Math.floor(v);
    }
    function toWorld(lat, lon) {
      return {
        x: (lon - lon0) * Math.PI / 180 * R * Math.cos(lat0),
        y: (lat - pts[0][0]) * Math.PI / 180 * R
      };
    }
    const cityBuildings = [];
    const landmarks = [];
    const ambient = [];
    const trafficLights = [];
    const sideStreets = [];
    if (hasLake) {
      const specs = [
        ['Pier 1', 51.28625, 12.34525, 26, 14, 8.5, 'pier', '#8b5e3c', '#5d3e28'],
        ['Aussichtsturm', 51.2866, 12.3374, 7, 7, 32, 'tower', '#7a5a3a', '#4a3a2a'],
        ['Belantis-Pyramide', 51.2440, 12.4250, 110, 110, 46, 'pyramid', '#c7a76b', '#a88b55'],
        ['Kraftwerk Lippendorf', 51.1760, 12.3650, 240, 160, 210, 'powerplant', '#8a9299', '#6d747a']
      ];
      for (const item of specs) {
        const w = toWorld(item[1], item[2]);
        landmarks.push({
          label: item[0], x: w.x, y: w.y,
          ele: landmarkElevation(item[0], w.x, w.y),
          w: item[3], d: item[4], h: item[5], type: item[6],
          color: item[7], roof: item[8]
        });
      }
    } else {
      const facadeColors = ['#c9b8a1', '#b79f86', '#d8d2c8', '#a86f5a',
        '#8f9aa3', '#e3ddd2', '#9d8b7a', '#c2a27e'];
      const roofColors = ['#7b4b3a', '#5a5f66', '#6b4f3f', '#444b52'];
      const hasOsmBuildings = !!(osm && Array.isArray(osm.buildings) && osm.buildings.length);
      if (!hasOsmBuildings) {
        for (let i = 6; i < dense.length - 4; i += 4) {
          const p = dense[i];
          if (p.s < 25 || p.s > total - 12) continue;
          const nx = Math.sin(p.heading), ny = -Math.cos(p.heading);
          for (const side of [-1, 1]) {
            const seedBase = i * 2 + (side > 0 ? 1 : 0);
            const r1 = seeded(seedBase, 1), r2 = seeded(seedBase, 2);
            const r3 = seeded(seedBase, 3), r4 = seeded(seedBase, 4);
            const r5 = seeded(seedBase, 5);
            if (r1 < 0.16) continue;
            const offset = side * (ROAD_HALF + 13.5 + r2 * 15.0);
            const bx = p.x + nx * offset, by = p.y + ny * offset;
            cityBuildings.push({
              x: bx, y: by, ele: terrainHeight(bx, by),
              w: 8.5 + r3 * 10.0, d: 9.0 + r4 * 8.0,
              h: 6.5 + Math.pow(r5, 1.5) * 18.0,
              color: facadeColors[Math.floor(r3 * 97) % facadeColors.length],
              roof: roofColors[Math.floor(r4 * 89) % roofColors.length],
              seed: seedBase
            });
          }
        }
      }
      const lastIdx = Math.max(0, dense.length - 12);
      const lp = dense[lastIdx];
      const lx = Math.sin(lp.heading), ly = -Math.cos(lp.heading);
      const sx = lp.x + lx * (ROAD_HALF + 24), sy = lp.y + ly * (ROAD_HALF + 24);
      landmarks.push({
        label: 'Werner-Vogel-Schulzentrum', x: sx, y: sy,
        ele: landmarkElevation('Werner-Vogel-Schulzentrum', sx, sy),
        w: 36, d: 18, h: 12, type: 'box', color: '#d8c7ad', roof: '#8b5e3c'
      });
      const carColors = ['#c0392b', '#2d6cdf', '#e5e7eb', '#8e9aa6',
        '#22262c', '#d4a017', '#b91c1c', '#2563eb'];
      for (let i = 0; i < 8; i++) {
        ambient.push({
          kind: 'car', s0: 60 + i * (total - 120) / 8,
          lateral: (i % 2 === 0 ? 1 : -1) * (1.45 + 0.35 * (i % 3)),
          speed: 7.5 + (i % 4) * 1.6, dir: i % 3 === 0 ? -1 : 1,
          length: 4.2, height: 1.45, color: carColors[i % carColors.length],
          seed: i
        });
      }
      ambient.push({
        kind: 'tram', s0: total * 0.18, speed: 4.6, dir: 1,
        lateral: 1.8, length: 26, height: 3.2, color: '#f2c14e', seed: 21
      });
      ambient.push({
        kind: 'tram', s0: total * 0.68, speed: 4.6, dir: -1,
        lateral: -1.8, length: 26, height: 3.2, color: '#e8b931', seed: 22
      });
      ambient.push({
        kind: 'bus', s0: total * 0.42, speed: 5.4, dir: 1,
        lateral: 1.9, length: 12, height: 3.0, color: '#1f5fa8', seed: 31
      });
      ambient.push({
        kind: 'bus', s0: total * 0.88, speed: 5.2, dir: -1,
        lateral: -1.9, length: 12, height: 3.0, color: '#d94f3d', seed: 32
      });
      const shirtColors = ['#d64545', '#2d6cdf', '#2f8f5b', '#e0a329',
        '#7a4fc7', '#e6e6e6', '#1f2937'];
      for (let i = 0; i < 14; i++) {
        ambient.push({
          kind: 'pedestrian', s0: (i * 0.071 + 0.03) * total,
          lateral: (i % 2 === 0 ? 1 : -1) * (ROAD_HALF + 1.25 + 0.75 * seeded(i, 9)),
          speed: 1.0 + 0.7 * seeded(i, 8),
          dir: i % 3 === 0 ? -1 : 1,
          length: 0.45, height: 1.72,
          color: shirtColors[i % shirtColors.length],
          pants: i % 2 === 0 ? '#2b3340' : '#4b3b2f',
          seed: i
        });
      }
      for (let i = 20; i < dense.length - 10; i += 85) {
        const p = dense[i];
        const side = (Math.floor(i / 85) % 2 === 0) ? 1 : -1;
        const nx = Math.sin(p.heading), ny = -Math.cos(p.heading);
        const offset = side * (ROAD_HALF + 0.55);
        const tlx = p.x + nx * offset, tly = p.y + ny * offset;
        trafficLights.push({
          x: tlx, y: tly, ele: terrainHeight(tlx, tly),
          height: 4.8, side, phase: (i * 0.37) % 6.6, s: p.s
        });
      }
      if (!(osm && Array.isArray(osm.roads) && osm.roads.length)) {
        for (let i = 30; i < dense.length - 18; i += 46) {
          const p = dense[i];
          const side = (Math.floor(i / 46) % 2 === 0) ? 1 : -1;
          const nx = Math.sin(p.heading), ny = -Math.cos(p.heading);
          sideStreets.push({
            x: p.x + nx * side * (ROAD_HALF + 0.2),
            y: p.y + ny * side * (ROAD_HALF + 0.2),
            heading: p.heading, side,
            width: 5.4, length: 30 + (i % 3) * 8,
            ele: terrainHeight(p.x + nx * side * (ROAD_HALF + 6),
              p.y + ny * side * (ROAD_HALF + 6))
          });
        }
      }
      if (osm && Array.isArray(osm.signals) && osm.signals.length) {
        for (let i = 0; i < osm.signals.length; i++) {
          const sg = osm.signals[i];
          trafficLights.push({
            x: sg[0], y: sg[1], ele: terrainHeight(sg[0], sg[1]),
            height: 4.8, side: 1, phase: (i * 0.91) % 6.6
          });
        }
      }
    }
    if (osm && Array.isArray(osm.buildings)) {
      for (const ob of osm.buildings) {
        if (!Array.isArray(ob.p) || ob.p.length < 3) continue;
        osmBuildings.push({
          p: ob.p, x: ob.x, y: ob.y, box: ob.box,
          h: ob.h, rh: ob.rh || 0, rs: ob.rs || 0,
          c: ob.c || '#d8c7ad', r: ob.r || '#7b4b3a',
          n: ob.n || '', ele: terrainHeight(ob.x, ob.y) - 0.15
        });
      }
    }
    // Messe-M is visible on the northern horizon from both routes.
    const messe = toWorld(51.3966, 12.3965);
    landmarks.push({
      label: 'Messe-M', x: messe.x, y: messe.y,
      ele: landmarkElevation('Messe-M', messe.x, messe.y),
      w: 34, d: 18, h: 38, type: 'messe', color: '#d0d5db', roof: '#8a9299'
    });
    const voelki = toWorld(51.3127, 12.4133);
    landmarks.push({
      label: 'Völkerschlachtdenkmal', x: voelki.x, y: voelki.y,
      ele: landmarkElevation('Völkerschlachtdenkmal', voelki.x, voelki.y),
      w: 52, d: 52, h: 91, type: 'monument', color: '#8f8a80', roof: '#6f6a61'
    });
    // Bridges along the route sit on real terrain elevations.
    const bridges = [];
    const bridgeSpecs = hasLake
      ? [[0.14, 26, 'Buszubringerbrücke'], [0.47, 32, 'Pleiße-Brücke'], [0.79, 24, 'Seeuferbrücke']]
      : [[0.22, 28, 'Pleiße-Brücke'], [0.55, 32, 'Elsterbrücke'], [0.83, 24, 'Straßenbahnbrücke']];
    for (const spec of bridgeSpecs) {
      const targetS = total * spec[0];
      let idx = clamp(Math.floor(targetS / STEP), 0, dense.length - 1);
      const bp = dense[idx];
      if (!bp) continue;
      bridges.push({
        label: spec[2], s: bp.s, x: bp.x, y: bp.y,
        ele: terrainHeight(bp.x, bp.y), heading: bp.heading,
        length: spec[1], width: ROAD_HALF * 2 + 2.4, style: hasLake ? 'stone' : 'rail'
      });
    }
    return {
      name: raw.name || GAME_CONFIG.routeName,
      lengthM: total,
      dense, trees, lakeSide, hasLake, minEle,
      ground: raw.ground || null,
      terrain, terrainHeight,
      cityBuildings, osm, osmBuildings,
      landmarks, ambient, trafficLights, bridges, sideStreets,
      startLat: pts[0][0], startLon: pts[0][1]
    };
  }

  function routeAt(s) {
    if (!route) return null;
    const t = clamp(s, 0, route.lengthM);
    const idx = clamp(Math.floor(t / STEP), 0, route.dense.length - 2);
    const a = route.dense[idx], b = route.dense[idx + 1];
    const span = (b.s - a.s) || 1;
    const f = clamp((t - a.s) / span, 0, 1);
    return {
      x: a.x + (b.x - a.x) * f,
      y: a.y + (b.y - a.y) * f,
      ele: a.ele + (b.ele - a.ele) * f,
      heading: a.heading,
      slope: a.slope,
      curvature: a.curvature || 0,
      street: a.street || b.street || 'Unbenannt',
      s: t
    };
  }

  function initSatellite() {
    satelliteReady = false;
    groundMeta = null;
    if (!glCanvas || !route || !route.ground) {
      if (glCanvas) glCanvas.style.display = 'none';
      return;
    }
    try {
      if (!gl) {
        gl = glCanvas.getContext('webgl', {antialias: false, premultipliedAlpha: false}) ||
          glCanvas.getContext('experimental-webgl');
      }
      if (!gl) return;
      const vertexSource = [
        'attribute vec2 aPos;',
        'varying vec2 vUv;',
        'void main() {',
        '  vUv = vec2(aPos.x * 0.5 + 0.5, 0.5 - aPos.y * 0.5);',
        '  gl_Position = vec4(aPos, 0.0, 1.0);',
        '}'
      ].join('\\n');
      const fragmentSource = [
        '#ifdef GL_FRAGMENT_PRECISION_HIGH',
        'precision highp float;',
        '#else',
        'precision mediump float;',
        '#endif',
        'varying vec2 vUv;',
        'uniform sampler2D uTex;',
        'uniform sampler2D uHeightTex;',
        'uniform vec2 uCam;',
        'uniform vec2 uDir;',
        'uniform vec2 uRight;',
        'uniform vec4 uBounds;',
        'uniform vec4 uTerrainBounds;',
        'uniform vec2 uTerrainRange;',
        'uniform float uAspect;',
        'uniform float uHorizon;',
        'uniform float uEyeY;',
        'uniform float uHasTerrain;',
        'float terrainElevation(vec2 wp) {',
        '  vec2 uv = vec2((wp.x - uTerrainBounds.x) / max(uTerrainBounds.y - uTerrainBounds.x, 1.0),',
        '                 (wp.y - uTerrainBounds.z) / max(uTerrainBounds.w - uTerrainBounds.z, 1.0));',
        '  if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) return uTerrainRange.x;',
        '  return uTerrainRange.x + texture2D(uHeightTex, uv).r * (uTerrainRange.y - uTerrainRange.x);',
        '}',
        'void main() {',
        '  vec3 skyTop = vec3(0.372, 0.584, 0.788);',
        '  vec3 skyHorizon = vec3(0.804, 0.890, 0.949);',
        '  float mixY = clamp(vUv.y / max(uHorizon, 0.001), 0.0, 1.0);',
        '  vec3 color = mix(skyTop, skyHorizon, mixY);',
        '  vec2 sunPos = vec2(0.78, 0.19);',
        '  float sunDist = length((vUv - sunPos) * vec2(uAspect, 1.0));',
        '  float sunGlow = clamp(1.0 - sunDist / 0.28, 0.0, 1.0);',
        '  color += vec3(1.0, 0.88, 0.58) * sunGlow * sunGlow * 0.55;',
        '  if (vUv.y > uHorizon) {',
        '    float rx = (vUv.x - 0.5) / 0.86;',
        '    float ry = (uHorizon - vUv.y) * uAspect / 0.86;',
        '    if (ry < -0.0001) {',
        '      vec2 rayDir = uDir + uRight * rx;',
        '      float t = 1.65 / (-ry);',
        '      bool hit = uHasTerrain < 0.5;',
        '      if (uHasTerrain > 0.5) {',
        '        t = 2.0;',
        '        for (int i = 0; i < 64; i++) {',
        '          vec2 wp = uCam + t * rayDir;',
        '          float rayY = uEyeY + t * ry;',
        '          float groundY = terrainElevation(wp);',
        '          if (rayY <= groundY) { hit = true; break; }',
        '          t += max(0.8, t * 0.085);',
        '          if (t > 2800.0) break;',
        '        }',
        '      }',
        '      vec2 wp = uCam + t * rayDir;',
        '      vec2 uv = vec2((wp.x - uBounds.x) / max(uBounds.y - uBounds.x, 1.0),',
        '                     (wp.y - uBounds.z) / max(uBounds.w - uBounds.z, 1.0));',
        '      if (hit && uv.x >= 0.0 && uv.x <= 1.0 && uv.y >= 0.0 && uv.y <= 1.0) {',
        '        vec3 ground = texture2D(uTex, uv).rgb;',
        '        float haze = clamp((t - 30.0) / 520.0, 0.0, 1.0) * 0.32;',
        '        ground = mix(ground, vec3(0.78, 0.86, 0.92), haze);',
        '        color = ground;',
        '      } else {',
        '        color = mix(vec3(0.39, 0.55, 0.31), vec3(0.78, 0.86, 0.92), clamp((t - 40.0) / 600.0, 0.0, 1.0) * 0.35);',
        '      }',
        '    }',
        '  }',
        '  gl_FragColor = vec4(color, 1.0);',
        '}'
      ].join('\\n');
      function compile(type, source) {
        const shader = gl.createShader(type);
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
          throw new Error(gl.getShaderInfoLog(shader) || 'shader');
        }
        return shader;
      }
      const program = gl.createProgram();
      gl.attachShader(program, compile(gl.VERTEX_SHADER, vertexSource));
      gl.attachShader(program, compile(gl.FRAGMENT_SHADER, fragmentSource));
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(program) || 'link');
      }
      groundProgram = program;
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([
        -1, -1, 1, -1, -1, 1, 1, 1
      ]), gl.STATIC_DRAW);
      const attrib = gl.getAttribLocation(program, 'aPos');
      gl.enableVertexAttribArray(attrib);
      gl.vertexAttribPointer(attrib, 2, gl.FLOAT, false, 0, 0);
      groundUniforms = {
        tex: gl.getUniformLocation(program, 'uTex'),
        heightTex: gl.getUniformLocation(program, 'uHeightTex'),
        cam: gl.getUniformLocation(program, 'uCam'),
        dir: gl.getUniformLocation(program, 'uDir'),
        right: gl.getUniformLocation(program, 'uRight'),
        bounds: gl.getUniformLocation(program, 'uBounds'),
        terrainBounds: gl.getUniformLocation(program, 'uTerrainBounds'),
        terrainRange: gl.getUniformLocation(program, 'uTerrainRange'),
        aspect: gl.getUniformLocation(program, 'uAspect'),
        horizon: gl.getUniformLocation(program, 'uHorizon'),
        eyeY: gl.getUniformLocation(program, 'uEyeY'),
        hasTerrain: gl.getUniformLocation(program, 'uHasTerrain')
      };
      groundHeightTexture = null;
      groundTerrainMeta = null;
      groundTerrainRange = null;
      if (route.terrain && route.terrain.elevations &&
          route.terrain.cols > 1 && route.terrain.rows > 1) {
        try {
          const tr = route.terrain;
          let minH = Infinity, maxH = -Infinity;
          for (const row of tr.elevations) {
            for (const h of row) {
              if (h < minH) minH = h;
              if (h > maxH) maxH = h;
            }
          }
          if (!(maxH > minH)) maxH = minH + 1;
          const heightData = new Uint8Array(tr.cols * tr.rows * 4);
          for (let r = 0; r < tr.rows; r++) {
            for (let c = 0; c < tr.cols; c++) {
              const idx = (r * tr.cols + c) * 4;
              const v = Math.round(clamp((tr.elevations[r][c] - minH) / (maxH - minH), 0, 1) * 255);
              heightData[idx] = v;
              heightData[idx + 1] = v;
              heightData[idx + 2] = v;
              heightData[idx + 3] = 255;
            }
          }
          const hTex = gl.createTexture();
          gl.bindTexture(gl.TEXTURE_2D, hTex);
          gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, tr.cols, tr.rows, 0,
            gl.RGBA, gl.UNSIGNED_BYTE, heightData);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          groundHeightTexture = hTex;
          groundTerrainMeta = tr;
          groundTerrainRange = [minH, maxH];
        } catch (error) {
          groundHeightTexture = null;
          groundTerrainMeta = null;
          groundTerrainRange = null;
        }
      }
      const image = new Image();
      image.onload = () => {
        try {
          groundTexture = gl.createTexture();
          gl.bindTexture(gl.TEXTURE_2D, groundTexture);
          gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          gl.generateMipmap(gl.TEXTURE_2D);
          groundMeta = route.ground;
          satelliteReady = true;
          if (glCanvas) glCanvas.style.display = 'block';
        } catch (error) {
          satelliteReady = false;
          if (glCanvas) glCanvas.style.display = 'none';
        }
      };
      image.onerror = () => {
        satelliteReady = false;
        if (glCanvas) glCanvas.style.display = 'none';
      };
      image.src = route.ground.url;
    } catch (error) {
      satelliteReady = false;
      if (glCanvas) glCanvas.style.display = 'none';
    }
  }

  function renderGroundViewport(offsetX, width, height, target) {
    if (!satelliteReady || !gl || !groundProgram || !groundTexture || !groundMeta || !route || !target) return;
    const player = routeAt(target.s);
    const roadRightX = Math.sin(player.heading);
    const roadRightY = -Math.cos(player.heading);
    const camX = player.x + roadRightX * target.lateral;
    const camY = player.y + roadRightY * target.lateral;
    const heading = player.heading + (target.yawOffset || 0);
    const fwdX = Math.cos(heading), fwdY = Math.sin(heading);
    const rightX = Math.sin(heading), rightY = -Math.cos(heading);
    const waterY = route.minEle - 0.9;
    const eyeY = target.inWater
      ? waterY + 0.45
      : (target.climbing > 0 ? waterY + 0.25 : player.ele + 1.65);
    const dpr = camera.dpr;
    gl.viewport(Math.round(offsetX * dpr), 0, Math.round(width * dpr), Math.round(height * dpr));
    gl.useProgram(groundProgram);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, groundTexture);
    gl.uniform1i(groundUniforms.tex, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, groundHeightTexture || groundTexture);
    gl.uniform1i(groundUniforms.heightTex, 1);
    gl.uniform2f(groundUniforms.cam, camX, camY);
    gl.uniform2f(groundUniforms.dir, fwdX, fwdY);
    gl.uniform2f(groundUniforms.right, rightX, rightY);
    gl.uniform4f(groundUniforms.bounds,
      groundMeta.bounds.minX, groundMeta.bounds.maxX,
      groundMeta.bounds.minY, groundMeta.bounds.maxY);
    const hasTerrain = !!(groundHeightTexture && groundTerrainMeta && groundTerrainRange);
    gl.uniform1f(groundUniforms.hasTerrain, hasTerrain ? 1.0 : 0.0);
    gl.uniform1f(groundUniforms.eyeY, eyeY);
    if (hasTerrain) {
      gl.uniform4f(groundUniforms.terrainBounds,
        groundTerrainMeta.minX, groundTerrainMeta.maxX,
        groundTerrainMeta.minY, groundTerrainMeta.maxY);
      gl.uniform2f(groundUniforms.terrainRange,
        groundTerrainRange[0], groundTerrainRange[1]);
    } else {
      gl.uniform4f(groundUniforms.terrainBounds, 0, 1, 0, 1);
      gl.uniform2f(groundUniforms.terrainRange, 0, 1);
    }
    gl.uniform1f(groundUniforms.aspect, height / Math.max(width, 1));
    gl.uniform1f(groundUniforms.horizon, 0.42);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  function makeSim(bKey) {
    const start = routeAt(0);
    return {
      bikeKey: bKey,
      s: 0,
      lateral: 0,
      speed: 0,
      powerTarget: 0,
      actualPower: 0,
      wPrime: W_MAX,
      elapsed: 0,
      avgPowerSum: 0,
      maxSpeed: 0,
      bonked: false,
      finished: false,
      finishTime: null,
      steerAngle: 0,
      yawOffset: 0,
      lateralVel: 0,
      lean: 0,
      skid: 0,
      inWater: false,
      climbing: 0,
      swimStroke: 0,
      splash: 0,
      crashed: 0,
      crashFlash: 0,
      lastSlope: start ? start.slope : 0
    };
  }
  function syncModeUi() {
    twoPlayer = !!(modeSelect && modeSelect.value === 'two');
    if (bike2Label) bike2Label.classList.toggle('hidden', !twoPlayer);
    if (hudP2) hudP2.classList.toggle('hidden', !twoPlayer);
  }
  function resetSim() {
    syncModeUi();
    bikeKey = bikeSelect && BIKES[bikeSelect.value] ? bikeSelect.value : 'rose';
    bike = BIKES[bikeKey];
    bike2Key = bike2Select && BIKES[bike2Select.value] ? bike2Select.value : 'rose';
    bike2 = BIKES[bike2Key];
    raceClock = 0;
    sim = makeSim(bikeKey);
    sim2 = makeSim(bike2Key);
  }

  function showOverlay(title, text, buttonText) {
    if (!overlay) return;
    overlay.classList.remove('hidden');
    if (overlayTitle) overlayTitle.textContent = title;
    if (overlayText) overlayText.textContent = text;
    if (overlayStart) overlayStart.textContent = buttonText || '▶ Rennen starten';
  }
  function hideOverlay() {
    if (overlay) overlay.classList.add('hidden');
  }

  function startRace() {
    if (!route) return;
    if (!sim || sim.finished || state !== 'running') resetSim();
    state = 'running';
    hideOverlay();
    if (statusEl) {
      statusEl.textContent = (twoPlayer
        ? 'Zweispieler-Splitscreen · links ' + bike.name + ' (Pfeiltasten, ↓ bremst), rechts ' +
          bike2.name + ' (Nummernblock 8/4/6, 5 bremst) · ' + fmt2(route.lengthM / 1000) + ' km'
        : bike.name + ' · ' + GAME_CONFIG.routePhrase + ' · ' +
          fmt2(route.lengthM / 1000) + ' km · CP 200 W, W′ 18 kJ') +
        (aiOpponents.length ? ' · ' + aiOpponents.length + ' KI-Gegner' : '');
    }
    lastFrame = 0;
  }

  function resultLine(label, target, bikeObj) {
    const avgSpeed = target.elapsed > 0 ? (route.lengthM / target.elapsed) * 3.6 : 0;
    const avgPower = target.elapsed > 0 ? target.avgPowerSum / target.elapsed : 0;
    return label + ' (' + bikeObj.name + '): ' + formatTime(target.finishTime || target.elapsed) +
      ' · Ø ' + fmt1(avgSpeed) + ' km/h · Ø ' + Math.round(avgPower) + ' W · W′ ' +
      fmt1(target.wPrime / 1000) + ' kJ';
  }
  function finishRace(target) {
    if (!target || target.finished) return;
    target.finished = true;
    target.finishTime = target.elapsed;
    if (twoPlayer) {
      if (!(sim && sim.finished && sim2 && sim2.finished)) return;
      state = 'finished';
      const winner = sim.finishTime <= sim2.finishTime ? 'Spieler 1' : 'Spieler 2';
      showOverlay(
        'Ziel! ' + winner + ' gewinnt',
        resultLine('Spieler 1', sim, bike) + '. ' + resultLine('Spieler 2', sim2, bike2) + '.',
        '↺ Noch einmal'
      );
      return;
    }
    state = 'finished';
    const avgSpeed = target.elapsed > 0 ? (route.lengthM / target.elapsed) * 3.6 : 0;
    const avgPower = target.elapsed > 0 ? target.avgPowerSum / target.elapsed : 0;
    const aiBefore = aiOpponents.filter(ai => ai.duration < target.finishTime).length;
    const rankText = aiOpponents.length
      ? ' · Platz ' + (aiBefore + 1) + ' von ' + (aiOpponents.length + 1) + ' (mit KI)'
      : '';
    showOverlay(
      GAME_CONFIG.finishTitle,
      'Zeit ' + formatTime(target.elapsed) + rankText + ' · Ø ' + fmt1(avgSpeed) + ' km/h · Ø ' +
      Math.round(avgPower) + ' W · Restausdauer ' + fmt1(target.wPrime / 1000) +
      ' kJ. Mit ↑/↓ kannst du das Tempo neu einteilen – oder noch einmal starten.',
      '↺ Noch einmal'
    );
  }

  function keyDown(event) {
    const key = event.key;
    const code = event.code;
    if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight',' '].includes(key) ||
        (code && code.indexOf('Numpad') === 0)) {
      if (state === 'running') event.preventDefault();
    }
    keys[key] = true;
    keys[code] = true;
    if ((key === 'r' || key === 'R')) {
      if (route) { state = 'idle'; resetSim(); startRace(); }
    } else if ((key === 'Enter' || code === 'Numpad8' || code === 'NumpadEnter') && state !== 'running') {
      startRace();
    } else if (key === 'ArrowUp' && state !== 'running' && route) {
      startRace();
    }
  }
  function keyUp(event) {
    keys[event.key] = false;
    keys[event.code] = false;
  }
  function down(code, key) { return !!(keys[code] || keys[key]); }

  function updatePlayer(target, bikeObj, ctrl, dt) {
    if (!target || target.finished || !route) return;
    const routePos = routeAt(target.s);
    const up = !!ctrl.up;
    const downKey = !!ctrl.down;
    const brake = !!ctrl.brake;
    const left = !!ctrl.left;
    const right = !!ctrl.right;
    if (target.splash > 0) {
      target.splash = Math.max(0, target.splash - dt * 2.2);
    }
    if (target.crashFlash > 0) {
      target.crashFlash = Math.max(0, target.crashFlash - dt * 2);
    }
    if (target.crashed > 0) {
      target.crashed = Math.max(0, target.crashed - dt);
      target.actualPower = 0;
      target.powerTarget = 0;
      target.speed = 0;
      target.lean *= Math.exp(-5 * dt);
      target.wPrime = Math.min(W_MAX, target.wPrime + CP * 0.45 * dt);
      if (target.bonked && target.wPrime >= W_MAX * 0.12) target.bonked = false;
      target.elapsed += dt;
      if (target.crashed <= 0) {
        target.inWater = false;
        target.climbing = 0;
        target.lateral = 0;
        target.speed = 1.0;
        target.steerAngle = 0;
        target.yawOffset = 0;
        target.lateralVel = 0;
        target.skid = 0;
      }
      return;
    }

    if (target.climbing > 0) {
      target.climbing = Math.max(0, target.climbing - dt);
      target.actualPower = 0;
      target.powerTarget = Math.max(0, target.powerTarget - 300 * dt);
      target.speed = 0;
      target.lean *= Math.exp(-4 * dt);
      target.wPrime = Math.min(W_MAX, target.wPrime + CP * 0.45 * dt);
      if (target.bonked && target.wPrime >= W_MAX * 0.12) target.bonked = false;
      target.elapsed += dt;
      if (target.climbing <= 0) {
        target.inWater = false;
        target.lateral = clamp(route.lakeSide * (ROAD_HALF - 0.7), -10.0, 10.0);
        target.speed = 1.2;
        target.steerAngle = 0;
        target.yawOffset = 0;
        target.lateralVel = 0;
      }
      return;
    }

    if (target.inWater) {
      target.actualPower = 0;
      target.powerTarget = Math.max(0, target.powerTarget - 300 * dt);
      target.wPrime = Math.min(W_MAX, target.wPrime + CP * 0.45 * dt);
      if (target.bonked && target.wPrime >= W_MAX * 0.12) target.bonked = false;
      const swimSteer = (right ? 1 : 0) - (left ? 1 : 0);
      const swimForward = up ? 1 : (downKey ? -1 : 0);
      const swimTarget = up ? 1.55 : (downKey ? 0.25 : 0.75);
      target.speed += (swimTarget - target.speed) * Math.min(1, dt * 3);
      target.lateral = clamp(target.lateral + swimSteer * SWIM_SIDE_SPEED * dt, -10.0, 10.0);
      target.swimStroke += dt * (2.0 + target.speed * 2.0);
      target.lean *= Math.exp(-3 * dt);
      target.skid = 0;
      target.yawOffset = clamp(target.yawOffset + swimSteer * 0.35 * dt, -0.5, 0.5);
      if (target.lateral * route.lakeSide <= ROAD_HALF + 0.6) {
        target.climbing = SWIM_CLIMB_TIME;
        target.speed = 0;
        target.lateral = route.lakeSide * (ROAD_HALF + 0.55);
        return;
      }
      target.s = clamp(
        target.s + target.speed * dt * (swimForward < 0 ? -0.25 : 1),
        0, route.lengthM
      );
      target.elapsed += dt;
      if (target.s >= route.lengthM) {
        target.s = route.lengthM;
        finishRace(target);
      }
      return;
    }

    if (brake) {
      target.actualPower = 0;
      target.powerTarget = Math.max(0.0, target.powerTarget - 500.0 * dt);
      target.wPrime = Math.min(W_MAX, target.wPrime + CP * 0.45 * dt);
      if (target.bonked && target.wPrime >= W_MAX * 0.12) target.bonked = false;
      target.speed = Math.max(0, target.speed - 7.2 * dt);
      target.lean *= Math.exp(-5 * dt);
      target.skid = target.speed > 0.8 ? Math.max(target.skid, 0.14) : 0;
      target.steerAngle *= Math.exp(-4 * dt);
      target.yawOffset *= Math.exp(-4 * dt);
      target.lateralVel = 0;
      target.s += target.speed * dt;
      target.elapsed += dt;
      target.lastSlope = routePos.slope || 0;
      if (target.s >= route.lengthM) {
        target.s = route.lengthM;
        finishRace(target);
      }
      return;
    }

    if (up && !downKey) {
      target.powerTarget = Math.min(480.0, target.powerTarget + 360.0 * dt);
    } else if (downKey) {
      target.powerTarget = Math.max(0.0, target.powerTarget - 650.0 * dt);
    } else {
      target.powerTarget = Math.max(0.0, target.powerTarget - 55.0 * dt);
    }

    let actual = target.powerTarget;
    if (target.bonked) {
      actual = Math.min(actual, CP * 0.7);
    }
    if (downKey && target.speed < 0.4) actual = 0;
    target.actualPower = actual;

    if (actual > CP) {
      target.wPrime -= (actual - CP) * dt;
      if (target.wPrime <= 0) {
        target.wPrime = 0;
        target.bonked = true;
      }
    } else {
      target.wPrime = Math.min(W_MAX, target.wPrime + (CP - actual) * 0.75 * dt);
      if (target.bonked && target.wPrime >= W_MAX * 0.12) target.bonked = false;
    }

    const offRoad = Math.abs(target.lateral) > ROAD_HALF;
    const crr = offRoad ? 0.035 : bikeObj.crr;
    const slope = routePos.slope;
    const theta = Math.atan(slope);
    let v = target.speed;
    if (downKey) {
      v = Math.max(0, v - 4.6 * dt);
    } else {
      const driveForce = actual > 0
        ? Math.min(650.0, actual * bikeObj.eff / Math.max(v, 0.9))
        : 0.0;
      const resist = bikeObj.mass * GRAVITY *
          (crr * Math.cos(theta) + Math.sin(theta)) +
        0.5 * RHO * bikeObj.cda * v * v;
      v += ((driveForce - resist) / bikeObj.mass) * dt;
    }
    v = clamp(v, 0, 18.7);
    target.speed = v;

    // Bicycle steering: handlebar angle is rate-limited, yaw rate follows the
    // single-track model v / wheelbase * tan(steer). Lateral acceleration
    // v * yawRate is capped by tyre grip (mu*g); exceeding it makes the bike
    // slide wide (understeer), scrub speed and lose grip on grass.
    const steer = (right ? 1 : 0) - (left ? 1 : 0);
    if (steer !== 0) {
      target.steerAngle = clamp(
        target.steerAngle + steer * STEER_RATE * dt,
        -MAX_STEER_ANGLE, MAX_STEER_ANGLE
      );
    } else if (target.steerAngle > 0) {
      target.steerAngle = Math.max(0, target.steerAngle - STEER_RETURN_RATE * dt);
    } else if (target.steerAngle < 0) {
      target.steerAngle = Math.min(0, target.steerAngle + STEER_RETURN_RATE * dt);
    }
    const kinematicYawRate = v > 0.05
      ? -(v / WHEELBASE_M) * Math.tan(target.steerAngle)
      : 0;
    const gripMu = Math.abs(target.lateral) > ROAD_HALF ? GRIP_GRASS : GRIP_ASPHALT;
    const maxYawRate = v > 0.3 ? (gripMu * GRAVITY) / v : Infinity;
    let yawRate = kinematicYawRate;
    let skidSeverity = 0;
    if (Math.abs(kinematicYawRate) > maxYawRate) {
      skidSeverity = clamp(
        (Math.abs(kinematicYawRate) - maxYawRate) / Math.max(maxYawRate, 0.05),
        0, 1.5
      );
      yawRate = Math.sign(kinematicYawRate) * maxYawRate;
      v = Math.max(0, v * (1 - (0.18 + 0.42 * Math.min(1, skidSeverity)) * dt));
      target.speed = v;
      // Inertia carries the bike outward through the corner while it slides.
      const outward = -Math.sign(target.steerAngle) * Math.min(1, skidSeverity) * 0.9 * dt;
      target.lateral = clamp(target.lateral + outward, -28.0, 28.0);
    }
    target.skid += (Math.min(1, skidSeverity) - target.skid) * Math.min(1, dt * 9);
    if (target.skid < 0.01) target.skid = 0;

    if (v > 0.25) {
      target.yawOffset = clamp(
        target.yawOffset + (yawRate - routePos.curvature * v) * dt,
        -0.75, 0.75
      );
      target.lateralVel = -v * Math.sin(target.yawOffset);
      target.lateral = clamp(target.lateral + target.lateralVel * dt, -28.0, 28.0);
    } else {
      target.yawOffset *= Math.exp(-2.5 * dt);
      target.lateralVel = 0;
    }
    const targetLean = clamp(
      Math.atan2(-v * yawRate, GRAVITY), -0.65, 0.65
    );
    target.lean += (targetLean - target.lean) * Math.min(1, dt * 8);

    if ((route.cityBuildings.length || (route.osmBuildings && route.osmBuildings.length)) && target.speed > 0.6) {
      const worldX = routePos.x + Math.sin(routePos.heading) * target.lateral;
      const worldY = routePos.y - Math.cos(routePos.heading) * target.lateral;
      let hitBuilding = false;
      for (const b of route.cityBuildings) {
        if (Math.abs(worldX - b.x) < b.w / 2 + 0.45 &&
            Math.abs(worldY - b.y) < b.d / 2 + 0.45) { hitBuilding = true; break; }
      }
      if (!hitBuilding && route.osmBuildings) {
        for (const b of route.osmBuildings) {
          if (worldX < b.box[0] - 0.45 || worldX > b.box[2] + 0.45 ||
              worldY < b.box[1] - 0.45 || worldY > b.box[3] + 0.45) continue;
          const pts = b.p;
          let inside = false;
          for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
            const xi = pts[i][0], yi = pts[i][1];
            const xj = pts[j][0], yj = pts[j][1];
            if (((yi > worldY) !== (yj > worldY)) &&
                (worldX < (xj - xi) * (worldY - yi) / (yj - yi) + xi)) {
              inside = !inside;
            }
          }
          if (inside) { hitBuilding = true; break; }
        }
      }
      if (hitBuilding) {
        target.crashed = 1.6;
        target.crashFlash = 1.0;
        target.speed = 0;
        target.actualPower = 0;
        target.powerTarget = 0;
        target.skid = 0;
        target.lean = 0;
        target.steerAngle = 0;
        target.yawOffset = 0;
        target.lateralVel = 0;
        return;
      }
    }
    if (route.hasLake && target.lateral * route.lakeSide > LAKE_EDGE) {
      target.inWater = true;
      target.climbing = 0;
      target.speed = Math.min(target.speed, 1.1);
      target.powerTarget = 0;
      target.actualPower = 0;
      target.yawOffset = 0;
      target.steerAngle = 0;
      target.lean = 0;
      target.skid = 0;
      target.lateral = route.lakeSide * (ROAD_HALF + 1.6);
      target.splash = 1.0;
      target.s += target.speed * dt;
      target.elapsed += dt;
      return;
    }
    target.s += v * dt;
    target.elapsed += dt;
    target.avgPowerSum += actual * dt;
    target.maxSpeed = Math.max(target.maxSpeed, v);
    target.lastSlope = slope;
    if (target.s >= route.lengthM) {
      target.s = route.lengthM;
      finishRace(target);
    }
  }

  function update(dt) {
    if (!route || state !== 'running') return;
    raceClock += dt;
    const ctrl1 = {
      up: down('ArrowUp', 'ArrowUp'),
      down: down('ArrowDown', 'ArrowDown'),
      brake: down('ArrowDown', 'ArrowDown'),
      left: down('ArrowLeft', 'ArrowLeft'),
      right: down('ArrowRight', 'ArrowRight')
    };
    updatePlayer(sim, bike, ctrl1, dt);
    if (twoPlayer) {
      const ctrl2 = {
        up: down('Numpad8', '8'),
        down: down('Numpad2', '2'),
        brake: down('Numpad5', '5'),
        left: down('Numpad4', '4'),
        right: down('Numpad6', '6')
      };
      updatePlayer(sim2, bike2, ctrl2, dt);
    }
  }

  function resizeCanvas() {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    camera = { W: Math.max(300, rect.width), H: Math.max(260, rect.height), dpr };
    canvas.width = Math.round(camera.W * dpr);
    canvas.height = Math.round(camera.H * dpr);
    if (glCanvas) {
      glCanvas.width = canvas.width;
      glCanvas.height = canvas.height;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function renderScene(offsetX, width, height, target) {
    const W = width, H = height;
    ctx.save();
    ctx.beginPath();
    ctx.rect(offsetX, 0, width, height);
    ctx.clip();
    ctx.translate(offsetX, 0);
    if (!route || !target) { ctx.restore(); return; }
    const horizon = H * 0.42;
    if (!satelliteReady) {
      const sky = ctx.createLinearGradient(0, 0, 0, H);
      sky.addColorStop(0, '#5f95c9');
      sky.addColorStop(0.42, '#cde3f2');
      sky.addColorStop(1, '#9fbfd8');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, W, H);
      const sunX = W * 0.78, sunY = H * 0.19;
      const sunGlow = ctx.createRadialGradient(sunX, sunY, 4, sunX, sunY, H * 0.28);
      sunGlow.addColorStop(0, 'rgba(255,247,210,0.95)');
      sunGlow.addColorStop(0.28, 'rgba(255,236,170,0.45)');
      sunGlow.addColorStop(1, 'rgba(255,236,170,0)');
      ctx.fillStyle = sunGlow;
      ctx.fillRect(0, 0, W, horizon + 20);
    }
    const player = routeAt(target.s);
    const roadRightX = Math.sin(player.heading);
    const roadRightY = -Math.cos(player.heading);
    const camX = player.x + roadRightX * target.lateral;
    const camY = player.y + roadRightY * target.lateral;
    const heading = player.heading + (target.yawOffset || 0);
    const fwdX = Math.cos(heading), fwdY = Math.sin(heading);
    const rightX = Math.sin(heading), rightY = -Math.cos(heading);
    const waterY = route.minEle - 0.9;
    const eyeY = target.inWater
      ? waterY + 0.45
      : (target.climbing > 0 ? waterY + 0.25 : player.ele + 1.65);
    const focal = W * 0.86;

    // Distant shore silhouette just above the horizon (procedural fallback).
    if (!satelliteReady) {
      ctx.fillStyle = 'rgba(74,105,83,0.55)';
      ctx.beginPath();
      ctx.moveTo(0, horizon + 4);
      for (let x = 0; x <= W; x += 18) {
        const bump = Math.sin(x * 0.017) * 4 + Math.sin(x * 0.043 + 1.3) * 2;
        ctx.lineTo(x, horizon - 3 - Math.abs(bump));
      }
      ctx.lineTo(W, horizon + 8);
      ctx.closePath();
      ctx.fill();
    }

    function toLocal(x, y, ele) {
      const dx = x - camX, dy = y - camY;
      return {
        lx: dx * rightX + dy * rightY,
        z: dx * fwdX + dy * fwdY,
        ele
      };
    }
    function proj(pt, lateralOffset, yOverride) {
      if (pt.z <= 0.75) return null;
      const sx = W * 0.5 + ((pt.lx + lateralOffset) * focal) / pt.z;
      const sy = horizon - (((yOverride === undefined ? pt.ele : yOverride) - eyeY) * focal) / pt.z;
      return [sx, sy];
    }
    function fillQuad(points, fill) {
      if (!points.every(Boolean)) return;
      ctx.beginPath();
      ctx.moveTo(points[0][0], points[0][1]);
      for (let i = 1; i < points.length; i++) ctx.lineTo(points[i][0], points[i][1]);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    }
    function shadeHex(hex, factor) {
      const value = hex.replace('#', '');
      const r = parseInt(value.slice(0, 2), 16);
      const g = parseInt(value.slice(2, 4), 16);
      const b = parseInt(value.slice(4, 6), 16);
      return 'rgb(' + Math.round(clamp(r * factor, 0, 255)) + ',' +
        Math.round(clamp(g * factor, 0, 255)) + ',' +
        Math.round(clamp(b * factor, 0, 255)) + ')';
    }
    function facePoint(a, b, c, d, u, v) {
      const topX = a[0] + (b[0] - a[0]) * u;
      const topY = a[1] + (b[1] - a[1]) * u;
      const botX = d[0] + (c[0] - d[0]) * u;
      const botY = d[1] + (c[1] - d[1]) * u;
      return [topX + (botX - topX) * v, topY + (botY - topY) * v];
    }
    function drawBox3D(centerX, centerY, ele0, width, depth, height, color, roofColor, windows) {
      const hw = width / 2, hd = depth / 2;
      const corners = [
        {x: centerX - hw, y: centerY - hd},
        {x: centerX + hw, y: centerY - hd},
        {x: centerX + hw, y: centerY + hd},
        {x: centerX - hw, y: centerY + hd}
      ];
      const base = corners.map(c => toLocal(c.x, c.y, ele0));
      const top = corners.map(c => toLocal(c.x, c.y, ele0 + height));
      const faces = [];
      for (let i = 0; i < 4; i++) {
        const j = (i + 1) % 4;
        const ex = corners[j].x - corners[i].x;
        const ey = corners[j].y - corners[i].y;
        const edgeLen = Math.hypot(ex, ey) || 1;
        const nx = ey / edgeLen, ny = -ex / edgeLen;
        const fx = (corners[i].x + corners[j].x) / 2;
        const fy = (corners[i].y + corners[j].y) / 2;
        if ((camX - fx) * nx + (camY - fy) * ny <= 0.05) continue;
        const pb0 = base[i], pb1 = base[j], pt0 = top[i], pt1 = top[j];
        const p0 = proj(pb0, 0, ele0), p1 = proj(pb1, 0, ele0);
        const p2 = proj(pt1, 0, ele0 + height), p3 = proj(pt0, 0, ele0 + height);
        if (!p0 || !p1 || !p2 || !p3) continue;
        faces.push({
          points: [p0, p1, p2, p3], z: (pb0.z + pb1.z + pt0.z + pt1.z) / 4,
          factor: 0.78 + 0.22 * Math.max(0, nx * 0.35 + ny * 0.55 + 0.35),
          edgeLen, nx, ny
        });
      }
      faces.sort((a, b) => b.z - a.z);
      for (const face of faces) {
        const points = face.points;
        ctx.beginPath();
        ctx.moveTo(points[0][0], points[0][1]);
        for (let i = 1; i < points.length; i++) ctx.lineTo(points[i][0], points[i][1]);
        ctx.closePath();
        ctx.fillStyle = shadeHex(color, face.factor);
        ctx.fill();
        if (windows && face.z < 190 && face.edgeLen > 4) {
          const floors = Math.min(6, Math.max(1, Math.floor(height / 3.1)));
          const cols = Math.min(8, Math.max(1, Math.floor(face.edgeLen / 2.8)));
          for (let r = 0; r < floors; r++) {
            for (let c = 0; c < cols; c++) {
              const u0 = (c + 0.28) / cols, u1 = (c + 0.72) / cols;
              const v0 = 0.16 + (r + 0.25) * (0.7 / floors);
              const v1 = 0.16 + (r + 0.72) * (0.7 / floors);
              const a = facePoint(points[0], points[1], points[2], points[3], u0, v0);
              const b = facePoint(points[0], points[1], points[2], points[3], u1, v0);
              const cpt = facePoint(points[0], points[1], points[2], points[3], u1, v1);
              const d = facePoint(points[0], points[1], points[2], points[3], u0, v1);
              ctx.beginPath();
              ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]);
              ctx.lineTo(cpt[0], cpt[1]); ctx.lineTo(d[0], d[1]);
              ctx.closePath();
              ctx.fillStyle = 'rgba(255,246,214,0.62)';
              ctx.fill();
            }
          }
        }
      }
      if (roofColor && eyeY > ele0 + height) {
        const roof = [proj(top[0], 0, ele0 + height), proj(top[1], 0, ele0 + height),
          proj(top[2], 0, ele0 + height), proj(top[3], 0, ele0 + height)];
        if (roof.every(Boolean)) {
          ctx.beginPath();
          ctx.moveTo(roof[0][0], roof[0][1]);
          for (let i = 1; i < roof.length; i++) ctx.lineTo(roof[i][0], roof[i][1]);
          ctx.closePath();
          ctx.fillStyle = roofColor;
          ctx.fill();
        }
      }
    }
    function drawOsmStrip(points, width, fill, yOffset, fixedElevation, lateralOffset) {
      const hw = Math.max(0.08, width / 2);
      const off = lateralOffset || 0;
      const elevAt = (x, y) => (fixedElevation !== null && fixedElevation !== undefined)
        ? fixedElevation
        : (route.terrainHeight ? route.terrainHeight(x, y) : player.ele);
      for (let i = 0; i < points.length - 1; i++) {
        const ax = points[i][0], ay = points[i][1];
        const bx = points[i + 1][0], by = points[i + 1][1];
        const dx = bx - ax, dy = by - ay;
        const len = Math.hypot(dx, dy);
        if (len < 0.05) continue;
        const ux = dx / len, uy = dy / len;
        const nx = -uy, ny = ux;
        const cax = ax + nx * off, cay = ay + ny * off;
        const cbx = bx + nx * off, cby = by + ny * off;
        const c0x = cax + nx * hw, c0y = cay + ny * hw;
        const c1x = cax - nx * hw, c1y = cay - ny * hw;
        const c2x = cbx - nx * hw, c2y = cby - ny * hw;
        const c3x = cbx + nx * hw, c3y = cby + ny * hw;
        const mid = toLocal((ax + bx) / 2, (ay + by) / 2, 0);
        if (mid.z < -len || mid.z > MAX_DIST + 90) continue;
        const l0 = toLocal(c0x, c0y, 0), l1 = toLocal(c1x, c1y, 0);
        const l2 = toLocal(c2x, c2y, 0), l3 = toLocal(c3x, c3y, 0);
        if (l0.z <= 0.7 || l1.z <= 0.7 || l2.z <= 0.7 || l3.z <= 0.7) continue;
        const e0 = elevAt(c0x, c0y) + yOffset;
        const e1 = elevAt(c1x, c1y) + yOffset;
        const e2 = elevAt(c2x, c2y) + yOffset;
        const e3 = elevAt(c3x, c3y) + yOffset;
        fillQuad([
          proj(l0, 0, e0), proj(l1, 0, e1),
          proj(l2, 0, e2), proj(l3, 0, e3)
        ], fill);
      }
    }
    function osmRoadFill(kind) {
      if (kind === 'motorway' || kind === 'trunk' || kind === 'primary') return '#3c4148';
      if (kind === 'secondary' || kind === 'tertiary') return '#444a51';
      if (kind === 'residential' || kind === 'unclassified' || kind === 'living_street') return '#4b5057';
      if (kind === 'service') return '#565b61';
      if (kind === 'pedestrian') return '#9c9589';
      if (kind === 'cycleway') return '#96745d';
      if (kind === 'track' || kind === 'bridleway') return '#9a8a72';
      if (kind === 'footway' || kind === 'steps') return '#b0a89b';
      return '#51565d';
    }
    function drawOsmGround() {
      if (!route.osm) return;
      const water = Array.isArray(route.osm.water) ? route.osm.water : [];
      const waterFill = satelliteReady ? 'rgba(44,105,148,0.34)' : 'rgba(47,104,144,0.86)';
      for (const w of water) {
        if (w.k === 'water') {
          const pts = [];
          let ok = true;
          const fixedEle = route.hasLake ? waterY : null;
          for (const q of w.p) {
            const e = fixedEle !== null ? fixedEle
              : ((route.terrainHeight ? route.terrainHeight(q[0], q[1]) : player.ele) - 0.35);
            const loc = toLocal(q[0], q[1], e);
            if (loc.z <= 0.8) { ok = false; break; }
            const sp = proj(loc, 0, e);
            if (!sp) { ok = false; break; }
            pts.push(sp);
          }
          if (ok && pts.length >= 3) {
            ctx.beginPath();
            ctx.moveTo(pts[0][0], pts[0][1]);
            for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
            ctx.closePath();
            ctx.fillStyle = waterFill;
            ctx.fill();
          }
        } else if (w.k === 'river' || w.k === 'canal' || w.k === 'stream') {
          drawOsmStrip(w.p, w.w || 5.0, 'rgba(54,112,150,0.86)', -0.22, null, 0);
        }
      }
      const roads = Array.isArray(route.osm.roads)
        ? route.osm.roads.slice().sort((a, b) => (b.w || 0) - (a.w || 0))
        : [];
      for (const road of roads) {
        drawOsmStrip(road.p, road.w || 4.5, osmRoadFill(road.k), 0.03, null, 0);
        if ((road.w || 0) >= 6.8 &&
            (road.k === 'primary' || road.k === 'secondary' || road.k === 'tertiary' ||
             road.k === 'residential' || road.k === 'unclassified' || road.k === 'living_street')) {
          drawOsmStrip(road.p, 0.14, 'rgba(240,242,245,0.42)', 0.06, null, 0);
        }
      }
    }
    function drawOsmRails() {
      if (!route.osm || !Array.isArray(route.osm.rails)) return;
      for (const rail of route.osm.rails) {
        const width = rail.w || 2.8;
        drawOsmStrip(rail.p, width, rail.k === 'rail' ? '#4c5259' : '#555b62', 0.04, null, 0);
        const gauge = rail.k === 'rail' ? 1.435 : 1.0;
        const steel = rail.k === 'rail' ? '#b9c0c7' : '#aeb6bd';
        drawOsmStrip(rail.p, 0.16, steel, 0.07, null, gauge / 2);
        drawOsmStrip(rail.p, 0.16, steel, 0.07, null, -gauge / 2);
      }
    }
    function drawPolyBuilding(b) {
      const center = toLocal(b.x, b.y, b.ele);
      if (center.z <= 1.0 || center.z > MAX_DIST + 75) return;
      if (Math.abs(center.lx) > center.z * 1.8 + 90) return;
      const poly = b.p;
      const n = poly.length;
      if (n < 3) return;
      let signedArea = 0;
      for (let i = 0; i < n; i++) {
        const a = poly[i], c = poly[(i + 1) % n];
        signedArea += a[0] * c[1] - c[0] * a[1];
      }
      const orientation = signedArea >= 0 ? 1 : -1;
      const baseEle = b.ele;
      const topEle = baseEle + b.h;
      const faces = [];
      const projectVertex = (x, y, ele) => {
        const loc = toLocal(x, y, ele);
        if (loc.z <= 0.75) return null;
        const sp = proj(loc, 0, ele);
        return sp ? [sp[0], sp[1], loc.z] : null;
      };
      for (let i = 0; i < n; i++) {
        const a = poly[i], c = poly[(i + 1) % n];
        const dx = c[0] - a[0], dy = c[1] - a[1];
        const edgeLen = Math.hypot(dx, dy) || 0.01;
        const nx = orientation * dy / edgeLen;
        const ny = orientation * -dx / edgeLen;
        const fx = (a[0] + c[0]) / 2, fy = (a[1] + c[1]) / 2;
        if ((camX - fx) * nx + (camY - fy) * ny <= 0.05) continue;
        const pb0 = projectVertex(a[0], a[1], baseEle);
        const pb1 = projectVertex(c[0], c[1], baseEle);
        const pt1 = projectVertex(c[0], c[1], topEle);
        const pt0 = projectVertex(a[0], a[1], topEle);
        if (!pb0 || !pb1 || !pt1 || !pt0) continue;
        const factor = 0.74 + 0.26 * Math.max(0, nx * 0.35 + ny * 0.55 + 0.35);
        faces.push({
          points: [[pb0[0], pb0[1]], [pb1[0], pb1[1]], [pt1[0], pt1[1]], [pt0[0], pt0[1]]],
          z: (pb0[2] + pb1[2] + pt1[2] + pt0[2]) / 4,
          fill: shadeHex(b.c, factor),
          edgeLen, height: b.h, windows: true
        });
      }
      // Roof geometry: flat cap or gabled/hipped/pyramidal tent.
      if (b.rs === 0 || b.rh <= 0.05) {
        const roofPts = [];
        let roofZ = 0, ok = true;
        for (const p of poly) {
          const pt = projectVertex(p[0], p[1], topEle);
          if (!pt) { ok = false; break; }
          roofPts.push([pt[0], pt[1]]);
          roofZ += pt[2];
        }
        if (ok && roofPts.length >= 3) {
          faces.push({
            points: roofPts, z: roofZ / roofPts.length,
            fill: shadeHex(b.r, 1.04), edgeLen: 0, height: 0, windows: false
          });
        }
      } else {
        let farA = poly[0], farB = poly[1], bestD2 = -1;
        for (let i = 0; i < n; i++) {
          for (let j = i + 1; j < n; j++) {
            const ddx = poly[i][0] - poly[j][0], ddy = poly[i][1] - poly[j][1];
            const d2 = ddx * ddx + ddy * ddy;
            if (d2 > bestD2) { bestD2 = d2; farA = poly[i]; farB = poly[j]; }
          }
        }
        let ux = farB[0] - farA[0], uy = farB[1] - farA[1];
        let lenU = Math.hypot(ux, uy);
        if (lenU < 0.2) { ux = 1; uy = 0; lenU = 1; }
        ux /= lenU; uy /= lenU;
        const vx = -uy, vy = ux;
        let minU = Infinity, maxU = -Infinity, minV = Infinity, maxV = -Infinity;
        for (const p of poly) {
          const du = (p[0] - b.x) * ux + (p[1] - b.y) * uy;
          const dv = (p[0] - b.x) * vx + (p[1] - b.y) * vy;
          minU = Math.min(minU, du); maxU = Math.max(maxU, du);
          minV = Math.min(minV, dv); maxV = Math.max(maxV, dv);
        }
        const cu = (minU + maxU) / 2, cv = (minV + maxV) / 2;
        const cx = b.x + ux * cu + vx * cv;
        const cy = b.y + uy * cu + vy * cv;
        const extentU = Math.max(0.2, maxU - minU);
        const ridgeHalf = (b.rs === 1 ? 0.45 : 0.28) * extentU;
        const rA = {x: cx - ux * ridgeHalf, y: cy - uy * ridgeHalf};
        const rB = {x: cx + ux * ridgeHalf, y: cy + uy * ridgeHalf};
        for (let i = 0; i < n; i++) {
          const p0 = poly[i], p1 = poly[(i + 1) % n];
          const a0 = projectVertex(p0[0], p0[1], topEle);
          const a1 = projectVertex(p1[0], p1[1], topEle);
          if (!a0 || !a1) continue;
          let pts = null;
          if (b.rs === 3) {
            const apex = projectVertex(cx, cy, topEle + b.rh);
            if (!apex) continue;
            pts = [[a0[0], a0[1]], [a1[0], a1[1]], [apex[0], apex[1]]];
            faces.push({
              points: pts, z: (a0[2] + a1[2] + apex[2]) / 3,
              fill: shadeHex(b.r, 0.93), edgeLen: 0, height: 0, windows: false
            });
          } else {
            const d0 = (p0[0] - b.x) * ux + (p0[1] - b.y) * uy;
            const d1 = (p1[0] - b.x) * ux + (p1[1] - b.y) * uy;
            const r0 = d0 >= cu ? rB : rA;
            const r1 = d1 >= cu ? rB : rA;
            const rp0 = projectVertex(r0.x, r0.y, topEle + b.rh);
            const rp1 = projectVertex(r1.x, r1.y, topEle + b.rh);
            if (!rp0 || !rp1) continue;
            if (r0 === r1) {
              pts = [[a0[0], a0[1]], [a1[0], a1[1]], [rp0[0], rp0[1]]];
              faces.push({
                points: pts, z: (a0[2] + a1[2] + rp0[2]) / 3,
                fill: shadeHex(b.r, 0.88), edgeLen: 0, height: 0, windows: false
              });
            } else {
              pts = [[a0[0], a0[1]], [a1[0], a1[1]], [rp1[0], rp1[1]], [rp0[0], rp0[1]]];
              faces.push({
                points: pts, z: (a0[2] + a1[2] + rp0[2] + rp1[2]) / 4,
                fill: shadeHex(b.r, 0.97), edgeLen: 0, height: 0, windows: false
              });
            }
          }
        }
      }
      faces.sort((a, b) => b.z - a.z);
      for (const face of faces) {
        const points = face.points;
        ctx.beginPath();
        ctx.moveTo(points[0][0], points[0][1]);
        for (let i = 1; i < points.length; i++) ctx.lineTo(points[i][0], points[i][1]);
        ctx.closePath();
        ctx.fillStyle = face.fill;
        ctx.fill();
        if (face.windows && face.z < 150 && face.edgeLen > 3.4 && face.height > 3.2) {
          const floors = Math.min(8, Math.max(1, Math.floor(face.height / 3.1)));
          const cols = Math.min(12, Math.max(1, Math.floor(face.edgeLen / 2.7)));
          for (let r = 0; r < floors; r++) {
            for (let c = 0; c < cols; c++) {
              const u0 = (c + 0.28) / cols, u1 = (c + 0.72) / cols;
              const v0 = 0.16 + (r + 0.25) * (0.7 / floors);
              const v1 = 0.16 + (r + 0.72) * (0.7 / floors);
              const a = facePoint(points[0], points[1], points[2], points[3], u0, v0);
              const bpt = facePoint(points[0], points[1], points[2], points[3], u1, v0);
              const cpt = facePoint(points[0], points[1], points[2], points[3], u1, v1);
              const d = facePoint(points[0], points[1], points[2], points[3], u0, v1);
              ctx.beginPath();
              ctx.moveTo(a[0], a[1]); ctx.lineTo(bpt[0], bpt[1]);
              ctx.lineTo(cpt[0], cpt[1]); ctx.lineTo(d[0], d[1]);
              ctx.closePath();
              ctx.fillStyle = 'rgba(255,246,214,0.58)';
              ctx.fill();
            }
          }
        }
      }
      if (b.n && center.z < 105) {
        const top = projectVertex(b.x, b.y, topEle + b.rh);
        if (top) drawLabel(b.n, top[0], top[1] - 7, '#f2f5f8', W);
      }
    }
    function drawLabel(text, x, y, color, maxWidth) {
      if (x < 30 || x > maxWidth - 30 || y < 4) return;
      ctx.font = '600 10px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif';
      const tw = ctx.measureText(text).width;
      const bx = clamp(x - tw / 2 - 5, 3, maxWidth - tw - 13);
      ctx.fillStyle = 'rgba(11,17,27,0.72)';
      ctx.beginPath();
      ctx.roundRect(bx, y - 11, tw + 10, 16, 5);
      ctx.fill();
      ctx.fillStyle = color || '#eef2f7';
      ctx.fillText(text, bx + 5, y);
    }

    // Build route corridor ahead: exact current road point + dense samples.
    const ahead = [];
    ahead.push(toLocal(player.x, player.y, player.ele));
    ahead[0].s = player.s;
    const firstIdx = Math.ceil(target.s / STEP);
    const lastIdx = Math.min(route.dense.length - 1, firstIdx + Math.ceil(MAX_DIST / STEP));
    for (let i = firstIdx; i <= lastIdx; i++) {
      const p = route.dense[i];
      const pt = toLocal(p.x, p.y, p.ele);
      pt.s = p.s;
      pt.slope = p.slope;
      ahead.push(pt);
    }

    const lakeSide = route.lakeSide;
    const terrainOuter = 130.0;

    // Terrain strips: lake on the inside (Cossi) or grass on both sides (school).
    // With a satellite ground texture the WebGL layer supplies these surfaces.
    if (!satelliteReady) {
    for (let i = ahead.length - 2; i >= 0; i--) {
      const near = ahead[i], far = ahead[i + 1];
      if (near.z <= 0.8 || far.z <= 1.5) continue;
      for (const side of [-1, 1]) {
        const edge = side * ROAD_HALF;
        const outer = side * (ROAD_HALF + terrainOuter);
        const isLake = route.hasLake && side === lakeSide;
        const yNear = isLake ? waterY : near.ele;
        const yFar = isLake ? waterY : far.ele;
        const color = isLake
          ? (i % 2 === 0 ? '#2f6690' : '#326e99')
          : (i % 2 === 0 ? '#699451' : '#628b4c');
        fillQuad(
          [
            proj(near, edge, isLake ? yNear : near.ele),
            proj(near, outer, yNear),
            proj(far, outer, yFar),
            proj(far, edge, isLake ? yFar : far.ele)
          ],
          color
        );
      }
    }
    }

    // Real OpenStreetMap roads, paths, rails, water and building footprints.
    drawOsmGround();

    // Road surface, edge lines and dashed center line.
    for (let i = ahead.length - 2; i >= 0; i--) {
      const near = ahead[i], far = ahead[i + 1];
      if (near.z <= 0.8 || far.z <= 1.5) continue;
      fillQuad(
        [
          proj(near, -ROAD_HALF), proj(near, ROAD_HALF),
          proj(far, ROAD_HALF), proj(far, -ROAD_HALF)
        ],
        i % 2 === 0 ? '#4e535a' : '#484d54'
      );
      for (const side of [-1, 1]) {
        const a = side * (ROAD_HALF - 0.16), b = side * ROAD_HALF;
        fillQuad(
          [proj(near, a), proj(near, b), proj(far, b), proj(far, a)],
          'rgba(240,242,245,0.82)'
        );
      }
      if (i % 2 === 0) {
        fillQuad(
          [
            proj(near, -0.09), proj(near, 0.09),
            proj(far, 0.09), proj(far, -0.09)
          ],
          'rgba(245,245,245,0.58)'
        );
      }
    }

    // Bike paths, tram rails, crosswalks and side streets.
    for (let i = ahead.length - 2; i >= 0; i--) {
      const near = ahead[i], far = ahead[i + 1];
      if (near.z <= 0.8 || far.z <= 1.5) continue;
      // Radwege beidseitig (am Cossi nicht auf der Seeseite).
      for (const side of [-1, 1]) {
        if (route.hasLake && side === route.lakeSide) continue;
        const a = side * (ROAD_HALF + 0.2), b = side * (ROAD_HALF + 1.85);
        fillQuad(
          [proj(near, a), proj(near, b), proj(far, b), proj(far, a)],
          i % 2 === 0 ? '#8d705c' : '#967962'
        );
        const edgeA = side * (ROAD_HALF + 1.76), edgeB = side * (ROAD_HALF + 1.86);
        fillQuad(
          [proj(near, edgeA), proj(near, edgeB), proj(far, edgeB), proj(far, edgeA)],
          'rgba(245,245,245,0.72)'
        );
        if (i % 4 === 0) {
          const ba = side * (ROAD_HALF + 0.72), bb = side * (ROAD_HALF + 0.82);
          fillQuad(
            [proj(near, ba), proj(near, bb), proj(far, bb), proj(far, ba)],
            'rgba(255,255,255,0.65)'
          );
        }
      }
      // Straßenbahnschienen mit Schwellen in der Stadt (Fallback ohne OSM).
      if (!route.hasLake && !(route.osm && Array.isArray(route.osm.rails) && route.osm.rails.length)) {
        for (const railLat of [-2.05, -1.42, 1.42, 2.05]) {
          fillQuad(
            [
              proj(near, railLat - 0.065), proj(near, railLat + 0.065),
              proj(far, railLat + 0.065), proj(far, railLat - 0.065)
            ],
            i % 2 === 0 ? '#aeb7c0' : '#9ea8b2'
          );
        }
        if (i % 2 === 0) {
          fillQuad(
            [proj(near, -0.82), proj(near, 0.82), proj(far, 0.82), proj(far, -0.82)],
            'rgba(60,66,74,0.3)'
          );
        }
      }
    }

    drawOsmRails();

    // Zebrastreifen an den Ampeln.
    for (const tl of route.trafficLights) {
      if (!Number.isFinite(tl.s)) continue;
      const sPos = tl.s;
      const p = routeAt(sPos);
      if (!p) continue;
      const centerPt = toLocal(p.x, p.y, p.ele);
      if (centerPt.z <= 1.2 || centerPt.z >= MAX_DIST) continue;
      if (Math.abs(Math.atan2(centerPt.lx, centerPt.z)) > 1.0) continue;
      const tx = Math.cos(p.heading), ty = Math.sin(p.heading);
      const nx = Math.sin(p.heading), ny = -Math.cos(p.heading);
      const stripeHalfLen = 0.38, halfW = ROAD_HALF - 0.35;
      const ele = p.ele + 0.03;
      for (let lat = -halfW + 0.35; lat <= halfW - 0.2; lat += 0.9) {
        const c1x = p.x - tx * stripeHalfLen + nx * (lat - 0.3);
        const c1y = p.y - ty * stripeHalfLen + ny * (lat - 0.3);
        const c2x = p.x - tx * stripeHalfLen + nx * (lat + 0.3);
        const c2y = p.y - ty * stripeHalfLen + ny * (lat + 0.3);
        const c3x = p.x + tx * stripeHalfLen + nx * (lat + 0.3);
        const c3y = p.y + ty * stripeHalfLen + ny * (lat + 0.3);
        const c4x = p.x + tx * stripeHalfLen + nx * (lat - 0.3);
        const c4y = p.y + ty * stripeHalfLen + ny * (lat - 0.3);
        fillQuad(
          [proj(toLocal(c1x, c1y, ele), 0, ele), proj(toLocal(c2x, c2y, ele), 0, ele),
           proj(toLocal(c3x, c3y, ele), 0, ele), proj(toLocal(c4x, c4y, ele), 0, ele)],
          'rgba(245,247,250,0.88)'
        );
      }
    }

    // Seitenstraßen, die von der Hauptstraße abzweigen.
    const visibleSideStreets = [];
    for (const st of route.sideStreets) {
      const pt = toLocal(st.x, st.y, st.ele);
      if (pt.z > 1.0 && pt.z < MAX_DIST + 40) visibleSideStreets.push({st, z: pt.z});
    }
    visibleSideStreets.sort((a, b) => b.z - a.z);
    for (const item of visibleSideStreets) {
      const st = item.st;
      const tx = Math.cos(st.heading), ty = Math.sin(st.heading);
      const nx = Math.sin(st.heading), ny = -Math.cos(st.heading);
      const dirx = nx * st.side, diry = ny * st.side;
      const farX = st.x + dirx * st.length, farY = st.y + diry * st.length;
      const hw = st.width / 2;
      const nearL = {x: st.x - tx * hw, y: st.y - ty * hw};
      const nearR = {x: st.x + tx * hw, y: st.y + ty * hw};
      const farL = {x: farX - tx * hw, y: farY - ty * hw};
      const farR = {x: farX + tx * hw, y: farY + ty * hw};
      const elev = (x, y) => route.terrainHeight ? route.terrainHeight(x, y) : st.ele;
      const enL = elev(nearL.x, nearL.y), enR = elev(nearR.x, nearR.y);
      const efL = elev(farL.x, farL.y), efR = elev(farR.x, farR.y);
      fillQuad(
        [proj(toLocal(nearL.x, nearL.y, enL), 0, enL),
         proj(toLocal(nearR.x, nearR.y, enR), 0, enR),
         proj(toLocal(farR.x, farR.y, efR), 0, efR),
         proj(toLocal(farL.x, farL.y, efL), 0, efL)],
        '#474c54'
      );
      for (const side of [-1, 1]) {
        const edge = side * (hw - 0.12);
        const a = {x: nearL.x + tx * (edge + hw), y: nearL.y + ty * (edge + hw)};
        const b = {x: nearR.x + tx * (edge - hw), y: nearR.y + ty * (edge - hw)};
        const c = {x: farR.x + tx * (edge - hw), y: farR.y + ty * (edge - hw)};
        const d = {x: farL.x + tx * (edge + hw), y: farL.y + ty * (edge + hw)};
        const ea = elev(a.x, a.y), eb = elev(b.x, b.y), ec = elev(c.x, c.y), ed = elev(d.x, d.y);
        fillQuad(
          [proj(toLocal(a.x, a.y, ea), 0, ea), proj(toLocal(b.x, b.y, eb), 0, eb),
           proj(toLocal(c.x, c.y, ec), 0, ec), proj(toLocal(d.x, d.y, ed), 0, ed)],
          'rgba(240,242,245,0.7)'
        );
      }
    }

    // Bridges: deck railings, arches and pylons along the route.
    const visibleBridges = [];
    for (const br of route.bridges) {
      const pt = toLocal(br.x, br.y, br.ele);
      if (pt.z > 1.2 && pt.z < MAX_DIST + 80) visibleBridges.push({br, z: pt.z});
    }
    visibleBridges.sort((a, b) => b.z - a.z);
    for (const item of visibleBridges) {
      const br = item.br;
      const tx = Math.cos(br.heading), ty = Math.sin(br.heading);
      const nx = Math.sin(br.heading), ny = -Math.cos(br.heading);
      const halfLen = br.length / 2, halfW = br.width / 2;
      const sample = (along, side, height) => {
        const wx = br.x + tx * along + nx * side;
        const wy = br.y + ty * along + ny * side;
        return toLocal(wx, wy, br.ele + height);
      };
      const segments = 8;
      for (const side of [-1, 1]) {
        // Stone/steel side wall with a soft arch underneath.
        ctx.beginPath();
        let started = false;
        for (let k = 0; k <= segments; k++) {
          const u = k / segments;
          const along = -halfLen + u * br.length;
          const archDrop = 1.0 + 2.6 * (1 - Math.pow(2 * u - 1, 2));
          const p = proj(sample(along, side * halfW, -archDrop), 0, br.ele - archDrop);
          if (!p) { started = false; continue; }
          if (!started) { ctx.moveTo(p[0], p[1]); started = true; }
          else ctx.lineTo(p[0], p[1]);
        }
        for (let k = segments; k >= 0; k--) {
          const u = k / segments;
          const along = -halfLen + u * br.length;
          const p = proj(sample(along, side * halfW, 0.15), 0, br.ele + 0.15);
          if (!p) continue;
          ctx.lineTo(p[0], p[1]);
        }
        ctx.closePath();
        ctx.fillStyle = br.style === 'stone' ? 'rgba(150,140,122,0.88)' : 'rgba(120,132,146,0.86)';
        ctx.fill();
        // Railing posts and top rail.
        const railPoints = [];
        for (let k = 0; k <= segments; k++) {
          const u = k / segments;
          const along = -halfLen + u * br.length;
          const base = proj(sample(along, side * halfW, 0.9), 0, br.ele + 0.9);
          const top = proj(sample(along, side * halfW, 1.75), 0, br.ele + 1.75);
          if (!base || !top) { railPoints.push(null); continue; }
          ctx.strokeStyle = '#56616d';
          ctx.lineWidth = Math.max(1, 5 / Math.max(item.z, 1));
          ctx.beginPath();
          ctx.moveTo(base[0], base[1]);
          ctx.lineTo(top[0], top[1]);
          ctx.stroke();
          railPoints.push(top);
        }
        ctx.strokeStyle = '#7b8894';
        ctx.lineWidth = Math.max(1.2, 8 / Math.max(item.z, 1));
        ctx.beginPath();
        let railStarted = false;
        for (const rp of railPoints) {
          if (!rp) { railStarted = false; continue; }
          if (!railStarted) { ctx.moveTo(rp[0], rp[1]); railStarted = true; }
          else ctx.lineTo(rp[0], rp[1]);
        }
        ctx.stroke();
      }
      // End pylons.
      for (const along of [-halfLen, halfLen]) {
        for (const side of [-1, 1]) {
          drawBox3D(br.x + tx * along + nx * side * halfW,
            br.y + ty * along + ny * side * halfW,
            br.ele, 1.4, 1.4, 2.4, '#8b8173', '#6c6459', false);
        }
      }
      if (item.z < 130) {
        const center = proj(sample(0, 0, 1.8), 0, br.ele + 1.8);
        if (center) drawLabel(br.label, center[0], center[1] - 8, '#e5edf4', W);
      }
    }

    // City buildings, real OSM footprints and trees are drawn in one
    // far-to-near painter list, so a building actually occludes trees behind
    // it instead of trees floating on top of facades.
    const sceneItems = [];
    for (const b of route.cityBuildings) {
      const pt = toLocal(b.x, b.y, b.ele);
      if (pt.z > 1.5 && pt.z < MAX_DIST + 120) sceneItems.push({kind: 'box', b, z: pt.z});
    }
    if (route.osmBuildings && route.osmBuildings.length) {
      for (const b of route.osmBuildings) {
        const pt = toLocal(b.x, b.y, b.ele);
        if (pt.z > 1.5 && pt.z < MAX_DIST + 80) sceneItems.push({kind: 'osm', b, z: pt.z});
      }
    }
    for (const tree of route.trees) {
      const dx = tree.x - camX, dy = tree.y - camY;
      const lx = dx * rightX + dy * rightY;
      const z = dx * fwdX + dy * fwdY;
      if (z > 3.0 && z < MAX_DIST + 40) sceneItems.push({kind: 'tree', tree, lx, z});
    }
    sceneItems.sort((a, b) => b.z - a.z);
    for (const item of sceneItems) {
      if (item.kind === 'box') {
        const b = item.b;
        drawBox3D(b.x, b.y, b.ele, b.w, b.d, b.h, b.color, b.roof, true);
        continue;
      }
      if (item.kind === 'osm') {
        drawPolyBuilding(item.b);
        continue;
      }
      const tree = item.tree;
      const z = item.z;
      const scale = focal / z;
      const bx = W * 0.5 + item.lx * scale;
      const by = horizon - ((tree.ele - eyeY) * focal) / z;
      const topY = horizon - ((tree.ele + tree.height - eyeY) * focal) / z;
      const hPx = Math.max(2, by - topY);
      const trunkW = Math.max(1, 0.24 * scale);
      ctx.fillStyle = '#4a3525';
      ctx.fillRect(bx - trunkW / 2, by - hPx * 0.38, trunkW, hPx * 0.38);
      const radius = Math.max(2, tree.height * 0.28 * scale);
      ctx.fillStyle = tree.shade === 0 ? '#3f6e3c' : '#487a42';
      ctx.beginPath();
      ctx.arc(bx, by - hPx * 0.56, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = tree.shade === 0 ? '#4f8148' : '#5a8e50';
      ctx.beginPath();
      ctx.arc(bx - radius * 0.22, by - hPx * 0.64, radius * 0.68, 0, Math.PI * 2);
      ctx.fill();
    }

    const visibleLandmarks = [];
    for (const lm of route.landmarks) {
      const maxD = (lm.type === 'powerplant' || lm.type === 'pyramid' || lm.type === 'messe' || lm.type === 'monument') ? 20000 : MAX_DIST + 260;
      const base = toLocal(lm.x, lm.y, lm.ele);
      if (base.z <= 1.0 || base.z >= maxD) continue;
      const screen = proj(base, 0, lm.ele);
      if (!screen) continue;
      if (screen[0] < -W * 0.4 || screen[0] > W * 1.4 || screen[1] < -H * 0.5) continue;
      visibleLandmarks.push({lm, z: base.z, base, screen, maxD});
    }
    visibleLandmarks.sort((a, b) => b.z - a.z);
    for (const item of visibleLandmarks) {
      const lm = item.lm;
      const z = item.z;
      const bx = item.screen[0];
      const by = item.screen[1];
      if (lm.type === 'pier') {
        drawBox3D(lm.x, lm.y, lm.ele, lm.w, lm.d, 3.2, lm.color, lm.roof, false);
        const deck = proj(toLocal(lm.x, lm.y, lm.ele + 3.4), 0, lm.ele + 3.4);
        if (deck) drawLabel('Pier 1', deck[0], deck[1] - 6, '#f6d7b0', W);
      } else if (lm.type === 'tower') {
        drawBox3D(lm.x, lm.y, lm.ele, 7, 7, 21, lm.color, lm.roof, false);
        drawBox3D(lm.x, lm.y, lm.ele + 19, 13, 13, 3.2, '#8b6a48', '#5d4630', false);
        drawBox3D(lm.x, lm.y, lm.ele + 22.2, 2.2, 2.2, lm.h - 22.2, '#6b6f75', null, false);
        const top = proj(toLocal(lm.x, lm.y, lm.ele + lm.h), 0, lm.ele + lm.h);
        if (top) drawLabel('Aussichtsturm', top[0], top[1] - 6, '#f6d7b0', W);
      } else if (lm.type === 'pyramid') {
        const hw = lm.w / 2, hd = lm.d / 2;
        const ptsBase = [
          {x: lm.x - hw, y: lm.y - hd}, {x: lm.x + hw, y: lm.y - hd},
          {x: lm.x + hw, y: lm.y + hd}, {x: lm.x - hw, y: lm.y + hd}
        ];
        const baseProj = ptsBase.map(c => proj(toLocal(c.x, c.y, lm.ele), 0, lm.ele));
        const apex = proj(toLocal(lm.x, lm.y, lm.ele + lm.h), 0, lm.ele + lm.h);
        if (apex && baseProj.every(Boolean)) {
          const faces = [];
          for (let i = 0; i < 4; i++) {
            const j = (i + 1) % 4;
            const mx = (ptsBase[i].x + ptsBase[j].x) / 2;
            const my = (ptsBase[i].y + ptsBase[j].y) / 2;
            const edgeX = ptsBase[j].x - ptsBase[i].x, edgeY = ptsBase[j].y - ptsBase[i].y;
            const len = Math.hypot(edgeX, edgeY) || 1;
            const nx = edgeY / len, ny = -edgeX / len;
            if ((camX - mx) * nx + (camY - my) * ny <= 0) continue;
            const zAvg = (toLocal(mx, my, lm.ele).z + toLocal(lm.x, lm.y, lm.ele + lm.h).z) / 2;
            faces.push({i, j, z: zAvg, factor: 0.82 + 0.18 * Math.abs(nx * 0.4 + ny * 0.6)});
          }
          faces.sort((a, b) => b.z - a.z);
          for (const f of faces) {
            ctx.beginPath();
            ctx.moveTo(baseProj[f.i][0], baseProj[f.i][1]);
            ctx.lineTo(baseProj[f.j][0], baseProj[f.j][1]);
            ctx.lineTo(apex[0], apex[1]);
            ctx.closePath();
            ctx.fillStyle = shadeHex(lm.color, f.factor);
            ctx.fill();
          }
          if (z < 15000) drawLabel('Belantis-Pyramide', apex[0], apex[1] - 7, '#f4dfb0', W);
        }
      } else if (lm.type === 'powerplant') {
        const topPt = toLocal(lm.x, lm.y, lm.ele + lm.h);
        const top = proj(topPt, 0, lm.ele + lm.h);
        if (top) {
          const baseY = by;
          const scale = focal / z;
          const towerW = Math.max(8, lm.w * scale * 0.42);
          const towerH = Math.max(12, lm.h * scale);
          const cx = bx;
          ctx.fillStyle = shadeHex(lm.color, 0.92);
          ctx.beginPath();
          ctx.moveTo(cx - towerW * 0.78, baseY);
          ctx.quadraticCurveTo(cx - towerW * 0.48, baseY - towerH * 0.55, cx - towerW * 0.36, top[1]);
          ctx.lineTo(cx + towerW * 0.36, top[1]);
          ctx.quadraticCurveTo(cx + towerW * 0.48, baseY - towerH * 0.55, cx + towerW * 0.78, baseY);
          ctx.closePath();
          ctx.fill();
          const stackX = cx + towerW * 1.25;
          ctx.fillStyle = '#9aa4ac';
          ctx.fillRect(stackX - towerW * 0.09, baseY - towerH * 1.15, towerW * 0.18, towerH * 1.15);
          ctx.fillStyle = 'rgba(240,244,248,0.36)';
          ctx.beginPath();
          ctx.arc(stackX + towerW * 0.55, baseY - towerH * 1.3, towerW * 0.42, 0, Math.PI * 2);
          ctx.arc(stackX - towerW * 0.35, baseY - towerH * 1.42, towerW * 0.3, 0, Math.PI * 2);
          ctx.fill();
          if (z < 12000) drawLabel('Kraftwerk Lippendorf', cx, top[1] - 8, '#e5edf4', W);
        }
      } else if (lm.type === 'monument') {
        drawBox3D(lm.x, lm.y, lm.ele, lm.w, lm.d, lm.h * 0.16, lm.color, lm.roof, false);
        drawBox3D(lm.x, lm.y, lm.ele + lm.h * 0.16, lm.w * 0.72, lm.d * 0.72, lm.h * 0.42, '#989288', '#777166', false);
        drawBox3D(lm.x, lm.y, lm.ele + lm.h * 0.58, lm.w * 0.42, lm.d * 0.42, lm.h * 0.28, '#a29b90', '#817a70', false);
        const dome = proj(toLocal(lm.x, lm.y, lm.ele + lm.h), 0, lm.ele + lm.h);
        const top = proj(toLocal(lm.x, lm.y, lm.ele + lm.h * 0.86), 0, lm.ele + lm.h * 0.86);
        if (dome && top) {
          const scale = focal / z;
          const r = Math.max(5, lm.w * scale * 0.18);
          ctx.fillStyle = '#8c867d';
          ctx.beginPath();
          ctx.arc(dome[0], dome[1], r, 0, Math.PI * 2);
          ctx.fill();
          if (z < 16000) drawLabel('Völkerschlachtdenkmal', dome[0], dome[1] - r - 7, '#f4e7c8', W);
        }
      } else if (lm.type === 'messe') {
        drawBox3D(lm.x, lm.y, lm.ele, lm.w, lm.d, lm.h * 0.55, lm.color, lm.roof, false);
        const top = proj(toLocal(lm.x, lm.y, lm.ele + lm.h), 0, lm.ele + lm.h);
        const baseP = proj(toLocal(lm.x, lm.y, lm.ele + lm.h * 0.55), 0, lm.ele + lm.h * 0.55);
        if (top && baseP) {
          const scale = focal / z;
          const mW = Math.max(10, lm.w * scale * 0.42);
          const mH = Math.max(8, lm.h * 0.45 * scale);
          ctx.strokeStyle = '#f4f7fb';
          ctx.lineWidth = Math.max(2, mW * 0.18);
          ctx.lineJoin = 'miter';
          ctx.beginPath();
          ctx.moveTo(top[0] - mW * 0.6, top[1] + mH);
          ctx.lineTo(top[0] - mW * 0.6, top[1]);
          ctx.lineTo(top[0], top[1] + mH * 0.58);
          ctx.lineTo(top[0] + mW * 0.6, top[1]);
          ctx.lineTo(top[0] + mW * 0.6, top[1] + mH);
          ctx.stroke();
          if (z < 16000) drawLabel('Messe-M', top[0], top[1] - 10, '#f4f7fb', W);
        }
      } else {
        drawBox3D(lm.x, lm.y, lm.ele, lm.w, lm.d, lm.h, lm.color, lm.roof || '#7b4b3a', true);
        const top = proj(toLocal(lm.x, lm.y, lm.ele + lm.h), 0, lm.ele + lm.h);
        if (top) drawLabel(lm.label, top[0], top[1] - 6, '#f6d7b0', W);
      }
    }

    // City traffic: cars, trams, buses, pedestrians, traffic lights.
    const ambientItems = [];
    const routeTotal = route.lengthM;
    for (const a of route.ambient) {
      let sPos = (a.s0 + a.dir * a.speed * ambientClock) % routeTotal;
      if (sPos < 0) sPos += routeTotal;
      const pos = routeAt(sPos);
      if (!pos) continue;
      const wx = pos.x + Math.sin(pos.heading) * a.lateral;
      const wy = pos.y - Math.cos(pos.heading) * a.lateral;
      const ele = route.terrainHeight ? route.terrainHeight(wx, wy) : pos.ele;
      const pt = toLocal(wx, wy, ele);
      if (pt.z <= 1.0 || pt.z >= MAX_DIST + 60) continue;
      const screen = proj(pt, 0, ele);
      if (!screen) continue;
      const margin = 60;
      if (screen[0] < -margin || screen[0] > W + margin || screen[1] < -margin || screen[1] > H + margin) continue;
      ambientItems.push({kind: a.kind, a, s: sPos, x: screen[0], y: screen[1], z: pt.z, pos});
    }
    for (const tl of route.trafficLights) {
      const basePt = toLocal(tl.x, tl.y, tl.ele);
      if (basePt.z <= 1.0 || basePt.z >= MAX_DIST + 40) continue;
      const base = proj(basePt, 0, tl.ele);
      const top = proj(toLocal(tl.x, tl.y, tl.ele + tl.height), 0, tl.ele + tl.height);
      if (!base || !top) continue;
      if (base[0] < -30 || base[0] > W + 30 || base[1] < -30 || base[1] > H + 30) continue;
      ambientItems.push({kind: 'light', tl, x: base[0], y: base[1], topX: top[0], topY: top[1], z: basePt.z});
    }
    ambientItems.sort((a, b) => b.z - a.z);
    for (const item of ambientItems) {
      if (item.kind === 'light') {
        const tl = item.tl;
        ctx.strokeStyle = '#4a5560';
        ctx.lineWidth = Math.max(1.5, 8 / item.z);
        ctx.beginPath();
        ctx.moveTo(item.x, item.y);
        ctx.lineTo(item.topX, item.topY + 8);
        ctx.stroke();
        const phase = ((ambientClock + tl.phase) % 6.6 + 6.6) % 6.6;
        const active = phase < 3.0 ? 2 : (phase < 3.8 ? 1 : 0);
        const colors = ['#ef4444', '#facc15', '#22c55e'];
        const r = clamp(11 / Math.sqrt(item.z), 2.2, 6);
        ctx.fillStyle = '#11151b';
        ctx.beginPath();
        ctx.roundRect(item.topX - r * 1.25, item.topY, r * 2.5, r * 6.2, r);
        ctx.fill();
        for (let k = 0; k < 3; k++) {
          ctx.beginPath();
          ctx.arc(item.topX, item.topY + r * (1.2 + k * 1.9), r * 0.72, 0, Math.PI * 2);
          ctx.fillStyle = k === active ? colors[k] : 'rgba(70,80,90,0.7)';
          ctx.fill();
        }
        continue;
      }
      const a = item.a;
      const scale = Math.max(2.2, focal / item.z);
      const sx = item.x, sy = item.y;
      if (item.kind === 'pedestrian') {
        const h = a.height * scale;
        const step = Math.sin(ambientClock * 5.2 + a.seed * 1.7) * 0.18;
        ctx.fillStyle = 'rgba(10,14,18,0.25)';
        ctx.beginPath();
        ctx.ellipse(sx, sy, Math.max(3, 0.34 * scale), Math.max(1.2, 0.1 * scale), 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = a.pants;
        ctx.lineWidth = Math.max(1.6, 0.14 * scale);
        ctx.beginPath();
        ctx.moveTo(sx, sy - h * 0.45);
        ctx.lineTo(sx - h * 0.1 + step * h * 0.25, sy);
        ctx.moveTo(sx, sy - h * 0.45);
        ctx.lineTo(sx + h * 0.1 - step * h * 0.25, sy);
        ctx.stroke();
        ctx.fillStyle = a.color;
        ctx.fillRect(sx - h * 0.12, sy - h * 0.82, h * 0.24, h * 0.38);
        ctx.fillStyle = '#e8c4a0';
        ctx.beginPath();
        ctx.arc(sx, sy - h * 0.9, Math.max(1.8, h * 0.09), 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      if (item.kind === 'car') {
        const w = Math.max(9, 1.85 * scale);
        const h = Math.max(6, a.height * scale);
        ctx.fillStyle = 'rgba(10,14,18,0.28)';
        ctx.beginPath();
        ctx.ellipse(sx, sy, w * 0.58, Math.max(1.5, w * 0.16), 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = '#15181d';
        ctx.fillRect(sx - w * 0.5, sy - h * 0.18, w * 0.18, h * 0.2);
        ctx.fillRect(sx + w * 0.32, sy - h * 0.18, w * 0.18, h * 0.2);
        ctx.fillStyle = a.color;
        ctx.beginPath();
        ctx.roundRect(sx - w * 0.5, sy - h * 0.72, w, h * 0.62, w * 0.16);
        ctx.fill();
        ctx.fillStyle = 'rgba(180,220,245,0.75)';
        ctx.beginPath();
        ctx.roundRect(sx - w * 0.32, sy - h, w * 0.64, h * 0.34, w * 0.12);
        ctx.fill();
        ctx.fillStyle = a.dir > 0 ? 'rgba(255,240,190,0.9)' : 'rgba(220,60,50,0.9)';
        ctx.fillRect(sx - w * 0.42, sy - h * 0.4, w * 0.12, h * 0.12);
        ctx.fillRect(sx + w * 0.3, sy - h * 0.4, w * 0.12, h * 0.12);
        continue;
      }
      // tram and bus
      const w = Math.max(12, 2.45 * scale);
      const h = Math.max(10, a.height * scale);
      const lengthExtra = item.kind === 'tram' ? 1.35 : 1.05;
      ctx.fillStyle = 'rgba(10,14,18,0.28)';
      ctx.beginPath();
      ctx.ellipse(sx, sy, w * 0.62, Math.max(1.8, w * 0.14), 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#15181d';
      ctx.fillRect(sx - w * 0.42, sy - h * 0.16, w * 0.16, h * 0.18);
      ctx.fillRect(sx + w * 0.26, sy - h * 0.16, w * 0.16, h * 0.18);
      ctx.fillStyle = a.color;
      ctx.beginPath();
      ctx.roundRect(sx - w * 0.56, sy - h, w * lengthExtra, h * 0.92, w * 0.1);
      ctx.fill();
      const cols = item.kind === 'tram' ? 5 : 4;
      const bodyW = w * lengthExtra;
      for (let c = 0; c < cols; c++) {
        const winX = sx - w * 0.56 + bodyW * (0.08 + c * 0.19);
        ctx.fillStyle = 'rgba(190,225,248,0.78)';
        ctx.fillRect(winX, sy - h * 0.78, bodyW * 0.13, h * 0.34);
      }
      ctx.fillStyle = 'rgba(20,24,30,0.5)';
      ctx.fillRect(sx - w * 0.56, sy - h * 0.34, bodyW, h * 0.07);
      if (item.kind === 'tram') {
        ctx.strokeStyle = '#4b5563';
        ctx.lineWidth = Math.max(1.2, 0.04 * scale);
        ctx.beginPath();
        ctx.moveTo(sx, sy - h);
        ctx.lineTo(sx, sy - h * 1.35);
        ctx.lineTo(sx + w * 0.8, sy - h * 1.22);
        ctx.stroke();
      }
    }

    // Other riders: AI opponents from recorded GPX laps and, in two-player mode,
    // the other human player. Draw them far-to-near as perspective billboards.
    const riders = [];
    if (twoPlayer && sim && sim2) {
      const other = target === sim ? sim2 : sim;
      const otherBikeKey = other === sim ? bikeKey : bike2Key;
      const label = other === sim ? 'P1' : 'P2';
      const pos = routeAt(other.s);
      const wx = pos.x + Math.sin(pos.heading) * other.lateral;
      const wy = pos.y - Math.cos(pos.heading) * other.lateral;
      riders.push({
        pt: toLocal(wx, wy, pos.ele), pos, label,
        color: BIKE_COLORS[otherBikeKey] || '#b388ff',
        isHuman: true, distance: other.s - target.s
      });
    }
    for (const ai of aiOpponents) {
      const s = aiPositionAt(ai, raceClock);
      const pos = routeAt(s);
      if (!pos) continue;
      const wx = pos.x + Math.sin(pos.heading) * ai.lateral;
      const wy = pos.y - Math.cos(pos.heading) * ai.lateral;
      riders.push({
        pt: toLocal(wx, wy, pos.ele), pos, color: ai.color,
        isHuman: false, distance: s - target.s
      });
    }
    const visibleRiders = [];
    let otherHumanVisible = false;
    const riderMargin = 40;
    for (const rider of riders) {
      const pt = rider.pt;
      if (pt.z <= 1.2 || pt.z >= MAX_DIST + 30) continue;
      const screen = proj(pt, 0, rider.pos.ele);
      if (!screen) continue;
      const sx = screen[0], sy = screen[1];
      if (sx < -riderMargin || sx > W + riderMargin || sy < -riderMargin || sy > H + riderMargin) continue;
      if (rider.isHuman) otherHumanVisible = true;
      visibleRiders.push({rider, sx, sy, z: pt.z});
    }
    visibleRiders.sort((a, b) => b.z - a.z);
    for (const item of visibleRiders) {
      const rider = item.rider;
      const z = item.z;
      const sx = item.sx, sy = item.sy;
      const scale = focal / z;
      const bikeHeight = Math.max(10, 1.65 * scale);
      const bikeWidth = Math.max(5, 0.62 * scale);
      ctx.fillStyle = 'rgba(10,14,18,0.28)';
      ctx.beginPath();
      ctx.ellipse(sx, sy, bikeWidth * 0.9, bikeWidth * 0.24, 0, 0, Math.PI * 2);
      ctx.fill();
      const wheelR = Math.max(2, 0.34 * scale);
      ctx.strokeStyle = '#161a20';
      ctx.lineWidth = Math.max(1.2, 0.06 * scale);
      ctx.beginPath();
      ctx.arc(sx - bikeWidth * 0.55, sy - wheelR * 0.6, wheelR, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(sx + bikeWidth * 0.55, sy - wheelR * 0.6, wheelR, 0, Math.PI * 2);
      ctx.stroke();
      ctx.strokeStyle = rider.color;
      ctx.lineWidth = Math.max(1.5, 0.09 * scale);
      ctx.beginPath();
      ctx.moveTo(sx - bikeWidth * 0.55, sy - wheelR * 0.6);
      ctx.lineTo(sx, sy - wheelR * 1.5);
      ctx.lineTo(sx + bikeWidth * 0.55, sy - wheelR * 0.6);
      ctx.stroke();
      ctx.fillStyle = rider.color;
      ctx.beginPath();
      ctx.ellipse(sx, sy - bikeHeight * 0.62, Math.max(2.2, bikeWidth * 0.36),
        Math.max(3, bikeHeight * 0.2), 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = rider.isHuman ? '#f5e6cc' : '#e0c6a4';
      ctx.beginPath();
      ctx.arc(sx, sy - bikeHeight * 0.86, Math.max(1.8, bikeWidth * 0.26), 0, Math.PI * 2);
      ctx.fill();
      if (rider.isHuman) {
        const labelText = rider.label + ' · ' + fmt1(Math.abs(rider.distance) / 1000) + ' km';
        ctx.font = '600 11px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif';
        const textW = ctx.measureText(labelText).width;
        const boxX = clamp(sx - textW / 2 - 5, 4, W - textW - 14);
        const boxY = Math.max(6, sy - bikeHeight - 22);
        ctx.fillStyle = 'rgba(11,17,27,0.78)';
        ctx.beginPath();
        ctx.roundRect(boxX, boxY, textW + 10, 18, 6);
        ctx.fill();
        ctx.fillStyle = rider.color;
        ctx.fillText(labelText, boxX + 5, boxY + 13);
      }
    }
    if (twoPlayer && sim && sim2 && !otherHumanVisible) {
      const other = target === sim ? sim2 : sim;
      const otherBikeKey = other === sim ? bikeKey : bike2Key;
      const label = other === sim ? 'P1' : 'P2';
      const color = BIKE_COLORS[otherBikeKey] || '#b388ff';
      const diff = other.s - target.s;
      const text = label + ' ' + (diff >= 0 ? 'voraus ' : 'hinter dir ') +
        fmt1(Math.abs(diff) / 1000) + ' km';
      ctx.font = '600 12px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif';
      const tw = ctx.measureText(text).width;
      const bx = clamp(W * 0.5 - tw / 2 - 8, 4, W - tw - 20);
      const by = 14;
      ctx.fillStyle = 'rgba(11,17,27,0.8)';
      ctx.beginPath();
      ctx.roundRect(bx, by, tw + 16, 22, 8);
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.fillText(text, bx + 8, by + 15);
    }

    // Handlebars / cockpit in first-person perspective, shifted by lean.
    if (target.crashed > 0) {
      ctx.save();
      ctx.fillStyle = 'rgba(70,12,12,' + (0.28 + 0.18 * Math.min(1, target.crashFlash || 0)).toFixed(3) + ')';
      ctx.fillRect(0, 0, W, H);
      const cx = W * 0.5, cy = H * 0.74;
      ctx.strokeStyle = '#1f242c';
      ctx.lineWidth = Math.max(5, H * 0.012);
      ctx.beginPath();
      ctx.arc(cx - W * 0.055, cy, W * 0.038, 0, Math.PI * 2);
      ctx.moveTo(cx + W * 0.13, cy);
      ctx.arc(cx + W * 0.095, cy, W * 0.035, 0, Math.PI * 2);
      ctx.stroke();
      ctx.strokeStyle = '#b388ff';
      ctx.lineWidth = Math.max(3, H * 0.007);
      ctx.beginPath();
      ctx.moveTo(cx - W * 0.055, cy);
      ctx.lineTo(cx + W * 0.015, cy - H * 0.075);
      ctx.lineTo(cx + W * 0.095, cy);
      ctx.stroke();
      ctx.fillStyle = 'rgba(11,17,27,0.8)';
      ctx.beginPath();
      ctx.roundRect(W * 0.5 - 112, H * 0.16, 224, 30, 9);
      ctx.fill();
      ctx.fillStyle = '#ffd6d6';
      ctx.font = '600 14px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Sturz! Steige gleich wieder auf …', W * 0.5, H * 0.16 + 20);
      ctx.textAlign = 'left';
      ctx.restore();
    } else if (target.inWater || target.climbing > 0) {
      ctx.save();
      const waterTop = H * 0.5;
      const wg = ctx.createLinearGradient(0, waterTop, 0, H);
      wg.addColorStop(0, 'rgba(42,104,138,0.34)');
      wg.addColorStop(1, 'rgba(14,52,78,0.9)');
      ctx.fillStyle = wg;
      ctx.fillRect(0, waterTop, W, H - waterTop);
      ctx.strokeStyle = 'rgba(210,236,252,0.35)';
      ctx.lineWidth = 1.4;
      for (let i = 0; i < 6; i++) {
        const yy = H * (0.56 + i * 0.068);
        ctx.beginPath();
        for (let xx = 0; xx <= W; xx += 16) {
          const y2 = yy + Math.sin(xx * 0.045 + target.swimStroke * 1.8 + i * 1.3) * 3.2;
          if (xx === 0) ctx.moveTo(xx, y2);
          else ctx.lineTo(xx, y2);
        }
        ctx.stroke();
      }
      if (target.climbing > 0) {
        const grip = clamp(1 - target.climbing / SWIM_CLIMB_TIME, 0, 1);
        ctx.fillStyle = 'rgba(140,110,80,0.85)';
        ctx.fillRect(W * 0.32, H * 0.64, W * 0.36, H * 0.035);
        ctx.fillStyle = '#e8c9a4';
        ctx.beginPath();
        ctx.roundRect(W * 0.42, H * 0.6 - grip * H * 0.03, W * 0.06, H * 0.07, 6);
        ctx.fill();
        ctx.beginPath();
        ctx.roundRect(W * 0.52, H * 0.6 - grip * H * 0.03, W * 0.06, H * 0.07, 6);
        ctx.fill();
      } else {
        const cx = W * 0.5, cy = H * 0.79;
        const stroke = Math.sin(target.swimStroke * 2.2);
        for (const side of [-1, 1]) {
          const armAng = stroke * side * 0.75;
          ctx.save();
          ctx.translate(cx + side * W * 0.14, cy);
          ctx.rotate(armAng * 0.65);
          ctx.fillStyle = '#e8c9a4';
          ctx.beginPath();
          ctx.roundRect(-W * 0.022, -H * 0.18, W * 0.044, H * 0.2, 8);
          ctx.fill();
          ctx.fillStyle = '#1f6f9a';
          ctx.fillRect(-W * 0.024, -H * 0.02, W * 0.048, H * 0.11);
          ctx.restore();
        }
        if (target.splash > 0) {
          ctx.fillStyle = 'rgba(235,247,255,' + (0.5 * Math.min(1, target.splash)).toFixed(3) + ')';
          for (let k = 0; k < 7; k++) {
            const ang = k * 0.9 + target.swimStroke;
            const rad = (18 + k * 8) * Math.min(1, target.splash + 0.2);
            ctx.beginPath();
            ctx.arc(cx + Math.cos(ang) * rad, H * 0.66 + Math.sin(ang) * rad * 0.3, 3 + k % 3, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      }
      ctx.restore();
    } else {
    const hbY = H * 0.91;
    const hbX = W * 0.5 - (target.lean || 0) * W * 0.05;
    ctx.save();
    ctx.translate(hbX, hbY);
    ctx.rotate((target.lean || 0) * 0.35);
    ctx.translate(-hbX, -hbY);
    ctx.strokeStyle = '#1b1f26';
    ctx.lineWidth = Math.max(8, H * 0.025);
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(hbX - W * 0.18, hbY + H * 0.035);
    ctx.quadraticCurveTo(hbX, hbY - H * 0.015, hbX + W * 0.18, hbY + H * 0.035);
    ctx.stroke();
    ctx.strokeStyle = '#2b313b';
    ctx.lineWidth = Math.max(6, H * 0.018);
    ctx.beginPath();
    ctx.moveTo(hbX, H + 10);
    ctx.lineTo(hbX, hbY - H * 0.005);
    ctx.stroke();
    ctx.fillStyle = '#11151b';
    ctx.beginPath();
    ctx.ellipse(hbX, hbY - H * 0.015, W * 0.025, H * 0.015, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    }

    // Mini map in the lower right corner.
    drawMinimap(W, H, player, target);
    ctx.restore();
  }

  function render() {
    ctx.clearRect(0, 0, camera.W, camera.H);
    if (satelliteReady && gl) {
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      if (twoPlayer) {
        const half = Math.round(camera.W / 2);
        renderGroundViewport(0, half, camera.H, sim);
        renderGroundViewport(half, camera.W - half, camera.H, sim2);
      } else {
        renderGroundViewport(0, camera.W, camera.H, sim);
      }
    }
    if (twoPlayer) {
      const half = Math.round(camera.W / 2);
      renderScene(0, half, camera.H, sim);
      renderScene(half, camera.W - half, camera.H, sim2);
      ctx.save();
      ctx.strokeStyle = 'rgba(248,250,252,0.9)';
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(half, 0);
      ctx.lineTo(half, camera.H);
      ctx.stroke();
      ctx.restore();
    } else {
      renderScene(0, camera.W, camera.H, sim);
    }
  }

  function drawMinimap(W, H, player, target) {
    if (!route) return;
    const size = clamp(W * 0.16, 112, 170);
    const pad = 12;
    const left = W - size - pad;
    const top = H - size - pad;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const p of route.dense) {
      minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
      minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
    }
    const scale = (size - 18) / Math.max(maxX - minX, maxY - minY, 1);
    const ox = left + (size - (maxX - minX) * scale) / 2;
    const oy = top + (size - (maxY - minY) * scale) / 2;
    function mx(x) { return ox + (x - minX) * scale; }
    function my(y) { return oy + (maxY - y) * scale; }
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(left, top, size, size, 12);
    ctx.fillStyle = 'rgba(9,14,24,0.66)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,0.22)';
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.beginPath();
    route.dense.forEach((p, idx) => {
      if (idx === 0) ctx.moveTo(mx(p.x), my(p.y));
      else ctx.lineTo(mx(p.x), my(p.y));
    });
    if (route.hasLake) {
      ctx.closePath();
      ctx.fillStyle = 'rgba(47,102,144,0.55)';
      ctx.fill();
    }
    ctx.strokeStyle = 'rgba(226,235,246,0.85)';
    ctx.lineWidth = 2;
    ctx.stroke();
    for (const ai of aiOpponents) {
      const s = aiPositionAt(ai, raceClock);
      const pos = routeAt(s);
      if (!pos) continue;
      const ax = mx(pos.x + Math.sin(pos.heading) * ai.lateral);
      const ay = my(pos.y - Math.cos(pos.heading) * ai.lateral);
      ctx.beginPath();
      ctx.arc(ax, ay, 2.6, 0, Math.PI * 2);
      ctx.fillStyle = ai.color;
      ctx.fill();
    }
    if (twoPlayer && sim && sim2) {
      const other = target === sim ? sim2 : sim;
      const otherBikeKey = other === sim ? bikeKey : bike2Key;
      const pos = routeAt(other.s);
      if (pos) {
        const oxp = mx(pos.x + Math.sin(pos.heading) * other.lateral);
        const oyp = my(pos.y - Math.cos(pos.heading) * other.lateral);
        ctx.beginPath();
        ctx.arc(oxp, oyp, 4, 0, Math.PI * 2);
        ctx.fillStyle = BIKE_COLORS[otherBikeKey] || '#b388ff';
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = '#fff';
        ctx.stroke();
      }
    }
    for (const br of route.bridges) {
      ctx.beginPath();
      ctx.arc(mx(br.x), my(br.y), 2.8, 0, Math.PI * 2);
      ctx.fillStyle = '#cbd5e1';
      ctx.fill();
    }
    for (const lm of route.landmarks) {
      ctx.beginPath();
      ctx.arc(mx(lm.x), my(lm.y), lm.type === 'pier' || lm.type === 'tower' ? 3.0 : 4.0, 0, Math.PI * 2);
      ctx.fillStyle = lm.type === 'powerplant' ? '#cbd5e1' : '#d6b77a';
      ctx.fill();
    }
    const totalAmb = route.lengthM;
    for (const a of route.ambient) {
      let sPos = (a.s0 + a.dir * a.speed * ambientClock) % totalAmb;
      if (sPos < 0) sPos += totalAmb;
      const pos = routeAt(sPos);
      if (!pos) continue;
      const ax = mx(pos.x + Math.sin(pos.heading) * a.lateral);
      const ay = my(pos.y - Math.cos(pos.heading) * a.lateral);
      ctx.beginPath();
      const r = a.kind === 'pedestrian' ? 1.6 : (a.kind === 'car' ? 2.3 : 3.0);
      ctx.arc(ax, ay, r, 0, Math.PI * 2);
      ctx.fillStyle = a.kind === 'pedestrian' ? '#f8fafc' : a.color;
      ctx.fill();
    }
    for (const tl of route.trafficLights) {
      const phase = ((ambientClock + tl.phase) % 6.6 + 6.6) % 6.6;
      const active = phase < 3.0 ? 2 : (phase < 3.8 ? 1 : 0);
      ctx.beginPath();
      ctx.arc(mx(tl.x), my(tl.y), 2.0, 0, Math.PI * 2);
      ctx.fillStyle = ['#ef4444', '#facc15', '#22c55e'][active];
      ctx.fill();
    }
    const px = mx(player.x + Math.sin(player.heading) * target.lateral);
    const py = my(player.y - Math.cos(player.heading) * target.lateral);
    ctx.beginPath();
    ctx.arc(px, py, 5, 0, Math.PI * 2);
    ctx.fillStyle = target.inWater ? '#38bdf8' : (BIKE_COLORS[target.bikeKey] || '#b388ff');
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = '#fff';
    ctx.stroke();
    ctx.restore();
  }

  function updatePlayerHud(refs, target, playerNumber) {
    if (!refs || !target || !route) return;
    const currentPos = routeAt(Math.min(target.s, route.lengthM));
    if (refs.street) refs.street.textContent = (currentPos && currentPos.street) || 'Unbenannt';
    if (refs.time) refs.time.textContent = formatTime(target.elapsed);
    if (refs.dist) refs.dist.textContent = fmt2(Math.min(target.s, route.lengthM) / 1000) + ' / ' + fmt2(route.lengthM / 1000) + ' km';
    if (refs.speed) refs.speed.textContent = fmt1(target.speed * 3.6) + ' km/h';
    if (refs.power) refs.power.textContent = Math.round(target.actualPower) + ' W';
    if (refs.target) refs.target.textContent = Math.round(target.powerTarget) + ' W';
    if (refs.lean) refs.lean.textContent = Math.round(target.lean * 180 / Math.PI) + '°';
    if (refs.wbal) refs.wbal.textContent = fmt1(target.wPrime / 1000) + ' / ' + fmt1(W_MAX / 1000) + ' kJ';
    const frac = clamp(target.wPrime / W_MAX, 0, 1);
    if (refs.bar) {
      refs.bar.style.width = (frac * 100).toFixed(1) + '%';
      refs.bar.style.background = frac < 0.2
        ? 'linear-gradient(90deg,#d64545,#ff7b7b)'
        : frac < 0.45
          ? 'linear-gradient(90deg,#c8962e,#f2c14e)'
          : 'linear-gradient(90deg,#37b26c,#7ce39e)';
    }
    if (refs.hint) {
      const offRoad = Math.abs(target.lateral) > ROAD_HALF;
      if (target.finished) {
        refs.hint.textContent = twoPlayer
          ? 'Ziel! ' + formatTime(target.finishTime || target.elapsed) + ' – warte auf den anderen Spieler'
          : GAME_CONFIG.finishedHint;
      } else if (target.crashed > 0) {
        refs.hint.textContent = 'Sturz! Du bist vom Rad gefallen – steige gleich wieder auf …';
      } else if (target.climbing > 0) {
        refs.hint.textContent = 'Klettere aus dem See zurück auf die Straße …';
      } else if (target.inWater) {
        refs.hint.textContent = 'Im See! Schwimmen: ←/→ ans Ufer, ↑ vorwärts, ↓ zurück – dann hochklettern';
      } else if (target.skid > 0.03) {
        refs.hint.textContent = 'Ausrutschen! Grip-Limit erreicht – ' +
          (offRoad ? 'im Gras rutscht das Rad noch früher' : 'Tempo rausnehmen oder sanfter lenken');
      } else if (target.bonked) {
        refs.hint.textContent = 'Bonk! Reserve leer – locker unter 200 W treten, um sie wieder aufzufüllen';
      } else if (offRoad) {
        refs.hint.textContent = 'Im Gras! Zurück auf die Straße lenken – weicher Untergrund kostet Tempo';
      } else if (target.actualPower > CP) {
        refs.hint.textContent = 'Über 200 W: Reserve leert sich – Tempo einteilen!';
      } else if (target.wPrime < W_MAX * 0.98) {
        refs.hint.textContent = 'Unter 200 W: Reserve erholt sich wieder';
      } else {
        refs.hint.textContent = playerNumber === 2
          ? 'Nummernblock: 8 treten · 5 bremsen · 2 Leistung runter · 4/6 lenken'
          : '↑ treten · ↓ bremsen · ←/→ lenken · unter 200 W bleibt die Reserve voll';
      }
    }
  }
  function updateHud() {
    if (!route) return;
    if (hudP2) hudP2.classList.toggle('hidden', !twoPlayer);
    updatePlayerHud(hudRefs1, sim, 1);
    if (twoPlayer) updatePlayerHud(hudRefs2, sim2, 2);
  }

  function frame(timestamp) {
    if (!lastFrame) lastFrame = timestamp;
    const dt = Math.min(0.05, Math.max(0, (timestamp - lastFrame) / 1000));
    lastFrame = timestamp;
    ambientClock += dt;
    if (state === 'running') update(dt);
    render();
    updateHud();
    window.requestAnimationFrame(frame);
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
  function updateFullscreenLabel() {
    if (fullscreenButton) {
      fullscreenButton.textContent = document.fullscreenElement === panel
        ? '⛶ Vollbild beenden' : '⛶ Vollbild';
    }
    window.setTimeout(resizeCanvas, 80);
  }

  window.addEventListener('keydown', keyDown);
  window.addEventListener('keyup', keyUp);
  window.addEventListener('blur', () => { for (const key in keys) keys[key] = false; });
  window.addEventListener('resize', resizeCanvas);
  document.addEventListener('fullscreenchange', updateFullscreenLabel);
  if (startButton) startButton.addEventListener('click', startRace);
  if (overlayStart) overlayStart.addEventListener('click', startRace);
  if (resetButton) resetButton.addEventListener('click', () => {
    if (!route) return;
    state = 'idle';
    resetSim();
    startRace();
  });
  if (fullscreenButton) fullscreenButton.addEventListener('click', toggleFullscreen);
  function restartOnChange() {
    if (route) {
      state = 'idle';
      resetSim();
      startRace();
    }
  }
  if (modeSelect) modeSelect.addEventListener('change', restartOnChange);
  if (bikeSelect) bikeSelect.addEventListener('change', restartOnChange);
  if (bike2Select) bike2Select.addEventListener('change', restartOnChange);

  resizeCanvas();
  fetch(GAME_CONFIG.dataUrl)
    .then(response => {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then(data => {
      route = buildRoute(data);
      if (!route) throw new Error('keine Streckenpunkte');
      resetSim();
      state = 'idle';
      initSatellite();
      loadAiOpponents();
      if (statusEl) {
        statusEl.textContent = data.name + ' · ' + fmt2(route.lengthM / 1000) +
          ' km · Pfeiltasten (bzw. Nummernblock in Zweispieler) · mit Enter oder ↑ starten';
      }
      showOverlay(
        GAME_CONFIG.startTitle,
        GAME_CONFIG.startText,
        '▶ Rennen starten'
      );
    })
    .catch(error => {
      state = 'error';
      if (statusEl) statusEl.textContent = 'Spieldaten konnten nicht geladen werden: ' + error.message;
      showOverlay('Spieldaten nicht verfügbar', 'Die Streckendaten ' + GAME_CONFIG.dataUrl + ' konnten nicht geladen werden.', 'Erneut versuchen');
    });
  window.requestAnimationFrame(frame);
})();
</script>
</body>
</html>
"""
    formatted = {
        name: value.format(km=km_text) if isinstance(value, str) else value
        for name, value in cfg.items()
    }
    replacements = {
        "__PAGE_TITLE__": formatted["page_title"],
        "__HEADING__": formatted["heading"],
        "__LEAD__": formatted["lead"],
        "__CANVAS_LABEL__": formatted["canvas_label"],
        "__START_TITLE__": formatted["start_title"],
        "__INTRO_TEXT__": formatted["intro_text"],
        "__GOAL_TEXT__": formatted["goal_text"],
        "__WATER_LEGEND__": formatted["water_legend"],
        "__GRASS_LABEL__": formatted["grass_label"],
        "__ELEVATION_SOURCE__": formatted["elevation_source"],
        "__MAP_SENTENCE__": formatted["map_sentence"],
        "__AI_LEGEND__": formatted["ai_legend"],
        "__AI_NOTE__": formatted["ai_note"],
        "__GROUND_NOTE__": formatted["ground_note"],
        "__WORLD_NOTE__": formatted["world_note"],
        "__SWIM_NOTE__": formatted["swim_note"],
    }
    for placeholder, value in replacements.items():
        page = page.replace(placeholder, value)
    js_config = {
        "scene": formatted["scene"],
        "routeName": formatted["route_name"],
        "routePhrase": formatted["route_phrase"],
        "finishTitle": formatted["finish_title"],
        "finishedHint": formatted["finished_hint"],
        "dataUrl": formatted["data_url"],
        "aiDataUrl": formatted["ai_data_url"],
        "startTitle": formatted["start_title"],
        "startText": formatted["start_text"],
    }
    return page.replace("__GAME_CONFIG__", json.dumps(js_config, ensure_ascii=False))
