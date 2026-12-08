#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
archive="${1:-$root/data/hadoop_ready}"
target="${2:-$root/data}"
mapreduce="$root/hadoop/out/archive_dashboard"
bash "$root/hadoop/run_mapreduce.sh" local races "$archive/laps" "$mapreduce"

forecast_python="${F1_FORECAST_PYTHON:-$root/.venv/fastf1-online/bin/python}"
"$forecast_python" "$root/spark/build_strategy_forecast.py" --archive "$archive" --target "$target" \
  --stints "$mapreduce/stints.jsonl" --pace "$mapreduce/pace.jsonl" --output "$root/dashboard/data/strategy_forecast.js"

python3 "$root/hadoop/export_dashboard_data.py" --pilot-dir "$archive" \
  --bundle-name archive_dashboard --stints "$mapreduce/stints.jsonl" --pace "$mapreduce/pace.jsonl"
