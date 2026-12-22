# Purpose clusters and speed variability (2026 archive, re-run after intervals.icu import)

*Archive state: 749 rides (675 Timeline + 74 recorded intervals.icu/Polar rides).
88 Timeline rides covered by recorded intervals rides were archived under
`work/superseded/`. Strava June–August routes are still unavailable, and almost
all post-purchase rides remain unassigned (`unknown`), so `unknown` mixes Rose
and city-bike rides.*

## Purpose clustering

Preset `--features purpose`, fixed at **k=3** (the automatic silhouette also
selected 4 including a singleton outlier; k=3 keeps interpretable groups).
Inputs: distance, duration, average speed, within-ride speed CV, slow-time
fraction, moving fraction, weekend flag, time-of-day (sin/cos) and loopiness.

| Cluster | Interpretation | Rides | Median km | Median min | Median avg km/h | Speed CV | Loopiness | Moving fraction | Median start |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | Stop-heavy medium city outing | 132 | 6.8 | 31 | 12.8 | 1.05 | 2.28 | 0.64 | 15:30 |
| 1 | Short utility / errands / pickup | 336 | 3.6 | 16 | 13.1 | 0.36 | 1.39 | 1.00 | 15:48 |
| 2 | Longer loop: training / leisure tour | 281 | 16.0 | 58 | 16.8 | 0.58 | 4.52 | 1.00 | 09:48 |

- Recorded intervals.icu rides now contribute real GPS timestamps and speed
  variability; e.g. the longer loop cluster includes some of the fastest
  recorded outings (median max speed 60.6 km/h across the mixed group).
- All purpose clusters still contain known pre-Rose Rabeneick rides; purpose
  clusters overlap with bike identity but are not a bike classifier.

Graphics and per-ride CSV: `reports/clusters/2026-purpose/` (PCA) and
`reports/clusters/2026-purpose-tsne/` (t-SNE).

## Speed variability by current assignment

`between CV` = standard deviation / mean of whole-ride average speeds.
`within CV` = time-weighted standard deviation / mean of 1-second-plus segment
speeds inside a ride. `moving CV` excludes segments below 3 km/h.

| Group | Rides | Median km | Median avg km/h | Avg speed IQR | Between CV | Within CV (all) | Within CV (moving) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rabeneick (known, pre-Rose) | 336 | 5.3 | 14.1 | 5.3 | 0.293 | 0.49 | 0.39 |
| BBF (known) | 40 | 3.4 | 12.2 | 6.4 | 0.314 | 0.46 | 0.31 |
| Unknown (post-Rose, excl. BBF) | 373 | 9.4 | 14.7 | 5.5 | 0.302 | 0.57 | 0.38 |

Post-purchase subsets:

| Subset | Rides | Median km | Median avg km/h | Between CV | Within CV (all) | Within CV (moving) |
|---|---:|---:|---:|---:|---:|---:|
| Post, distance < 8 km | 201 | 3.8 | 12.7 | 0.298 | 0.48 | 0.36 |
| Post, distance >= 8 km | 212 | 14.9 | 15.8 | 0.285 | 0.60 | 0.40 |
| Post, average >= 18 km/h | 79 | 15.9 | 20.5 | 0.104 | 0.46 | 0.35 |
| Cospudener See loops (>=8 km in lake circle) | 48 | 32.0 | 19.1 | 0.222 | 0.57 | 0.36 |

Distance-matched comparison:

| Bin | Pre-Rose Rabeneick within CV | Post-Rose unknown within CV | Pre between CV | Post between CV |
|---|---:|---:|---:|---:|
| 0–3 km | 0.30 | 0.39 | 0.315 | 0.402 |
| 3–8 km | 0.47 | 0.52 | 0.227 | 0.228 |
| 8–15 km | 0.51 | 0.60 | 0.238 | 0.296 |
| 15+ km | 0.63 | 0.60 | 0.238 | 0.263 |

## Findings

1. **Between-ride average-speed variability remains similar**: unknown post-Rose
   CV 0.302 vs known Rabeneick 0.293 and BBF 0.314. No evidence here that Rose
   has higher inter-ride speed variability.
2. **Within-ride variability is modestly higher in raw post-purchase data**
   (0.57 vs 0.49; moving-only 0.38 vs 0.39 — nearly equal). Distance-matched
   bins increase only for 0–3 km and 8–15 km; 15+ km is slightly lower
   post-purchase (0.60 vs 0.63). Longer/faster rides naturally vary more.
3. Recorded intervals.icu rides (Sep–Dec) make speed variability measurements
   trustworthy for those dates, unlike Timeline interpolation. They still lack
   true bike labels, so the Rose-vs-city hypothesis remains confounded.
4. After bike classification, re-run
   `./rad variability --year 2026 --from 2026-09-02 --bike rose,rabeneick,bbf`
   (or add source filtering to variability) for a cleaner recorded-only
   comparison.

## Reproduce

```sh
.venv/bin/python ./rad clusters --year 2026 --features purpose --k 3 --out reports/clusters/2026-purpose
.venv/bin/python ./rad clusters --year 2026 --features purpose --k 3 --reduction tsne --out reports/clusters/2026-purpose-tsne
.venv/bin/python ./rad variability --year 2026 --out reports/clusters/2026-variability
```

Graphics are in `reports/clusters/2026-purpose/`,
`reports/clusters/2026-purpose-tsne/` and `reports/clusters/2026-variability/`.
