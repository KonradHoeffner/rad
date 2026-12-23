from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from .bike_estimation import effective_bike_map
from .bikes import load_bikes
from .climate import (
    CLIMATE_LOCATION,
    CLIMATE_PERIOD,
    CLIMATE_SOURCE,
    MONTH_LABELS,
    MONTHLY_PRECIPITATION_MM,
    MONTHLY_TEMPERATURE_C,
    SEASON_SPANS,
)
from .model import load_activities, local_start

WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
BIKE_COLORS = {
    "rose": "#e4572e",
    "rabeneick": "#2e86ab",
    "bbf": "#6a994e",
    "unknown": "#9b9b9b",
}
VERY_SURE_ORDER = ["very_sure_rose", "very_sure_city", "unknown"]
VERY_SURE_LABELS = {
    "very_sure_rose": "Rose (very sure)",
    "very_sure_city": "City: Rabeneick/BBF (very sure)",
    "unknown": "Unknown",
}
VERY_SURE_COLORS = {
    "very_sure_rose": BIKE_COLORS["rose"],
    "very_sure_city": BIKE_COLORS["rabeneick"],
    "unknown": BIKE_COLORS["unknown"],
}


def _require_plot_dependencies():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError(
            "overview plots need matplotlib. Install the analysis extras: "
            ".venv/bin/pip install pyyaml numpy scikit-learn matplotlib"
        ) from exc
    return plt


def _activity_km(activity: dict) -> float:
    value = (activity.get("metrics") or {}).get("distance_km")
    return float(value) if value is not None else 0.0


def monthly_totals(activities: list[dict], year: int | None = None) -> dict[int, float]:
    totals = {month: 0.0 for month in range(1, 13)}
    for activity in activities:
        when = local_start(activity)
        if year is not None and when.year != year:
            continue
        totals[when.month] += _activity_km(activity)
    return totals


def monthly_bike_totals(
    activities: list[dict], bike_order: list[str], year: int | None = None
) -> dict[int, dict[str, float]]:
    result = {
        month: {bike: 0.0 for bike in bike_order} for month in range(1, 13)
    }
    for activity in activities:
        when = local_start(activity)
        if year is not None and when.year != year:
            continue
        bike = activity.get("bike") or "unknown"
        result[when.month].setdefault(bike, 0.0)
        result[when.month][bike] += _activity_km(activity)
    return result


def weekday_bike_totals(
    activities: list[dict], bike_order: list[str], year: int | None = None
) -> dict[int, dict[str, float]]:
    result = {
        weekday: {bike: 0.0 for bike in bike_order} for weekday in range(7)
    }
    for activity in activities:
        when = local_start(activity)
        if year is not None and when.year != year:
            continue
        bike = activity.get("bike") or "unknown"
        result[when.weekday()].setdefault(bike, 0.0)
        result[when.weekday()][bike] += _activity_km(activity)
    return result


def weekday_probabilistic_bike_totals(
    attribution_rows: list[dict],
    bike_order: list[str],
    year: int | None = None,
) -> dict[int, dict[str, float]]:
    """Expected weekday km per exact bike from fractional probabilities."""
    result = {
        weekday: {bike: 0.0 for bike in bike_order} for weekday in range(7)
    }
    for row in attribution_rows:
        date_text = str(row.get("date") or "")
        if not date_text:
            continue
        if year is not None and not date_text.startswith(f"{year}-"):
            continue
        weekday = date.fromisoformat(date_text).weekday()
        distance = float(row.get("distance_km") or 0.0)
        for bike in bike_order:
            result[weekday][bike] += (
                distance * float(row.get(f"p_{bike}") or 0.0)
            )
    return result


def weekday_very_sure_totals(
    attribution_rows: list[dict],
    year: int | None = None,
) -> dict[int, dict[str, float]]:
    """Weekday km for very-sure Rose/city and unknown rides."""
    result = {
        weekday: {label: 0.0 for label in VERY_SURE_ORDER}
        for weekday in range(7)
    }
    for row in attribution_rows:
        date_text = str(row.get("date") or "")
        if not date_text:
            continue
        if year is not None and not date_text.startswith(f"{year}-"):
            continue
        weekday = date.fromisoformat(date_text).weekday()
        label = str(row.get("very_sure_label") or "unknown")
        result[weekday].setdefault(label, 0.0)
        result[weekday][label] += float(row.get("distance_km") or 0.0)
    return result


def generate_overview_plots(
    root: str | Path,
    year: int = 2026,
    out_dir: str | Path | None = None,
) -> dict:
    """Create monthly km + climate and weekday km-per-bike charts."""
    plt = _require_plot_dependencies()
    root = Path(root)
    activities = load_activities(root, year)
    config = load_bikes(root)
    effective = effective_bike_map(root, year)
    activities = [
        {
            **activity,
            "bike": str(
                (effective.get(str(activity.get("id"))) or {}).get("bike")
                or activity.get("bike")
                or "unknown"
            ),
        }
        for activity in activities
    ]
    bike_order = list(config.bikes)
    if "unknown" not in bike_order:
        bike_order.append("unknown")
    for activity in activities:
        bike = activity.get("bike") or "unknown"
        if bike not in bike_order:
            bike_order.append(bike)
    out_dir = Path(out_dir) if out_dir else root / "reports" / "plots" / str(year)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []

    monthly = monthly_totals(activities, year)
    monthly_by_bike = monthly_bike_totals(activities, bike_order, year)
    weekday = weekday_bike_totals(activities, bike_order, year)

    # Small machine-readable summary next to the figures.
    csv_path = out_dir / "monthly_summary.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["month", "km_total", "avg_temperature_c", "precipitation_mm", "bike_km"]
        )
        for month in range(1, 13):
            bike_text = "; ".join(
                f"{bike}={monthly_by_bike[month].get(bike, 0.0):.2f}"
                for bike in bike_order
            )
            writer.writerow(
                [
                    f"{year}-{month:02d}",
                    f"{monthly[month]:.3f}",
                    MONTHLY_TEMPERATURE_C[month - 1],
                    MONTHLY_PRECIPITATION_MM[month - 1],
                    bike_text,
                ]
            )
    generated.append(str(csv_path))

    x = list(range(12))
    months = [f"{month:02d}" for month in range(1, 13)]

    # Figure 1: monthly distance overlaid with seasonal climate highlights.
    fig, (ax_km, ax_rain) = plt.subplots(
        2, 1, figsize=(11, 8.2), sharex=True,
        gridspec_kw={"height_ratios": [2.2, 1.0]},
    )
    for ax in (ax_km, ax_rain):
        for label, first, last, color in SEASON_SPANS:
            ax.axvspan(first - 0.5, last + 0.5, color=color, alpha=0.65, zorder=0)
            if ax is ax_km:
                ax.text(
                    (first + last) / 2.0, 0.975, label,
                    transform=ax.get_xaxis_transform(), ha="center", va="top",
                    fontsize=8, color="#444444",
                )
    bars = ax_km.bar(x, [monthly[m] for m in range(1, 13)], color="#2e86ab",
                     edgecolor="#1b3a4b", width=0.62, zorder=3, label="Distance cycled (km)")
    ax_km.set_ylabel("Distance cycled (km)")
    ax_km.set_title(f"{year} — monthly cycling distance with {CLIMATE_LOCATION} climate normals")
    ax_km.grid(axis="y", alpha=0.25)
    ax_km.set_axisbelow(True)
    for bar, month in zip(bars, range(1, 13)):
        value = monthly[month]
        if value > 0:
            ax_km.text(
                bar.get_x() + bar.get_width() / 2, bar.get_height() + max(monthly.values()) * 0.012,
                f"{value:.0f}", ha="center", va="bottom", fontsize=8, color="#1b3a4b",
            )
    ax_temp = ax_km.twinx()
    ax_temp.plot(
        x, MONTHLY_TEMPERATURE_C, color="#d1495b", marker="o", linewidth=2,
        markersize=5, label="Average temperature (°C)", zorder=5,
    )
    ax_temp.set_ylabel("Average temperature (°C)", color="#d1495b")
    ax_temp.tick_params(axis="y", colors="#d1495b")
    ax_temp.set_ylim(-2, 26)

    ax_rain.bar(x, MONTHLY_PRECIPITATION_MM, color="#5b8db8", width=0.62, zorder=3,
                label="Average monthly precipitation (mm)")
    ax_rain.set_ylabel("Average rain (mm)")
    ax_rain.set_xticks(x)
    ax_rain.set_xticklabels(MONTH_LABELS)
    ax_rain.set_xlabel(f"Month ({year})")
    ax_rain.grid(axis="y", alpha=0.25)
    ax_rain.set_axisbelow(True)
    ax_rain.set_xlim(-0.5, 11.5)

    handles_km, labels_km = ax_km.get_legend_handles_labels()
    handles_temp, labels_temp = ax_temp.get_legend_handles_labels()
    ax_km.legend(
        handles_km + handles_temp, labels_km + labels_temp,
        loc="upper left", bbox_to_anchor=(0.01, 0.90), fontsize=8,
    )
    fig.text(
        0.01, 0.01,
        f"Climate: {CLIMATE_SOURCE}, {CLIMATE_LOCATION}, {CLIMATE_PERIOD} monthly averages. "
        "Background colours mark meteorological seasons.",
        fontsize=7.5, color="#555555",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    path = out_dir / "monthly_km_weather.png"
    fig.savefig(path, dpi=160)
    plt.close(fig)
    generated.append(str(path))

    # Figure 2: distance per bike and weekday.
    fig, ax = plt.subplots(figsize=(11, 6.0))
    width = 0.8 / max(len(bike_order), 1)
    for index, bike in enumerate(bike_order):
        values = [weekday[day].get(bike, 0.0) for day in range(7)]
        offset = (index - (len(bike_order) - 1) / 2.0) * width
        ax.bar(
            [day + offset for day in range(7)], values, width=width,
            color=BIKE_COLORS.get(bike, "#8c6bb1"), label=bike,
            edgecolor="#333333", linewidth=0.4,
        )
    ax.set_xticks(range(7))
    ax.set_xticklabels(WEEKDAY_LABELS)
    ax.set_ylabel("Distance cycled (km)")
    ax.set_xlabel("Weekday")
    ax.set_title(f"{year} — distance per bike and weekday")
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)
    ax.legend(title="Bike", fontsize=8)
    fig.tight_layout()
    path = out_dir / "weekday_km_by_bike.png"
    fig.savefig(path, dpi=160)
    plt.close(fig)
    generated.append(str(path))

    warnings: list[str] = []
    soft_weekday = None
    very_sure_weekday = None
    probabilistic_summary = None
    try:
        from .bike_model import compute_bike_probabilities

        probabilistic = compute_bike_probabilities(root, year)
        rows = probabilistic["rows"]
        registered = [bike for bike in bike_order if bike != "unknown"]
        soft_weekday = weekday_probabilistic_bike_totals(rows, registered, year)
        active_bikes = [
            bike for bike in registered
            if any(soft_weekday[day].get(bike, 0.0) > 0 for day in range(7))
        ] or registered
        fig, ax = plt.subplots(figsize=(11, 6.0))
        width = 0.8 / max(len(active_bikes), 1)
        for index, bike in enumerate(active_bikes):
            values = [soft_weekday[day].get(bike, 0.0) for day in range(7)]
            offset = (index - (len(active_bikes) - 1) / 2.0) * width
            ax.bar(
                [day + offset for day in range(7)], values, width=width,
                color=BIKE_COLORS.get(bike, "#8c6bb1"), label=bike,
                edgecolor="#333333", linewidth=0.4,
            )
        ax.set_xticks(range(7))
        ax.set_xticklabels(WEEKDAY_LABELS)
        ax.set_ylabel("Expected distance cycled (km)")
        ax.set_xlabel("Weekday")
        ax.set_title(
            f"{year} — expected distance per bike and weekday "
            f"(soft probabilities, threshold {probabilistic['threshold']:g})"
        )
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)
        ax.legend(title="Bike (fractional shares)", fontsize=8)
        fig.tight_layout()
        path = out_dir / "weekday_km_by_bike_probabilistic.png"
        fig.savefig(path, dpi=160)
        plt.close(fig)
        generated.append(str(path))

        very_sure_weekday = weekday_very_sure_totals(rows, year)
        fig, ax = plt.subplots(figsize=(11, 6.0))
        width = 0.8 / len(VERY_SURE_ORDER)
        for index, label in enumerate(VERY_SURE_ORDER):
            values = [
                very_sure_weekday[day].get(label, 0.0) for day in range(7)
            ]
            offset = (index - (len(VERY_SURE_ORDER) - 1) / 2.0) * width
            ax.bar(
                [day + offset for day in range(7)], values, width=width,
                color=VERY_SURE_COLORS[label],
                label=VERY_SURE_LABELS[label],
                edgecolor="#333333", linewidth=0.4,
            )
        ax.set_xticks(range(7))
        ax.set_xticklabels(WEEKDAY_LABELS)
        ax.set_ylabel("Distance cycled (km)")
        ax.set_xlabel("Weekday")
        ax.set_title(
            f"{year} — weekday distance: very sure bikes vs unknown "
            f"(p ≥ {probabilistic['threshold']:g})"
        )
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)
        ax.legend(title="Class", fontsize=8)
        fig.tight_layout()
        path = out_dir / "weekday_km_by_bike_very_sure.png"
        fig.savefig(path, dpi=160)
        plt.close(fig)
        generated.append(str(path))
        probabilistic_summary = {
            "threshold": probabilistic["threshold"],
            "validation": probabilistic["validation"],
            "soft_totals": probabilistic["soft_totals"],
            "very_sure_totals": probabilistic["very_sure_totals"],
        }
    except (ImportError, RuntimeError, ValueError) as exc:
        warnings.append(f"probabilistic bike plots skipped: {exc}")

    return {
        "year": year,
        "out_dir": str(out_dir),
        "generated": generated,
        "monthly": monthly,
        "weekday_bike": weekday,
        "weekday_probabilistic": soft_weekday,
        "weekday_very_sure": very_sure_weekday,
        "probabilistic": probabilistic_summary,
        "warnings": warnings,
    }
