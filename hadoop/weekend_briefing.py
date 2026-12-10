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
        "drivers": {key: {**metrics(driver), "practice_pace": practice_pace(driver),
                         "practice_sector_wear": practice_sector_wear(driver), "runs": [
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


def practice_sector_wear(driver):
    runs = defaultdict(list)
    cells = defaultdict(lambda: defaultdict(list))
    for lap in driver:
        age, stint, compound = lap.get("tire_age_laps"), lap.get("stint"), lap.get("compound")
        if not lap.get("practice_wear_eligible") or stint is None or compound not in {"SOFT", "MEDIUM", "HARD"} or not age or age <= 0:
            continue
        runs[stint, compound].append(lap)
    for (stint, compound), laps in runs.items():
        times = sorted(lap["lap_time_s"] for lap in laps)
        # A slow cool-down lap can pass the timing checks without measuring wear.
        typical = median(times[:max(1, (len(times) + 1) // 2)])
        for lap in laps:
            if lap["lap_time_s"] > typical + 2:
                continue
            for number in (1, 2, 3):
                time = lap.get(f"sector_{number}_s")
                if time is not None:
                    cells[stint, compound, lap["tire_age_laps"]][f"s{number}"].append(time)
    return [{"stint": stint, "compound": compound, "age": age, "sectors": {
        sector: {"n": len(times), "median_s": round(median(times), 4)}
        for sector, times in sectors.items()
    }} for (stint, compound, age), sectors in sorted(cells.items())]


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
