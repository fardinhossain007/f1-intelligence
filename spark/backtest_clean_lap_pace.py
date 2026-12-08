#!/usr/bin/env python3
"""Compare the Phase 1 ridge model with the dashboard pace baseline on held-out races."""

import argparse
from collections import defaultdict
from datetime import timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pyspark.sql import SparkSession, functions as F

from strategy_replay import fit_history
from train_clean_lap_pace import (
    BASELINE_CUTOFF, LAP_KEY, REG_PARAM, finite_positive, load_training_rows, make_pipeline, utc_timestamp,
)


def error_metrics(frame):
    return frame.agg(
        F.count("*").alias("rows"),
        F.avg(F.abs("ridge_error")).alias("ridge_mae_s"),
        F.sqrt(F.avg(F.pow("ridge_error", 2))).alias("ridge_rmse_s"),
        F.avg("ridge_error").alias("ridge_bias_s"),
        F.avg(F.abs("baseline_error")).alias("baseline_mae_s"),
        F.sqrt(F.avg(F.pow("baseline_error", 2))).alias("baseline_rmse_s"),
        F.avg("baseline_error").alias("baseline_bias_s"),
    ).first().asDict()


def backtest(spark, eligible, race, archive_cutoff, stage):
    sid = race["session_id"]
    cutoff = utc_timestamp(race["scheduled_start_utc"])
    if cutoff >= archive_cutoff:
        raise ValueError(f"{sid} is outside the pre-Austin archive cutoff")
    prior = eligible.where(F.col("scheduled_start_utc") < F.lit(cutoff))
    held_out = eligible.where(F.col("session_id") == sid)
    if prior.where(F.col("session_id") == sid).first() is not None:
        raise ValueError(f"{sid} leaked into training")
    local_history = prior.where(
        (F.col("fastf1_circuit_key") == race["fastf1_circuit_key"])
        & (F.col("season") < race["season"])
    )
    baseline_laps = defaultdict(list)
    for lap in local_history.toLocalIterator():
        baseline_laps[lap.session_id].append({**lap.asDict(), "clean_lap": True, "lap_end_s": None})
    if len(baseline_laps) < 2:
        raise ValueError(f"{sid} needs at least two earlier editions for the dashboard baseline")
    history = [{"session_id": key} for key in sorted(baseline_laps)]
    curves, max_age, _, _ = fit_history(history, baseline_laps, {})
    baseline = spark.createDataFrame([
        (compound, base, slope, max_age[compound])
        for compound, (base, slope) in sorted(curves.items())
    ], "compound STRING, base DOUBLE, slope DOUBLE, max_age DOUBLE")
    comparable = held_out.join(F.broadcast(baseline), "compound", "inner").where(
        F.col("tire_age_laps") <= F.col("max_age")
    )
    model = make_pipeline().fit(prior)
    scored = model.transform(comparable).select(
        *LAP_KEY, "driver_number", "stint", "provider", "compound", "tire_age_laps", "lap_time_s",
        F.col("prediction").alias("ridge_prediction_s"),
        (F.col("base") + F.col("slope") * F.col("tire_age_laps")).alias("baseline_prediction_s"),
    ).withColumn("ridge_error", F.col("ridge_prediction_s") - F.col("lap_time_s")) \
     .withColumn("baseline_error", F.col("baseline_prediction_s") - F.col("lap_time_s")).cache()
    try:
        if scored.where(
            ~finite_positive("ridge_prediction_s") | ~finite_positive("baseline_prediction_s")
            | F.col("ridge_prediction_s").isNull() | F.col("baseline_prediction_s").isNull()
        ).first() is not None:
            raise ValueError(f"{sid}: non-finite, null, or nonpositive prediction")
        metrics = error_metrics(scored)
        if not metrics["rows"]:
            raise ValueError(f"{sid} has no matched laps within baseline support")
        scored.write.parquet((stage / sid).as_uri())
        training_summary = prior.agg(
            F.count("*").alias("rows"),
            F.date_format(F.max("scheduled_start_utc"), "yyyy-MM-dd'T'HH:mm:ssXXX").alias("latest_race_utc"),
            F.sum(F.when(F.col("season") == 2026, 1).otherwise(0)).alias("rows_2026"),
        ).first().asDict()
        return {
            "session_id": sid, "event_name": race["event_name"], "cutoff_utc": cutoff.isoformat(),
            "training": training_summary,
            "baseline_history_races": sorted(baseline_laps),
            "baseline_max_tire_age_by_compound": max_age,
            "eligible_holdout_laps": held_out.count(),
            "matched_laps": metrics["rows"],
            "metrics": metrics,
        }
    finally:
        scored.unpersist()


def run(spark, archive, output, race_ids):
    archive_cutoff = utc_timestamp(BASELINE_CUTOFF)
    eligible, audit = load_training_rows(spark, archive, archive_cutoff)
    races = {row.session_id: row.asDict() for row in spark.read.json(f"{archive}/sessions.jsonl")
             .filter(F.col("session_id").isin(*race_ids)).collect()}
    if set(race_ids) != races.keys():
        raise ValueError("Every requested race must exist in the archive")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".pace-phase2-") as temp:
        stage = Path(temp) / "backtest"
        stage.mkdir()
        results = [backtest(spark, eligible, races[sid], archive_cutoff, stage) for sid in race_ids]
        pooled = spark.read.parquet(*[(stage / sid).as_uri() for sid in race_ids])
        report = {
            "archive": archive, "archive_cutoff_utc": archive_cutoff.astimezone(timezone.utc).isoformat(),
            "ridge_reg_param": REG_PARAM,
            "comparison_scope": "Identical clean dry laps within the dashboard baseline's supported tire ages",
            "promotion_rule": "Ridge MAE must be lower in both whole-race holdouts",
            "passes_pace_comparison": all(
                result["metrics"]["ridge_mae_s"] < result["metrics"]["baseline_mae_s"] for result in results
            ),
            "archive_checks": audit,
            "races": results,
            "pooled_matched_metrics": error_metrics(pooled),
        }
        (stage / "backtest_report.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
        stage.rename(output)
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--race", nargs=2, default=("2026-r01-race", "2026-r17-race"))
    args = parser.parse_args()
    output = args.output.expanduser().resolve()
    if output.exists() or len(set(args.race)) != 2:
        parser.error("Use a new output directory and two distinct race IDs")
    spark = (SparkSession.builder.appName("f1-clean-lap-pace-phase2")
             .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "8").getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    try:
        run(spark, args.archive.rstrip("/"), output, args.race)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
