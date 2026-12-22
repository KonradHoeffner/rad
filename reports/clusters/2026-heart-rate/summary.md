# Heart rate and bike separation (2026 recorded rides)

Heart-rate metrics come from recorded GPS/device tracks (Strava GPX heart-rate
extensions and intervals.icu/Polar FIT sessions) and are stored in each
activity's `metrics` block (`avg_heart_rate_bpm`, `max_heart_rate_bpm`,
`heart_rate_samples`).

## Data coverage

- Archive in 2026: **712 rides** (530 Timeline, 182 recorded Strava/intervals).
- Rides with average heart rate: **72** (2026-09-02 to 2026-12-20).
- Recorded rides without heart-rate samples: **110**.
- Timeline rides with heart rate: **0** (Timeline has no HR sensor data).
- Recorded sources represented: strava: 72.

## What heart rate shows

- Average heart rate: **78–145 bpm**; average speed: **3.4–29.0 km/h**.
- Speed and average heart rate are strongly correlated: **r = 0.70** (R² = 0.49).
- Linear fit: `HR = 69.3 + 2.31 × speed`; residual standard deviation **10.7 bpm**.
- Median heart-rate cost: **6.4 bpm per km/h** (IQR 5.8–6.9).

Two ride modes appear when average speed and heart rate are clustered
(k-means, k=2, standardised features):

| Mode | Rides | Median km | Median moving min | Median km/h | Median HR (bpm) | Sep 2–Oct 19 | Oct 20–Dec 9 |
|---|---:|---:|---:|---:|---:|---:|---:|
| slower / lower HR | 38 | 14.0 | 59 | 13.6 | 96.5 | 25 | 12 |
| faster / higher HR | 34 | 30.2 | 90 | 19.9 | 119.0 | 17 | 14 |

Cluster separation (silhouette, higher = better separated):

| Feature set | Silhouette |
|---|---:|
| Average speed only | 0.534 |
| Average heart rate only | 0.603 |
| Average speed + average HR | 0.466 |

Gaussian-mixture BIC by number of components (k=1, 2, 3); lower is
preferred, and a clear two-bike population should show a strong k=2
improvement:

| Values | k=1 | k=2 | k=3 |
|---|---:|---:|---:|
| speed | 430.2 | 443.1 | 452.9 |
| average heart rate | 602.6 | 613.3 | 624.4 |
| HR residual after speed regression | 554.4 | 558.0 | 569.4 |
| HR / speed | 398.4 | 261.0 | 253.4 |
| speed + average heart rate | 989.0 | 965.7 | 988.8 |

## What this means for bike identification

**Heart rate confirms a fast/slow ride-style split, but it does not
cleanly identify the bike.** The same slower/lower-HR and faster/higher-HR
groups occur before the Rabeneick outage (Rose + Rabeneick available)
and during the BBF window (Rose + BBF available), so the split is not
specific to one bike pair. It also tracks trip purpose and effort: the
faster group rides about 2.2× farther and 1.5× longer, and heart rate explains about 49% of the speed variation (r = 0.70).

There are almost no trusted Rose-versus-city labels in this window: the
Strava extension export carries no gear labels, intervals.icu gear metadata
was archived with the duplicate recordings, and bike assignment currently
relies on availability rules. The few heuristic BBF rides are short, and
slow stop-heavy outings can happen on either bike. Average heart rate alone
therefore cannot tell a relaxed gravel ride from a brisk city-bike ride, and
it cannot be applied to Timeline rides at all because they have no HR data.

Practical consequence: keep heart rate as useful effort/intensity
metadata, but do not auto-assign bikes from these clusters. A clean
separation needs trusted bike labels (manual labels or Strava gear from
other exports). Once a labelled subset exists, heart rate plus speed could
help validate a supervised classifier.

## Outputs

- [heart_rate_vs_speed.png](heart_rate_vs_speed.png)
- [rides.csv](rides.csv) (72 rides)

Reproduce:

```sh
.venv/bin/python ./rad heart-rate --year 2026 --out reports/clusters/2026-heart-rate
```
