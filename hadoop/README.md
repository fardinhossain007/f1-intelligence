# Hadoop MapReduce

Use `run_mapreduce.sh` for the full race archive and weekend sessions. The same Python mapper and reducer files run locally or with Hadoop Streaming.

The [bundled reducer outputs](results/README.md) include all 131 archived races and 98 Weekend Briefing sessions.

## Run the archive on Hadoop

Set `HADOOP_HOME` and select an HDFS configuration. The VM runner uses Hadoop's local MapReduce execution by default and reads and writes HDFS. Set `F1_MAPREDUCE_FRAMEWORK=yarn` for a configured YARN cluster. Pass a new output directory:

```sh
bash hadoop/run_mapreduce.sh hdfs races \
  /f1/archive/pre-austin-2026-openf1/laps /f1/out/archive-strategy
```

- `stint_summary` groups by race, driver, and stint. It records stint bounds, compound, median eligible pace, lap counts, and tire ages.
- `pace_analysis` calculates team pace by lap, tire-age curves, and sector medians. The full archive also emits count-weighted strategy pace groups and lap-end times for rejoin estimates.
- `strategy_sector` groups eligible sector timings by race, team, compound, tyre age and five-lap race phase. Each sector has its own median and sample count.

The output subdirectories are named after each job. The [dashboard publication job](../dashboard/README.md) merges their `part-*` files from HDFS. Standalone strategy experiments can also use merged reducer files.

With a local copy of the normalized archive, run both jobs from the repository root:

```sh
bash hadoop/run_mapreduce.sh local races data/hadoop_ready/laps hadoop/out/archive_dashboard
```

## Build the experimental ML strategy report

The pace mapper emits `strategy_start` from verified opening stints, including lap one, and keeps the clean-lap `strategy_pace` and lap-end `strategy_rejoin` outputs. The opening classifier uses the first metric. The pace model and rejoin estimate use the other two. The bundled pace output includes all three metrics.

From the repository root, use a Python environment with NumPy and scikit-learn:

```sh
bash hadoop/run_mapreduce.sh local races data/hadoop_ready/laps hadoop/out/ml_strategy
python spark/run_ml_strategy.py \
  --event notebooks/data/austin_2026_race_day.json \
  --pace hadoop/out/ml_strategy/pace.jsonl \
  --stints hadoop/out/ml_strategy/stints.jsonl \
  --neutralized-lap 22 --neutralized-loss 10 \
  --output spark/out/ml_strategy/austin_2026.json
```

For Hadoop Streaming on the VM, use the archive command above and merge its reducer parts into the two input files. The pace and stint flags accept JSON Lines or gzip files. The default Weekend Briefing bundle supplies practice summaries exported from the weekend reducer. The event file supplies dated inventory, grid, mandatory compounds and green-flag pit loss. The neutralized stop is a hypothetical reduced pit loss on a specified lap. The report also includes dry clean-air and historical traffic scenarios. See the [four-race replay](../notebooks/strategy_backtest_2026.ipynb) for measured results.

For the physical-compound experiment, add the verified nomination lookup and explicitly choose the opening tyres to evaluate:

```sh
python spark/run_ml_strategy.py \
  --event notebooks/data/austin_2026_race_day.json \
  --pace hadoop/out/ml_strategy/pace.jsonl --stints hadoop/out/ml_strategy/stints.jsonl \
  --nominations notebooks/data/compound_nominations_2026.json \
  --opening VER=SOFT HAD=SOFT --output spark/out/ml_strategy/austin_2026_physical.json
```

The physical model fits changes in relative lap pace by C-code and tyre age. It removes shared race-phase pace within each team and five-lap bucket. Its scores are relative seconds for comparing strategies. The report includes alternative opening-tyre pairs. The notebook also compares an unrestricted search and an Austin sensitivity run using published pre-race wear estimates.

## Run Weekend Briefing

Normalize existing OpenF1 downloads. Repeat `--source` for additional pre-cutoff feeds. To fetch or reuse Sprint race feeds for the first source, pass `--sprints-cache DIR`. Pass later observed sessions through `--observed-source` to publish them separately from forecast inputs.

```sh
.venv/fastf1-online/bin/python data/prepare_weekend_briefing.py \
  --source "$HOME/Downloads/F1 Strategy Lab/weekend_data" \
  --source hadoop/out/weekend-sprints \
  --observed-source "$HOME/Downloads/F1 Strategy Lab/practice_2026" \
  --output hadoop/out/weekend-input
```

Copy the prepared lap file into HDFS, then run:

```sh
bash hadoop/run_mapreduce.sh hdfs weekend \
  /f1/archive/weekend-briefing-observed-2026/laps.jsonl /f1/out/weekend-briefing
hdfs dfs -getmerge /f1/out/weekend-briefing/weekend_briefing/part-* summary.jsonl
```

Pass the HDFS weekend archive and the reducer directory ending in `weekend_briefing` to the [dashboard publication job](../dashboard/README.md).
