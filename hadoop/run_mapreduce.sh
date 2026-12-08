#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 4 || ! "$1" =~ ^(local|hdfs)$ || ! "$2" =~ ^(pilot|races|weekend)$ ]]; then
  echo "Usage: bash $0 <local|hdfs> <pilot|races|weekend> <lap input> <output directory>" >&2
  exit 2
fi

root="$(cd "$(dirname "$0")" && pwd)"
backend="$1"
scope="$2"
input="$3"
output="$4"
strategy=0
if [[ "$scope" == races ]]; then strategy=1; fi

if [[ "$backend" == hdfs ]]; then
  jar="$(find "${HADOOP_HOME:?Set HADOOP_HOME}/share/hadoop/tools/lib" -name 'hadoop-streaming-*.jar' -print -quit)"
  test -n "$jar"
else
  shopt -s nullglob
  inputs=("$input")
  if [[ -d "$input" ]]; then inputs=("$input"/*.jsonl); fi
  if (( ${#inputs[@]} == 0 )); then
    echo "No JSONL lap files in $input" >&2
    exit 1
  fi
  mkdir -p "$output"
fi

run_job() {
  local job="$1" fields="$2" name="$3"
  local -a mapper reducer
  local files
  if [[ "$job" == weekend_briefing ]]; then
    mapper=(weekend_briefing.py map)
    reducer=(weekend_briefing.py reduce)
    files="$root/weekend_briefing.py"
  else
    mapper=("$job/mapper.py")
    reducer=("$job/reducer.py")
    files="$root/$job/mapper.py,$root/$job/reducer.py"
  fi
  if [[ "$backend" == local ]]; then
    cat "${inputs[@]}" \
      | F1_STRATEGY_METRICS="$strategy" python3 "$root/${mapper[0]}" "${mapper[@]:1}" \
      | LC_ALL=C sort -t $'\t' "-k1,$fields" \
      | python3 "$root/${reducer[0]}" "${reducer[@]:1}" > "$output/$name.jsonl"
  else
    local destination="$output/$job"
    local -a mapcmd=("python3" "${mapper[0]##*/}" "${mapper[@]:1}")
    local -a reducecmd=("python3" "${reducer[0]##*/}" "${reducer[@]:1}")
    hadoop jar "$jar" -D "mapreduce.framework.name=${F1_MAPREDUCE_FRAMEWORK:-local}" -D mapreduce.local.map.tasks.maximum=4 \
      -D "stream.num.map.output.key.fields=$fields" -D "mapreduce.job.name=$job" \
      -files "$files" -cmdenv "F1_STRATEGY_METRICS=$strategy" \
      -mapper "${mapcmd[*]}" -reducer "${reducecmd[*]}" -input "$input" -output "$destination"
    hdfs dfs -test -e "$destination/_SUCCESS"
  fi
}

if [[ "$scope" == weekend ]]; then
  run_job weekend_briefing 1 summary
else
  run_job stint_summary 3 stints
  run_job pace_analysis 5 pace
fi

if [[ "$scope" == pilot && "$backend" == local ]]; then
  python3 "$root/stint_summary/verify_pilot.py" --output "$output/stints.jsonl" --manifest "$root/../data/pilot/manifest.json"
  python3 "$root/pace_analysis/verify_pace.py" --output "$output/pace.jsonl" --manifest "$root/../data/pilot/manifest.json"
fi
