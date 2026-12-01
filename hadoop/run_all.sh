#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-auto}"

if [[ "$MODE" == "--local" ]]; then
  "$ROOT_DIR/hadoop/stint_summary/run_local.sh"
  "$ROOT_DIR/hadoop/pace_analysis/run_local.sh"
  STINT_OUT="$ROOT_DIR/hadoop/out/stint_summary/part-00000.jsonl"
  PACE_OUT="$ROOT_DIR/hadoop/out/pace_analysis/part-00000.jsonl"
else
  "$ROOT_DIR/hadoop/stint_summary/run_hadoop.sh"
  "$ROOT_DIR/hadoop/pace_analysis/run_hadoop.sh"
  STINT_OUT="$ROOT_DIR/hadoop/out/stint_summary_hadoop"
  PACE_OUT="$ROOT_DIR/hadoop/out/pace_analysis_hadoop"
fi

if command -v spark-submit >/dev/null 2>&1; then
  spark-submit --master local[*] "$ROOT_DIR/spark/strategy_replay.py"
else
  python3 "$ROOT_DIR/spark/strategy_replay.py" --local-fallback
fi

python3 "$ROOT_DIR/hadoop/export_dashboard_data.py" \
  --stints "$STINT_OUT" \
  --pace "$PACE_OUT" \
  --strategy "$ROOT_DIR/spark/out/strategy_replay.json" \
  --pilot-dir "$ROOT_DIR/data/pilot" \
  --out-dir "$ROOT_DIR/dashboard/data"
