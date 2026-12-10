"""Normalize downloaded OpenF1 sessions for the weekend briefing job."""

import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
from statistics import median

from fill_openf1 import control_records, team_key
from openf1_download import OpenF1
from prepare_hadoop import AUSTIN_WEEKEND, write_jsonl


SESSION_ORDER = ("Practice 1", "Practice 2", "Practice 3", "Sprint Qualifying", "Sprint", "Qualifying")
CUTOFF = datetime.combine(AUSTIN_WEEKEND, datetime.min.time(), timezone.utc)


def read_rows(path):
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def start(value):
    return datetime.fromisoformat(value)


def positive(value):
    return isinstance(value, (int, float)) and isfinite(value) and value > 0


def fetch_sprint_feed(api, cache, endpoint, keys):
    path = cache / endpoint / ("-".join(map(str, keys)) + ".json")
    api.get(endpoint, {"session_key": keys}, path)
    rows = json.loads(path.read_text())
    found = {row["session_key"] for row in rows}
    if not found.issubset(keys):
        raise ValueError(f"Unexpected session in {endpoint}")
    if len(keys) > 1:
        for key in set(keys) - found:
            rows.extend(fetch_sprint_feed(api, cache, endpoint, [key]))
    return rows


def fill_sprints(source, output):
    weekends = {row["meeting_key"]: row for row in read_rows(source / "sessions.jsonl")}
    selected = {}
    for path in sorted((source / ".openf1").glob("catalog-*.json")):
        catalog = json.loads(path.read_text())
        for row in catalog:
            if row["session_name"] != "Sprint" or row.get("is_cancelled") or row["meeting_key"] not in weekends:
                continue
            weekend = weekends[row["meeting_key"]]
            if datetime.fromisoformat(row["date_end"]).date() >= AUSTIN_WEEKEND:
                raise ValueError("Sprint crosses the Austin 2026 cutoff")
            selected[row["session_key"]] = {
                **row, "archive_race_id": weekend["archive_race_id"], "event_name": weekend["event_name"],
                "source": "OpenF1",
            }
    cache = output / ".openf1"
    cache.mkdir(parents=True, exist_ok=True)
    api = OpenF1(cache)
    for endpoint in ("laps", "drivers", "session_result", "stints", "race_control"):
        keys = sorted(selected)
        rows = []
        for offset in range(0, len(keys), 3):
            rows.extend(fetch_sprint_feed(api, cache, endpoint, keys[offset:offset + 3]))
        write_jsonl(output / f"{endpoint}.jsonl", rows)
        print(f"{endpoint}: {len(rows)} rows for sprint races", flush=True)
    write_jsonl(output / "sessions.jsonl", list(selected.values()))


def normalize_laps(session, source_laps, stints, drivers, messages):
    by_driver = defaultdict(list)
    for stint in stints:
        by_driver[stint["driver_number"]].append(stint)
    ordered = sorted(source_laps, key=lambda row: (row["driver_number"], row["lap_number"]))
    index = {(row["driver_number"], row["lap_number"]): row for row in ordered}
    if len(index) != len(ordered):
        raise ValueError(f"Duplicate OpenF1 laps in {session['session_id']}")
    origin = start(session["scheduled_start_utc"])
    sprint = session["session_type"] == "Sprint"
    flags = control_records(sorted(messages, key=lambda row: row["date"]), session["session_id"], origin) if sprint else []
    flag_times = [row["time_s"] for row in flags]
    for raw in ordered:
        driver, number = raw["driver_number"], raw["lap_number"]
        time = raw["lap_duration"]
        sectors = [raw[f"duration_sector_{i}"] for i in (1, 2, 3)]
        segments = {code for i in (1, 2, 3) for code in (raw.get(f"segments_sector_{i}") or [])}
        eligible = (
            positive(time) and all(map(positive, sectors)) and abs(sum(sectors) - time) <= 0.01
            and not raw["is_pit_out_lap"] and 2064 not in segments
        )
        if sprint:
            next_lap = index.get((driver, number + 1), {})
            eligible = eligible and number > 1 and not next_lap.get("is_pit_out_lap")
            if eligible and flags:
                when = (start(raw["date_start"]) - origin).total_seconds() if raw["date_start"] else None
                left = bisect_right(flag_times, when) - 1 if when is not None else -1
                eligible = left >= 0 and all(row["track_status"] == "1"
                    for row in flags[left:bisect_right(flag_times, when + time)])
        stint = max((item for item in by_driver[driver] if item["lap_start"] is not None
                     and item["lap_start"] <= number <= (item["lap_end"] or number)),
                    key=lambda item: item["stint_number"], default={})
        entrant = drivers[driver]
        practice = session["session_type"].startswith("Practice ")
        next_lap = index.get((driver, number + 1), {})
        yield {
            "session_id": session["session_id"], "driver_number": str(driver), "team_id": entrant["team_id"],
            "lap_number": number, "lap_time_s": time, "eligible": bool(eligible),
            "practice_wear_eligible": bool(practice and eligible and number > 1
                                           and next_lap and not next_lap.get("is_pit_out_lap")),
            **{f"sector_{i}_s": value for i, value in enumerate(sectors, 1) if practice and positive(value)},
            "stint": stint.get("stint_number"), "compound": stint.get("compound"),
            "tire_age_laps": number - stint["lap_start"] + stint["tyre_age_at_start"] + 1
            if stint and stint.get("tyre_age_at_start") is not None else None,
        }


def run(archive, sources, output, observed_sources=()):
    race_index = {row["session_id"]: row for row in read_rows(archive / "sessions.jsonl")}
    known_teams = {''.join(c for c in row["team_name"].casefold() if c.isascii() and c.isalnum()): row["team_id"]
                   for row in read_rows(archive / "entrants.jsonl")}
    sessions, entrants, laps = [], [], []
    inputs = {}
    feeds = {name: defaultdict(list) for name in ("laps", "drivers", "stints", "session_result", "race_control", "weather")}
    for directory, observed in [(path, False) for path in sources] + [(path, True) for path in observed_sources]:
        anchors = {}
        if observed:
            for catalog in (directory / ".openf1").glob("catalog-*.json"):
                for row in json.loads(catalog.read_text(encoding="utf-8")):
                    if row["session_name"] == "Race" and not row.get("is_cancelled"):
                        anchors[row["meeting_key"]] = row
        for name, sessions_by_key in feeds.items():
            incoming = defaultdict(list)
            for row in read_rows(directory / f"{name}.jsonl"):
                incoming[row["session_key"]].append(row)
            sessions_by_key.update(incoming)
        for raw in read_rows(directory / "sessions.jsonl"):
            key, name = raw["session_key"], raw["session_name"]
            if key in inputs and raw != inputs[key][0]:
                raise ValueError(f"Conflicting session metadata: {key}")
            inputs[key] = (raw, observed, anchors.get(raw["meeting_key"]))

    for key, (raw, observed, anchor) in inputs.items():
        name = raw["session_name"]
        race = race_index.get(raw["archive_race_id"])
        if race is None and observed and anchor:
            race = {
                "scheduled_start_utc": anchor["date_start"], "fastf1_circuit_key": anchor["circuit_key"],
                "season": anchor["year"], "circuit_name": anchor["circuit_short_name"], "event_name": raw["event_name"],
            }
        if race is None:
            raise ValueError(f"Missing race edition for session {key}")
        race_start = start(race["scheduled_start_utc"])
        session_start, session_end = start(raw["date_start"]), start(raw["date_end"])
        if (name not in SESSION_ORDER or raw.get("is_cancelled")
                or raw["circuit_key"] != race["fastf1_circuit_key"] or raw["year"] != race["season"]
                or not race_start - timedelta(days=4) <= session_start < session_end <= race_start
                or (not observed and (race_start >= CUTOFF or (raw["year"] == 2026 and raw["circuit_key"] == 9)))):
            raise ValueError(f"Invalid session or cutoff violation: {key}")
        temperatures = [row["track_temperature"] for row in feeds["weather"][key]
                        if session_start <= start(row["date"]) <= session_end and row.get("track_temperature") is not None]
        session = {
            "session_id": f"openf1-{key}", "race_id": raw["archive_race_id"],
            "edition_key": f"{race['fastf1_circuit_key']}:{race['scheduled_start_utc'][:10]}",
            "session_type": name, "scheduled_start_utc": raw["date_start"], "scheduled_end_utc": raw["date_end"],
            "season": raw["year"], "source": "OpenF1", "circuit_name": race["circuit_name"],
            "event_name": race["event_name"], "median_track_c": round(median(temperatures), 1) if temperatures else None,
        }
        results = {row["driver_number"]: row for row in feeds["session_result"][key]}
        drivers = {}
        for row in feeds["drivers"][key]:
            number = row["driver_number"]
            result = results.get(number, {})
            name = row["team_name"] or "Unknown team"
            duration = result.get("duration")
            drivers[number] = {
                "session_id": session["session_id"], "driver_number": str(number),
                "driver_code": row["name_acronym"] or str(number),
                "team_id": team_key(name, known_teams), "team_name": name,
                "position": result.get("position"), "qualifying_times": duration if isinstance(duration, list) else None,
            }
        session_laps = list(normalize_laps(session, feeds["laps"][key], feeds["stints"][key],
                                          drivers, feeds["race_control"][key]))
        if not session_laps:
            continue
        sessions.append(session)
        entrants.extend(drivers.values())
        laps.extend(session_laps)
    if not sessions:
        raise ValueError("No weekend sessions were prepared")
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("sessions", sessions), ("entrants", entrants), ("laps", laps)):
        write_jsonl(output / f"{name}.jsonl", rows)
    print(f"Prepared {len(laps):,} laps in {len(sessions)} sessions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/hadoop_ready"))
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--observed-source", type=Path, action="append", default=[], help="Additional observed Weekend Briefing feeds, separate from the forecast archive.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sprints-cache", type=Path, help="Download or reuse sprint feeds for the first source.")
    args = parser.parse_args()
    if args.sprints_cache:
        fill_sprints(args.source[0], args.sprints_cache)
        args.source.append(args.sprints_cache)
    run(args.archive, args.source, args.output, args.observed_source)
