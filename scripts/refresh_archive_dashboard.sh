#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
archive="${1:-$root/data/hadoop_ready}"
target="${2:-$root/data}"
mapreduce="$root/hadoop/out/archive_dashboard"
mkdir -p "$mapreduce"

cat "$archive"/laps/*.jsonl \
  | python3 "$root/hadoop/stint_summary/mapper.py" \
  | LC_ALL=C sort -t $'\t' -k1,3 \
  | python3 "$root/hadoop/stint_summary/reducer.py" > "$mapreduce/stints.jsonl"

cat "$archive"/laps/*.jsonl \
  | F1_STRATEGY_METRICS=1 python3 "$root/hadoop/pace_analysis/mapper.py" \
  | LC_ALL=C sort -t $'\t' -k1,5 \
  | python3 "$root/hadoop/pace_analysis/reducer.py" > "$mapreduce/pace.jsonl"

forecast_python="${F1_FORECAST_PYTHON:-$root/.venv/fastf1-online/bin/python}"
"$forecast_python" "$root/spark/build_strategy_forecast.py" --archive "$archive" --target "$target" \
  --stints "$mapreduce/stints.jsonl" --pace "$mapreduce/pace.jsonl" --output "$root/dashboard/data/strategy_forecast.js"

python3 "$root/hadoop/export_dashboard_data.py" --pilot-dir "$archive" \
  --bundle-name archive_dashboard --stints "$mapreduce/stints.jsonl" --pace "$mapreduce/pace.jsonl"
