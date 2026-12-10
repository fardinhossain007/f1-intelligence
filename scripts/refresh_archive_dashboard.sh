#!/usr/bin/env bash
set -euo pipefail

mode="${1:-}"
if (( $# > 0 )); then shift; fi

usage() {
  cat >&2 <<'USAGE'
Usage:
  bash scripts/refresh_archive_dashboard.sh publish RACE_ARCHIVE RACE_RESULTS WEEKEND_ARCHIVE WEEKEND_RESULTS TARGETS RELEASE
  bash scripts/refresh_archive_dashboard.sh pull RELEASE [SSH_HOST]
USAGE
  exit 2
}

case "$mode" in
  publish) [[ $# == 6 ]] || usage ;;
  stream) [[ $# == 1 ]] || usage ;;
  pull) [[ $# == 1 || $# == 2 ]] || usage ;;
  *) usage ;;
esac
if [[ "$mode" != stream ]]; then
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fi

if [[ "$mode" == publish || "$mode" == stream || $# == 1 ]]; then
  if ! command -v hdfs >/dev/null && [[ -f "$HOME/f1-hadoop-lab/env.sh" ]]; then
    source "$HOME/f1-hadoop-lab/env.sh"
  fi
  command -v hdfs >/dev/null || { echo "Load the Hadoop VM environment first." >&2; exit 1; }
fi

if [[ "$mode" == publish ]]; then
  archive="$1"
  results="$2"
  weekend="$3"
  weekend_results="$4"
  targets="$5"
  release="$6"
  for path in "$@"; do
    [[ "$path" =~ ^/[a-zA-Z0-9_./-]+$ && "$path" != */ && "$path" != *..* ]] || usage
  done
  if hdfs dfs -test -e "$release"; then
    echo "Choose a new HDFS release path. Already exists: $release" >&2
    exit 1
  fi

  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' EXIT
  mkdir "$stage/bundles" "$stage/weekend"
  for job in "$results/stint_summary" "$results/pace_analysis" "$weekend_results"; do
    hdfs dfs -test -e "$job/_SUCCESS"
  done
  hdfs dfs -get "$archive" "$stage/archive"
  hdfs dfs -get "$weekend/sessions.jsonl" "$weekend/entrants.jsonl" "$stage/weekend/"
  hdfs dfs -get "$targets" "$stage/targets"
  hdfs dfs -getmerge "$results/stint_summary/part-*" "$stage/stints.jsonl"
  hdfs dfs -getmerge "$results/pace_analysis/part-*" "$stage/pace.jsonl"
  hdfs dfs -getmerge "$weekend_results/part-*" "$stage/weekend.jsonl"

  python="${F1_DASHBOARD_PYTHON:-python3}"
  "$python" "$root/hadoop/export_dashboard_data.py" --archive "$stage/archive" \
    --stints "$stage/stints.jsonl" --pace "$stage/pace.jsonl" --out-dir "$stage/bundles"
  "$python" "$root/hadoop/export_weekend_briefing.py" --source "$stage/weekend" \
    --summaries "$stage/weekend.jsonl" --output "$stage/bundles/weekend_briefing.js"
  "$python" "$root/spark/build_strategy_forecast.py" --archive "$stage/archive" --target "$stage/targets" \
    --stints "$stage/stints.jsonl" --pace "$stage/pace.jsonl" --weekend "$stage/bundles/weekend_briefing.js" \
    --output "$stage/legacy_strategy.js"
  "$python" "$root/spark/strategy_planner.py" --archive "$stage/archive" --targets "$stage/targets" \
    --stints "$stage/stints.jsonl" --pace "$stage/pace.jsonl" --weekend "$stage/bundles/weekend_briefing.js" \
    --legacy "$stage/legacy_strategy.js" --archive-bundle "$stage/bundles/archive_dashboard.js" \
    --output "$stage/strategy_report.json" --hdfs-sources "$archive" "$results" "$weekend" "$weekend_results" "$targets"
  "$python" "$root/data/export_telemetry.py" --archive "$stage/archive" \
    --output "$stage/bundles/telemetry" --workers "${F1_TELEMETRY_WORKERS:-4}"
  parent="${release%/*}"
  hdfs dfs -mkdir -p "${parent:-/}"
  hdfs dfs -mkdir "$release"
  hdfs dfs -put "$stage/strategy_report.json" "$release/"
  hdfs dfs -get "$release/strategy_report.json" "$stage/bundles/strategy_report.json"
  "$python" "$root/spark/strategy_planner.py" --export-browser "$stage/bundles/strategy_report.json" \
    "$stage/bundles/strategy_forecast.js"
  python3 "$root/scripts/dashboard_release.py" manifest "$stage/bundles" "$@"
  hdfs dfs -put "$stage/bundles/"*.js "$stage/bundles/telemetry" "$release/"
  hdfs dfs -put "$stage/bundles/manifest.json" "$release/"
  echo "Published dashboard to HDFS at $release"
  exit
fi

release="$1"
[[ "$release" =~ ^/[a-zA-Z0-9_./-]+$ && "$release" != */ && "$release" != *..* ]] || usage
if [[ "$mode" == stream ]]; then
  hdfs dfs -test -e "$release/manifest.json"
  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' EXIT
  hdfs dfs -get "$release" "$stage/release"
  tar -cf - -C "$stage/release" .
  exit
fi

mkdir -p "$root/dashboard/data/.hadoop-versions"
stage="$(mktemp -d "$root/dashboard/data/.hadoop-versions/release.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
if [[ $# == 2 ]]; then
  ssh_args=(-p "${F1_HADOOP_SSH_PORT:-22}")
  if [[ -n "${F1_HADOOP_SSH_IDENTITY:-}" ]]; then
    ssh_args+=(-i "$F1_HADOOP_SSH_IDENTITY")
  fi
  ssh "${ssh_args[@]}" "$2" "bash -s -- stream $release" < "${BASH_SOURCE[0]}" | tar -xf - -C "$stage"
else
  bash "${BASH_SOURCE[0]}" stream "$release" | tar -xf - -C "$stage"
fi
python3 "$root/scripts/dashboard_release.py" activate "$stage" "$release"
trap - EXIT
