"""Publish MapReduce weekend summaries for the local dashboard."""

import argparse
from collections import defaultdict
import json
from pathlib import Path


def rows(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def run(source, summaries, output):
    metrics = {row["session_id"]: row for row in rows(summaries)}
    entrants = defaultdict(list)
    for row in rows(source / "entrants.jsonl"):
        entrants[row["session_id"]].append(row)
    sessions = list(rows(source / "sessions.jsonl"))
    if set(metrics) != {row["session_id"] for row in sessions}:
        raise ValueError("MapReduce did not return exactly the prepared session IDs")
    editions = defaultdict(list)
    for session in sorted(sessions, key=lambda row: row["scheduled_start_utc"]):
        sid = session["session_id"]
        summary = metrics[sid]
        drivers = [{**driver, **summary["drivers"].get(driver["driver_number"], {})}
                   for driver in entrants[sid]]
        names = {driver["team_id"]: driver["team_name"] for driver in drivers}
        teams = {key: {**values, "team_id": key, "team_name": names[key]} for key, values in summary["teams"].items()}
        editions[session["edition_key"]].append({**session, "teams": teams, "drivers": drivers})
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = output.with_suffix(".tmp")
    pending.write_text("window.F1_WEEKEND_BRIEFING = " + json.dumps(editions, separators=(",", ":")) + ";\n",
                       encoding="utf-8")
    pending.replace(output)
    print(f"Published {len(sessions)} sessions from {len(editions)} race weekends")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--summaries", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("dashboard/data/weekend_briefing.js"))
    args = parser.parse_args()
    run(args.source, args.summaries, args.output)
