#!/usr/bin/env python3
"""Verify stint_summary MapReduce output against data/pilot/manifest.json."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Hadoop stint summary output.")
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path to JSONL output (file or directory of part-* files).",
    )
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
        files = sorted(p for p in args.output.iterdir() if p.is_file() and not p.name.startswith("_") and not p.name.startswith("."))
    else:
        files = [args.output]

    rows: list[dict] = []
    for file_path in files:
        for line in file_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    by_session: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_session[row["session_id"]].append(row)

    errors: list[str] = []
    for session_id, expected in expected_sessions.items():
        session_rows = by_session.get(session_id, [])
        if len(session_rows) != expected["stints"]:
            errors.append(f"{session_id}: expected {expected['stints']} stints, got {len(session_rows)}")

        total_laps = sum(r["laps_completed"] for r in session_rows)
        if total_laps != expected["laps"]:
            errors.append(f"{session_id}: expected {expected['laps']} laps, got {total_laps}")

        clean_laps = sum(r["eligible_lap_count"] for r in session_rows)
        if clean_laps != expected["clean_laps"]:
            errors.append(f"{session_id}: expected {expected['clean_laps']} clean_laps, got {clean_laps}")

        by_team: dict[str, int] = defaultdict(int)
        for r in session_rows:
            by_team[r["team_id"]] += r["eligible_lap_count"]
        if dict(sorted(by_team.items())) != dict(sorted(expected["clean_laps_by_team"].items())):
            errors.append(
                f"{session_id}: clean_laps_by_team mismatch:\n"
                f"  expected: {dict(sorted(expected['clean_laps_by_team'].items()))}\n"
                f"  got:      {dict(sorted(by_team.items()))}"
            )

        spot = expected["spot_check_stint"]
        matches = [
            r
            for r in session_rows
            if r["driver_number"] == spot["driver_number"] and r["stint"] == spot["stint"]
        ]
        if len(matches) != 1:
            errors.append(f"{session_id}: expected 1 spot_check_stint match, got {len(matches)}")
        else:
            m = matches[0]
            if m["compound"] != spot["compound"]:
                errors.append(f"{session_id}: spot compound {m['compound']} != {spot['compound']}")
            if m["eligible_lap_count"] != spot["clean_laps"]:
                errors.append(f"{session_id}: spot clean_laps {m['eligible_lap_count']} != {spot['clean_laps']}")
            if abs(m["median_lap_time_s"] - spot["median_lap_time_s"]) > 1e-6:
                errors.append(
                    f"{session_id}: spot median {m['median_lap_time_s']} != {spot['median_lap_time_s']}"
                )

    if errors:
        print("VERIFICATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"VERIFICATION PASSED: {len(rows)} stints across {len(expected_sessions)} sessions "
        f"matched data/pilot/manifest.json."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
