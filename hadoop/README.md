# Hadoop MapReduce

Use `run_mapreduce.sh` for the bundled pilot, full race archive, and weekend sessions. The same Python mapper and reducer files run locally or with Hadoop Streaming.

The [submitted reducer outputs](results/README.md) include all 131 archived races and 98 Weekend Briefing sessions.

## Run the two-race pilot

From the repository root, with Python 3 installed:

```sh
bash hadoop/run_mapreduce.sh local pilot data/pilot/laps hadoop/out/pilot
```

Both outputs are verified against [the pilot manifest](../data/pilot/manifest.json). To export the two verified races into a standalone data directory:

```sh
python3 hadoop/export_dashboard_data.py \
  --stints hadoop/out/pilot/stints.jsonl --pace hadoop/out/pilot/pace.jsonl \
  --out-dir hadoop/out/pilot/dashboard
```

## Run the archive on Hadoop

Set `HADOOP_HOME` and select an HDFS configuration. The VM runner uses Hadoop's local MapReduce execution by default and reads and writes HDFS. Set `F1_MAPREDUCE_FRAMEWORK=yarn` for a configured YARN cluster. Pass a new output directory:

```sh
bash hadoop/run_mapreduce.sh hdfs races \
  /f1/archive/pre-austin-2026-openf1/laps /f1/out/archive-strategy
```

- `stint_summary` groups by race, driver, and stint. It records stint bounds, compound, median eligible pace, lap counts, and tire ages.
- `pace_analysis` calculates team pace by lap, tire-age curves, and sector medians. The full archive also emits count-weighted strategy pace groups and lap-end times for rejoin estimates.

The output subdirectories are named after each job. Download and merge their `part-*` files for the [strategy forecast](../spark/README.md). For the dashboard refresh on a Mac, see [the dashboard guide](../dashboard/README.md).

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

On the Mac, publish the merged summary with `python3 hadoop/export_weekend_briefing.py --source hadoop/out/weekend-input --summaries summary.jsonl`.
