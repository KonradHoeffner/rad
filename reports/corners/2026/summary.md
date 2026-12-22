# Corner detection and cornering-speed analysis

- Activities analysed: 710
- Corners detected: 38307
- Parameters: step 5.0 m, heading window 15.0 m, angle threshold 25.0°

A corner is a local maximum of heading change above the angle threshold.
Corner speed is the average speed over ±window around the apex; approach
speed is over the 15–30 m before the apex. `corner/avg` is corner speed
divided by whole-ride average speed; `corner/approach` is a braking proxy
(well below 1 means slowing down for the corner).

| bike | activities | corners | corners/activity | median corner speed km/h | corner/avg median | corner/avg IQR | corner/avg p10–p90 | corner/approach median | median nearest anchor m | corners within 30 m of anchor |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bbf | 41 | 915 | 22.3 | 12.05 | 1.046 | 0.53 | 0.41–1.638 | 0.991 | 117.6 | 10% |
| rabeneick | 331 | 12844 | 38.8 | 16.64 | 1.096 | 0.65 | 0.575–1.981 | 0.995 | 114.8 | 16% |
| unknown | 332 | 24548 | 73.9 | 10.35 | 0.797 | 0.924 | 0.101–1.888 | 0.941 | 120.0 | 3% |

## Data-quality warning

For Google Timeline rides, track positions are routed map-matched geometry but
timestamps are interpolated between sparse Timeline anchors. Corner speed
estimated here for Timeline rides therefore reflects the anchor-segment speed
much more than real braking into/out of a bend. Use recorded tracks (Strava or
intervals.icu) for a trustworthy cornering analysis; filter them with
`--source strava,intervals`.

Sources included: strava, timeline
