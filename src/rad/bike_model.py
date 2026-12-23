from __future__ import annotations

import csv
import math
from datetime import date, datetime, timezone
from pathlib import Path

from .bikes import BikeConfig, load_bikes
from .clusters import extract_ride_features
from .model import load_activities
from .reconcile import markdown_table
from .util import parse_date

MODEL_FEATURES = [
    "log_distance",
    "log_duration",
    "avg_speed_kmh",
    "straightness",
]
MODEL_REGULARIZATION_C = 0.2
DEFAULT_CONFIDENCE_THRESHOLD = 0.9
TRUSTED_SOURCES = {"manual", "strava_gear"}

BIKE_MODEL_CSV_COLUMNS = [
    "id",
    "date",
    "source",
    "name",
    "distance_km",
    "bike",
    "bike_source",
    "assigned_by",
    "p_rose",
    "p_city",
    "p_rabeneick",
    "p_bbf",
    "very_sure_label",
]


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


class _StandardScaler:
    """Small pure-Python population standard scaler used by the model."""

    def __init__(self, mean: list[float], scale: list[float]):
        self.mean = mean
        self.scale = scale

    def transform(self, matrix: list[list[float]]) -> list[list[float]]:
        return [
            [
                (float(value) - mean) / scale
                for value, mean, scale in zip(row, self.mean, self.scale)
            ]
            for row in matrix
        ]

    def fit_transform(self, matrix: list[list[float]]) -> list[list[float]]:
        count = len(matrix) or 1
        width = len(matrix[0]) if matrix else 0
        self.mean = [
            sum(float(row[col]) for row in matrix) / count
            for col in range(width)
        ]
        self.scale = []
        for col in range(width):
            variance = sum(
                (float(row[col]) - self.mean[col]) ** 2 for row in matrix
            ) / count
            self.scale.append(math.sqrt(variance) if variance > 0 else 1.0)
        return self.transform(matrix)


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float]:
    n = len(vector)
    a = [list(row) + [float(vector[i])] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(a[row][col]))
        if abs(a[pivot][col]) < 1e-15:
            continue
        a[col], a[pivot] = a[pivot], a[col]
        divisor = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= divisor
        for row in range(n):
            if row == col:
                continue
            factor = a[row][col]
            if factor:
                for j in range(col, n + 1):
                    a[row][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


class _LogisticModel:
    """L2-regularized logistic regression fitted by Newton/IRLS (stdlib only).

    The objective is 0.5 * ||w||^2 + C * sum(log(1 + exp(z)) - y*z), with the
    intercept unregularized, matching the model previously fitted with
    scikit-learn.
    """

    def __init__(
        self,
        coef: list[float],
        intercept: float,
        regularization_c: float,
    ):
        self.coef_ = [list(coef)]
        self.intercept_ = [float(intercept)]
        self.regularization_c = regularization_c

    def predict_proba(self, matrix: list[list[float]]) -> list[list[float]]:
        result = []
        coef = self.coef_[0]
        intercept = self.intercept_[0]
        for row in matrix:
            probability = _sigmoid(
                intercept + sum(c * float(v) for c, v in zip(coef, row))
            )
            result.append([1.0 - probability, probability])
        return result


def _fit_logistic_irls(
    scaled: list[list[float]],
    labels: list[int],
    regularization_c: float,
    max_iter: int = 100,
) -> _LogisticModel:
    width = len(scaled[0]) if scaled else 0
    weights = [0.0] * (width + 1)
    c = regularization_c
    for _ in range(max_iter):
        gradient = list(weights)
        hessian = [[0.0] * (width + 1) for _ in range(width + 1)]
        for i in range(1, width + 1):
            gradient[i] = weights[i]
            hessian[i][i] = 1.0
        gradient[0] = 0.0
        for row, label in zip(scaled, labels):
            design = [1.0] + [float(value) for value in row]
            z = sum(w * x for w, x in zip(weights, design))
            p = _sigmoid(z)
            diff = p - float(label)
            weight = c * p * (1.0 - p)
            for j in range(width + 1):
                gradient[j] += c * diff * design[j]
                for k in range(width + 1):
                    hessian[j][k] += weight * design[j] * design[k]
        delta = _solve_linear(hessian, gradient)
        for j in range(width + 1):
            weights[j] -= delta[j]
        if max(abs(value) for value in delta) < 1e-10:
            break
    return _LogisticModel(weights[1:], weights[0], regularization_c)


def _rose_start(config: BikeConfig) -> date | None:
    for key, cfg in config.bikes.items():
        if _bike_class(config, key) == "rose":
            active_from = cfg.get("active_from")
            if active_from:
                return parse_date(active_from)
    return None


def _bike_class(config: BikeConfig, bike: str) -> str | None:
    cfg = config.bikes.get(bike) or {}
    bike_type = str(cfg.get("type") or "").strip().lower()
    if (
        bike_type in {"gravel", "road", "race", "racing"}
        or (not bike_type and bike == "rose")
    ):
        return "rose"
    if bike_type == "city" or (not bike_type and bike in {"rabeneick", "bbf"}):
        return "city"
    if config.default_bike == bike and bike in config.bikes:
        return "rose"
    return None


def _rose_key(config: BikeConfig) -> str:
    if "rose" in config.bikes:
        return "rose"
    for key in config.bikes:
        if _bike_class(config, key) == "rose":
            return key
    if config.default_bike in config.bikes:
        return str(config.default_bike)
    raise ValueError("bikes.yaml has no Rose/road/default bike for the binary classifier")


def _is_active(config: BikeConfig, bike: str, day: date) -> bool:
    cfg = config.bikes.get(bike) or {}
    active_from = cfg.get("active_from")
    active_until = cfg.get("active_until")
    if active_from and day < parse_date(active_from):
        return False
    if active_until and day > parse_date(active_until):
        return False
    return True


def _city_bike_for_day(
    config: BikeConfig,
    day: date,
    current_bike: str | None = None,
    current_source: str = "",
) -> str:
    city_bikes = [
        key for key, cfg in config.bikes.items()
        if _bike_class(config, key) == "city"
    ]
    if not city_bikes:
        raise ValueError("bikes.yaml has no city bike for fractional allocation")

    if (
        current_bike in city_bikes
        and str(current_source).startswith("rule:")
        and _is_active(config, current_bike, day)
    ):
        return current_bike

    # Rules with a date window describe when a substitute city bike was in
    # service (e.g. BBF during the Rabeneick outage). Use that window for all
    # modeled trips, including ones excluded by a rule's distance condition.
    for rule in config.rules:
        bike = rule.get("bike")
        if bike not in city_bikes or not _is_active(config, bike, day):
            continue
        when = rule.get("when") or {}
        date_from = when.get("date_from")
        date_to = when.get("date_to")
        if not date_from and not date_to:
            continue
        if date_from and day < parse_date(date_from):
            continue
        if date_to and day > parse_date(date_to):
            continue
        return bike

    active = [bike for bike in city_bikes if _is_active(config, bike, day)]
    if "rabeneick" in active:
        return "rabeneick"
    if active:
        return active[0]
    return city_bikes[0]


def _fit_logistic(
    rows: list[dict],
    labels: list[int],
    feature_names: list[str],
    regularization_c: float,
):
    matrix = [[float(row[name]) for name in feature_names] for row in rows]
    scaler = _StandardScaler([], [])
    scaled = scaler.fit_transform(matrix)
    model = _fit_logistic_irls(scaled, labels, regularization_c)
    return scaler, model


def _predict_proba(
    rows: list[dict],
    labels: list[int],
    feature_names: list[str],
    regularization_c: float,
) -> list[float]:
    scaler, model = _fit_logistic(rows, labels, feature_names, regularization_c)
    matrix = [[float(row[name]) for name in feature_names] for row in rows]
    scaled = scaler.transform(matrix)
    return [float(row[1]) for row in model.predict_proba(scaled)]


def _binary_metrics(labels: list[int], probabilities: list[float]) -> dict:
    if not labels:
        return {
            "n": 0,
            "accuracy": None,
            "auc": None,
            "log_loss": None,
            "brier": None,
        }
    count = len(labels)
    accuracy = sum(
        1 for label, prob in zip(labels, probabilities)
        if int(prob >= 0.5) == int(label)
    ) / count
    eps = 1e-15
    log_loss = -sum(
        label * math.log(max(prob, eps))
        + (1 - label) * math.log(max(1.0 - prob, eps))
        for label, prob in zip(labels, probabilities)
    ) / count
    brier = sum(
        (prob - label) ** 2 for label, prob in zip(labels, probabilities)
    ) / count
    positives = [prob for label, prob in zip(labels, probabilities) if label == 1]
    negatives = [prob for label, prob in zip(labels, probabilities) if label == 0]
    auc = None
    if positives and negatives:
        wins = 0.0
        for positive in positives:
            for negative in negatives:
                if positive > negative:
                    wins += 1.0
                elif positive == negative:
                    wins += 0.5
        auc = wins / (len(positives) * len(negatives))
    return {
        "n": count,
        "accuracy": round(accuracy, 3),
        "auc": round(auc, 3) if auc is not None else None,
        "log_loss": round(log_loss, 3),
        "brier": round(brier, 3),
    }


def _validate_model(
    rows: list[dict],
    labels: list[int],
    feature_names: list[str],
    regularization_c: float,
) -> dict:
    loo_probabilities: list[float] = []
    for index in range(len(rows)):
        train_rows = rows[:index] + rows[index + 1:]
        train_labels = labels[:index] + labels[index + 1:]
        if len(set(train_labels)) < 2:
            loo_probabilities.append(0.5)
            continue
        scaled, model = _fit_logistic(
            train_rows, train_labels, feature_names, regularization_c
        )
        matrix = [[float(rows[index][name]) for name in feature_names]]
        loo_probabilities.append(
            float(model.predict_proba(scaled.transform(matrix))[0][1])
        )

    month_groups: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        month_groups.setdefault(str(row.get("date", ""))[:7], []).append(index)
    month_probabilities: list[float] = []
    month_labels: list[int] = []
    skipped_months: list[str] = []
    for month in sorted(month_groups):
        test_indices = month_groups[month]
        train_indices = [
            index for index in range(len(rows)) if index not in set(test_indices)
        ]
        train_labels = [labels[index] for index in train_indices]
        if len(set(train_labels)) < 2:
            skipped_months.append(month)
            continue
        train_rows = [rows[index] for index in train_indices]
        scaled, model = _fit_logistic(
            train_rows, train_labels, feature_names, regularization_c
        )
        test_rows = [rows[index] for index in test_indices]
        matrix = [[float(row[name]) for name in feature_names] for row in test_rows]
        month_probabilities.extend(
            float(row[1]) for row in model.predict_proba(scaled.transform(matrix))
        )
        month_labels.extend(labels[index] for index in test_indices)

    return {
        "leave_one_out": _binary_metrics(labels, loo_probabilities),
        "month_grouped": {
            **_binary_metrics(month_labels, month_probabilities),
            "skipped_months": skipped_months,
        },
    }


def _soft_rows(
    rows: list[dict],
    config: BikeConfig,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    regularization_c: float = MODEL_REGULARIZATION_C,
) -> dict:
    if not 0.0 < threshold <= 1.0:
        raise ValueError("confidence threshold must be in (0, 1]")
    rose_start = _rose_start(config)
    rose_key = _rose_key(config)

    training_rows: list[dict] = []
    training_labels: list[int] = []
    training_activity_ids: list[str] = []
    for row in rows:
        source = str(row.get("bike_source") or "")
        bike = str(row.get("bike") or "")
        if source not in TRUSTED_SOURCES:
            continue
        if not config.is_valid(bike):
            raise ValueError(
                f"trusted activity {row.get('id')!r} has unregistered bike {bike!r}"
            )
        day = date.fromisoformat(str(row["date"]))
        if rose_start is not None and day < rose_start:
            continue
        bike_class = _bike_class(config, bike)
        if bike_class not in {"rose", "city"}:
            continue
        training_rows.append(row)
        training_labels.append(1 if bike_class == "rose" else 0)
        training_activity_ids.append(str(row.get("id")))

    if len(training_labels) < 4 or len(set(training_labels)) < 2:
        raise ValueError(
            "not enough trusted Rose and city-bike labels to fit the "
            "probabilistic model (need both classes, at least 4 rides total)"
        )

    validation = _validate_model(
        training_rows,
        training_labels,
        MODEL_FEATURES,
        regularization_c,
    )
    scaler, classifier = _fit_logistic(
        training_rows,
        training_labels,
        MODEL_FEATURES,
        regularization_c,
    )
    coefficients = {
        name: round(float(value), 4)
        for name, value in zip(MODEL_FEATURES, classifier.coef_[0])
    }
    intercept = round(float(classifier.intercept_[0]), 4)

    scored_rows: list[dict] = []
    model_rows = [row for row in rows if str(row.get("id")) not in set(training_activity_ids)]
    model_probabilities: list[float] = []
    if model_rows:
        matrix = [[float(row[name]) for name in MODEL_FEATURES] for row in model_rows]
        model_probabilities = [
            float(row[1])
            for row in classifier.predict_proba(scaler.transform(matrix))
        ]
    model_probability_by_id = {
        str(row.get("id")): probability
        for row, probability in zip(model_rows, model_probabilities)
    }

    for row in rows:
        activity_id = str(row.get("id"))
        source = str(row.get("bike_source") or "")
        bike = str(row.get("bike") or "")
        day = date.fromisoformat(str(row["date"]))
        probabilities = {key: 0.0 for key in config.bikes}
        assigned_by: str
        if source in TRUSTED_SOURCES and config.is_valid(bike):
            probabilities[bike] = 1.0
            assigned_by = source
        elif rose_start is not None and day < rose_start:
            city_bike = _city_bike_for_day(config, day, bike, source)
            probabilities[city_bike] = 1.0
            assigned_by = "availability"
        else:
            p_rose = model_probability_by_id.get(activity_id, 0.5)
            city_bike = _city_bike_for_day(config, day, bike, source)
            probabilities[rose_key] = p_rose
            probabilities[city_bike] = max(0.0, 1.0 - p_rose)
            assigned_by = "model"

        p_rose_total = probabilities.get(rose_key, 0.0)
        p_city_total = sum(
            value for key, value in probabilities.items()
            if _bike_class(config, key) == "city"
        )
        if assigned_by in {"manual", "strava_gear", "availability"}:
            bike_class = _bike_class(config, bike) if assigned_by != "availability" else "city"
            if bike_class == "rose":
                very_sure = "very_sure_rose"
            elif bike_class == "city":
                very_sure = "very_sure_city"
            else:
                very_sure = "unknown"
        elif p_rose_total >= threshold:
            very_sure = "very_sure_rose"
        elif p_city_total >= threshold:
            very_sure = "very_sure_city"
        else:
            very_sure = "unknown"

        normalized = {
            **row,
            "assigned_by": assigned_by,
            "p_city": p_city_total,
            "very_sure_label": very_sure,
        }
        for key, value in probabilities.items():
            normalized[f"p_{key}"] = value
        scored_rows.append(normalized)

    return {
        "threshold": threshold,
        "regularization_c": regularization_c,
        "features": list(MODEL_FEATURES),
        "coefficients": coefficients,
        "intercept": intercept,
        "training_rides": len(training_labels),
        "training_classes": {
            "rose": sum(training_labels),
            "city": len(training_labels) - sum(training_labels),
        },
        "training_ids": training_activity_ids,
        "validation": validation,
        "rows": scored_rows,
        "model_probabilities": model_probability_by_id,
    }


def _soft_totals(rows: list[dict], config: BikeConfig) -> dict:
    totals = {
        bike: {"expected_rides": 0.0, "expected_km": 0.0}
        for bike in config.bikes
    }
    for row in rows:
        distance = float(row.get("distance_km") or 0.0)
        for bike in config.bikes:
            share = float(row.get(f"p_{bike}") or 0.0)
            totals[bike]["expected_rides"] += share
            totals[bike]["expected_km"] += share * distance
    for bucket in totals.values():
        bucket["expected_rides"] = round(bucket["expected_rides"], 3)
        bucket["expected_km"] = round(bucket["expected_km"], 3)
    return totals


def _hard_totals(rows: list[dict], config: BikeConfig) -> dict:
    totals = {
        bike: {"rides": 0, "km": 0.0}
        for bike in [*config.bikes, "unknown"]
    }
    for row in rows:
        bike = str(row.get("bike") or "unknown")
        if bike not in totals:
            totals[bike] = {"rides": 0, "km": 0.0}
        totals[bike]["rides"] += 1
        totals[bike]["km"] += float(row.get("distance_km") or 0.0)
    for bucket in totals.values():
        bucket["km"] = round(bucket["km"], 3)
    return totals


def _very_sure_totals(rows: list[dict]) -> dict:
    totals = {
        "very_sure_rose": {"rides": 0, "km": 0.0},
        "very_sure_city": {"rides": 0, "km": 0.0},
        "unknown": {"rides": 0, "km": 0.0},
    }
    for row in rows:
        label = str(row.get("very_sure_label") or "unknown")
        totals.setdefault(label, {"rides": 0, "km": 0.0})
        totals[label]["rides"] += 1
        totals[label]["km"] += float(row.get("distance_km") or 0.0)
    for bucket in totals.values():
        bucket["km"] = round(bucket["km"], 3)
    return totals


def _threshold_summary(rows: list[dict], thresholds: tuple[float, ...]) -> list[dict]:
    summary = []
    model_rows = [row for row in rows if row.get("assigned_by") == "model"]
    for threshold in thresholds:
        counts = {"very_sure_rose": 0, "very_sure_city": 0, "unknown": 0}
        km = {"very_sure_rose": 0.0, "very_sure_city": 0.0, "unknown": 0.0}
        for row in model_rows:
            p_rose = float(row.get("p_rose") or 0.0)
            p_city = float(row.get("p_city") or 0.0)
            if p_rose >= threshold:
                label = "very_sure_rose"
            elif p_city >= threshold:
                label = "very_sure_city"
            else:
                label = "unknown"
            counts[label] += 1
            km[label] += float(row.get("distance_km") or 0.0)
        summary.append(
            {
                "threshold": threshold,
                "rides": counts,
                "km": {key: round(value, 3) for key, value in km.items()},
            }
        )
    return summary


def score_bike_probabilities(
    rows: list[dict],
    config: BikeConfig,
    *,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    regularization_c: float = MODEL_REGULARIZATION_C,
) -> dict:
    result = _soft_rows(
        rows,
        config,
        threshold=threshold,
        regularization_c=regularization_c,
    )
    result["soft_totals"] = _soft_totals(result["rows"], config)
    result["hard_totals"] = _hard_totals(result["rows"], config)
    result["very_sure_totals"] = _very_sure_totals(result["rows"])
    result["threshold_summary"] = _threshold_summary(
        result["rows"], (0.8, 0.9, 0.95)
    )
    return result


def compute_bike_probabilities(
    root: str | Path,
    year: int = 2026,
    *,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> dict:
    root = Path(root)
    config = load_bikes(root)
    if config.issues:
        raise ValueError("bikes.yaml is invalid:\n" + "\n".join(config.issues))
    rows = extract_ride_features(root, year)
    result = score_bike_probabilities(rows, config, threshold=threshold)
    result["year"] = year
    names = {
        str(activity.get("id")): activity.get("name") or ""
        for activity in load_activities(root, year)
    }
    for row in result["rows"]:
        row["name"] = names.get(str(row.get("id")), "")
    return result


def _fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def _fmt_km(value: float) -> str:
    return f"{value:,.1f}".replace(",", " ")


def render_markdown(result: dict, config: BikeConfig) -> str:
    year = result["year"]
    threshold = result["threshold"]
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    loo = result["validation"]["leave_one_out"]
    grouped = result["validation"]["month_grouped"]
    lines = [
        f"# Probabilistic bike attribution — {year}",
        "",
        f"Generated: {now}",
        "",
        "This report keeps the curated activity `bike` / `bike_source` fields "
        "unchanged and adds fractional expected shares for diagrams and soft "
        "statistics. Manual and Strava-gear labels are treated as certain; rides "
        "before Rose availability are deterministically the sole city bike; all "
        "other post-availability rides (including the provisional BBF outage "
        "rule) are scored by a simple Rose-vs-city logistic model. Each ride's "
        "kilometres are split between bikes in proportion to its probabilities.",
        "",
        "## Method",
        "",
        f"- Features: `{', '.join(result['features'])}` (standardized).",
        f"- Model: L2-regularized logistic regression (C={result['regularization_c']}), "
        "Rose as the positive class.",
        f"- Training labels: **{result['training_rides']}** trusted rides "
        f"(Rose {result['training_classes']['rose']}, city "
        f"{result['training_classes']['city']}); labels before Rose availability "
        "are excluded.",
        f"- Confidence threshold for the very-sure summary/plot: **probabilities ≥ "
        f"{threshold:g}** (manual, Strava-gear and deterministic pre-Rose labels "
        "are always very sure).",
        "",
        "### Validation on trusted labels",
        "",
        markdown_table(
            ["Validation", "n", "Accuracy", "AUC", "Log loss", "Brier"],
            [
                [
                    "Leave-one-out",
                    str(loo["n"]),
                    _fmt_num(loo["accuracy"], 3),
                    _fmt_num(loo["auc"], 3),
                    _fmt_num(loo["log_loss"], 3),
                    _fmt_num(loo["brier"], 3),
                ],
                [
                    "Month-grouped",
                    str(grouped["n"]),
                    _fmt_num(grouped["accuracy"], 3),
                    _fmt_num(grouped["auc"], 3),
                    _fmt_num(grouped["log_loss"], 3),
                    _fmt_num(grouped["brier"], 3),
                ],
            ],
        ),
    ]
    if grouped.get("skipped_months"):
        lines.append(
            "\nMonths skipped in month-grouped validation (training fold lacked "
            f"both classes): {', '.join(grouped['skipped_months'])}."
        )

    lines += ["", "### Standardized coefficients", ""]
    lines.append(
        markdown_table(
            ["Feature", "Coefficient"],
            [[name, _fmt_num(value, 4)] for name, value in result["coefficients"].items()]
            + [["intercept", _fmt_num(result["intercept"], 4)]],
        )
    )

    lines += ["", "## Soft totals (fractional shares)", ""]
    soft_rows = []
    hard_totals = result["hard_totals"]
    for bike in [*config.bikes, "unknown"]:
        hard = hard_totals.get(bike, {"rides": 0, "km": 0.0})
        soft = result["soft_totals"].get(bike)
        soft_rides = _fmt_num(soft["expected_rides"], 2) if soft else "—"
        soft_km = _fmt_km(soft["expected_km"]) if soft else "—"
        soft_rows.append(
            [
                config.bike_name(bike) if bike != "unknown" else "unknown",
                str(hard["rides"]),
                _fmt_km(hard["km"]),
                soft_rides,
                soft_km,
            ]
        )
    soft_rows.append(
        [
            "Total",
            str(sum(b["rides"] for b in hard_totals.values())),
            _fmt_km(sum(b["km"] for b in hard_totals.values())),
            _fmt_num(
                sum(b["expected_rides"] for b in result["soft_totals"].values()),
                2,
            ),
            _fmt_km(
                sum(b["expected_km"] for b in result["soft_totals"].values())
            ),
        ]
    )
    lines.append(
        markdown_table(
            ["Bike", "Hard rides", "Hard km", "Expected rides", "Expected km"],
            soft_rows,
        )
    )

    lines += [
        "",
        f"## Very sure vs unknown (threshold {threshold:g})",
        "",
        "This classification is intended for the second diagram: only rides "
        "that are manually/strava-gear confirmed, deterministic before Rose "
        "availability, or model-predicted with probability at least the "
        "threshold appear as very sure; all remaining modeled rides are counted "
        "as unknown.",
        "",
    ]
    very_rows = []
    labels = [
        ("very_sure_rose", "Very sure Rose"),
        ("very_sure_city", "Very sure city (Rabeneick/BBF)"),
        ("unknown", "Unknown"),
    ]
    for key, label in labels:
        bucket = result["very_sure_totals"].get(key, {"rides": 0, "km": 0.0})
        very_rows.append([label, str(bucket["rides"]), _fmt_km(bucket["km"])])
    lines.append(markdown_table(["Class", "Rides", "km"], very_rows))

    lines += ["", "### Threshold sensitivity (model-scored rides only)", ""]
    lines.append(
        markdown_table(
            ["Threshold", "Very sure Rose rides/km", "Very sure city rides/km", "Unknown rides/km"],
            [
                [
                    f"{item['threshold']:g}",
                    f"{item['rides']['very_sure_rose']} / "
                    f"{_fmt_km(item['km']['very_sure_rose'])} km",
                    f"{item['rides']['very_sure_city']} / "
                    f"{_fmt_km(item['km']['very_sure_city'])} km",
                    f"{item['rides']['unknown']} / "
                    f"{_fmt_km(item['km']['unknown'])} km",
                ]
                for item in result["threshold_summary"]
            ],
        )
    )

    lines += [
        "",
        "## Interpretation and caveats",
        "",
        "- With a small, single-rider, semi-trusted label set the probabilities "
        "are indicative uncertainty weights, not trustworthy per-ride ground "
        "truth. Soft totals are sensitive to features, regularization and the "
        "changing bike-availability periods; compare both validation rows above.",
        "- A high threshold can leave most rides `unknown`. The uncertainty "
        "summary is deliberately conservative rather than forcing every ride "
        "into a bike.",
        "- The curated YAML bike fields and rule/manual workflow remain the "
        "source of truth; regenerate this report after adding labels with "
        "`./rad bike-model --year <year>`.",
        "",
    ]
    return "\n".join(lines)


def write_bike_model(
    root: str | Path,
    year: int = 2026,
    out_dir: str | Path | None = None,
    *,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    write: bool = True,
) -> dict:
    root = Path(root)
    config = load_bikes(root)
    result = compute_bike_probabilities(root, year, threshold=threshold)
    out_dir = Path(out_dir) if out_dir is not None else root / "reports" / "bike-model"
    report_path = out_dir / f"{year}.md"
    csv_path = out_dir / f"{year}.csv"
    if write:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_markdown(result, config), encoding="utf-8")
        columns = list(BIKE_MODEL_CSV_COLUMNS)
        for bike in config.bikes:
            key = f"p_{bike}"
            if key not in columns:
                columns.insert(columns.index("p_city"), key)
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in result["rows"]:
                writer.writerow(
                    {
                        key: (
                            round(row.get(key), 6)
                            if isinstance(row.get(key), float)
                            else row.get(key)
                        )
                        for key in columns
                    }
                )
    result["report_path"] = str(report_path)
    result["csv_path"] = str(csv_path)
    return result
