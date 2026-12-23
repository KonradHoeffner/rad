# Archive context and handover

State as of 2026-12-22 (after Strava Bulk GPX export integration, Timeline
backup restore, new manual bike labels, map jump cleanup and probabilistic bike
attribution report). This file preserves the human/agent context that is not
obvious from the data itself. Keep it current when plans or ownership facts
change.

## What is in the archive

- `activities/` and `activities/<year>/tracks/` are the curated source of
  truth: one YAML + GPX per ride. `data/<year>.csv`, `reports/<year>.md`,
  `reports/plots/`, `reports/bike-model/`, `reports/clusters/`,
  `reports/corners/`, `reports/surfaces/`, `reports/commute/` and
  `reports/weather/` are reproducible outputs.
- **2025:** 541 rides, 5,301.8 km, all Google Timeline (`map_matched`, bike
  Rabeneick). Earliest retained Timeline data starts 2025-03-08; first ride is
  2025-03-09.
- **2026:** **714 activities, 7,792.4 km overall**: 532 Timeline (529
  `map_matched` / 4,293.0 km, 3 `approximate` / 11.5 km) and 182 recorded
  Strava GPX rides (3,487.9 km; heart-rate metrics from GPX extensions on 72
  rides). Resolved bikes: 409 rides / 3,835.5 km — Rabeneick 349 rides /
  3,014.9 km, BBF Vaasa 41 rides / 145.4 km, Rose Backroad 19 rides /
  675.2 km; 305 rides / 3,956.9 km have no resolved bike yet.
  Manual labels post-Rose currently total 32 rides: 19 Rose and 13 Rabeneick.
  The 2026-12-20..22 batch added 7 manual Rabeneick/city labels (5 Strava +
  the two 2026-12-22 evening Timeline rides), with Strava titles such as
  `[Abeneick]`/`abeneick` supporting city-bike interpretation. The 41 BBF
  Vaasa rides remain provisional outage-rule assignments (not manually
  verified).
- **Combined:** 1,255 rides, 13,094.2 km (generated poster locally in
  `reports/video/`, gitignored). Current archive totals are
  `13.094 km · 1.255 Fahrten`; render both landscape and portrait posters
  with the current code after label/geometry changes.
- **Strava integration (2026-12-22):** imported 190 cycling rides from the
  Bulk GPX Export Chromium extension zip
  (`imports/strava_gpx_2026-12-22.zip`; 200 activities including 10
  non-cycling; date range 2026-06-27..2026-12-22). The extension CSV has
  `Sport/File/Title/Time/Distance/Elevation` but no gear column and no
  start-date column; start/end come from GPX timestamps, `Time` is moving time,
  distance/elevation are formatted strings, and `gpxtpx:hr` gives heart rate.
  A further 44 extension downloads reported `Failed: All 44 downloads failed.
  First error: Strava has no GPX` — retry later (possibly extension/selection
  issue); they are not in the archive yet.
- **Reconciliation:** `./rad fill --year 2026 --prune-covered` archived 147
  covered Timeline rides, archived 82 recorded duplicates (all 74 intervals.icu
  Polar FIT rides plus 8 shorter Strava duplicate recordings), and applied 28
  Timeline prefix/suffix extensions (24 prefix, 4 suffix) to recorded rides.
  The post-restore Timeline export added two 2026-12-22 Timeline rides
  (`16:43` 3.769 km, `19:11` 3.774 km) and one prefix extension (+0.277 km /
  3:31) to Strava ride `2026-12-22T1049-strava-21429657443` from candidate
  `2026-12-22T1046-timeline-1853af36eb`. Remaining recorded rides are 182
  Strava; remaining Timeline rides 532. Earlier new Timeline rides
  `2026-09-29T1600-timeline-343a102d42` (0.365 km, 2:06) and
  `2026-10-11T1614-timeline-0ce57f1f97` (8.954 km, 28:14) were map-matched;
  3 old Timeline rides remain approximate
  (`2026-02-09T1432-timeline-87e6cde2fc`,
  `2026-02-11T1009-timeline-e37ddf027f`,
  `2026-03-03T1556-timeline-b7fabfd050`).
- **History limit / restore note (2026-12-22):** Google moved Timeline history
  to the old Galaxy S9+ (`SM-G965F`) on 2024-12-23, then its March 2025
  deletion bug wiped most pre-2025 history; importing that phone's encrypted
  Timeline backup (last backup 2025-04-11) on the Poco F7 Pro restored only
  2025-03-08..2025-04-02 (51 rides, March 9–April 2), not 2024. The valid
  export was `timeline2(1).json` — the first `timeline2.json` download was
  0 bytes — now kept as `imports/timeline-2026-12-22-post-restore.json`.
- **Weather snapshot (2026-12-23):** `./rad weather` fetches cached
  Open-Meteo ERA5 daily/hourly records for Leipzig (2025-03-09..2026-12-22;
  raw cache under gitignored `work/weather/`) and writes `reports/weather/`.
  Across 654 calendar days (529 active, 1,255 rides), warm/dry/sunny days
  have longer daily distances; rain/snow days are shorter and wet rides are
  ~1–1.4 km/h slower. Adjusted within-month models show +4.8 km/day per 10 °C
  and −3.6 km on rain days, while temperature has no clear adjusted speed
  effect; seasonality, missing days, source mix and small snow/ice samples
  are documented caveats.
- **Recorded vs Timeline policy:** complete Strava GPX rides win over Google
  Timeline; when Timeline has extra start/end coverage it extends the Strava
  ride (subject to continuity/speed plausibility checks). Overlap matching
  uses active movement windows (stationary gaps/multi-day recording pauses do
  not count as coverage), and duplicate recorded rides are grouped by
  overlapping active windows + spatially matching routes (median proximity
  ≤120 m). Winner priority: Strava > intervals.icu, then longer distance /
  moving time. Duplicate losers are moved to `work/superseded/<UTC>/`;
  manual bike labels and missing HR metrics are carried to the winner.
  `validate` checks Timeline-vs-recorded overlap on active windows and
  `fill --prune-covered` archives duplicates. Four multi-day Strava
  activities (`20072505323`, `20277666249`, `20335933634`, `20425012064`)
  were retained as winners over 8 shorter duplicate Strava recordings; their
  long stationary gaps are handled by the active-window matching.
- **GPS discontinuity cleanup (map/heat/video):** `geo.split_track_segments`
  splits tracks at edges with distance >500 m, speed >100 km/h, backwards time,
  or >120 s gaps with >40 m movement (same-time jumps >40 m are also cut when
  timestamps vary; distance-only jumps work for untimed Timeline tracks).
  `mapapp` emits LineString/MultiLineString runs, computes heat per run, and
  recursively handles nested bounds; `heatmap_video.sample_route` samples
  valid runs without bridging teleports and keeps monotonic timing over valid
  distance. Long building-crossing teleport lines are gone; the two old
  approximate 2-point Timeline activities (`2026-02-09T1432-timeline-87e6cde2fc`,
  `2026-02-11T1009-timeline-e37ddf027f`) are omitted from map lines/heat
  because each becomes only single-point runs. Residual >20 m building overlaps
  are 10 short local dense-GPS segments (~20–40 m) in 9 rides, not long
  teleports.
- intervals.icu gear metadata is reference only and never auto-assigns bikes.

## Bike and device timeline

- **Rabeneick** (city bike): the only regular bike from the archive start
  through 2026-06-14 (rule `before-rose-rabeneick`). Broke down midday
  2026-10-19; the single morning ride that day stays Rabeneick. Out of action
  through 2026-12-09; its wheels were swapped back from BBF on the evening of
  2026-12-09, so it is usable again from 2026-12-10 (`active_until: null`).
- **Rose Backroad** (gravel): first ride 2026-06-15, active. No automatic rule
  assigns Rose yet; 19 manually confirmed Strava rides (including explicit
  Strava titles such as `rose`) are assigned `rose` manually as of 2026-12-22.
  Rabeneick manually confirmed city rides now total 13 (including 2026-12-20..22
  titles/labels such as `[Abeneick]`/`abeneick`). The extension export has no
  gear column; further labels or a classifier must supply the rest.
- **BBF Vaasa** (city bike): substitute during the Rabeneick outage from
  2026-10-20 through 2026-12-09. Provisional rule
  `rabeneick-outage-short-bbf` assigns rides ≤ 6 km in that window to BBF;
  longer rides in the window were often Rose but remain heuristic pending
  better labels. After the 2026-12-09 evening wheel swap BBF is not drivable
  and never used again (`active_until: 2026-12-09`).
- **Timeline device/history:** retained Timeline starts 2025-03-08 (first
  ride 2025-03-09; restored from the old S9+ backup on 2026-12-22); older
  history was lost after 2024-12-23. 2025 has Timeline-only data; 2026 also
  has recorded Strava GPX (182 kept) and earlier intervals.icu/Polar FIT rides
  (74 imported; all archived as duplicates of Strava rides).
- **Wahoo:** no separate Wahoo export is tracked in this archive; recorded
  rides come in via Strava GPX or intervals.icu/Polar FIT. If a Wahoo device
  export is added later, it should enter as recorded GPX and be reconciled
  with the same duplicate rules.
- **Bike assignment policy:** manual > rules > Strava gear alias > `unknown`.
  Never auto-assign from unreliable intervals.icu gear intervals.

## Timeline Edits enrichment and gap repair

`./rad enrich-timeline --year 2026 --edits <Timeline Edits.json>` parses raw
GPS positions from Takeout edits, requires ≥10 accurate `GPS` points (≤25 m)
per ride, and re-routes only when p90 fit to raw GPS improves by ≥10% and ≥3 m
while route/raw distance is 0.85–1.15×. Curated fields are untouched; reruns
with the same raw-GPS fingerprint are skipped (`timeline.edits_enrichment`).
Applied to 4 rides on 2026-12-22:
`2026-07-29T2313-timeline-1f0b747f0c`,
`2026-07-31T0840-timeline-3d4cf1e81c`,
`2026-07-31T1015-timeline-97f46c8f1f`,
`2026-07-31T1611-timeline-9949bf05fa`. Five other candidates were rejected
(route too long vs raw GPS or insufficient p90 improvement).

The Timeline ride `2026-07-31T1611-timeline-9949bf05fa` was later archived when
covered by Strava, but its tracked GPX was used to repair a real auto-pause
gap in Strava ride `2026-07-31T0832-strava-19545556880` (`Genug für heute`,
100.24 km): the recording paused at 17:15:04 local south of Cospudener See and
did not resume until 18:09:11 near the west/south side of Zwenkauer See
(3247 s, 3774 m straight gap). `./rad repair-gap --year 2026
2026-07-31T0832-strava-19545556880 2026-07-31T1611-timeline-9949bf05fa`
inserted 490 Timeline points / 10.737 km into the GPX and updated the ride to
111.263 km, moving 20,134 s, elapsed 40,859 s, avg 19.89 km/h, plus a suffix
Timeline extension (+0.286 km / 256 s). Metadata is in `route.gap_repairs`.
Repairing a GPX gap grows moving time but does not change elapsed wall time.

## Video and poster state

- `src/rad/heatmap_video.py` renders both. Default viewport centre
  `51.292, 12.375`, height `12.5 km`; Cospudener See south shore sits just
  above the progress rail and the northern empty margin is trimmed.
- Basemap: Esri World Imagery + Esri Dark Gray Reference labels, muted
  (imagery saturation 0.42, brightness 0.68, contrast 1.04), cached under
  gitignored `work/tiles/esri-satellite/`. Edge destination tags come from
  `map_annotations.yaml` (Halle, Machern, Beucha; the uncertain neighbour trip
  is intentionally omitted). Annotations now point at canonical Strava
  activity IDs because covered Timeline IDs are archived.
- Video defaults: 3840×2160, 30 fps, 60 s, all archive years, 45-day fade,
  `hevc_nvenc` preset `p1` CQ 23 (`-tune ll -rc vbr -b:v 0 -tag:v hvc1`).
  `--width/--height` change resolution and filename label; `--encoder`,
  `--crf`, `--preset`, `--half-life-days`, `--duration`, `--fps`, viewport
  flags and `--offline` are available.
- Posters: both orientations render separately at DIN/ISO A aspect ratio
  (√2) with a 16K long edge — landscape `15360×10861` (default filename
  `reports/video/<year-or-range>-leipzig-heatmap-poster.jpg`) and portrait
  `10861×15360` (`...-leipzig-heatmap-poster-portrait.jpg`). They use 2× tile
  zoom capped at z16, all-time cumulative heat (no time decay), no
  recent-intensity legend, no bottom timeline rail (still image), compact top
  title/stats panels, routes 30% thinner than video
  (`POSTER_ROUTE_WIDTH_FACTOR = 0.7`, kernel brightness compensated), same
  viewport/edge labels. Edge tags anchor at the actual route boundary crossing
  nearest the furthest point (fixes the Halle tag floating far from its ride)
  and avoid top HUD panels. `--poster-orientation landscape|portrait|both`
  defaults to `both`; explicit `--poster-width/--poster-height` require a
  single orientation. `--poster` overrides the base path; with both
  orientations the portrait file gets a `-portrait` suffix. There are no
  DIN A0–A4 presets or `--poster-size` flag.
- Poster and overlay text are German: title `Konrad Fahrrad Leipzig
  2025–2026`, date range `März 2025 – Dezember 2026` in the small bottom
  attribution line (not as a top subtitle), German months, stats
  `13.094 km · 1.255 Fahrten`; poster top-right has no end-date stamp.
  `--poster-only` skips the video; `--poster-width/--poster-height` override
  size for one orientation and `--poster` overrides path
  (`.jpg`/`.png`/`.webp`). Re-render both posters locally and inspect layout
  after changes; old local A0/A1/A2 preview files should not be kept.
- **Generated media (gitignored):** `reports/video/*` (MP4/WebM videos,
  poster JPEG/PNG/WebP) is reproducible with `./rad video` and intentionally
  not tracked in Git or pushed. Local copies may exist from previews but are
  disposable; re-render with `--poster-only` or a video run as needed. On a
  fresh PC, tiles re-download under `work/tiles/esri-satellite/` unless the
  cache was copied locally. Local `2025-2026-leipzig-heatmap-1080p.mp4` is an
  older draft and can be overwritten when a new video is wanted.

## Probabilistic bike attribution

- `./rad bike-model --year 2026` (run with `.venv/bin/python`; scikit-learn is
  optional and only required for this command/plots) writes
  `reports/bike-model/2026.md` and `2026.csv` without changing activity YAML
  bike fields. `./rad plots` writes
  `weekday_km_by_bike_probabilistic.png` (expected fractional km per exact
  bike) and `weekday_km_by_bike_very_sure.png` (very-sure Rose / city bike
  versus unknown) alongside the existing hard-assignment chart.
- Method: trusted `manual`/`strava_gear` labels are exact certainty; rides
  before Rose `active_from` (2026-06-15) are deterministically Rabeneick; all
  other post-availability rides (currently 305 unknown + 41 provisional BBF
  rule rides) are scored with standardized L2 logistic regression (C=0.2;
  features log distance, log duration, average speed, straightness) for Rose
  vs city. City probability is assigned to the city bike active on that date:
  BBF during 2026-10-20..2026-12-09, otherwise Rabeneick. Manual/rules remain
  the YAML source of truth; soft probabilities are analysis-only.
- Current 2026 results: 32 trusted labels (19 Rose, 13 city); coefficients
  log_distance 0.4644, log_duration 0.4589, avg_speed 0.2483, straightness
  0.2347, intercept 0.4911. LOO accuracy 0.688, AUC 0.765, log loss 0.540,
  Brier 0.182; month-grouped accuracy 0.531, AUC 0.668, log loss 0.634,
  Brier 0.223. Expected soft totals: Rose 150.75 rides/3,131.0 km, Rabeneick
  501.05/4,197.5 km, BBF 62.21/463.8 km (sums to 714/7,792.4 km). At threshold
  0.9 very-sure totals: Rose 20/751.0 km, city 382/3,060.6 km, unknown
  312/3,980.9 km; threshold 0.8 gives far more model coverage (21 Rose/939.7 km,
  116 city/335.6 km, 209 unknown/2,827.1 km model-only). Caveat: small n=32,
  semi-trusted labels and weak temporal generalization mean probabilities are
  indicative uncertainty weights, not reliable per-ride ground truth; the
  very-sure view is deliberately conservative.

## Static site / GitHub Pages

- `./rad site` (default output `site/`, gitignored) builds a reproducible static
  site: overview/years, active-bike dashboard (total km, chain km since last
  waxing and chain replacement, last waxing date from `bikes.yaml`
  `maintenance` fields sourced from the bike spreadsheet's "Protokoll" tab),
  interactive `map.html` + `data/map-data.json`, Markdown report viewer
  (`report.html` loading `reports/**/*.md` with marked from CDN and rewriting
  relative report images), and copied report assets/gallery.
- `.github/workflows/pages.yml` builds and deploys `site/` as a Pages artifact
  on pushes to `master` or manual dispatch. No generated site output is in Git.
- **Not enabled.** GitHub Pages sites are public even from a private repo
  (private-repo Pages needs GitHub Pro or higher; access-controlled Pages needs
  GitHub Enterprise Cloud org). Publishing the full site exposes ride geometry
  near home/work. The workflow is tracked, but repository Pages is disabled
  (`has_pages=false`; recent workflow runs fail at `configure-pages`) and
  `https://konradhoeffner.github.io/rad/` returns 404. Decide whether public
  exposure is acceptable before enabling Pages; alternatives are local/LAN/
  Tailscale serving or an authenticated host (e.g. Cloudflare Access).

## Research paper

`docs/research-paper-bike-detection.md` is a short draft stub on automatic
bicycle detection from GPX routes. It documents motivation, related work,
semi-trusted label methodology (default-bike prior), sample sizes (Timeline
532 in 2026 / 541 in 2025; Strava 190 imported / 182 after dedupe;
intervals.icu/Polar 74 superseded; no separate Wahoo export), the three bike
models (Rose Backroad gravel, Rabeneick city, BBF Vaasa city), and preliminary
feature findings. It is intentionally provisional and not a peer-reviewed
result.

## Raw exports (gitignored, never commit)

- `imports/strava_gpx_2026-12-22.zip` (Bulk GPX Export Chromium extension;
  200 activities / 190 cycling; 44 further downloads failed with `Strava has
  no GPX` and remain a retry item).
- `imports/timeline.json` (pre-restore 2026 phone export),
  `imports/timeline-2026-12-22-post-restore.json` (valid post-restore export
  from `~/Downloads/timeline2(1).json`), `imports/processed/timeline_candidates.json`
  and `..._2025.json`, `imports/intervals/` (metadata + FIT files),
  `imports/timeline-edits-20261222.json` (copied from the 2026-12-22 Takeout).
- Re-download/export steps are in [exporting.md](exporting.md). Put new raw
  exports only under `imports/`; never move them into tracked paths.
- `work/` is scratch/cache: Valhalla PBF/tiles (~15 GB), Esri tile cache,
  superseded Timeline/Strava/intervals YAML+GPX under `work/superseded/`,
  previews. It is gitignored and reproducible, not part of persistence.

## Resume on another Arch Linux + NVIDIA PC

1. Clone this repository from `git@github.com:KonradHoeffner/rad.git` (or use
   this local checkout; `origin` is already configured for private sync). Keep
   the GitHub repository private. Verify `git status` is clean and
   `git count-objects -vH` stays compact.
2. Core tooling: Python 3.11+ and PyYAML. Analysis/media tooling lives in the
   gitignored `.venv`:
   ```sh
   python3 -m venv .venv
   .venv/bin/pip install pyyaml numpy pillow matplotlib scipy scikit-learn
   ```
3. Video: install ffmpeg with NVIDIA NVENC support and NVIDIA drivers; check
   `nvidia-smi` and `ffmpeg -hide_banner -encoders | grep nvenc` (RTX 5070
   supports `hevc_nvenc`). Tiles cache under `work/tiles/esri-satellite/` and
   re-download on demand unless `--offline`.
4. Routing: local Valhalla container `rad-valhalla` on `127.0.0.1:8002` with
   OSM PBF under `work/valhalla/`; setup and rebuild commands are in
   [routing.md](routing.md). The PBF and tiles are not in Git.
5. intervals.icu: `source ~/.zshrc.local` (provides `INTERVALS`), never commit
   the key. Commands are in [exporting.md](exporting.md).
6. Verify after resuming:
   ```sh
   ./rad validate --year 2025 && ./rad validate --year 2026
   PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
   ```

## Next / to-do

- [ ] Retry the 44 Strava extension activities that failed with
      `Strava has no GPX` (exactly 200 were exported; maybe another page/API
      limit or transient failure).
- [ ] Replace provisional bike rules with manual labels or real gear labels
      from a complete Strava archive/export; review the 305 unresolved-bike
      rides plus the 41 provisional BBF-rule rides (especially
      2026-10-20..2026-12-09 long rides and post-2026-12-10 rides). Add more
      trusted labels and regenerate `./rad bike-model`/`./rad plots`; the
      probabilistic model is currently small-sample (32 manual labels).
- [ ] Update/refresh stale exploratory cluster summaries (several still quote
      the pre-Strava 749-ride archive) or mark them historical; re-run
      `./rad clusters` variants as needed.
- [ ] Approve the poster layout and render any desired final video cut; render
      and inspect the new landscape `15360×10861` and portrait `10861×15360`
      posters locally (no DIN A presets remain).
- [ ] Keep `reports/<year>.md`, `data/<year>.csv` and source/docs in sync
      after data changes (`./rad stats --year YYYY`, `./rad validate`).
- [ ] Expand the research-paper draft with a manual verification set and
      date/route-grouped classifier experiments; current 32-label logistic and
      soft-attribution results are documented but remain exploratory.
- [ ] Regenerate gitignored `reports/video/` outputs locally when needed; do
      not add them to Git.
- [ ] Decide on public GitHub Pages exposure vs private hosting; site builder +
      workflow are ready but Pages is not enabled and nothing was pushed.

## Repository hygiene

- Remote `origin` is private `git@github.com:KonradHoeffner/rad.git`; no tags.
  Routes reveal home/work habits — never make the repo public or push without
  the user's explicit go-ahead.
- Never commit `imports/`, `work/`, `site/`, `.venv/`, OSM PBF/Valhalla data,
  API keys, tile caches, generated videos/posters, or scratch renders. Only curated
  YAML/GPX, source, tests, and compact reports/plots belong in Git. Videos and
  posters under `reports/video/` are reproducible and gitignored.
- History is one compact archive commit locally; avoid keep-growing binary
  history.
