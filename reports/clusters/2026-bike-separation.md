# Bike-separation analysis (2026 archive, re-run after intervals.icu import)

Archive: **749 rides** (675 Timeline + 74 recorded intervals.icu/Polar rides
from 2026-09-02 to 2026-12-03). 88 Timeline rides covered by recorded rides
were archived. No Strava archive (June–August) yet.

Bike assignments remain limited to known period rules:

- **Rabeneick** before 2026-06-15: 336 rides (date rule).
- **BBF Vaasa** during the Rabeneick outage, 2026-10-20 to 2026-12-09, for
  rides up to 6 km: 40 rides (date + distance rule).
- **Rose**: 0 confirmed rides; purchased around 2026-06-15; intervals.icu gear
  labels are not trusted (default-bike issue), so recorded rides remain
  `unknown` until validated.
- **Unresolved**: 373 rides.

## Graphics

- All rides, PCA: [clusters](2026-all/pca_clusters.png),
  [by bike](2026-all/pca_bikes.png),
  [distance/speed scatter](2026-all/distance_speed_clusters.png)
- All rides, t-SNE: [t-SNE clusters](2026-all-tsne/tsne_clusters.png)
- Post-2026-06-15 rides: [PCA clusters](2026-post-rose/pca_clusters.png)
- Pre-Rose Rabeneick baseline: [PCA clusters](2026-pre-rose/pca_clusters.png)
- Cospudener See loops: [PCA clusters](2026-cossi/pca_clusters.png),
  [t-SNE](2026-cossi-tsne/tsne_clusters.png),
  [distance/speed scatter](2026-cossi/distance_speed_clusters.png)
- Purpose clustering: [PCA](2026-purpose/pca_clusters.png),
  [t-SNE](2026-purpose-tsne/tsne_clusters.png)

Each folder also contains `clusters.csv`, `summary.md` and projection graphics.

## What the clusters show

| Run | Rides | k / silhouette | Short, slower cluster | Long, faster cluster |
|---|---:|---|---|---|
| All 2026 | 749 | 2 / 0.250 | n=370, median 3.5 km, 12.4 km/h | n=379, median 14.0 km, 16.6 km/h |
| From 2026-06-15 | 413 | 2 / 0.237 | n=183, median 3.6 km, 12.3 km/h | n=230, median 13.8 km, 16.4 km/h |
| Up to 2026-06-14 (all Rabeneick) | 336 | 2 / 0.266 | n=178, median 3.2 km, 12.4 km/h | n=158, median 13.8 km, 16.8 km/h |

**The clusters are still ride-style clusters, not clean bike clusters.** The
same short/slow versus long/fast split exists before Rose was purchased, when
all rides are known Rabeneick. The post-purchase long/fast median (16.4 km/h)
is actually slightly below the pre-purchase baseline (16.8 km/h), so
kinematic clustering alone does not isolate Rose.

### Cospudener See loops

Region filter: 2 km around lake centre (51.26693, 12.33385), at least 8 km
ridden inside. **48 rides**, 2026-04-24 to 2026-12-03, `k=2`, silhouette 0.310:

| Cluster | Rides | Median km | Median duration | Median avg km/h | Median max km/h | Bikes |
|---|---:|---:|---:|---:|---:|---|
| 0 fast | 41 | 31.9 | 101 min | 19.5 | 65.8 | Rabeneick: 2, unknown: 39 |
| 1 slower/longer | 7 | 33.9 | 213 min | 11.0 | 56.7 | unknown: 7 |

Recorded intervals.icu tracks now contribute real max-speed/variability data
to this subset. Two pre-Rose Cossi rides are known Rabeneick; the rest are
post-purchase and likely Rose candidates, but sentiment/intent is not bike
identity yet. No Timeline Cossi ride had a whole-ride average ≥30 km/h; with
the recorded subset we can now inspect real cornering and speed profiles.

## Recorded cornering analysis

`reports/corners/2026-recorded/` restricts to the 74 recorded intervals.icu
rides (`--source intervals`): 4,888 corners, median corner/avg ratio 0.818
(unknown group, 73 rides) and corner/approach 0.846, compared with the mixed
Timeline archive where corner speed largely just echoes anchor-segment speed.
See `reports/corners/2026/summary.md` for the mixed archive and
`reports/corners/2026-recorded/summary.md` for trustworthy measured cornering.

## Reproduce

```sh
.venv/bin/python ./rad clusters --year 2026 --out reports/clusters/2026-all
.venv/bin/python ./rad clusters --year 2026 --reduction tsne --out reports/clusters/2026-all-tsne
.venv/bin/python ./rad clusters --year 2026 --from 2026-06-15 --out reports/clusters/2026-post-rose
.venv/bin/python ./rad clusters --year 2026 --near 51.2669343,12.3338537,2000 --min-near-km 8 --out reports/clusters/2026-cossi
./rad corners --year 2026 --source intervals --out reports/corners/2026-recorded
```
