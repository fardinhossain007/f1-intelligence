#!/usr/bin/env python3
"""Convert pilot JSONL tables into tab-delimited TSVs for Apache Pig / Hive."""

import json
from pathlib import Path


def write_tsv(out_path: Path, rows: list[list[object]]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\t".join("" if v is None else str(v) for v in row) for row in rows]
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    pilot = root / "data/pilot"
    tsv_dir = root / "pig/tsv"

    sessions = load_jsonl(pilot / "sessions.jsonl")
    write_tsv(
        tsv_dir / "sessions.tsv",
        [
            [s["session_id"], s["circuit_id"], s["circuit_name"], s["event_name"], s["season"], s["round"], s["race_laps"]]
            for s in sessions
        ],
    )

    entrants = load_jsonl(pilot / "entrants.jsonl")
    write_tsv(
        tsv_dir / "entrants.tsv",
        [
            [e["entrant_id"], e["session_id"], e["driver_number"], e["driver_code"], e["team_id"], e["team_name"]]
            for e in entrants
        ],
    )

    pit_visits = load_jsonl(pilot / "pit_visits.jsonl")
    write_tsv(
        tsv_dir / "pit_visits.tsv",
        [
            [
                p["session_id"],
                p["entrant_id"],
                p["entry_lap"],
                p["exit_lap"],
                p["pit_lane_elapsed_s"],
                p["compound_before"],
                p["compound_after"],
                p["pairing"],
            ]
            for p in pit_visits
        ],
    )

    lap_rows: list[list[object]] = []
    for lap_file in sorted((pilot / "laps").glob("*.jsonl")):
        for l in load_jsonl(lap_file):
            lap_rows.append(
                [
                    l["session_id"],
                    l["entrant_id"],
                    l["lap_number"],
                    l["lap_time_s"],
                    l["sector_1_s"],
                    l["sector_2_s"],
                    l["sector_3_s"],
                    l["stint"],
                    l["compound"],
                    l["tire_age_laps"],
                    1 if l.get("clean_lap") else 0,
                ]
            )
    write_tsv(tsv_dir / "laps.tsv", lap_rows)
    print(f"Prepared TSVs in {tsv_dir} ({len(lap_rows)} laps, {len(entrants)} entrants, {len(pit_visits)} pits)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
