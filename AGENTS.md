# Agent notes

Read `README.md`, `docs/context.md`, `docs/schema.md`, `docs/routing.md` and
`docs/exporting.md` before changing data or rendering media.

- Working directory: `/home/konrad/projekte/rad`; branch `master`; remote
  `origin` is `git@github.com:KonradHoeffner/rad.git` (keep it private). Do not
  push unless the user explicitly asks; never publish.
- Use `.venv/bin/python` for anything needing numpy/Pillow/matplotlib/scipy/
  scikit-learn or the `video` command (system Python only has core deps).
  Core CLI: `./rad ...` (Python 3.11+ and PyYAML).
- Never commit `imports/` or `work/` (raw exports, API keys, Valhalla data,
  tile caches, scratch renders). See `.gitignore`.
- Data truth is `activities/<year>/*.yaml` + GPX; curated bike/manual fields
  win over rules and intervals.icu gear metadata must not auto-assign bikes.
  Recorded rides (Strava GPX, including Bulk GPX Export extension CSV with
  GPX timestamps/HR) are primary; Google Timeline fills gaps. `./rad fill
  --prune-covered` uses active movement windows and route proximity to
  deduplicate recorded rides (Strava wins over intervals; larger ride wins)
  and archive covered Timeline/duplicate rides under ignored `work/superseded/`.
  `./rad repair-gap` splices a Timeline track into a long GPS auto-pause gap
  (adds distance/moving time, leaves elapsed unchanged; see `docs/context.md`).
- After data changes run `./rad validate --year 2025`, `./rad validate --year
  2026`, `./rad stats --year 2025`, `./rad stats --year 2026`, and the unit
  suite (`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`).
- Media: video defaults to 3840×2160 HEVC NVENC with 45-day fade; posters
  default to both landscape `15360×10861` and portrait `10861×15360` 16K JPEG
  all-time cumulative heat (DIN/√2 aspect ratio, no A0–A4 presets) without the
  recent-intensity legend, timeline rail, or top subtitle. They have compact
  top panels, resolution-free filenames (`<range>-leipzig-heatmap-poster.jpg`
  and `<range>-leipzig-heatmap-poster-portrait.jpg`), and the date range
  `März 2025 – Dezember 2026` in the bottom attribution line. Use
  `--poster-orientation landscape|portrait|both` (default `both`);
  `--poster-width/--poster-height` only with a single orientation.
  Poster/overlay text is German (title `Konrad Fahrrad Leipzig 2025–2026`).
  Edge destination labels live in `map_annotations.yaml` (prefer canonical
  Strava activity IDs because covered Timeline rides are archived). Use
  `--poster-only` while iterating on posters; do not render a video unless
  asked or the draft/final is due. Generated videos/posters under
  `reports/video/` are gitignored and regenerable; never commit or push them.
  The static site (`./rad site`, default `site/`) is also generated and
  gitignored; `.github/workflows/pages.yml` is optional and not yet enabled.
  GitHub Pages is public even for private repos and would expose route
  geometry: do not push/enable Pages without explicit user agreement.
- Map/heatmap geometry: split tracks at GPS discontinuities with
  `geo.split_track_segments` (defaults: >500 m jump, >100 km/h, backwards
  time, or >120 s gap with >40 m movement) so multi-day recordings and broken
  exports do not draw false lines through buildings. Keep this splitter shared
  by map lines/heat and heatmap sampling; don't interpolate across gaps.
- Probabilistic bike attribution: `./rad bike-model --year 2026` (with
  `.venv/bin/python`) writes `reports/bike-model/<year>.{md,csv}` with soft
  expected km and a very-sure-vs-unknown summary; `./rad plots` adds expected
  and very-sure weekday charts. Curated YAML bike fields remain the source of
  truth and must not be overwritten by model predictions; labels/rules are
  manual/strava-gear trusted, pre-Rose availability deterministic, other
  post-Rose rides modeled. Keep validation caveats honest (small n, temporal
  instability).
- `docs/research-paper-bike-detection.md` is a provisional draft stub on
  automatic bicycle detection from GPX; keep its numbers consistent with the
  archive and mark untested hypotheses clearly.
- Keep repo size compact: no large generated binaries retained in history;
  `docs/context.md` records state, ownership dates and to-do plans.
