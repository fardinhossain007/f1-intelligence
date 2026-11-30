#!/usr/bin/env python3
"""Verify pace_analysis MapReduce output against data/pilot/manifest.json."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Hadoop pace analysis output.")
    parser.add_argument("--output", type=Path, required=True, help="Output file or directory.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("data/pilot/manifest.json"),
        help="Path to pilot manifest.json.",
    )
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    expected_sessions = manifest["sessions"]

    if args.output.is_dir():
        files = sorted(
            p
            for p in args.output.iterdir()
            if p.is_file() and not p.name.startswith("_") and not p.name.startswith(".")
        )
    else:
        files = [args.output]

    rows: list[dict] = []
    for file_path in files:
        for line in file_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    lap_pace_by_team: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    tire_age_by_team: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    sector_teams: dict[str, set[str]] = defaultdict(set)

    for r in rows:
        m = r["metric_type"]
        sid = r["session_id"]
        tid = r["team_id"]
        if m == "lap_pace":
            lap_pace_by_team[sid][tid] += r["n"]
        elif m == "tire_age":
            tire_age_by_team[sid][tid] += r["n"]
        elif m == "sector_split":
            sector_teams[sid].add(tid)

    errors: list[str] = []
    for sid, expected in expected_sessions.items():
        if dict(sorted(lap_pace_by_team[sid].items())) != dict(sorted(expected["clean_laps_by_team"].items())):
            errors.append(f"{sid}: lap_pace clean_laps_by_team mismatch")

        if sum(tire_age_by_team[sid].values()) != expected["clean_tire_age_rows"]:
            errors.append(
                f"{sid}: expected {expected['clean_tire_age_rows']} tire_age rows, "
                f"got {sum(tire_age_by_team[sid].values())}"
            )

        if len(sector_teams[sid]) != expected["teams"]:
            errors.append(f"{sid}: expected {expected['teams']} sector_split teams, got {len(sector_teams[sid])}")

    if errors:
        print("PACE VERIFICATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"PACE VERIFICATION PASSED: {len(rows)} aggregated metric rows across {len(expected_sessions)} sessions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
