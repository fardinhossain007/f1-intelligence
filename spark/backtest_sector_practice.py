"""Compare the sector wear fits against completed races in chronological order."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path

from sector_pace import SECTORS, practice_rows, sector_rows, validate_sector


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def aggregate(folds):
    count = sum(fold["n"] for fold in folds)
    if not count:
        return None
    return {"timings": count, **{
        field: sum(fold[field] * fold["n"] for fold in folds) / count
        for field in ("race_only_mae_s", "model_mae_s", "baseline_mae_s")
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sessions", "pace", "weekend", "nominations", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--before", required=True, help="Exclusive UTC race archive cutoff.")
    parser.add_argument("--team", default="red_bull", help="Team ID for the additional team-only breakdown.")
    parser.add_argument("--hdfs-source", action="append", default=[])
    args = parser.parse_args()
    cutoff = datetime.fromisoformat(args.before)
    nominations = json.loads(args.nominations.read_text(encoding="utf-8"))["hard_medium_soft"]
    sessions = {row["session_id"]: row for row in jsonl(args.sessions)
                if row["session_type"] == "Race" and row["session_id"] in nominations
                and datetime.fromisoformat(row["scheduled_start_utc"]) < cutoff}
    dates = {sid: datetime.fromisoformat(row["scheduled_start_utc"]) for sid, row in sessions.items()}
    weekend = json.loads(args.weekend.read_text(encoding="utf-8").split(" = ", 1)[1].strip().removesuffix(";"))
    practices = [row for edition in weekend.values() for row in edition
                 if row["race_id"] in dates and row.get("scheduled_end_utc")
                 and datetime.fromisoformat(row["scheduled_end_utc"]) < dates[row["race_id"]] - timedelta(minutes=30)]
    practice = practice_rows(practices, nominations, dates, None, cutoff)
    races = sector_rows(jsonl(args.pace), nominations, dates)
    scores = {sector: validate_sector(races[sector], dates, practice[sector], holdout_races=None, audit_team=args.team)
              for sector in SECTORS}
    by_race = {}
    for sector, report in scores.items():
        for fold in report["folds"]:
            by_race.setdefault(fold["race"], {})[sector] = fold
    result = {"cutoff_utc": cutoff.isoformat(), "team": args.team, "hdfs_sources": args.hdfs_source,
              "unscored": [], "races": [],
              "description": "Count-weighted absolute error against actual race sector medians, centered within team and five-lap race phase. Fits use prior races. Target practice ends at least 30 minutes before scheduled race start. Both models score identical held-out groups.",
              "by_sector": {sector: {"field": aggregate(report["folds"]),
                                     "team": aggregate([fold["team"] for fold in report["folds"] if "team" in fold])}
                            for sector, report in scores.items()}}
    for sid in sorted(dates, key=dates.__getitem__):
        metadata = {"race_id": sid, "event": sessions[sid]["event_name"], "circuit": sessions[sid]["circuit_name"]}
        if sid not in by_race:
            result["unscored"].append({**metadata, "reason": "No held-out sector groups met the prior-race coverage requirement."})
            continue
        sectors = by_race[sid]
        result["races"].append({**metadata, "sectors": sectors, "field": aggregate(sectors.values()),
                                "team": aggregate([fold["team"] for fold in sectors.values() if "team" in fold])})
    all_folds = [fold for report in scores.values() for fold in report["folds"]]
    result["overall"] = {"field": aggregate(all_folds),
                         "team": aggregate([fold["team"] for fold in all_folds if "team" in fold])}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Scored {len(result['races'])} races, with {len(result['unscored'])} unscored.")


if __name__ == "__main__":
    main()
