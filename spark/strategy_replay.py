#!/usr/bin/env python3
"""Apache Spark job for F1 Strategy Replay & tire-degradation modeling.

Runs with PySpark when available (`spark-submit spark/strategy_replay.py`),
or with `--local-fallback` using Python stdlib on machines without Spark.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def fit_linear_deg(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Fit lap_time_s = intercept + slope * tire_age using OLS."""
    if not points:
        return (95.0, 0.06)
    if len(points) == 1:
        return (points[0][1], 0.05)

    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    n = float(len(points))
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom < 1e-9:
        return (my, 0.05)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
    # Clamp slope to realistic positive degradation bounds [0.01, 0.25] s/lap
    slope = max(0.01, min(0.25, slope))
    intercept = my - slope * mx
    return (intercept, slope)


def simulate_plan(
    compounds: list[str],
    race_laps: int,
    deg_models: dict[str, tuple[float, float]],
    pit_loss_s: float,
) -> dict:
    """Simulate total race time for a given compound sequence."""
    n_stints = len(compounds)
    base_len = race_laps // n_stints
    rem = race_laps % n_stints
    stint_lengths = [base_len + (1 if i < rem else 0) for i in range(n_stints)]

    total_time = 0.0
    pit_laps: list[int] = []
    lap_cursor = 0
    for idx, (comp, length) in enumerate(zip(compounds, stint_lengths)):
        intercept, slope = deg_models.get(comp, next(iter(deg_models.values())))
        for age in range(1, length + 1):
            total_time += intercept + slope * age
        lap_cursor += length
        if idx < n_stints - 1:
            pit_laps.append(lap_cursor)
            total_time += pit_loss_s

    windows = [f"L{max(2, p - 2)}–L{min(race_laps - 2, p + 2)}" for p in pit_laps]
    return {
        "compounds": compounds,
        "sequence": " → ".join(compounds),
        "stops": n_stints - 1,
        "pit_laps": pit_laps,
        "pit_window": ", ".join(windows) if windows else "0-stop",
        "modeled_time_s": round(total_time, 1),
    }


def compute_strategies(
    sessions: list[dict],
    laps_by_session: dict[str, list[dict]],
    pits_by_session: dict[str, list[dict]],
    conds_by_session: dict[str, list[dict]],
    entrants_by_session: dict[str, dict[str, dict]],
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    candidate_sequences = [
        ["SOFT", "HARD", "HARD"],
        ["MEDIUM", "HARD", "HARD"],
        ["SOFT", "MEDIUM", "HARD"],
        ["MEDIUM", "HARD"],
        ["SOFT", "HARD"],
    ]

    for sess in sessions:
        sid = sess["session_id"]
        race_laps = int(sess.get("race_laps") or 57)
        laps = laps_by_session.get(sid, [])
        pits = pits_by_session.get(sid, [])
        conds = conds_by_session.get(sid, [])
        ent_map = entrants_by_session.get(sid, {})

        # Fit degradation model per compound from clean laps
        pts_by_comp: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for l in laps:
            if l.get("clean_lap") and l.get("lap_time_s") is not None and l.get("compound") and l.get("tire_age_laps") is not None:
                pts_by_comp[l["compound"]].append((int(l["tire_age_laps"]), float(l["lap_time_s"])))

        deg_models = {comp: fit_linear_deg(pts) for comp, pts in pts_by_comp.items()}
        if not deg_models:
            continue

        pit_times = [p["pit_lane_elapsed_s"] for p in pits if p.get("pit_lane_elapsed_s") is not None]
        pit_loss_s = round(median(pit_times), 1) if pit_times else 22.0

        temps = [c["track_temp_c"] for c in conds if c.get("kind") == "weather" and c.get("track_temp_c") is not None]
        track_temp_c = round(median(temps), 1) if temps else None

        # Evaluate candidate plans
        valid_seqs = [seq for seq in candidate_sequences if all(c in deg_models for c in seq)]
        if not valid_seqs:
            valid_seqs = [list(deg_models.keys())[:2]]

        plans = [simulate_plan(seq, race_laps, deg_models, pit_loss_s) for seq in valid_seqs]
        plans.sort(key=lambda p: p["modeled_time_s"])
        best_time = plans[0]["modeled_time_s"]
        for idx, p in enumerate(plans):
            p["rank"] = "Preferred" if idx == 0 else f"Alt {idx}"
            p["delta_s"] = round(p["modeled_time_s"] - best_time, 1)

        # Sensitivity curve across pit_loss_s (14s to 30s) for top 2 plans
        top2 = plans[:2]
        sensitivity = []
        for pl in range(14, 32, 2):
            row = {"pit_loss_s": pl}
            for idx, p in enumerate(top2):
                sim = simulate_plan(p["compounds"], race_laps, deg_models, float(pl))
                row[f"plan_{idx}"] = sim["modeled_time_s"]
            row["gap_s"] = round(row.get("plan_1", row["plan_0"]) - row["plan_0"], 1)
            sensitivity.append(row)

        # Actual observed reference (top clean-lap driver)
        driver_laps: dict[str, int] = defaultdict(int)
        for l in laps:
            if l.get("clean_lap"):
                driver_laps[l["entrant_id"]] += 1
        ref_eid = max(driver_laps, key=driver_laps.get) if driver_laps else None
        ref_driver = ent_map.get(ref_eid, {}).get("driver_code", "—") if ref_eid else "—"
        ref_pits = sorted([p["entry_lap"] for p in pits if p["entrant_id"] == ref_eid]) if ref_eid else []

        results[sid] = {
            "session_id": sid,
            "target_race": f"{sess['season']} {sess['event_name']}",
            "race_laps": race_laps,
            "pit_loss_s": pit_loss_s,
            "track_temp_c": track_temp_c,
            "tire_inventory": ", ".join(sorted(deg_models.keys())),
            "evidence_laps": sum(len(v) for v in pts_by_comp.values()),
            "target_driver": ref_driver,
            "deg_models": {
                c: {"base_s": round(b, 3), "deg_per_lap_s": round(s, 4)}
                for c, (b, s) in sorted(deg_models.items())
            },
            "plans": plans,
            "sensitivity": sensitivity,
            "actual_review": {
                "driver": ref_driver,
                "observed_pit_laps": ref_pits,
                "observed_stops": len(ref_pits),
            },
        }
    return results


def run_with_spark(pilot_dir: Path, out_path: Path) -> None:
    from pyspark.sql import SparkSession
    from pyspark.sql.functions import col

    spark = SparkSession.builder.appName("f1-strategy-replay").master("local[*]").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")

    sessions = [r.asDict() for r in spark.read.json(str(pilot_dir / "sessions.jsonl")).collect()]
    entrants_df = spark.read.json(str(pilot_dir / "entrants.jsonl")).collect()
    entrants_by_session: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in entrants_df:
        d = r.asDict()
        entrants_by_session[d["session_id"]][d["entrant_id"]] = d

    laps_df = spark.read.json(str(pilot_dir / "laps/*.jsonl")).filter(col("clean_lap") == True)  # noqa: E712
    laps_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in laps_df.collect():
        d = r.asDict()
        laps_by_session[d["session_id"]].append(d)

    pits_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in spark.read.json(str(pilot_dir / "pit_visits.jsonl")).collect():
        d = r.asDict()
        pits_by_session[d["session_id"]].append(d)

    conds_by_session: dict[str, list[dict]] = defaultdict(list)
    for r in spark.read.json(str(pilot_dir / "conditions.jsonl")).collect():
        d = r.asDict()
        conds_by_session[d["session_id"]].append(d)

    spark.stop()
    results = compute_strategies(sessions, laps_by_session, pits_by_session, conds_by_session, entrants_by_session)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"engine": "pyspark", "sessions": results}, indent=2), encoding="utf-8")
    print(f"Spark Strategy Replay exported {len(results)} session(s) -> {out_path}")


def run_local_fallback(pilot_dir: Path, out_path: Path) -> None:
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

    results = compute_strategies(sessions, laps_by_session, pits_by_session, conds_by_session, entrants_by_session)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"engine": "local_fallback", "sessions": results}, indent=2), encoding="utf-8")
    print(f"Strategy Replay (local fallback) exported {len(results)} session(s) -> {out_path}")


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Spark Strategy Replay modeling.")
    parser.add_argument("--pilot-dir", type=Path, default=repo_root / "data/pilot")
    parser.add_argument("--out", type=Path, default=repo_root / "spark/out/strategy_replay.json")
    parser.add_argument("--local-fallback", action="store_true", help="Run without PySpark.")
    args = parser.parse_args()

    if args.local_fallback:
        run_local_fallback(args.pilot_dir, args.out)
    else:
        try:
            run_with_spark(args.pilot_dir, args.out)
        except ImportError:
            print("PySpark not installed; running local fallback.")
            run_local_fallback(args.pilot_dir, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
