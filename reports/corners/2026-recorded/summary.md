# Corner detection and cornering-speed analysis

- Activities analysed: 182
- Corners detected: 18894
- Parameters: step 5.0 m, heading window 15.0 m, angle threshold 25.0°

A corner is a local maximum of heading change above the angle threshold.
Corner speed is the average speed over ±window around the apex; approach
speed is over the 15–30 m before the apex. `corner/avg` is corner speed
divided by whole-ride average speed; `corner/approach` is a braking proxy
(well below 1 means slowing down for the corner).

| bike | activities | corners | corners/activity | median corner speed km/h | corner/avg median | corner/avg IQR | corner/avg p10–p90 | corner/approach median | median nearest anchor m | corners within 30 m of anchor |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bbf | 5 | 173 | 34.6 | 8.58 | 0.628 | 0.931 | 0.129–1.502 | 0.933 | None | n/a% |
| unknown | 176 | 18721 | 106.4 | 6.57 | 0.633 | 0.896 | 0.081–1.838 | 0.878 | None | n/a% |

## Data-quality warning

All analysed routes are recorded tracks (GPS timestamps measured by the
recording device). Corner speeds are direct measurements over the track
geometry and timestamps, subject only to GPS noise.

Sources included: strava
