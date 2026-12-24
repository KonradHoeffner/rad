from __future__ import annotations

import html
import json
import shutil
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .bike_estimation import effective_bike_map
from .bikes import load_bikes
from .game import build_game_route, build_satellite_ground, build_school_route, game_html
from .mapapp import _map_html, build_map_data
from .model import load_activities, local_start
from .speed import write_speed_page
from .util import LOCAL_TZ, parse_date


def _fmt_de(value: float, decimals: int = 1) -> str:
    text = f"{value:,.{decimals}f}"
    return text.translate(str.maketrans({",": ".", ".": ","}))


def _fmt_int_de(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _fmt_date_de(value: str) -> str:
    return parse_date(value).strftime("%d.%m.%Y")


def _collect_stats(root: Path, as_of: date | None = None) -> dict:
    config = load_bikes(root)
    activities_root = root / "activities"
    years = sorted(
        int(path.name)
        for path in activities_root.iterdir()
        if path.is_dir() and path.name.isdigit()
    ) if activities_root.is_dir() else []
    per_year = []
    total_rides = 0
    total_km = 0.0
    total_estimated_rides = 0
    bike_rides: Counter[str] = Counter()
    bike_km: dict[str, float] = defaultdict(float)
    bike_dated_km: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for year in years:
        activities = load_activities(root, year)
        rides = len(activities)
        distance = round(
            sum(
                float((activity.get("metrics") or {}).get("distance_km") or 0.0)
                for activity in activities
            ),
            1,
        )
        effective = effective_bike_map(root, year)
        resolved = []
        estimated_rides = 0
        for activity in activities:
            assignment = effective.get(str(activity.get("id"))) or {}
            bike = str(assignment.get("bike") or activity.get("bike") or "unknown")
            if bike not in config.bikes:
                continue
            resolved.append({**activity, "bike": bike})
            if assignment.get("estimated"):
                estimated_rides += 1
        resolved_km = round(
            sum(
                float((activity.get("metrics") or {}).get("distance_km") or 0.0)
                for activity in resolved
            ),
            1,
        )
        bikes = Counter(str(activity.get("bike")) for activity in resolved)
        for activity in resolved:
            bike = str(activity.get("bike"))
            km = float((activity.get("metrics") or {}).get("distance_km") or 0.0)
            bike_rides[bike] += 1
            bike_km[bike] += km
            bike_dated_km[bike].append((local_start(activity).date(), km))
        per_year.append(
            {
                "year": year,
                "rides": rides,
                "distance_km": distance,
                "resolved_rides": len(resolved),
                "resolved_km": resolved_km,
                "estimated_rides": estimated_rides,
                "bikes": bikes.most_common(),
            }
        )
        total_rides += rides
        total_km += distance
        total_estimated_rides += estimated_rides

    today = as_of or datetime.now(LOCAL_TZ).date()
    active_bikes = []
    for key, cfg in config.bikes.items():
        active_from = cfg.get("active_from")
        active_until = cfg.get("active_until")
        if active_from and today < parse_date(active_from):
            continue
        if active_until and today > parse_date(active_until):
            continue
        maintenance = cfg.get("maintenance") or {}
        if not isinstance(maintenance, dict):
            maintenance = {}
        last_waxed = maintenance.get("last_waxed")
        chain_installed = maintenance.get("chain_installed")

        def km_since(value: object) -> float | None:
            if not value:
                return None
            cutoff = parse_date(value)
            return round(
                sum(km for day, km in bike_dated_km.get(key, []) if day >= cutoff),
                1,
            )

        active_bikes.append(
            {
                "key": key,
                "name": config.bike_name(key),
                "type": cfg.get("type") or "",
                "rides": bike_rides.get(key, 0),
                "distance_km": round(bike_km.get(key, 0.0), 1),
                "last_waxed": str(last_waxed) if last_waxed else None,
                "km_since_wax": km_since(last_waxed),
                "chain_installed": str(chain_installed) if chain_installed else None,
                "chain_km": km_since(chain_installed),
            }
        )
    return {
        "years": per_year,
        "rides": total_rides,
        "distance_km": round(total_km, 1),
        "estimated_rides": total_estimated_rides,
        "as_of": today.isoformat(),
        "active_bikes": active_bikes,
    }


def _report_files(root: Path) -> list[str]:
    reports_root = root / "reports"
    if not reports_root.is_dir():
        return []
    paths = []
    for path in sorted(reports_root.rglob("*.md")):
        relative = path.relative_to(reports_root)
        if relative.parts and relative.parts[0] == "video":
            continue
        paths.append((root / "reports" / relative).relative_to(root).as_posix())
    return paths


def _report_label(relative_path: str) -> str:
    name = relative_path.removeprefix("reports/").removesuffix(".md")
    if name.isdigit():
        return f"Fahrradstatistik {name}"
    if name.startswith("reconciliation-"):
        return f"Abgleich {name.rsplit('-', 1)[-1]}"
    parts = name.split("/")
    if parts[0] == "commute" and parts[-1] == "summary":
        return "Arbeitsweg: Länge & Naturdetours"
    if parts[0] == "weather" and parts[-1] == "summary":
        return "Wetter & Fahrradfahren"
    if parts[0] == "clusters":
        if parts[-1] == "summary":
            return "Cluster: " + " / ".join(parts[1:-1])
        return "Analyse: " + " / ".join(parts[1:])
    if parts[0] == "corners":
        return "Kurven: " + " / ".join(parts[1:])
    return name


def _index_html(
    stats: dict, report_paths: list[str], generated_at: str, gallery_exists: bool = False
) -> str:
    year_cards = []
    for item in stats["years"]:
        bikes = " · ".join(
            f"{html.escape(str(bike))}: {_fmt_int_de(count)}"
            for bike, count in item["bikes"]
        )
        bike_line = (
            f"<p class=\"muted\">{html.escape(bikes)}</p>"
            if bikes
            else "<p class=\"muted\">keine Fahrradzuordnung</p>"
        )
        year_cards.append(
            "<article class=\"year-card\">"
            f"<h3>{item['year']}</h3>"
            f"<strong>{_fmt_int_de(item['rides'])} Fahrten</strong>"
            f"<span>{_fmt_de(item['distance_km'])} km</span>"
            f"{bike_line}</article>"
        )
    bike_cards = []
    for bike in stats.get("active_bikes", []):
        last_waxed = bike.get("last_waxed")
        km_since_wax = bike.get("km_since_wax")
        if last_waxed and km_since_wax is not None:
            chain_value = f"{_fmt_de(km_since_wax)} km"
            chain_note = "seit letzter Wachsung"
            wax_value = _fmt_date_de(last_waxed)
            wax_note = "aus dem Fahrradprotokoll"
        else:
            chain_value = "—"
            chain_note = "kein Wachsdatum hinterlegt"
            wax_value = "—"
            wax_note = "noch nicht erfasst"
        chain_installed = bike.get("chain_installed")
        chain_km = bike.get("chain_km")
        if chain_installed and chain_km is not None:
            chain_note += (
                f" · Wechsel: {_fmt_de(chain_km)} km seit "
                f"{_fmt_date_de(chain_installed)}"
            )
        bike_type = str(bike.get("type") or "")
        type_tag = (
            f"<span class=\"tag\">{html.escape(bike_type)}</span>"
            if bike_type
            else ""
        )
        bike_cards.append(
            "<article class=\"bike-card\">"
            f"<div class=\"bike-head\"><h3>{html.escape(str(bike.get('name') or bike.get('key')))}</h3>{type_tag}</div>"
            "<div class=\"bike-metrics\">"
            "<div><span class=\"label\">Gesamt</span>"
            f"<strong>{_fmt_de(float(bike.get('distance_km') or 0.0))} km</strong>"
            f"<small>{_fmt_int_de(int(bike.get('rides') or 0))} Fahrten</small></div>"
            "<div><span class=\"label\">Kette</span>"
            f"<strong>{chain_value}</strong><small>{html.escape(chain_note)}</small></div>"
            "<div><span class=\"label\">Letzte Wachsung</span>"
            f"<strong>{wax_value}</strong><small>{html.escape(wax_note)}</small></div>"
            "</div></article>"
        )
    bike_cards_html = (
        "".join(bike_cards)
        if bike_cards
        else "<p class=\"muted\">Keine aktiven Fahrräder für dieses Datum hinterlegt.</p>"
    )
    top_reports = [path for path in report_paths if path.count("/") == 1]
    other_reports = [path for path in report_paths if path not in top_reports]

    def report_items(paths: list[str]) -> str:
        return "\n".join(
            "<li><a href=\"report.html?path="
            + quote(path, safe="/")
            + "\">"
            + html.escape(_report_label(path))
            + "</a></li>"
            for path in paths
        )

    top_report_html = report_items(top_reports)
    other_report_html = report_items(other_reports)
    analyses_block = (
        f"<h3>Cluster &amp; Detailanalysen</h3><ul class=\"report-list\">{other_report_html}</ul>"
        if other_report_html
        else ""
    )
    gallery_link = (
        "<a class=\"card\" href=\"reports/clusters/gallery.html\">"
        "<strong>Cluster-Galerie</strong>"
        "<span>Alle PCA-/t-SNE-Grafiken und Zusammenfassungen auf einen Blick.</span></a>"
        if gallery_exists
        else ""
    )
    template = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Konrad Fahrrad Leipzig</title>
<style>
:root { color-scheme: light; --bg:#f6f7f9; --card:#fff; --ink:#1c2430; --muted:#5b6675; --line:#dfe4ea; --accent:#2e6f95; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.5; }
main { max-width: 1080px; margin: 0 auto; padding: 36px 20px 64px; }
.eyebrow { color:var(--accent); text-transform:uppercase; letter-spacing:.08em; font-size:.78rem; font-weight:700; margin:0 0 6px; }
h1 { margin:0 0 8px; font-size:clamp(2rem, 5vw, 3rem); line-height:1.1; }
.lead { color:var(--muted); font-size:1.1rem; margin:0 0 28px; }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:16px; }
.card { display:block; text-decoration:none; color:inherit; background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; box-shadow:0 1px 2px rgba(0,0,0,.04); }
.card:hover { border-color:var(--accent); }
.card strong { display:block; font-size:1.08rem; margin-bottom:5px; color:var(--accent); }
.card span { color:var(--muted); font-size:.92rem; }
section { margin-top:36px; }
h2 { font-size:1.35rem; margin:0 0 12px; }
h3 { margin:0 0 8px; }
.year-card, .bike-card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; }
.bike-head { display:flex; align-items:baseline; justify-content:space-between; gap:12px; }
.bike-head h3 { color:var(--accent); margin:0; }
.tag { border:1px solid var(--line); border-radius:999px; padding:1px 9px; color:var(--muted); font-size:.78rem; text-transform:uppercase; letter-spacing:.04em; }
.bike-metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:14px; margin-top:16px; }
.bike-metrics .label { display:block; color:var(--muted); font-size:.78rem; text-transform:uppercase; letter-spacing:.05em; }
.bike-metrics strong { display:block; font-size:1.25rem; line-height:1.25; margin:2px 0; }
.bike-metrics small { display:block; color:var(--muted); font-size:.82rem; }
.section-note { color:var(--muted); font-size:.82rem; font-weight:500; margin-left:6px; }
.year-card h3 { color:var(--accent); }
.year-card strong { display:block; font-size:1.15rem; }
.year-card span { display:block; margin:2px 0 6px; }
.muted { color:var(--muted); font-size:.88rem; margin:0; }
.report-list { columns:2 280px; padding-left:20px; margin:8px 0 24px; }
.report-list li { margin:4px 0; break-inside:avoid; }
a { color:var(--accent); }
footer { margin-top:42px; color:var(--muted); font-size:.8rem; }
@media (max-width: 620px) { .report-list { columns:1; } .bike-metrics { grid-template-columns:1fr; } }
</style>
</head>
<body>
<main>
  <p class="eyebrow">Persönliches Fahrradarchiv</p>
  <h1>Konrad Fahrrad Leipzig</h1>
  <p class="lead">__LEAD__</p>
  <nav class="grid">
    <a class="card" href="map.html"><strong>Interaktive Heatmap</strong><span>Alle aufgezeichneten Fahrten als Häufigkeitskarte; Fahrten anklicken für Details.</span></a>
    <a class="card" href="speed.html"><strong>Tempo &amp; Übersetzung</strong><span>Geschwindigkeitshistogramm und Abdeckung durch Nexus 8 bzw. GRX 820.</span></a>
    <a class="card" href="game.html"><strong>Cossi-Rennen 3D</strong><span>Die Cossi-Runde in 3D abfahren: Leistung, W′-Reserve, Wendekreis und Grip.</span></a>
    <a class="card" href="school.html"><strong>Schulweg-Rennen 3D</strong><span>Unser Schulweg in 3D: Leistung, W′-Reserve, Wendekreis und Grip.</span></a>
    __GALLERY_LINK__
    __REPORT_CARD__
  </nav>
  <section id="dashboard">
    <h2>Aktive Fahrräder <span class="section-note">Stand __AS_OF__</span></h2>
    <div class="grid">__BIKE_CARDS__</div>
    <p class="muted">Kilometer aus allen Fahrten: bekannte Zuordnungen plus Schätzung unbekannter Fahrten (Strava-Standardrad bzw. Klassifikator; Details in den Jahresberichten).</p>
  </section>
  <section>
    <h2>Jahre</h2>
    <div class="grid">__YEAR_CARDS__</div>
  </section>
  <section>
    <h2>Berichte</h2>
    <ul class="report-list">__TOP_REPORTS__</ul>
    __ANALYSES_BLOCK__
  </section>
  <footer>Erzeugt am __GENERATED_AT__ aus dem privaten Fahrradarchiv. Kartenkacheln: OpenStreetMap-Mitwirkende.</footer>
</main>
</body>
</html>
"""
    report_card = (
        "<a class=\"card\" href=\"report.html?path=reports/2026.md\">"
        "<strong>Bericht 2026</strong><span>Statistik, Monate, Fahrräder und offene Zuordnungen.</span></a>"
        if "reports/2026.md" in report_paths
        else ""
    )
    return (
        template.replace(
            "__LEAD__",
            f"{_fmt_int_de(stats['rides'])} Fahrten · {_fmt_de(stats['distance_km'])} km",
        )
        .replace("__GALLERY_LINK__", gallery_link)
        .replace("__REPORT_CARD__", report_card)
        .replace("__BIKE_CARDS__", bike_cards_html)
        .replace("__AS_OF__", _fmt_date_de(stats["as_of"]))
        .replace("__YEAR_CARDS__", "".join(year_cards))
        .replace("__TOP_REPORTS__", top_report_html)
        .replace("__ANALYSES_BLOCK__", analyses_block)
        .replace("__GENERATED_AT__", html.escape(generated_at))
    )


def _report_html(default_path: str | None) -> str:
    template = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bericht — Konrad Fahrrad Leipzig</title>
<style>
:root { color-scheme: light; --bg:#f6f7f9; --card:#fff; --ink:#1c2430; --muted:#5b6675; --line:#dfe4ea; --accent:#2e6f95; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.6; }
main { max-width: 1000px; margin:0 auto; padding: 24px 20px 70px; }
.topbar { display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center; margin-bottom:18px; font-size:.9rem; }
.topbar a { color:var(--accent); text-decoration:none; }
.topbar a:hover { text-decoration:underline; }
#content { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:26px 30px; overflow-wrap:anywhere; }
#content h1 { margin-top:0; line-height:1.2; }
#content h2 { margin-top:1.8em; border-bottom:1px solid var(--line); padding-bottom:.25em; }
#content img { max-width:100%; height:auto; border:1px solid var(--line); border-radius:8px; background:#fff; }
#content table { border-collapse:collapse; width:100%; font-size:.9rem; display:block; overflow-x:auto; }
#content th, #content td { border:1px solid var(--line); padding:5px 8px; text-align:left; vertical-align:top; }
#content th { background:#eef2f6; }
#content pre { overflow-x:auto; background:#eef2f6; padding:12px; border-radius:8px; }
#content code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:.9em; }
#content a { color:var(--accent); }
@media (max-width: 640px) { #content { padding:18px 16px; } }
</style>
</head>
<body>
<main>
  <nav class="topbar">
    <a href="index.html">← Übersicht &amp; Berichte</a>
    <a href="map.html">Heatmap</a>
    <a href="speed.html">Tempo &amp; Übersetzung</a>
    <a href="reports/clusters/gallery.html">Cluster-Galerie</a>
  </nav>
  <div id="content">Bericht wird geladen…</div>
</main>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script>
const params = new URLSearchParams(location.search);
const requested = params.get('path') || __DEFAULT_PATH__;
const safePath = requested.replace(/^\\/+/, '');
const content = document.getElementById('content');

if (!safePath.startsWith('reports/') || safePath.includes('..')) {
  content.textContent = 'Ungültiger Berichtspfad.';
} else {
  const baseUrl = new URL(safePath, location.href);
  const siteRoot = new URL('./', location.href);
  fetch(baseUrl)
    .then((response) => {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.text();
    })
    .then((markdown) => {
      content.innerHTML = marked.parse(markdown, { gfm: true });
      const heading = content.querySelector('h1');
      if (heading) document.title = heading.textContent + ' — Konrad Fahrrad Leipzig';
      content.querySelectorAll('img[src], a[href]').forEach((element) => {
        const attr = element.tagName === 'IMG' ? 'src' : 'href';
        const raw = element.getAttribute(attr);
        if (!raw || /^(?:[a-z]+:|\\/\\/|#)/i.test(raw)) return;
        const resolved = new URL(raw, baseUrl);
        if (resolved.origin !== location.origin) return;
        const rel = resolved.pathname.slice(siteRoot.pathname.length);
        if (element.tagName === 'A' && rel.endsWith('.md')) {
          element.setAttribute('href', 'report.html?path=' + encodeURIComponent(rel));
        } else {
          element.setAttribute(attr, resolved.href);
        }
      });
    })
    .catch((error) => {
      content.textContent = 'Bericht konnte nicht geladen werden: ' + error.message;
    });
}
</script>
</body>
</html>
"""
    return template.replace("__DEFAULT_PATH__", json.dumps(default_path or "reports/2026.md"))


def build_site(
    root: str | Path, out_dir: str | Path, as_of: date | None = None
) -> dict:
    """Build a static, self-contained site (dashboard, interactive map + reports)."""
    root = Path(root).resolve()
    out = Path(out_dir).resolve()
    if out == root or out in root.parents:
        raise ValueError("Refusing to remove the repository root or its parent as site output.")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    reports_root = root / "reports"
    copied_reports = 0
    if reports_root.is_dir():
        for path in sorted(reports_root.rglob("*")):
            relative = path.relative_to(reports_root)
            if relative.parts and relative.parts[0] == "video":
                continue
            if not path.is_file() or path.name == ".gitkeep":
                continue
            destination = out / "reports" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            copied_reports += 1

    map_data = build_map_data(root, year=None)
    map_path = out / "data" / "map-data.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_payload = json.dumps(map_data, ensure_ascii=False, separators=(",", ":"))
    map_path.write_text(map_payload, encoding="utf-8")
    (out / "map.html").write_text(
        _map_html(data_url="data/map-data.json", home_url="index.html"),
        encoding="utf-8",
    )
    speed_result = write_speed_page(root, out / "speed.html")
    game_route = build_game_route(root)
    game_ground = build_satellite_ground(
        root,
        game_route.get("points") or [],
        out / "data" / "cossi-ground.jpg",
        "data/cossi-ground.jpg",
    )
    if game_ground:
        game_route["ground"] = game_ground
    game_data_path = out / "data" / "cossi-game.json"
    game_data_path.parent.mkdir(parents=True, exist_ok=True)
    game_data_path.write_text(
        json.dumps(game_route, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (out / "game.html").write_text(
        game_html("cossi", length_km=game_route["length_km"]),
        encoding="utf-8",
    )
    school_route = build_school_route(root)
    school_ground = build_satellite_ground(
        root,
        school_route.get("points") or [],
        out / "data" / "school-ground.jpg",
        "data/school-ground.jpg",
    )
    if school_ground:
        school_route["ground"] = school_ground
    school_data_path = out / "data" / "school-game.json"
    school_data_path.write_text(
        json.dumps(school_route, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (out / "school.html").write_text(
        game_html("school", length_km=school_route["length_km"]),
        encoding="utf-8",
    )

    stats = _collect_stats(root, as_of=as_of)
    report_paths = _report_files(root)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    gallery_exists = (out / "reports" / "clusters" / "gallery.html").is_file()
    index_html = _index_html(stats, report_paths, generated_at, gallery_exists=gallery_exists)
    (out / "index.html").write_text(index_html, encoding="utf-8")
    default_report = "reports/2026.md" if "reports/2026.md" in report_paths else (
        report_paths[0] if report_paths else None
    )
    (out / "report.html").write_text(_report_html(default_report), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return {
        "out": str(out),
        "rides": map_data["summary"]["rides"],
        "distance_km": map_data["summary"]["distance_km"],
        "reports": len(report_paths),
        "report_files": copied_reports,
        "map_bytes": map_path.stat().st_size,
        "speed_rides": speed_result["rides"],
        "speed_bytes": speed_result["bytes"],
        "game_points": len(game_route.get("points") or []),
        "school_game_points": len(school_route.get("points") or []),
        "game_ground": bool(game_ground),
        "school_ground": bool(school_ground),
        "active_bikes": len(stats["active_bikes"]),
    }
