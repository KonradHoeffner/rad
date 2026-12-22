# Ride cluster analysis

- Rides analysed: **48**
- Date range: 2026-04-24 to 2026-12-03
- Features: log_distance, log_duration, avg_speed_kmh, max_speed_kmh, median_speed_kmh, moving_fraction, hour_sin, hour_cos
- Region filter: within 2000 m of (51.26693, 12.33385), at least 8.0 km inside
- Clustering: k-means, k=2, silhouette=0.3104
- Projection: tsne

## Clusters

| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 41 | 31.91 | 100.8 | 19.46 | 65.76 | 33.71 | 8.1 | 0.55 | 6.0 | 15 | 1.0 | rabeneick: 2, unknown: 39 |
| 1 | 7 | 33.91 | 213.4 | 11.04 | 56.66 | 31.77 | 12.6 | 0.93 | 6.0 | 57 | 0.91 | unknown: 7 |

## Graphics

- [tsne_clusters.png](tsne_clusters.png)
- [tsne_bikes.png](tsne_bikes.png)
- [distance_speed_clusters.png](distance_speed_clusters.png)
- [monthly_speed.png](monthly_speed.png)

Timeline max/p95 speeds are derived from track timestamps; for map-matched
Timeline rides timestamps are interpolated between sparse anchors, so treat
speed features as comparative signals rather than measured maxima.
