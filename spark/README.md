# Strategy modeling

## Dashboard race forecast

The race forecast uses the pace and stint reducers. The original pace reducer emitted compound and tyre-age medians without race progress, or race-lap medians without compound and tyre age. Enabling `F1_STRATEGY_METRICS=1` adds two metrics while retaining the original output fields:

- `strategy_pace` joins compound, tyre age and a five-race-lap bucket at the race and team level. Each row carries median pace, mean race lap and the eligible clean-lap count `n`.
- `strategy_rejoin` retains driver lap-end timestamps within each race and lap so the forecast can estimate rejoin traffic at a candidate stop.

The strategy pipeline uses the lap counts when centering pace, fitting the models and measuring error. It compares a weighted median baseline with ridge, evaluates current-season weights of 2×, 4× and 8× in chronological whole-race folds, and reserves the last usable race for a separate pace check. The reported MAE measures deviations around each race’s pace, in seconds. Forecast lap times use the historical circuit median as a reference. The Red Bull drivers share a base pace curve. A race-day update can add driver-specific practice adjustments.

Use the Hadoop outputs from the VM, or run `scripts/refresh_archive_dashboard.sh` to execute the same mappers and reducers locally. The VM command takes a new HDFS output directory:

```sh
bash hadoop/run_archive_strategy.sh /f1/archive/pre-austin-2026-openf1/laps /f1/out/archive-strategy-20261207
```

After downloading and merging each reducer’s part files, build the dashboard forecast:

```sh
.venv/fastf1-online/bin/python spark/build_strategy_forecast.py \
  --archive data/hadoop_ready \
  --pace hadoop/out/forecast/pace.jsonl --stints hadoop/out/forecast/stints.jsonl \
  --target data --output dashboard/data/strategy_forecast.js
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

The 2025 Bahrain and Melbourne runs use only earlier editions of the same circuit to rank dry-race tire plans. The job sets a cutoff at the scheduled start, centers the historical lap times within each earlier race, and fits a linear pace curve for each supported dry compound. It uses the historical race distance and assumes 22 seconds lost per stop unless `--pit-loss` is supplied.

The model searches the candidate one- and two-stop sequences. Stints have an eight-lap minimum, and the upper bound uses a well-sampled tire age within the 95th percentile of earlier dry laps. Pit windows show splits within one second of the best split for a given sequence. The two windows of a two-stop plan should be interpreted together.

The model estimates a dry, green-flag scenario. Historical track temperature is displayed as context. Observed tire changes and rain from the target race appear only in Race Review.

## Run for Bahrain and Melbourne 2025

Pass the eight-race export from [the data guide](../data/README.md) to the job:

```sh
spark-submit --master 'local[2]' spark/strategy_replay.py \
  --pilot-dir data/strategy_replay --target-season 2025
```

Use `python3 spark/strategy_replay.py --local-fallback` with the same arguments for the Python runner. Both write `spark/out/strategy_replay.json` by default. Pass that report and the two corresponding MapReduce outputs to `hadoop/export_dashboard_data.py` with `--pilot-dir data/strategy_replay`.

With only the original two-race pilot, there is insufficient prior same-circuit coverage to generate a pre-race replay.

To build the Austin 2026 forecast, use the expanded archive and add `--target-season 2026 --forecast-target data/austin_2026_target.json` to the run. The forecast cutoff is October 23, 2026 UTC, and the 56-lap distance comes from the published schedule. Its dry-race model learns from 2021–2025 Austin editions and reflects the cars and tires used in those seasons. [Official Austin timetable](https://www.formula1.com/en/latest/article/formula-1-msc-cruises-united-states-grand-prix-2026.2u6li2pzNhPzL3TSYaagrm)
