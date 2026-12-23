# Early-morning commute length and nature detours

Selection: chains start at home between 06:00 and 09:00 local time, join rides whose endpoints touch/overlap (within 150 m and 120 min), end at IMISE or back home after a stop at school, and finish by 13:00 the same day. Return trips from IMISE, afternoon errands and generic home→home leisure loops are excluded.

Episodes: **101** (2025-03-10 to 2026-12-17); recorded Strava chains: **35**; Timeline/map-matched chains supply the rest.

Baseline = shortest Valhalla bicycle route through the mandatory stops (home→IMISE, home→school→IMISE, or home→school→home). Extra distance is actual ride distance minus that baseline. It is a detour proxy, not a land-cover classification: it includes forest/park loops, errands, wrong turns and GPS/map-matching noise. “Cossi” is not geocoded as a place.

## By commute type

| Group | n | Median actual km | Median baseline km | Median extra km | Median extra % |
|---|---:|---:|---:|---:|---:|
| All chains | 101 | 14.78 | 9.05 | 5.88 | 63.5% |
| Home → IMISE (direct) | 26 | 12.38 | 3.00 | 9.37 | 312.0% |
| Home → school → IMISE | 42 | 14.45 | 9.31 | 5.14 | 55.2% |
| Home → school → home | 33 | 16.46 | 9.05 | 7.41 | 82.0% |

## Trend over time

Theil–Sen robust slope in km per 6 months (180 days), with a deterministic bootstrap 95% confidence interval in brackets. Trends are descriptive; the archive mixes 2025 Timeline map-matching with recorded Strava tracks that only start in mid-2026, and the mix of commute types changes over time.

| Group | n | Actual km trend [95% CI] | Extra km trend [95% CI] |
|---|---:|---:|---:|
| All chains | 101 | +0.59 [-0.19, +1.97] | +0.43 [-0.52, +1.70] |
| Home → IMISE (direct) | 26 | +0.10 [-0.67, +1.00] | +0.10 [-0.67, +1.00] |
| Home → school → IMISE | 42 | -0.61 [-1.29, +0.38] | -0.61 [-1.29, +0.38] |
| Home → school → home | 33 | +1.04 [-3.42, +6.87] | +1.04 [-3.42, +6.87] |

## Same-month check (2025 vs 2026)

Medians in months present in both years; this partially controls for seasonality but not for the recording-source change in mid-2026.

| Month | n 2025 | n 2026 | Actual 2025 km | Actual 2026 km | Extra 2025 km | Extra 2026 km |
|---:|---:|---:|---:|---:|---:|---:|
| 03 | 7 | 6 | 14.78 | 14.85 | 11.08 | 6.89 |
| 04 | 3 | 2 | 15.74 | 8.69 | 6.42 | 2.53 |
| 05 | 3 | 5 | 14.85 | 13.54 | 11.71 | 4.23 |
| 08 | 7 | 4 | 16.04 | 16.23 | 6.91 | 10.20 |
| 09 | 3 | 10 | 13.08 | 13.24 | 3.77 | 3.93 |
| 10 | 2 | 4 | 15.27 | 23.05 | 5.95 | 13.87 |
| 11 | 5 | 17 | 2.88 | 17.83 | -0.12 | 12.70 |
| 12 | 1 | 10 | 16.09 | 14.94 | 6.78 | 5.76 |

## Largest extra distances

| Date | Category | Actual km | Baseline km | Extra km | Rides |
|---|---|---:|---:|---:|---|
| 2026-12-03 | Home → school → home | 45.4 | 9.0 | 36.3 | Morning Ride |
| 2026-10-26 | Home → school → IMISE | 44.6 | 9.3 | 35.3 | Morning Ride |
| 2026-11-02 | Home → school → home | 43.6 | 9.0 | 34.5 | Morning Ride |
| 2026-05-11 | Home → school → home | 43.5 | 9.0 | 34.5 | 2026-05-11T0721-timeline-de9a2afc76 |
| 2026-11-19 | Home → school → home | 43.0 | 9.0 | 33.9 | Morning Ride |

## Map and plots

### Commute length and detour distance over time

![Early-morning commute length and extra distance over time](commute_length_over_time.png)

Top: actual commute length. Bottom: extra distance above the shortest Valhalla bicycle baseline through the mandatory stops. Colors show commute type, marker shape separates home→school→home loops, filled markers are recorded Strava chains and hollow markers are Timeline chains; lines show the centered 30-day rolling median and Theil–Sen trend with bootstrap 95% confidence band.

### Route map and off-baseline detour heatmap

![Early-morning commute route heatmap and off-baseline excursions](commute_detour_heatmap.jpg)

Left: heatmap of all early-morning commute routes on satellite imagery. Right: only route sections more than 300 m from that chain's shortest baseline route, highlighting forest/park loops and other off-baseline excursions. Dashed lines mark the baseline corridors between home, school and IMISE.

Data tables: [commute_episodes.csv](commute_episodes.csv).

## Caveats

- Early 2025 tracks are Timeline map-matched; recorded Strava GPX only starts in late June 2026. Differences in GPS detail can affect route length and detour estimates.
- Chain detection is heuristic (geofences, 150 m endpoint continuity, school dwell/stop evidence, same-day 13:00 cutoff). A chain may omit a short non-ride gap or include an errand before reaching the endpoint.
- Nature detours are not identified individually; the heatmap shows off-baseline excursions (>300 m from that chain's shortest route) on satellite imagery, where forest/park loops can be inspected.

Generated files: `commute_episodes.csv`, `summary.md`, `commute_length_over_time.png`, `commute_detour_heatmap.jpg`.
