from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .bikes import apply_bikes, load_bikes
from .extensions import (
    DEFAULT_EXTENSION_SETTINGS,
    apply_extension_proposals,
    find_timeline_track,
    plan_extension,
)
from .geo import TrackPoint, elevation_gain_m, read_gpx, write_gpx
from .matching import movement_windows, overlap_seconds, routes_match, windows_overlap
from .model import (
    SCHEMA_VERSION,
    load_activity,
    load_activities,
    save_activity,
    track_path_for,
)
from .util import iso, parse_dt, round_or_none, to_local


def _markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "_None._\n"
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |")
    return "\n".join(lines) + "\n"


def _format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return "—"
    total = int(round(float(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def fill_from_timeline(
    root: str | Path,
    year: int = 2026,
    candidates_path: str | Path | None = None,
    min_overlap_s: int = 60,
    partial_margin_s: int = 600,
    report_path: str | Path | None = None,
    prune_covered: bool = False,
    extend: bool = True,
    extension_settings: dict | None = None,
) -> dict:
    root = Path(root)
    if candidates_path is None:
        candidates_path = root / "imports" / "processed" / "timeline_candidates.json"
    candidates_path = Path(candidates_path)
    if not candidates_path.exists():
        raise FileNotFoundError(
            f"no staged Timeline candidates at {candidates_path}; run 'import-timeline' first"
        )
    with open(candidates_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    candidates = payload.get("candidates") or []
    config = load_bikes(root)
    if config.issues:
        raise ValueError("bikes.yaml is invalid:\n" + "\n".join(config.issues))

    recorded = []
    strava_count = 0
    intervals_count = 0
    timeline_existing: list[tuple[Path, datetime, datetime, str]] = []
    year_dir = root / "activities" / str(year)
    for path in sorted(year_dir.glob("*.yaml")) if year_dir.exists() else []:
        activity = load_activity(path)
        source = activity.get("source")
        if source in {"strava", "intervals"}:
            route_file = (activity.get("route") or {}).get("file")
            gpx_path = path.parent / route_file if route_file else None
            points = read_gpx(gpx_path) if gpx_path and gpx_path.exists() else []
            start_dt = parse_dt(activity["start"])
            end_dt = parse_dt(activity["end"])
            prefix_s = sum(
                int(item.get("extension_duration_s") or 0)
                for item in (activity.get("route") or {}).get("extensions") or []
                if item.get("side") == "prefix"
            )
            suffix_s = sum(
                int(item.get("extension_duration_s") or 0)
                for item in (activity.get("route") or {}).get("extensions") or []
                if item.get("side") == "suffix"
            )
            if prefix_s or suffix_s:
                core_start = start_dt + timedelta(seconds=prefix_s)
                core_end = end_dt - timedelta(seconds=suffix_s)
                core_points = [
                    point for point in points
                    if point.time is not None and core_start <= point.time <= core_end
                ]
                if len(core_points) >= 2:
                    match_points = core_points
                    match_windows = movement_windows(core_points, core_start, core_end)
                else:
                    match_points = points
                    match_windows = movement_windows(points, start_dt, end_dt)
            else:
                match_points = points
                match_windows = movement_windows(points, start_dt, end_dt)
            recorded.append(
                {
                    "id": activity["id"],
                    "start": start_dt,
                    "end": end_dt,
                    "source": source,
                    "path": path,
                    "activity": activity,
                    "points": points,
                    "windows": movement_windows(points, start_dt, end_dt),
                    "match_points": match_points,
                    "match_windows": match_windows,
                }
            )
            if source == "strava":
                strava_count += 1
            else:
                intervals_count += 1
        elif activity.get("source") == "timeline":
            timeline_existing.append(
                (
                    path,
                    parse_dt(activity["start"]),
                    parse_dt(activity["end"]),
                    str(activity.get("id") or path.stem),
                )
            )

    archive_root = (
        root / "work" / "superseded" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if prune_covered
        else None
    )
    recorded_superseded: list[dict] = []
    recorded_pruned = 0
    if len(recorded) > 1:
        parent = list(range(len(recorded)))

        def find(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        def union(first: int, second: int) -> None:
            root_first, root_second = find(first), find(second)
            if root_first != root_second:
                parent[root_second] = root_first

        pair_overlaps: dict[tuple[str, str], float] = {}
        for i in range(len(recorded)):
            for j in range(i + 1, len(recorded)):
                first, second = recorded[i], recorded[j]
                overlap = windows_overlap(first["match_windows"], second["match_windows"])
                if overlap <= min_overlap_s:
                    continue
                if not routes_match(
                    first["match_points"],
                    second["match_points"],
                    first["match_windows"],
                    second["match_windows"],
                ):
                    continue
                union(i, j)
                pair_overlaps[(first["id"], second["id"])] = round(overlap, 1)
                pair_overlaps[(second["id"], first["id"])] = round(overlap, 1)
        components: dict[int, list[int]] = {}
        for index in range(len(recorded)):
            components.setdefault(find(index), []).append(index)
        loser_indices: set[int] = set()
        for indices in components.values():
            if len(indices) < 2:
                continue
            def rank(index: int):
                item = recorded[index]
                metrics = item["activity"].get("metrics") or {}
                return (
                    1 if item["source"] == "strava" else 0,
                    float(metrics.get("distance_km") or 0.0),
                    float(metrics.get("moving_time_s") or 0.0),
                )
            winner_index = max(indices, key=rank)
            winner = recorded[winner_index]
            losers = [recorded[i] for i in indices if i != winner_index]
            for loser in losers:
                loser_indices.add(recorded.index(loser))
                recorded_superseded.append(
                    {
                        "id": loser["id"],
                        "source": loser["source"],
                        "winner": winner["id"],
                        "overlap_s": pair_overlaps.get((winner["id"], loser["id"]), 0.0),
                        "distance_km": (loser["activity"].get("metrics") or {}).get("distance_km"),
                    }
                )
            if prune_covered:
                winner_activity = winner["activity"]
                winner_metrics = winner_activity.setdefault("metrics", {})
                changed = False
                for loser in losers:
                    loser_activity = loser["activity"]
                    if (
                        winner_activity.get("bike") == "unknown"
                        and loser_activity.get("bike_source") == "manual"
                        and loser_activity.get("bike") != "unknown"
                    ):
                        winner_activity["bike"] = loser_activity["bike"]
                        winner_activity["bike_source"] = "manual"
                        changed = True
                if "avg_heart_rate_bpm" not in winner_metrics:
                    hr_losers = [
                        loser for loser in losers
                        if "avg_heart_rate_bpm" in (loser["activity"].get("metrics") or {})
                    ]
                    if hr_losers:
                        weighted = 0.0
                        total_weight = 0.0
                        max_hr = None
                        samples_total = 0
                        for loser in hr_losers:
                            lm = loser["activity"].get("metrics") or {}
                            weight = float(lm.get("heart_rate_samples") or 1)
                            weighted += float(lm["avg_heart_rate_bpm"]) * weight
                            total_weight += weight
                            samples_total += int(lm.get("heart_rate_samples") or 0)
                            if lm.get("max_heart_rate_bpm") is not None:
                                max_hr = max(max_hr or 0, int(lm["max_heart_rate_bpm"]))
                        winner_metrics["avg_heart_rate_bpm"] = int(round(weighted / total_weight))
                        if max_hr is not None:
                            winner_metrics["max_heart_rate_bpm"] = max_hr
                        if samples_total:
                            winner_metrics["heart_rate_samples"] = samples_total
                        changed = True
                if changed:
                    save_activity(winner["path"], winner_activity)
                for loser in losers:
                    loser_path = loser["path"]
                    if not loser_path.exists():
                        continue
                    activity = loser["activity"]
                    destination = archive_root / loser_path.relative_to(root)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    route_file = (activity.get("route") or {}).get("file")
                    if route_file:
                        gpx_source = loser_path.parent / route_file
                        if gpx_source.exists():
                            gpx_destination = destination.parent / route_file
                            gpx_destination.parent.mkdir(parents=True, exist_ok=True)
                            if gpx_destination.exists():
                                gpx_destination.unlink()
                            shutil.move(str(gpx_source), str(gpx_destination))
                    if destination.exists():
                        destination.unlink()
                    shutil.move(str(loser_path), str(destination))
                    recorded_pruned += 1
        if prune_covered and loser_indices:
            recorded = [item for index, item in enumerate(recorded) if index not in loser_indices]
            strava_count = sum(1 for item in recorded if item["source"] == "strava")
            intervals_count = sum(1 for item in recorded if item["source"] == "intervals")

    included: list[dict] = []
    covered: list[dict] = []
    partial: list[dict] = []
    existing: list[str] = []
    warnings: list[str] = []
    if recorded_superseded and not prune_covered:
        warnings.append(
            f"{len(recorded_superseded)} recorded ride(s) duplicate another recording; "
            "re-run 'fill --prune-covered' to archive them under work/superseded/."
        )
    if not recorded:
        warnings.append(
            f"no Strava rides are imported for {year}; every Timeline candidate is treated as a gap. "
            "Import Strava and re-run 'fill' to reconcile duplicates."
        )
    written = 0
    extension_by_candidate: dict[str, list[dict]] = {}
    extension_proposals: dict[tuple[str, str], dict] = {}
    rejected_extensions: list[dict] = []
    extension_settings = extension_settings or {}

    for candidate in candidates:
        start = parse_dt(candidate["start"])
        end = parse_dt(candidate["end"])
        if to_local(start).year != year:
            continue

        overlaps = []
        for ride in recorded:
            overlap_s = overlap_seconds(start, end, ride["windows"])
            if overlap_s > min_overlap_s:
                overlaps.append((overlap_s, ride))
        if overlaps:
            overlaps.sort(key=lambda item: item[0], reverse=True)
            overlap_s, best_ride = overlaps[0]
            ride_span_start = min(ride["start"] for _, ride in overlaps)
            ride_span_end = max(ride["end"] for _, ride in overlaps)
            outside_s = max(0.0, (ride_span_start - start).total_seconds()) + max(
                0.0, (end - ride_span_end).total_seconds()
            )
            entry = {
                "id": candidate["id"],
                "start": start,
                "end": end,
                "covered_by": best_ride["id"],
                "overlap_s": int(round(overlap_s)),
                "outside_s": int(round(outside_s)),
                "geometry_distance_km": candidate.get("geometry_distance_km"),
                "extensions": [],
            }
            covered.append(entry)
            if outside_s > partial_margin_s:
                partial.append(entry)

            if extend and outside_s >= float(
                extension_settings.get("min_extension_s", DEFAULT_EXTENSION_SETTINGS["min_extension_s"])
            ):
                earliest = min((ride for _, ride in overlaps), key=lambda r: r["start"])
                latest = max((ride for _, ride in overlaps), key=lambda r: r["end"])
                track, track_quality, _ = find_timeline_track(root, year, candidate)
                targets = []
                if start < earliest["start"]:
                    targets.append((earliest, "prefix"))
                if end > latest["end"] and (latest["id"], "suffix") not in {
                    (ride["id"], side) for ride, side in targets
                }:
                    targets.append((latest, "suffix"))
                for ride, side in targets:
                    plan = plan_extension(
                        candidate, ride, side, track, track_quality, extension_settings
                    )
                    if not plan.get("ok"):
                        reason = str(plan.get("reason") or "rejected")
                        if "below threshold" not in reason:
                            rejected_extensions.append(
                                {
                                    "candidate_id": candidate["id"],
                                    "ride_id": ride["id"],
                                    "side": side,
                                    "reason": reason,
                                }
                            )
                        continue
                    key = (ride["id"], side)
                    current = extension_proposals.get(key)
                    if current is None or (
                        plan["boundary_distance_m"], -plan["extension_distance_km"]
                    ) < (
                        current["boundary_distance_m"],
                        -current["extension_distance_km"],
                    ):
                        extension_proposals[key] = plan
                    extension_by_candidate.setdefault(candidate["id"], []).append(plan)
                    entry["extensions"].append(
                        {
                            "side": side,
                            "recorded_id": ride["id"],
                            "distance_km": round(plan["extension_distance_km"], 2),
                            "duration_s": int(round(plan["extension_duration_s"])),
                            "boundary_distance_m": round(plan["boundary_distance_m"], 1),
                            "avg_speed_kmh": round(plan["extension_speed_kmh"], 1),
                            "probability": round(plan["probability"], 2),
                        }
                    )
            continue

        target = root / "activities" / str(year) / f"{candidate['id']}.yaml"
        if target.exists():
            existing.append(candidate["id"])
            continue

        points = [TrackPoint.from_dict(p) for p in candidate.get("points") or []]
        if len(points) < 2:
            warnings.append(f"{candidate['id']}: fewer than two points; skipped")
            continue
        gpx_path = track_path_for(root, year, candidate["id"])
        write_gpx(gpx_path, points, name=f"Timeline ride {to_local(start).date().isoformat()}")
        geometry_km = float(candidate.get("geometry_distance_km") or 0.0)
        moving_s = int(candidate.get("moving_time_estimate_s") or candidate.get("elapsed_time_s") or 0)
        elapsed_s = int(candidate.get("elapsed_time_s") or 0)
        avg_speed = round(geometry_km / (moving_s / 3600.0), 2) if moving_s and geometry_km else None
        elevation = elevation_gain_m(points)
        activity = {
            "schema": SCHEMA_VERSION,
            "id": candidate["id"],
            "source": "timeline",
            "source_id": candidate["source_id"],
            "name": None,
            "activity_type": "Ride",
            "start": iso(start),
            "end": iso(end),
            "bike": "unknown",
            "bike_source": "unknown",
            "route": {
                "file": f"tracks/{candidate['id']}.gpx",
                "quality": "approximate",
                "confidence": "low",
            },
            "metrics": {
                "distance_km": round(geometry_km, 3),
                "moving_time_s": moving_s,
                "elapsed_time_s": elapsed_s,
                "elevation_gain_m": round_or_none(elevation, 1),
                "avg_speed_kmh": avg_speed,
                "speed_quality": "estimated",
            },
            "timeline": {
                "segments": candidate.get("segments") or [],
                "stop_gaps_s": candidate.get("stop_gaps_s") or [],
                "reported_distance_km": candidate.get("reported_distance_km"),
                # Preserve the original Timeline anchors separately from the
                # reconstructed route so --force can re-match safely.
                "anchors": [p.to_dict() for p in points],
            },
        }
        apply_bikes(activity, config, target.parent)
        save_activity(target, activity)
        written += 1
        included.append(
            {
                "id": candidate["id"],
                "start": start,
                "end": end,
                "distance_km": round(geometry_km, 3),
                "moving_time_s": moving_s,
                "bike": activity["bike"],
                "bike_source": activity["bike_source"],
                "reported_distance_km": candidate.get("reported_distance_km"),
            }
        )

    selected_proposals = list(extension_proposals.values())
    applied_extensions = (
        apply_extension_proposals(root, year, selected_proposals)
        if selected_proposals and extend
        else []
    )
    extensions_applied = sum(len(item["extensions"]) for item in applied_extensions)
    prefix_extensions = sum(
        1
        for applied in applied_extensions
        for ext in applied["extensions"]
        if ext["side"] == "prefix"
    )
    suffix_extensions = sum(
        1
        for applied in applied_extensions
        for ext in applied["extensions"]
        if ext["side"] == "suffix"
    )

    # Existing Timeline activities that a newly imported Strava ride now covers.
    stale: list[tuple[Path, str, str]] = []
    for path, start, end, aid in timeline_existing:
        if not recorded:
            break
        best_overlap = 0.0
        best_strava = None
        for ride in recorded:
            overlap_s = overlap_seconds(start, end, ride["windows"])
            if overlap_s > best_overlap:
                best_overlap = overlap_s
                best_strava = ride["id"]
        if best_strava and best_overlap > min_overlap_s:
            stale.append((path, aid, best_strava))

    pruned = 0
    if prune_covered and stale:
        assert archive_root is not None
        for path, aid, _ in stale:
            activity = load_activity(path)
            destination = archive_root / path.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            route_file = (activity.get("route") or {}).get("file")
            if route_file:
                gpx_source = path.parent / route_file
                if gpx_source.exists():
                    gpx_destination = destination.parent / route_file
                    gpx_destination.parent.mkdir(parents=True, exist_ok=True)
                    if gpx_destination.exists():
                        gpx_destination.unlink()
                    shutil.move(str(gpx_source), str(gpx_destination))
            if destination.exists():
                destination.unlink()
            shutil.move(str(path), str(destination))
            pruned += 1

    if stale and not prune_covered:
        warnings.append(
            f"{len(stale)} existing Timeline ride(s) are now covered by recorded rides; "
            "re-run 'fill --prune-covered' to archive them under work/superseded/."
        )

    # Include pre-existing timeline records in the bike review count.
    unknown_total = 0
    for path in sorted(year_dir.glob("*.yaml")) if year_dir.exists() else []:
        activity = load_activity(path)
        if activity.get("bike") == "unknown":
            unknown_total += 1

    if report_path is None:
        report_path = root / "reports" / f"reconciliation-{year}.md"
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report = _render_report(
        year=year,
        candidates=len([c for c in candidates if to_local(parse_dt(c["start"])).year == year]),
        included=included,
        existing=existing,
        covered=covered,
        partial=partial,
        unknown_total=unknown_total,
        warnings=warnings,
        min_overlap_s=min_overlap_s,
        partial_margin_s=partial_margin_s,
        recorded_rides=len(recorded),
        strava_rides=strava_count,
        intervals_rides=intervals_count,
        stale=stale,
        pruned=pruned,
        prune_covered=prune_covered,
        applied_extensions=applied_extensions,
        rejected_extensions=rejected_extensions,
        extensions_applied=extensions_applied,
        recorded_superseded=recorded_superseded,
        recorded_pruned=recorded_pruned,
    )
    report_path.write_text(report, encoding="utf-8")

    return {
        "candidates": len([c for c in candidates if to_local(parse_dt(c["start"])).year == year]),
        "written": written,
        "included": len(included),
        "existing": len(existing),
        "covered_by_strava": len(covered),
        "covered_by_recorded": len(covered),
        "partial_overlaps": len(partial),
        "unknown_bikes": unknown_total,
        "strava_rides": strava_count,
        "intervals_rides": intervals_count,
        "recorded_rides": len(recorded),
        "stale_timeline": len(stale),
        "pruned": pruned,
        "extensions_applied": extensions_applied,
        "prefix_extensions": prefix_extensions,
        "suffix_extensions": suffix_extensions,
        "rejected_extensions": len(rejected_extensions),
        "recorded_superseded": len(recorded_superseded),
        "recorded_pruned": recorded_pruned,
        "intervals_superseded": sum(
            1 for item in recorded_superseded if item["source"] == "intervals"
        ),
        "strava_duplicates_superseded": sum(
            1 for item in recorded_superseded if item["source"] == "strava"
        ),
        "warnings": warnings,
        "report_path": str(report_path),
    }


def _render_report(
    year: int,
    candidates: int,
    included: list[dict],
    existing: list[str],
    covered: list[dict],
    partial: list[dict],
    unknown_total: int,
    warnings: list[str],
    min_overlap_s: int,
    partial_margin_s: int,
    recorded_rides: int = 0,
    strava_rides: int = 0,
    intervals_rides: int = 0,
    stale: list[tuple[Path, str, str]] | None = None,
    pruned: int = 0,
    prune_covered: bool = False,
    applied_extensions: list[dict] | None = None,
    rejected_extensions: list[dict] | None = None,
    extensions_applied: int = 0,
    recorded_superseded: list[dict] | None = None,
    recorded_pruned: int = 0,
) -> str:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    lines = [
        f"# Timeline reconciliation — {year}",
        "",
        f"Generated: {now}",
        "",
        "Recorded rides (Strava or intervals.icu) win over Timeline when their start and "
        "end match. A Timeline candidate that only partially overlaps a recorded ride is "
        "used to extend the recorded route when the missing prefix/suffix is plausible and "
        "spatially continuous. A covered ride is flagged as a **partial overlap** when its "
        f"candidate extends more than {partial_margin_s} s beyond the recorded ride.",
        "",
        "## Summary",
        "",
        f"- Recorded rides available as primary source: **{recorded_rides}** "
        f"(Strava: {strava_rides}, intervals.icu: {intervals_rides})",
        f"- Timeline cycling candidates: **{candidates}**",
        f"- Newly written Timeline rides: **{len(included)}**",
        f"- Already present from an earlier run and left untouched: {len(existing)}",
        f"- Covered by recorded rides (excluded as separate rides): **{len(covered)}**",
        f"- Timeline extensions applied to recorded routes: **{extensions_applied}**",
        f"- Partial overlaps needing a look: **{len(partial)}**",
        f"- Existing Timeline rides superseded by recorded rides: **{len(stale or [])}** "
        f"(archived this run: {pruned}{'' if prune_covered or not stale else '; run fill --prune-covered'})",
        f"- Recorded rides superseded by duplicate recording: **{len(recorded_superseded or [])}** "
        f"(archived this run: {recorded_pruned}{'' if prune_covered or not recorded_superseded else '; run fill --prune-covered'})",
        f"- Activities in {year} still without a bike: **{unknown_total}**",
        "",
        "## Included Timeline rides",
        "",
    ]
    rows = [
        [
            to_local(item["start"]).strftime("%Y-%m-%d"),
            f"{to_local(item['start']).strftime('%H:%M')}–{to_local(item['end']).strftime('%H:%M')}",
            f"{item['distance_km']:.1f}",
            _format_duration(item["moving_time_s"]),
            f"{item['bike']} ({item['bike_source']})",
            item["id"],
        ]
        for item in included
    ]
    lines.append(
        _markdown_table(
            ["Date", "Local time", "Rough km", "Moving time (est.)", "Bike", "Activity"],
            rows,
        )
    )

    lines += ["", "## Covered by recorded rides", ""]
    rows = [
        [
            to_local(item["start"]).strftime("%Y-%m-%d %H:%M"),
            f"{_format_duration(item['overlap_s'])}",
            f"{_format_duration(item['outside_s'])}",
            item["covered_by"],
            ", ".join(
                f"{ext['side']} +{ext['distance_km']} km / {_format_duration(ext['duration_s'])}"
                for ext in item.get("extensions", [])
            )
            or "—",
        ]
        for item in covered
    ]
    lines.append(
        _markdown_table(
            [
                "Timeline start",
                "Overlap with recorded",
                "Outside recorded",
                "Recorded activity",
                "Timeline extension",
            ],
            rows,
        )
    )

    lines += ["", "## Partial overlaps to review", ""]
    rows = [
        [
            to_local(item["start"]).strftime("%Y-%m-%d %H:%M"),
            _format_duration(item["overlap_s"]),
            _format_duration(item["outside_s"]),
            item["covered_by"],
            item["id"],
        ]
        for item in partial
    ]
    lines.append(
        _markdown_table(
            ["Timeline start", "Overlap", "Outside recorded", "Covered by", "Timeline ID"],
            rows,
        )
    )

    lines += ["", "## Timeline extensions applied", ""]
    rows = []
    for applied in applied_extensions or []:
        for ext in applied.get("extensions", []):
            rows.append(
                [
                    to_local(parse_dt(applied["start"])).strftime("%Y-%m-%d")
                    if applied.get("start")
                    else "",
                    applied["ride_id"],
                    ext["timeline_id"],
                    ext["side"],
                    f"+{ext['extension_distance_km']} km / {_format_duration(ext['extension_duration_s'])}",
                    f"{ext['boundary_distance_m']} m",
                    f"{ext['extension_avg_speed_kmh']} km/h (p={ext['min_cycling_probability']})",
                ]
            )
    lines.append(
        _markdown_table(
            [
                "Ride date",
                "Recorded activity",
                "Timeline candidate",
                "Side",
                "Extension",
                "Boundary gap",
                "Ext. speed / cycling prob.",
            ],
            rows,
        )
    )

    lines += ["", "## Extension proposals rejected", ""]
    rows = [
        [
            to_local(parse_dt(item["start"])).strftime("%Y-%m-%d %H:%M")
            if item.get("start")
            else "",
            item["ride_id"],
            item["candidate_id"],
            item["side"],
            item["reason"],
        ]
        for item in rejected_extensions or []
    ]
    lines.append(
        _markdown_table(
            ["Date", "Recorded activity", "Timeline candidate", "Side", "Reason"],
            rows,
        )
    )

    lines += ["", "## Recorded rides superseded", ""]
    rows = [
        [
            item["source"],
            item["id"],
            item["winner"],
            _format_duration(item.get("overlap_s")),
            f"{float(item.get('distance_km') or 0.0):.1f}",
        ]
        for item in recorded_superseded or []
    ]
    lines.append(
        _markdown_table(
            ["Source", "Superseded activity", "Kept activity", "Active overlap", "Superseded km"],
            rows,
        )
    )

    lines += ["", "## Warnings", ""]
    if warnings:
        lines.extend(f"- {warning}" for warning in warnings)
    else:
        lines.append("_None._")
    lines.append("")
    return "\n".join(lines)


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    return _markdown_table(headers, rows)
