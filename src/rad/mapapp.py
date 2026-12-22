from __future__ import annotations

import html
import json
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .geo import TrackPoint, haversine_m, read_gpx, split_track_segments
from .model import iter_activity_paths, load_activity
from .util import parse_dt, to_local


def _decimate(points: list[TrackPoint], spacing_m: float, keep_last: bool = True) -> list[TrackPoint]:
    """Keep points roughly every spacing_m of travelled distance."""
    if len(points) < 3:
        return points
    result = [points[0]]
    travelled = 0.0
    for a, b in zip(points, points[1:]):
        travelled += haversine_m(a.lat, a.lon, b.lat, b.lon)
        if travelled >= spacing_m:
            result.append(b)
            travelled = 0.0
    if keep_last and result[-1] is not points[-1]:
        result.append(points[-1])
    return result


def build_map_data(root: str | Path, year: int | None = None, heat_spacing_m: float = 35.0) -> dict:
    """Assemble ride lines and sampled heat points for the local map app."""
    root = Path(root)
    features: list[dict] = []
    heat: list[list[float]] = []
    total_distance = 0.0
    skipped = 0

    for path in iter_activity_paths(root, year):
        activity = load_activity(path)
        route = activity.get("route") or {}
        route_file = route.get("file")
        gpx_path = path.parent / str(route_file or "")
        if not route_file or not gpx_path.exists():
            skipped += 1
            continue
        points = read_gpx(gpx_path)
        if len(points) < 2:
            skipped += 1
            continue

        start = parse_dt(activity["start"])
        local_start = to_local(start)
        metrics = activity.get("metrics") or {}
        distance_km = metrics.get("distance_km")
        if distance_km is None:
            distance_km = 0.0
        total_distance += float(distance_km)

        runs = [run for run in split_track_segments(points) if len(run) >= 2]
        lines: list[list[list[float]]] = []
        for run in runs:
            line = _decimate(run, 20.0)
            coordinates = [[round(p.lon, 6), round(p.lat, 6)] for p in line]
            if len(coordinates) >= 2:
                lines.append(coordinates)
        if not lines:
            skipped += 1
            continue
        if len(lines) == 1:
            geometry = {"type": "LineString", "coordinates": lines[0]}
        else:
            geometry = {"type": "MultiLineString", "coordinates": lines}
        features.append(
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "id": activity.get("id"),
                    "date": local_start.strftime("%Y-%m-%d"),
                    "time": local_start.strftime("%H:%M"),
                    "bike": activity.get("bike") or "unknown",
                    "bike_source": activity.get("bike_source"),
                    "source": activity.get("source"),
                    "distance_km": round(float(distance_km), 2),
                    "avg_speed_kmh": metrics.get("avg_speed_kmh"),
                    "moving_time_s": metrics.get("moving_time_s"),
                    "route_quality": route.get("quality"),
                    "route_confidence": route.get("confidence"),
                },
            }
        )
        for run in runs:
            for point in _decimate(run, heat_spacing_m):
                heat.append([round(point.lat, 6), round(point.lon, 6), 1])

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "year": year,
        "summary": {
            "rides": len(features),
            "distance_km": round(total_distance, 1),
            "heat_points": len(heat),
            "skipped_without_track": skipped,
        },
        "rides": {"type": "FeatureCollection", "features": features},
        "heat": heat,
    }


def _map_html(data_url: str = "/api/map-data.json", home_url: str | None = None) -> str:
    home_link = (
        f'<a class="home-link" href="{html.escape(home_url, quote=True)}">← Overview &amp; reports</a>'
        if home_url
        else ""
    )
    page = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>rad — ride heatmap</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body { margin: 0; height: 100%; font-family: system-ui, sans-serif; }
    #map { position: absolute; inset: 0; background: #1b1f24; }
    #panel {
      position: absolute; z-index: 1000; top: 12px; left: 12px; width: 245px;
      background: rgba(255,255,255,0.94); padding: 12px 14px; border-radius: 8px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.25); font-size: 13px; line-height: 1.45;
    }
    #panel h1 { font-size: 16px; margin: 0 0 4px; }
    #summary { color: #555; margin-bottom: 8px; }
    #panel label { display: block; margin: 6px 0; }
    #panel input[type=range] { width: 100%; }
    #legend { height: 10px; border-radius: 3px; margin-top: 4px;
      background: linear-gradient(to right, #2b83ba, #66c2a5, #ffffbf, #fdae61, #d7191c); }
    .hint { color: #666; font-size: 11px; margin-top: 8px; }
    .popup { font-size: 12px; line-height: 1.4; }
    .home-link { display: inline-block; margin-bottom: 6px; color: #1d4ed8; font-size: 12px; text-decoration: none; }
    .home-link:hover { text-decoration: underline; }
  </style>
</head>
<body>
<div id="map"></div>
<div id="panel">
  <h1>rad — ride heatmap</h1>
  __HOME_LINK__
  <div id="summary">Loading rides…</div>
  <label><input type="checkbox" id="toggleHeat" checked> Heatmap</label>
  <label><input type="checkbox" id="toggleLines"> Ride lines</label>
  <label>Heat radius <span id="radiusValue">16</span> px
    <input type="range" id="radius" min="6" max="35" value="16">
  </label>
  <div id="legend"></div>
  <div class="hint">Heat = how often a road or path was ridden. Click a ride line for details.</div>
</div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script src="https://unpkg.com/leaflet.heat@0.2.0/dist/leaflet-heat.js"></script>
<script>
const map = L.map('map', { preferCanvas: true }).setView([51.34, 12.37], 12);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
}).addTo(map);

let heatLayer = null;
let lineLayer = null;
let heatData = [];
let ridesData = null;
let selectedId = null;
const lines = new Map();

function fmtDuration(seconds) {
  if (seconds == null) return '—';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
}

function ridePopup(p) {
  const parts = [
    `<strong>${p.date} ${p.time}</strong>`,
    `${p.distance_km.toFixed(1)} km${p.avg_speed_kmh != null ? ' · ' + p.avg_speed_kmh.toFixed(1) + ' km/h' : ''}`,
    `${fmtDuration(p.moving_time_s)} · ${p.bike}`,
    `${p.source || ''} · ${p.route_quality || ''}${p.route_confidence ? ' (' + p.route_confidence + ')' : ''}`,
    `<small>${p.id}</small>`
  ];
  return `<div class="popup">${parts.join('<br>')}</div>`;
}

function makeHeat() {
  if (!window.L || !L.heatLayer) return null;
  const radius = Number(document.getElementById('radius').value);
  const blur = Math.max(10, radius * 1.15);
  return L.heatLayer(heatData, {
    radius: radius, blur: blur, maxZoom: 17, max: 20.0, minOpacity: 0.2,
    gradient: {0.2: '#2b83ba', 0.4: '#66c2a5', 0.6: '#ffffbf', 0.8: '#fdae61', 1.0: '#d7191c'}
  });
}

function renderHeat() {
  const show = document.getElementById('toggleHeat').checked;
  if (heatLayer) { map.removeLayer(heatLayer); heatLayer = null; }
  if (show && heatData.length) {
    heatLayer = makeHeat();
    if (heatLayer) heatLayer.addTo(map);
  }
}

function makeLines() {
  const group = L.layerGroup();
  lines.clear();
  for (const feature of ridesData.features) {
    const p = feature.properties;
    const isSelected = selectedId === p.id;
    const color = p.bike === 'rose' ? '#e4572e' : (p.bike === 'rabeneick' ? '#2e86ab' : (p.bike === 'bbf' ? '#6a994e' : '#4b5563'));
    const line = L.geoJSON(feature, {
      style: { color: isSelected ? '#ffcc00' : color, weight: isSelected ? 5 : 2, opacity: isSelected ? 1 : 0.45 }
    });
    line.bindPopup(ridePopup(p));
    line.on('click', () => {
      selectedId = p.id;
      if (document.getElementById('toggleLines').checked) renderLines();
    });
    line.addTo(group);
    lines.set(p.id, line);
  }
  return group;
}

function renderLines() {
  const show = document.getElementById('toggleLines').checked;
  if (lineLayer) { map.removeLayer(lineLayer); lineLayer = null; }
  if (show && ridesData) {
    lineLayer = makeLines();
    lineLayer.addTo(map);
  }
}

async function init() {
  const response = await fetch(__DATA_URL__);
  if (!response.ok) throw new Error('HTTP ' + response.status);
  const data = await response.json();
  heatData = data.heat;
  ridesData = data.rides;
  const s = data.summary;
  document.getElementById('summary').textContent =
    `${s.rides} rides · ${s.distance_km.toFixed(1)} km total`;
  renderHeat();
  const bounds = L.latLngBounds([]);
  const extendCoords = (coords) => {
    if (!Array.isArray(coords)) return;
    if (typeof coords[0] === 'number') {
      bounds.extend([coords[1], coords[0]]);
    } else {
      for (const part of coords) extendCoords(part);
    }
  };
  for (const feature of ridesData.features) {
    extendCoords(feature.geometry.coordinates);
  }
  if (bounds.isValid()) map.fitBounds(bounds.pad(0.05));
  document.getElementById('toggleHeat').addEventListener('change', renderHeat);
  document.getElementById('toggleLines').addEventListener('change', renderLines);
  document.getElementById('radius').addEventListener('input', (event) => {
    document.getElementById('radiusValue').textContent = event.target.value;
    renderHeat();
  });
}
init().catch((error) => {
  document.getElementById('summary').textContent = 'Could not load map data: ' + error.message;
});
</script>
</body>
</html>
"""
    return page.replace("__DATA_URL__", json.dumps(data_url)).replace("__HOME_LINK__", home_link)


def create_map_server(
    root: str | Path,
    year: int | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    heat_spacing_m: float = 35.0,
) -> ThreadingHTTPServer:
    payload = json.dumps(
        build_map_data(root, year=year, heat_spacing_m=heat_spacing_m),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    html = _map_html().encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, content_type: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in {"/", "/index.html"}:
                self._send(html, "text/html; charset=utf-8")
            elif path == "/api/map-data.json":
                self._send(payload, "application/json; charset=utf-8")
            elif path == "/health":
                self._send(b'{"ok":true}', "application/json")
            else:
                self.send_error(404)

        def log_message(self, fmt: str, *args) -> None:
            # Keep the terminal quiet while the browser loads tiles and data.
            return

    return ThreadingHTTPServer((host, port), Handler)


def serve_map(
    root: str | Path,
    year: int | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    heat_spacing_m: float = 35.0,
) -> None:
    print("Building map data from ride tracks…", flush=True)
    server = create_map_server(
        root, year=year, host=host, port=port, heat_spacing_m=heat_spacing_m
    )
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"Ride heatmap: {url}")
    print("Press Ctrl+C to stop. Basemap tiles come from openstreetmap.org; ride data stays local.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
