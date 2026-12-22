# OSM surface enrichment

- Activities map-matched: 181
- Edge records: 73320
- Named street/way keys: 518
- Valhalla downsample step: 20 m
- Cache hits: 11
- Sources included: strava

Surfaces come from Valhalla `trace_attributes` (`costing=bicycle`, `shape_match=map_snap`). Grouped classes are `paved` (paved/paved_smooth/paved_rough), `compacted` and `unpaved` (gravel/dirt/path/ground/...); `off-paved` combines compacted and unpaved. Edge lengths are snapped route lengths, so they can differ slightly from recorded distance.

## By bike class

| class | rides | median km | median avg km/h | median off-paved frac | median unpaved frac | any unpaved | any compacted |
|---|---:|---:|---:|---:|---:|---:|---:|
| gravel | 19 | 30.06 | 20.69 | 0.152 | 0.043 | 19 | 19 |
| city | 11 | 10.83 | 13.91 | 0.096 | 0.053 | 7 | 8 |
| unknown | 151 | 13.8 | 14.66 | 0.130 | 0.039 | 105 | 114 |

## By bike key

| bike | type | rides | median km | median avg km/h | median off-paved frac | median unpaved frac | any unpaved | any compacted |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| bbf | city | 5 | 3.25 | 13.86 | 0.000 | 0.000 | 1 | 2 |
| rabeneick | city | 6 | 12.63 | 18.54 | 0.190 | 0.065 | 6 | 6 |
| rose | gravel | 19 | 30.06 | 20.69 | 0.152 | 0.043 | 19 | 19 |
| unknown | unknown | 151 | 13.8 | 14.66 | 0.130 | 0.039 | 105 | 114 |

## Most-used named ways

| way | total km | rides | rose rides | city rides | paved % | compacted % | unpaved % | dominant |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| (unnamed) | 1260.1 | 180 | 19 | 11 | 70.8 | 15.5 | 13.7 | paved |
| Neue Linie | 127.7 | 80 | 9 | 3 | 31.1 | 63.5 | 5.4 | compacted |
| Lauerscher Weg | 110.5 | 56 | 10 | 1 | 97.1 | 2.9 | 0.0 | paved |
| Ostuferweg | 108.5 | 45 | 9 | 1 | 100.0 | 0.0 | 0.0 | paved |
| Kurt-Eisner-Straße | 96.8 | 65 | 6 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Semmelweisstraße | 72.5 | 77 | 8 | 5 | 100.0 | 0.0 | 0.0 | paved |
| An der Tabaksmühle | 49.0 | 81 | 8 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Riebeckstraße | 47.1 | 93 | 10 | 7 | 100.0 | 0.0 | 0.0 | paved |
| Dieskaustraße | 44.3 | 38 | 7 | 5 | 100.0 | 0.0 | 0.0 | paved |
| Am Teilungswehr | 42.3 | 56 | 8 | 6 | 100.0 | 0.0 | 0.0 | paved |
| Prager Straße | 41.5 | 77 | 6 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Richard-Lehmann-Straße | 41.4 | 47 | 7 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Kregelstraße | 41.0 | 77 | 8 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Holsteinstraße | 40.5 | 86 | 9 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Friedhofsweg | 39.0 | 78 | 9 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Möbiusstraße | 36.7 | 153 | 19 | 8 | 100.0 | 0.0 | 0.0 | paved |
| Oststraße | 36.6 | 56 | 6 | 5 | 100.0 | 0.0 | 0.0 | paved |
| Equipagenweg | 34.7 | 45 | 7 | 1 | 100.0 | 0.0 | 0.0 | paved |
| Kelchsteinlinie | 34.1 | 32 | 5 | 1 | 100.0 | 0.0 | 0.0 | paved |
| Die Linie | 33.2 | 50 | 6 | 2 | 70.1 | 28.8 | 1.1 | paved |
| Zwickauer Straße | 32.9 | 82 | 8 | 3 | 100.0 | 0.0 | 0.0 | paved |
| Kurt-Günther-Straße | 32.8 | 131 | 16 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Schleußiger Weg | 32.1 | 65 | 8 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Willi-Bredel-Straße | 31.3 | 70 | 5 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Lerchenrain | 30.9 | 53 | 4 | 1 | 100.0 | 0.0 | 0.0 | paved |
| Raschwitzer Straße | 24.7 | 58 | 7 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Hans-Marchwitza-Straße | 24.2 | 89 | 7 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Frau-Holle-Weg | 21.9 | 70 | 5 | 4 | 100.0 | 0.0 | 0.0 | paved |
| Siegfriedstraße | 20.0 | 56 | 6 | 2 | 100.0 | 0.0 | 0.0 | paved |
| Brückenstraße | 19.2 | 25 | 3 | 5 | 100.0 | 0.0 | 0.0 | paved |

## Data-quality warnings

- 2026-07-11T1434-strava-19443093502: Valhalla map-match failed (Valhalla trace_attributes failed (400): {"error_code":444,"error":"Map Match algorithm failed to find path: map_snap algorithm failed to snap the shape points to the correct shape.","status_code":400,"status":"Bad Request"})
- 2026-08-07T1926-strava-19679418683: matched length 32.89 km differs from recorded 46.68 km (ratio 0.70)
- 2026-08-20T1942-strava-19834142146: matched length 9.16 km differs from recorded 18.22 km (ratio 0.50)
- 2026-09-02T0742-strava-20002990674: matched length 19.63 km differs from recorded 26.98 km (ratio 0.73)
- 2026-09-04T0832-strava-20050983203: matched length 11.38 km differs from recorded 16.05 km (ratio 0.71)
- 2026-09-18T0717-strava-20235511479: matched length 12.62 km differs from recorded 18.62 km (ratio 0.68)
- 2026-09-24T0736-strava-20335933634: matched length 28.11 km differs from recorded 42.30 km (ratio 0.66)
- 2026-12-21T1336-strava-21429092521: matched length 1.35 km differs from recorded 0.89 km (ratio 1.52)
