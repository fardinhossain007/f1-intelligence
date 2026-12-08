"""Count-weighted relative pace models for chronological forecast validation."""

from collections import defaultdict
from math import isfinite
from statistics import mean

import numpy as np


DRY = ("SOFT", "MEDIUM", "HARD")
SEASON_WEIGHTS = (2, 4, 8)
RIDGE_ALPHA = 30


def weighted_median(values, counts):
    values, counts = np.asarray(values), np.asarray(counts)
    order = np.argsort(values, kind="stable")
    cumulative = np.cumsum(counts[order])
    middle = np.searchsorted(cumulative, cumulative[-1] / 2)
    right = min(middle + 1, len(order) - 1)
    return float((values[order[middle]] + values[order[right]]) / 2
                 if cumulative[middle] == cumulative[-1] / 2 else values[order[middle]])


def pace_rows(metrics, sessions):
    grouped = defaultdict(list)
    for row in metrics:
        session = sessions.get(row["session_id"])
        if (session and row["metric_type"] == "strategy_pace" and row["compound"] in DRY
                and row["n"] > 0 and row["age"] > 0 and isfinite(row["median_s"]) and session["race_laps"]):
            grouped[row["session_id"]].append({
                **row, "season": session["season"], "circuit": session["fastf1_circuit_key"],
                "progress": min(1.0, row["race_lap"] / session["race_laps"]),
            })
    centers = {}
    for sid, rows in grouped.items():
        centers[sid] = weighted_median([r["median_s"] for r in rows], [r["n"] for r in rows])
        for row in rows:
            row["relative"] = row["median_s"] - centers[sid]
    return grouped, centers


def median_bin(row):
    return row["compound"], min(int(row["age"] // 8), 5), min(int(row["progress"] * 4), 3)


def fit(rows, method, factor, season):
    counts = np.asarray([r["n"] * (factor if r["season"] == season else 1) for r in rows])
    y = np.asarray([r["relative"] for r in rows])
    if method == "median":
        cells, compounds = defaultdict(list), defaultdict(list)
        for index, row in enumerate(rows):
            cells[median_bin(row)].append(index)
            compounds[row["compound"]].append(index)
        bins = {key: weighted_median(y[index], counts[index]) for key, index in cells.items()}
        fallback = {key: weighted_median(y[index], counts[index]) for key, index in compounds.items()}
        return lambda sample: np.asarray([bins.get(median_bin(row), fallback[row["compound"]]) for row in sample])

    circuits = sorted({row["circuit"] for row in rows})
    teams = sorted({row["team_id"] for row in rows})
    def design(sample):
        age = np.asarray([row["age"] for row in sample]) / 10
        compound = np.asarray([row["compound"] for row in sample])
        masks = [compound == tyre for tyre in DRY]
        return np.column_stack([
            [row["progress"] for row in sample], *masks,
            *(age * mask for mask in masks), *(np.maximum(age - 1.8, 0) * mask for mask in masks),
            *([row["circuit"] == circuit for row in sample] for circuit in circuits),
            *([row["team_id"] == team for row in sample] for team in teams),
        ]).astype(float)

    x = design(rows)
    x_mean = np.average(x, axis=0, weights=counts)
    y_mean = float(np.average(y, weights=counts))
    xc = x - x_mean
    weighted = xc * counts[:, None]
    coefficients = np.linalg.solve(xc.T @ weighted + RIDGE_ALPHA * np.eye(x.shape[1]), weighted.T @ (y - y_mean))
    return lambda sample: y_mean + (design(sample) - x_mean) @ coefficients


def validate(sessions, grouped, season):
    chronological = sorted(grouped, key=lambda sid: sessions[sid]["scheduled_start_utc"])
    folds = [sid for index, sid in enumerate(chronological) if index
             and sessions[sid]["season"] == season and sessions[chronological[index - 1]]["season"] == season
             and sum(row["n"] for row in grouped[sid]) >= 200][-5:]
    development = folds[:-1] if len(folds) >= 2 else []
    check = folds[-1] if len(folds) >= 2 else None
    scores = []
    for sid in [*development, *([check] if check else [])]:
        holdout = grouped[sid]
        cutoff = sessions[sid]["scheduled_start_utc"]
        training = [row for other in chronological if sessions[other]["scheduled_start_utc"] < cutoff for row in grouped[other]]
        truth = np.asarray([row["relative"] for row in holdout])
        counts = [row["n"] for row in holdout]
        for method in ("median", "ridge"):
            for factor in SEASON_WEIGHTS:
                predicted = fit(training, method, factor, season)(holdout)
                scores.append({"race": sid, "method": method, "weight": factor, "sample_laps": sum(counts),
                               "relative_mae_s": float(np.average(np.abs(predicted - truth), weights=counts))})
    candidate = { (method, factor): mean(row["relative_mae_s"] for row in scores
                                        if row["race"] in development and (row["method"], row["weight"]) == (method, factor))
                  for method in ("median", "ridge") for factor in SEASON_WEIGHTS} if development else {}
    winner = min(candidate, key=candidate.get) if candidate else ("median", 4)
    return winner, {
        "development_races": development, "check_race": check, "scores": scores,
        "selection": "lowest equal-race average count-weighted relative MAE" if development
        else "median with provisional 4× weight, insufficient chronological folds",
        "selected_method": winner[0], "selected_weight": winner[1],
        "ridge_alpha": RIDGE_ALPHA,
    }
