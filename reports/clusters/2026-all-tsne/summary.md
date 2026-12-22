# Ride cluster analysis

- Rides analysed: **749**
- Date range: 2026-01-02 to 2026-12-21
- Features: log_distance, log_duration, avg_speed_kmh, max_speed_kmh, median_speed_kmh, moving_fraction, hour_sin, hour_cos
- Clustering: k-means, k=2, silhouette=0.2502
- Projection: tsne

## Clusters

| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 370 | 3.48 | 16.2 | 12.4 | 31.93 | 22.29 | 15.6 | 0.42 | 1.42 | 25 | 1.0 | bbf: 38, rabeneick: 192, unknown: 140 |
| 1 | 379 | 14.02 | 52.5 | 16.58 | 60.06 | 33.73 | 12.8 | 0.59 | 2.61 | 18 | 1.0 | bbf: 2, rabeneick: 144, unknown: 233 |

## Graphics

- [tsne_clusters.png](tsne_clusters.png)
- [tsne_bikes.png](tsne_bikes.png)
- [distance_speed_clusters.png](distance_speed_clusters.png)
- [monthly_speed.png](monthly_speed.png)

Timeline max/p95 speeds are derived from track timestamps; for map-matched
Timeline rides timestamps are interpolated between sparse anchors, so treat
speed features as comparative signals rather than measured maxima.
