"""Build the next-race Strategy view from Hadoop reducer output and dated metadata."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path
from statistics import median

import numpy as np

from forecast_pace import DRY, fit, pace_rows, validate, weighted_median
from forecast_plans import WINDOW_S, allocate, candidates, driver_plan, traffic_profile


def rows(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def before_cutoff(value, cutoff):
    if not value:
        return None
    if datetime.fromisoformat(value["issued_utc"]) >= cutoff:
        return None
    return value


def group(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def flag_at_stop(stop, track):
    flag = stop.get("entry_lap_track_status")
    if flag is None:
        when = stop.get("entry_s")
        if when is None:
            when = stop.get("reported_time_s")
        if when is not None:
            flag = next((row["track_status"] for row in reversed(track) if row["time_s"] <= when), None)
    if flag is None:
        return None
    if "4" in flag:
        return "SC"
    if "6" in flag or "7" in flag:
        return "VSC"
    return ""


def history_table(venue, entrants, stints, pits, conditions, arrivals):
    history = []
    temperatures = []
    for sid, session in sorted(venue.items(), key=lambda item: item[1]["scheduled_start_utc"]):
        winner = next((driver for driver in entrants[sid] if driver["finish_position"] == 1), None)
        race_stints = stints[sid]
        times = [end for item in arrivals[sid] for _, end, _ in item["arrivals"]]
        start, end = session.get("actual_start_session_s"), max(times, default=None)
        weather = [row for row in conditions[sid] if row["kind"] == "weather" and row["time_s"] is not None
                   and start is not None and end is not None and start <= row["time_s"] <= end]
        wet = any(row.get("rainfall") for row in weather) or any(
            stint["compound"] in {"INTERMEDIATE", "WET"} for stint in race_stints
        )
        temperatures.extend(row["track_temp_c"] for row in weather if row.get("track_temp_c") is not None)
        if not winner:
            continue
        driver = winner["entrant_id"]
        track = sorted((row for row in conditions[sid] if row["kind"] == "track_status" and row["time_s"] is not None),
                       key=lambda row: row["time_s"])
        stops = [stop for stop in pits[sid] if stop["entrant_id"] == driver]
        history.append({
            "season": session["season"], "winner": winner["driver_code"], "grid": winner.get("grid_position"),
            "wet": wet, "weather_coverage": bool(weather),
            "stints": [{"tyre": row["compound"], "median_s": row["median_lap_time_s"]}
                       for row in sorted(race_stints, key=lambda row: row["stint"]) if row["entrant_id"] == driver],
            "stops": [{"lap": stop["entry_lap"], "flag": flag_at_stop(stop, track)}
                      for stop in sorted(stops, key=lambda row: row["entry_lap"] or 999)],
        })
    return history, round(median(temperatures), 1) if temperatures else None


def historical_pit_loss(venue, metrics, pits, stints, arrivals):
    clean_pace = {(r["session_id"], r["team_id"], r["lap"]): r["median_s"] for r in metrics if r["metric_type"] == "lap_pace"}
    durations = {(s, driver, row["lap"]): end for s in venue for row in arrivals[s]
                 for driver, end, _ in row["arrivals"]}
    teams = {row["entrant_id"]: row["team_id"] for sid in venue for row in stints[sid]}
    estimates = []
    for sid in venue:
        for stop in pits[sid]:
            lap = stop["entry_lap"]
            if not lap or stop.get("entry_lap_track_status") != "1":
                continue
            driver = stop["entrant_id"].rsplit(":", 1)[-1]
            team = teams.get(stop["entrant_id"])
            before, after = durations.get((sid, driver, lap - 1)), durations.get((sid, driver, lap + 1))
            peers = [clean_pace[sid, team, n] for n in range(lap - 3, lap + 5) if (sid, team, n) in clean_pace]
            if before is not None and after is not None and len(peers) >= 3:
                loss = after - before - 2 * median(peers)
                if 5 <= loss <= 60:
                    estimates.append(loss)
    return {"seconds": round(median(estimates), 2), "historical_samples": len(estimates)} if len(estimates) >= 8 else None


def practice_effects(weekend, code, session_id, cutoff, predict, team, circuit):
    pairs = defaultdict(list)
    examined = []
    for session in weekend:
        end = session.get("scheduled_end_utc")
        if (session["race_id"] != session_id or not session["session_type"].startswith("Practice ")
                or not end or datetime.fromisoformat(end) >= cutoff):
            continue
        driver = next((row for row in session["drivers"] if row["driver_code"] == code and row["team_id"] == team), None)
        if not driver:
            continue
        examined.append(session["session_type"])
        pace = {(row["compound"], row["age"]): row for row in driver.get("practice_pace", [])}
        for (compound, age), run in pace.items():
            medium = pace.get(("MEDIUM", age))
            if compound == "MEDIUM" or medium is None:
                continue
            settings = {"age": age, "progress": 0.5, "team_id": team, "circuit": circuit}
            predicted = predict([{**settings, "compound": tyre} for tyre in (compound, "MEDIUM")])
            residual = run["median_s"] - medium["median_s"] - float(predicted[0] - predicted[1])
            pairs[compound].append((residual, min(run["n"], medium["n"])))
    adjustments = {}
    for compound, evidence in pairs.items():
        residuals, counts = zip(*evidence)
        if len(evidence) >= 3 and sum(counts) >= 4:
            adjustments[compound] = round(float(np.clip(0.25 * weighted_median(residuals, counts), -.2, .2)), 3)
    return {"sessions": examined, "matched_laps": {key: sum(n for _, n in evidence) for key, evidence in pairs.items()},
            "adjustments_s_per_lap": adjustments}


def build(archive, pace_path, stint_path, target, weekend=(), *, allow_observed_target=False):
    cutoff = datetime.fromisoformat(target["forecast_cutoff_utc"])
    scheduled = datetime.fromisoformat(target["scheduled_start_utc"])
    circuit, season, distance = target["fastf1_circuit_key"], target["season"], target["race_laps"]
    if not cutoff < scheduled or not 2 * 8 <= distance <= 150:
        raise ValueError("Target needs a pre-race cutoff and a supported scheduled distance")
    update = target.get("race_day_update")
    update_cutoff = datetime.fromisoformat(update["cutoff_utc"]) if update else None
    if update_cutoff is not None and not cutoff < update_cutoff < scheduled:
        raise ValueError("Race-day evidence must follow the training cutoff and precede the scheduled start")
    grid = before_cutoff(update.get("grid"), update_cutoff) if update else None
    all_sessions = {session["session_id"]: session for session in rows(archive / "sessions.jsonl")}
    if target["session_id"] in all_sessions and not allow_observed_target:
        return {"session": target, "completed": True}
    sessions = {sid: {**row, "scheduled_start_utc": datetime.fromisoformat(row["scheduled_start_utc"]).astimezone(timezone.utc).isoformat()}
                for sid, row in all_sessions.items()
                if sid != target["session_id"] and row["session_type"] == "Race" and row["season"] <= season
                and datetime.fromisoformat(row["scheduled_start_utc"]) < cutoff}
    venue = {sid: row for sid, row in sessions.items() if row["fastf1_circuit_key"] == circuit}
    metrics = [row for row in rows(pace_path) if row["session_id"] in sessions]
    grouped, centers = pace_rows(metrics, sessions)
    if not grouped or not (set(centers) & venue.keys()):
        raise ValueError("Forecast needs joint strategy_pace aggregates and prior dry pace at the target circuit")
    stints = group((row for row in rows(stint_path) if row["session_id"] in sessions), "session_id")
    pits = group((row for row in rows(archive / "pit_visits.jsonl") if row["session_id"] in venue), "session_id")
    entrants = group((row for row in rows(archive / "entrants.jsonl") if row["session_id"] in sessions), "session_id")
    conditions = group((row for row in rows(archive / "conditions.jsonl") if row["session_id"] in venue), "session_id")
    arrivals = group((row for row in metrics if row["session_id"] in venue and row["metric_type"] == "strategy_rejoin"), "session_id")
    history, historical_temp = history_table(venue, entrants, stints, pits, conditions, arrivals)
    pit_loss = before_cutoff(target.get("pit_loss"), cutoff) or historical_pit_loss(venue, metrics, pits, stints, arrivals)
    if not pit_loss or not isfinite(pit_loss["seconds"]) or pit_loss["seconds"] <= 0:
        raise ValueError("Provide a pre-cutoff pit-loss estimate or enough paired local pit observations")
    tyres = before_cutoff(target.get("tyres"), cutoff)
    allowed = tuple(tyre for tyre in DRY if not tyres or tyre in tyres["allocation"])
    caps = {}
    for compound in allowed:
        lengths = [row["laps_completed"] for sid in stints if sid in venue or sessions[sid]["season"] == season
                   for row in stints[sid] if row["compound"] == compound and row["eligible_lap_count"] >= 3]
        if len(lengths) >= 5:
            caps[compound] = int(np.quantile(lengths, .95))
    traffic = traffic_profile(metrics, venue, pit_loss["seconds"])
    prior_grid = {(sid, row["driver_number"]): row.get("grid_position") for sid in venue for row in entrants[sid]}
    (method, factor), validation = validate(sessions, grouped, season)
    training = [row for batch in grouped.values() for row in batch]
    predict = fit(training, method, factor, season)
    reference = median(centers[sid] for sid in venue if sid in centers)
    roster_race = max(sessions, key=lambda sid: sessions[sid]["scheduled_start_utc"])
    standings = before_cutoff(target.get("standings"), cutoff)
    rank = {code: index for index, code in enumerate(standings["order"], 1)} if standings else {}
    key = "red_bull"
    drivers = [row for row in entrants[roster_race] if row["team_id"] == key]
    if allow_observed_target and target.get("verified_roster"):
        drivers = [{"driver_code": code, "team_name": "Red Bull Racing"} for code in target["verified_roster"]]
    if len(drivers) != 2:
        raise ValueError("Expected two Red Bull drivers in the latest prior race")
    positions = grid["positions"] if grid else {}
    use_grid = all(code in positions and isinstance(positions[code], int) and positions[code] > 0
                   for code in (row["driver_code"] for row in drivers))
    priority_order = positions if use_grid else rank
    codes = sorted((row["driver_code"] for row in drivers), key=lambda code: (priority_order.get(code, 999), code))
    practice, options, profiles = {}, {}, {}
    for code in codes:
        position = positions.get(code)
        band = next((band for band in (range(1, 6), range(6, 13), range(13, 40)) if position in band), None) if position else None
        cohort = traffic_profile(metrics, venue, pit_loss["seconds"], prior_grid, band) if band else {}
        profiles[code] = {**traffic, **cohort}
        practice[code] = practice_effects(weekend, code, target["session_id"], update_cutoff, predict, key, circuit) if update else {
            "sessions": [], "matched_laps": {}, "adjustments_s_per_lap": {},
        }
        options[code] = candidates(predict, reference, key, circuit, distance, caps, pit_loss["seconds"],
                                   profiles[code], practice[code]["adjustments_s_per_lap"])
    first_code, second_code = codes
    allocation = allocate(options[first_code], options[second_code])
    if allocation is None:
        raise ValueError("No feasible non-stacking Red Bull tyre plans")
    first, second = allocation
    team = {
        "name": drivers[0]["team_name"], "drivers": codes, "grid_positions": positions,
        "priority": first_code if all(code in priority_order for code in codes) else None,
        "priority_reason": "official starting grid" if use_grid else "championship order",
        "plans": {first_code: driver_plan(first, second, options[first_code], profiles[first_code], True),
                  second_code: driver_plan(second, first, options[second_code], profiles[second_code], False)},
        "practice": practice,
    }
    return {
        "session": {key: target[key] for key in ("session_id", "event_name", "season", "fastf1_circuit_key",
                    "circuit_name", "scheduled_start_utc", "race_laps")},
        "strategy": {
            "cutoff_utc": cutoff.isoformat(), "team": team, "history": history, "pit_loss": pit_loss,
            "race_day_cutoff_utc": update_cutoff.isoformat() if update_cutoff else None, "grid": grid,
            "weather": before_cutoff(target.get("weather"), cutoff), "historical_track_c": historical_temp,
            "tyres": tyres, "standings": standings, "roster_race": roster_race, "window_s": WINDOW_S,
            "traffic_supported": bool(traffic), "stint_caps": caps, "validation": validation,
            "training_laps": sum(row["n"] for row in training),
            "training_race_ids": sorted(grouped), "training_sources": [str(pace_path), str(stint_path)],
            "wet_laps": sum(row["n"] for row in metrics if row["metric_type"] == "strategy_pace"
                            and row["compound"] in {"INTERMEDIATE", "WET"} and row["session_id"] in venue),
        },
    }


def select_target(path, archive):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    if not path.is_dir():
        raise FileNotFoundError(path)
    observed = list(rows(archive / "sessions.jsonl"))
    completed = {record["session_id"] for record in observed}
    latest = max(datetime.fromisoformat(record["scheduled_start_utc"]) for record in observed)
    pending = [json.loads(file.read_text(encoding="utf-8")) for file in sorted(path.glob("*_target.json"))]
    return min((event for event in pending if event["session_id"] not in completed
                and datetime.fromisoformat(event["scheduled_start_utc"]) > latest),
               key=lambda event: datetime.fromisoformat(event["scheduled_start_utc"]), default=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "pace", "stints", "target", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--weekend", type=Path, default=Path(__file__).resolve().parents[1] / "dashboard/data/published/weekend_briefing.js")
    args = parser.parse_args()
    target = select_target(args.target, args.archive)
    weekend = {}
    if target and target.get("race_day_update") and args.weekend.is_file():
        weekend = json.loads(args.weekend.read_text(encoding="utf-8").strip()
                             .removeprefix("window.F1_WEEKEND_BRIEFING = ").removesuffix(";"))
    edition = f"{target['fastf1_circuit_key']}:{target['scheduled_start_utc'][:10]}" if target else None
    forecast = build(args.archive, args.pace, args.stints, target, weekend.get(edition, [])) if target else {"completed": True}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    staged = args.output.with_suffix(".tmp")
    payload = {} if forecast.get("completed") else {
        edition: forecast
    }
    content = json.dumps(payload, separators=(",", ":"), allow_nan=False)
    prefix = "window.F1_STRATEGY_FORECASTS = " if args.output.suffix == ".js" else ""
    staged.write_text(prefix + content + (";\n" if prefix else "\n"), encoding="utf-8")
    staged.replace(args.output)
    print("Published completed races only" if forecast.get("completed")
          else "Published Red Bull forecast")


if __name__ == "__main__":
    main()
