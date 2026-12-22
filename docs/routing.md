# Reconstructing Timeline routes

Google Timeline only stores sparse anchor points. A ride that is recorded in
Timeline but not in Strava is therefore first written as an `approximate` track:
the anchors are connected by straight lines, so distance is a lower bound and
the line can cut across blocks, parks and water.

`./rad match-timeline` replaces those straight lines with a plausible bicycle
route on OpenStreetMap roads using a **local** Valhalla instance. No location
data leaves the machine during matching.

## One-time local routing service

The OSM extract and routing tiles are kept under `work/`, which is gitignored.
The commands below use the Germany extract (the 2026 Timeline export is almost
entirely inside Germany). Larger or additional extracts can be dropped into the
same directory later.

```sh
mkdir -p work/valhalla
curl -L --fail -o work/valhalla/germany-latest.osm.pbf \
  https://download.geofabrik.de/europe/germany-latest.osm.pbf

docker run -d --name rad-valhalla --restart unless-stopped \
  -p 127.0.0.1:8002:8002 \
  -v "$PWD/work/valhalla:/custom_files" \
  -e server_threads=8 \
  -e build_admins=False -e build_time_zones=False -e build_elevation=False \
  ghcr.io/valhalla/valhalla-scripted:latest
```

The first start builds routing tiles and can take several minutes. Follow it
with `docker logs -f rad-valhalla`; when it is ready,
`curl -s http://127.0.0.1:8002/status` returns JSON. The port is bound to
loopback only. To refresh the map later, replace the PBF file and run
`docker restart rad-valhalla`; Valhalla rebuilds its tiles automatically when
the file hash changes. Stop it with `docker stop rad-valhalla`.

## Matching

```sh
./rad match-timeline
```

For every Timeline activity whose route quality is `approximate`:

1. Read its anchor points and timestamps from the GPX track.
2. First send the anchors to the local Valhalla `/trace_route` endpoint with
   `costing=bicycle`, `shape_match=map_snap` and a 100 m snap radius.
3. If map-snapping truncates the trace (its route is implausibly shorter than
   the anchors) or fails, fall back to explicit `/route` legs between
   consecutive anchors. Anchors that imply impossible speeds or large detours
   are removed iteratively; the remaining road legs are concatenated. This
   fallback is marked `"method": "ordered_route"` in the provenance block.
4. Replace the GPX track with the reconstructed route and interpolate anchor
   times along it.
5. Mark the route `map_matched` and store `route.confidence`, plus a small
   `route.routing` provenance block (engine, costing, method, anchor count,
   removed anchors, leg count, detour ratio). Recompute distance and average
   speed; speed quality stays `estimated` because the route does not add
   timing information.
6. On failure, leave the ride and its approximate track untouched. The command
   lists every failed activity and exits successfully; rerun after fixing the
   routing service.

Useful options:

- `--dry-run` matches and reports without writing tracks or YAML.
- `--force` re-matches rides that are already `map_matched`.
- `--search-radius-m` controls how far an anchor may snap (default 100 m).
- `--workers` and `--timeout` tune concurrency and the per-request timeout.
- `--url` points at another Valhalla endpoint.

## Confidence and limits

The confidence is a heuristic, not a guarantee:

- `high`: one continuous `trace_route` leg, at least five anchors, route length
  at most 1.35× the straight-line anchor length.
- `medium`: one `trace_route` leg at most 1.8×; a short ride with at most four
  anchors; or an `ordered_route` fallback without removed anchors on a short
  route.
- `low`: multiple matched legs, a longer detour, or an `ordered_route` fallback
  that had to remove implausible anchors.

A `trace_route` result whose length is more than 3× or less than 0.9× the
straight-line anchor length is rejected as a bad/truncated snap and sent to the
fallback. The fallback accepts a wider lower ratio because noisy Timeline
anchor polylines can zigzag around the road route. Very sparse anchors, wrong
activity labels, GPS noise and endpoints outside the OSM extract can still
produce a wrong but plausible-looking route. Review low-confidence rides before
relying on them; the original Timeline anchors remain in the `timeline` block
of each activity file.
