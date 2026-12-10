"""Fit physical-compound pace differences from Hadoop's matched race-phase groups."""

from collections import defaultdict

import numpy as np
from scipy.optimize import lsq_linear
from sklearn.ensemble import HistGradientBoostingRegressor

CODES = ("C1", "C2", "C3", "C4", "C5")
STEPS = ("HARD", "MEDIUM", "SOFT")
KNOT = 18


def physical_rows(metrics, nominations):
    """Keep age buckets whose session has a verified compound nomination."""
    output = []
    for row in metrics:
        allocation = nominations.get(row["session_id"])
        if (
            allocation
            and row["metric_type"] == "strategy_pace"
            and row["compound"] in STEPS
        ):
            output.append(
                {
                    **row,
                    "code": allocation[STEPS.index(row["compound"])],
                    "phase": int((row["race_lap"] - 1) // 5),
                }
            )
    return output


def contrasts(rows, values):
    """Remove same-team, same-race and same-five-lap-block mean pace."""
    indexes = defaultdict(list)
    for index, row in enumerate(rows):
        indexes[row["session_id"], row["team_id"], row["phase"]].append(index)
    centered = np.asarray(values, dtype=float).copy()
    weights = np.asarray([row["n"] for row in rows], dtype=float)
    for group in indexes.values():
        centered[group] -= np.average(centered[group], axis=0, weights=weights[group])
    return centered, weights


def design(rows, late):
    age = np.asarray([row["age"] for row in rows])
    mask = np.asarray([row["code"] for row in rows])[:, None] == CODES
    parts = [mask, mask * age[:, None] / 10]
    if late:
        parts.append(mask * np.maximum(age - KNOT, 0)[:, None] / 10)
    return np.column_stack(parts)


def train(rows, method):
    target, weights = contrasts(rows, [row["median_s"] for row in rows])
    if method == "Tree":

        def features(items):
            return np.asarray([(CODES.index(row["code"]), row["age"]) for row in items])

        model = HistGradientBoostingRegressor(
            max_iter=60,
            max_leaf_nodes=15,
            min_samples_leaf=45,
            l2_regularization=5,
            early_stopping=False,
            random_state=17,
        )
        model.fit(features(rows), target, sample_weight=weights)
        return lambda samples: model.predict(features(samples))

    late = method == "Piecewise wear"
    matrix, _ = contrasts(rows, design(rows, late))
    penalty = np.sqrt(12) * np.eye(matrix.shape[1])
    low = np.r_[np.full(len(CODES), -np.inf), np.zeros(matrix.shape[1] - len(CODES))]
    root_weight = np.sqrt(weights)
    result = lsq_linear(
        np.vstack([matrix * root_weight[:, None], penalty]),
        np.r_[target * root_weight, np.zeros(matrix.shape[1])],
        bounds=(low, np.inf),
    )
    if not result.success:
        raise ValueError("Compound-wear fit failed to converge")
    return lambda samples: design(samples, late) @ result.x


def score(rows, predict):
    truth, weights = contrasts(rows, [row["median_s"] for row in rows])
    forecast, _ = contrasts(rows, predict(rows))
    return float(np.average(np.abs(forecast - truth), weights=weights))


def race_day_fit(metrics, nominations, allocation, method="Linear wear"):
    training = physical_rows(metrics, nominations)
    if not training:
        raise ValueError("No Hadoop pace rows match the verified physical nominations")
    predict = train(training, method)
    caps = {}
    for tyre, code in allocation.items():
        ages = [row["age"] for row in training if row["code"] == code]
        if not ages:
            raise ValueError(f"No historical age coverage for {code}")
        caps[tyre] = int(np.quantile(ages, 0.95))

    def forecast(samples):
        return predict(
            [{**row, "code": allocation[row["compound"]]} for row in samples]
        )

    return forecast, caps, training
