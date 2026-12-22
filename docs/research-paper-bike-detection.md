# Automatic Bicycle Detection from GPX Routes

**Research draft stub** · 2026-12-22 · Konrad's `rad` archive

> Status: early draft / outline. The numbers below are preliminary and come
> from a small personal archive with semi-trusted labels; they are meant to
> guide a proper supervised evaluation, not to claim a general result.

## 1. Introduction and motivation

Cyclists with more than one bicycle often want to know which bike was used
for each ride. Practical reasons include:

- **Maintenance and component lifetime:** chain, cassette, brake pads, tyres
  and bearings wear with distance and conditions. Per-bike odometers make it
  possible to replace components on time and to investigate how long parts
  actually last.
- **Performance comparison:** which bike is faster on which kind of route,
  and how does that change with fitness, weather or terrain?
- **Curiosity and record keeping:** an accurate riding history is simply more
  useful and interesting when the bike is recorded.

Manual tagging is easy to forget, and recorded GPS traces usually contain no
bike identifier. At the same time, different bikes leave different signatures
in a route: speed, speed variability, cornering, heart rate at a given speed,
route choice, season and time of day. This project asks whether those GPX
signals are enough to assign rides to bikes automatically, either to fill
missing labels or to prioritise rides for manual review.

## 2. Related work

- **Bike Selector (Nicolai Erbs, 2026-08-01)** — a Strava webhook service that
  extracts about 44 effort, speed, terrain, sensor and context features and
  trains XGBoost on the user's own Strava history, with age-decay weighting
  and inverse class frequency. It ignores self-labelled rides. Closest
  published system to this draft: <https://www.erbs.eu/bikeselector>,
  code at <https://github.com/nicolaierbs/bike-selector>.
- **Strava automatic gear assignment (DC Rainmaker, 2023-05-17)** — Strava
  assigns gear from sport type (for example mountain-bike ride to the selected
  mountain bike), not from route behaviour; older activities are not
  retroactively updated. This is rule-based sport matching rather than
  per-ride GPX inference.
- **"Which Bike Was It? Strava Ride Classification with R" (Stephon Beaufort,
  2019-09-22)** — classifies gravel versus road rides from Strava data;
  <https://lookingatnumbers.com/post/which-bike-1>.
- **GPS-only surface estimation** — "Surface Type Estimation from GPS Tracked
  Bicycle Activities" (arXiv:1809.09745) classifies paved versus unpaved
  surfaces using direction/slope variation features with SVM/kNN/decision
  trees. Related, because surface is a strong cue for bike type:
  <https://arxiv.org/html/1809.09745v1>.
- **Smartphone/IMU bike-type classification** — e.g. "Bike type identification
  using smartphone sensors" (UbiComp/ISWC 2019 adjunct) and "Towards Bike Type
  and E-Scooter Classification With Smartphone Sensors" (ACM 2019/2020), with
  reported F1 around 0.92 and accuracy around 0.90; a smartphone+smartwatch
  study reports 93.05% bike-type accuracy. These use inertial sensors rather
  than GPX-only traces.
- **GPS trajectory mode classification** — reviews and datasets such as
  GeoLife distinguish transport modes (walk, bike, car, bus), not individual
  bicycles. E-bike route-choice studies likewise stop at vehicle class.

**Gap:** individual-bike identification from GPX and heart-rate traces, with
noisy self-selected labels and a strong default-bike prior, is not well
studied. Rules for sport type or surface proximity are useful priors, but they
do not settle which of several city/gravel bikes was used on a given ride.

## 3. Methods

### Data and sample sizes

All data are from one rider's personal archive (Leipzig, 2025–2026):

| Source | Rides | Role in this study |
|---|---:|---|
| Google Maps Timeline | 532 in 2026 + 541 in 2025 | Sparse/reconstructed routes; fills gaps; not used as high-trust training ground truth |
| Strava GPX (Bulk GPX Export extension) | 190 imported from 2026-06-27..2026-12-22; 8 shorter duplicates archived → **182 kept** | Primary recorded tracks with timestamps; 72 rides have GPX heart rate |
| intervals.icu / Polar FIT | 74 imported earlier in 2026 | All duplicate recordings covered by Strava; archived as duplicates, not counted twice |
| Wahoo | no separate Wahoo export tracked | Recorded rides enter via Strava GPX / intervals.icu |

Three bicycles are in scope:

1. **Rose Backroad** — gravel bike, first ride 2026-06-15.
2. **Rabeneick** — city bike, the regular bike until mid-2026 and again after
   the 2026-12-09 wheel swap.
3. **BBF Vaasa** — city substitute from 2026-10-20 through 2026-12-09 while
   the Rabeneick was out of action.

### Semi-trusted labels and default-bike prior

As of 2026-12-22 there are 32 trusted manual post-2026-06-15 labels: 19
confirmed Rose (including explicit title evidence such as `rose`) and 13
Rabeneick/city rides (including titles such as `[Abeneick]`/`abeneick` and
user-provided labels for 2026-12-20..22; the latter include two Timeline rides).
The 41 BBF Vaasa rides assigned by the provisional outage rule are **not**
manually verified. The remaining 305 rides are unresolved; pre-2026-06-15
Timeline rides are city by availability rules, not individually verified.
Labels have mixed provenance and should be treated as semi-trusted rather than
ground truth. The smaller 30-label subset used for the earlier exploratory
corner/stop/surface tables also treated 5 provisional BBF-rule rides as city
labels; keep that distinction when comparing results.

A key observation is an asymmetric labelling prior: a rider is likely to
leave the default bike selected when using the default bike, and less likely
to deliberately select a non-default gear when switching bikes. Therefore a
"default bike" label has high trust for ordinary rides, while an explicitly
selected non-default bike is informative but rarer; rides outside the default
bike's availability window are useful negative evidence. Labels from
intervals.icu gear metadata are explicitly **not** trusted because they often
reflect a default selection.

### Candidate features

From GPX/HR metrics: distance, moving/elapsed duration, average speed, maximum
speed, speed quantiles and within-ride speed coefficient of variation
(overall and moving-only), stop/pause fraction, heart rate (average/max),
heart-rate-versus-speed slope/residual, cornering speed relative to ride
average and approach, elevation/slope variation, acceleration/braking
proxies, start hour/weekday/season, route geometry/loopiness, proximity to
the lake loop and other habitual routes, and whether the trip is a short
utility ride versus a longer leisure ride.

### Evaluation plan

1. Manually label a stratified subset spanning bike models, availability
   periods and ride purposes; quantify inter-label reliability.
2. Train simple interpretable baselines (logistic regression / decision tree)
   and a gradient-boosted model with date- and route-aware validation splits.
3. Report confusion matrices, per-bike precision/recall, abstention/confidence
   calibration, and feature ablations.
4. Treat `unknown` and default-bike labels as probabilistic rather than hard
   labels, and explicitly test the sensitivity of results to the default-bike
   prior.

## 4. Results (preliminary)

The table summarises features tried so far. "Cleanly separates" means a
consistent, interpretable separation in the current small archive; it does
not yet establish a supervised classifier.

| Feature / signal | Tried | Cleanly separates? | Evidence / interpretation |
|---|---|---|---|
| Ride distance & duration | Yes | Yes, but for **ride mode**, not bike | 2026 all-year clustering (pre-Strava archive, 749 rides, k=2, silhouette 0.25) splits short ~3.5 km/12.4 km/h rides from longer ~14 km/16.6 km/h rides. Similar short-vs-long modes persist in the 72 Strava HR rides. |
| Average speed | Yes | Partly | Speed alone gives two speed modes (silhouette 0.53 in the 72-ride HR set), but both faster and slower modes occur before and during the BBF availability window. |
| Speed variation (within-ride CV) | Yes | Weak / confounded | Earlier archive: raw within-ride CV was slightly higher after Rose arrived (~0.49–0.57 vs ~0.39–0.48 moving-only), but distance bins explain much of it (CV rises from ~0.30 for 0–3 km to ~0.63 for 15+ km). Not a clean bike discriminator yet. |
| Max speed | Planned/partial | Unclear | Needs consistent recorded-GPX extraction and exclusion of GPS spikes; likely overlaps heavily between city and gravel bikes on shared paths. |
| Heart rate & speed-vs-HR | Yes (72 Strava rides) | Separates effort modes, not bikes cleanly | Speed–HR correlation r=0.70 (R²≈0.49); HR alone separates slow/fast modes slightly better than speed (silhouette 0.60 vs 0.53), but combining both drops to 0.47. Median HR cost differs little between speed clusters; HR adds effort context, not a bike ID by itself. |
| Cornering speed (labeled subset) | Yes (30 Strava rides; 2,405 corners) | Not cleanly | Median corner speed gravel 13.9 vs Rabeneick 14.2 vs BBF 7.6 km/h (BBF: 5 slow utility rides); corner/approach ratio ~0.84 gravel vs ~0.89 city. At 152 locations used by both gravel and city, paired corner-speed difference median −0.4 km/h (ratio −0.05): no consistent gravel-faster cornering. Route/purpose confounds; corner features help the supervised model mainly through route shape. |
| Acceleration after stops | Yes (30 Strava rides; 710 stop events) | Not cleanly | Time from standstill to 10 km/h median 6 s gravel vs 5 s city; peak acceleration 2.9 vs 3.6 km/h/s. No evidence that city hub gears accelerate slower; city initial acceleration is if anything slightly quicker, likely trip-purpose/load/traffic-phase confounding. Same-location stop clusters are sparse and mixed (27 shared locations, only 22 comparable). Stops per km is a strong ride-purpose proxy. |
| Pedal-pause / gear-shift signature | Partial | Not observable yet | GPX has no cadence channel; all 75 Polar FIT files also carry null cadence/power fields. Position-speed dips before 10 km/h after starts occur in 21% of gravel vs 17% of city starts (plateau ≥2 s: 16% vs 8%), not diagnostic; traffic, obstacles and GPS noise produce similar traces in both classes. |
| Route geometry / lake loops / time-of-day | Partly | Weak-to-moderate context cue | Lake-loop and weekday patterns reflect purpose and schedule; useful as features, but easily confounded with which bike was available. |
| School-run corridor & time context | Partly (65 morning Strava rides near school) | Confounder control, not a bike signal | Weekday 06:30–08:30 rides within 120 m of Werner-Vogel-Schule: 65 total — 41 via Holsteinstraße, 9 via Oststraße/Mühlstraße, 10 outside the classification band, 5 other. 7 are labeled (5 Rose, 1 Rabeneick, 1 BBF); 6 of those 7 took the Holsteinstraße corridor before first passing the school. The near-school rides fall entirely in term time (last pre-holiday ride 2026-07-03; **zero** during Saxony summer holidays 2026-07-04..2026-08-14 despite many Cossi rides; first again 2026-08-17 when school restarted), consistent with real school-run/commute geometry rather than a Strava start/end artifact. Corridor choice reflects schedule/child logistics (Holstein often with child, Oststraße when child takes the bus), and long rides continue toward Cossi after passing the school. Mask corridor/time segments or stratify/evaluate separately; deleting whole rides would discard too many labels and still confound load with bike. |
| Parking/dwell context (shops vs home/garden/work) | Partial (labeled + unlabeled recorded rides) | Soft prior / active-learning cue, not yet evaluated | Rider reports the gravel Rose is kept indoors and rarely left long outdoors at Aldi/REWE or other errands, whereas long outdoor stops away from home, garden, work or painting course tend to mean the city Rabeneick. In the 30 labeled Strava rides there is no long (>10 min) parking dwell at Aldi/REWE; the only long commercial-POI stop is a Rose ride's 7.5 min at a Konsum by the school (school-run context), and the Rose Decathlon ride had only ~1 min gaps at Petersbogen/Go Asia. Several unlabeled rides have 5–15 min dwells within 50 m of Aldi/Petersbogen/Hornbach/HIT/Go Asia, making them good active-learning queries. However, POI proximity ≠ parking (traffic/pickup), exceptions (garden, school, work, painting course) matter, and both bikes stop at the same garden/Cossi locations. Basement-vs-courtyard retrieval is not visible because recorded tracks start at the courtyard. |
| Terrain/surface (OSM via Valhalla) | Yes (181 recorded Strava rides; 73,320 edges) | Weak / route-mix confounded | Valhalla `trace_attributes` (`bicycle`, `map_snap`, 20 m downsample) produced OSM surface exposure for 181/182 recorded Strava rides (1 map-match failure; 7 matched-length warnings). Median off-paved fraction: gravel 0.152 (n=19), city 0.096 (n=11; Rabeneick 0.190, BBF 0.000), unknown 0.130. Frequent ways are mostly paved, while `Neue Linie` (127.7 km, 80 rides) is 63.5% compacted and `Die Linie` 28.8% compacted; both labeled classes use compacted/unpaved paths. Surface-only logistic model is near chance (LOO accuracy 0.60–0.63, AUC 0.43–0.50); adding surface fractions to the corners/elevation model only slightly raises AUC (0.81–0.83) and lowers LOO/date-grouped accuracy (0.70–0.77 vs 0.77–0.80). Not a clean bike discriminator. |

**Supervised check (earlier 30 Strava labels, exploratory):** a standardized
logistic regression with distance/duration/speed/straightness features reached
about 0.67–0.70 leave-one-out accuracy (AUC 0.79; date-grouped AUC 0.74–0.76).
Adding corner-speed and elevation features reached about 0.77–0.80
leave-one-out accuracy (AUC 0.80–0.81) and 0.77 date-grouped accuracy
(AUC 0.77–0.79). Adding OSM surface fractions (`off_paved`, `compacted`,
`unpaved`) changed little: leave-one-out accuracy 0.70–0.77, AUC 0.81–0.83;
date-grouped accuracy 0.70, AUC 0.79–0.79; surface fractions alone were near
chance. Adding stop/acceleration features raised leave-one-out to
0.83 but date-grouped accuracy was only 0.70 (AUC 0.70), consistent with
purpose-proxy overfitting. These numbers are unstable with 11 city versus 19
gravel rides and deliberately chosen feature sets; heart rate is available for only
9 labeled rides (7 labeled Rose HR rides plus 1 Rabeneick and 1 BBF), so HR
cannot yet be validated. Short/slow Rose rides with children and long/fast
city rides remain systematic failure cases.

**Current 32-label logistic check and soft attribution:** using the 32
manually confirmed post-2026-06-15 labels (19 Rose, 13 city) with only
log-distance, log-duration, average speed and straightness (standardized,
L2 C=0.2), leave-one-out accuracy is 0.688 (AUC 0.765, log loss 0.540, Brier
0.182). Month-grouped validation (train on other months, predict held-out
month) drops to accuracy 0.531, AUC 0.668, log loss 0.634, Brier 0.223,
showing temporal instability and that the simple features are not reliable for
individual-bike assignment. The standardized coefficients are positive for
all four features (log distance 0.464, log duration 0.459, average speed
0.248, straightness 0.235; intercept 0.491).

To test whether partial probabilities produce more useful overall statistics
than forcing hard guesses, the report `reports/bike-model/2026.md` assigns
fractional expected shares: manual/Strava-gear labels are certain (p=1),
pre-2026-06-15 rides are deterministically Rabeneick, and all remaining
post-availability rides (305 unknown + 41 provisional BBF-rule rides) receive
the logistic probabilities. Rose vs city probability is mapped to exact bikes
by assigning city probability to the city bike active on that date (BBF during
the 2026-10-20..2026-12-09 outage, otherwise Rabeneick). This yields soft
2026 totals of 3,131.0 expected km for Rose (150.75 expected rides), 4,197.5 km
for Rabeneick (501.05) and 463.8 km for BBF (62.21), compared with hard
resolved totals of 675.2 km Rose, 3,014.9 km Rabeneick and 145.4 km BBF (plus
3,956.9 km unknown). A conservative "very sure" view at probability threshold
0.9 includes manual/deterministic labels and only model predictions >=0.9:
750.95 km Rose, 3,060.6 km city (Rabeneick/BBF) and 3,980.9 km unknown; at
threshold 0.8 the modeled coverage grows (939.7 km Rose, 335.6 km city, 2,827.1
km unknown). Because the labels are few and temporal validation is weak,
these expected shares are uncertainty-weighted estimates for charts, not
ground truth; high-confidence predictions are sparse and the exact mix is
sensitive to the small training set. Curated YAML labels remain unchanged.
The plots `reports/plots/2026/weekday_km_by_bike_probabilistic.png` and
`weekday_km_by_bike_very_sure.png` show the expected and very-sure views.

**Preliminary conclusion:** the problem looks **easy for coarse ride-style
clustering** (short utility vs long/fast leisure; effort modes from HR and
speed) but **medium-to-hard for individual-bike identification** with the
current data. City bikes Rabeneick and BBF Vaasa have similar speed/cornering
behaviour and mostly short overlapping trips, while label noise and the
missing gear column in the Strava extension limit supervised separation.
Gravel Rose Backroad versus city bikes may become more separable with
cornering/terrain features and more labels, but the current sample is too
small for confident automatic assignment. Distinguishing "easy vs hard"
depends on the target: detecting ride purpose is easy; identifying which
specific bike was used on every ride is not solved by simple speed thresholds.

## 5. Limitations

- Small, single-rider archive with seasonal and fitness confounding.
- School-run context is a strong route/time confounder: weekday morning rides
  via Holsteinstraße (often with child) and Oststraße/Mühlstraße (child on
  bus) differ in load and routine while representing the same city-bike era;
  route/time features can learn logistics instead of bike identity.
- Semi-trusted labels and default-bike bias; no large manually verified set.
  The current 32 trusted labels (19 Rose, 13 city) are small, and the
  probabilistic report's month-grouped AUC (~0.67) is much weaker than
  leave-one-out (~0.77); treat soft bikes shares as uncertainty estimates, not
  reliable per-ride identification. The 41 BBF-rule rides are provisional and
  not manually confirmed.
- Strava extension has no gear field; intervals.icu gear was not reliable.
- No cadence or power channel is available in the Strava GPX or the imported
  Polar FIT files, so hub-gear pedalling pauses and shift signatures cannot be
  measured directly with the current data.
- Parking/dwell context is only a soft prior: Strava auto-pause, 1-Hz GPS
  gaps and POI proximity cannot distinguish shopping from traffic lights or
  school pickup, and garden/Cossi/work/painting-course stops are exceptions.
  Basement-vs-courtyard bike retrieval is invisible in tracks that start at
  the courtyard.
- Timeline routes are map-matched from sparse anchors, so their speed and
  cornering statistics are weaker than recorded GPX.
- 44 Strava rides failed to download as GPX and are missing from the current
  2026 sample.
- Privacy: routes and heart-rate data are personal and must remain private.

## 6. Next steps for this draft

- Complete a small manual verification set (including Rose rides) and report
  sample counts per bike and source.
- Expand manual labels (especially city rides with Polar FIT/HR), add
  route-context and elevation/slope features, and compare models/ablations;
  explicitly mask/stratify school-run corridors and time windows (especially
  Holsteinstraße vs Oststraße/Mühlstraße 06:30–08:30) so load/logistics does
  not masquerade as bike identity.
- Use long-dwell commercial-POI stops as active-learning candidates: ask the
  rider about unlabeled rides with 5–15 min stops near shops, while excluding
  home, garden, work, school and painting-course contexts; validate whether
  shopping dwell is a genuine city-bike prior once enough labels exist.
- Collect a cadence/power channel if available to test gear-shift signatures.
- Rewrite the results as a proper supervised evaluation with uncertainty
  intervals and explicit failure cases.
- Add citations in a consistent bibliography style and consider whether this
  is better framed as a case study or a benchmark/data paper.
