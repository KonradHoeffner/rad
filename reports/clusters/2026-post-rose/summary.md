# Ride cluster analysis

- Rides analysed: **413**
- Date range: 2026-06-15 to 2026-12-21
- Features: log_distance, log_duration, avg_speed_kmh, max_speed_kmh, median_speed_kmh, moving_fraction, hour_sin, hour_cos
- Clustering: k-means, k=2, silhouette=0.2367
- Projection: pca

## Clusters

| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 183 | 3.64 | 18.1 | 12.31 | 33.51 | 22.93 | 15.9 | 0.47 | 1.44 | 28 | 1.0 | bbf: 38, unknown: 145 |
| 1 | 230 | 13.81 | 53.9 | 16.41 | 60.18 | 33.1 | 12.1 | 0.6 | 4.01 | 18 | 1.0 | bbf: 2, unknown: 228 |

## Graphics

- [pca_clusters.png](pca_clusters.png)
- [pca_bikes.png](pca_bikes.png)
- [distance_speed_clusters.png](distance_speed_clusters.png)
- [monthly_speed.png](monthly_speed.png)

Timeline max/p95 speeds are derived from track timestamps; for map-matched
Timeline rides timestamps are interpolated between sparse anchors, so treat
speed features as comparative signals rather than measured maxima.
