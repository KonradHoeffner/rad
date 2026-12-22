# Speed variability analysis

- Rides: 749
- Date range: 2026-01-02 to 2026-12-21
- Grouped by: bike

`between` describes how much whole-ride average speeds differ between rides;
`within` describes how variable speed is inside a single ride (time-weighted
segment-speed standard deviation divided by mean).

| group | rides | median km | median avg km/h | avg IQR | avg CV (between) | within CV median | within CV IQR | within moving CV | slow-time fraction |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bbf | 40 | 3.42 | 12.21 | 6.38 | 0.3142 | 0.4564 | 0.4579 | 0.312 | 0.3025 |
| rabeneick | 336 | 5.32 | 14.11 | 5.26 | 0.2931 | 0.49 | 0.3739 | 0.3851 | 0.2947 |
| unknown | 373 | 9.41 | 14.73 | 5.48 | 0.3016 | 0.5654 | 0.3597 | 0.3843 | 0.2929 |

## Graphics

- [between_ride_speeds.png](between_ride_speeds.png)
- [within_ride_variability.png](within_ride_variability.png)
- [speed_vs_variability.png](speed_vs_variability.png)

Caveat: Timeline-derived speeds are interpolated between sparse anchors, so
within-ride variability is noisier than a measured GPS track. Groups labelled
`unknown` contain rides not yet assigned to a bike.
