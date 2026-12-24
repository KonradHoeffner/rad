# rad — personal bicycle archive

A git-tracked archive of my bicycle rides, with reproducible statistics.
Recorded GPX rides from Strava (including the Bulk GPX Export Chromium
extension format) are the primary route source; Google Maps Timeline fills
rides without a recording. Earlier intervals.icu/Polar FIT recordings were
imported and reconciled as duplicates of Strava rides. See
[docs/context.md](docs/context.md) for current archive state, bike/device
ownership dates and handover notes, and
[docs/research-paper-bike-detection.md](docs/research-paper-bike-detection.md)
for the provisional draft on automatic bicycle detection from GPX.

**Privacy:** this repository is intended to stay private. The GitHub remote
`origin` is `git@github.com:KonradHoeffner/rad.git` for private sync; curated
routes still reveal home, work and habits. Raw exports live under `imports/` and
are gitignored. Do not make the repository public or push without deliberately
sanitising start/end points.

## Layout

```text
activities/<year>/<id>.yaml          curated activity records (source of truth)
activities/<year>/tracks/<id>.gpx    routes (recorded or reconstructed)
bikes.yaml                           bikes, aliases, default, assignment rules
map_annotations.yaml                 curated edge destination labels for map/video/poster
commute.yaml                         home/IMISE/school geofences and morning-commute window rules
imports/                             raw Strava/intervals/Google exports (ignored)
reports/<year>.md                    generated statistics
reports/reconciliation-<year>.md     Strava/Timeline overlap and bike review
reports/plots/                       overview plots and monthly summary CSV
reports/bike-model/                  probabilistic bike attribution report + CSV
reports/video/                       generated Leipzig video, heat/speed 32K posters + traffic-stop CSV (gitignored)
reports/clusters/                    exploratory cluster graphics and summaries
reports/commute/                     early-morning commute length/detour report, CSV and plots
reports/weather/                     historical Leipzig weather vs daily ride length/speed report, CSV and plots
data/<year>.csv                      generated flat dataset
src/rad/                             importer, reconciliation, validation, stats, site builder
docs/research-paper-bike-detection.md provisional research-paper draft stub
.github/workflows/pages.yml          optional GitHub Pages build/deploy workflow
```

Each activity stores provenance: source, bike source (`strava_gear`, `rule:…`,
`manual`, `unknown`), route quality (`recorded`, `map_matched`, `approximate`,
`virtual`, `unavailable`) and whether speed is `measured` or `estimated`.

## Workflow

The repository-local command is `./rad` (Python 3.11+ with PyYAML; no virtualenv
is needed when PyYAML is installed system-wide).

1. Put exports in `imports/` (see [docs/exporting.md](docs/exporting.md)).
   Raw exports are gitignored and must stay there (not in the repository root).

2. Import recorded Strava data first, then stage Timeline data:

   ```sh
   ./rad import-strava imports/strava_export.zip
   # or a Bulk GPX Export Chromium extension zip/activities.csv + GPX files:
   ./rad import-strava imports/strava_gpx_2026-12-22.zip
   ./rad import-timeline imports/Timeline.json
   ```

   The extension CSV (`Sport, File, Date, Title, Time, Distance, Elevation`)
   is detected automatically: start/end come from GPX timestamps, `Time` is
   moving time, formatted distance/elevation are parsed, and heart rate is
   read from `gpxtpx:hr` extensions. It has no gear column, so bikes follow
   `bikes.yaml` rules/manual labels. If I used more than one phone in 2026,
   pass every export to `import-timeline` and it merges/deduplicates the
   candidates. Strava can still be imported later if Timeline was filled first.

3. Reconcile recorded rides and fill gaps with Timeline rides not covered by
   Strava:

   ```sh
   ./rad fill
   ```

   This writes **provisional** Timeline activities with sparse anchor points.
   When a recorded ride (Strava/intervals) matches the Timeline active movement
   window, the recorded track wins. Active-window matching ignores stationary
   gaps in multi-day recordings, and duplicate recorded rides are grouped by
   overlapping active windows plus spatial route similarity (median proximity
   ≤120 m): Strava beats intervals.icu, then the longer/larger ride wins.
   When a recorded ride only partially overlaps a longer Timeline candidate,
   the missing Timeline prefix/suffix is appended to the recorded ride if the
   boundary is close (≤250 m), the extension is long enough (>2 min, >0.15 km),
   has plausible cycling speed (3–35 km/h, max point speed ≤55 km/h) and
   cycling probability ≥0.7; low-probability or implausible fragments (e.g.
   possible tram/walk misclassification) are rejected. Use `--no-extend` to
   disable extensions. `reports/reconciliation-2026.md` lists included rides,
   overlaps, applied extensions, rejected extensions, partial overlaps,
   superseded recorded duplicates and rides still missing a bike.

   Reconcile and archive covered Timeline rides and duplicate recordings:

   ```sh
   ./rad fill --prune-covered
   ```

   Covered Timeline and losing recorded YAML/GPX files are moved to
   `work/superseded/<timestamp>/` (gitignored), not deleted permanently;
   manual bike labels and missing HR metrics are carried to winning rides.

   If a recorded GPX paused and failed to restart, splice a Timeline track
   into the gap (adds distance/moving time, keeps elapsed wall time):

   ```sh
   ./rad repair-gap --year 2026 2026-07-31T0832-strava-19545556880 \
     2026-07-31T1611-timeline-9949bf05fa
   ```

   On 2026-07-31 this reconstructed a 10.7 km loop south of Cospudener See
   around Zwenkauer See (490 Timeline points; metadata in
   `route.gap_repairs`). Use `--dry-run` to preview.

   intervals.icu activities recorded by a Polar/device (source `POLAR`) can be
   fetched directly; Strava-sourced intervals.icu entries are only metadata
   stubs and contain no route geometry:

   ```sh
   # key from env INTERVALS (e.g. source ~/.zshrc.local)
   ./rad sync-intervals --year 2026       # metadata + FIT files under imports/intervals/
   ./rad import-intervals --year 2026      # recorded activities, route quality "recorded"
   ./rad import-intervals --year 2026 --refresh-metrics  # backfill HR without touching curated fields
   ./rad fill --prune-covered              # archive Timeline rides covered by them
   ```

   intervals.icu gear labels are stored as raw metadata inside the activity's
   `intervals` block but are not trusted for bike assignment (they often show
   the default bike); rules/manual corrections still apply. Polar FIT heart
   rate is stored in `metrics.avg_heart_rate_bpm`, `max_heart_rate_bpm` and
   `heart_rate_samples`.

4. Reconstruct probable real routes for the remaining Timeline rides using
   local OSM bicycle routing (see [docs/routing.md](docs/routing.md)):

   ```sh
   ./rad match-timeline
   ```

   This replaces sparse anchors with `map_matched` routes and records a
   confidence. Rides that fail to match stay `approximate` and are listed.

5. Optionally improve existing map-matched Timeline routes with raw phone GPS
   signals from a Google Takeout `Timeline Edits.json` (no location data
   leaves the machine; the same local Valhalla service is used):

   ```sh
   ./rad enrich-timeline --year 2026 \
     --edits imports/timeline-edits-<date>.json --dry-run
   ./rad enrich-timeline --year 2026 --edits imports/timeline-edits-<date>.json
   ```

   Only accurate `GPS` points (≤25 m by default, at least 10 per ride) are
   considered. A ride is re-routed only if p90 distance to the raw GPS drops
   by at least 10% and at least 3 m while the matched route length is
   0.85–1.15× the raw GPS track length. Each applied ride stores its fit
   before/after, raw GPS point count, added anchors and raw-track fingerprint
   in `timeline.edits_enrichment`; rerunning with the same input is idempotent.
   Curated bike labels and other manual fields are never changed.

6. Configure bikes and rules in `bikes.yaml`, then apply them:

   ```sh
   ./rad bikes --apply
   ./rad validate
   ```

7. Generate statistics:

   ```sh
   ./rad stats --year 2026
   ```

   Outputs `reports/<year>.md` and `data/<year>.csv`. Average speed is total
   distance divided by total moving time, not the mean of ride averages.
   Unknown bike assignments are included via transparent estimates without
   modifying curated activity files: unlabeled Strava rides use Strava's
   reported default gear (`default_bike: rose`) unless the Rose-vs-city
   classifier is strongly confident about a city bike; Google Timeline rides
   use the classifier's estimate. Estimated rows are marked with `estimate:`
   sources and summarized separately in the report.

### Ride heatmap

```sh
./rad map                 # all years, http://127.0.0.1:8765/
./rad map --year 2026     # only 2026
```

This starts a local-only web app showing all rides in and around Leipzig as a
frequency heatmap (how often each road/path was ridden). Toggle ride lines to
click individual rides and see date, distance, speed, bike and route quality.
GPS/recording discontinuities (jumps >500 m, >100 km/h, backwards time or
long gaps >120 s with >40 m movement) are split into separate line runs so
multi-day recordings do not draw straight teleport lines through buildings;
the same splitting applies to heat samples and video sampling. Building the
JSON from all rides takes about 20 seconds for the current archive;
the server binds to loopback only and never uploads ride geometry. The basemap
tiles are loaded from `openstreetmap.org` and Leaflet/leaflet.heat assets from
`unpkg.com`, so the browser needs internet access; the map viewport is visible
to those services, the routes are not. Use `--port`, `--host` or `--no-open` as
needed.

### Static site / GitHub Pages

```sh
./rad site                         # build site/ (gitignored)
python3 -m http.server 8000 -d site  # preview at http://127.0.0.1:8000/
```

`rad site` builds a static site from the tracked archive without committing
generated output: an overview with ride/km totals, a dashboard of active bikes
(total km including estimated bike assignments, chain km since last
waxing/replacement and last waxing date), year cards, an interactive Leaflet
heatmap (`map.html`) using prebuilt map data, a speed histogram and gearing
coverage page (`speed.html`), a 3D Cossi lap game (`game.html` +
`data/cossi-game.json` with real DEM terrain and landmark elevations;
power/W′ stamina, realistic bicycle steering and grip, braking with ↓ or
numpad 5 for player 2, lake fall/swim/climb-back, 38 recorded GPX lap tracks
as AI opponents from `data/speed-map.json`, mutual visibility in two-player
splitscreen, satellite ground from cached Esri tiles, real OpenStreetMap
building footprints with heights and pitched roofs, OSM roads/paths/tram
rails/trees, plus landmarks including Pier 1, Aussichtsturm,
Belantis-Pyramide, Kraftwerk Lippendorf, Messe-M and Völkerschlachtdenkmal),
the same 3D game for the school route home → Werner-Vogel-Schulzentrum
(`school.html` + `data/school-game.json`, route from tracked
`data/school-route.json`; city buildings with windows, bridges, cars, trams,
buses, pedestrians, traffic lights, crosswalks, side streets, bike paths and
rails on real DEM heights, without invented trees; same controls and
splitscreen), and all `reports/**/*.md` reports rendered
client-side (plus links to the existing cluster gallery and plots). The
dashboard reads per-bike `maintenance` (`last_waxed`, `chain_installed`) from
`bikes.yaml`; those dates come from the private bike spreadsheet's "Protokoll"
tab, copied into the tracked config so CI builds do not depend on the local
spreadsheet. The speed page histogram shows time in hours per 1 km/h bin of
momentary speed (stacked by effective bike); coverage tables are time-weighted
by momentary speed as well. Speeds come from consecutive timestamped GPX
points (0.1 km/h buckets), counting 1–60 km/h edges with gaps ≤ 1800 s and
skipping stationary drift (< 1 km/h) and GPS jumps (> 60 km/h); rides without
usable GPX timing (2 of 1,255) fall back to their activity average speed. It
uses pure-Python estimated bikes and gearing assumptions documented on the
page (confirmed 38T chainrings on the city bikes; tire-width-based wheel
circumferences from 622 mm bead seat diameter: Rabeneick 47 mm tires →
2.249 m with Shimano Nexus 8 and 16T or 18T cog, BBF Vaasa 40 mm tires →
2.205 m with Shimano Nexus 3 and 18T cog; Rose GRX 820 40T: current 44 mm
tires → 2.230 m with 10–45 cassette, planned 11–30/11–34 cassettes with 32 mm
nominal tires expanding to ~35 mm real → 2.174 m effective; 80–90 rpm comfort
cadence; direct 1:1 gear highlighted), and
reports coverage and between-gears shares. The previous temporary 5 km/h
slow-ride correction has been removed. Between "all rides" and the Cossi laps,
an additional completed section removes crossing stops plus their roll-in and
acceleration phases: interior GPX stop runs at ≤ 2 km/h lasting 3–300 s and
the contiguous approach/restart edges below 15 km/h are excluded. On the
archive this removes 25,717 stops / 83.0 h of 873.4 h, raising the Rose
GRX 10–45 matching-ride coverage from 63.2 % / 7.8 % between / 29.0 % outside
to 81.1 % / 10.7 % / 8.2. A fourth, separate section before the Cossi laps
adds an estimated-power filter: steady-state cycling power is modelled from
rolling resistance (cached Valhalla surfaces for 181 rides, otherwise asphalt),
aerodynamic drag (cW·A 0.50 m² city / 0.36 m² Rose), slope from GPX elevation
or cached SRTM/Skadi DEM tiles (`work/elevation/N*E*.hgt.gz`, 1,102 rides without
GPX elevation filled; ±100 m smoothing), and assumed mass (81 kg rider with
clothes + 5 kg backpack + bike: Rabeneick 17 kg, BBF 15 kg, Rose 10 kg),
85 % drivetrain efficiency for the old waxed city hub gears and 97 % for the
new waxed Rose derailleur, no acceleration term. Sections below a fixed 50 W
(≈25 % of an assumed 200 W threshold power) are removed, keeping 391.0 h and
lifting matching Rose coverage to 86.4 % / 12.3 % between / 1.2 % outside.
The whole histogram/gearing
section is repeated below for full Cospudener See laps extracted from GPX
between consecutive closest passages of the public Strava segment
`Cossi gegen Uhrzeiger proper` (segment 13701058) start/end at the
Buszubringer (9.5–12 km counterclockwise loops, lap average ≥ 20 km/h;
warm-up, cool-down and stops outside the lap excluded; timing comes from the
activity GPX, not Strava segment efforts). An interactive Leaflet map above the
lap section (from tracked `data/cospudener-segment.json`, playback data in
`site/data/speed-map.json`) shows the segment and detected laps, lets you pick
a past ride by date/bike, play back the track with speed, and shows live gear
and 80–90 rpm comfort status. Directly below it, a second race panel plays all
detected laps simultaneously as moving points without gearing: Rose Backroad
in shades of purple, Rabeneick in blue, dark blue and black. Both playback
panels have a fullscreen button that expands the whole panel and resizes the
Leaflet map. The generated `site/` directory
is gitignored.

Real OSM game geometry is fetched once via `./rad fetch-osm` and cached under
the gitignored `work/osm/` directory (attribution © OpenStreetMap-Mitwirkende,
ODbL); the site build falls back to procedural geometry when the cache is
absent.

`.github/workflows/pages.yml` builds `site/` and deploys it as a GitHub Pages
artifact on pushes to `master` or manual dispatch; no generated site files need
to be committed. The repository was made public and Pages enabled, so the site
is live at [konradhoeffner.github.io/rad](https://konradhoeffner.github.io/rad/).
**Privacy warning:** GitHub Pages sites are publicly reachable and expose ride
heatmap/route geometry near home and work; the raw exports and scratch data
under `imports/` and `work/` remain gitignored. For private browsing use the
local `rad map`/`rad site` server over LAN/Tailscale or an access-controlled
host instead.

### Leipzig heatmap video and 32K posters

```sh
# Default 3840x2160 HEVC NVENC video + landscape and portrait 32K posters
.venv/bin/python ./rad video
# Fast 1080p draft without rendering video frames (both posters)
.venv/bin/python ./rad video --width 1920 --height 1080 --poster-only \
  --out reports/video/2025-2026-leipzig-heatmap-1080p.mp4
# Render the 1080p draft video as well (also renders both 32K posters)
.venv/bin/python ./rad video --width 1920 --height 1080 \
  --out reports/video/2025-2026-leipzig-heatmap-1080p.mp4
# Only one orientation (landscape or portrait)
.venv/bin/python ./rad video --poster-only --poster-orientation landscape
.venv/bin/python ./rad video --poster-only --poster-orientation portrait
.venv/bin/python ./rad video --year 2026  # single-year cut
```

The animated video is a 60-second chronological build-up of all archived
activity years (currently March 2025 – December 2026). Repeatedly used paths
get hotter; video heat fades exponentially with a 45-day half-life so early
routes cool down and disappear if they are not used again. The default video
is 3840×2160 at 30 fps; `--width`/`--height` select any even resolution (the
resolution label in the default output filename follows, e.g. `1080p` or
`4k`).

Writes the video and high-resolution posters under `reports/video/` (or
`--out`). These outputs are generated locally and **gitignored**, never
committed; re-run the commands above to regenerate them. Poster filenames are
independent of the draft resolution and use the DIN/ISO A aspect ratio
(√2) with a 32K long edge, so any print size can be chosen later:

- landscape: `30720×21722` → `<year-or-range>-leipzig-heatmap-poster.jpg`
  (i.e. `2025-2026-leipzig-heatmap-poster.jpg`);
- portrait: `21722×30720` → `<year-or-range>-leipzig-heatmap-poster-portrait.jpg`.

`--poster-orientation landscape|portrait|both` defaults to `both` (the two
posters are rendered sequentially). There are no A0–A4 size presets; use the
single orientation and `--poster-width`/`--poster-height` for custom pixel
dimensions. `--poster` overrides the base path; when both orientations are
rendered, the portrait file gets a `-portrait` suffix. Unlike the video, each
poster is an **all-time cumulative** heatmap (no time fade), omits the
recent-intensity legend, and has no bottom timeline rail (it is a still
image). Poster text is German: title `Konrad Fahrrad Leipzig 2025–2026`,
German attribution, and the date range `März 2025 – Dezember 2026` in the
small bottom attribution line. Its top title and stats panels are compact,
with no subtitle; the top-right panel shows only total distance and `Fahrten`
(no end-date stamp). Notable rides leaving the viewport are tagged at the map
edge with destinations from `map_annotations.yaml` (currently Halle, Machern
and Beucha). Edge tags and poster framing are shared with the video.

### Average-speed poster and traffic stops

The same `./rad video` command also renders an analogous all-time poster showing
**average speed per road section including waiting time** (default both
orientations alongside the heat posters):

```sh
# Render only the two 32K speed posters + traffic-stop CSV
.venv/bin/python ./rad video --poster-only --speed-poster-only
# One orientation / custom output
.venv/bin/python ./rad video --poster-only --speed-poster-only \
  --poster-orientation landscape --speed-poster /tmp/speed-poster.jpg
.venv/bin/python ./rad video --poster-only --speed-poster-only --offline
```

Outputs are gitignored under `reports/video/`:
`<year-or-range>-leipzig-speed-poster.jpg` (30720×21722),
`<year-or-range>-leipzig-speed-poster-portrait.jpg` (21722×30720), and
`<year-or-range>-traffic-stops.csv`. Colors run from red/orange at stops
(0 km/h) through yellow/green/cyan to white at ≥30 km/h. Moving time comes
from GPX timestamps: continuous edges outside 2–80 km/h and gaps >15 min are
skipped, routes are resampled every 10 m, and detected stop time is added to
the denominator at the stop location. Stops are interior low-speed episodes
(≤2 km/h, 10–180 s); because Strava auto-pause removes stopped time from
moving metrics but GPX timestamps still span the pause, auto-pause/time gaps
up to 180 s count as waiting, while longer pauses (>180 s) are treated as
non-traffic stops and ignored. Stops within the home geofence from
`commute.yaml` (plus 50 m buffer) are excluded. Stop episodes within 25 m are
clustered. Single-crossing off-road stops (likely breaks, not traffic lights)
are removed before the speed grid, clustering and CSV are built: each single
stop is located against the local Valhalla bicycle network (default
`http://127.0.0.1:8002`, radius 40 m); it is kept when a `road`,
`service_road` or `cycleway` edge, or a traffic control (traffic signal,
stop/yield sign, roundabout) is nearby. Repeated off-road stops are kept. If
Valhalla is unavailable the stops are kept conservatively and the CLI reports
that no road filter was applied; `--skip-road-filter` disables the check and
`--valhalla-url` overrides the service URL. The poster marks all recurrent
clusters above threshold and draws non-overlapping numeric labels
`Ø N s · N×` for up to 35 clusters with average wait ≥20 s and ≥3 crossings
(`--stop-label-min-s`, `--stop-min-crossings`, `--stop-label-limit`,
`--stop-max-wait-s`). Red-outlined labels highlight clusters averaging at
least twice the threshold. The CSV lists every cluster with ≥2 crossings with
latitude/longitude, crossings, unique activities, average/median/max/total
wait seconds and `above_threshold`. `--speed-poster` overrides the base path
(portrait gets a `-portrait` suffix when both orientations are rendered);
`--speed-poster-only` skips the video and heat posters. With no flags,
`./rad video` renders the heat video, heat posters and speed posters. The
speed legend and CSV make the auto-pause/time-gap handling explicit.

Default viewport: centre `51.292°N, 12.375°E`, height `12.5 km` (aspect follows
width/height); override with `--center-lat`, `--center-lon`, `--height-km`.
Basemap tiles are Esri World Imagery plus Esri Dark Gray Reference labels
(with muted/desaturated imagery so the heatmap dominates), cached under
`work/tiles/esri-satellite/`; route geometry is never uploaded. Encoding
defaults to NVIDIA HEVC (`hevc_nvenc`, preset `p1`, CQ 23); `--encoder` also
accepts `h264_nvenc`, `libx265` and `libx264`, with `--crf` and `--preset`.
`--poster-only` skips video frames and ffmpeg, `--offline` forbids tile
downloads. Rendering needs ffmpeg (with NVENC for the default encoder) plus
numpy, Pillow and PyYAML in the gitignored `.venv`
(`.venv/bin/pip install pyyaml numpy pillow`). On a fresh machine the Esri
basemap tiles download on first render unless a local `work/tiles/` cache
exists. Re-render the draft after framing/annotation changes.

The May–December 2025 rides came from the same Google Timeline export:

```sh
./rad import-timeline imports/timeline.json --year 2025 \
  --out imports/processed/timeline_candidates_2025.json
./rad fill --year 2025 --candidates imports/processed/timeline_candidates_2025.json \
  --report reports/reconciliation-2025.md
./rad match-timeline --year 2025 --workers 8
./rad validate --year 2025
./rad stats --year 2025
```

### Cluster analysis and graphics

Exploratory graphics and bike-separation analysis live under
[`reports/clusters/`](reports/clusters/2026-bike-separation.md). They use
optional analysis dependencies installed in a gitignored repo virtualenv:

```sh
python3 -m venv .venv
.venv/bin/pip install pyyaml numpy scikit-learn matplotlib
.venv/bin/python ./rad clusters --year 2026
.venv/bin/python ./rad clusters --year 2026 --from 2026-06-15 --to 2026-09-30 --k 3
.venv/bin/python ./rad clusters --year 2026 --bike rose,rabeneick --reduction tsne
# Cospudener See loops: ≥8 km within 2 km of the lake centre
.venv/bin/python ./rad clusters --year 2026 --near 51.2669343,12.3338537,2000 --min-near-km 8
# Purpose-oriented clusters (commute/utility vs. stop-heavy vs. longer loops)
.venv/bin/python ./rad clusters --year 2026 --features purpose --out reports/clusters/2026-purpose
# Compare between- and within-ride speed variability by bike
.venv/bin/python ./rad variability --year 2026 --out reports/clusters/2026-variability
# Heart-rate vs speed / bike-separation analysis for recorded rides
.venv/bin/python ./rad heart-rate --year 2026 --out reports/clusters/2026-heart-rate
```

Filters: `--year`, `--from`/`--to`, `--bike`, `--near LAT,LON,RADIUS_M` and
`--min-near-km`, `--features`, `--k` or `--k-min`/`--k-max` (default automatic
silhouette choice), PCA/t-SNE, and `--out`. `--features` accepts comma-separated
column names or a preset: `bike` (default) or `purpose`. Outputs per-ride
features/cluster CSV, a Markdown summary and distance/speed, PCA/t-SNE and
monthly-speed PNGs. Features include distance, distance/speed near a region
centre (`near_km`, `near_speed_kmh`), duration, average/max/p95/median speed,
time-weighted segment-speed variability (`speed_std_*`, `speed_cv`,
`speed_cv_moving`, `slow_time_fraction`), moving fraction, start hour,
weekday/weekend and straightness/loopiness.

`variability` groups rides by bike (or `--group-by month`) and reports
between-ride average-speed variance (IQR/std/CV) separately from within-ride
speed coefficient of variation (`speed_cv`), plus CSV/Markdown and 3 PNGs.
See [`reports/clusters/2026-purpose-and-variability.md`](reports/clusters/2026-purpose-and-variability.md)
for the current provisional findings. Timeline speed statistics are
interpolated between sparse anchors and are comparative only.

`heart-rate` uses the 72 recorded Strava rides with GPX heart rate (2026-09-02–2026-12-20; archive: 532 Timeline + 182 recorded rides). See [`reports/clusters/2026-heart-rate/summary.md`](reports/clusters/2026-heart-rate/summary.md): heart rate correlates with speed (r = 0.70, R² ≈ 0.49) and confirms fast/long versus slow/short ride modes, but those modes occur across both bike-availability periods and the Strava extension export carries no trusted Rose/city gear labels, so it does not justify automatic bike assignment.

### Historical weather and ride length/speed

```sh
.venv/bin/python ./rad weather
# writes reports/weather/{summary.md,weather_daily.csv,weather_rides.csv,
#   daily_distance_by_weather.png,speed_by_weather.png}
# --offline reuses the cached Open-Meteo JSON (default cache:
#   work/weather/leipzig-open-meteo.json); --refresh downloads it again;
#   --start/--end restrict the local-date range.
```

Fetches daily and hourly Open-Meteo ERA5 historical weather for Leipzig (city
centre coordinates, Europe/Berlin; source: Open-Meteo archive API) and joins
it to the curated archive without modifying any activity YAML/GPX. Daily
analyses cover every calendar day in the archive range (including zero-ride
days): daily distance, ride count, moving time and speed against temperature,
precipitation/rain, sunshine/solar radiation, snow, freezing/ice-risk and
wind. Ride-level speed uses hourly weather weighted over each ride's local
start/end window. The report includes descriptive bins, Spearman correlations,
month-year fixed-effect models, and honest caveats about seasonality, missing
days, source changes (Timeline map-matched vs recorded Strava) and the small
snow/ice sample. Current snapshot:
[`reports/weather/summary.md`](reports/weather/summary.md): warmer days and dry
sunny days have longer daily distances; rain/snow days are shorter and wet
rides slower by about 1–1.4 km/h, while temperature has no clear adjusted
speed effect.

### Early-morning commute detours

```sh
.venv/bin/python ./rad commute
# writes reports/commute/{summary.md,commute_episodes.csv,commute_length_over_time.png,commute_detour_heatmap.jpg}
```

Uses editable `commute.yaml` geofences (home, IMISE Härtelstraße 16–18,
Werner-Vogel-Schulzentrum) and chains multiple rides on the same day when the
next ride starts near the previous endpoint. Included chains start at home
06:00–09:00 local time, finish by 13:00, and end at IMISE (direct or via a
real school stop) or back home after a school stop; return trips and generic
home→home leisure loops are excluded. Shortest Valhalla bicycle baselines are
cached under gitignored `work/commute/baselines.json`; extra km is actual ride
distance minus the mandatory-stop baseline (a detour proxy, not a land-cover
classification). The summary includes Theil–Sen trends with bootstrap CIs,
same-month 2025-vs-2026 checks and source/seasonality caveats; the heatmap
shows all routes and off-baseline excursions (>300 m) on cached satellite
tiles (`--offline` uses cached tiles only). No activity YAML/GPX data is
modified.

### Overview plots

```sh
.venv/bin/python ./rad plots --year 2026 --out reports/plots/2026
```

Writes `monthly_km_weather.png` (monthly distance with Leipzig 2015–2024
Open-Meteo ERA5 average temperature and precipitation, seasons shaded),
`weekday_km_by_bike.png` (distance per effective bike and weekday, including
estimated assignments), `weekday_km_by_bike_probabilistic.png` (expected
fractional km per bike using soft probabilities), `weekday_km_by_bike_very_sure.png`
(only very-sure Rose / city-bike rides versus unknown), and
`monthly_summary.csv`. The hard-assignment chart and monthly CSV include the
same transparent estimates as `./rad stats`; probabilistic plots use the
pure-Python logistic model. Matplotlib is only needed for the plot files; output
lives in [`reports/plots/2026/`](reports/plots/2026/). Probabilistic plots are
skipped with a warning if there are too few trusted labels.

## Probabilistic bike attribution

```sh
.venv/bin/python ./rad bike-model --year 2026
# optional: --threshold 0.9, --out reports/bike-model
```

Keeps the curated YAML bike fields unchanged and computes fractional expected
shares instead of overwriting labels. Manual and Strava-gear labels are
certain; rides before Rose availability are deterministically the city bike;
all other post-availability rides (currently 305 unknown plus 41 provisional
BBF-rule rides) are scored by a pure-Python standardized logistic regression
(Rose vs city) on log distance, log duration, average speed and straightness.
The same model supplies the effective-bike estimates used by statistics,
overview plots, the site dashboard and the speed page. As extra validation,
same-day rides chained by endpoint proximity (≤ 500 m or both at home within
the commute geofence, gap ≤ 6 h) inherit a full Cospudener lap's bike when the
chain has unambiguous lap/curated evidence; curated manual/rule/Strava-gear
assignments are never overwritten and conflicting evidence skips the chain.
City probability is allocated to the city bike active that day (BBF during
the outage window, otherwise Rabeneick). This writes
`reports/bike-model/2026.md` and `reports/bike-model/2026.csv` with training
label counts, leave-one-out and month-grouped validation, standardized
coefficients, hard-vs-expected totals, a very-sure-vs-unknown table at the
confidence threshold (default 0.9), and threshold sensitivity. With the current
32 manually confirmed labels (19 Rose, 13 city), validation remains small-sample
and time-unstable: treat probabilities as uncertainty-weighted estimates for
diagrams, not reliable per-ride ground truth.

### Cornering speed analysis

`./rad corners --year 2026` detects corners from track geometry (defaults:
5 m resampling, 15 m heading window, ≥25° heading change) and summarises
cornering speed relative to whole-ride average speed and approach speed. It
accepts the same `--year`, `--from`/`--to`, `--bike`, plus `--source` (e.g.
`--source strava,intervals` to restrict to recorded tracks) and threshold
options; it writes `reports/corners/<year>/corners.csv` and `summary.md`, and
`--out` overrides the output directory. Strava and intervals.icu recorded GPX
tracks are suitable for this analysis; `reports/corners/2026-recorded/` is the
recorded-only run (182 Strava activities, 18,894 corners; BBF 5 rides and
unknown 176) and `reports/corners/2026/` is the mixed archive run (both
regenerated after the Strava import).

**Caveat for Timeline-only data:** map-matched geometry gives plausible corner
locations, but timestamps are interpolated between sparse anchors, so Timeline
corner speeds mostly reflect the local anchor-segment speed rather than real
braking. The report prints anchor-distance diagnostics and a data-quality
warning; use `reports/corners/2026-recorded/` for trustworthy cornering-speed
comparisons on recorded Strava GPX tracks.

### OSM surface enrichment

`./rad surfaces --year 2026 --source strava` sends a distance-downsampled
(20 m) track to the local Valhalla container's `/trace_attributes` endpoint
(`costing=bicycle`, `shape_match=map_snap`) and aggregates OSM `surface`
exposure per ride and per named way. Raw responses are cached under gitignored
`work/surfaces/`; the tracked run writes
`reports/surfaces/2026-recorded/{summary.md,surfaces.csv,streets.csv}`. The
latest run matched 181/182 Strava rides (one Valhalla map-match failure and 7
matched-length warnings are listed in the report), with 73,320 edge records
and 518 named ways. Off-paved fractions overlap between labeled gravel and
city rides; see the report and the research draft for details and caveats.

Manual bike corrections always win over rules and Strava gear:

```sh
./rad bike 2026-05-03T0912-strava-123456 city
```

## Current capabilities

- Strava standard archive and Bulk GPX Export extension CSV import (cycling
  activity types), GPX tracks, GPX heart-rate metrics, active movement-window
  reconciliation with route-proximity duplicate detection, and Strava gear
  labels mapped through `bikes.yaml` where present.
- Google Timeline current phone exports (`semanticSegments`, object or array)
  and legacy Takeout (`timelineObjects`) parsing.
- Merging cycling segments across stops (default: ≤ 45 min and ≤ 150 m),
  without merging across walking or other non-cycling activities. Bogus
  Google activity start/end points no longer corrupt the actual path points.
- Recorded/Timeline overlap detection (Strava and intervals.icu) using active
  movement windows, gap filling, review report, duplicate-recorded-ride
  deduplication, optional archiving of superseded Timeline/duplicate rides
  under `work/superseded/`.
- `./rad repair-gap` splices a Timeline track into a long GPS auto-pause gap
  (e.g. the 2026-07-31 Zwenkauer See / Cospudener See ride) and records
  `route.gap_repairs` metadata.
- intervals.icu sync + FIT import (`sync-intervals`, `import-intervals`) with
  a pure-stdlib FIT parser, archived heart-rate metrics and refresh of existing
  activities; Strava-sourced intervals.icu stubs are skipped.
- Local Valhalla/OSM bicycle map matching for Timeline rides (no location data
  leaves the machine), with confidence and fallback to approximate tracks.
- Timeline Edits raw-GPS enrichment (`./rad enrich-timeline`) that re-routes
  only rides where accurate raw phone GPS materially improves the fit, while
  preserving curated fields and remaining idempotent.
- Local interactive ride heatmap (`./rad map`) with toggleable ride lines and
  per-ride popups, splitting GPS teleports/time gaps to avoid false lines
  through buildings.
- Animated Leipzig heatmap video (`./rad video`) over all archived years with
  chronological build-up and exponential cooling, configurable resolution,
  HEVC NVENC GPU drafts, satellite basemap, curated edge destination tags and
  separate 32K all-time cumulative landscape and portrait posters (DIN/√2
  aspect ratio, `--poster-orientation landscape|portrait|both`; no A-size
  presets).
- Monthly distance + Leipzig climate and weekday-by-bike overview plots
  (`./rad plots`) plus a monthly CSV summary, including probabilistic expected
  bike shares and a very-sure-versus-unknown diagram.
- Early-morning commute length and detour analysis (`./rad commute`) with
  split-ride chaining, Valhalla shortest-route baselines, robust trends, CSV,
  summary and route/detour heatmaps.
- Historical weather vs daily ride length and speed analysis (`./rad weather`)
  using cached Open-Meteo ERA5 daily/hourly records for Leipzig, with CSVs,
  summary, temperature/rain/sun/snow/ice/wind plots and caveats.
- Probabilistic bike attribution report and per-ride CSV (`./rad bike-model`)
  with fractional expected km, validation metrics, very-sure threshold
  sensitivity, and honest small-sample caveats; curated YAML labels remain the
  source of truth.
- Declarative bike rules (source, weekdays, time/date window, distance, average
  speed, start/end proximity), manual overrides.
- Reusable cluster analysis with feature export, k-means, PCA/t-SNE and graphics
  for arbitrary date ranges, bikes and feature sets, including a `purpose`
  feature preset and between-/within-ride speed variability reports.
- Heart-rate vs speed/bike-separation analysis (`./rad heart-rate`) with CSV,
  report and plot for recorded rides with GPX/FIT heart rate.
- Corner detection and cornering-speed ratios (`./rad corners`), with Timeline
  timestamp-quality diagnostics.
- OSM surface enrichment through local Valhalla (`./rad surfaces`) with cached
  per-ride edge exposures, frequent-way surface mix and CSV/report outputs.
- GPX validation, consistent activity schema, Markdown/CSV statistics with an
  all-activity overview and per-bike totals including estimated unknown bikes.
- Speed histogram and gearing coverage page (`speed.html`) integrated in the
  static site, including Nexus 8 16T/18T and GRX 820 cassette comparisons.
- Unit tests with synthetic exports.

Not yet implemented:

- Review UI or map preview; currently review is via the Markdown report and
  editing/YAML commands.
- FIT/TCX parsing for Strava exports (individually downloaded GPX files and extension zips are supported; intervals.icu FIT files are supported).

## Development

Core commands need Python 3.11+ and PyYAML; media/analysis commands use the
gitignored `.venv` (numpy, Pillow, matplotlib, scipy, scikit-learn as needed):

```sh
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

See [docs/schema.md](docs/schema.md) for the record format and rule semantics,
[docs/exporting.md](docs/exporting.md) for raw exports, and
[docs/context.md](docs/context.md) for archive state and handover notes.
