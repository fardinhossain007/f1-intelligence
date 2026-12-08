#!/usr/bin/env python3
"""Apache Spark job for F1 Strategy Replay & tire-degradation modeling.

Runs with PySpark when available (`spark-submit spark/strategy_replay.py`),
or with `--local-fallback` using Python stdlib on machines without Spark.
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from itertools import product
from math import ceil, isfinite
import json
from pathlib import Path
from statistics import median


DRY_COMPOUNDS = {"SOFT", "MEDIUM", "HARD"}
MIN_STINT_LAPS = 8
CANDIDATE_SEQUENCES = (
    ("SOFT", "HARD", "HARD"),
    ("MEDIUM", "HARD", "HARD"),
    ("SOFT", "MEDIUM", "HARD"),
    ("MEDIUM", "HARD"),
    ("SOFT", "HARD"),
)


def fit_linear_deg(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Fit a linear pace curve with a nonnegative slope capped at 0.25 s/lap."""
    mean_age = sum(age for age, _ in points) / len(points)
    mean_time = sum(time for _, time in points) / len(points)
    variance = sum((age - mean_age) ** 2 for age, _ in points)
    covariance = sum((age - mean_age) * (time - mean_time) for age, time in points)
    slope = max(0.0, min(0.25, covariance / variance)) if variance else 0.0
    return mean_time - slope * mean_age, slope


def simulate_plan(compounds, race_laps, models, max_age, pit_loss_s):
    """Search feasible stint lengths and show stop windows within 1 s of the best split."""
    candidates = []
    for earlier_lengths in product(*(range(MIN_STINT_LAPS, max_age[c] + 1) for c in compounds[:-1])):
        last_length = race_laps - sum(earlier_lengths)
        if not MIN_STINT_LAPS <= last_length <= max_age[compounds[-1]]:
            continue
        lengths = (*earlier_lengths, last_length)
        elapsed = pit_loss_s * (len(compounds) - 1)
        for compound, length in zip(compounds, lengths):
            intercept, slope = models[compound]
            elapsed += intercept * length + slope * length * (length + 1) / 2
        pit_laps = tuple(sum(lengths[:i]) for i in range(1, len(lengths)))
        candidates.append((elapsed, pit_laps))

    if not candidates:
        return None

    best_time, best_pits = min(candidates)
    near_best = [pits for elapsed, pits in candidates if elapsed <= best_time + 1.0]
    windows = []
    for stop in zip(*near_best):
        first, last = min(stop), max(stop)
        windows.append(f"L{first}" if first == last else f"L{first}–L{last}")
    return {
        "compounds": compounds,
        "sequence": " → ".join(compounds),
        "stops": len(best_pits),
        "pit_laps": best_pits,
        "pit_window": ", ".join(windows),
        "modeled_time_s": round(best_time, 1),
    }


def session_time(session):
    return datetime.fromisoformat(session["scheduled_start_utc"])


def race_weather(conditions, session, laps):
    start = session.get("actual_start_session_s")
    end = max((lap["lap_end_s"] for lap in laps if lap["lap_end_s"] is not None), default=None)
    return [
        row for row in conditions
        if row["kind"] == "weather" and start is not None and end is not None
        and start <= row["time_s"] <= end
    ]


def fit_history(history, laps_by_session, conditions_by_session):
    relative_points = defaultdict(list)
    baselines = []
    temperatures = []
    for session in history:
        sid = session["session_id"]
        laps = laps_by_session.get(sid, [])
        clean = [
            lap for lap in laps if lap["clean_lap"] and lap["compound"] in DRY_COMPOUNDS
            and lap["lap_time_s"] is not None and lap["tire_age_laps"] is not None
        ]
        if not clean:
            continue
        baseline = median(lap["lap_time_s"] for lap in clean)
        baselines.append(baseline)
        for lap in clean:
            relative_points[lap["compound"]].append(
                (lap["tire_age_laps"], lap["lap_time_s"] - baseline)
            )
        temperatures.extend(
            row["track_temp_c"] for row in race_weather(conditions_by_session.get(sid, []), session, laps)
            if row["track_temp_c"] is not None and not row["rainfall"]
        )

    models, max_age, sample_counts = {}, {}, {}
    for compound, points in sorted(relative_points.items()):
        age_counts = Counter(age for age, _ in points)
        ages = sorted(age for age, _ in points)
        # Exclude sparse extreme ages from candidate stint lengths.
        age_limit = ages[ceil(0.95 * len(ages)) - 1]
        supported_ages = [age for age, count in age_counts.items()
                          if MIN_STINT_LAPS <= age <= age_limit and count >= 3]
        if len(points) < 20 or not supported_ages:
            continue
        intercept, slope = fit_linear_deg(points)
        models[compound] = (median(baselines) + intercept, slope)
        max_age[compound] = max(supported_ages)
        sample_counts[compound] = len(points)
    return models, max_age, sample_counts, round(median(temperatures), 1) if temperatures else None


def actual_review(session, laps, pits, conditions, entrants):
    clean_counts = Counter(lap["entrant_id"] for lap in laps if lap["clean_lap"])
    if not clean_counts:
        return None
    ref_id = min(clean_counts, key=lambda eid: (-clean_counts[eid], eid))
    driver_laps = {lap["lap_number"]: lap for lap in laps if lap["entrant_id"] == ref_id}
    visits = []
    for pit in pits:
        if pit["entrant_id"] != ref_id:
            continue
        if pit["exit_s"] is None and pit.get("pairing") != "matched_out_lap_by_time":
            continue
        before = driver_laps.get(pit["entry_lap"])
        after = driver_laps.get(pit["exit_lap"])
        if not before or not after or before["stint"] is None or after["stint"] is None:
            continue
        changed_compound = before["compound"] != after["compound"] and bool(before["compound"] and after["compound"])
        old_age, new_age = before["tire_age_laps"], after["tire_age_laps"]
        age_reset = old_age is not None and new_age is not None and new_age <= old_age
        if after["stint"] > before["stint"] and (changed_compound or age_reset):
            visits.append(pit)
    visits.sort(key=lambda pit: pit["entry_lap"])
    return {
        "driver": entrants[ref_id].get("driver_code") or entrants[ref_id]["driver_number"],
        "observed_pit_laps": [pit["entry_lap"] for pit in visits],
        "observed_stops": len(visits),
        "rain_observed": any(row["rainfall"] for row in race_weather(conditions, session, laps)),
    }


def compute_strategies(
    sessions: list[dict],
    laps_by_session: dict[str, list[dict]],
    pits_by_session: dict[str, list[dict]],
    conds_by_session: dict[str, list[dict]],
    entrants_by_session: dict[str, dict[str, dict]],
    target_season: int | None = None,
    pit_loss_s: float = 22.0,
) -> dict[str, dict]:
    if not sessions:
        return {}
    if target_season is None:
        target_season = max(session["season"] for session in sessions)
    results: dict[str, dict] = {}

    for target in sessions:
        if target["season"] != target_season:
            continue
        forecast_cutoff = target.get("forecast_cutoff_utc")
        cutoff = datetime.fromisoformat(forecast_cutoff) if forecast_cutoff else session_time(target)
        sid = target["session_id"]
        history = sorted((
            event for event in sessions
            if event["fastf1_circuit_key"] == target["fastf1_circuit_key"]
            and event["season"] < target["season"] and session_time(event) < cutoff
        ), key=session_time)
        if len(history) < 2:
            continue

        # Use prior editions for the assumed distance, including when the target was shortened.
        race_laps = target["race_laps"] if forecast_cutoff else int(median(event["race_laps"] for event in history))
        models, max_age, sample_counts, historical_temp = fit_history(history, laps_by_session, conds_by_session)
        plans = []
        for sequence in CANDIDATE_SEQUENCES:
            if all(compound in models for compound in sequence):
                plan = simulate_plan(sequence, race_laps, models, max_age, pit_loss_s)
                if plan:
                    plans.append(plan)
        if not plans:
            continue

        plans.sort(key=lambda plan: plan["modeled_time_s"])
        best_time = plans[0]["modeled_time_s"]
        for index, plan in enumerate(plans):
            plan["rank"] = "Preferred" if index == 0 else f"Alt {index}"
            plan["delta_s"] = round(plan["modeled_time_s"] - best_time, 1)

        sensitivity = []
        if len(plans) >= 2:
            first, second = plans[:2]
            stop_delta = second["stops"] - first["stops"]
            sensitivity = [
                {
                    "pit_loss_s": loss,
                    "gap_s": round(second["delta_s"] + stop_delta * (loss - pit_loss_s), 1),
                }
                for loss in range(14, 32, 2)
            ]

        results[sid] = {
            "session_id": sid,
            "target_race": f"{target['season']} {target['event_name']}",
            "cutoff_utc": cutoff.isoformat(),
            "evidence_sessions": [event["session_id"] for event in history],
            "evidence_years": sorted({event["season"] for event in history}),
            "race_laps": race_laps,
            "pit_loss_s": pit_loss_s,
            "historical_track_temp_c": historical_temp,
            "modeled_compounds": sorted(models),
            "evidence_laps": sum(sample_counts.values()),
            "deg_models": {
                compound: {"base_s": round(base, 3), "deg_per_lap_s": round(slope, 4),
                           "samples": sample_counts[compound], "max_age_laps": max_age[compound]}
                for compound, (base, slope) in models.items()
            },
            "plans": plans,
            "sensitivity": sensitivity,
            "actual_review": None if forecast_cutoff else actual_review(
                target, laps_by_session.get(sid, []), pits_by_session.get(sid, []),
                conds_by_session.get(sid, []), entrants_by_session.get(sid, {}),
            ),
        }
    return results


def run_with_spark(pilot_dir: Path, out_path: Path, target_season: int | None, pit_loss_s: float,
                   forecast_target: dict | None = None) -> None:
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.appName("f1-strategy-replay").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    input_uri = pilot_dir.resolve().as_uri()

    sessions = [r.asDict() for r in spark.read.json(f"{input_uri}/sessions.jsonl").collect()]
    entrants_df = spark.read.json(f"{input_uri}/entrants.jsonl").collect()
    entrants_by_session: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in entrants_df:
        d = r.asDict()
        entrants_by_session[d["session_id"]][d["entrant_id"]] = d

    laps_df = spark.read.json(f"{input_uri}/laps/*.jsonl")
    laps_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in laps_df.collect():
        d = r.asDict()
        laps_by_session[d["session_id"]].append(d)

    pits_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in spark.read.json(f"{input_uri}/pit_visits.jsonl").collect():
        d = r.asDict()
        pits_by_session[d["session_id"]].append(d)

    conds_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in spark.read.json(f"{input_uri}/conditions.jsonl").collect():
        d = r.asDict()
        conds_by_session[d["session_id"]].append(d)

    spark.stop()
    results = compute_strategies(
        include_forecast(sessions, forecast_target), laps_by_session, pits_by_session, conds_by_session, entrants_by_session,
        target_season, pit_loss_s,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_report(out_path, "pyspark", results, forecast_target)
    print(f"Spark Strategy Replay exported {len(results)} session(s) -> {out_path}")


def include_forecast(sessions, forecast_target):
    if forecast_target is None:
        return sessions
    if any(row["session_id"] == forecast_target["session_id"] for row in sessions):
        raise ValueError("Forecast target must be absent from the observed race archive")
    return [*sessions, forecast_target]


def write_report(out_path, engine, results, forecast_target):
    report = {"engine": engine, "sessions": results}
    if forecast_target and forecast_target["session_id"] in results:
        report["forecast_targets"] = [forecast_target]
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def run_local_fallback(pilot_dir: Path, out_path: Path, target_season: int | None, pit_loss_s: float,
                       forecast_target: dict | None = None) -> None:
    def load_jsonl(p: Path) -> list[dict]:
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    sessions = load_jsonl(pilot_dir / "sessions.jsonl")
    entrants_by_session: dict[str, dict[str, dict]] = defaultdict(dict)
    for d in load_jsonl(pilot_dir / "entrants.jsonl"):
        entrants_by_session[d["session_id"]][d["entrant_id"]] = d

    laps_by_session: dict[str, list[dict]] = defaultdict(list)
    for f in sorted((pilot_dir / "laps").glob("*.jsonl")):
        for d in load_jsonl(f):
            laps_by_session[d["session_id"]].append(d)

    pits_by_session: dict[str, list[dict]] = defaultdict(list)
    for d in load_jsonl(pilot_dir / "pit_visits.jsonl"):
        pits_by_session[d["session_id"]].append(d)

    conds_by_session: dict[str, list[dict]] = defaultdict(list)
    for d in load_jsonl(pilot_dir / "conditions.jsonl"):
        conds_by_session[d["session_id"]].append(d)

    results = compute_strategies(
        include_forecast(sessions, forecast_target), laps_by_session, pits_by_session, conds_by_session, entrants_by_session,
        target_season, pit_loss_s,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_report(out_path, "local_fallback", results, forecast_target)
    print(f"Strategy Replay (local fallback) exported {len(results)} session(s) -> {out_path}")


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Spark Strategy Replay modeling.")
    parser.add_argument("--pilot-dir", type=Path, default=repo_root / "data/pilot")
    parser.add_argument("--out", type=Path, default=repo_root / "spark/out/strategy_replay.json")
    parser.add_argument("--target-season", type=int, help="Target season, defaulting to the latest in the dataset.")
    parser.add_argument("--forecast-target", type=Path, help="Published pre-race metadata for a target outside the race archive.")
    parser.add_argument("--pit-loss", type=float, default=22.0, help="Assumed time loss per stop in seconds.")
    parser.add_argument("--local-fallback", action="store_true", help="Run without PySpark.")
    args = parser.parse_args()
    if not isfinite(args.pit_loss) or args.pit_loss <= 0:
        parser.error("--pit-loss must be a positive finite number")
    forecast_target = json.loads(args.forecast_target.read_text(encoding="utf-8")) if args.forecast_target else None
    if forecast_target and (not forecast_target.get("forecast_cutoff_utc")
                            or datetime.fromisoformat(forecast_target["forecast_cutoff_utc"]) > session_time(forecast_target)):
        parser.error("Forecast cutoff must be on or before the scheduled race start")

    if args.local_fallback:
        run_local_fallback(args.pilot_dir, args.out, args.target_season, args.pit_loss, forecast_target)
    else:
        try:
            run_with_spark(args.pilot_dir, args.out, args.target_season, args.pit_loss, forecast_target)
        except ImportError:
            print("PySpark not installed; running local fallback.")
            run_local_fallback(args.pilot_dir, args.out, args.target_season, args.pit_loss, forecast_target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
