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
- Media: video defaults to 3840×2160 HEVC NVENC with 45-day fade; poster
  defaults to 16K JPEG all-time cumulative heat without the recent-intensity
  legend, timeline rail, or top subtitle; it has compact top panels, a
  resolution-free filename (`<range>-leipzig-heatmap-poster.jpg`), and the
  date range `April 2025 – Dezember 2026` in the bottom attribution line.
  Poster/overlay text is German (title `Konrad Fahrrad Leipzig 2025–2026`).
  Landscape German DIN A presets at 300 DPI use `--poster-size A0|A1|A2|A3|A4`
  (filenames add `-A0` etc.; A0 14043×9933, A1 9933×7016, A2 7016×4961),
  keeping the 16:9 16K default otherwise. Edge destination labels live in
  `map_annotations.yaml` (prefer canonical Strava activity IDs because covered
  Timeline rides are archived). Use `--poster-only` while iterating on the poster;
  do not render a video unless asked or the draft/final is due. Generated
  videos/posters under `reports/video/` are gitignored and regenerable; never
  commit or push them. The static site (`./rad site`, default `site/`) is also
  generated and gitignored; `.github/workflows/pages.yml` is optional and not
  yet enabled. GitHub Pages is public even for private repos and would expose
  route geometry: do not push/enable Pages without explicit user agreement.
- `docs/research-paper-bike-detection.md` is a provisional draft stub on
  automatic bicycle detection from GPX; keep its numbers consistent with the
  archive and mark untested hypotheses clearly.
- Keep repo size compact: no large generated binaries retained in history;
  `docs/context.md` records state, ownership dates and to-do plans.
