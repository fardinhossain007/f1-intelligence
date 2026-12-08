#!/usr/bin/env python3
"""Prepare a resumable, cutoff-safe FastF1 race archive for Hadoop."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from statistics import median
from tempfile import TemporaryDirectory
from time import sleep, time
from unittest.mock import patch
from urllib.parse import urlsplit

import fastf1
try:
    from fastf1.exceptions import DataNotLoadedError
except ImportError:  # FastF1 3.7
    from fastf1.core import DataNotLoadedError
import pandas as pd
import requests

FIRST_SEASON = 2018
LAST_SEASON = 2026
AUSTIN_WEEKEND = date(2026, 10, 23)
TABLES = ("sessions", "entrants", "pit_visits", "conditions", "race_control")
FEEDS = ("weather", "track_status", "race_control", "car", "position")
EXPORT_VERSION = 2
COMPOUNDS = {"SOFT", "MEDIUM", "HARD", "INTERMEDIATE", "WET"}
PILOT_EVENTS = (
    ("2024-r01-race", "Bahrain Grand Prix", "sakhir", "Bahrain · Sakhir"),
    ("2024-r03-race", "Australian Grand Prix", "albert-park", "Melbourne · Albert Park"),
)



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
        "teams": len({entrant["team_id"] for entrant in entrants}),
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


def publish_json(path, payload):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def eligible_race(season, event_name, location, race_date):
    if not FIRST_SEASON <= season <= LAST_SEASON or race_date is None:
        return False
    if race_date >= AUSTIN_WEEKEND:
        return False
    if season == LAST_SEASON:
        name = event_name.casefold()
        return (
            "austin" not in location.casefold() and "circuit of the americas" not in location.casefold()
            and "austin" not in name and "united states grand prix" not in name
        )
    return True


class DownloadPaused(Exception):
    """The acquisition run needs to stop before making another request."""


class RequestPacer:
    """Space actual HTTP sends, including retries and redirects, across batches."""

    def __init__(self, state_path, interval, budget):
        self.state_path = state_path
        self.interval = interval
        self.budget = budget
        self.sent = 0
        self.paused = None
        self.archive_denied = False
        self.state = json.loads(state_path.read_text()) if state_path.exists() else {}

    def send(self, send, adapter, request, **kwargs):
        if self.paused:
            raise DownloadPaused(self.paused)
        now = time()
        if self.state.get("resume_after", 0) > now:
            self.paused = "Upstream backoff is still active. Try again later."
        elif self.sent >= self.budget:
            self.paused = "HTTP request budget reached. Rerun to resume."
        if self.paused:
            raise DownloadPaused(self.paused)
        host = urlsplit(request.url).hostname or ""
        delay = self.interval - (now - self.state.get("last_send", 0))
        jolpica = host == "jolpi.ca" or host.endswith(".jolpi.ca")
        if jolpica:
            delay = max(delay, 20 - (now - self.state.get("last_jolpica_send", 0)))
        sleep(max(0, delay))
        self.state["last_send"] = time()
        if jolpica:
            self.state["last_jolpica_send"] = self.state["last_send"]
        publish_json(self.state_path, self.state)
        self.sent += 1
        response = send(adapter, request, **kwargs)
        if host == "livetiming.formula1.com":
            self.archive_denied = response.status_code in (401, 403)
        if response.status_code == 429:
            retry = response.headers.get("Retry-After", "")
            delay = 300
            if retry.isdigit():
                delay = max(delay, int(retry))
            elif retry:
                try:
                    delay = max(delay, parsedate_to_datetime(retry).timestamp() - time())
                except (ValueError, TypeError, OverflowError):
                    pass
            self.state["resume_after"] = time() + delay
            publish_json(self.state_path, self.state)
            self.paused = "Upstream returned HTTP 429. Paused until Retry-After has elapsed."
            response.close()
            raise DownloadPaused(self.paused)
        return response


@contextmanager
def acquisition(cache, network, interval, budget):
    configure = getattr(fastf1.Cache, "configure", fastf1.Cache.enable_cache)
    configure(cache_dir=str(cache))
    fastf1.Cache.offline_mode(not network)
    if not network:
        with patch("socket.socket.connect", side_effect=OSError("Offline preparation")):
            yield None
        return
    with (cache / ".f1-hadoop-fetch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pacer = RequestPacer(cache / ".f1-hadoop-fetch-state.json", interval, budget)
        send = requests.adapters.HTTPAdapter.send
        with patch.object(requests.adapters.HTTPAdapter, "send", lambda adapter, request, **kw:
                          pacer.send(send, adapter, request, **kw)):
            yield pacer


def session_frame(session, name):
    try:
        return getattr(session, name)
    except DataNotLoadedError:
        return None


def team_id(row):
    return optional(row.TeamId) or re.sub(r"[^a-z0-9]+", "_", (optional(row.TeamName) or "").lower()).strip("_")


def race_tables(session, sid, season, round_no, event_name, scheduled):
    entrants = {}
    for row in session.results.itertuples(index=False):
        driver = str(row.DriverNumber)
        team = team_id(row)
        if not team:
            continue
        entrants[driver] = {
            "session_id": sid, "entrant_id": f"{sid}:{driver}", "driver_number": driver,
            "driver_id": optional(row.DriverId), "driver_code": optional(row.Abbreviation),
            "team_id": team, "team_name": optional(row.TeamName) or team,
            "grid_position": optional(row.GridPosition, int),
            "finish_position": optional(row.Position, int),
            "classified_position": optional(row.ClassifiedPosition),
            "result_status": optional(row.Status), "points": optional(row.Points, float),
        }

    laps = export_laps(session, sid, entrants)
    for lap, original in zip(laps, session.laps.itertuples(index=False)):
        lap.update(
            position=optional(original.Position, int),
            speed_i1_kmh=optional(original.SpeedI1, float),
            speed_i2_kmh=optional(original.SpeedI2, float),
            speed_finish_kmh=optional(original.SpeedFL, float),
            speed_trap_kmh=optional(original.SpeedST, float),
        )
    circuit = session.session_info["Meeting"]["Circuit"]
    race_start = session.session_start_time
    clock_origin = session_frame(session, "t0_date")
    actual_start = clock_origin + race_start if not pd.isna(clock_origin) and not pd.isna(race_start) else None
    tables = {
        "sessions": [{
            "session_id": sid, "event_id": sid.removesuffix("-race"),
            "circuit_id": re.sub(r"[^a-z0-9]+", "_", circuit["ShortName"].lower()).strip("_"),
            "circuit_name": circuit["ShortName"], "fastf1_circuit_key": circuit["Key"],
            "event_name": event_name, "season": season, "round": round_no,
            "session_type": session.name, "scheduled_start_utc": utc(scheduled),
            "session_clock_origin_utc": utc(clock_origin), "actual_start_utc": utc(actual_start),
            "actual_start_session_s": seconds(race_start),
            "race_laps": optional(session.total_laps, int),
            "source": "FastF1", "fastf1_version": fastf1.__version__,
        }],
        "entrants": list(entrants.values()), "laps": laps, "pit_visits": pit_visits(laps),
        "conditions": [], "race_control": [],
    }
    weather = session_frame(session, "weather_data")
    track = session_frame(session, "track_status")
    control = session_frame(session, "race_control_messages")
    if weather is not None:
        for row in weather.itertuples(index=False):
            tables["conditions"].append({
                "session_id": sid, "kind": "weather", "time_s": seconds(row.Time),
                "track_temp_c": optional(row.TrackTemp, float), "air_temp_c": optional(row.AirTemp, float),
                "rainfall": optional(row.Rainfall, bool), "humidity_pct": optional(row.Humidity, float),
                "pressure_mbar": optional(row.Pressure, float), "wind_direction_deg": optional(row.WindDirection, int),
                "wind_speed_mps": optional(row.WindSpeed, float),
            })
    if track is not None:
        for row in track.itertuples(index=False):
            tables["conditions"].append({
                "session_id": sid, "kind": "track_status", "time_s": seconds(row.Time),
                "track_status": optional(row.Status), "message": optional(row.Message),
            })
    if control is not None:
        for row in control.itertuples(index=False):
            tables["race_control"].append({
                "session_id": sid, "timestamp_utc": utc(row.Time), "category": optional(row.Category),
                "message": optional(row.Message), "status": optional(row.Status), "flag": optional(row.Flag),
                "scope": optional(row.Scope), "sector": optional(row.Sector, int),
                "driver_number": optional(row.RacingNumber, str), "lap_number": optional(row.Lap, int),
            })
    cars = session_frame(session, "car_data") or {}
    positions = session_frame(session, "pos_data") or {}
    counts = {
        "weather": len(weather) if weather is not None else 0,
        "track_status": len(track) if track is not None else 0,
        "race_control": len(tables["race_control"]),
        "car": sum(len(frame) for frame in cars.values()),
        "position": sum(len(frame) for frame in positions.values()),
    }
    return tables, counts, cars, positions


def write_telemetry(target, channels):
    import pyarrow as pa
    import pyarrow.parquet as pq

    with pq.ParquetWriter(target, telemetry_schema(channels), compression="zstd", coerce_timestamps="us") as writer:
        for driver, rows in sorted(channels.items()):
            if rows.empty:
                continue
            frame = telemetry_frame(rows, str(driver))
            writer.write_table(pa.Table.from_pandas(frame, schema=writer.schema, preserve_index=False))


def telemetry_frame(rows, driver):
    frame = pd.DataFrame(rows).assign(driver_number=driver)
    for source, destination in (("Time", "time_us"), ("SessionTime", "session_time_us")):
        if source in frame:
            duration = frame.pop(source)
            values = duration.astype("timedelta64[us]").astype("int64")
            frame[destination] = pd.array(values, dtype="Int64")
            frame.loc[duration.isna(), destination] = pd.NA
    if "Date" in frame:
        frame["sample_utc"] = pd.to_datetime(frame.pop("Date"), utc=True)
    return frame


def telemetry_schema(channels):
    import pyarrow as pa

    schemas = [
        pa.Schema.from_pandas(telemetry_frame(rows.head(1), "0"), preserve_index=False)
        for rows in channels.values() if not rows.empty
    ]
    # FastF1 channels differ by era, but are stable across drivers within any one session.
    return pa.unify_schemas(schemas, promote_options="permissive").remove_metadata()


def export_session(session, target, sid, season, round_no, event_name, scheduled):
    tables, coverage, cars, positions = race_tables(session, sid, season, round_no, event_name, scheduled)
    with TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp)
        for name, rows in tables.items():
            write_jsonl(stage / f"{name}.jsonl", rows)
        for name, frames in (("car", cars), ("position", positions)):
            if coverage[name]:
                write_telemetry(stage / f"{name}.parquet", frames)
        manifest = {
            "export_version": EXPORT_VERSION,
            "session_id": sid, "season": season, "round": round_no, "event_name": event_name,
            "laps": len(tables["laps"]), "clean_laps": sum(lap["clean_lap"] for lap in tables["laps"]),
            "feed_rows": coverage, "missing_feeds": [feed for feed in FEEDS if not coverage[feed]],
        }
        publish_json(stage / "session.json", manifest)
        target.mkdir(exist_ok=True)
        for path in stage.iterdir():
            if path.name != "session.json":
                path.replace(target / path.name)
        (stage / "session.json").replace(target / "session.json")
    return manifest


def published_races(output):
    for manifest in sorted((output / ".races").glob("*/session.json")):
        parent = manifest.parent
        row = json.loads((parent / "sessions.jsonl").read_text())
        version = json.loads(manifest.read_text()).get("export_version")
        race_date = datetime.fromisoformat(row["scheduled_start_utc"]).date()
        if version == EXPORT_VERSION and eligible_race(row["season"], row["event_name"], row["circuit_name"], race_date):
            yield manifest


def assemble(output):
    manifests = list(published_races(output))
    with TemporaryDirectory(dir=output) as temp:
        stage = Path(temp)
        for table in TABLES:
            with (stage / f"{table}.jsonl").open("wb") as target:
                for manifest in manifests:
                    with (manifest.parent / f"{table}.jsonl").open("rb") as source:
                        shutil.copyfileobj(source, target)
        for manifest in manifests:
            parent = manifest.parent
            sid = parent.name
            stage_laps = stage / "laps"
            stage_laps.mkdir(exist_ok=True)
            shutil.copyfile(parent / "laps.jsonl", stage_laps / f"{sid}.jsonl")
            for feed in ("car", "position"):
                source = parent / f"{feed}.parquet"
                if source.exists():
                    season = sid[:4]
                    destination = output / "telemetry" / feed / f"season={season}" / f"session_id={sid}" / "part-00000.parquet"
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if not destination.exists() or destination.stat().st_ino != source.stat().st_ino:
                        temporary = destination.with_suffix(".tmp")
                        temporary.unlink(missing_ok=True)
                        os.link(source, temporary)
                        temporary.replace(destination)
        laps_dir = stage / "laps"
        if laps_dir.exists():
            (output / "laps").mkdir(exist_ok=True)
            for path in laps_dir.glob("*.jsonl"):
                path.replace(output / "laps" / path.name)
        for table in TABLES:
            (stage / f"{table}.jsonl").replace(output / f"{table}.jsonl")
    return [json.loads(manifest.read_text()) for manifest in manifests]


def export_pilot(cache, output):
    """Rebuild the checked pilot using the same normalization as the archive."""
    manifest = {"fastf1_version": fastf1.__version__, "sessions": {}, "files": {}}
    tables = defaultdict(list)
    with acquisition(cache, False, 10, 180):
        for sid, event, circuit_id, circuit_name in PILOT_EVENTS:
            session = fastf1.get_session(2024, event, "R")
            session.load(telemetry=True, weather=True, messages=True)
            race, _, _, _ = race_tables(session, sid, 2024, int(session.event["RoundNumber"]), event, session.date)
            if (not race["sessions"][0]["session_clock_origin_utc"] or not race["pit_visits"]
                    or {row["kind"] for row in race["conditions"]} != {"weather", "track_status"}):
                raise ValueError(f"Incomplete timing, pit, or conditions data for {event}")
            race["sessions"][0].update(circuit_id=circuit_id, circuit_name=circuit_name)
            manifest["sessions"][sid] = measure(race["laps"], race["entrants"], race["pit_visits"], race["conditions"])
            tables[f"laps/{sid}.jsonl"].extend(race["laps"])
            for name in ("sessions", "entrants", "pit_visits", "conditions"):
                tables[f"{name}.jsonl"].extend(race[name])
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as stage:
        stage = Path(stage)
        for relative, rows in tables.items():
            manifest["files"][relative] = write_jsonl(stage / relative, rows)
        publish_json(stage / "manifest.json", manifest)
        for relative in [*tables, "manifest.json"]:
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / relative).replace(target)


def has_auth():
    result = subprocess.run(
        [sys.executable, "-m", "fastf1", "auth", "f1tv", "--status"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
    )
    return result.returncode == 0 and any(
        line.startswith("Token Status: Expires ") for line in result.stdout.splitlines()
    )


def prepare(args):
    if args.fetch_missing and not has_auth():
        raise SystemExit("FastF1 needs an F1TV login. Run: python -m fastf1 auth f1tv --authenticate")
    args.output.mkdir(parents=True, exist_ok=True)
    checkpoints = args.output / ".races"
    checkpoints.mkdir(exist_ok=True)
    records, errors = [], {}
    events = {name.casefold() for name in (getattr(args, "events", None) or [])}
    pacer = None
    with (args.output / ".prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with acquisition(args.cache, args.fetch_missing or args.plan, args.min_interval, args.request_budget) as pacer:
            for season in sorted(args.years, reverse=args.fetch_missing):
                if pacer and pacer.paused:
                    break
                try:
                    schedule = fastf1.get_event_schedule(season, include_testing=False, backend="fastf1")
                except Exception as exc:
                    errors[str(season)] = str(exc)
                    continue
                for _, event in schedule.iterrows():
                    if pacer and pacer.paused:
                        break
                    round_no, event_name = int(event["RoundNumber"]), str(event["EventName"])
                    if events and event_name.casefold() not in events:
                        continue
                    date_utc = event.get_session_date("Race", utc=True)
                    if not eligible_race(season, event_name, str(event["Location"]),
                                         date_utc.date() if not pd.isna(date_utc) else None):
                        continue
                    sid = f"{season}-r{round_no:02d}-race"
                    planned = {"id": sid, "event": event_name, "scheduled_start_utc": utc(date_utc)}
                    target = checkpoints / sid
                    checkpoint = target / "session.json"
                    metadata = json.loads(checkpoint.read_text()) if checkpoint.exists() else None
                    if metadata and metadata.get("export_version") != EXPORT_VERSION:
                        metadata = None
                    if metadata and not metadata["missing_feeds"]:
                        records.append({**planned, "status": "ready"})
                        continue
                    session = event.get_race()
                    cached = (args.cache / session.api_path.removeprefix("/static/") / "_extended_timing_data.ff1pkl").is_file()
                    if args.plan or (not args.fetch_missing and (not cached or metadata)):
                        status = "partial" if metadata else "cached" if cached else "missing"
                        records.append({**planned, "status": status})
                        continue
                    try:
                        session.load(telemetry=True, weather=True, messages=True)
                        if pacer and pacer.paused:
                            raise DownloadPaused(pacer.paused)
                        manifest = export_session(session, target, sid, season, round_no, event_name, date_utc)
                        status = "partial" if manifest["missing_feeds"] else "ready"
                        print(f"{sid} {event_name}: {manifest['laps']:,} laps ({status})", flush=True)
                        records.append({**planned, "status": status})
                    except (Exception, SystemExit) as exc:
                        records.append({**planned, "status": "failed", "error": str(exc)})
                        print(f"{sid} {event_name}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                        if type(exc).__name__ == "RateLimitExceededError" and pacer:
                            pacer.paused = "FastF1's built-in rate limit was reached. Resume later."
                        elif pacer and pacer.archive_denied and not pacer.paused:
                            pacer.paused = "Formula 1 denied archive access. Check the F1TV login and subscription."
        sessions = [json.loads(path.read_text()) for path in published_races(args.output)] if args.plan else assemble(args.output)
        report = {
            "cutoff_date_exclusive": str(AUSTIN_WEEKEND), "sessions": sessions, "calendar": records,
            "schedule_errors": errors, "network_requests": pacer.sent if pacer else 0,
            "paused": pacer.paused if pacer else None,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        publish_json(args.output / "coverage.json", report)
        print(f"{len(sessions)} sessions, {sum(row['laps'] for row in sessions):,} laps ready")
        if pacer and pacer.paused:
            print(pacer.paused, file=sys.stderr)
        failed = errors or any(row["status"] == "failed" for row in records)
        return 1 if failed or (pacer and pacer.paused) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("f1_cache"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--years", nargs="+", type=int, default=list(range(FIRST_SEASON, LAST_SEASON + 1)))
    parser.add_argument("--events", nargs="+", help="Exact Grand Prix names to export into a separate archive.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pilot", action="store_true", help="Rebuild the two-race offline pilot and its manifest.")
    mode.add_argument("--openf1", choices=("core", "telemetry", "import"), help="Backfill the archive or re-import cached OpenF1 responses.")
    mode.add_argument("--plan", action="store_true", help="Fetch public schedules only; inventory session availability.")
    mode.add_argument("--fetch-missing", action="store_true", help="Download missing sessions and repair partial feeds.")
    parser.add_argument("--min-interval", type=float, default=10, help="Seconds between uncached HTTP requests (minimum 10).")
    parser.add_argument("--request-budget", type=int, default=180, help="Max uncached HTTP requests in one run.")
    args = parser.parse_args()
    if not 10 <= args.min_interval < float("inf") or not 1 <= args.request_budget <= 360:
        parser.error("Use a finite interval of at least 10 seconds and a request budget of 1–360.")
    if any(not FIRST_SEASON <= year <= LAST_SEASON for year in args.years):
        parser.error(f"Select seasons in {FIRST_SEASON}–{LAST_SEASON}.")
    args.years = sorted(set(args.years))
    args.cache = args.cache.resolve()
    if args.events and (args.output is None or args.pilot or args.openf1):
        parser.error("--events requires a separate archive --output and FastF1 mode")
    args.output = (args.output or Path("data/pilot" if args.pilot else "data/hadoop_ready")).resolve()
    if args.events:
        requested = {event.casefold() for event in args.events}
        existing = {json.loads(path.read_text())["event_name"].casefold() for path in published_races(args.output)}
        if existing - requested:
            parser.error("Use a separate --output directory when changing the event selection.")
    if args.pilot:
        export_pilot(args.cache, args.output)
    elif args.openf1:
        from fill_openf1 import fill
        from openf1_download import download
        failed = args.openf1 != "import" and download(args.output, args.openf1)
        sys.exit(fill(args.output) or failed)
    else:
        sys.exit(prepare(args))
