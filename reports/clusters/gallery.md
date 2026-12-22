# Cluster plot gallery

All plots are generated from the current 2026 archive (749 rides: 675 Timeline + 74 recorded intervals.icu/Polar rides; Strava June–August still pending). Dots are
rides; `X` marks cluster centroids. PCA axes are linear combinations of the
selected features; t-SNE preserves local neighbourhoods and axes are
dimensionless.

## Purpose clusters (short utility / stop-heavy / longer loops)

![Purpose clusters — PCA](2026-purpose/pca_clusters.png)

![Purpose clusters — t-SNE](2026-purpose-tsne/tsne_clusters.png)

![Purpose clusters by currently assigned bike](2026-purpose/pca_bikes.png)

## All rides — default bike-separation features

![All rides — PCA clusters](2026-all/pca_clusters.png)

![All rides — t-SNE clusters](2026-all-tsne/tsne_clusters.png)

## Cospudener See loops

![Cossi loops — PCA clusters](2026-cossi/pca_clusters.png)

![Cossi loops — t-SNE clusters](2026-cossi-tsne/tsne_clusters.png)

## Heart rate and speed

![Average speed vs average heart rate](2026-heart-rate/heart_rate_vs_speed.png)

## Speed variability

![Average speed vs within-ride speed variability](2026-variability/speed_vs_variability.png)

![Within-ride speed variability](2026-variability/within_ride_variability.png)
