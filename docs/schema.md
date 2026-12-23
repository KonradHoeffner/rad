# Activity and bike schema

## Activity files

One YAML file per ride at `activities/<year>/<id>.yaml`. `<id>` is the local
start minute plus source, e.g. `2026-05-03T0912-strava-123456` or
`2026-05-03T1700-timeline-a1b2c3d4e5`.

```yaml
schema: 1
id: 2026-05-03T0912-strava-123456
source: strava                    # strava | timeline | intervals
source_id: "123456"               # Strava activity ID or stable Timeline hash
name: Morning Ride                # may be null for Timeline rides
activity_type: Ride
start: 2026-05-03T09:12:00+02:00
end: 2026-05-03T10:03:00+02:00
gear: "City bike"                 # raw Strava gear label, if present
bike: city                        # key from bikes.yaml or "unknown"
bike_source: strava_gear          # strava_gear | rule:<id> | manual | unknown
route:
  file: tracks/2026-05-03T0912-strava-123456.gpx
  quality: recorded               # recorded | map_matched | approximate | virtual | unavailable
  confidence: high                # high | medium | low | n/a
metrics:
  distance_km: 12.4
  moving_time_s: 2610
  elapsed_time_s: 3060
  elevation_gain_m: 45.0
  avg_speed_kmh: 17.1
  speed_quality: measured         # measured | estimated
  avg_heart_rate_bpm: 112         # optional, recorded FIT or GPX heart rate
  max_heart_rate_bpm: 148
  heart_rate_samples: 2282
```

A recorded ride extended during Timeline reconciliation keeps quality
`recorded` (the recorded core is unchanged) and adds a `route.extensions` list
documenting each consumed Timeline candidate, whether it was prepended
(`prefix`) or appended (`suffix`), its added distance/duration, boundary gap,
average speed and Timeline cycling probability. The GPX track is rewritten to
contain prefix + recorded core + suffix, and start/end/metrics are updated.

When a GPS recording paused and failed to resume (a long time/distance gap in
the recorded GPX), a Timeline candidate covering that gap can be spliced into
the track with `./rad repair-gap`. The repaired activity keeps route quality
`recorded` and records the splice in `route.gap_repairs`; distance and moving
time increase by the repaired segment, while elapsed wall time stays unchanged
because the GPX gap already spans it:

```yaml
route:
  file: tracks/2026-07-31T0832-strava-19545556880.gpx
  quality: recorded
  confidence: high
  gap_repairs:
    - timeline_id: 2026-07-31T1611-timeline-9949bf05fa
      timeline_quality: current
      timeline_source: activities/2026/tracks/2026-07-31T1611-timeline-9949bf05fa.gpx
      gap_start: '2026-07-31T17:15:04+02:00'
      gap_end: '2026-07-31T18:09:11+02:00'
      gap_before_s: 3247
      gap_before_m: 3774.3
      repair_distance_km: 10.737
      repair_duration_s: 3247
      boundary_distance_m: [146.1, 0.6]
      route_points_added: 490
```

intervals.icu activities additionally contain an `intervals` block with raw
source/device/gear metadata; intervals gear is reference only and not used for
bike assignment automatically. When the FIT session contains heart rate, the
average/maximum bpm and number of HR samples are stored in `metrics`; existing
activities can be backfilled with `./rad import-intervals --refresh-metrics`
without overwriting curated bikes or route extensions. Timeline activities additionally contain a `timeline` block with the original
segment time ranges, stop gaps, and Google's reported distance (reference only).
`route.file` is relative to the activity's year directory. Timeline anchors are
taken from Google's hourly `timelinePath` points; activity start/end values are
only used as fallback or when they agree with the path, because they are often
recorded at the wrong location. Adjacent cycling segments are merged across
stops of up to 45 minutes when their endpoints are within 150 m and no walking
or other non-cycling activity happened in between.

When a Timeline route is improved with accurate raw phone GPS from a Google
Takeout `Timeline Edits.json`, the `timeline` block gains an
`edits_enrichment` record (and `timeline.anchors` is updated with the merged
raw points). Curated fields such as `bike`, `bike_source` and `name` are left
untouched:

```yaml
  edits_enrichment:
    source: Google Timeline Edits (raw GPS)
    gps_points: 108                  # accurate raw GPS positions in the ride interval
    added_anchors: 108               # new anchors merged into the Timeline anchors
    fit_median_m_before: 3.1         # route-to-raw-GPS fit before enrichment
    fit_p90_m_before: 56.9
    fit_median_m_after: 2.6
    fit_p90_m_after: 7.4
    raw_track_km: 23.235             # plausible raw GPS path length
    fingerprint: 23209f627ca6        # raw-GPS fingerprint for idempotent reruns
```

Only rides with at least 10 accurate `GPS` points (≤25 m accuracy by default)
are candidates. A proposal is accepted only when p90 fit improves by at least
10% and at least 3 m, and the matched route length is 0.85–1.15× the raw GPS
track length. Rejected proposals are reported but leave the activity and GPX
unchanged; an identical raw-GPS fingerprint is skipped on rerun.

## Provenance and quality

- **Strava**: route quality `recorded`, speed quality `measured`; values come
  from the Strava export (distance in km, times in seconds). The importer reads
  both the standard Strava bulk archive (`activities.csv` + track files) and the
  Strava Bulk GPX Export Chromium extension format (`Sport`/`File`/`Title`/`Time`/
  `Distance`/`Elevation` because that CSV has no start clock, start/end come
  from the first/last GPX timestamps, `Time` is moving time). GPX heart-rate
  extensions (`gpxtpx:hr`) provide `avg_heart_rate_bpm`,
  `max_heart_rate_bpm` and `heart_rate_samples`. The extension export has no
  gear column, so bike rules/manual labels apply. Recorded rides are matched
  and deduplicated using active movement windows from their GPX timestamps plus
  time-interpolated route proximity; stationary pauses in multi-day recordings
  do not count as overlap.
- **intervals.icu (Polar/device FIT)**: route quality `recorded`, speed quality
  `measured`; raw GPS records from the FIT file are written as GPX, distance and
  timing come from the FIT session (falling back to the API metadata).
- **Timeline (provisional)**: route quality `approximate`, confidence `low`,
  speed quality `estimated`. The GPX currently contains the sparse Timeline
  anchors. Moving time is elapsed time minus explicit stop gaps between merged
  cycling segments. Distance is geodesic length along the anchors and therefore
  a lower bound until the route is corrected.
- **Timeline (after routing)**: route quality becomes `map_matched` with a
  confidence from the matcher; distance is the length of the corrected route,
  moving time stays the Timeline estimate, and speed remains `estimated`. The
  route block gains routing provenance, for example:

  ```yaml
  route:
    file: tracks/2026-05-03T1700-timeline-a1b2c3d4e5.gpx
    quality: map_matched
    confidence: high
    routing:
      engine: valhalla
      costing: bicycle
      method: trace_route     # or ordered_route fallback
      anchors: 11             # anchors actually retained
      removed_anchors: 0      # >0 after fallback outlier cleanup
      legs: 1
      detour_ratio: 1.18
  ```

  Rides whose match fails remain `approximate`.
- **Virtual rides**: route quality `virtual`, no GPX.
- **Outdoor rides without an exportable track**: `unavailable`.

`./rad validate` checks schema, unique IDs/source IDs, bike registration,
route file readability, average-speed consistency, and that no Timeline activity
overlaps the active movement window of a recorded Strava/intervals ride by more
than 60 seconds. Duplicate recorded rides (for example Strava copies of old
intervals.icu/Polar rides or overlapping recordings) are detected by
`./rad fill --prune-covered` from active-window overlap plus route proximity and
archived under gitignored `work/superseded/`.

## Bikes and rules

`bikes.yaml`:

```yaml
bikes:
  city:
    name: City bike
    type: city
    aliases: ["City bike", "Stadtrad"]
    active_from: 2026-01-01
    active_until: null
  road:
    name: Road bike
    type: road
    aliases: ["Road bike"]

default_bike: road
rules:
  - id: commute-city
    bike: city
    when:
      source: strava
      weekdays: [0, 1, 2, 3, 4]       # Monday=0
      time_from: "06:00"
      time_to: "09:30"                 # local start time, inclusive
      start_near: {lat: 51.34, lon: 12.37, radius_m: 300}
      max_distance_km: 8
```

Assignment priority:

1. `bike_source: manual` — never changed automatically.
2. First matching rule in `rules` — can correct a Strava recording that used the
   default bike.
3. Strava gear label resolved via bike key, name or alias.
4. `unknown` — stored in curated YAML, but statistics/site/plots fill it via
   transparent estimates (`estimate:` sources) without modifying activity files:
   unlabeled Strava rides default to `default_bike` unless the classifier is
   strongly confident about a city bike; Timeline rides use the classifier.

Supported `when` keys: `source`, `activity_type`, `weekdays`, `time_from`,
`time_to`, `date_from`, `date_to`, `min_distance_km`, `max_distance_km`,
`min_avg_speed_kmh`, `max_avg_speed_kmh`, `start_near`, `end_near`. All conditions in a rule must hold. Proximity uses the
first/last GPX point.

Use `./rad bike <activity-id> <bike-key>` for a manual assignment, then run
`./rad bikes --apply` (it will preserve the manual choice).

## Statistics conventions

- Per-bike average speed = sum of distance / sum of moving time.
- Timeline moving times and speeds are estimates and remain marked as such in
  the data-quality section.
- Elevation is summed where present; missing elevation is reported as `—`, not
  as zero.
- Unknown-bike activities are excluded from resolved totals and listed in their
  own section.
