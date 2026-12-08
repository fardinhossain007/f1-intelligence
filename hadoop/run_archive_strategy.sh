#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")" && pwd)"
input="${1:?Pass the HDFS lap input directory}"
output="${2:?Pass a new HDFS output directory}"
jar="$(find "${HADOOP_HOME:?Set HADOOP_HOME}/share/hadoop/tools/lib" -name 'hadoop-streaming-*.jar' -print -quit)"
test -n "$jar"
run_job() {
  local job="$1" fields="$2"
  hadoop jar "$jar" -D mapreduce.framework.name=local -D mapreduce.local.map.tasks.maximum=4 \
    -D "stream.num.map.output.key.fields=$fields" -D "mapreduce.job.name=$job" \
    -files "$root/$job/mapper.py,$root/$job/reducer.py" \
    -cmdenv F1_STRATEGY_METRICS=1 -mapper 'python3 mapper.py' -reducer 'python3 reducer.py' \
    -input "$input" -output "$output/$job"
}
run_job pace_analysis 5
run_job stint_summary 3
