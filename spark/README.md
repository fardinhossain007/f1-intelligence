# Strategy modeling

## Dashboard race forecast

The race forecast uses the pace and stint reducers. The original pace reducer emitted compound and tyre-age medians without race progress, or race-lap medians without compound and tyre age. Enabling `F1_STRATEGY_METRICS=1` adds two metrics while retaining the original output fields:

- `strategy_pace` joins compound, tyre age and a five-race-lap bucket at the race and team level. Each row carries median pace, mean race lap and the eligible clean-lap count `n`.
- `strategy_rejoin` retains driver lap-end timestamps within each race and lap so the forecast can estimate rejoin traffic at a candidate stop.

The strategy pipeline uses the lap counts when centering pace, fitting the models and measuring error. It compares a weighted median baseline with ridge, evaluates current-season weights of 2×, 4× and 8× in chronological whole-race folds, and reserves the last usable race for a separate pace check. The reported MAE measures deviations around each race’s pace, in seconds. Forecast lap times use the historical circuit median as a reference. The Red Bull drivers share a base pace curve. A race-day update can add driver-specific practice adjustments.

Use the Hadoop outputs from the VM. The VM command takes a new HDFS output directory:

```sh
bash hadoop/run_mapreduce.sh hdfs races /f1/archive/pre-austin-2026-openf1/laps /f1/out/archive-strategy
```

The [dashboard publication job](../dashboard/README.md) builds the forecast from the HDFS inputs. For a standalone forecast check, download and merge the reducer parts and run:

```sh
.venv/fastf1-online/bin/python spark/build_strategy_forecast.py \
  --archive data/hadoop_ready \
  --pace hadoop/out/forecast/pace.jsonl --stints hadoop/out/forecast/stints.jsonl \
  --target data --output spark/out/strategy_forecast.js
```

For a future weekend add a `*_target.json` with the new race identity, circuit, race start, weekend cutoff and scheduled distance. Add pre-cutoff weather and published championship standings when available. A dated pit-loss estimate can override the historical estimate from paired pit entries and lap times. The dated metadata is ignored when issued at or after the cutoff. The default refresh selects the next configured race after the latest observed session. Passing a single file explicitly also allows a frozen historical forecast, provided that race is absent from the observed archive.

For a race-day update, supply a separate pre-start cutoff and a dated official grid in the target file. The builder reads the target practice summaries from Weekend Briefing or an explicit `--weekend` bundle. It compares slick compounds against Medium at matched tyre ages for the same driver and practice session. An adjustment needs at least three age matches and four paired laps. It applies a quarter of the count-weighted difference from the modeled compound gap, capped at ±0.20 seconds per lap. The official grid determines priority and selects a historical rejoin sample where enough timing data is available. Qualifying times do not train the race-pace model.

The simulator searches one- and two-stop plans, assumes one available fresh set per compound, and limits stint lengths to the historical 95th percentile of eligible local or current-season stints. The driver ahead on the official grid gets the best individual slot within half a second of the fastest legal two-car plan. Championship order sets priority before a grid is available. Rejoin cost uses historical same-lap spacing and a two-second delay when the proxy predicts traffic. Windows show same-sequence stop laps within one modeled second of the displayed plan, with the teammate’s target stops fixed. Sensitivity recalculates the alternative tyre orders with a ±3-second pit-loss change or a ±0.02-second tyre-age slope change. The archived Singapore replay identified the one-stop compound pair but missed both orders and windows. Use the forecast to compare plausible plans, especially when the modeled gap is small.

## Phase 1 · Clean-lap pace model

`train_clean_lap_pace.py` reads normalized lap and session JSONL directly from HDFS. It requires unique session and lap keys, verifies that the join preserves every lap, then uses only dry-compound clean laps with finite positive pace and tire age. The cutoff is exclusive and uses the scheduled race time in UTC. A missing lap-level provider is filled from its session record.

The saved Spark ML pipeline predicts `lap_time_s` using ridge regression with `regParam=0.1` and `elasticNetParam=0.0`, an intercept, and Spark standardization. It uses circuit one-hot encoding, compound indicators with SOFT as the reference, race lap number, and a 2026 indicator. MEDIUM and HARD each have a tire-age interaction with the SOFT slope as the reference. A separate tire-age interaction adds the same slope adjustment to all three compounds in 2026.

### Run on the Ubuntu VM

Copy `spark/train_clean_lap_pace.py` and `data/austin_2026_target.json` into `~/f1-hadoop-lab/phase1-job/` on the VM. The existing PySpark 3.5.8 environment uses NumPy 1.26.4 for Spark ML and setuptools 75.8.0 for Python 3.12 compatibility.

```sh
source "$HOME/f1-hadoop-lab/env.sh"
export SPARK_LOCAL_IP=127.0.0.1
export PYSPARK_PYTHON="$F1_HADOOP_LAB/spark-venv/bin/python"
"$PYSPARK_PYTHON" -m pip install --only-binary=:all: numpy==1.26.4 setuptools==75.8.0

"$F1_HADOOP_LAB/spark-venv/bin/spark-submit" --master 'local[2]' \
  "$F1_HADOOP_LAB/phase1-job/train_clean_lap_pace.py" \
  --archive hdfs://127.0.0.1:9000/f1/archive/pre-austin-2026-openf1/ \
  --cutoff 2026-10-23T00:00:00Z \
  --target-metadata "$F1_HADOOP_LAB/phase1-job/austin_2026_target.json" \
  --output "$F1_HADOOP_LAB/strategy-runs/phase1-austin-2026"
```

Use a new output directory on each run. The output holds `model/` with the full feature pipeline, `training_rows/` with the eligible lap records and row-level audit fields, and `training_report.json` with coverage, model settings, and the Austin scoring check. For scoring, load `model/` with `PipelineModel.load` and pass a DataFrame with `fastf1_circuit_key`, `compound`, `tire_age_laps`, `lap_number`, and `season`. The resulting `prediction` is in seconds. Use the cutoff argument to rebuild for an earlier date and retain historical Austin coverage for the scoring check.

## Phase 2 · Whole-race pace backtests

The backtest holds out Melbourne and Singapore 2026 in separate runs. Each fit uses only races scheduled before that holdout's race start. The comparison reuses the dashboard's existing same-circuit compound curves and scores both methods on the same dry clean laps within the baseline's supported tire ages. The report gives coverage, mean absolute error (MAE), root mean squared error, and signed bias. The ridge model must lower MAE in both races before replacing the dashboard baseline.

Copy `backtest_clean_lap_pace.py` and `strategy_replay.py` into the Phase 1 job directory. Run with the same VM environment above:

```sh
"$F1_HADOOP_LAB/spark-venv/bin/spark-submit" --master 'local[2]' \
  "$F1_HADOOP_LAB/phase1-job/backtest_clean_lap_pace.py" \
  --archive hdfs://127.0.0.1:9000/f1/archive/pre-austin-2026-openf1/ \
  --race 2026-r01-race 2026-r17-race \
  --output "$F1_HADOOP_LAB/strategy-runs/phase2-2026"
```

The output contains `backtest_report.json` and a Parquet directory of paired lap predictions for each holdout.

## Strategy Replay

Strategy Replay is a standalone experiment that ranks dry-race tyre plans from earlier editions of the same circuit. It holds out the target race until the observed-results review. Use the full normalized archive to run it:

```sh
spark-submit --master 'local[2]' spark/strategy_replay.py \
  --archive data/hadoop_ready --target-season 2026
```

Use `python3 spark/strategy_replay.py --local-fallback` with the same arguments to run without Spark. The command writes `spark/out/strategy_replay.json`. The dashboard forecast uses the separate MapReduce-based workflow above.
