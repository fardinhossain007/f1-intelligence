#!/usr/bin/env python3
"""Normalize OpenF1 gap fills into the existing Hadoop archive."""

import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from openf1_download import CORE, match_session
from prepare_hadoop import EXPORT_VERSION, FEEDS, assemble, publish_json, write_jsonl


def read_jsonl(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def timestamp(value):
    return datetime.fromisoformat(value) if value else None


def elapsed(value, origin):
    return (timestamp(value) - origin).total_seconds() if value else None


def race_start(control):
    return next((timestamp(r["date"]) for r in control
                 if r["category"] == "SessionStatus" and r["message"] == "SESSION STARTED"), None)


def control_records(control, sid, origin):
    """Reconstruct a conservative flag timeline from OpenF1 race-control messages."""
    events = []
    global_flag = "unknown"
    sectors = set()
    for message in control:
        flag, scope = message["flag"], message["scope"]
        text, category = message["message"].upper(), message["category"]
        old_status = (global_flag, bool(sectors))
        if category == "SessionStatus" and text == "SESSION STARTED":
            global_flag = "1"
            sectors.clear()
        elif category == "SessionStatus" and text in {"SESSION ABORTED", "SESSION SUSPENDED"}:
            global_flag = "5"
        elif category == "SafetyCar" and "DEPLOYED" in text:
            global_flag = "6" if "VSC" in text or "VIRTUAL" in text else "4"
        elif scope == "Track":
            if flag in {"CLEAR", "GREEN"} and "PIT EXIT" not in text:
                global_flag = "1"
            elif flag in {"YELLOW", "DOUBLE YELLOW", "RED", "CHEQUERED"}:
                global_flag = {"YELLOW": "2", "DOUBLE YELLOW": "2", "RED": "5", "CHEQUERED": "finished"}[flag]
        elif scope == "Sector" and message["sector"] is not None:
            if flag in {"YELLOW", "DOUBLE YELLOW"}:
                sectors.add(message["sector"])
            elif flag in {"CLEAR", "GREEN"}:
                sectors.discard(message["sector"])
        if old_status != (global_flag, bool(sectors)):
            status = global_flag if global_flag != "1" or not sectors else "2"
            events.append({
                "session_id": sid, "kind": "track_status", "time_s": elapsed(message["date"], origin),
                "track_status": status, "message": message["message"], "source": "OpenF1",
            })
    return events


def time_deleted(control):
    deleted = set()
    for row in control:
        text = row["message"].upper()
        match = re.search(r"\bCAR (\d+)\b.*?\b(\d+):(\d{2}\.\d{3})\b", text)
        if not match:
            continue
        number, minutes, seconds = match.groups()
        key = int(number), round(int(minutes) * 60 + float(seconds), 3)
        if "REINSTATED" in text:
            deleted.discard(key)
        elif "DELETED" in text:
            deleted.add(key)
    return deleted


def conditions(weather, control, sid, origin):
    rows = [{
        "session_id": sid, "kind": "weather", "time_s": elapsed(row["date"], origin),
        "track_temp_c": row["track_temperature"], "air_temp_c": row["air_temperature"],
        "rainfall": None if row["rainfall"] is None else bool(row["rainfall"]),
        "humidity_pct": row["humidity"], "pressure_mbar": row["pressure"],
        "wind_direction_deg": row["wind_direction"], "wind_speed_mps": row["wind_speed"],
        "source": "OpenF1",
    } for row in weather]
    flags = control_records(control, sid, origin)
    messages = [{
        "session_id": sid, "timestamp_utc": row["date"], "category": row["category"],
        "message": row["message"], "status": None, "flag": row["flag"], "scope": row["scope"],
        "sector": row["sector"], "driver_number": str(row["driver_number"]) if row["driver_number"] else None,
        "lap_number": row["lap_number"], "source": "OpenF1",
    } for row in control]
    return rows, flags, messages


def team_key(name, known_teams):
    normalized = re.sub(r"[^a-z0-9]+", "", name.casefold())
    if normalized in known_teams:
        return known_teams[normalized]
    aliases = {
        "redbullracing": "red_bull", "racingbulls": "rb",
        "kicksauber": "sauber", "alfaromeo": "alfa",
        "haasf1team": "haas", "astonmartin": "aston_martin",
    }
    return aliases.get(normalized, re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_"))


def entrant_rows(sid, feeds, known_teams):
    results = {row["driver_number"]: row for row in feeds["session_result"]}
    grid = {row["driver_number"]: row["position"] for row in feeds["starting_grid"]}
    entrants = {}
    for driver in feeds["drivers"]:
        number = driver["driver_number"]
        if not driver["team_name"]:
            continue
        result = results.get(number, {})
        status = next((name.upper() for name in ("dns", "dsq", "dnf") if result.get(name)), None)
        entrants[number] = {
            "session_id": sid, "entrant_id": f"{sid}:{number}", "driver_number": str(number),
            "driver_id": None, "driver_code": driver["name_acronym"],
            "team_id": team_key(driver["team_name"], known_teams), "team_name": driver["team_name"],
            "grid_position": grid.get(number), "finish_position": result.get("position"),
            "classified_position": str(result["position"]) if result.get("position") and not status else None,
            "result_status": status or ("Finished" if result.get("position") else None),
            "points": result.get("points"), "source": "OpenF1",
        }
    return entrants


def map_pits(pits, by_driver, entrants, sid, origin):
    """Match a pit timestamp to the driver's out lap before trusting the provider lap number."""
    visits = []
    in_laps = {}
    used_out_laps = set()
    for pit in sorted(pits, key=lambda row: row["date"]):
        driver = pit["driver_number"]
        if driver not in entrants or not pit["date"]:
            continue
        when = timestamp(pit["date"])
        candidates = [
            (abs((timestamp(lap["date_start"]) - when).total_seconds()), lap["lap_number"])
            for lap in by_driver[driver] if lap["is_pit_out_lap"] and lap["date_start"]
            and lap["lap_number"] > 1 and (driver, lap["lap_number"]) not in used_out_laps
        ]
        gap, out_lap = min(candidates, default=(float("inf"), None))
        if gap > 45:
            out_lap = None
        entry_lap = out_lap - 1 if out_lap is not None else None
        reported_s = elapsed(pit["date"], origin)
        if entry_lap is not None:
            used_out_laps.add((driver, out_lap))
            in_laps[(driver, entry_lap)] = reported_s
        visits.append({
            "session_id": sid, "entrant_id": entrants[driver]["entrant_id"], "entry_lap": entry_lap,
            "entry_s": None, "exit_lap": out_lap, "exit_s": None,
            "pit_lane_elapsed_s": pit.get("lane_duration") if "lane_duration" in pit else pit.get("pit_duration"),
            "stationary_stop_s": pit.get("stop_duration"),
            "compound_before": None, "compound_after": None, "reported_lap": pit["lap_number"],
            "reported_time_s": reported_s, "pairing": "matched_out_lap_by_time" if out_lap else "unresolved_lap",
            "source": "OpenF1",
        })
    return visits, in_laps


def lap_rows(feeds, sid, origin, entrants, flags, control):
    stint_rows = defaultdict(list)
    for stint in feeds["stints"]:
        stint_rows[stint["driver_number"]].append(stint)
    by_driver = defaultdict(list)
    for lap in feeds["laps"]:
        if lap["driver_number"] not in entrants:
            raise ValueError(f"Missing entrant for driver {lap['driver_number']}")
        by_driver[lap["driver_number"]].append(lap)
    visits, pit_ins = map_pits(feeds["pit"], by_driver, entrants, sid, origin)
    named_laps = {}
    deleted = time_deleted(control)
    flag_times = [row["time_s"] for row in flags]
    lap_results = []
    for driver, driver_laps in by_driver.items():
        for source in driver_laps:
            no = source["lap_number"]
            key = (driver, no)
            if key in named_laps:
                raise ValueError(f"Duplicate OpenF1 lap {key}")
            matching = [s for s in stint_rows[driver] if s["lap_start"] is not None
                        and s["lap_start"] <= no and (s["lap_end"] is None or no <= s["lap_end"])]
            stint = max(matching, key=lambda s: s["stint_number"], default={})
            age = stint.get("tyre_age_at_start")
            lap_time = source["lap_duration"]
            start = elapsed(source["date_start"], origin)
            end = start + lap_time if start is not None and lap_time is not None else None
            left = bisect_right(flag_times, start) - 1 if start is not None else -1
            statuses = [] if left < 0 or end is None else [
                flag["track_status"] for flag in flags[left:bisect_right(flag_times, end)]
            ]
            sectors = [source[f"duration_sector_{i}"] for i in (1, 2, 3)]
            accurate = lap_time is not None and lap_time > 0 and all(
                value is not None and value > 0 for value in sectors
            ) and abs(sum(sectors) - lap_time) <= 0.01
            excluded = []
            if not accurate:
                excluded.append("openf1_sector_timing_check")
            if no == 1:
                excluded.append("opening_lap")
            if source["is_pit_out_lap"] or key in pit_ins:
                excluded.append("pit_lap")
            if not statuses or set(statuses) != {"1"}:
                excluded.append("track_status_unknown" if not statuses else "track_status_not_all_green")
            was_deleted = lap_time is not None and (driver, round(lap_time, 3)) in deleted
            if was_deleted:
                excluded.append("deleted")
            row = {
                "session_id": sid, "entrant_id": entrants[driver]["entrant_id"], "driver_number": str(driver),
                "team_id": entrants[driver]["team_id"], "lap_number": no,
                "lap_start_utc": source["date_start"], "lap_start_s": start, "lap_end_s": end,
                "lap_time_s": lap_time, "sector_1_s": sectors[0], "sector_2_s": sectors[1], "sector_3_s": sectors[2],
                "stint": stint.get("stint_number"), "compound": stint.get("compound"),
                "tire_age_laps": age + no - stint["lap_start"] + 1 if age is not None else None,
                "fresh_tire": age == 0 if age is not None else None,
                "track_status": "+".join(dict.fromkeys(statuses)) or None,
                "pit_in_s": None, "pit_out_s": None, "pit_event_s": pit_ins.get(key),
                "pit_in_lap": key in pit_ins, "pit_out_lap": source["is_pit_out_lap"],
                "is_accurate": None, "deleted": was_deleted, "deleted_reason": None, "fastf1_generated": None,
                "clean_lap": not excluded, "exclusion_reasons": excluded,
                "speed_i1_kmh": source["i1_speed"], "speed_i2_kmh": source["i2_speed"],
                "speed_trap_kmh": source["st_speed"], "speed_finish_kmh": None,
                "position": None, "source": "OpenF1", "quality_method": "openf1_sector_sum_and_race_control",
            }
            named_laps[key] = row
            lap_results.append(row)
    for visit in visits:
        driver = int(visit["entrant_id"].rsplit(":", 1)[1])
        visit["compound_before"] = named_laps.get((driver, visit["entry_lap"]), {}).get("compound")
        visit["compound_after"] = named_laps.get((driver, visit["exit_lap"]), {}).get("compound")
    return lap_results, visits


def telemetry_parquet(csv_path, output, origin, feed, session_key):
    if not csv_path.is_file() or not csv_path.stat().st_size:
        return 0
    columns = (
        {"rpm": ("RPM", pa.float64()), "speed": ("Speed", pa.float64()), "n_gear": ("nGear", pa.int64()),
         "throttle": ("Throttle", pa.float64()), "brake": ("Brake", pa.bool_()), "drs": ("DRS", pa.int64())}
        if feed == "car" else
        {"x": ("X", pa.float64()), "y": ("Y", pa.float64()), "z": ("Z", pa.float64())}
    )
    schema = pa.schema([*columns.values(), ("Source", pa.string()), ("driver_number", pa.string()),
                        ("time_us", pa.int64()), ("session_time_us", pa.int64()),
                        ("sample_utc", pa.timestamp("us", tz="UTC"))])
    count = 0
    with pq.ParquetWriter(output, schema, compression="zstd") as writer:
        for raw in pd.read_csv(csv_path, chunksize=100_000, dtype={"driver_number": "string"}):
            if raw.empty:
                continue
            if not raw["session_key"].eq(session_key).all():
                raise ValueError(f"Unexpected OpenF1 session key in {csv_path}")
            stamps = pd.to_datetime(raw["date"], utc=True, format="ISO8601", errors="raise")
            if stamps.isna().any() or raw["driver_number"].isna().any():
                raise ValueError(f"Missing telemetry keys in {csv_path}")
            relative = (stamps - origin).astype("timedelta64[us]").astype("int64")
            frame = {}
            for source, (name, dtype) in columns.items():
                values = raw.get(source, pd.Series([None] * len(raw), index=raw.index))
                if pa.types.is_boolean(dtype):
                    values = values.map({0: False, 100: True})
                frame[name] = pa.array(values, type=dtype, from_pandas=True)
            frame.update(Source=pa.array(["OpenF1"] * len(raw)), driver_number=pa.array(raw["driver_number"]),
                         time_us=pa.array(relative), session_time_us=pa.array(relative),
                         sample_utc=pa.array(stamps, type=schema.field("sample_utc").type))
            writer.write_table(pa.table(frame, schema=schema))
            count += len(raw)
    return count


def import_race(folder, target, known_teams):
    match = json.loads((folder / "session.json").read_text())
    planned = match["race"]
    provider = match_session([match["provider"]], planned)
    sid = planned["id"]
    existing = target / "session.json"
    old_meta = json.loads(existing.read_text()) if existing.is_file() else None
    if old_meta and not old_meta["missing_feeds"]:
        return False
    repair = old_meta and old_meta.get("source", "FastF1") == "FastF1"
    available = {endpoint: json.loads((folder / f"{endpoint}.json").read_text()) for endpoint in CORE
                 if (folder / f"{endpoint}.json").is_file()}
    session_key = provider["session_key"]
    if any(row.get("session_key") != session_key for rows in available.values() for row in rows):
        raise ValueError("OpenF1 core records contain an unexpected session key")
    if not repair and (not set(CORE).issubset(available) or not available["laps"] or not available["drivers"]):
        return False
    control = sorted(available.get("race_control", []), key=lambda row: timestamp(row["date"]))
    scheduled = timestamp(planned["scheduled_start_utc"])
    start = race_start(control)
    origin = timestamp(provider["date_start"])
    if repair:
        tables = {name: read_jsonl(target / f"{name}.jsonl")
                  for name in ("sessions", "entrants", "laps", "pit_visits", "conditions", "race_control")}
        record = tables["sessions"][0]
        clock_origin = timestamp(record["session_clock_origin_utc"])
        if not clock_origin and start and record["actual_start_session_s"] is not None:
            clock_origin = start - timedelta(seconds=record["actual_start_session_s"])
            record["session_clock_origin_utc"] = clock_origin.isoformat()
            record["actual_start_utc"] = start.isoformat()
            record["supplemental_clock_basis"] = "OpenF1 race-control start aligned to FastF1 session clock"
            for lap in tables["laps"]:
                if lap["lap_start_utc"] is None and lap["lap_start_s"] is not None:
                    lap["lap_start_utc"] = (clock_origin + timedelta(seconds=lap["lap_start_s"])).isoformat()
                    lap["lap_start_utc_source"] = "OpenF1-aligned FastF1 session clock"
        origin = clock_origin or origin
        record["supplemental_source"] = "OpenF1"
    else:
        entrants = entrant_rows(sid, available, known_teams)
        laps, pits = lap_rows(available, sid, origin, entrants, control_records(control, sid, origin), control)
        record = {
            "session_id": sid, "event_id": sid.removesuffix("-race"), "season": int(sid[:4]),
            "round": int(sid.split("-")[1][1:]), "event_name": planned["event"], "session_type": "Race",
            "circuit_id": re.sub(r"[^a-z0-9]+", "_", provider["circuit_short_name"].casefold()).strip("_"),
            "circuit_name": provider["circuit_short_name"], "fastf1_circuit_key": provider["circuit_key"],
            "scheduled_start_utc": scheduled.isoformat(), "session_clock_origin_utc": origin.isoformat(),
            "actual_start_utc": start.isoformat() if start else None,
            "actual_start_session_s": (start - origin).total_seconds() if start else None,
            "race_laps": max((row["number_of_laps"] or 0 for row in available["session_result"]),
                             default=max(lap["lap_number"] for lap in laps)),
            "source": "OpenF1", "source_session_key": session_key,
        }
        tables = {"sessions": [record], "entrants": list(entrants.values()), "laps": laps,
                  "pit_visits": pits, "conditions": [], "race_control": []}

    weather, track, messages = conditions(available.get("weather", []), control, sid, origin)
    feed_rows = dict(old_meta["feed_rows"]) if repair else dict.fromkeys(FEEDS, 0)
    providers = dict(old_meta.get("feed_sources", {})) if old_meta else {}
    for name, rows, table in (("weather", weather, "conditions"), ("track_status", track, "conditions"),
                              ("race_control", messages, "race_control")):
        if not feed_rows[name] and rows:
            tables[table].extend(rows)
            feed_rows[name] = len(rows)
            providers[name] = "OpenF1"
    with TemporaryDirectory(dir=target.parent) as directory:
        stage = Path(directory)
        for feed, endpoint in (("car", "car_data"), ("position", "location")):
            if old_meta and old_meta["feed_rows"][feed]:
                feed_rows[feed] = old_meta["feed_rows"][feed]
                continue
            count = telemetry_parquet(folder / f"{endpoint}.csv", stage / f"{feed}.parquet",
                                      origin, feed, session_key)
            if count:
                feed_rows[feed] = count
                providers[feed] = "OpenF1"
        for table, rows in tables.items():
            write_jsonl(stage / f"{table}.jsonl", rows)
        meta = {
            "export_version": EXPORT_VERSION, "session_id": sid, "season": record["season"],
            "event_name": record["event_name"], "round": record["round"], "source": record["source"],
            "laps": len(tables["laps"]), "clean_laps": sum(row["clean_lap"] for row in tables["laps"]),
            "feed_rows": feed_rows, "missing_feeds": [feed for feed in FEEDS if not feed_rows[feed]],
            "feed_sources": providers,
            "openf1_endpoint_rows": {name: len(rows) for name, rows in available.items()},
            "unresolved_pit_laps": sum(row["entry_lap"] is None for row in tables["pit_visits"]),
        }
        publish_json(stage / "session.json", meta)
        target.mkdir(exist_ok=True)
        for file in stage.iterdir():
            if file.name != "session.json" and (file.suffix != ".parquet" or feed_rows[file.stem]):
                file.replace(target / file.name)
        (stage / "session.json").replace(existing)
    print(f"{sid}: {meta['laps']:,} laps, {meta['clean_laps']:,} eligible; missing {meta['missing_feeds']}", flush=True)
    return True


def fill(archive):
    cache = archive / ".openf1"
    failures = []
    with (archive / ".prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = json.loads((archive / "coverage.json").read_text())
        known = {re.sub(r"[^a-z0-9]+", "", row["team_name"].casefold()): row["team_id"]
                 for row in read_jsonl(archive / "entrants.jsonl")}
        for path in sorted(cache.glob("*/session.json")):
            try:
                import_race(path.parent, archive / ".races" / path.parent.name, known)
            except (ValueError, KeyError, TypeError, pa.ArrowException) as exc:
                msg = f"{path.parent.name}: {exc}"
                failures.append(msg)
                print(msg, flush=True)
        report["sessions"] = assemble(archive)
        indexed = {row["session_id"]: row for row in report["sessions"]}
        for row in report["calendar"]:
            if row["id"] in indexed:
                row["status"] = "partial" if indexed[row["id"]]["missing_feeds"] else "ready"
        report["openf1_errors"] = failures
        report["openf1_download_errors"] = {
            phase: json.loads(status.read_text())["errors"]
            for phase in ("core", "telemetry")
            if (status := cache / f"{phase}-status.json").is_file()
        }
        report["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
        publish_json(archive / "coverage.json", report)
        print(f"{len(indexed)} races; {sum(row['laps'] for row in indexed.values()):,} laps", flush=True)
    return bool(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/hadoop_ready"))
    args = parser.parse_args()
    raise SystemExit(fill(args.archive))
