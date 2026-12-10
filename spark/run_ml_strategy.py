"""Build an experimental dry strategy report from Hadoop Streaming reducer output."""

import argparse
from collections import defaultdict
from datetime import datetime
import gzip
from itertools import product
import json
from pathlib import Path
from statistics import median

import numpy as np
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
)
from sklearn.feature_extraction import DictVectorizer

from build_strategy_forecast import practice_effects
from compound_wear import race_day_fit
from forecast_pace import DRY, pace_rows
from forecast_plans import MIN_STINT, allocate, candidates, summarize, traffic_profile


def records(path):
    reader = gzip.open if path.suffix == ".gz" else Path.open
    with reader(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def pace_features(row):
    return {
        "compound": row["compound"],
        "age": row["age"],
        "progress": row["progress"],
        "team": row["team_id"],
        "circuit": str(row["circuit"]),
    }


def opening_features(team, circuit, season, grid):
    return {
        "team": team,
        "circuit": str(circuit),
        "season": season,
        "grid": grid if isinstance(grid, (int, float)) and grid > 0 else np.nan,
    }


def fit_pace(training, season):
    encoder = DictVectorizer(sparse=False)
    matrix = encoder.fit_transform([pace_features(row) for row in training])
    weights = [row["n"] * (4 if row["season"] == season else 1) for row in training]
    model = HistGradientBoostingRegressor(
        max_iter=80,
        max_leaf_nodes=23,
        min_samples_leaf=75,
        l2_regularization=5,
        early_stopping=False,
        random_state=17,
    )
    model.fit(matrix, [row["relative"] for row in training], sample_weight=weights)
    return lambda rows: model.predict(
        encoder.transform([pace_features(row) for row in rows])
    )


def fit_opening(metrics, sessions, entrants, season):
    opening = [
        row
        for row in metrics
        if row["metric_type"] == "strategy_start" and row["entrant_id"] in entrants
    ]
    if {row["compound"] for row in opening} != set(DRY):
        raise ValueError(
            "Rebuild Hadoop pace output with strategy_start rows covering all three slicks"
        )
    features = [
        opening_features(
            row["team_id"],
            sessions[row["session_id"]]["fastf1_circuit_key"],
            sessions[row["session_id"]]["season"],
            entrants[row["entrant_id"]].get("grid_position"),
        )
        for row in opening
    ]
    encoder = DictVectorizer(sparse=False)
    model = HistGradientBoostingClassifier(
        max_iter=80,
        max_leaf_nodes=15,
        min_samples_leaf=25,
        l2_regularization=5,
        early_stopping=False,
        random_state=17,
    )
    weights = [
        4 if sessions[row["session_id"]]["season"] == season else 1 for row in opening
    ]
    model.fit(
        encoder.fit_transform(features),
        [row["compound"] for row in opening],
        sample_weight=weights,
    )

    def probabilities(features, allowed):
        distribution = model.predict_proba(encoder.transform([features]))[0]
        selected = {
            tyre: float(value)
            for tyre, value in zip(model.classes_, distribution)
            if tyre in allowed
        }
        total = sum(selected.values())
        return {
            tyre: value / total
            for tyre, value in sorted(selected.items(), key=lambda item: -item[1])
        }

    return probabilities, len(opening)


def scenario(plans, lap, discount):
    return sorted(
        (
            {**plan, "seconds": plan["seconds"] - discount * (lap in plan["stops"])}
            for plan in plans
        ),
        key=lambda plan: (plan["seconds"], plan["stops"], plan["tyres"]),
    )


def pair_reports(options, codes):
    pair = allocate(*(options[code] for code in codes))
    if not pair:
        raise ValueError("No legal pair of plans with distinct pit laps")
    return {
        code: summarize(pair[index], options[code], pair[1 - index])
        for index, code in enumerate(codes)
    }


def forecast(
    event,
    session_rows,
    metric_rows,
    stint_rows,
    entrant_rows,
    weekend,
    *,
    neutralized_lap=None,
    neutralized_loss=None,
    opening_override=None,
    nominations=None,
):
    start = datetime.fromisoformat(event["scheduled_start_utc"])
    cutoff = datetime.fromisoformat(event["cutoff_utc"])
    training_cutoff = datetime.fromisoformat(
        event.get("training_cutoff_utc", event["cutoff_utc"])
    )
    if not training_cutoff <= cutoff < start or any(
        datetime.fromisoformat(value) >= cutoff
        for value in event["evidence_utc"].values()
    ):
        raise ValueError(
            "The training cutoff and published evidence must precede the race"
        )
    season, circuit, distance = start.year, event["circuit"], event["race_laps"]
    pit_loss = event["green_pit_loss_s"]
    if not np.isfinite(pit_loss) or pit_loss <= 0:
        raise ValueError("A positive, dated green-flag pit loss is required")
    sessions = {
        row["session_id"]: row
        for row in session_rows
        if row["session_type"] == "Race"
        and row["session_id"] != event["session_id"]
        and datetime.fromisoformat(row["scheduled_start_utc"]) < training_cutoff
    }
    venue = {
        sid for sid, row in sessions.items() if row["fastf1_circuit_key"] == circuit
    }
    metrics = [row for row in metric_rows if row["session_id"] in sessions]
    grouped, centers = pace_rows(metrics, sessions)
    if not venue.intersection(centers):
        raise ValueError(
            "Cannot anchor absolute pace without historical clean-lap summaries for the venue"
        )
    training = [row for race in grouped.values() for row in race]
    entrants = {
        row["entrant_id"]: row for row in entrant_rows if row["session_id"] in sessions
    }
    opening_predict, opening_rows = fit_opening(metrics, sessions, entrants, season)

    current = {sid for sid, row in sessions.items() if row["season"] == season}
    supported_sessions = venue | current
    lengths = defaultdict(list)
    for row in stint_rows:
        if (
            row["session_id"] in supported_sessions
            and row["compound"] in event["allocation"]
            and row["eligible_lap_count"] >= 3
        ):
            lengths[row["compound"]].append(row["laps_completed"])
    caps = {
        tyre: int(np.quantile(values, 0.95))
        for tyre, values in lengths.items()
        if len(values) >= 5
    }
    reference = median(centers[sid] for sid in venue if sid in centers)
    model_name = "Histogram gradient boosting"
    if nominations is None:
        predict = fit_pace(training, season)
    else:
        predict, caps, training = race_day_fit(
            metrics, nominations, event["allocation"]
        )
        reference = 0.0
        model_name = "Physical-compound linear wear"
    traffic = traffic_profile(metrics, venue, pit_loss)
    prior_grid = {
        (row["session_id"], row["driver_number"]): row.get("grid_position")
        for row in entrants.values()
    }
    codes = sorted(
        event["drivers"],
        key=lambda code: (
            event["drivers"][code]["grid"]
            if isinstance(event["drivers"][code]["grid"], int)
            else 99,
            code,
        ),
    )
    if len(codes) != 2:
        raise ValueError("Expected the two Red Bull race-day entries")

    options, traffic_options, cards, alternatives = {}, {}, {}, {}
    for code in codes:
        driver = event["drivers"][code]
        grid = driver["grid"]
        band = next(
            (
                band
                for band in (range(1, 6), range(6, 13), range(13, 40))
                if grid in band
            ),
            None,
        )
        profile = {
            **traffic,
            **(
                traffic_profile(metrics, venue, pit_loss, prior_grid, band)
                if band
                else {}
            ),
        }
        practice = practice_effects(
            weekend, code, event["session_id"], cutoff, predict, "red_bull", circuit
        )
        plans = candidates(
            predict,
            reference,
            "red_bull",
            circuit,
            distance,
            caps,
            pit_loss,
            {},
            practice["adjustments_s_per_lap"],
            inventory=driver["fresh"],
            mandatory=event["mandatory_race_compounds"],
        )
        if not plans:
            raise ValueError(f"No supported fresh-set sequence for {code}")
        by_opening = defaultdict(list)
        for plan in plans:
            by_opening[plan["tyres"][0]].append(plan)
        alternatives[code] = by_opening
        probabilities = opening_predict(
            opening_features("red_bull", circuit, season, grid),
            {plan["tyres"][0] for plan in plans},
        )
        opening = (
            opening_override[code] if opening_override else next(iter(probabilities))
        )
        options[code] = [plan for plan in plans if plan["tyres"][0] == opening]
        traffic_options[code] = sorted(
            (
                {
                    **plan,
                    "seconds": plan["seconds"]
                    + 2 * sum(profile.get(lap, 0) for lap in plan["stops"]),
                }
                for plan in options[code]
            ),
            key=lambda plan: (plan["seconds"], plan["stops"], plan["tyres"]),
        )
        cards[code] = {
            "grid": grid,
            "opening_probabilities": probabilities,
            "selected_opening": opening,
            "practice": practice,
            "traffic_laps_supported": len(profile),
        }
    opening_scenarios = []
    for first, second in product(*(alternatives[code] for code in codes)):
        branches = dict(zip(codes, (first, second)))
        selected = {code: alternatives[code][tyre] for code, tyre in branches.items()}
        pair = allocate(*(selected[code] for code in codes))
        if pair:
            opening_scenarios.append(
                {
                    "opening": branches,
                    "plans": {
                        code: summarize(pair[index], selected[code], pair[1 - index])
                        for index, code in enumerate(codes)
                    },
                }
            )
    report = {
        "session_id": event["session_id"],
        "training_cutoff_utc": training_cutoff.isoformat(),
        "race_day_cutoff_utc": cutoff.isoformat(),
        "model": model_name,
        "score_units": "Seconds relative to common race-phase pace"
        if nominations
        else "Modeled seconds",
        "training_races": sorted({row["session_id"] for row in training}),
        "clean_training_laps": sum(row["n"] for row in training),
        "opening_training_rows": opening_rows,
        "stint_caps": caps,
        "allocation": event["allocation"],
        "observed_grid": {code: event["drivers"][code]["grid"] for code in codes},
        "drivers": cards,
        "opening_override": opening_override,
        "sources": event["sources"],
        "scenario_limits": [
            "Dry running",
            "Fresh sets",
            "No observed rival starting tyres",
            "Historical compound labels are relative",
            "No red-flag restart model",
        ],
        "green_pit_loss_s": pit_loss,
        "clean_air": pair_reports(options, codes),
        "historical_traffic": pair_reports(traffic_options, codes),
        "clean_air_opening_scenarios": opening_scenarios,
    }
    if neutralized_lap is not None:
        if (
            not MIN_STINT <= neutralized_lap <= distance - MIN_STINT
            or not 0 < neutralized_loss < pit_loss
        ):
            raise ValueError(
                "Provide a feasible scenario lap and a positive pit loss below the green-flag loss"
            )
        report["neutralized_stop"] = {
            "lap": neutralized_lap,
            "pit_loss_s": neutralized_loss,
            "plans": pair_reports(
                {
                    code: scenario(
                        options[code], neutralized_lap, pit_loss - neutralized_loss
                    )
                    for code in codes
                },
                codes,
            ),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--archive", type=Path, default=Path("data/hadoop_ready"))
    parser.add_argument("--pace", type=Path, required=True)
    parser.add_argument("--stints", type=Path, required=True)
    parser.add_argument(
        "--weekend", type=Path, default=Path("dashboard/data/published/weekend_briefing.js")
    )
    parser.add_argument("--neutralized-lap", type=int)
    parser.add_argument("--neutralized-loss", type=float)
    parser.add_argument(
        "--nominations", type=Path, help="Enable the physical-compound wear model"
    )
    parser.add_argument(
        "--opening",
        nargs=2,
        metavar="DRIVER=TYRE",
        help="Evaluate a pair of explicitly chosen opening tyres",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (args.neutralized_lap is None) != (args.neutralized_loss is None):
        parser.error("Provide both neutralized-lap and neutralized-loss for a scenario")
    event = json.loads(args.event.read_text())
    openings = (
        dict(item.split("=", 1) for item in args.opening) if args.opening else None
    )
    if openings and (
        set(openings) != set(event["drivers"])
        or any(tyre not in DRY for tyre in openings.values())
    ):
        parser.error("Supply one slick compound for each of the target drivers")
    weekend = json.loads(
        args.weekend.read_text().split(" = ", 1)[1].strip().removesuffix(";")
    )
    report = forecast(
        event,
        records(args.archive / "sessions.jsonl"),
        records(args.pace),
        records(args.stints),
        records(args.archive / "entrants.jsonl"),
        [row for batch in weekend.values() for row in batch],
        neutralized_lap=args.neutralized_lap,
        neutralized_loss=args.neutralized_loss,
        opening_override=openings,
        nominations=json.loads(args.nominations.read_text())["hard_medium_soft"]
        if args.nominations
        else None,
    )
    report["data_inputs"] = {
        "pace": str(args.pace),
        "stints": str(args.stints),
        "weekend": str(args.weekend),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
