"""Hadoop Streaming stages for practice, qualifying, and sprint briefing metrics."""

from collections import defaultdict
from itertools import groupby
import json
from statistics import median
import sys


def metrics(rows):
    times = [row["lap_time_s"] for row in rows if row["eligible"]]
    return {
        "laps": len(rows), "timed_laps": len(times),
        "best_s": round(min(times), 3) if times else None,
        "median_s": round(median(times), 3) if times else None,
    }


def summarize(rows):
    teams, drivers, race_laps = defaultdict(list), defaultdict(list), defaultdict(lambda: defaultdict(list))
    for row in rows:
        teams[row["team_id"]].append(row)
        drivers[row["driver_number"]].append(row)
        if row["eligible"]:
            race_laps[row["team_id"]][row["lap_number"]].append(row["lap_time_s"])
    return {
        "lap_count": len(rows),
        "teams": {key: {**metrics(team), "pace_by_lap": [
            {"lap": number, "median_s": round(median(times), 3)}
            for number, times in sorted(race_laps[key].items())
        ]} for key, team in teams.items()},
        "drivers": {key: {**metrics(driver), "practice_pace": practice_pace(driver), "runs": [
            {"compound": stint[0]["compound"], **metrics(stint)}
            for _, laps in groupby(sorted((lap for lap in driver if lap["stint"] is not None),
                                          key=lambda lap: lap["stint"]), key=lambda lap: lap["stint"])
            if (stint := list(laps))
        ]} for key, driver in drivers.items()},
    }


def practice_pace(driver):
    cells = defaultdict(list)
    for lap in driver:
        age = lap.get("tire_age_laps")
        compound = lap["compound"]
        if lap["eligible"] and compound in {"SOFT", "MEDIUM", "HARD"} and age is not None and 3 <= age <= 10:
            cells[compound, age].append(lap["lap_time_s"])
    return [{"compound": compound, "age": age, "n": len(times), "median_s": round(median(times), 3)}
            for (compound, age), times in sorted(cells.items())]


def map_laps():
    for line in sys.stdin:
        lap = json.loads(line)
        print(f"{lap['session_id']}\t{json.dumps(lap, separators=(',', ':'))}")


def reduce_sessions():
    entries = (line.rstrip("\n").split("\t", 1) for line in sys.stdin)
    for session_id, rows in groupby(entries, key=lambda item: item[0]):
        summary = summarize([json.loads(payload) for _, payload in rows])
        print(json.dumps({"session_id": session_id, **summary}, separators=(",", ":")))


if __name__ == "__main__":
    {"map": map_laps, "reduce": reduce_sessions}[sys.argv[1]]()
