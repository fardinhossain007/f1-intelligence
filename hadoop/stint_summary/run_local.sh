#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-$ROOT_DIR/hadoop/out/stint_summary}"
mkdir -p "$OUT_DIR"
OUT_FILE="$OUT_DIR/part-00000.jsonl"

cat "$ROOT_DIR"/data/pilot/laps/*.jsonl \
  | python3 "$ROOT_DIR/hadoop/stint_summary/mapper.py" \
  | LC_ALL=C sort -t $'\t' -k1,3 \
  | python3 "$ROOT_DIR/hadoop/stint_summary/reducer.py" \
  > "$OUT_FILE"

python3 "$ROOT_DIR/hadoop/stint_summary/verify_pilot.py" \
  --output "$OUT_FILE" \
  --manifest "$ROOT_DIR/data/pilot/manifest.json"

python3 "$ROOT_DIR/hadoop/export_dashboard_data.py" \
  --stints "$OUT_FILE" \
  --pilot-dir "$ROOT_DIR/data/pilot" \
  --out-dir "$ROOT_DIR/dashboard/data"
