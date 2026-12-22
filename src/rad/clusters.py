from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path

from .geo import haversine_m, read_gpx
from .model import iter_activity_paths, load_activity
from .util import parse_dt, parse_date, to_local

DEFAULT_FEATURES = [
    "log_distance",
    "log_duration",
    "avg_speed_kmh",
    "max_speed_kmh",
    "median_speed_kmh",
    "moving_fraction",
    "hour_sin",
    "hour_cos",
]

# Aimed at ride purpose (commute vs. tour vs. training) rather than bike identity:
# shape of the outing, route loopiness, stop time, weekday/weekend and time of day.
PURPOSE_FEATURES = [
    "log_distance",
    "log_duration",
    "avg_speed_kmh",
    "speed_cv",
    "slow_time_fraction",
    "moving_fraction",
    "weekend",
    "hour_sin",
    "hour_cos",
    "log_straightness",
]

FEATURE_PRESETS = {"bike": DEFAULT_FEATURES, "purpose": PURPOSE_FEATURES}

FEATURE_COLUMNS = [
    "distance_km",
    "near_km",
    "near_speed_kmh",
    "moving_min",
    "elapsed_min",
    "avg_speed_kmh",
    "max_speed_kmh",
    "p95_speed_kmh",
    "median_speed_kmh",
    "speed_mean_kmh",
    "speed_std_kmh",
    "speed_cv",
    "speed_std_moving_kmh",
    "speed_cv_moving",
    "slow_time_fraction",
    "moving_fraction",
    "start_hour",
    "weekday",
    "weekend",
    "straightness",
    "log_distance",
    "log_duration",
    "log_straightness",
    "hour_sin",
    "hour_cos",
]


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return float(ordered[lower])
    weight = index - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def _segment_speeds(points, max_valid_kmh: float = 80.0) -> list[float]:
    speeds: list[float] = []
    for a, b in zip(points, points[1:]):
        if a.time is None or b.time is None:
            continue
        dt = (b.time - a.time).total_seconds()
        if dt < 1:
            continue
        distance = haversine_m(a.lat, a.lon, b.lat, b.lon)
        if distance <= 0:
            continue
        speed = distance / dt * 3.6
        if speed <= max_valid_kmh:
            speeds.append(speed)
    return speeds


def _time_weighted_speed_stats(points, max_valid_kmh: float = 80.0) -> dict:
    """Time-weighted speed mean/std/variation from timestamped track segments.

    Segments are weighted by their duration so linearly interpolated map-matched
    tracks (many short points) produce the same statistics as sparse anchors.
    """
    segments: list[tuple[float, float]] = []
    for a, b in zip(points, points[1:]):
        if a.time is None or b.time is None:
            continue
        dt = (b.time - a.time).total_seconds()
        if dt < 1:
            continue
        distance = haversine_m(a.lat, a.lon, b.lat, b.lon)
        if distance <= 0:
            continue
        speed = distance / dt * 3.6
        if speed <= max_valid_kmh:
            segments.append((speed, dt))

    def stats(items: list[tuple[float, float]]) -> tuple[float, float, float]:
        if not items:
            return 0.0, 0.0, 0.0
        total = sum(dt for _, dt in items)
        mean = sum(speed * dt for speed, dt in items) / total
        variance = sum(dt * (speed - mean) ** 2 for speed, dt in items) / total
        std = math.sqrt(max(variance, 0.0))
        return mean, std, (std / mean if mean > 0 else 0.0)

    mean, std, cv = stats(segments)
    moving = [(speed, dt) for speed, dt in segments if speed >= 3.0]
    _, std_moving, cv_moving = stats(moving)
    total_time = sum(dt for _, dt in segments)
    slow_time = sum(dt for speed, dt in segments if mean > 0 and speed < 0.7 * mean)
    return {
        "speed_mean_kmh": mean,
        "speed_std_kmh": std,
        "speed_cv": cv,
        "speed_std_moving_kmh": std_moving,
        "speed_cv_moving": cv_moving,
        "slow_time_fraction": slow_time / total_time if total_time else 0.0,
    }


def extract_ride_features(
    root: str | Path,
    year: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    bikes: list[str] | None = None,
    near: tuple[float, float, float] | None = None,
    min_near_km: float = 0.0,
) -> list[dict]:
    """Extract numeric and descriptive ride features from activity YAML/GPX.

    ``near`` is an optional ``(lat, lon, radius_m)`` filter: only rides whose
    track travels at least ``min_near_km`` within that circle are returned.
    """
    root = Path(root)
    if near is not None:
        near = (float(near[0]), float(near[1]), float(near[2]))
    rows: list[dict] = []
    bike_filter = set(bikes) if bikes else None
    if date_from is not None and not isinstance(date_from, date):
        date_from = parse_date(date_from)
    if date_to is not None and not isinstance(date_to, date):
        date_to = parse_date(date_to)
    for path in iter_activity_paths(root, year):
        activity = load_activity(path)
        local_start = to_local(parse_dt(activity["start"]))
        day = local_start.date()
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        bike = activity.get("bike") or "unknown"
        if bike_filter and bike not in bike_filter:
            continue
        route = activity.get("route") or {}
        route_file = route.get("file")
        gpx_path = path.parent / str(route_file or "")
        if not route_file or not gpx_path.exists():
            continue
        points = read_gpx(gpx_path)
        if len(points) < 2:
            continue
        metrics = activity.get("metrics") or {}
        distance_km = float(metrics.get("distance_km") or 0.0)
        moving_s = float(metrics.get("moving_time_s") or 0.0)
        elapsed_s = float(metrics.get("elapsed_time_s") or 0.0)
        avg_speed = float(metrics.get("avg_speed_kmh") or 0.0)
        speeds = _segment_speeds(points)
        max_speed = max(speeds) if speeds else 0.0
        p95_speed = _percentile(speeds, 0.95)
        median_speed = _percentile(speeds, 0.5)
        variability = _time_weighted_speed_stats(points)
        direct_km = haversine_m(
            points[0].lat, points[0].lon, points[-1].lat, points[-1].lon
        ) / 1000.0
        straightness = distance_km / direct_km if direct_km > 0.05 else 6.0
        straightness = min(max(straightness, 1.0), 6.0)
        near_m = 0.0
        near_s = 0.0
        if near is not None:
            near_lat, near_lon, radius_m = near
            for a, b in zip(points, points[1:]):
                mid_lat = (a.lat + b.lat) / 2
                mid_lon = (a.lon + b.lon) / 2
                if haversine_m(mid_lat, mid_lon, near_lat, near_lon) <= radius_m:
                    step = haversine_m(a.lat, a.lon, b.lat, b.lon)
                    near_m += step
                    if a.time is not None and b.time is not None:
                        dt = (b.time - a.time).total_seconds()
                        if 0 < dt <= 3600:
                            near_s += dt
            if near_m / 1000.0 < min_near_km:
                continue
        near_km = near_m / 1000.0
        near_speed = (near_m / near_s * 3.6) if near_s > 0 else avg_speed
        hour = local_start.hour + local_start.minute / 60.0
        rows.append(
            {
                "id": activity.get("id"),
                "start": local_start.isoformat(),
                "date": day.isoformat(),
                "time": local_start.strftime("%H:%M"),
                "bike": bike,
                "bike_source": activity.get("bike_source") or "unknown",
                "source": activity.get("source") or "",
                "route_quality": route.get("quality") or "",
                "distance_km": round(distance_km, 3),
                "near_km": round(near_km, 3),
                "near_speed_kmh": round(near_speed, 3),
                "moving_min": round(moving_s / 60.0, 2),
                "elapsed_min": round(elapsed_s / 60.0, 2),
                "avg_speed_kmh": round(avg_speed, 3),
                "max_speed_kmh": round(max_speed, 3),
                "p95_speed_kmh": round(p95_speed, 3),
                "median_speed_kmh": round(median_speed, 3),
                "speed_mean_kmh": round(variability["speed_mean_kmh"], 3),
                "speed_std_kmh": round(variability["speed_std_kmh"], 3),
                "speed_cv": round(variability["speed_cv"], 4),
                "speed_std_moving_kmh": round(variability["speed_std_moving_kmh"], 3),
                "speed_cv_moving": round(variability["speed_cv_moving"], 4),
                "slow_time_fraction": round(variability["slow_time_fraction"], 4),
                "moving_fraction": round(moving_s / elapsed_s, 4) if elapsed_s else 0.0,
                "start_hour": round(hour, 3),
                "weekday": local_start.weekday(),
                "weekend": 1.0 if local_start.weekday() >= 5 else 0.0,
                "straightness": round(straightness, 3),
            }
        )
    for row in rows:
        row["log_distance"] = round(math.log(max(row["distance_km"], 0.05)), 6)
        row["log_duration"] = round(math.log(max(row["moving_min"], 1.0)), 6)
        row["log_straightness"] = round(math.log(max(row["straightness"], 1.0)), 6)
        angle = 2 * math.pi * row["start_hour"] / 24.0
        row["hour_sin"] = round(math.sin(angle), 6)
        row["hour_cos"] = round(math.cos(angle), 6)
    return rows


def _require_analysis_dependencies():
    try:
        import matplotlib
        import numpy as np
        from sklearn.cluster import KMeans
        from sklearn.decomposition import PCA
        from sklearn.manifold import TSNE
        from sklearn.metrics import silhouette_score
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError(
            "cluster analysis needs numpy, scikit-learn and matplotlib. "
            "Install them in the repo virtualenv: python3 -m venv .venv && "
            ".venv/bin/pip install pyyaml numpy scikit-learn matplotlib"
        ) from exc
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return {
        "np": np,
        "KMeans": KMeans,
        "PCA": PCA,
        "TSNE": TSNE,
        "silhouette_score": silhouette_score,
        "StandardScaler": StandardScaler,
        "plt": plt,
    }


def _cluster_summary(rows: list[dict], labels, features: list[str]) -> list[dict]:
    groups: dict[int, list[dict]] = {}
    for row, label in zip(rows, labels):
        groups.setdefault(int(label), []).append(row)
    result = []
    for cluster_id in sorted(groups):
        group = groups[cluster_id]
        bikes: dict[str, int] = {}
        for row in group:
            bikes[row["bike"]] = bikes.get(row["bike"], 0) + 1
        result.append(
            {
                "cluster": cluster_id,
                "rides": len(group),
                "distance_km_median": round(_percentile([r["distance_km"] for r in group], 0.5), 2),
                "duration_min_median": round(_percentile([r["moving_min"] for r in group], 0.5), 1),
                "avg_speed_median": round(_percentile([r["avg_speed_kmh"] for r in group], 0.5), 2),
                "max_speed_median": round(_percentile([r["max_speed_kmh"] for r in group], 0.5), 2),
                "p95_speed_median": round(_percentile([r["p95_speed_kmh"] for r in group], 0.5), 2),
                "start_hour_median": round(_percentile([r["start_hour"] for r in group], 0.5), 1),
                "speed_cv_median": round(_percentile([r["speed_cv"] for r in group], 0.5), 2),
                "straightness_median": round(_percentile([r["straightness"] for r in group], 0.5), 2),
                "weekend_share": round(len([r for r in group if r["weekend"]]) / len(group), 2),
                "moving_fraction_median": round(_percentile([r["moving_fraction"] for r in group], 0.5), 2),
                "bikes": dict(sorted(bikes.items())),
            }
        )
    return result


def _cluster_colors(count: int):
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f"]
    return [palette[i % len(palette)] for i in range(count)]


def run_cluster_analysis(
    root: str | Path,
    year: int | None = None,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    bikes: list[str] | None = None,
    near: tuple[float, float, float] | None = None,
    min_near_km: float = 0.0,
    features: list[str] | None = None,
    k: int | None = None,
    k_min: int = 2,
    k_max: int = 6,
    reduction: str = "pca",
    out_dir: str | Path | None = None,
    random_state: int = 42,
) -> dict:
    """Cluster rides, write a feature CSV, summary Markdown and PNG graphics."""
    deps = _require_analysis_dependencies()
    np = deps["np"]
    features = features or list(DEFAULT_FEATURES)
    unknown = [name for name in features if name not in FEATURE_COLUMNS]
    if unknown:
        raise ValueError(f"unknown feature(s): {', '.join(unknown)}")
    if reduction not in {"pca", "tsne"}:
        raise ValueError("reduction must be 'pca' or 'tsne'")
    if date_from is not None and not isinstance(date_from, date):
        date_from = parse_date(date_from)
    if date_to is not None and not isinstance(date_to, date):
        date_to = parse_date(date_to)

    rows = extract_ride_features(
        root, year=year, date_from=date_from, date_to=date_to, bikes=bikes,
        near=near, min_near_km=min_near_km,
    )
    if len(rows) < 3:
        raise ValueError("not enough rides match the filters for cluster analysis")
    matrix = np.array([[float(row[name]) for name in features] for row in rows], dtype=float)
    scaled = deps["StandardScaler"]().fit_transform(matrix)

    silhouette = None
    chosen_k = k
    if chosen_k is None:
        best = None
        for candidate in range(max(2, k_min), min(k_max, len(rows) - 1) + 1):
            model = deps["KMeans"](n_clusters=candidate, random_state=random_state, n_init=20)
            labels = model.fit_predict(scaled)
            score = float(deps["silhouette_score"](scaled, labels))
            if best is None or score > best[0]:
                best = (score, candidate)
        if best is None:
            raise ValueError("need at least three rides to choose a cluster count")
        chosen_k = best[1]
    chosen_k = int(chosen_k)
    if chosen_k < 2 or chosen_k >= len(rows):
        raise ValueError(f"k must be between 2 and {len(rows) - 1}")
    model = deps["KMeans"](n_clusters=chosen_k, random_state=random_state, n_init=20)
    labels = model.fit_predict(scaled)
    if chosen_k < len(rows):
        silhouette = round(float(deps["silhouette_score"](scaled, labels)), 4)

    pca = deps["PCA"](n_components=2, random_state=random_state)
    if reduction == "tsne":
        from sklearn.decomposition import PCA as _PCA

        pre = _PCA(n_components=min(10, scaled.shape[1]), random_state=random_state)
        reduced_input = pre.fit_transform(scaled)
        perplexity = min(30.0, max(2.0, (len(rows) - 1) / 3.0))
        coords = deps["TSNE"](
            n_components=2, perplexity=perplexity, init="pca", learning_rate="auto",
            random_state=random_state,
        ).fit_transform(reduced_input)
        variance = None
        coords_for_plot = coords
        pca = pre
    else:
        coords = pca.fit_transform(scaled)
        variance = [round(float(value), 4) for value in pca.explained_variance_ratio_]
        coords_for_plot = coords

    clusters = _cluster_summary(rows, labels, features)
    generated = []

    if out_dir is None:
        out_dir = Path(root) / "reports" / "clusters" / f"{year or 'all'}-{date_from or 'start'}-{date_to or 'end'}-k{chosen_k}"
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for row, cluster_id, x, y in zip(rows, labels, coords[:, 0], coords[:, 1]):
        row["cluster"] = int(cluster_id)
        row["pc1"] = round(float(x), 6)
        row["pc2"] = round(float(y), 6)

    csv_path = out_dir / "clusters.csv"
    fieldnames = [
        "id", "start", "date", "time", "bike", "bike_source", "source", "route_quality",
        "cluster", *FEATURE_COLUMNS, "pc1", "pc2",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})
    generated.append(str(csv_path))

    plt = deps["plt"]
    colors = _cluster_colors(chosen_k)
    cluster_color_map = {i: colors[i] for i in range(chosen_k)}

    # 1. PCA / t-SNE projection colored by cluster.
    fig, ax = plt.subplots(figsize=(9, 6.5))
    for cluster_id in range(chosen_k):
        idx = [i for i, label in enumerate(labels) if int(label) == cluster_id]
        if not idx:
            continue
        ax.scatter(coords_for_plot[idx, 0], coords_for_plot[idx, 1], s=26, alpha=0.72,
                   color=cluster_color_map[cluster_id], label=f"cluster {cluster_id} (n={len(idx)})")
        cx = float(np.mean(coords_for_plot[idx, 0]))
        cy = float(np.mean(coords_for_plot[idx, 1]))
        ax.scatter([cx], [cy], marker="X", s=130, edgecolor="black", color=cluster_color_map[cluster_id])
    if reduction == "pca":
        ax.set_xlabel(f"PC1 ({variance[0] * 100:.1f}% variance)")
        ax.set_ylabel(f"PC2 ({variance[1] * 100:.1f}% variance)")
        title = f"Ride clusters — PCA (k={chosen_k}, silhouette={silhouette})"
    else:
        ax.set_xlabel("t-SNE 1")
        ax.set_ylabel("t-SNE 2")
        title = f"Ride clusters — t-SNE (k={chosen_k}, silhouette={silhouette})"
    ax.set_title(title)
    ax.legend(loc="best", fontsize=8)
    ax.grid(alpha=0.2)
    fig.tight_layout()
    path = out_dir / f"{reduction}_clusters.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    # 2. Same 2D projection colored by current bike.
    bike_names = sorted({row["bike"] for row in rows})
    bike_palette = {
        "rabeneick": "#2e86ab", "bbf": "#6a994e", "rose": "#e4572e", "unknown": "#777777"
    }
    fallback_colors = _cluster_colors(len(bike_names))
    bike_colors = {
        name: bike_palette.get(name, fallback_colors[index % len(fallback_colors)])
        for index, name in enumerate(bike_names)
    }
    fig, ax = plt.subplots(figsize=(9, 6.5))
    for name in bike_names:
        idx = [i for i, row in enumerate(rows) if row["bike"] == name]
        ax.scatter(coords_for_plot[idx, 0], coords_for_plot[idx, 1], s=26, alpha=0.72,
                   color=bike_colors[name], label=f"{name} (n={len(idx)})")
    ax.set_xlabel("PC1" if reduction == "pca" else "t-SNE 1")
    ax.set_ylabel("PC2" if reduction == "pca" else "t-SNE 2")
    ax.set_title("Same rides colored by assigned bike")
    ax.legend(loc="best", fontsize=8)
    ax.grid(alpha=0.2)
    fig.tight_layout()
    path = out_dir / f"{reduction}_bikes.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    # 3. Interpretable distance vs average speed, with cluster color and max-speed size.
    fig, ax = plt.subplots(figsize=(9, 6.5))
    sizes = [max(12.0, min(120.0, row["max_speed_kmh"] * 2.0)) for row in rows]
    ax.scatter([r["distance_km"] for r in rows], [r["avg_speed_kmh"] for r in rows],
               c=[cluster_color_map[int(label)] for label in labels], s=sizes, alpha=0.65)
    for cluster in clusters:
        group = [r for r, label in zip(rows, labels) if int(label) == cluster["cluster"]]
        ax.scatter([_percentile([r["distance_km"] for r in group], 0.5)],
                   [_percentile([r["avg_speed_kmh"] for r in group], 0.5)],
                   marker="X", s=130, edgecolor="black",
                   color=cluster_color_map[cluster["cluster"]])
    ax.set_xlabel("Ride distance (km)")
    ax.set_ylabel("Average speed (km/h)")
    ax.set_title("Distance vs average speed (size = max speed, X = cluster median)")
    ax.grid(alpha=0.2)
    fig.tight_layout()
    path = out_dir / "distance_speed_clusters.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    # 4. Monthly speed profile with IQR, useful for seasonal / school-run effects.
    fig, ax = plt.subplots(figsize=(9, 5))
    months = sorted({row["date"][:7] for row in rows})
    medians, lows, highs = [], [], []
    for month in months:
        values = [r["avg_speed_kmh"] for r in rows if r["date"].startswith(month)]
        medians.append(_percentile(values, 0.5))
        lows.append(_percentile(values, 0.25))
        highs.append(_percentile(values, 0.75))
    ax.plot(range(len(months)), medians, marker="o", label="median avg speed")
    ax.fill_between(range(len(months)), lows, highs, alpha=0.2, label="25–75%")
    ax.set_xticks(range(len(months)))
    ax.set_xticklabels(months, rotation=45, ha="right", fontsize=8)
    ax.set_ylabel("Average speed (km/h)")
    ax.set_title("Monthly average-speed profile (all filtered rides)")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.2)
    fig.tight_layout()
    path = out_dir / "monthly_speed.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    summary_lines = [
        "# Ride cluster analysis",
        "",
        f"- Rides analysed: **{len(rows)}**",
        f"- Date range: {min(r['date'] for r in rows)} to {max(r['date'] for r in rows)}",
        f"- Features: {', '.join(features)}",
        *(
            [f"- Region filter: within {near[2]:.0f} m of ({near[0]:.5f}, {near[1]:.5f}), "
             f"at least {min_near_km} km inside"]
            if near is not None else []
        ),
        f"- Clustering: k-means, k={chosen_k}, silhouette={silhouette}",
        f"- Projection: {reduction}",
        "",
        "## Clusters",
        "",
        "| cluster | rides | median km | median min | median avg km/h | median max km/h | median p95 km/h | median start hour | speed CV | loopiness | weekend % | moving fraction | bikes |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for cluster in clusters:
        bikes_text = ", ".join(f"{name}: {count}" for name, count in cluster["bikes"].items())
        summary_lines.append(
            f"| {cluster['cluster']} | {cluster['rides']} | {cluster['distance_km_median']} | "
            f"{cluster['duration_min_median']} | {cluster['avg_speed_median']} | "
            f"{cluster['max_speed_median']} | {cluster['p95_speed_median']} | "
            f"{cluster['start_hour_median']} | {cluster['speed_cv_median']} | "
            f"{cluster['straightness_median']} | {round(cluster['weekend_share'] * 100)} | "
            f"{cluster['moving_fraction_median']} | {bikes_text} |"
        )
    summary_lines += ["", "## Graphics", ""]
    summary_lines.extend(f"- [{Path(item).name}]({Path(item).name})" for item in generated if item.endswith(".png"))
    summary_lines += [
        "",
        "Timeline max/p95 speeds are derived from track timestamps; for map-matched",
        "Timeline rides timestamps are interpolated between sparse anchors, so treat",
        "speed features as comparative signals rather than measured maxima.",
        "",
    ]
    summary_path = out_dir / "summary.md"
    summary_path.write_text("\n".join(summary_lines), encoding="utf-8")
    generated.append(str(summary_path))

    return {
        "rides": len(rows),
        "k": chosen_k,
        "silhouette": silhouette,
        "features": features,
        "clusters": clusters,
        "pca_variance": variance,
        "out_dir": str(out_dir),
        "generated": generated,
        "rows": rows,
    }


def _summarize_variability(rows: list[dict], group_by: str) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        key = row["bike"] if group_by == "bike" else row["date"][:7]
        groups.setdefault(str(key), []).append(row)
    result = []
    for name in sorted(groups):
        group = groups[name]
        ave = [row["avg_speed_kmh"] for row in group]
        cv = [row["speed_cv"] for row in group]
        std = [row["speed_std_kmh"] for row in group]
        cv_moving = [row["speed_cv_moving"] for row in group]
        slow = [row["slow_time_fraction"] for row in group]
        mean_avg = sum(ave) / len(ave)
        avg_std = math.sqrt(sum((value - mean_avg) ** 2 for value in ave) / len(ave))
        result.append(
            {
                "group": name,
                "rides": len(group),
                "distance_km_median": round(_percentile([r["distance_km"] for r in group], 0.5), 2),
                "duration_min_median": round(_percentile([r["moving_min"] for r in group], 0.5), 1),
                "avg_speed_median_kmh": round(_percentile(ave, 0.5), 2),
                "avg_speed_p10_kmh": round(_percentile(ave, 0.1), 2),
                "avg_speed_p90_kmh": round(_percentile(ave, 0.9), 2),
                "avg_speed_iqr_kmh": round(_percentile(ave, 0.75) - _percentile(ave, 0.25), 2),
                "avg_speed_std_kmh": round(avg_std, 2),
                "avg_speed_cv_between": round(avg_std / mean_avg, 4) if mean_avg else 0.0,
                "within_speed_cv_median": round(_percentile(cv, 0.5), 4),
                "within_speed_cv_iqr": round(_percentile(cv, 0.75) - _percentile(cv, 0.25), 4),
                "within_speed_std_median_kmh": round(_percentile(std, 0.5), 2),
                "within_moving_cv_median": round(_percentile(cv_moving, 0.5), 4),
                "slow_time_fraction_median": round(_percentile(slow, 0.5), 4),
            }
        )
    return result


def analyze_speed_variability(
    root: str | Path,
    year: int | None = None,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    bikes: list[str] | None = None,
    group_by: str = "bike",
    out_dir: str | Path | None = None,
) -> dict:
    """Compare between-ride and within-ride speed variability by bike (or month)."""
    deps = _require_analysis_dependencies()
    if group_by not in {"bike", "month"}:
        raise ValueError("group_by must be 'bike' or 'month'")
    if date_from is not None and not isinstance(date_from, date):
        date_from = parse_date(date_from)
    if date_to is not None and not isinstance(date_to, date):
        date_to = parse_date(date_to)
    rows = extract_ride_features(
        root, year=year, date_from=date_from, date_to=date_to, bikes=bikes
    )
    if not rows:
        raise ValueError("no rides match the filters")
    summary = _summarize_variability(rows, group_by)
    out_dir = Path(out_dir) if out_dir else Path(root) / "reports" / "clusters" / f"{year or 'all'}-{group_by}-variability"
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = []

    fields = list(summary[0].keys())
    csv_path = out_dir / "variability.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(summary)
    generated.append(str(csv_path))

    np = deps["np"]
    plt = deps["plt"]
    labels = [item["group"] for item in summary]
    palette = ["#2e86ab", "#6a994e", "#e4572e", "#777777", "#9467bd", "#ff7f0e", "#2ca02c", "#d62728"]
    color_for = {item["group"]: palette[index % len(palette)] for index, item in enumerate(summary)}

    def grouped(key: str) -> list[list[float]]:
        return [[float(r[key]) for r in rows if (r["bike"] if group_by == "bike" else r["date"][:7]) == label] for label in labels]

    # Between-ride: distribution of whole-ride average speeds.
    fig, ax = plt.subplots(figsize=(9, 5.5))
    data = grouped("avg_speed_kmh")
    box = ax.boxplot(data, patch_artist=True, widths=0.55, showfliers=False)
    for patch, label in zip(box["boxes"], labels):
        patch.set_facecolor(color_for[label])
        patch.set_alpha(0.55)
    rng = np.random.default_rng(42)
    for index, values in enumerate(data, start=1):
        jitter = rng.uniform(-0.16, 0.16, len(values))
        ax.scatter(np.full(len(values), index) + jitter, values, s=10, alpha=0.4, color=color_for[labels[index - 1]])
    ax.set_xticks(range(1, len(labels) + 1))
    ax.set_xticklabels([f"{item['group']}\n(n={item['rides']})" for item in summary], rotation=20, ha="right")
    ax.set_ylabel("Ride average speed (km/h)")
    ax.set_title("Between-ride speed variability")
    ax.grid(alpha=0.2, axis="y")
    fig.tight_layout()
    path = out_dir / "between_ride_speeds.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    # Within-ride: coefficient of variation of time-weighted segment speeds.
    fig, axes = plt.subplots(1, 2, figsize=(11, 5.5))
    for ax, key, title in [
        (axes[0], "speed_cv", "Within-ride speed CV (all segments)"),
        (axes[1], "speed_cv_moving", "Within-ride speed CV (moving segments >=3 km/h)"),
    ]:
        data = grouped(key)
        box = ax.boxplot(data, patch_artist=True, widths=0.55, showfliers=False)
        for patch, label in zip(box["boxes"], labels):
            patch.set_facecolor(color_for[label])
            patch.set_alpha(0.55)
        ax.set_xticks(range(1, len(labels) + 1))
        ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=8)
        ax.set_title(title, fontsize=10)
        ax.set_ylabel("Speed standard deviation / mean")
        ax.grid(alpha=0.2, axis="y")
    fig.suptitle("Within-ride speed variability (time-weighted track segments)")
    fig.tight_layout()
    path = out_dir / "within_ride_variability.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    # Relationship view: average speed vs. within-ride variability.
    fig, ax = plt.subplots(figsize=(9, 6))
    for label in labels:
        selected = [r for r in rows if (r["bike"] if group_by == "bike" else r["date"][:7]) == label]
        ax.scatter(
            [r["avg_speed_kmh"] for r in selected],
            [r["speed_cv"] for r in selected],
            s=22, alpha=0.6, color=color_for[label], label=f"{label} (n={len(selected)})",
        )
    ax.set_xlabel("Ride average speed (km/h)")
    ax.set_ylabel("Within-ride speed CV")
    ax.set_title("Average speed vs. within-ride speed variability")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.2)
    fig.tight_layout()
    path = out_dir / "speed_vs_variability.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    generated.append(str(path))

    lines = [
        "# Speed variability analysis",
        "",
        f"- Rides: {len(rows)}",
        f"- Date range: {min(r['date'] for r in rows)} to {max(r['date'] for r in rows)}",
        f"- Grouped by: {group_by}",
        "",
        "`between` describes how much whole-ride average speeds differ between rides;",
        "`within` describes how variable speed is inside a single ride (time-weighted",
        "segment-speed standard deviation divided by mean).",
        "",
        "| group | rides | median km | median avg km/h | avg IQR | avg CV (between) | within CV median | within CV IQR | within moving CV | slow-time fraction |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in summary:
        lines.append(
            f"| {item['group']} | {item['rides']} | {item['distance_km_median']} | "
            f"{item['avg_speed_median_kmh']} | {item['avg_speed_iqr_kmh']} | "
            f"{item['avg_speed_cv_between']} | {item['within_speed_cv_median']} | "
            f"{item['within_speed_cv_iqr']} | {item['within_moving_cv_median']} | "
            f"{item['slow_time_fraction_median']} |"
        )
    lines += ["", "## Graphics", ""]
    lines.extend(f"- [{Path(item).name}]({Path(item).name})" for item in generated if item.endswith(".png"))
    lines += [
        "",
        "Caveat: Timeline-derived speeds are interpolated between sparse anchors, so",
        "within-ride variability is noisier than a measured GPS track. Groups labelled",
        "`unknown` contain rides not yet assigned to a bike.",
        "",
    ]
    summary_path = out_dir / "summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    generated.append(str(summary_path))

    return {
        "rides": len(rows),
        "group_by": group_by,
        "groups": summary,
        "out_dir": str(out_dir),
        "generated": generated,
        "rows": rows,
    }
