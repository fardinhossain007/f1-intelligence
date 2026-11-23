"""Export normalized JSON Lines from a local FastF1 cache for the two-race pilot."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fastf1
import pandas as pd


RACES = (
    ("2024-r01-race", "Bahrain Grand Prix", "sakhir", "Bahrain · Sakhir"),
    ("2024-r03-race", "Australian Grand Prix", "albert-park", "Melbourne · Albert Park"),
)
COMPOUNDS = {"SOFT", "MEDIUM", "HARD", "INTERMEDIATE", "WET"}


def optional(value, convert=lambda value: value):
    return None if pd.isna(value) or value == "" else convert(value)


def seconds(value):
    if pd.isna(value):
        return None
    return pd.Timedelta(value).total_seconds()


def utc(value):
    return optional(value, lambda time: pd.Timestamp(time).tz_localize("UTC").isoformat())


def export_laps(session, session_id, entrants):
    rows = []
    for source in session.laps.itertuples(index=False):
        driver_number = str(source.DriverNumber)
        entrant = entrants[driver_number]
        lap = {
            "session_id": session_id,
            "entrant_id": entrant["entrant_id"],
            "driver_number": driver_number,
            "team_id": entrant["team_id"],
            "lap_number": int(source.LapNumber),
            "lap_start_utc": utc(source.LapStartDate),
            "lap_start_s": seconds(source.LapStartTime),
            "lap_end_s": seconds(source.Time),
            "lap_time_s": seconds(source.LapTime),
            "sector_1_s": seconds(source.Sector1Time),
            "sector_2_s": seconds(source.Sector2Time),
            "sector_3_s": seconds(source.Sector3Time),
            "stint": optional(source.Stint, int),
            "compound": source.Compound if source.Compound in COMPOUNDS else None,
            "tire_age_laps": optional(source.TyreLife, int),
            "fresh_tire": optional(source.FreshTyre, bool),
            "track_status": optional(source.TrackStatus),
            "pit_in_s": seconds(source.PitInTime),
            "pit_out_s": seconds(source.PitOutTime),
            "is_accurate": optional(source.IsAccurate, bool),
            "deleted": optional(source.Deleted, bool),
            "deleted_reason": optional(source.DeletedReason),
            "fastf1_generated": optional(source.FastF1Generated, bool),
        }
        checks = {
            "invalid_lap_time": lap["lap_time_s"] is None or lap["lap_time_s"] <= 0,
            "inaccurate": lap["is_accurate"] is not True,
            "deleted": lap["deleted"] is True,
            "opening_lap": lap["lap_number"] == 1,
            "pit_lap": lap["pit_in_s"] is not None or lap["pit_out_s"] is not None,
            "track_status_not_all_green": lap["track_status"] != "1",
            "generated": lap["fastf1_generated"] is True,
        }
        lap["exclusion_reasons"] = [reason for reason, failed in checks.items() if failed]
        lap["clean_lap"] = not lap["exclusion_reasons"]
        rows.append(lap)
    keys = {(lap["entrant_id"], lap["lap_number"]) for lap in rows}
    if not rows or len(keys) != len(rows):
        raise ValueError(f"Missing or duplicate lap records in {session_id}")
    return rows


def pit_visits(laps):
    """Pair each timed race pit entry with its next plausible exit for that driver."""
    by_driver = defaultdict(list)
    for lap in laps:
        by_driver[lap["entrant_id"]].append(lap)

    visits = []
    for driver_laps in by_driver.values():
        entries = sorted((lap for lap in driver_laps if lap["pit_in_s"] is not None),
                         key=lambda lap: lap["pit_in_s"])
        exits = [lap for lap in driver_laps if lap["pit_out_s"] is not None]
        for index, entry in enumerate(entries):
            next_entry_time = entries[index + 1]["pit_in_s"] if index + 1 < len(entries) else float("inf")
            candidates = [
                lap for lap in exits
                if entry["pit_in_s"] < lap["pit_out_s"] < next_entry_time
                and entry["lap_number"] <= lap["lap_number"] <= entry["lap_number"] + 1
            ]
            exit_lap = min(candidates, key=lambda lap: lap["pit_out_s"], default=None)
            exit_time = exit_lap["pit_out_s"] if exit_lap else None
            visits.append({
                "session_id": entry["session_id"],
                "entrant_id": entry["entrant_id"],
                "entry_lap": entry["lap_number"],
                "entry_s": entry["pit_in_s"],
                "exit_lap": exit_lap["lap_number"] if exit_lap else None,
                "exit_s": exit_time,
                "pit_lane_elapsed_s": round(exit_time - entry["pit_in_s"], 6) if exit_lap else None,
                "compound_before": entry["compound"],
                "compound_after": exit_lap["compound"] if exit_lap else None,
                "entry_lap_track_status": entry["track_status"],
                "exit_lap_track_status": exit_lap["track_status"] if exit_lap else None,
                "pairing": "paired_by_timing" if exit_lap else "unpaired_entry",
            })
    return visits


def export_conditions(session, session_id):
    weather = [{
        "session_id": session_id,
        "kind": "weather",
        "time_s": seconds(row.Time),
        "track_temp_c": optional(row.TrackTemp, float),
        "air_temp_c": optional(row.AirTemp, float),
        "rainfall": optional(row.Rainfall, bool),
    } for row in session.weather_data.itertuples(index=False)]
    track = [{
        "session_id": session_id,
        "kind": "track_status",
        "time_s": seconds(row.Time),
        "track_status": row.Status,
        "message": row.Message,
    } for row in session.track_status.itertuples(index=False)]
    return weather + track


def measure(laps, entrants, visits, conditions):
    clean = [lap for lap in laps if lap["clean_lap"]]
    clean_stint = [
        lap for lap in clean
        if lap["driver_number"] == "16" and lap["stint"] == 2
    ]
    if not clean_stint:
        raise ValueError("Missing clean laps for the Leclerc stint check")
    example_pit = next(
        visit for visit in visits
        if visit["entrant_id"] == clean_stint[0]["entrant_id"] and visit["exit_s"] is not None
    )
    team_counts = Counter(lap["team_id"] for lap in clean)
    return {
        "entrants": len(entrants),
        "teams": len({entrant["team_id"] for entrant in entrants.values()}),
        "laps": len(laps),
        "clean_laps": len(clean),
        "clean_laps_by_team": dict(sorted(team_counts.items())),
        "clean_tire_age_rows": sum(
            lap["compound"] is not None and lap["tire_age_laps"] is not None for lap in clean
        ),
        "stints": len({(lap["entrant_id"], lap["stint"]) for lap in laps if lap["stint"]}),
        "missing_lap_time_rows": sum(lap["lap_time_s"] is None for lap in laps),
        "missing_compound_rows": sum(lap["compound"] is None for lap in laps),
        "missing_tire_age_rows": sum(lap["tire_age_laps"] is None for lap in laps),
        "pit_entries": len(visits),
        "paired_pit_visits": sum(visit["exit_s"] is not None for visit in visits),
        "condition_rows": dict(Counter(row["kind"] for row in conditions)),
        "spot_check_stint": {
            "driver_number": "16",
            "stint": 2,
            "compound": clean_stint[0]["compound"],
            "clean_laps": len(clean_stint),
            "median_lap_time_s": median(lap["lap_time_s"] for lap in clean_stint),
        },
        "spot_check_pit_visit": example_pit,
    }


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    with path.open("rb") as handle:
        checksum = hashlib.file_digest(handle, "sha256").hexdigest()
    return {"rows": len(rows), "bytes": path.stat().st_size, "sha256": checksum}


def export(cache, output):
    fastf1.Cache.enable_cache(str(cache))
    fastf1.Cache.offline_mode(True)
    manifest = {"fastf1_version": fastf1.__version__, "sessions": {}, "files": {}}
    tables = defaultdict(list)

    with patch("socket.socket.connect", side_effect=AssertionError("Race data must be loaded offline")):
        for session_id, event, circuit_id, circuit_name in RACES:
            session = fastf1.get_session(2024, event, "R")
            # FastF1 derives the UTC origin for lap and conditions timestamps from telemetry.
            session.load(telemetry=True, weather=True, messages=True)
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
            if not entrants or any(not row["team_id"] for row in entrants.values()):
                raise ValueError(f"Incomplete entrant metadata for {event}")
            laps = export_laps(session, session_id, entrants)
            visits = pit_visits(laps)
            conditions = export_conditions(session, session_id)
            if not visits or {row["kind"] for row in conditions} != {"weather", "track_status"}:
                raise ValueError(f"Incomplete pit or conditions data for {event}")
            if pd.isna(session.t0_date):
                raise ValueError(f"Missing session clock origin for {event}")
            tables[f"laps/{session_id}.jsonl"].extend(laps)
            tables["entrants.jsonl"].extend(entrants.values())
            tables["pit_visits.jsonl"].extend(visits)
            tables["conditions.jsonl"].extend(conditions)
            tables["sessions.jsonl"].append({
                "session_id": session_id,
                "event_id": session_id.removesuffix("-race"),
                "circuit_id": circuit_id,
                "circuit_name": circuit_name,
                "fastf1_circuit_key": session.session_info["Meeting"]["Circuit"]["Key"],
                "event_name": event,
                "season": 2024,
                "round": int(session.event["RoundNumber"]),
                "session_type": session.name,
                "scheduled_start_utc": utc(session.date),
                "session_clock_origin_utc": utc(session.t0_date),
                "actual_start_utc": utc(session.t0_date + session.session_start_time),
                "actual_start_session_s": seconds(session.session_start_time),
                "race_laps": int(session.total_laps),
                "source": "FastF1 cached timing",
            })
            manifest["sessions"][session_id] = measure(laps, entrants, visits, conditions)

    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as stage:
        stage = Path(stage)
        for relative, rows in tables.items():
            manifest["files"][relative] = write_jsonl(stage / relative, rows)
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        for relative in [*tables, "manifest.json"]:
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / relative).replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Working copy of the FastF1 cache")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "pilot")
    args = parser.parse_args()
    export(args.cache, args.output)
