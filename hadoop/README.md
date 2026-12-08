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

## Weekend Briefing sessions

`data/prepare_weekend_briefing.py` takes the OpenF1 weekend download via `--source` and links each session to its archived race edition. Use `data/fill_weekend_sprints.py SOURCE OUTPUT` to supplement a download that has Sprint Qualifying with the Sprint race feeds for those same weekends, then pass the supplemental directory as another `--source`. Keep the existing Austin 2026 cutoff.

Prepare the normalized input on the Mac:

```sh
.venv/fastf1-online/bin/python data/prepare_weekend_briefing.py \
  --source "$HOME/Downloads/F1 Strategy Lab/weekend_data" \
  --source hadoop/out/weekend-sprints --output hadoop/out/weekend-input
```

On the VM, copy the three prepared JSONL files to HDFS and run the streaming job. The job groups all laps for each session and emits team and driver pace summaries. Sprint pace also uses the race-control flag timeline when available. Practice and qualifying pace uses the lap and sector timing checks and identifiable pit laps.

```sh
source "$HOME/f1-hadoop-lab/env.sh"
bash "$F1_HADOOP_LAB/weekend-briefing/run_weekend_briefing.sh" \
  /f1/archive/pre-austin-2026-weekend-briefing/laps.jsonl \
  /f1/out/weekend-briefing-20261207-timed
```

Download the reducer part files as one JSONL file, then run `python3 hadoop/export_weekend_briefing.py --source hadoop/out/weekend-input --summaries PATH_TO_JSONL` on the Mac to regenerate the briefing data. Use a new HDFS output path when rerunning.

Pass additional historical session downloads with `--observed-source`, for example `"$HOME/Downloads/F1 Strategy Lab/practice_2026"`. This merges duplicate practice sessions by OpenF1 session key, adds practice classifications and observed track temperature, and uses the download’s cached session catalog to link weekends missing from the race archive. Publish these sessions to Weekend Briefing separately from the pre-Austin forecast inputs.
