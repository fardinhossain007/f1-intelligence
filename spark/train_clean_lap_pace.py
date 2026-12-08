#!/usr/bin/env python3
"""Train and verify a Spark ML clean-lap pace model from the HDFS race archive."""

import argparse
from datetime import datetime, timezone
import json
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from pyspark.ml import Pipeline, PipelineModel
from pyspark.ml.feature import OneHotEncoder, SQLTransformer, StringIndexer, VectorAssembler
from pyspark.ml.regression import LinearRegression
from pyspark.sql import SparkSession, functions as F


LAP_KEY = ("session_id", "entrant_id", "lap_number")
COMPOUNDS = ("SOFT", "MEDIUM", "HARD")
BASELINE_CUTOFF = "2026-10-23T00:00:00+00:00"
REG_PARAM = 0.1
FEATURE_COLUMNS = [
    "circuit_features", "compound_medium", "compound_hard", "tire_age_laps",
    "medium_tire_age", "hard_tire_age", "lap_number", "is_2026", "tire_age_2026",
]
SESSION_SCHEMA = """
    session_id STRING, session_type STRING, season INT, fastf1_circuit_key INT,
    scheduled_start_utc STRING, source STRING
"""
LAP_SCHEMA = """
    session_id STRING, entrant_id STRING, lap_number INT, driver_number STRING,
    stint INT, source STRING, clean_lap BOOLEAN, compound STRING,
    lap_time_s DOUBLE, tire_age_laps DOUBLE
"""
SCORE_SCHEMA = """
    fastf1_circuit_key INT, compound STRING, tire_age_laps DOUBLE, lap_number INT, season INT
"""


def utc_timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Timestamp must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def verify_keys(frame, keys, label):
    invalid_key = F.lit(False)
    for key in keys:
        invalid_key = invalid_key | F.col(key).isNull()
    problem = frame.groupBy(*keys).count().where(invalid_key | (F.col("count") != 1)).first()
    if problem is not None:
        raise ValueError(f"{label} has a duplicate or missing key: {problem.asDict()}")


def finite_positive(column):
    value = F.col(column)
    return (value > 0) & (value < float("inf")) & ~F.isnan(value)


def load_training_rows(spark, archive, cutoff):
    sessions = spark.read.schema(SESSION_SCHEMA).option("mode", "FAILFAST").json(f"{archive}/sessions.jsonl")
    sessions = sessions.select(
        "session_id", "session_type", "season", "fastf1_circuit_key",
        F.to_timestamp("scheduled_start_utc").alias("scheduled_start_utc"),
        F.col("source").alias("session_source"),
    ).cache()
    laps = spark.read.schema(LAP_SCHEMA).option("mode", "FAILFAST").json(f"{archive}/laps/*.jsonl").cache()
    verify_keys(sessions, ("session_id",), "Sessions")
    invalid_session = sessions.where(
        ~F.col("session_type").eqNullSafe("Race") | F.col("scheduled_start_utc").isNull()
        | F.col("season").isNull() | F.col("fastf1_circuit_key").isNull()
        | F.col("session_source").isNull()
    ).first()
    if invalid_session is not None:
        raise ValueError(f"Invalid race metadata: {invalid_session.asDict()}")
    verify_keys(laps, LAP_KEY, "Input laps")
    joined = laps.join(sessions, "session_id", "left").cache()
    if joined.where(F.col("scheduled_start_utc").isNull()).first() is not None:
        raise ValueError("The archive has lap records with no matching race")
    verify_keys(joined, LAP_KEY, "Joined laps")
    input_laps, joined_laps = laps.count(), joined.count()
    if joined_laps != input_laps:
        raise ValueError(f"The join changed the row count from {input_laps} to {joined_laps}")
    before_cutoff = F.col("scheduled_start_utc") < F.lit(cutoff)
    training = joined.where(
        before_cutoff & F.col("clean_lap") & F.col("compound").isin(*COMPOUNDS)
        & finite_positive("lap_time_s") & finite_positive("tire_age_laps")
    ).select(
        *LAP_KEY, "driver_number", "stint", F.coalesce("source", "session_source").alias("provider"),
        "scheduled_start_utc", "season", "fastf1_circuit_key", "compound", "tire_age_laps", "lap_time_s",
    ).cache()
    audit = {
        "archive_races": sessions.count(),
        "input_laps": input_laps,
        "joined_laps": joined_laps,
        "join_lap_key": list(LAP_KEY),
        "unique_session_keys": True,
        "unique_joined_lap_keys": True,
        "archive_races_at_or_after_cutoff": sessions.where(~before_cutoff).count(),
    }
    return training, audit


def make_pipeline():
    terms = SQLTransformer(statement="""
        SELECT *,
            CASE WHEN compound = 'MEDIUM' THEN 1.0 ELSE 0.0 END AS compound_medium,
            CASE WHEN compound = 'HARD' THEN 1.0 ELSE 0.0 END AS compound_hard,
            CASE WHEN compound = 'MEDIUM' THEN tire_age_laps ELSE 0.0 END AS medium_tire_age,
            CASE WHEN compound = 'HARD' THEN tire_age_laps ELSE 0.0 END AS hard_tire_age,
            CASE WHEN season = 2026 THEN 1.0 ELSE 0.0 END AS is_2026,
            CASE WHEN season = 2026 THEN tire_age_laps ELSE 0.0 END AS tire_age_2026
        FROM __THIS__
    """)
    return Pipeline(stages=[
        terms,
        StringIndexer(inputCol="fastf1_circuit_key", outputCol="circuit_index",
                      stringOrderType="alphabetAsc", handleInvalid="error"),
        OneHotEncoder(inputCols=["circuit_index"], outputCols=["circuit_features"],
                      dropLast=True, handleInvalid="error"),
        VectorAssembler(inputCols=FEATURE_COLUMNS, outputCol="features"),
        LinearRegression(labelCol="lap_time_s", predictionCol="prediction", solver="normal",
                         regParam=REG_PARAM, elasticNetParam=0.0, fitIntercept=True, standardization=True),
    ])


def summarize(training, cutoff, target_id):
    bounds = training.agg(
        F.count("*").alias("rows"),
        F.date_format(F.max("scheduled_start_utc"), "yyyy-MM-dd'T'HH:mm:ssXXX").alias("latest"),
        F.sum(F.when(F.col("scheduled_start_utc") >= F.lit(cutoff), 1).otherwise(0)).alias("cutoff_violations"),
    ).first()
    if not bounds.rows or bounds.cutoff_violations:
        raise ValueError("Expected nonempty training data strictly before the cutoff")
    races = [row.session_id for row in training.select("session_id").distinct().orderBy("session_id").collect()]
    if target_id in races:
        raise ValueError("The Austin scoring target is present in the training rows")
    coverage = training.groupBy("season", "provider").count().orderBy("season", "provider").collect()
    by_season, by_source = {}, {}
    for row in coverage:
        season = str(row.season)
        by_season[season] = by_season.get(season, 0) + row["count"]
        by_source[row.provider] = by_source.get(row.provider, 0) + row["count"]
    age_coverage = training.groupBy("compound").agg(
        F.count("*").alias("rows"), F.min("tire_age_laps").alias("min_age"),
        F.max("tire_age_laps").alias("max_age"), F.countDistinct("tire_age_laps").alias("distinct_ages"),
    ).orderBy("compound").collect()
    return {
        "training_rows": bounds.rows,
        "included_race_ids": races,
        "latest_training_race_utc": bounds.latest,
        "training_rows_at_or_after_cutoff": bounds.cutoff_violations,
        "austin_target_in_training": False,
        "rows_by_season": by_season,
        "rows_by_source": by_source,
        "rows_by_season_and_source": [
            {"season": row.season, "source": row.provider, "rows": row["count"]} for row in coverage
        ],
        "tire_age_coverage_by_compound": [row.asDict() for row in age_coverage],
    }


def scoring_inputs(spark, training, metadata, cutoff):
    if (metadata["session_id"], metadata["fastf1_circuit_key"], metadata["season"]) != ("2026-r18-race", 9, 2026):
        raise ValueError("Expected published metadata for the Austin 2026 scoring target")
    if cutoff > utc_timestamp(metadata["forecast_cutoff_utc"]):
        raise ValueError("The cutoff would allow data from the Austin weekend")
    scenario = {
        "fastf1_circuit_key": metadata["fastf1_circuit_key"], "compound": "MEDIUM",
        "tire_age_laps": 12.0, "lap_number": 12, "season": metadata["season"],
    }
    if not 1 <= scenario["lap_number"] <= metadata["race_laps"]:
        raise ValueError("Hypothetical lap number is outside the scheduled race distance")
    matching = training.where(
        (F.col("compound") == scenario["compound"]) & (F.col("tire_age_laps") == scenario["tire_age_laps"])
    )
    support = {
        "compound_and_age_rows": matching.count(),
        "compound_and_age_rows_at_austin": matching.where(F.col("fastf1_circuit_key") == 9).count(),
        "compound_and_age_rows_in_2026": matching.where(F.col("season") == 2026).count(),
    }
    if not support["compound_and_age_rows_at_austin"]:
        raise ValueError("The hypothetical compound and tire age have no Austin training support")
    return scenario, support, spark.createDataFrame([scenario], SCORE_SCHEMA)


def predict(model, scenario):
    prediction = model.transform(scenario).select("prediction").first().prediction
    if not isfinite(prediction) or prediction <= 0:
        raise ValueError(f"Expected a finite, positive lap-time prediction, got {prediction}")
    return prediction


def run(spark, archive, cutoff, output, metadata):
    training, join_audit = load_training_rows(spark, archive, cutoff)
    report = summarize(training, cutoff, metadata["session_id"])
    scenario, support, scoring_frame = scoring_inputs(spark, training, metadata, cutoff)
    model = make_pipeline().fit(training)
    original_prediction = predict(model, scoring_frame)

    report.update({
        "input_archive": archive,
        "training_cutoff_utc": cutoff.isoformat(),
        "join_verification": join_audit,
        "output_directory": str(output),
        "model_path": str(output / "model"),
        "training_rows_path": str(output / "training_rows"),
        "spark_version": spark.version,
        "model_settings": {
            "estimator": "Spark ML LinearRegression", "label": "lap_time_s", "label_units": "seconds",
            "regParam": REG_PARAM, "elasticNetParam": 0.0, "solver": "normal",
            "fitIntercept": True, "standardization": True, "compound_reference": "SOFT",
            "circuit_encoding": "one-hot with the final indexed circuit dropped",
            "circuit_index_labels": model.stages[1].labels,
            "feature_columns": FEATURE_COLUMNS,
        },
    })
    if cutoff.isoformat() == BASELINE_CUTOFF:
        report["archive_sanity_check"] = {
            "expected_total": 112144, "expected_2026": 15094,
            "total_difference": report["training_rows"] - 112144,
            "2026_difference": report["rows_by_season"].get("2026", 0) - 15094,
        }

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".pace-phase1-") as temp:
        stage = Path(temp) / "run"
        stage.mkdir()
        model.write().save((stage / "model").as_uri())
        training.write.parquet((stage / "training_rows").as_uri())
        staged_model = PipelineModel.load((stage / "model").as_uri())
        reloaded_prediction = predict(staged_model, scoring_frame)
        if not isclose(original_prediction, reloaded_prediction, abs_tol=1e-10, rel_tol=0):
            raise ValueError("The saved model did not reproduce the original prediction")
        report["austin_scoring_check"] = {
            "target_session_id": metadata["session_id"], "hypothetical_inputs": scenario,
            "training_support": support, "predicted_lap_time_s": reloaded_prediction,
            "reloaded_model_verified": True,
        }
        destination = stage / "training_report.json"
        destination.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if json.loads(destination.read_text(encoding="utf-8")) != report:
            raise ValueError("The saved training report did not round-trip")
        stage.rename(output)
    print(json.dumps({
        "training_rows": report["training_rows"],
        "latest_training_race_utc": report["latest_training_race_utc"],
        "training_rows_at_or_after_cutoff": report["training_rows_at_or_after_cutoff"],
        "austin_scoring_check": report["austin_scoring_check"],
        "output_directory": str(output),
    }, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, help="HDFS archive URI or path")
    parser.add_argument("--cutoff", required=True, help="Exclusive ISO 8601 training cutoff with UTC offset")
    parser.add_argument("--output", required=True, type=Path, help="New output directory on the VM")
    parser.add_argument("--target-metadata", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data/austin_2026_target.json")
    args = parser.parse_args()
    try:
        cutoff = utc_timestamp(args.cutoff)
    except ValueError as error:
        parser.error(str(error))
    output = args.output.expanduser().resolve()
    if output.exists():
        parser.error(f"Choose a new output directory: {output}")
    metadata = json.loads(args.target_metadata.read_text(encoding="utf-8"))
    spark = (
        SparkSession.builder.appName("f1-clean-lap-pace-phase1")
        .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "8").getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    try:
        run(spark, args.archive.rstrip("/"), cutoff, output, metadata)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
