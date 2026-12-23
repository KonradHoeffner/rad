# Historical weather and cycling in Leipzig

Weather source: **Open-Meteo ERA5 archive** via Open-Meteo historical weather API (archive endpoint) for Leipzig (requested 51.3397 N, 12.3731 E; ERA5 grid point 51.35325, 12.34657, elevation 115.0 m; timezone Europe/Berlin). Period: **2025-03-09 to 2026-12-22**.

Daily weather is the local calendar-day aggregate; ride-level weather is duration-weighted from hourly data over each ride's local start/end window. Daily ride length covers every calendar day in the activity archive period, including days with no recorded ride. Speeds are moving-time average speeds from archived ride metrics.

Data scope: **654 calendar days**, **529 with at least one ride** (81% active), **1255 rides**, **13094.2 km**. Recorded Strava rides: 182; Timeline/map-matched supply the rest. Daily median among ride days is **24.1 km**; 125 calendar days have no ride.

### Key findings

- **Temperature / daily distance:** median daily distance rises from 9.0 km/day below 0 °C (n=50) to 28.6 km/day at ≥25 °C (n=21); 20–25 °C is 27.6 km/day. Spearman ρ (all calendar days) = +0.15.
- **Weather type / daily distance:** median daily distance is 22.1 km on dry sunny days (n=274), 17.7 km on dry cloudy days (n=97), 14.0 km on rain days (n=240), and 8.3 km on snow days (n=34).
- **Ice / freezing rain:** only 9 days fall in the freezing-rain/ice-risk class (median 17.3 km/day; 89% active). Freezing days (min ≤ 0 °C) are more common (n=85, median 12.0 km/day); ice-risk days with precipitation ≥0.2 mm number 34.
- **Rain / speed:** median moving speed is 14.6 km/h on dry rides (n=1120) versus 13.5 km/h on rides with rain/wet weather (n=123), a difference of -1.07 km/h. Wet rides are also longer on average (median 11.5 vs 6.8 km dry), so the comparison mixes ride purposes. Snow was encountered on only 12 rides.
- **Adjusted within-month associations:** a 10 °C warmer day is associated with +4.8 km more daily riding (95% CI +1.2 to +8.4; p=0.009). A rain day is associated with -3.6 km (95% CI -6.6 to -0.6; p=0.018). Sunshine is positive but less certain (+3.5 km per full sunshine-fraction unit, p=0.138). For ride speed, wet weather is associated with -1.36 km/h (p<0.001); temperature has no clear adjusted speed association.

## Daily distance by weather class

Classes are mutually exclusive in this priority order: snow (snowfall > 0.1 cm), ice/freezing rain (min ≤ 0 °C and precip ≥ 0.2 mm, excluding snow), rain (precip ≥ 0.5 mm), dry & sunny (precip < 0.2 mm and sunshine fraction ≥ 0.5), otherwise dry & cloudy.

“Median km/day” includes zero-ride days; “median km/ride day” uses only active days.

| Weather class | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| Dry & sunny | 274 | 85% | 22.1 | 26.6 | 22.5 |
| Dry & cloudy | 97 | 84% | 17.7 | 25.2 | 20.5 |
| Rain | 240 | 75% | 14.0 | 21.8 | 18.1 |
| Snow | 34 | 79% | 8.3 | 11.8 | 12.1 |
| Ice / freezing rain | 9 | 89% | 17.3 | 20.1 | 19.7 |

## Daily distance by temperature

| Mean temperature bin | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| <0 °C | 50 | 76% | 9.0 | 12.8 | 12.0 |
| 0–5 °C | 83 | 90% | 16.1 | 17.3 | 17.8 |
| 5–10 °C | 136 | 88% | 17.7 | 21.2 | 19.2 |
| 10–15 °C | 126 | 75% | 14.3 | 24.2 | 18.9 |
| 15–20 °C | 164 | 76% | 20.8 | 30.4 | 22.1 |
| 20–25 °C | 74 | 76% | 27.6 | 32.2 | 24.2 |
| ≥25 °C | 21 | 95% | 28.6 | 30.6 | 29.1 |

## Daily distance by precipitation, sunshine and wind

Sunshine fraction = ERA5 sunshine duration / daylight duration. Wind is the daily maximum 10 m wind speed.

| Daily precipitation | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| 0 mm | 285 | 86% | 21.0 | 24.8 | 21.7 |
| 0.1–1 mm | 150 | 79% | 18.5 | 27.9 | 20.6 |
| 1–5 mm | 148 | 75% | 10.4 | 17.5 | 16.7 |
| ≥5 mm | 71 | 77% | 17.6 | 22.8 | 19.0 |

| Sunshine fraction | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| <0.2 | 100 | 80% | 12.8 | 17.4 | 15.7 |
| 0.2–0.4 | 48 | 71% | 7.4 | 13.9 | 13.4 |
| 0.4–0.6 | 76 | 86% | 17.5 | 21.8 | 19.2 |
| 0.6–0.8 | 100 | 81% | 16.4 | 21.0 | 18.7 |
| ≥0.8 | 330 | 82% | 23.4 | 28.7 | 22.9 |

| Daily max wind | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| <10 km/h | 61 | 89% | 17.0 | 18.5 | 19.8 |
| 10–20 km/h | 458 | 81% | 19.0 | 24.8 | 20.5 |
| 20–30 km/h | 126 | 76% | 14.8 | 22.8 | 18.6 |
| ≥30 km/h | 9 | 78% | 7.9 | 14.1 | 17.9 |

## Freezing, snow, rain and sun indicators (overlapping groups)

| Indicator | Days | Active share | Median km/day | Median km/ride day | Mean km/day |
|---|---:|---:|---:|---:|---:|
| Freezing day (min ≤ 0 °C) | 85 | 85% | 12.0 | 14.4 | 14.1 |
| Ice-risk day (min ≤ 0 °C & precip ≥ 0.2 mm) | 34 | 79% | 10.3 | 15.4 | 14.1 |
| Snow day (snowfall > 0.1 cm) | 34 | 79% | 8.3 | 11.8 | 12.1 |
| Rain day (rain ≥ 0.5 mm) | 259 | 75% | 12.9 | 20.5 | 17.5 |
| Dry day (precip < 0.2 mm) | 320 | 85% | 20.8 | 24.8 | 21.7 |
| Sunny dry day (precip < 0.2 mm & sunshine ≥ 0.5) | 274 | 85% | 22.1 | 26.6 | 22.5 |

## Ride speed by ride-time weather

Ride weather is weighted by hourly overlap with the ride's local start and end. The same ride can contain dry and wet intervals; ‘Rain / wet’ means precipitation ≥ 0.1 mm during the ride, and snow is listed separately when snowfall > 0.01 cm.

| Ride condition | Rides | Median speed (km/h) | Mean speed (km/h) | IQR (km/h) | Median ride km |
| Dry | 1120 | 14.6 | 14.6 | 11.9–17.2 | 6.8 |
| Rain / wet | 123 | 13.5 | 13.1 | 11.0–16.2 | 11.5 |
| Snow | 12 | 13.9 | 13.5 | 12.3–14.6 | 5.6 |

### Speed by ride-time temperature

| Ride temperature bin | Rides | Median speed (km/h) | Mean speed (km/h) | Median ride km |
|---|---:|---:|---:|---:|
| <0 °C | 67 | 14.6 | 14.3 | 4.5 |
| 0–5 °C | 170 | 14.2 | 14.1 | 5.5 |
| 5–10 °C | 217 | 13.8 | 13.6 | 5.8 |
| 10–15 °C | 256 | 14.5 | 14.5 | 6.9 |
| 15–20 °C | 240 | 15.2 | 14.8 | 8.0 |
| 20–25 °C | 192 | 15.0 | 14.8 | 9.9 |
| ≥25 °C | 113 | 14.1 | 14.7 | 11.3 |

### Speed by ride-time wind and solar radiation

| Ride-time bin | Rides | Median speed (km/h) | Mean speed (km/h) |
|---|---:|---:|---:|
| Wind <5 km/h | 171 | 14.6 | 14.8 |
| Wind 5–10 km/h | 424 | 14.5 | 14.4 |
| Wind 10–15 km/h | 395 | 14.3 | 14.2 |
| Wind 15–20 km/h | 187 | 14.9 | 14.7 |
| Wind ≥20 km/h | 78 | 14.1 | 14.2 |
| Solar <50 W/m² | 339 | 14.1 | 14.0 |
| Solar 50–150 W/m² | 229 | 14.2 | 14.2 |
| Solar 150–300 W/m² | 264 | 14.3 | 14.2 |
| Solar ≥300 W/m² | 423 | 15.1 | 15.0 |

## Rank correlations (descriptive)

Spearman rank correlations; p-values are unadjusted and observations are not independent across nearby days/seasons.

### Daily distance vs daily weather

| Variable | n | Spearman ρ | p |
|---|---:|---:|---:|
| Mean temperature | 654 | +0.149 | <0.001 |
| Minimum temperature | 654 | +0.116 | 0.003 |
| Apparent temperature | 654 | +0.145 | <0.001 |
| Precipitation | 654 | -0.129 | <0.001 |
| Rain | 654 | -0.107 | 0.006 |
| Snowfall | 654 | -0.109 | 0.005 |
| Sunshine fraction | 654 | +0.165 | <0.001 |
| Solar radiation | 654 | +0.135 | <0.001 |
| Max wind | 654 | -0.056 | 0.150 |
| Cloud cover | 654 | -0.178 | <0.001 |

### Ride average speed vs ride-time weather

| Variable | n | Spearman ρ | p |
|---|---:|---:|---:|
| Ride temperature | 1255 | +0.079 | 0.005 |
| Apparent temperature | 1255 | +0.082 | 0.004 |
| Ride precipitation | 1255 | -0.067 | 0.018 |
| Ride wind | 1255 | -0.017 | 0.552 |
| Solar radiation | 1255 | +0.079 | 0.005 |
| Sunshine fraction | 1255 | +0.094 | <0.001 |
| Cloud cover | 1255 | -0.077 | 0.007 |

## Adjusted within-month models (exploratory)

OLS with month-year fixed effects and weekday/weekend controls. These models absorb broad seasonality but cannot remove all confounding (fitness, bike availability, trip purpose, route choice, missing days). They are included as a sanity check on the raw relationships, not as causal estimates.

### Daily distance (km/day)

n = 654 observations across 22 month-year groups; R² = 0.212. Coefficients are associations, not causal effects.

| Term | Estimate | SE | 95% CI | p |
|---|---:|---:|---:|---:|
| Weekend (control) | -6.56 | 1.35 | -9.21 to -3.92 | <0.001 |
| Mean temperature (per 10 °C) | +4.82 | 1.83 | +1.23 to +8.40 | 0.009 |
| Rain day (rain ≥ 0.5 mm) | -3.59 | 1.52 | -6.57 to -0.61 | 0.018 |
| Sunshine fraction (per 1.0) | +3.52 | 2.37 | -1.14 to +8.18 | 0.138 |
| Daily max wind (per 10 km/h) | +1.17 | 1.35 | -1.48 to +3.82 | 0.387 |

### Ride average speed (km/h)

n = 1255 observations across 22 month-year groups; R² = 0.082. Coefficients are associations, not causal effects.

| Term | Estimate | SE | 95% CI | p |
|---|---:|---:|---:|---:|
| Weekend (control) | -0.78 | 0.29 | -1.36 to -0.21 | 0.008 |
| Ride temperature (per 10 °C) | -0.36 | 0.28 | -0.90 to +0.18 | 0.196 |
| Wet ride (precip ≥ 0.1 mm) | -1.36 | 0.41 | -2.15 to -0.56 | <0.001 |
| Ride wind (per 10 km/h) | -0.16 | 0.23 | -0.60 to +0.29 | 0.486 |
| Ride sunshine fraction (per 1.0) | +0.51 | 0.32 | -0.11 to +1.14 | 0.107 |
| Recorded Strava ride (source control) | +2.01 | 0.47 | +1.08 to +2.94 | <0.001 |

## Caveats and interpretation

- The activity archive starts on 2025-03-09; days with no recorded ride in the period are counted as 0 km, but they can reflect travel, illness, missing Timeline/Strava coverage or simply no ride, not only weather.
- This is an observational archive. Warm/sunny days coincide with season, daylight, holidays, fitness and bike availability. The within-month models are a partial control, not a causal design.
- Daily weather is a city-wide ERA5 grid estimate, not a measurement at the rider's exact location or exact ride hour. Ride-level speed uses hourly data weighted over each ride, but wind direction/headwind is not modelled. The precipitation-bin medians are not monotonic: the heaviest-rain bin can include long rides in wet weather, while the continuous precipitation correlation is negative.
- Wet rides are longer on average than dry rides, consistent with wet rides including more commutes/longer trips rather than a random sample of ride types; the speed comparison is descriptive and adjusted only for month, weekend, source and other weather terms.
- Timeline/map-matched speeds are estimated from sparse anchors; recorded Strava rides start only in mid-2026 and provide measured speeds. Source composition changed over the archive period, so speed comparisons should be read with that caveat (the speed model includes a recorded-source control).
- Open-Meteo's ERA5 sunshine duration is model-derived and its absolute hours can differ from a local station; the relative sunshine contrasts and solar-radiation variable are more meaningful than the absolute sunshine-hour totals.
- Snow and especially freezing-rain/ice-risk classes have small sample sizes; their medians are descriptive and uncertain.
