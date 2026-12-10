"""Fit sector wear from Hadoop aggregates and precompute the planner's chart data."""

from collections import defaultdict
from datetime import datetime
from math import ceil
from statistics import median

import numpy as np

from compound_wear import STEPS, contrasts, train
from forecast_plans import plan_laps


SECTORS = ("s1", "s2", "s3")
MIN_RACES = 3
MIN_SAMPLES = 30
MAX_YOUNG_AGE = 4
HOLDOUT_RACES = 4
PRACTICE_WEIGHT = 0.10
MAX_LOCAL_WEIGHT = 0.35
MAX_LOCAL_SHIFT = 0.006


def sector_rows(metrics, nominations, eligible):
    datasets = {sector: [] for sector in SECTORS}
    for row in metrics:
        sid = row["session_id"]
        if row["metric_type"] != "strategy_sector" or sid not in eligible or sid not in nominations or row["compound"] not in STEPS:
            continue
        code = nominations[sid][STEPS.index(row["compound"])]
        for sector, sample in row["sectors"].items():
            if sample["n"]:
                datasets[sector].append({
                    "session_id": sid, "team_id": row["team_id"], "phase": row["phase"],
                    "code": code, "age": row["age"], "median_s": sample["median_s"], "n": sample["n"],
                })
    return datasets


def determine_support(samples):
    compounds = defaultdict(list)
    for row in samples:
        compounds[row["code"]].append(row)
    coverage = {}
    for code, rows in compounds.items():
        ages = [row["age"] for row in rows]
        races = len({row["session_id"] for row in rows})
        count = sum(row["n"] for row in rows)
        max_age = int(np.quantile(ages, 0.95))
        coverage[code] = {"races": races, "samples": count, "youngest_age": min(ages), "max_age": max_age,
                          "supported": races >= MIN_RACES and count >= MIN_SAMPLES and min(ages) <= MAX_YOUNG_AGE}
    return coverage


def practice_rows(weekend, nominations, dates, target, cutoff):
    sectors = {sector: [] for sector in SECTORS}
    for session in weekend:
        sid = session["race_id"]
        end = session.get("scheduled_end_utc")
        if sid not in dates or sid not in nominations or not session["session_type"].startswith("Practice ") or not end:
            continue
        end = datetime.fromisoformat(end)
        if end >= cutoff or end >= dates[sid]:
            continue
        for driver in session["drivers"]:
            runs = defaultdict(list)
            for lap in driver.get("practice_sector_wear", []):
                code = nominations[sid][STEPS.index(lap["compound"])]
                for sector, sample in lap["sectors"].items():
                    runs[sector, lap["stint"], code].append({
                        "session_id": session["session_id"], "race_id": sid, "team_id": driver["driver_number"],
                        "phase": lap["stint"], "code": code, "age": lap["age"], **sample,
                        "session_type": session["session_type"], "target": sid == target,
                    })
            for (sector, _, _), run in runs.items():
                ages = {row["age"] for row in run}
                if len(ages) >= 3 and max(ages) - min(ages) >= 3:
                    sectors[sector].extend(run)
    return sectors


def fit_practice_wear(samples, earlier_practice, local_practice):
    base = train(samples + [{**row, "n": row["n"] * PRACTICE_WEIGHT} for row in earlier_practice], "Linear wear")
    shifts = {}
    by_code = defaultdict(list)
    for row in local_practice:
        by_code[row["code"]].append(row)
    for code, rows in by_code.items():
        runs = {(row["session_id"], row["team_id"], row["phase"]) for row in rows}
        count = sum(row["n"] for row in rows)
        if len(runs) < 3 or len({row["team_id"] for row in rows}) < 2 or count < 12:
            continue
        age, weights = contrasts(rows, [row["age"] for row in rows])
        pace, _ = contrasts(rows, [row["median_s"] for row in rows])
        slope = float(np.dot(weights * age, pace) / np.dot(weights, age * age))
        fresh, second = base([{"code": code, "age": 1}, {"code": code, "age": 2}])
        rate = float(second - fresh)
        weight = min(MAX_LOCAL_WEIGHT, count / (count + 60))
        shift = max(-rate, float(np.clip(weight * (slope - rate), -MAX_LOCAL_SHIFT, MAX_LOCAL_SHIFT)))
        shifts[code] = {"samples": count, "runs": len(runs), "shift_s_per_age_lap": round(shift, 5),
                        "sessions": sorted({row["session_type"] for row in rows})}

    def predict(rows):
        return base(rows) + np.asarray([
            shifts.get(row["code"], {}).get("shift_s_per_age_lap", 0.0) * (row["age"] - 1) for row in rows
        ])

    return predict, shifts


def validate_sector(samples, dates, practice, *, holdout_races=HOLDOUT_RACES, audit_team=None):
    by_race = defaultdict(list)
    for row in samples:
        by_race[row["session_id"]].append(row)
    ordered = sorted(by_race, key=dates.__getitem__)
    folds = []
    for sid in ordered if holdout_races is None else ordered[-holdout_races:]:
        earlier = [row for row in samples if dates[row["session_id"]] < dates[sid]]
        supported = {code for code, item in determine_support(earlier).items() if item["supported"]}
        held = [row for row in by_race[sid] if row["code"] in supported]
        # Single-row groups have no within-phase contrast to predict.
        matched_groups = defaultdict(list)
        for row in held:
            matched_groups[row["team_id"], row["phase"]].append(row)
        held = [row for group in matched_groups.values() if len(group) > 1 for row in group]
        if not held:
            continue
        race_only = train(earlier, "Linear wear")
        earlier_practice = [row for row in practice if dates[row["race_id"]] < dates[sid]]
        local_practice = [row for row in practice if row["race_id"] == sid]
        predict, _ = fit_practice_wear(earlier, earlier_practice, local_practice)
        history, _ = contrasts(earlier, [row["median_s"] for row in earlier])
        by_code = defaultdict(list)
        for row, residual in zip(earlier, history):
            by_code[row["code"]].append(float(residual))
        anchors = {code: median(values) for code, values in by_code.items()}
        truth, weights = contrasts(held, [row["median_s"] for row in held])
        model, _ = contrasts(held, predict(held))
        original, _ = contrasts(held, race_only(held))
        baseline, _ = contrasts(held, [anchors[row["code"]] for row in held])
        errors = {"model_mae_s": abs(model - truth), "race_only_mae_s": abs(original - truth),
                  "baseline_mae_s": abs(baseline - truth)}
        fold = {"race": sid, "cutoff_utc": dates[sid].isoformat(), "n": int(weights.sum()),
                **{name: float(np.average(error, weights=weights)) for name, error in errors.items()}}
        if audit_team:
            team = np.asarray([row["team_id"] == audit_team for row in held], dtype=bool)
            if team.any():
                fold["team"] = {"n": int(weights[team].sum()), **{
                    name: float(np.average(error[team], weights=weights[team])) for name, error in errors.items()
                }}
            fold["practice"] = {"earlier_timings": sum(row["n"] for row in earlier_practice),
                                "local_timings": sum(row["n"] for row in local_practice)}
            fold["training_races"] = len({row["session_id"] for row in earlier})
        folds.append(fold)
    total = sum(fold["n"] for fold in folds)
    return {"folds": folds, "samples": total, **{
        name: round(sum(fold["n"] * fold[name] for fold in folds) / total, 4) if total else None
        for name in ("model_mae_s", "race_only_mae_s", "baseline_mae_s")
    }}


def plan_curve(plan, distance, allocation, losses):
    return [{"lap": lap, "tyre": tyre, "age": age, "loss_s": [
        losses[sector].get(allocation[tyre], {}).get(age) for sector in SECTORS
    ]} for lap, tyre, age in plan_laps(plan, distance)]


def attach_curves(planner, event, metrics, sessions, nominations, weekend):
    cutoff = datetime.fromisoformat(planner["training_cutoff_utc"])
    dates = {row["session_id"]: datetime.fromisoformat(row["scheduled_start_utc"]) for row in sessions
             if row["session_type"] == "Race" and row["session_id"] != event["session_id"]}
    eligible = {sid for sid, start in dates.items() if start < cutoff}
    datasets = sector_rows(metrics, nominations, eligible)
    race_day_cutoff = datetime.fromisoformat(planner["race_day_cutoff_utc"])
    practice = practice_rows(
        weekend, {**nominations, event["session_id"]: [event["allocation"][key] for key in STEPS]},
        {**{sid: dates[sid] for sid in eligible}, event["session_id"]: datetime.fromisoformat(event["scheduled_start_utc"])},
        event["session_id"], race_day_cutoff,
    )
    losses, practice_losses, audits = {}, {}, {}
    peak = 0.0
    for sector, samples in datasets.items():
        coverage = determine_support(samples)
        earlier_practice = [row for row in practice[sector] if not row["target"]]
        local_practice = [row for row in practice[sector] if row["target"]]
        audits[sector] = {"coverage": coverage, "validation": validate_sector(samples, dates, earlier_practice),
                          "training_races": sorted({row["session_id"] for row in samples}),
                          "training_samples": sum(row["n"] for row in samples),
                          "historical_practice": {"weekends": len({row["race_id"] for row in earlier_practice}),
                                                  "sessions": len({row["session_id"] for row in earlier_practice}),
                                                  "samples": sum(row["n"] for row in earlier_practice)},
                          "target_practice": {"sessions": sorted({row["session_type"] for row in local_practice}),
                                              "samples": sum(row["n"] for row in local_practice),
                                              "adjustments": {}}}
        losses[sector], practice_losses[sector] = {}, {}
        if not samples:
            continue
        race_only = train(samples, "Linear wear")
        predict, shifts = fit_practice_wear(samples, earlier_practice, local_practice)
        audits[sector]["target_practice"]["adjustments"] = shifts
        scores = audits[sector]["validation"]
        use_practice = scores["samples"] > 0 and scores["model_mae_s"] < scores["race_only_mae_s"]
        audits[sector]["default_uses_practice"] = use_practice
        for code, support in coverage.items():
            if not support["supported"] or code not in event["allocation"].values():
                continue
            ages = [{"age": age, "code": code} for age in range(1, support["max_age"] + 1)]
            for output, fit in ((losses, predict if use_practice else race_only), (practice_losses, predict)):
                forecast = fit(ages)
                relative = [round(float(value - forecast[0]), 4) for value in forecast]
                output[sector][code] = dict(enumerate(relative, 1))
                peak = max(peak, max(relative))
    if not any(losses.values()):
        return {"available": False, "reason": "No supported strategy-sector samples in the Hadoop reducer output.",
                "sectors": audits}

    for branch in planner["branches"].values():
        for case, plans in [(branch, branch["base"]), *((case, case["plans"]) for case in branch["scenarios"].values())]:
            if plans:
                for key, values in (("sector_curves", losses), ("practice_sector_curves", practice_losses)):
                    case[key] = {code: plan_curve(plan, event["race_laps"], event["allocation"], values)
                                 for code, plan in plans.items()}
    return {
        "available": True, "axis_max_s": max(0.1, ceil(peak * 10) / 10),
        "method": "Sector wear from matched historical race groups and within-stint practice, relative to modeled age one. Target practice can adjust each compound and sector separately.",
        "baseline": "Historical median residual by physical compound, without tyre age. Both methods use within-group centered sector pace.",
        "practice_method": "Historical practice timings carry 10% of race timing weight. Target practice compares tyre ages within the same driver and stint. The local blend is capped at 35% and its slope change at 0.006 s per sector per lap of tyre age. The default uses practice in a sector only when it lowers held-out race error.",
        "practice_comparison": True,
        "support": {"min_races": MIN_RACES, "min_samples": MIN_SAMPLES, "youngest_age_at_most": MAX_YOUNG_AGE,
                    "max_age_percentile": 95},
        "absolute_reason": "Absolute sector times are unavailable. The fit removes venue and race-phase pace and estimates wear only.",
        "scenario_reason": "Curves follow the revised dry tyre plan. Flag time, pit loss and traffic stay at race or lap level.",
        "sectors": audits,
    }
