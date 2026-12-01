#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HADOOP_HOME="${HADOOP_HOME:-$HOME/Downloads/hadoop-3.4.2}"
HADOOP_BIN="$HADOOP_HOME/bin/hadoop"
HDFS_BIN="$HADOOP_HOME/bin/hdfs"

STREAMING_JAR="$(find "$HADOOP_HOME/share/hadoop/tools/lib" -maxdepth 1 -name 'hadoop-streaming-*.jar' | head -n 1)"
if [[ -z "$STREAMING_JAR" ]]; then
  echo "Could not find hadoop-streaming-*.jar under $HADOOP_HOME/share/hadoop/tools/lib" >&2
  exit 1
fi

DEFAULT_FS="$("$HDFS_BIN" getconf -confKey fs.defaultFS 2>/dev/null || echo "file:///")"
LOCAL_OUT="$ROOT_DIR/hadoop/out/pace_analysis_hadoop"

if [[ "$DEFAULT_FS" == file://* ]]; then
  echo "Running Hadoop Streaming Job 2 (pace_analysis) in standalone mode ($DEFAULT_FS)..."
  rm -rf "$LOCAL_OUT"
  "$HADOOP_BIN" jar "$STREAMING_JAR" \
    -D stream.num.map.output.key.fields=5 \
    -D mapreduce.job.name="f1-pace-analysis" \
    -files "$ROOT_DIR/hadoop/pace_analysis/mapper.py,$ROOT_DIR/hadoop/pace_analysis/reducer.py" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input "$ROOT_DIR/data/pilot/laps" \
    -output "$LOCAL_OUT"
else
  echo "Running Hadoop Streaming Job 2 (pace_analysis) in HDFS mode ($DEFAULT_FS)..."
  HDFS_INPUT="/f1/pilot/laps"
  HDFS_OUTPUT="/f1/out/pace_analysis"

  "$HDFS_BIN" dfs -mkdir -p "$HDFS_INPUT"
  "$HDFS_BIN" dfs -put -f "$ROOT_DIR"/data/pilot/laps/*.jsonl "$HDFS_INPUT/"
  "$HDFS_BIN" dfs -rm -r -f "$HDFS_OUTPUT"

  "$HADOOP_BIN" jar "$STREAMING_JAR" \
    -D stream.num.map.output.key.fields=5 \
    -D mapreduce.job.name="f1-pace-analysis" \
    -files "$ROOT_DIR/hadoop/pace_analysis/mapper.py,$ROOT_DIR/hadoop/pace_analysis/reducer.py" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input "$HDFS_INPUT" \
    -output "$HDFS_OUTPUT"

  rm -rf "$LOCAL_OUT"
  mkdir -p "$LOCAL_OUT"
  "$HDFS_BIN" dfs -get "$HDFS_OUTPUT/part-*" "$LOCAL_OUT/"
fi

python3 "$ROOT_DIR/hadoop/pace_analysis/verify_pace.py" \
  --output "$LOCAL_OUT" \
  --manifest "$ROOT_DIR/data/pilot/manifest.json"

python3 "$ROOT_DIR/hadoop/export_dashboard_data.py" \
  --pace "$LOCAL_OUT" \
  --pilot-dir "$ROOT_DIR/data/pilot" \
  --out-dir "$ROOT_DIR/dashboard/data"
