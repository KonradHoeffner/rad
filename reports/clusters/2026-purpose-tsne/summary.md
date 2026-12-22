# Ride cluster analysis

- Rides analysed: **749**
- Date range: 2026-01-02 to 2026-12-21
- Features: log_distance, log_duration, avg_speed_kmh, speed_cv, slow_time_fraction, moving_fraction, weekend, hour_sin, hour_cos, log_straightness
- Clustering: k-means, k=3, silhouette=0.2237
- Projection: tsne

## Clusters

| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 132 | 6.79 | 31.0 | 12.77 | 42.08 | 27.35 | 15.5 | 1.05 | 2.28 | 25 | 0.64 | bbf: 8, rabeneick: 62, unknown: 62 |
| 1 | 336 | 3.55 | 16.1 | 13.07 | 33.33 | 23.06 | 15.8 | 0.36 | 1.39 | 24 | 1.0 | bbf: 32, rabeneick: 162, unknown: 142 |
| 2 | 281 | 16.0 | 58.0 | 16.75 | 60.64 | 33.56 | 9.8 | 0.58 | 4.52 | 17 | 1.0 | rabeneick: 112, unknown: 169 |

## Graphics

- [tsne_clusters.png](tsne_clusters.png)
- [tsne_bikes.png](tsne_bikes.png)
- [distance_speed_clusters.png](distance_speed_clusters.png)
- [monthly_speed.png](monthly_speed.png)

Timeline max/p95 speeds are derived from track timestamps; for map-matched
Timeline rides timestamps are interpolated between sparse anchors, so treat
speed features as comparative signals rather than measured maxima.
