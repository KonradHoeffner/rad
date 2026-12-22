# Ride cluster analysis

- Rides analysed: **336**
- Date range: 2026-01-02 to 2026-06-14
- Features: log_distance, log_duration, avg_speed_kmh, max_speed_kmh, median_speed_kmh, moving_fraction, hour_sin, hour_cos
- Clustering: k-means, k=2, silhouette=0.266
- Projection: pca

## Clusters

| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 178 | 3.23 | 15.0 | 12.36 | 30.83 | 21.44 | 15.5 | 0.38 | 1.39 | 20 | 1.0 | rabeneick: 178 |
| 1 | 158 | 13.77 | 50.0 | 16.8 | 58.81 | 34.94 | 14.1 | 0.57 | 2.07 | 21 | 1.0 | rabeneick: 158 |

## Graphics

- [pca_clusters.png](pca_clusters.png)
- [pca_bikes.png](pca_bikes.png)
- [distance_speed_clusters.png](distance_speed_clusters.png)
- [monthly_speed.png](monthly_speed.png)

Timeline max/p95 speeds are derived from track timestamps; for map-matched
Timeline rides timestamps are interpolated between sparse anchors, so treat
speed features as comparative signals rather than measured maxima.
