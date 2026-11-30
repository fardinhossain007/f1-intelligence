# Hadoop MapReduce Pipeline

This directory contains the Hadoop Streaming jobs for `f1-intelligence`.

## 1. Stint Summary (`hadoop/stint_summary`)

Groups normalized lap JSON Lines (`data/pilot/laps/*.jsonl`) by `(session_id, entrant_id, stint)` and computes per-stint metrics:

- `laps_completed`, `eligible_lap_count` (`clean_lap == true`)
- `median_lap_time_s`, `iqr_lap_time_s` (Q3 - Q1)
- `start_lap`, `end_lap`, `compound`, `starting_tire_age_laps`, `max_tire_age_laps`
- `exclusion_counts`

### Run locally (macOS / Linux without Hadoop)

```sh
./hadoop/stint_summary/run_local.sh
```

### Run on Ubuntu VM with Hadoop 3.4.2

```sh
export HADOOP_HOME="$HOME/Downloads/hadoop-3.4.2"
./hadoop/stint_summary/run_hadoop.sh
```

Both runners verify the output against `data/pilot/manifest.json`.
