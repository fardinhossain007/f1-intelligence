#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
  echo "Usage: bash $0 <HDFS laps.jsonl> <new HDFS output directory>" >&2
  exit 2
fi

root="$(cd "$(dirname "$0")" && pwd)"
jar="$(find "${HADOOP_HOME:?Set HADOOP_HOME first}/share/hadoop/tools/lib" -name 'hadoop-streaming-*.jar' -print -quit)"
test -n "$jar"
hadoop jar "$jar" -D mapreduce.framework.name=local -D mapreduce.job.name=weekend-briefing \
  -files "$root/weekend_briefing.py" -mapper 'python3 weekend_briefing.py map' \
  -reducer 'python3 weekend_briefing.py reduce' -input "$1" -output "$2"
hdfs dfs -test -e "$2/_SUCCESS"
