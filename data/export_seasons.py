#!/usr/bin/env python3
"""Export seasons or selected Grands Prix from a FastF1 cache into JSONL."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import fastf1
import pandas as pd

from export_pilot import export_conditions, export_laps, optional, pit_visits, seconds, utc, write_jsonl


def export_seasons(
    cache: Path,
    seasons: list[int],
    output: Path,
    online: bool = False,
    events: list[str] | None = None,
) -> None:
    fastf1.Cache.enable_cache(str(cache))
    if not online:
        fastf1.Cache.offline_mode(True)

    tables: defaultdict[str, list] = defaultdict(list)
    exported_sessions: list[str] = []
    selected_events = {name.casefold() for name in events or []}

    for season in seasons:
        schedule = fastf1.get_event_schedule(season, include_testing=False)
        for event_row in schedule.itertuples(index=False):
            round_no = int(event_row.RoundNumber)
            event_name = str(event_row.EventName)
            if selected_events and event_name.casefold() not in selected_events:
                continue
            session_id = f"{season}-r{round_no:02d}-race"
            try:
                session = fastf1.get_session(season, round_no, "R")
                session.load(telemetry=True, weather=True, messages=True)
                if pd.isna(session.t0_date) or session.results.empty:
                    print(f"Skipping {session_id} ({event_name}): incomplete timing/results")
                    continue

                entrants = {
                    str(row.DriverNumber): {
                        "session_id": session_id,
                        "entrant_id": f"{session_id}:{row.DriverNumber}",
                        "driver_number": str(row.DriverNumber),
                        "driver_id": optional(row.DriverId),
                        "driver_code": optional(row.Abbreviation),
                        "team_id": optional(row.TeamId),
                        "team_name": optional(row.TeamName),
                    }
                    for row in session.results.itertuples(index=False)
                }
                if not entrants or any(not r["team_id"] for r in entrants.values()):
                    print(f"Skipping {session_id} ({event_name}): incomplete entrants")
                    continue

                laps = export_laps(session, session_id, entrants)
                visits = pit_visits(laps)
                conditions = export_conditions(session, session_id)

                circuit_key = session.session_info["Meeting"]["Circuit"]["Key"]
                circuit_id = optional(session.event.get("Location"), lambda v: str(v).lower().replace(" ", "_"))
                tables[f"laps/{session_id}.jsonl"].extend(laps)
                tables["entrants.jsonl"].extend(entrants.values())
                tables["pit_visits.jsonl"].extend(visits)
                tables["conditions.jsonl"].extend(conditions)
                tables["sessions.jsonl"].append({
                    "session_id": session_id,
                    "event_id": f"{season}-r{round_no:02d}",
                    "circuit_id": circuit_id,
                    "circuit_name": str(session.event.get("Location") or event_name),
                    "fastf1_circuit_key": circuit_key,
                    "event_name": event_name,
                    "season": season,
                    "round": round_no,
                    "session_type": session.name,
                    "scheduled_start_utc": utc(session.date),
                    "session_clock_origin_utc": utc(session.t0_date),
                    "actual_start_utc": utc(session.t0_date + session.session_start_time),
                    "actual_start_session_s": seconds(session.session_start_time),
                    "race_laps": int(session.total_laps),
                    "source": "FastF1 cached timing",
                })
                exported_sessions.append(session_id)
                print(f"Exported {session_id}: {len(laps)} laps")
            except Exception as exc:
                print(f"Skipping {session_id} ({event_name}): {exc}")

    if not exported_sessions:
        raise SystemExit("No race sessions exported. Check event names and cache coverage.")
    output.mkdir(parents=True, exist_ok=True)
    for relative, rows in tables.items():
        write_jsonl(output / relative, rows)
    (output / "summary.json").write_text(
        json.dumps({"sessions": exported_sessions, "count": len(exported_sessions)}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Finished: {len(exported_sessions)} session(s) written to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("f1_cache"), help="FastF1 cache directory")
    parser.add_argument("--seasons", type=int, nargs="+", default=[2024], help="Seasons to export")
    parser.add_argument("--events", nargs="+", help="Exact Grand Prix names to include")
    parser.add_argument("--output", type=Path, default=Path("data/seasons"), help="Output directory")
    parser.add_argument("--online", action="store_true", help="Allow FastF1 network fetch if not cached")
    args = parser.parse_args()
    export_seasons(args.cache, args.seasons, args.output, online=args.online, events=args.events)
