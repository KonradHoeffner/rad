from __future__ import annotations

import csv
import math
from datetime import date, datetime
from pathlib import Path

from .model import load_activities, local_start
from .util import parse_date

PERIOD_LABELS = {
    "pre-outage": "Sep 2 – Oct 19 (Rose / Rabeneick)",
    "bbf-window": "Oct 20 – Dec 9 (Rose / BBF)",
    "post-swap": "From Dec 10 (Rose / Rabeneick)",
}
OUTAGE_START = date(2026, 10, 20)
BBF_END = date(2026, 12, 9)
PERIOD_COLORS = {
    "pre-outage": "#2b6cb0",
    "bbf-window": "#c53030",
    "post-swap": "#2f855a",
}


def availability_period(day: date) -> str:
    """Bike-availability window in the 2026 archive."""
    if day < OUTAGE_START:
        return "pre-outage"
    if day <= BBF_END:
        return "bbf-window"
    return "post-swap"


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


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Ordinary least-squares fit y = intercept + slope * x."""
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("need at least two paired values for a linear fit")
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 0:
        raise ValueError("x values have no variance")
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = cov / var_x
    intercept = mean_y - slope * mean_x
    return intercept, slope


def collect_heart_rate_rides(
    root: str | Path,
    year: int | None = 2026,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
) -> list[dict]:
    """Return rides with archived average heart-rate metrics, sorted by start."""
    start_day = parse_date(date_from) if isinstance(date_from, str) else date_from
    end_day = parse_date(date_to) if isinstance(date_to, str) else date_to
    rides: list[dict] = []
    for activity in load_activities(Path(root), year):
        metrics = activity.get("metrics") or {}
        avg_hr = metrics.get("avg_heart_rate_bpm")
        if avg_hr is None:
            continue
        start = local_start(activity)
        day = start.date()
        if start_day is not None and day < start_day:
            continue
        if end_day is not None and day > end_day:
            continue
        moving_s = float(metrics.get("moving_time_s") or 0)
        elapsed_s = float(metrics.get("elapsed_time_s") or moving_s)
        speed = metrics.get("avg_speed_kmh")
        if speed is None and moving_s:
            speed = float(metrics.get("distance_km") or 0.0) / (moving_s / 3600.0)
        intervals_meta = activity.get("intervals") or {}
        rides.append(
            {
                "id": activity.get("id"),
                "source": activity.get("source"),
                "start": start.isoformat(),
                "date": day.isoformat(),
                "time": start.strftime("%H:%M"),
                "day": day,
                "period": availability_period(day),
                "bike": activity.get("bike") or "unknown",
                "bike_source": activity.get("bike_source") or "unknown",
                "gear_id": intervals_meta.get("gear_id"),
                "gear_name": intervals_meta.get("gear_name"),
                "distance_km": float(metrics.get("distance_km") or 0.0),
                "moving_min": round(moving_s / 60.0, 1),
                "elapsed_min": round(elapsed_s / 60.0, 1),
                "avg_speed_kmh": round(float(speed or 0.0), 2),
                "avg_heart_rate_bpm": float(avg_hr),
                "max_heart_rate_bpm": metrics.get("max_heart_rate_bpm"),
                "heart_rate_samples": metrics.get("heart_rate_samples"),
            }
        )
    rides.sort(key=lambda row: row["start"])
    for row in rides:
        speed = row["avg_speed_kmh"]
        row["hr_per_speed_kmh"] = (
            round(row["avg_heart_rate_bpm"] / speed, 3) if speed else None
        )
    return rides


def summarize_heart_rate_rides(rides: list[dict]) -> dict:
    if not rides:
        return {"rides": 0}
    speeds = [row["avg_speed_kmh"] for row in rides]
    hrs = [row["avg_heart_rate_bpm"] for row in rides]
    km = [row["distance_km"] for row in rides]
    minutes = [row["moving_min"] for row in rides]
    return {
        "rides": len(rides),
        "first_date": rides[0]["date"],
        "last_date": rides[-1]["date"],
        "distance_km": round(sum(km), 1),
        "moving_min": round(sum(minutes), 1),
        "speed_median_kmh": round(_percentile(speeds, 0.5), 1),
        "speed_iqr_kmh": [
            round(_percentile(speeds, 0.25), 1),
            round(_percentile(speeds, 0.75), 1),
        ],
        "hr_median_bpm": round(_percentile(hrs, 0.5), 1),
        "hr_range_bpm": [round(min(hrs), 1), round(max(hrs), 1)],
        "speed_hr_correlation": round(pearson(speeds, hrs), 3),
    }


def _require_heart_rate_dependencies():
    try:
        import matplotlib
        import numpy as np
        from sklearn.cluster import KMeans
        from sklearn.metrics import silhouette_score
        from sklearn.mixture import GaussianMixture
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError(
            "heart-rate analysis needs numpy, scikit-learn and matplotlib. "
            "Install them in the repo virtualenv: .venv/bin/pip install "
            "pyyaml numpy scikit-learn matplotlib"
        ) from exc
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    return {
        "np": np,
        "KMeans": KMeans,
        "silhouette_score": silhouette_score,
        "GaussianMixture": GaussianMixture,
        "StandardScaler": StandardScaler,
        "mdates": mdates,
        "plt": plt,
    }


def _bic_scores(GaussianMixture, np, values, max_k: int = 3) -> list[float]:
    data = values.reshape(-1, 1) if values.ndim == 1 else values
    scores = []
    for k in range(1, max_k + 1):
        model = GaussianMixture(k, n_init=10, random_state=0).fit(data)
        scores.append(round(float(model.bic(data)), 1))
    return scores


def generate_heart_rate_analysis(
    root: str | Path,
    year: int = 2026,
    out_dir: str | Path | None = None,
) -> dict:
    """Generate heart-rate summary, CSV and scatter/time plots."""
    deps = _require_heart_rate_dependencies()
    np = deps["np"]
    plt = deps["plt"]
    root = Path(root)
    out_dir = Path(out_dir) if out_dir else root / "reports" / "clusters" / f"{year}-heart-rate"
    out_dir.mkdir(parents=True, exist_ok=True)

    all_activities = load_activities(root, year)
    rides = collect_heart_rate_rides(root, year)
    if len(rides) < 2:
        raise ValueError(
            f"need at least two rides with heart-rate metrics in {year}; "
            "import recorded Strava GPX tracks or run './rad import-intervals --refresh-metrics' first"
        )
    recorded = [
        activity for activity in all_activities
        if activity.get("source") in {"intervals", "strava"}
    ]
    timeline = [activity for activity in all_activities if activity.get("source") == "timeline"]
    raw_gear_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    for row in rides:
        key = str(row.get("gear_name") or "none")
        raw_gear_counts[key] = raw_gear_counts.get(key, 0) + 1
        source = str(row.get("source") or "unknown")
        source_counts[source] = source_counts.get(source, 0) + 1

    speeds = np.array([row["avg_speed_kmh"] for row in rides])
    hrs = np.array([row["avg_heart_rate_bpm"] for row in rides])
    km = np.array([row["distance_km"] for row in rides])
    minutes = np.array([row["moving_min"] for row in rides])
    elapsed = np.array([row["elapsed_min"] for row in rides])
    ratio = hrs / speeds

    correlation = float(np.corrcoef(speeds, hrs)[0, 1])
    slope, intercept = np.polyfit(speeds, hrs, 1)
    fitted = intercept + slope * speeds
    residuals = hrs - fitted
    residual_sd = float(residuals.std(ddof=0))

    scaler = deps["StandardScaler"]
    kmeans = deps["KMeans"]
    silhouette_score = deps["silhouette_score"]

    def kmeans_labels(features):
        scaled = scaler().fit_transform(features)
        labels = kmeans(n_clusters=2, n_init=20, random_state=0).fit_predict(scaled)
        score = float(silhouette_score(scaled, labels))
        return labels, score

    labels_speed, sil_speed = kmeans_labels(speeds.reshape(-1, 1))
    labels_hr, sil_hr = kmeans_labels(hrs.reshape(-1, 1))
    labels_both, sil_both = kmeans_labels(np.column_stack([speeds, hrs]))
    # Deterministic slower/faster ordering: label 0 = slower, lower-HR mode.
    slow_label = int(np.argmin([speeds[labels_both == c].mean() for c in range(2)]))
    cluster_ids = np.where(labels_both == slow_label, 0, 1)
    clusters = []
    for cluster_id, name in [(0, "slower / lower HR"), (1, "faster / higher HR")]:
        mask = cluster_ids == cluster_id
        group = [row for row, keep in zip(rides, mask) if keep]
        clusters.append(
            {
                "cluster": cluster_id,
                "name": name,
                "rides": int(mask.sum()),
                "distance_km_median": round(float(np.median(km[mask])), 1),
                "moving_min_median": round(float(np.median(minutes[mask])), 0),
                "speed_median_kmh": round(float(np.median(speeds[mask])), 1),
                "hr_median_bpm": round(float(np.median(hrs[mask])), 1),
                "elapsed_min_median": round(float(np.median(elapsed[mask])), 0),
                "periods": {
                    period: sum(row["period"] == period for row in group)
                    for period in PERIOD_LABELS
                },
            }
        )

    GaussianMixture = deps["GaussianMixture"]
    bic = {
        "speed": _bic_scores(GaussianMixture, np, speeds),
        "average heart rate": _bic_scores(GaussianMixture, np, hrs),
        "HR residual after speed regression": _bic_scores(GaussianMixture, np, residuals),
        "HR / speed": _bic_scores(GaussianMixture, np, ratio),
        "speed + average heart rate": _bic_scores(
            GaussianMixture, np, np.column_stack([speeds, hrs])
        ),
    }

    # CSV with one row per heart-rate ride.
    csv_path = out_dir / "rides.csv"
    columns = [
        "id", "date", "time", "period", "bike", "bike_source", "source",
        "gear_id", "gear_name", "distance_km", "moving_min", "elapsed_min",
        "avg_speed_kmh", "avg_heart_rate_bpm", "max_heart_rate_bpm",
        "heart_rate_samples", "hr_per_speed_kmh",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rides)

    # Figure: scatter with regression, HR/speed ratio, and time series.
    mdates = deps["mdates"]
    period_colors = [PERIOD_COLORS[row["period"]] for row in rides]
    day_numbers = [mdates.date2num(row["day"]) for row in rides]
    sizes = 18 + km * 5.0

    fig, (ax_scatter, ax_ratio, ax_time) = plt.subplots(1, 3, figsize=(16.5, 5.4))
    ax_scatter.scatter(
        speeds, hrs, s=sizes, c=period_colors, alpha=0.8,
        edgecolors="white", linewidths=0.7, zorder=3,
    )
    line_x = np.linspace(speeds.min(), speeds.max(), 100)
    ax_scatter.plot(
        line_x, intercept + slope * line_x, color="#444444", linewidth=1.6,
        linestyle="--", zorder=2, label=f"fit: r = {correlation:.2f}",
    )
    for row, x, y in zip(rides, speeds, hrs):
        ax_scatter.annotate(
            row["date"][5:], (x, y), xytext=(4, 3), textcoords="offset points",
            fontsize=6, color="#333333", alpha=0.85,
        )
    ax_scatter.set_xlabel("Average speed (km/h)")
    ax_scatter.set_ylabel("Average heart rate (bpm)")
    ax_scatter.set_title("Speed vs heart rate (point size = km)")
    ax_scatter.grid(alpha=0.25)


    ax_ratio.scatter(
        speeds, ratio, s=sizes, c=period_colors, alpha=0.8,
        edgecolors="white", linewidths=0.7, zorder=3,
    )
    ax_ratio.axhline(
        float(np.median(ratio)), color="#444444", linestyle="--", linewidth=1.2,
        label=f"median {np.median(ratio):.1f} bpm/(km/h)",
    )
    ax_ratio.set_xlabel("Average speed (km/h)")
    ax_ratio.set_ylabel("Average HR / average speed (bpm per km/h)")
    ax_ratio.set_title("Heart-rate cost per speed")
    ax_ratio.grid(alpha=0.25)
    ax_ratio.legend(loc="upper right", fontsize=8)

    scatter_time = ax_time.scatter(
        day_numbers, speeds, s=sizes, c=hrs, cmap="viridis",
        edgecolors="white", linewidths=0.7, zorder=3,
    )
    if year == 2026 and day_numbers and min(day_numbers) < mdates.date2num(date(2026, 10, 20)) < max(day_numbers):
        outage = mdates.date2num(date(2026, 10, 20))
        ax_time.axvline(outage, color="#c53030", linestyle=":", linewidth=1.4)
        ax_time.text(
            outage, ax_time.get_ylim()[1] * 0.98, " Rabeneick outage /\n BBF window",
            ha="left", va="top", fontsize=7.5, color="#9b2c2c",
        )
    ax_time.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=2))
    ax_time.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax_time.tick_params(axis="x", rotation=30)
    ax_time.set_xlabel("Date")
    ax_time.set_ylabel("Average speed (km/h)")
    ax_time.set_title("Ride speed over time (colour = average HR)")
    ax_time.grid(alpha=0.25)
    colorbar = fig.colorbar(scatter_time, ax=ax_time, pad=0.015)
    colorbar.set_label("Average heart rate (bpm)")

    handles = [
        plt.Line2D(
            [0], [0], marker="o", color="none", markerfacecolor=PERIOD_COLORS[key],
            markeredgecolor="white", markersize=8, label=PERIOD_LABELS[key],
        )
        for key in ("pre-outage", "bbf-window", "post-swap")
        if any(row["period"] == key for row in rides)
    ]
    fit_handles, fit_labels = ax_scatter.get_legend_handles_labels()
    ax_scatter.legend(handles + fit_handles, [h.get_label() for h in handles] + fit_labels,
                      loc="upper left", fontsize=7.5)
    fig.tight_layout()
    plot_path = out_dir / "heart_rate_vs_speed.png"
    fig.savefig(plot_path, dpi=160)
    plt.close(fig)

    # Markdown report.
    distance_ratio = (
        clusters[1]["distance_km_median"] / clusters[0]["distance_km_median"]
        if clusters[0]["distance_km_median"] else 0.0
    )
    duration_ratio = (
        clusters[1]["moving_min_median"] / clusters[0]["moving_min_median"]
        if clusters[0]["moving_min_median"] else 0.0
    )
    lines = [
        f"# Heart rate and bike separation ({year} recorded rides)",
        "",
        "Heart-rate metrics come from recorded GPS/device tracks (Strava GPX heart-rate",
        "extensions and intervals.icu/Polar FIT sessions) and are stored in each",
        "activity's `metrics` block (`avg_heart_rate_bpm`, `max_heart_rate_bpm`,",
        "`heart_rate_samples`).",
        "",
        "## Data coverage",
        "",
        f"- Archive in {year}: **{len(all_activities)} rides** ({len(timeline)} Timeline, "
        f"{len(recorded)} recorded Strava/intervals).",
        f"- Rides with average heart rate: **{len(rides)}** "
        f"({rides[0]['date']} to {rides[-1]['date']}).",
        f"- Recorded rides without heart-rate samples: **{len(recorded) - len(rides)}**.",
        f"- Timeline rides with heart rate: **0** (Timeline has no HR sensor data).",
        f"- Recorded sources represented: "
        + ", ".join(f"{name}: {count}" for name, count in sorted(source_counts.items()))
        + ".",
        "",
        "## What heart rate shows",
        "",
        f"- Average heart rate: **{hrs.min():.0f}–{hrs.max():.0f} bpm**; average speed: "
        f"**{speeds.min():.1f}–{speeds.max():.1f} km/h**.",
        f"- Speed and average heart rate are strongly correlated: **r = {correlation:.2f}** "
        f"(R² = {correlation ** 2:.2f}).",
        f"- Linear fit: `HR = {intercept:.1f} + {slope:.2f} × speed`; residual "
        f"standard deviation **{residual_sd:.1f} bpm**.",
        f"- Median heart-rate cost: **{np.median(ratio):.1f} bpm per km/h** "
        f"(IQR {np.percentile(ratio, 25):.1f}–{np.percentile(ratio, 75):.1f}).",
        "",
        "Two ride modes appear when average speed and heart rate are clustered",
        "(k-means, k=2, standardised features):",
        "",
        "| Mode | Rides | Median km | Median moving min | Median km/h | Median HR (bpm) | Sep 2–Oct 19 | Oct 20–Dec 9 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in clusters:
        lines.append(
            f"| {item['name']} | {item['rides']} | {item['distance_km_median']} | "
            f"{item['moving_min_median']:.0f} | {item['speed_median_kmh']} | "
            f"{item['hr_median_bpm']} | {item['periods']['pre-outage']} | "
            f"{item['periods']['bbf-window']} |"
        )
    lines += [
        "",
        "Cluster separation (silhouette, higher = better separated):",
        "",
        "| Feature set | Silhouette |",
        "|---|---:|",
        f"| Average speed only | {sil_speed:.3f} |",
        f"| Average heart rate only | {sil_hr:.3f} |",
        f"| Average speed + average HR | {sil_both:.3f} |",
        "",
        "Gaussian-mixture BIC by number of components (k=1, 2, 3); lower is",
        "preferred, and a clear two-bike population should show a strong k=2",
        "improvement:",
        "",
        "| Values | k=1 | k=2 | k=3 |",
        "|---|---:|---:|---:|",
    ]
    for name, scores in bic.items():
        lines.append(f"| {name} | {scores[0]} | {scores[1]} | {scores[2]} |")
    lines += [
        "",
        "## What this means for bike identification",
        "",
        "**Heart rate confirms a fast/slow ride-style split, but it does not",
        "cleanly identify the bike.** The same slower/lower-HR and faster/higher-HR",
        "groups occur before the Rabeneick outage (Rose + Rabeneick available)",
        "and during the BBF window (Rose + BBF available), so the split is not",
        "specific to one bike pair. It also tracks trip purpose and effort: the",
        f"faster group rides about {distance_ratio:.1f}× farther and "
        f"{duration_ratio:.1f}× longer, and heart rate explains about "
        f"{correlation ** 2 * 100:.0f}% of the speed variation (r = {correlation:.2f}).",
        "",
        "There are almost no trusted Rose-versus-city labels in this window: the",
        "Strava extension export carries no gear labels, intervals.icu gear metadata",
        "was archived with the duplicate recordings, and bike assignment currently",
        "relies on availability rules. The few heuristic BBF rides are short, and",
        "slow stop-heavy outings can happen on either bike. Average heart rate alone",
        "therefore cannot tell a relaxed gravel ride from a brisk city-bike ride, and",
        "it cannot be applied to Timeline rides at all because they have no HR data.",
        "",
        "Practical consequence: keep heart rate as useful effort/intensity",
        "metadata, but do not auto-assign bikes from these clusters. A clean",
        "separation needs trusted bike labels (manual labels or Strava gear from",
        "other exports). Once a labelled subset exists, heart rate plus speed could",
        "help validate a supervised classifier.",
        "",
        "## Outputs",
        "",
        f"- [heart_rate_vs_speed.png]({plot_path.name})",
        f"- [rides.csv]({csv_path.name}) ({len(rides)} rides)",
        "",
        "Reproduce:",
        "",
        "```sh",
        f".venv/bin/python ./rad heart-rate --year {year} --out {out_dir}",
        "```",
        "",
    ]
    summary_path = out_dir / "summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")

    return {
        "rides": len(rides),
        "out_dir": str(out_dir),
        "generated": [str(summary_path), str(csv_path), str(plot_path)],
        "correlation": round(correlation, 3),
        "silhouette": {
            "speed": round(sil_speed, 3),
            "heart_rate": round(sil_hr, 3),
            "speed_and_heart_rate": round(sil_both, 3),
        },
        "clusters": clusters,
        "bic": bic,
    }
