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

Both runners verify the output against `data/pilot/manifest.json` and refresh `dashboard/data/`.

## 2. Pace & Tire-Age Analysis (`hadoop/pace_analysis`)

Filters clean laps and computes three aggregated metric tables in one Hadoop Streaming pass:

- `lap_pace`: team median clean-lap time per race lap
- `tire_age`: team median clean-lap time and sample count by `(compound, tire_age_laps)`
- `sector_split`: team median Sector 1, 2, and 3 times (omitting nulls per sector)

### Run locally

```sh
./hadoop/pace_analysis/run_local.sh
```

### Run on Ubuntu VM with Hadoop 3.4.2

```sh
./hadoop/pace_analysis/run_hadoop.sh
```
