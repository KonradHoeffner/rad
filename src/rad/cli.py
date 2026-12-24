from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .bike_model import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    write_bike_model,
)
from .bikes import apply_to_all, load_bikes, set_manual_bike
from .clusters import (
    DEFAULT_FEATURES,
    FEATURE_PRESETS,
    PURPOSE_FEATURES,
    analyze_speed_variability,
    run_cluster_analysis,
)
from .commute import generate_commute_report
from .corners import analyze_corners
from .heatmap_video import (
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LON,
    DEFAULT_CRF,
    DEFAULT_ENCODER,
    DEFAULT_HEAT_SCALE,
    DEFAULT_HEIGHT_KM,
    ENCODER_CHOICES,
    POSTER_ORIENTATIONS,
    generate_heatmap_video,
)
from .heartrate import generate_heart_rate_analysis
from .intervals import import_intervals, sync_intervals
from .mapapp import serve_map
from .plots import generate_overview_plots
from .gap_repair import repair_recorded_gap
from .reconcile import fill_from_timeline
from .routing import refine_timeline
from .site import build_site
from .stats import write_stats
from .strava import import_strava
from .surfaces import analyze_surfaces
from .timeline import import_timeline
from .weather import generate_weather_report
from .timeline_edits import enrich_timeline_from_edits
from .util import default_root
from .validate import validate


def _repo(args: argparse.Namespace) -> Path:
    return Path(args.repo).expanduser().resolve() if getattr(args, "repo", None) else default_root()


def _cmd_import_strava(args: argparse.Namespace) -> int:
    result = import_strava(_repo(args), args.path, year=args.year, replace=args.replace)
    print(f"Strava rows: {result['rows']}")
    print(f"  imported: {result['imported']}")
    print(f"  skipped existing: {result['skipped_existing']}")
    print(f"  skipped other year: {result['skipped_year']}")
    print(f"  skipped non-cycling type: {result['skipped_type']}")
    print(f"  outdoor rides without usable GPX: {result['missing_track']}")
    if result["track_errors"]:
        print("  track issues:")
        for item in result["track_errors"]:
            print(f"    - {item}")
    if result["unmapped_gears"]:
        print("  gear labels not mapped to bikes yet:")
        for item in result["unmapped_gears"]:
            print(f"    - {item!r}")
    return 0


def _cmd_import_timeline(args: argparse.Namespace) -> int:
    result = import_timeline(
        _repo(args),
        paths=args.paths,
        year=args.year,
        max_stop_s=int(args.max_stop_min * 60),
        max_stop_distance_m=args.max_stop_distance_m,
        out_path=args.out,
    )
    print("Timeline activity types found:")
    for kind, count in result["type_counts"].items():
        print(f"  {kind}: {count}")
    print(f"Cycling segments: {result['cycling_segments']}")
    print(f"Cycling candidates after merging stops: {result['candidates']}")
    for warning in result["warnings"]:
        print(f"  warning: {warning}")
    print(f"Staged candidates: {result['out_path']}")
    print("Raw Timeline data remains under imports/ and is gitignored.")
    return 0


def _cmd_sync_intervals(args: argparse.Namespace) -> int:
    result = sync_intervals(
        _repo(args),
        year=args.year,
        download_fit=not args.metadata_only,
        force=args.force,
    )
    print(f"intervals.icu activities: {result['activities']}")
    print(f"  Strava stubs (metadata only, no route available): {result['strava_stubs']}")
    print(f"  non-Strava: {result['non_strava']}")
    print(f"  non-Strava cycling: {result['cycling']} (non-cycling: {result['non_cycling']})")
    if not args.metadata_only:
        print(f"  FIT downloaded: {result['downloaded']}")
        print(f"  FIT already present: {result['already_present']}")
        print(f"  FIT download failed: {result['download_failed']}")
        for error in result["errors"]:
            print(f"    - {error}")
    print(f"Metadata: {result['metadata_path']}")
    print(f"FIT directory: {result['fit_dir']}")
    return 0


def _cmd_import_intervals(args: argparse.Namespace) -> int:
    result = import_intervals(
        _repo(args),
        year=args.year,
        replace=args.replace,
        metadata_path=args.metadata,
        fit_dir=args.fit_dir,
        refresh_existing=getattr(args, "refresh_metrics", False),
    )
    print(f"intervals.icu activities: {result['activities']}")
    print(f"  Strava stubs skipped: {result['strava_stubs']}")
    print(f"  non-cycling skipped: {result['skipped_non_cycling']}")
    print(f"  other year skipped: {result['skipped_year']}")
    print(f"  already present skipped: {result['skipped_existing']}")
    print(f"  HR metrics refreshed: {result['refreshed']}")
    print(f"  missing FIT: {result['missing_fit']}")
    print(f"  no GPS: {result['no_gps']}")
    print(f"  virtual: {result['virtual']}")
    print(f"  imported: {result['imported']}")
    if result["track_errors"]:
        print("  track errors:")
        for error in result["track_errors"]:
            print(f"    - {error}")
    if result["unmapped_gears"]:
        print("  raw intervals gear names not mapped (kept as metadata only):")
        for name in result["unmapped_gears"]:
            print(f"    - {name!r}")
    return 0


def _cmd_fill(args: argparse.Namespace) -> int:
    result = fill_from_timeline(
        _repo(args),
        year=args.year,
        candidates_path=args.candidates,
        min_overlap_s=args.min_overlap_s,
        partial_margin_s=int(args.partial_margin_min * 60),
        report_path=args.report,
        prune_covered=args.prune_covered,
        extend=not args.no_extend,
    )
    print(f"Recorded rides in {args.year}: {result.get('recorded_rides', result['strava_rides'])} "
          f"(Strava: {result['strava_rides']}, intervals.icu: {result.get('intervals_rides', 0)})")
    print(f"Timeline candidates in {args.year}: {result['candidates']}")
    print(f"  written as Timeline rides: {result['written']}")
    print(f"  already present: {result['existing']}")
    print(f"  covered by recorded rides and excluded: {result['covered_by_strava']}")
    print(
        f"  Timeline extensions applied to recorded routes: {result.get('extensions_applied', 0)} "
        f"(prefix: {result.get('prefix_extensions', 0)}, suffix: {result.get('suffix_extensions', 0)}, "
        f"rejected proposals: {result.get('rejected_extensions', 0)})"
    )
    print(f"  partial overlaps to review: {result['partial_overlaps']}")
    print(f"  existing Timeline rides superseded by recorded rides: {result['stale_timeline']} "
          f"(archived: {result['pruned']})")
    print(f"  recorded rides superseded by duplicates: {result.get('recorded_superseded', 0)} "
          f"(archived: {result.get('recorded_pruned', 0)}; intervals: {result.get('intervals_superseded', 0)}, "
          f"strava duplicates: {result.get('strava_duplicates_superseded', 0)})")
    print(f"  activities without a resolved bike: {result['unknown_bikes']}")
    for warning in result["warnings"]:
        print(f"  warning: {warning}")
    print(f"Review report: {result['report_path']}")
    return 0


def _cmd_repair_gap(args: argparse.Namespace) -> int:
    result = repair_recorded_gap(
        _repo(args),
        args.year,
        args.ride_id,
        args.timeline_id,
        candidates_path=args.candidates,
        dry_run=args.dry_run,
        min_gap_s=int(args.min_gap_min * 60),
        min_gap_m=args.min_gap_m,
        max_boundary_m=args.max_boundary_m,
    )
    if result.get("already_repaired"):
        print(f"{result['ride_id']}: already repaired from {result['timeline_id']}")
        return 0
    if not result.get("ok"):
        print(f"Cannot repair {result['ride_id']}: {result['reason']}")
        return 1
    repair = result["repair"]
    verb = "Would repair" if result.get("dry_run") else "Repaired"
    print(f"{verb} {result['ride_id']} from Timeline {result['timeline_id']}")
    print(f"  gap {repair['gap_start']} -> {repair['gap_end']} "
          f"({repair['gap_before_s']} s, {repair['gap_before_m']} m straight)")
    print(f"  added {repair['repair_distance_km']} km / {repair['repair_duration_s']} s "
          f"with {repair['route_points_added']} points")
    print(f"  distance {result['old_distance_km']} -> {result['new_distance_km']} km")
    print(f"  moving time {result['old_moving_time_s']} -> {result['new_moving_time_s']} s")
    print(f"  avg speed {result['old_avg_speed_kmh']} -> {result['new_avg_speed_kmh']} km/h")
    return 0


def _cmd_match_timeline(args: argparse.Namespace) -> int:
    result = refine_timeline(
        _repo(args),
        year=args.year,
        url=args.url,
        workers=args.workers,
        force=args.force,
        dry_run=args.dry_run,
        timeout_s=args.timeout,
        search_radius_m=args.search_radius_m,
    )
    verb = "would refine" if args.dry_run else "refined"
    print(f"Timeline rides selected: {result['selected']}")
    print(f"  {verb}: {result['written']}")
    print(f"  already map-matched and skipped: {result['skipped']}")
    print(f"  failed and left approximate: {result['failed']}")
    for failure in result["failures"]:
        print(f"    - {failure['id']}: {failure['error']}")
    return 0


def _cmd_enrich_timeline(args: argparse.Namespace) -> int:
    result = enrich_timeline_from_edits(
        _repo(args),
        year=args.year,
        edits_path=args.edits,
        apply=not args.dry_run,
        url=args.url,
        timeout_s=args.timeout,
        search_radius_m=args.search_radius_m,
        min_raw_points=args.min_raw_points,
        max_accuracy_m=args.max_accuracy_m,
        min_p90_reduction_m=args.min_p90_reduction_m,
    )
    print(f"Timeline Edits positions: {result['positions']} ({result['gps_positions']} GPS)")
    print(f"Timeline activities with usable anchors: {result['timeline_activities']}")
    print(f"  candidates with raw GPS: {result['candidates']}")
    print(f"  accepted proposals: {result['accepted']}")
    verb = "would enrich" if args.dry_run else "enriched"
    print(f"  {verb}: {result['accepted'] if args.dry_run else result['applied']}")
    print(f"  rejected: {result['rejected']}")
    print(f"  already enriched / skipped: {result['skipped']}")
    print(f"  errors: {result['errors']}")
    for failure in result["failures"]:
        print(f"    - {failure['id']}: {failure['error']}")
    for proposal in result["proposals"]:
        if proposal["accepted"]:
            tag = "would enrich" if args.dry_run else "enriched"
            before = (proposal.get("fit_before") or {}).get("p90_m")
            after = (proposal.get("fit_after") or {}).get("p90_m")
            print(
                f"  {tag} {proposal['id']}: {proposal['old_distance_km']} -> "
                f"{proposal['new_distance_km']} km, p90 {before} -> {after} m, "
                f"{proposal['raw_gps_points']} raw GPS points"
            )
        else:
            print(
                f"  rejected {proposal['id']}: "
                + "; ".join(proposal.get("reasons") or ["not eligible"])
            )
    return 0


def _cmd_bikes(args: argparse.Namespace) -> int:
    root = _repo(args)
    config = load_bikes(root)
    if config.issues:
        print("bikes.yaml issues:")
        for issue in config.issues:
            print(f"  - {issue}")
    if args.apply:
        result = apply_to_all(root, args.year)
        print(f"Applied bike rules/gear to {result['total']} activities; {result['changed']} changed.")
    else:
        print(f"Registered bikes: {', '.join(config.bikes) or '(none)'}")
        print(f"Default bike: {config.default_bike or '(none)'}")
        print(f"Rules: {len(config.rules)}")
        for rule in config.rules:
            print(f"  - {rule.get('id')}: -> {rule.get('bike')} when {rule.get('when')}")
    return 1 if config.issues else 0


def _cmd_bike(args: argparse.Namespace) -> int:
    path = set_manual_bike(_repo(args), args.activity, args.bike)
    print(f"Set bike manually in {path}")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    result = write_stats(_repo(args), year=args.year, write=not args.no_write)
    totals = result["totals"]
    print(f"{args.year}: {totals['all_activities']} activities, "
          f"{totals['all_distance_km']:.1f} km overall")
    print(f"  assigned: {totals['rides']} rides, {totals['distance_km']:.1f} km "
          f"({totals['estimated_rides']} estimated, "
          f"{totals['unknown_rides']} unresolved)")
    if totals["avg_speed_kmh"] is not None:
        print(f"  average speed (distance / moving time): {totals['avg_speed_kmh']:.1f} km/h")
    for bike, bucket in result["per_bike"].items():
        if bucket["rides"]:
            print(f"  {result['bike_config'].bike_name(bike)}: {bucket['rides']} rides, "
                  f"{bucket['distance_km']:.1f} km")
    for warning in result["warnings"]:
        print(f"  warning: {warning}")
    if not args.no_write:
        print(f"Report: {result['report_path']}")
        print(f"CSV:    {result['csv_path']}")
    return 0


def _cmd_map(args: argparse.Namespace) -> int:
    serve_map(
        _repo(args),
        year=args.year,
        host=args.host,
        port=args.port,
        open_browser=not args.no_open,
        heat_spacing_m=args.heat_spacing_m,
    )
    return 0


def _cmd_fetch_osm(args: argparse.Namespace) -> int:
    from .game import build_game_route, build_school_route
    from .osm3d import fetch_osm_cache

    root = _repo(args)
    routes = (
        ("cossi", build_game_route(root)),
        ("school", build_school_route(root)),
    )
    for key, route in routes:
        points = [[p[0], p[1]] for p in (route.get("points") or [])]
        if len(points) < 2:
            print(f"{key}: no route points, skipped")
            continue
        result = fetch_osm_cache(root, key, points, refresh=args.refresh)
        print(
            f"{key}: {result['elements']} OSM elements "
            f"({'cached' if result['cached'] else 'fetched'}) -> {result['path']}"
        )
    print("OSM geometry cache written under work/osm/ (gitignored).")
    return 0


def _cmd_site(args: argparse.Namespace) -> int:
    root = _repo(args)
    out = Path(args.out).expanduser().resolve() if args.out else root / "site"
    result = build_site(root, out)
    print(f"Site: {result['out']}")
    print(f"  rides: {result['rides']} ({result['distance_km']:.1f} km)")
    print(f"  reports: {result['reports']} markdown files ({result['report_files']} files copied)")
    print(f"  map data: {result['map_bytes'] / 1e6:.1f} MB")
    print(f"  speed page: {result['speed_rides']} rides ({result['speed_bytes'] / 1e3:.0f} KB)")
    print("Generated site is gitignored; serve it locally or deploy via the GitHub Pages workflow.")
    return 0


def _cmd_clusters(args: argparse.Namespace) -> int:
    near = None
    if args.near:
        parts = [part.strip() for part in args.near.split(",")]
        if len(parts) != 3:
            raise ValueError("--near must be LAT,LON,RADIUS_M")
        near = (float(parts[0]), float(parts[1]), float(parts[2]))
    if args.features is None:
        feature_names = list(DEFAULT_FEATURES)
    elif args.features.strip() in FEATURE_PRESETS:
        feature_names = list(FEATURE_PRESETS[args.features.strip()])
    else:
        feature_names = [item.strip() for item in args.features.split(",")]
    result = run_cluster_analysis(
        _repo(args),
        year=args.year,
        date_from=args.date_from,
        date_to=args.date_to,
        bikes=[item.strip() for item in args.bikes.split(",")] if args.bikes else None,
        near=near,
        min_near_km=args.min_near_km,
        features=feature_names,
        k=args.k,
        k_min=args.k_min,
        k_max=args.k_max,
        reduction=args.reduction,
        out_dir=args.out,
    )
    print(f"Rides analysed: {result['rides']}")
    print(f"  k={result['k']}, silhouette={result['silhouette']}")
    for cluster in result["clusters"]:
        bikes = ", ".join(f"{name}:{count}" for name, count in cluster["bikes"].items())
        print(
            f"  cluster {cluster['cluster']}: n={cluster['rides']}, "
            f"median {cluster['distance_km_median']} km, "
            f"{cluster['avg_speed_median']} km/h, {bikes}"
        )
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    return 0


def _cmd_variability(args: argparse.Namespace) -> int:
    result = analyze_speed_variability(
        _repo(args),
        year=args.year,
        date_from=args.date_from,
        date_to=args.date_to,
        bikes=[item.strip() for item in args.bikes.split(",")] if args.bikes else None,
        group_by=args.group_by,
        out_dir=args.out,
    )
    print(f"Rides analysed: {result['rides']}")
    for group in result["groups"]:
        print(
            f"  {group['group']}: n={group['rides']}, "
            f"avg speed {group['avg_speed_median_kmh']} km/h "
            f"(IQR {group['avg_speed_iqr_kmh']}, between-ride CV {group['avg_speed_cv_between']}), "
            f"within-ride CV {group['within_speed_cv_median']}"
        )
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    return 0


def _cmd_corners(args: argparse.Namespace) -> int:
    result = analyze_corners(
        _repo(args),
        year=args.year,
        date_from=args.date_from,
        date_to=args.date_to,
        bikes=[item.strip() for item in args.bikes.split(",")] if args.bikes else None,
        sources=[item.strip() for item in args.sources.split(",")] if args.sources else None,
        step_m=args.step_m,
        window_m=args.window_m,
        angle_threshold_deg=args.angle_deg,
        out_dir=args.out,
    )
    print(f"Activities analysed: {result['activities']}, corners detected: {result['corners']}")
    for item in result["summary"]:
        print(
            f"  {item['bike']}: n={item['corners']}, corners/activity={item['corners_per_activity']}, "
            f"corner speed {item['median_corner_speed_kmh']} km/h, "
            f"corner/avg {item['median_corner_to_avg']} (IQR {item['ratio_iqr']})"
        )
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    return 0


def _cmd_surfaces(args: argparse.Namespace) -> int:
    result = analyze_surfaces(
        _repo(args),
        year=args.year,
        date_from=args.date_from,
        date_to=args.date_to,
        sources=[item.strip() for item in args.sources.split(",")] if args.sources else None,
        bikes=[item.strip() for item in args.bikes.split(",")] if args.bikes else None,
        step_m=args.step_m,
        base_url=args.valhalla_url,
        costing=args.costing,
        cache_dir=args.cache_dir,
        out_dir=args.out,
        refresh=args.refresh,
        timeout=args.timeout,
    )
    print(
        f"Activities analysed: {result['activities']}, edges: {result['edges']}, "
        f"named ways: {result['streets']} (cache hits: {result['cache_hits']})"
    )
    for key, group in result["summary"].items():
        print(
            f"  {key}: n={group['rides']}, median distance {group['median_distance_km']} km, "
            f"median speed {group['median_speed_kmh']} km/h, "
            f"median off-paved {group['median_off_paved_frac']:.3f}"
        )
    for warning in result["warnings"][:20]:
        print(f"  warning: {warning}")
    if len(result["warnings"]) > 20:
        print(f"  ... and {len(result['warnings']) - 20} more warnings")
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    return 0


def _cmd_commute(args: argparse.Namespace) -> int:
    result = generate_commute_report(
        _repo(args),
        out_dir=args.out,
        valhalla_url=args.valhalla_url,
        refresh_baseline=args.refresh_baseline,
        offline=args.offline,
        config_path=args.config,
    )
    summary = result["summary"]
    print(f"Early-morning commute chains: {summary['n']} (from {result['rides_loaded']} candidate rides)")
    for category in ("imise_direct", "imise_via_school", "school_loop"):
        count = summary["categories"].get(category, 0)
        print(f"  {category}: {count}")
    overall = summary["groups"].get("all")
    if overall:
        print(
            f"  median actual {overall['median_actual_km']:.2f} km, "
            f"median extra {overall['median_extra_km']:.2f} km"
        )
        actual = overall["actual_trend"]
        extra = overall["extra_trend"]
        if actual:
            print(
                f"  actual trend {actual['slope_per_180d']:+.2f} km/6 mo "
                f"(95% CI {actual['ci_low_per_180d']:+.2f} to {actual['ci_high_per_180d']:+.2f})"
            )
        if extra:
            print(
                f"  extra trend {extra['slope_per_180d']:+.2f} km/6 mo "
                f"(95% CI {extra['ci_low_per_180d']:+.2f} to {extra['ci_high_per_180d']:+.2f})"
            )
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    for warning in result.get("warnings", []):
        print(f"  warning: {warning}", file=sys.stderr)
    return 0


def _cmd_weather(args: argparse.Namespace) -> int:
    result = generate_weather_report(
        _repo(args),
        out_dir=args.out,
        start=args.start,
        end=args.end,
        cache_path=args.cache,
        refresh=args.refresh,
        offline=args.offline,
    )
    analysis = result["analysis"]
    meta = analysis["metadata"]
    print(
        f"Historical weather and rides: {analysis['start'].isoformat()}..{analysis['end'].isoformat()} "
        f"({analysis['days']} days, {analysis['active_days']} active, "
        f"{analysis['rides']} rides, {analysis['total_km']:.1f} km)"
    )
    print(
        f"  weather: {meta['source']} {meta['location']} "
        f"(grid {meta['grid_latitude']}, {meta['grid_longitude']}; "
        f"{meta['timezone']})"
    )
    for item in analysis["weather_classes"]:
        print(
            f"  {item['label']}: {item['n']} days, median "
            f"{item['median_daily_km']:.1f} km/day"
            if item["median_daily_km"] is not None
            else f"  {item['label']}: {item['n']} days"
        )
    print(f"Output: {result['out_dir']}")
    for path in result["generated"]:
        print(f"  {path}")
    for warning in result.get("warnings", []):
        print(f"  warning: {warning}", file=sys.stderr)
    return 0


def _cmd_plots(args: argparse.Namespace) -> int:
    result = generate_overview_plots(_repo(args), year=args.year, out_dir=args.out)
    print(f"Overview plots for {result['year']}:")
    for path in result["generated"]:
        print(f"  {path}")
    for warning in result.get("warnings", []):
        print(f"  warning: {warning}", file=sys.stderr)
    return 0


def _cmd_bike_model(args: argparse.Namespace) -> int:
    root = _repo(args)
    result = write_bike_model(
        root,
        year=args.year,
        out_dir=args.out,
        threshold=args.threshold,
    )
    config = load_bikes(root)
    print(f"Probabilistic bike attribution ({args.year}):")
    print(
        f"  trusted labels: {result['training_rides']} "
        f"(Rose {result['training_classes']['rose']}, "
        f"city {result['training_classes']['city']})"
    )
    loo = result["validation"]["leave_one_out"]
    grouped = result["validation"]["month_grouped"]
    print(
        f"  LOO validation: acc={loo['accuracy']:.3f}, AUC={loo['auc']}, "
        f"log loss={loo['log_loss']:.3f}, Brier={loo['brier']:.3f}"
    )
    print(
        f"  month-grouped validation: acc={grouped['accuracy']:.3f}, "
        f"AUC={grouped['auc']}, log loss={grouped['log_loss']:.3f}, "
        f"Brier={grouped['brier']:.3f}"
    )
    print("  soft expected totals:")
    for bike in config.bikes:
        bucket = result["soft_totals"].get(bike)
        if not bucket:
            continue
        print(
            f"    {bike}: {bucket['expected_rides']:.2f} rides, "
            f"{bucket['expected_km']:.1f} km"
        )
    print(f"  confidence threshold: {result['threshold']:g}")
    for key, label in (
        ("very_sure_rose", "very sure rose"),
        ("very_sure_city", "very sure city"),
        ("unknown", "unknown"),
    ):
        bucket = result["very_sure_totals"].get(key)
        if bucket:
            print(f"    {label}: {bucket['rides']} rides, {bucket['km']:.1f} km")
    print(f"  report: {result['report_path']}")
    print(f"  csv:    {result['csv_path']}")
    return 0


def _cmd_heart_rate(args: argparse.Namespace) -> int:
    result = generate_heart_rate_analysis(_repo(args), year=args.year, out_dir=args.out)
    print(f"Heart-rate analysis: {result['rides']} rides")
    print(f"  speed/HR correlation: {result['correlation']}")
    print(f"  silhouette: {result['silhouette']}")
    for path in result["generated"]:
        print(f"  {path}")
    return 0


def _cmd_video(args: argparse.Namespace) -> int:
    result = generate_heatmap_video(
        _repo(args),
        year=args.year,
        out_path=args.out,
        start_year=args.start_year,
        end_year=args.end_year,
        width=args.width,
        height=args.height,
        fps=args.fps,
        duration_s=args.duration,
        half_life_days=args.half_life_days,
        center_lat=args.center_lat,
        center_lon=args.center_lon,
        height_km=args.height_km,
        tile_zoom=args.tile_zoom,
        offline=args.offline,
        step_m=args.step_m,
        heat_scale=args.heat_scale,
        encoder=args.encoder,
        crf=args.crf,
        preset=args.preset,
        poster_path=args.poster,
        poster_width=args.poster_width,
        poster_height=args.poster_height,
        poster_orientation=args.poster_orientation,
        poster_only=args.poster_only,
        speed_poster_path=args.speed_poster,
        speed_poster_only=args.speed_poster_only,
        stop_label_min_s=args.stop_label_min_s,
        stop_min_crossings=args.stop_min_crossings,
        stop_label_limit=args.stop_label_limit,
        stop_max_wait_s=args.stop_max_wait_s,
        skip_road_filter=args.skip_road_filter,
        valhalla_url=args.valhalla_url,
        progress_callback=lambda message: print(message, file=sys.stderr),
    )
    if result.get("speed_poster_only"):
        print(
            f"Speed poster ({result['label']}, {result['start_date']} to {result['end_date']}):"
        )
    elif result.get("poster_only"):
        print(
            f"Heatmap posters ({result['label']}, {result['start_date']} to {result['end_date']}):"
        )
    else:
        print(
            f"Heatmap video ({result['label']}, {result['start_date']} to {result['end_date']}): "
            f"{result['width']}x{result['height']}, {result['fps']} fps, "
            f"{result['duration_s']:g} s ({result['frames']} frames), "
            f"{result['encoder']} preset {result['preset']}"
        )
    print(f"  rides: {result['rides']} ({result['distance_km']:.1f} km), samples: {result['samples']}")
    print(f"  half-life: {result['half_life_days']:g} days")
    if result.get("output"):
        print(f"  video:  {result['output']}")
    for poster in result["posters"]:
        print(
            f"  poster ({poster['orientation']}): {poster['path']} "
            f"({poster['width']}x{poster['height']}, zoom {poster['zoom']})"
        )
    for poster in result.get("speed_posters", []):
        print(
            f"  speed poster ({poster['orientation']}): {poster['path']} "
            f"({poster['width']}x{poster['height']}, zoom {poster['zoom']}, "
            f"{poster['stop_labels']}/{result['stop_clusters']} Stopp-Labels)"
        )
    if result.get("stop_report"):
        print(
            f"  traffic-stop report: {result['stop_report']} "
            f"({result['stop_clusters']} Stopp-Gruppen, {result['stop_episodes']} Wartezeiten)"
        )
    if result.get("stop_offroad_removed"):
        print(
            f"  off-road single stops removed: {result['stop_offroad_removed']} "
            f"({result['stop_offroad_removed_wait_s']:.0f} s Wartezeit)"
        )
    elif result.get("road_filter_unknown"):
        print(
            f"  warning: Valhalla road filter unavailable for "
            f"{result['road_filter_unknown']} single stops; kept conservatively"
        )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    issues = validate(_repo(args), args.year)
    if issues:
        print(f"{len(issues)} issue(s):")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    print(f"OK: {args.year} activities are consistent.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rad",
        description="Personal bicycle archive: imports, reconciliation, bikes and stats.",
    )
    parser.add_argument(
        "--repo",
        help="Repository root (default: checkout containing this tool, or $RAD_REPO).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("import-strava", help="Import cycling activities from a Strava export.")
    p.add_argument("path", help="Strava export directory, zip archive, or activities.csv")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--replace", action="store_true", help="Overwrite existing activity files.")
    p.set_defaults(func=_cmd_import_strava)

    p = sub.add_parser("import-timeline", help="Parse Google Timeline exports into staged candidates.")
    p.add_argument("paths", nargs="+", help="location-history.json / Timeline.json / Takeout files")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--max-stop-min", type=float, default=45.0,
                   help="Merge cycling segments across stops up to this long (default: 45).")
    p.add_argument("--max-stop-distance-m", type=float, default=150.0,
                   help="Maximum distance between merged segments' endpoints (default: 150).")
    p.add_argument("--out", help="Staged output JSON path (default: imports/processed/timeline_candidates.json)")
    p.set_defaults(func=_cmd_import_timeline)

    p = sub.add_parser(
        "sync-intervals",
        help="Fetch non-Strava intervals.icu activity metadata/gear and download FIT files (INTERVALS env key).",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--metadata-only", action="store_true", help="Do not download FIT files.")
    p.add_argument("--force", action="store_true", help="Re-download existing FIT files.")
    p.set_defaults(func=_cmd_sync_intervals)

    p = sub.add_parser(
        "import-intervals",
        help="Import downloaded intervals.icu FIT rides as recorded activities.",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--replace", action="store_true", help="Overwrite existing activity files.")
    p.add_argument(
        "--refresh-metrics", action="store_true",
        help="Refresh heart-rate metrics of existing intervals activities without overwriting bike/route edits.",
    )
    p.add_argument("--metadata", help="Path to intervals metadata JSON (default: imports/intervals/activities.json).")
    p.add_argument("--fit-dir", help="Directory containing FIT files (default: imports/intervals/fit).")
    p.set_defaults(func=_cmd_import_intervals)

    p = sub.add_parser("fill", help="Fill gaps with Timeline rides that Strava did not record.")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--candidates", help="Staged Timeline candidates JSON")
    p.add_argument("--min-overlap-s", type=int, default=60)
    p.add_argument("--partial-margin-min", type=float, default=10.0)
    p.add_argument("--report", help="Markdown report path")
    p.add_argument(
        "--prune-covered",
        action="store_true",
        help="Archive existing Timeline rides now covered by a recorded Strava/intervals ride (under work/superseded/).",
    )
    p.add_argument(
        "--no-extend",
        action="store_true",
        help="Do not extend partially overlapping recorded rides with Timeline prefixes/suffixes.",
    )
    p.set_defaults(func=_cmd_fill)

    p = sub.add_parser(
        "repair-gap",
        help="Splice a Timeline track into a long GPS gap (e.g. failed auto-resume) of a recorded ride.",
    )
    p.add_argument("ride_id", help="Recorded activity id (source YAML filename without .yaml)")
    p.add_argument("timeline_id", help="Timeline activity/candidate id covering the gap")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--candidates", help="Staged Timeline candidates JSON")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--min-gap-min", type=float, default=5.0,
                   help="Minimum GPX gap duration in minutes (default: 5).")
    p.add_argument("--min-gap-m", type=float, default=200.0,
                   help="Minimum straight-line gap distance in metres (default: 200).")
    p.add_argument("--max-boundary-m", type=float, default=250.0,
                   help="Maximum splice distance at either gap boundary (default: 250 m).")
    p.set_defaults(func=_cmd_repair_gap)

    p = sub.add_parser(
        "match-timeline",
        help="Map-match approximate Timeline routes against a local Valhalla server.",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--url", default="http://127.0.0.1:8002",
                   help="Valhalla HTTP endpoint (default: http://127.0.0.1:8002).")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--timeout", type=float, default=30.0, help="Per-request timeout in seconds.")
    p.add_argument("--search-radius-m", type=int, default=100,
                   help="How far anchors may snap to find a road (default: 100 m).")
    p.add_argument("--force", action="store_true",
                   help="Re-match Timeline rides that are already map-matched.")
    p.add_argument("--dry-run", action="store_true",
                   help="Match and report without changing tracks or activity files.")
    p.set_defaults(func=_cmd_match_timeline)

    p = sub.add_parser(
        "enrich-timeline",
        help="Improve map-matched Timeline routes with raw GPS points from Takeout Timeline Edits.json.",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument(
        "--edits", required=True,
        help="Path to Google Takeout Timeline Edits.json.",
    )
    p.add_argument(
        "--dry-run", action="store_true",
        help="Match and report proposals without changing tracks or activity files.",
    )
    p.add_argument("--url", default="http://127.0.0.1:8002",
                   help="Valhalla HTTP endpoint (default: http://127.0.0.1:8002).")
    p.add_argument("--timeout", type=float, default=60.0, help="Per-request timeout in seconds.")
    p.add_argument("--search-radius-m", type=int, default=100,
                   help="How far anchors may snap to find a road (default: 100 m).")
    p.add_argument("--min-raw-points", type=int, default=10,
                   help="Minimum accurate GPS points inside a ride to consider enrichment (default: 10).")
    p.add_argument("--max-accuracy-m", type=float, default=25.0,
                   help="Maximum raw GPS accuracy in metres (default: 25).")
    p.add_argument("--min-p90-reduction-m", type=float, default=3.0,
                   help="Minimum absolute p90 fit reduction in metres (default: 3).")
    p.set_defaults(func=_cmd_enrich_timeline)

    p = sub.add_parser("bikes", help="Show bike config and apply assignment rules.")
    p.add_argument("--apply", action="store_true", help="Apply rules and Strava gear labels.")
    p.add_argument("--year", type=int, default=2026)
    p.set_defaults(func=_cmd_bikes)

    p = sub.add_parser("bike", help="Manually assign a bike to one activity.")
    p.add_argument("activity", help="Activity ID (YAML filename without .yaml)")
    p.add_argument("bike", help="Registered bike key from bikes.yaml")
    p.set_defaults(func=_cmd_bike)

    p = sub.add_parser("stats", help="Generate Markdown and CSV statistics.")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--no-write", action="store_true", help="Print summary without writing files.")
    p.set_defaults(func=_cmd_stats)

    p = sub.add_parser(
        "bike-model",
        help="Estimate fractional Rose/city bike probabilities, soft totals and very-sure categories (optional analysis extras).",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_CONFIDENCE_THRESHOLD,
        help="Model-probability threshold for very-sure categories (default: 0.9).",
    )
    p.add_argument("--out", help="Output directory (default: reports/bike-model).")
    p.set_defaults(func=_cmd_bike_model)

    p = sub.add_parser("map", help="Serve a local interactive heatmap of recorded rides.")
    p.add_argument("--year", type=int, default=None,
                   help="Limit to one year (default: all years in the archive).")
    p.add_argument("--host", default="127.0.0.1",
                   help="Bind address (default: loopback only).")
    p.add_argument("--port", type=int, default=8765, help="Local HTTP port (default: 8765).")
    p.add_argument("--no-open", action="store_true", help="Do not open a browser automatically.")
    p.add_argument("--heat-spacing-m", type=float, default=35.0,
                   help="Distance between heat sample points (default: 35 m).")
    p.set_defaults(func=_cmd_map)

    p = sub.add_parser(
        "fetch-osm",
        help="Fetch real OpenStreetMap buildings, roads, rails, water and trees around the game routes.",
    )
    p.add_argument("--refresh", action="store_true", help="Re-download cached OSM data.")
    p.set_defaults(func=_cmd_fetch_osm)

    p = sub.add_parser(
        "site",
        help="Build a static GitHub Pages site with interactive map and rendered reports.",
    )
    p.add_argument(
        "--out",
        help="Output directory (default: site/ inside the repository; gitignored).",
    )
    p.set_defaults(func=_cmd_site)

    p = sub.add_parser(
        "clusters",
        help="Cluster rides and generate feature CSV, summary and PCA/t-SNE graphics (optional analysis extras).",
    )
    p.add_argument("--year", type=int, default=None, help="Limit to one year (default: all).")
    p.add_argument("--from", dest="date_from", help="First local start date (YYYY-MM-DD).")
    p.add_argument("--to", dest="date_to", help="Last local start date (YYYY-MM-DD).")
    p.add_argument("--bike", dest="bikes", help="Comma-separated bike keys to include (default: all).")
    p.add_argument(
        "--near", metavar="LAT,LON,RADIUS_M",
        help="Only include rides travelling inside a circle around this point.",
    )
    p.add_argument(
        "--min-near-km", type=float, default=0.0,
        help="Minimum distance (km) travelled inside the --near circle (default: 0).",
    )
    p.add_argument(
        "--features", default=None,
        help=(
            "Comma-separated feature columns, or a preset: "
            f"bike (default) / purpose. Default columns: {','.join(DEFAULT_FEATURES)}."
        ),
    )
    p.add_argument("--k", type=int, default=None, help="Number of clusters (default: pick best silhouette, 2..k-max).")
    p.add_argument("--k-min", type=int, default=2)
    p.add_argument("--k-max", type=int, default=6)
    p.add_argument("--reduction", choices=["pca", "tsne"], default="pca")
    p.add_argument("--out", help="Output directory (default: reports/clusters/<range>-k<k>).")
    p.set_defaults(func=_cmd_clusters)

    p = sub.add_parser(
        "variability",
        help="Compare between-ride and within-ride speed variability by bike or month.",
    )
    p.add_argument("--year", type=int, default=None)
    p.add_argument("--from", dest="date_from", help="First local start date (YYYY-MM-DD).")
    p.add_argument("--to", dest="date_to", help="Last local start date (YYYY-MM-DD).")
    p.add_argument("--bike", dest="bikes", help="Comma-separated bike keys to include (default: all).")
    p.add_argument("--group-by", choices=["bike", "month"], default="bike")
    p.add_argument("--out", help="Output directory (default: reports/clusters/<year>-<group>-variability).")
    p.set_defaults(func=_cmd_variability)

    p = sub.add_parser(
        "corners",
        help="Detect route corners and summarise cornering speed relative to ride average/approach speed.",
    )
    p.add_argument("--year", type=int, default=None)
    p.add_argument("--from", dest="date_from", help="First local start date (YYYY-MM-DD).")
    p.add_argument("--to", dest="date_to", help="Last local start date (YYYY-MM-DD).")
    p.add_argument("--bike", dest="bikes", help="Comma-separated bike keys to include (default: all).")
    p.add_argument("--source", dest="sources", help="Comma-separated sources to include, e.g. intervals,strava (default: all).")
    p.add_argument("--step-m", type=float, default=5.0)
    p.add_argument("--window-m", type=float, default=15.0)
    p.add_argument("--angle-deg", type=float, default=25.0)
    p.add_argument("--out", help="Output directory (default: reports/corners/<year>).")
    p.set_defaults(func=_cmd_corners)

    p = sub.add_parser(
        "surfaces",
        help="Map-match recorded rides to Valhalla edges and summarise OSM surface exposure.",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--from", dest="date_from", help="First local start date (YYYY-MM-DD).")
    p.add_argument("--to", dest="date_to", help="Last local start date (YYYY-MM-DD).")
    p.add_argument("--bike", dest="bikes", help="Comma-separated bike keys to include (default: all).")
    p.add_argument("--source", dest="sources", help="Comma-separated sources to include (default: all).")
    p.add_argument("--step-m", type=float, default=20.0,
                   help="Spatial downsample step for Valhalla shape matching (default: 20 m).")
    p.add_argument("--valhalla-url", default="http://127.0.0.1:8002",
                   help="Valhalla base URL (default: http://127.0.0.1:8002).")
    p.add_argument("--costing", default="bicycle", help="Valhalla costing mode (default: bicycle).")
    p.add_argument("--cache-dir", help="Cached Valhalla responses (default: work/surfaces).")
    p.add_argument("--refresh", action="store_true",
                   help="Ignore matching cache entries and query Valhalla again.")
    p.add_argument("--timeout", type=float, default=90.0,
                   help="Valhalla request timeout in seconds (default: 90).")
    p.add_argument("--out", help="Output directory (default: reports/surfaces/<year>-recorded).")
    p.set_defaults(func=_cmd_surfaces)

    p = sub.add_parser(
        "commute",
        help="Analyse early-morning home→IMISE and home→school→home commute length and nature detours.",
    )
    p.add_argument("--out", help="Output directory (default: reports/commute).")
    p.add_argument("--valhalla-url", default="http://127.0.0.1:8002",
                   help="Valhalla base URL for shortest bicycle baselines (default: http://127.0.0.1:8002).")
    p.add_argument("--refresh-baseline", action="store_true",
                   help="Ignore cached Valhalla baselines and query them again.")
    p.add_argument("--offline", action="store_true",
                   help="Use cached Esri map tiles only; do not download missing tiles.")
    p.add_argument("--config", help="Path to commute YAML config (default: commute.yaml).")
    p.set_defaults(func=_cmd_commute)

    p = sub.add_parser(
        "weather",
        help="Analyse daily ride distance and speed against historical Leipzig weather (Open-Meteo ERA5).",
    )
    p.add_argument("--out", help="Output directory (default: reports/weather).")
    p.add_argument("--start", help="First local date YYYY-MM-DD (default: first archived ride date).")
    p.add_argument("--end", help="Last local date YYYY-MM-DD (default: last archived ride end date).")
    p.add_argument(
        "--cache",
        help="Cached Open-Meteo JSON (default: work/weather/leipzig-open-meteo.json).",
    )
    p.add_argument("--refresh", action="store_true", help="Download fresh weather data from Open-Meteo.")
    p.add_argument("--offline", action="store_true", help="Use cached weather JSON only; do not use the network.")
    p.set_defaults(func=_cmd_weather)

    p = sub.add_parser(
        "plots",
        help="Generate monthly distance + climate and weekday-by-bike charts (optional analysis extras).",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--out", help="Output directory (default: reports/plots/<year>).")
    p.set_defaults(func=_cmd_plots)

    p = sub.add_parser(
        "heart-rate",
        help="Analyse archived heart-rate metrics against speed and bike-availability periods (optional analysis extras).",
    )
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--out", help="Output directory (default: reports/clusters/<year>-heart-rate).")
    p.set_defaults(func=_cmd_heart_rate)

    p = sub.add_parser(
        "video",
        help="Render an animated Leipzig ride heatmap video + high-res poster (numpy, Pillow, ffmpeg, map tiles).",
    )
    p.add_argument(
        "--year", type=int, default=None,
        help="Render a single year (default: all activity years in the archive).",
    )
    p.add_argument("--start-year", type=int, help="First activity year to include.")
    p.add_argument("--end-year", type=int, help="Last activity year to include.")
    p.add_argument(
        "--out",
        help="Output MP4 path (default: reports/video/<year-or-range>-leipzig-heatmap-<resolution>.mp4).",
    )
    p.add_argument("--width", type=int, default=3840,
                   help="Video width in pixels (default: 3840; use 1920 for a 1080p draft).")
    p.add_argument("--height", type=int, default=2160,
                   help="Video height in pixels (default: 2160; use 1080 for a 1080p draft).")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--duration", type=float, default=60.0, help="Video duration in seconds (default: 60).")
    p.add_argument("--half-life-days", type=float, default=45.0,
                   help="Heat half-life for fading older rides (default: 45 days).")
    p.add_argument("--center-lat", type=float, default=DEFAULT_CENTER_LAT)
    p.add_argument("--center-lon", type=float, default=DEFAULT_CENTER_LON)
    p.add_argument("--height-km", type=float, default=DEFAULT_HEIGHT_KM,
                   help="Map height in kilometres; width follows the video aspect ratio.")
    p.add_argument("--tile-zoom", type=int, default=14)
    p.add_argument("--offline", action="store_true",
                   help="Use cached map tiles only; do not download missing tiles.")
    p.add_argument("--step-m", type=float, default=10.0,
                   help="Route resampling spacing in metres (default: 10).")
    p.add_argument("--heat-scale", type=float, default=DEFAULT_HEAT_SCALE,
                   help="Heat intensity that maps to roughly 63%% of the colour scale.")
    p.add_argument("--encoder", choices=ENCODER_CHOICES, default=DEFAULT_ENCODER,
                   help="Video encoder (default: hevc_nvenc for fast NVIDIA HEVC drafts).")
    p.add_argument("--crf", type=int, default=DEFAULT_CRF,
                   help="Quality value: x264/x265 CRF or NVENC CQ (default: 23).")
    p.add_argument(
        "--preset", default=None,
        help="Encoder preset (default: p1 for NVENC, fast for libx265, medium for libx264).",
    )
    p.add_argument(
        "--poster",
        help="Poster path (default: reports/video/<year-or-range>-leipzig-heatmap-poster[-portrait].jpg; .jpg/.png/.webp supported).",
    )
    p.add_argument(
        "--poster-orientation", choices=POSTER_ORIENTATIONS, default="both",
        help="Poster orientation: landscape, portrait, or both (default: both).",
    )
    p.add_argument(
        "--poster-width", type=int, default=None,
        help="Poster width in pixels for one orientation (default: 30720 landscape / 21722 portrait).",
    )
    p.add_argument(
        "--poster-height", type=int, default=None,
        help="Poster height in pixels for one orientation (default: 21722 landscape / 30720 portrait).",
    )
    p.add_argument(
        "--poster-only", action="store_true",
        help="Render only the high-resolution posters; skip video frames and ffmpeg.",
    )
    p.add_argument(
        "--speed-poster",
        help="Speed poster path (default: reports/video/<year-or-range>-leipzig-speed-poster[-portrait].jpg).",
    )
    p.add_argument(
        "--speed-poster-only", action="store_true",
        help="Render only the average-speed poster and traffic-stop report; skip video and heat posters.",
    )
    p.add_argument(
        "--stop-label-min-s", type=float, default=20.0,
        help="Average wait threshold in seconds for labelled stops (default: 20).",
    )
    p.add_argument(
        "--stop-min-crossings", type=int, default=3,
        help="Minimum stop crossings for labelled stops (default: 3).",
    )
    p.add_argument(
        "--stop-label-limit", type=int, default=35,
        help="Maximum number of wait-time labels per speed poster (default: 35).",
    )
    p.add_argument(
        "--skip-road-filter", action="store_true",
        help="Keep single off-road stops instead of removing them via local Valhalla locate.",
    )
    p.add_argument(
        "--valhalla-url", default="http://127.0.0.1:8002",
        help="Local Valhalla URL for road-crossing check (default: http://127.0.0.1:8002).",
    )
    p.add_argument(
        "--stop-max-wait-s", type=float, default=180.0,
        help="Maximum single waiting episode in seconds counted as a traffic stop (default: 180).",
    )
    p.set_defaults(func=_cmd_video)

    p = sub.add_parser("validate", help="Validate activities, tracks and bike assignments.")
    p.add_argument("--year", type=int, default=2026)
    p.set_defaults(func=_cmd_validate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
