"""Build the experimental planner and chronological validation from Hadoop data."""

import argparse
from collections import defaultdict
from datetime import datetime
from itertools import product
import json
from pathlib import Path
from statistics import mean

import numpy as np

from build_strategy_forecast import build, practice_effects, rows
from compound_wear import CODES, race_day_fit
from forecast_plans import WINDOW_S, allocate, candidates, summarize, unstacked
from frozen_sector_pace import attach_absolute_curves
from run_ml_strategy import scenario
from sector_pace import attach_curves

TEAM = "red_bull"
TRAFFIC_SEED = 2026
TRAFFIC_DRAWS = 1000
TRAFFIC_THRESHOLD_S = 2.0
TRAFFIC_COST_S = 2.0
MIN_TRAFFIC_RACES = 4
MIN_LAP_SAMPLES = 12


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def timestamp(value):
    time = datetime.fromisoformat(value)
    if time.utcoffset() is None:
        raise ValueError("Strategy timestamps must include their UTC offset")
    return time


def validate_event(event):
    start, training, evidence = map(timestamp, (
        event["scheduled_start_utc"], event["training_cutoff_utc"], event["cutoff_utc"],
    ))
    if not training <= evidence < start or not event["evidence_utc"] or any(
        timestamp(value) >= evidence for value in event["evidence_utc"].values()
    ):
        raise ValueError("Training and timestamped race-day evidence must precede the race")
    if len(set(event["allocation"].values())) != 3 or set(event["allocation"]) != {"SOFT", "MEDIUM", "HARD"} or (
        not set(event["allocation"].values()) <= set(CODES)
    ):
        raise ValueError("Expected three distinct physical slick compounds")
    if len(event["drivers"]) != 2 or not 0 < event["green_pit_loss_s"] < 60:
        raise ValueError("Expected two drivers and a supported green-flag pit loss")
    if not event["mandatory_race_compounds"] or not set(event["mandatory_race_compounds"]) <= set(event["allocation"]):
        raise ValueError("A valid mandatory dry compound is required")
    for entry in event["drivers"].values():
        for inventory in ("fresh", "used"):
            if inventory == "used" and entry.get(inventory) is None:
                continue
            if set(entry[inventory]) != set(event["allocation"]) or any(
                type(count) is not int or count < 0 for count in entry[inventory].values()
            ):
                raise ValueError("Tyre inventory must list nonnegative counts for every compound")
    return training, evidence


def traffic_samples(metrics, venue, loss, distance):
    """Count rejoining behind a slower car using timing known through each lap."""
    clocks = defaultdict(dict)
    for row in metrics:
        if row["metric_type"] == "strategy_rejoin" and row["session_id"] in venue:
            clocks[row["session_id"]][row["lap"]] = row["arrivals"]
    race_samples = []
    for sid, laps in sorted(clocks.items()):
        counts = np.zeros(distance + 1, dtype=int)
        hits = np.zeros_like(counts)
        for lap, arrivals in laps.items():
            if not 2 <= lap < distance or len(arrivals) < 8:
                continue
            previous = {driver: clock for driver, clock, _ in laps.get(lap - 1, [])}
            clean = [(d, clock, clock - previous[d]) for d, clock, ok in arrivals if ok and d in previous]
            for driver, clock, pace in clean:
                counts[lap] += 1
                hits[lap] += any(other != driver and 0 < clock + loss - ahead <= TRAFFIC_THRESHOLD_S
                                 and slower > pace + 0.5 for other, ahead, slower in clean)
        if counts.sum():
            race_samples.append((sid, counts, hits))
    if len(race_samples) < MIN_TRAFFIC_RACES:
        return None
    counts = np.asarray([sample[1] for sample in race_samples])
    hits = np.asarray([sample[2] for sample in race_samples])
    supported = (counts.sum(axis=0) >= MIN_LAP_SAMPLES) & ((counts > 0).sum(axis=0) >= MIN_TRAFFIC_RACES)
    if not supported.any():
        return None
    rng = np.random.default_rng(TRAFFIC_SEED)
    indices = rng.integers(len(counts), size=(TRAFFIC_DRAWS, len(counts)))
    denominator = counts[indices].sum(axis=1)
    draws = np.divide(hits[indices].sum(axis=1), denominator, where=denominator > 0,
                      out=np.zeros(denominator.shape))
    draws[:, ~supported] = 0
    return {"draws": draws, "races": [sample[0] for sample in race_samples],
            "samples": counts.sum(axis=0), "supported": supported}


def sorted_plans(plans):
    return sorted(plans, key=lambda plan: (plan["seconds"], plan["stops"], plan["tyres"]))


def paired(options, codes, shared_lap=None):
    pair = allocate(*(options[code] for code in codes), shared_lap=shared_lap)
    if not pair:
        return None
    return {code: summarize(pair[i], options[code], pair[1 - i], shared_lap=shared_lap)
            for i, code in enumerate(codes)}


def simulate_scenarios(event, options, base, codes, traffic, spec, weather):
    distance, loss = event["race_laps"], event["green_pit_loss_s"]
    control_lap = spec.get("control_lap")
    scenarios = {}

    def blocked(key, label, detail):
        scenarios[key] = {"label": label, "detail": detail, "plans": None}

    blocked("yellow", "Local yellow",
            "Sector and duration are unknown. Lift through the affected sector and reassess pace when clear; no pit discount or timed result is applied.")
    for key, title in (("vsc", "VSC"), ("sc", "Safety Car")):
        assumed = spec.get(f"{key}_pit_loss_s")
        if not isinstance(control_lap, int) or not (0 < control_lap < distance) or assumed is None or not 0 < assumed < loss:
            blocked(key, title, "A feasible intervention lap and a sourced or explicitly assumed pit loss are required.")
            continue
        plans = paired({code: scenario(options[code], control_lap, loss - assumed) for code in codes}, codes)
        explanations = {code: (
            f"Take the reduced-loss stop if the pit lane is open. The next set covers the planned distance."
            if control_lap in plans[code]["stops"] else
            "Stay out at the intervention lap. The coordinated plan is quicker within the stint and inventory limits."
        ) for code in codes} if plans else {}
        scenarios[key] = {"label": f"If {title} starts on lap {control_lap}", "plans": plans,
                          "detail": f"Scenario assumption: {assumed:g} s pit loss at this lap only; pit lane open.",
                          "explanations": explanations}

    restart = spec.get("red_flag")
    if not restart or not (0 < restart["lap"] < distance) or not restart.get("rule_source"):
        blocked("red", "Red-flag restart", "A restart lap, remaining distance, and a dated restart tyre rule are required.")
    else:
        lap = restart["lap"]
        # Freeze the pre-suspension opening stint; ordinary stops still share one box.
        options_restart = {code: sorted_plans({**plan, "seconds": plan["seconds"] - loss}
                           for plan in options[code] if plan["stops"][0] == lap) for code in codes}
        plans = paired(options_restart, codes, shared_lap=lap)
        scenarios["red"] = {
            "label": f"Red flag after lap {lap}", "plans": plans, "restart_lap": lap,
            "detail": f"Scenario assumption: both cars are still on their opening set. A permitted fresh-set change during suspension has zero modeled pit loss. {distance - lap} racing laps remain."
                      if plans else "No verified fresh-set pair can cover the restart distance under the dry compound rule.",
            "source": restart["rule_source"],
            "explanations": {code: "Fit the restart set during suspension. The remaining stints obey the same wear and fresh-set limits." for code in codes},
        }

    for key, meaning in (("early", "Early rain"), ("late", "Late rain")):
        lap = spec.get(f"{key}_rain_lap")
        if type(lap) is not int or not 0 < lap < distance:
            blocked(key, meaning, "A feasible rain-arrival lap is needed for this scenario.")
        else:
            change = ("Keep the opening slick only while grip holds. Fit Intermediates once wet sectors make them quicker."
                      if key == "early" else
                      "If the dry stop is still ahead, avoid a second stop by waiting for the crossover when grip allows. If already on the second slick, react to sector pace.")
            blocked(key, f"{meaning} on lap {lap}", f"{change} {weather['wet_laps']} eligible wet-tyre laps at the circuit. Crossover pace and wet-set age are unverified.")
            scenarios[key]["explanations"] = {code: (
                "Rain would arrive before your dry-plan stop. Keep an Intermediate ready if the sectors call for a crossover."
                if lap <= base[code]["stops"][0] else
                "Your dry-plan stop comes before this rain scenario. Reassess the current set at the crossover."
            ) for code in codes}
    blocked("wet", "Wet race", "Follow race control on wet start or restart requirements. Use full wets for standing water and reassess for Intermediates as the track drains. Wet set inventory and crossover pace are unverified.")

    if traffic is None or not traffic["supported"][1:].any():
        blocked("traffic", "Pit-exit traffic", "Too few historical races with supported rejoin timings.")
    else:
        draws = traffic["draws"]
        expected = draws.mean(axis=0) * TRAFFIC_COST_S
        rescored = {code: sorted_plans({**plan, "seconds": plan["seconds"] + sum(expected[lap] for lap in plan["stops"])}
                    for plan in options[code]) for code in codes}
        plans = paired(rescored, codes)
        comparisons, explanations = {}, {}
        for index, code in enumerate(codes):
            lap = base[code]["stops"][0]
            teammate = plans[codes[1 - index]]
            now = next((p for p in rescored[code] if p["stops"][0] == lap and unstacked(p, teammate)), None)
            later = next((p for p in rescored[code] if p["stops"][0] > lap and unstacked(p, teammate)), None)
            if not traffic["supported"][lap] or not now or not later or not all(
                traffic["supported"][stop] for p in (now, later) for stop in p["stops"]
            ):
                explanations[code] = "A matched stop-now versus extend comparison lacks supported rejoin timings or a feasible later stop."
                continue
            now_draw = now["seconds"] - sum(expected[stop] for stop in now["stops"]) + TRAFFIC_COST_S * draws[:, now["stops"]].sum(axis=1)
            later_draw = later["seconds"] - sum(expected[stop] for stop in later["stops"]) + TRAFFIC_COST_S * draws[:, later["stops"]].sum(axis=1)
            comparisons[code] = {"stop_now": lap, "stay_out_until": later["stops"][0],
                                 "observations": int(traffic["samples"][lap]),
                                 "extend_faster_percent": round(100 * float(np.mean(later_draw < now_draw)), 1)}
            explanations[code] = f"Compare pitting on lap {lap} with extending to lap {later['stops'][0]}. The estimate uses past races, with the same sampled conditions for both plans."
        scenarios["traffic"] = {
            "label": "Pit-exit traffic", "plans": plans, "comparisons": comparisons, "explanations": explanations,
            "detail": "Historical rejoin proxy: slower clean-lap car within two seconds after pit loss. Assumes two seconds of delay when blocked. Unsupported laps carry no estimated cost. No live gaps are available.",
        }
    return scenarios


def planner(event, sessions, metrics, nominations, weekend, spec, weather, *, all_scenarios=True):
    training, evidence = validate_event(event)
    sid = event["session_id"]
    past = {row["session_id"]: row for row in sessions if row["session_type"] == "Race"
            and row["session_id"] != sid and timestamp(row["scheduled_start_utc"]) < training}
    eligible = [row for row in metrics if row["session_id"] in past]
    train_predict, caps, fitted = race_day_fit(eligible, nominations, event["allocation"])
    codes = sorted(event["drivers"], key=lambda code: (
        event["drivers"][code]["grid"] if type(event["drivers"][code]["grid"]) is int else 99, code))
    distance = event["race_laps"]
    by_opening, practice = {}, {}
    for code in codes:
        practice[code] = practice_effects(weekend, code, sid, evidence, train_predict, TEAM, event["circuit"])
        plans = candidates(train_predict, 0, TEAM, event["circuit"], distance, caps, event["green_pit_loss_s"],
                           {}, practice[code]["adjustments_s_per_lap"], inventory=event["drivers"][code]["fresh"],
                           mandatory=event["mandatory_race_compounds"])
        by_opening[code] = defaultdict(list)
        for plan in plans:
            by_opening[code][plan["tyres"][0]].append(plan)

    venue = {key for key, row in past.items() if row["fastf1_circuit_key"] == event["circuit"]}
    traffic = traffic_samples(eligible, venue, event["green_pit_loss_s"], distance) if all_scenarios else None
    default = event["opening"]
    pairs = [tuple(default[code] for code in codes)] if not all_scenarios else product(
        *(by_opening[code] for code in codes))
    branches = {}
    for tyres in pairs:
        options = {code: by_opening[code][tyre] for code, tyre in zip(codes, tyres)}
        base = paired(options, codes)
        if base:
            branches["/".join(tyres)] = {"base": base, "scenarios": (
                simulate_scenarios(event, options, base, codes, traffic, spec, weather) if all_scenarios else {})}
    key = "/".join(default[code] for code in codes)
    if key not in branches:
        raise ValueError("No legal coordinated plan for the requested opening tyres")
    return {
        "mode": "Experimental · pre-race", "drivers": codes, "entries": event["drivers"], "opening": default,
        "branches": branches, "default": key, "allocation": event["allocation"],
        "mandatory": event["mandatory_race_compounds"], "references": event.get("references", []),
        "sources": event["sources"], "evidence_utc": event["evidence_utc"],
        "training_cutoff_utc": training.isoformat(), "race_day_cutoff_utc": evidence.isoformat(),
        "replay_cutoff": None, "green_pit_loss_s": event["green_pit_loss_s"],
        "pit_loss_basis": event["pit_loss_basis"], "stint_caps": caps, "window_s": WINDOW_S,
        "training_races": sorted({row["session_id"] for row in fitted}),
        "training_laps": sum(row["n"] for row in fitted), "practice": practice,
        "weather": weather.get("forecast"), "wet_laps": weather.get("wet_laps"), "historical_weather": weather.get("historical"),
        "traffic": {"seed": TRAFFIC_SEED, "draws": TRAFFIC_DRAWS,
                    "races": traffic["races"], "supported_laps": int(traffic["supported"].sum()),
                    "calibration": "Uncalibrated bootstrap comparison; too few independent held-out races."} if traffic else None,
    }


def load_events(directory):
    spec = read(directory / "planner_events.json")
    events = {event["session_id"]: event for event in spec["events"]}
    for filename in spec["race_day_files"]:
        event = read(directory / filename)
        sid = event["session_id"]
        events[sid] = {**event, **spec["overrides"].get(sid, {})}
    return events, read(directory / spec["nominations"]), read(directory / "replay_outcomes.json")


def current_target(event, sessions):
    session = next((row for row in sessions if row["session_id"] == event["session_id"]), {})
    target = {
        "session_id": event["session_id"], "event_name": event["name"],
        "fastf1_circuit_key": event["circuit"], "circuit_name": session.get("circuit_name", event["name"]),
        "season": timestamp(event["scheduled_start_utc"]).year, "race_laps": event["race_laps"],
        "scheduled_start_utc": event["scheduled_start_utc"], "forecast_cutoff_utc": event["training_cutoff_utc"],
        "verified_roster": list(event["drivers"]),
    }
    if "grid" in event["evidence_utc"]:
        target["race_day_update"] = {"cutoff_utc": event["cutoff_utc"], "grid": {
            "issued_utc": event["evidence_utc"]["grid"],
            "positions": {code: item["grid"] if type(item["grid"]) is int else 99
                          for code, item in event["drivers"].items()},
            "source": event["sources"]["grid"],
        }}
    # Earlier races use the same declared loss assumption as the experimental model.
    target["pit_loss"] = {"seconds": event["green_pit_loss_s"],
                          "issued_utc": "2026-01-01T00:00:00Z"}
    return target


def write_report_score(event, experimental, current, outcome):
    first_stops = {}
    benchmarks = event["benchmark"]
    ordered = experimental["drivers"]
    offered = [range(benchmarks[code]["window"][0], benchmarks[code]["window"][1] + 1) for code in ordered]
    center = [sum(benchmarks[code]["window"]) // 2 for code in ordered]
    pit_pair = min((pair for pair in product(*offered) if pair[0] != pair[1]),
                   key=lambda pair: (sum(abs(lap - middle) for lap, middle in zip(pair, center)),
                                     abs(pair[0] - center[0]), pair))
    base = experimental["branches"][experimental["default"]]["base"]
    for index, code in enumerate(ordered):
        truth = outcome["drivers"][code]
        reference = {"tyres": benchmarks[code]["tyres"], "stops": [pit_pair[index]],
                     "windows": [list(offered[index])]}
        first_stops[code] = {
            "actual": truth,
            "methods": {name: {
                "tyres": plan["tyres"], "stops": plan["stops"], "windows": plan["windows"],
                "absolute_error": abs(plan["stops"][0] - truth["stops"][0]),
                "exact_sequence": list(plan["tyres"]) == truth["tyres"],
                "window_hit": truth["stops"][0] in plan["windows"][0],
            } for name, plan in (("Physical wear", base[code]), ("Current model", current[code]["primary"]),
                                 ("Published benchmark", reference))},
        }
    return first_stops


def validation(events, outcomes, sessions, metrics, nominations, weekend, archive, pace, stints, forecasts):
    results = {}
    for sid, event in sorted(events.items(), key=lambda item: item[1]["scheduled_start_utc"]):
        if sid not in outcomes:
            continue
        key = f"{event['circuit']}:{event['scheduled_start_utc'][:10]}"
        before = [row for row in weekend.get(key, []) if row.get("scheduled_end_utc")]
        experimental = planner(event, sessions, metrics, nominations, before, {}, {}, all_scenarios=False)
        legacy = forecasts.get(key)
        if legacy is None:
            legacy = build(archive, pace, stints, current_target(event, sessions), before, allow_observed_target=True)
        outcome = outcomes[sid]
        if outcome["observed_on"] < event["scheduled_start_utc"][:10]:
            raise ValueError("Invalid observation date for replay outcomes")
        results[sid] = {"name": event["name"], "training_cutoff_utc": experimental["training_cutoff_utc"],
                        "race_day_cutoff_utc": experimental["race_day_cutoff_utc"], "in_race_cutoff": None,
                        "training_laps": experimental["training_laps"],
                        "opening": experimental["opening"], "source": outcome["source"],
                        "observed_on": outcome["observed_on"], "benchmark": event["benchmark"],
                        "drivers": write_report_score(event, experimental, legacy["strategy"]["team"]["plans"], outcome)}
    records = [driver for event in results.values() for driver in event["drivers"].values()]
    summary = {}
    for label, included in (
        ("all", records),
        ("green", [row for row in records if row["actual"]["first_stop_status"] == "green"]),
        ("flagged", [row for row in records if row["actual"]["first_stop_status"] != "green"]),
    ):
        measures = defaultdict(list)
        for row in included:
            for name, score in row["methods"].items():
                measures[name].append(score)
        summary[label] = {name: {
            "n": len(scores), "mae_laps": round(mean(score["absolute_error"] for score in scores), 3),
            "exact_sequences": sum(score["exact_sequence"] for score in scores),
            "window_hits": sum(score["window_hit"] for score in scores),
        } for name, scores in measures.items()}
    return {"races": results, "summary": summary, "calibration": "No calibration claim. The held-out sample has eight driver-races and no replay-labelled rejoin comparisons.",
            "method": "Whole-race chronological holdouts. First on-track pit stop scored; restart changes stay in tyre sequences. Green indicates the stop itself. Published benchmark uses midpoint, staggered if needed, with the original window for coverage."}


def observed_strategies(archive_bundle):
    result = {}
    for key, data in archive_bundle["sessions"].items():
        drivers = []
        for row in data["entrants"]:
            if row["team_id"] != TEAM:
                continue
            entrant = row["entrant_id"]
            stints = sorted((item for item in data["stints"] if item["entrant_id"] == entrant), key=lambda item: item["stint"])
            drivers.append({"code": row["driver_code"], "grid": row.get("grid_position"),
                            "finish": row.get("finish_position"),
                            "stints": [{"tyre": item["compound"], "start": item["start_lap"], "end": item["end_lap"],
                                        "median_s": item["median_lap_time_s"]} for item in stints],
                            "stops": sorted(item["entry_lap"] for item in data["pit_visits"]
                                            if item["entrant_id"] == entrant and item["entry_lap"] is not None)})
        result[key] = {"observed_drivers": drivers}
    return result


def read_js(path):
    return json.loads(path.read_text(encoding="utf-8").split(" = ", 1)[1].strip().removesuffix(";"))


def attach_pirelli(planner, event):
    sources = event["sources"]
    published = event["evidence_utc"].get("weekend_report") or event["evidence_utc"].get("sets_and_weekend_report")
    references = [{**ref, "windows": [ref["window"]]} for ref in event.get("references", [])]
    alternate = event.get("high_degradation_alternative")
    if alternate:
        references.append(alternate)
    if event.get("unwindowed_alternative"):
        references.append({"tyres": event["unwindowed_alternative"], "windows": [], "basis": "Published alternative"})
    references = [{**ref, "source": ref.get("source") or sources.get("weekend_report"),
                   "issued_utc": ref.get("issued_utc") or published} for ref in references]
    cutoff = timestamp(event["cutoff_utc"])
    references = [ref for ref in references if ref["source"] and ref["issued_utc"] and timestamp(ref["issued_utc"]) < cutoff]
    planner["pirelli"] = {
        "allocation": event["allocation"], "allocation_source": sources.get("mandatory_compounds") or sources.get("weekend_report"),
        "sets": {code: {kind: {compound: (entry.get(kind) or {}).get(compound) for compound in event["allocation"]}
                        for kind in ("fresh", "used")} for code, entry in event["drivers"].items()},
        "sets_source": sources.get("sets"), "sets_issued_utc": event["evidence_utc"].get("sets") or event["evidence_utc"].get("sets_and_weekend_report"),
        "references": references,
    }
    reference_by_order = defaultdict(list)
    for ref in references:
        if ref["windows"]:
            reference_by_order[tuple(ref["tyres"])].append(ref)
    for branch in planner["branches"].values():
        plans = [branch["base"], *(case["plans"] for case in branch["scenarios"].values() if case["plans"])]
        for pair in plans:
            for plan in pair.values():
                plan["pirelli_windows"] = reference_by_order.get(tuple(plan["tyres"]), [])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-browser", nargs=2, type=Path, metavar=("REPORT", "OUTPUT"))
    for name in ("archive", "pace", "stints", "targets", "weekend", "legacy", "archive-bundle", "output"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--hdfs-sources", nargs=5, metavar=("ARCHIVE", "RACE_OUT", "WEEKEND_ARCHIVE", "WEEKEND_OUT", "TARGETS"))
    args = parser.parse_args()
    if args.export_browser:
        report, output = args.export_browser
        data = read(report)
        output.write_text("window.F1_STRATEGY_FORECASTS = " + json.dumps(data["forecasts"], separators=(",", ":"), allow_nan=False)
                          + ";\nwindow.F1_OBSERVED_STRATEGIES = " + json.dumps(data["observed"], separators=(",", ":"), allow_nan=False)
                          + ";\n", encoding="utf-8")
        return
    if not all((args.archive, args.pace, args.stints, args.targets, args.weekend, args.legacy, args.archive_bundle, args.output)):
        parser.error("Build mode requires all input and output paths")
    forecasts = read_js(args.legacy)
    report = {"forecasts": forecasts, "observed": observed_strategies(read_js(args.archive_bundle))}
    config = args.targets / "planner_events.json"
    if not config.is_file():
        args.output.write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
        return
    events, nomination_input, outcomes = load_events(args.targets)
    sessions, metrics = list(rows(args.archive / "sessions.jsonl")), list(rows(args.pace))
    nominations = nomination_input["hard_medium_soft"]
    weekend = read_js(args.weekend)
    audits = validation(events, outcomes, sessions, metrics, nominations, weekend, args.archive, args.pace, args.stints, forecasts)
    report["validation"] = audits
    report["hdfs_inputs"] = dict(zip(("race_archive", "race_reducers", "weekend_archive", "weekend_reducer", "dated_targets"), args.hdfs_sources or ()))
    for key, forecast in forecasts.items():
        sid = forecast["session"]["session_id"]
        old = forecast["strategy"]
        event = events.get(sid)
        if event is None:
            old["planner_unavailable"] = "Dated physical allocation, inventory and race-day settings are missing for this target."
            continue
        if timestamp(event["training_cutoff_utc"]) != timestamp(old["cutoff_utc"]):
            raise ValueError("Experimental and current Austin cutoffs disagree")
        if old["race_day_cutoff_utc"] is None or timestamp(event["cutoff_utc"]) != timestamp(old["race_day_cutoff_utc"]):
            raise ValueError("Experimental and current race-day cutoffs disagree")
        condition = {"forecast": old["weather"], "historical": old["history"], "wet_laps": old["wet_laps"]}
        try:
            experimental = planner(event, sessions, metrics, nominations, weekend.get(key, []),
                                   event.get("scenarios", {}), condition)
        except ValueError as error:
            old["planner_unavailable"] = str(error)
            continue
        experimental["validation"] = {"summary": audits["summary"], "method": audits["method"],
                                      "calibration": audits["calibration"],
                                      "races": {key: {"name": replay["name"], "source": replay["source"]}
                                                for key, replay in audits["races"].items()}}
        experimental["nomination_sources"] = nomination_input["sources"]
        experimental["sources"]["weather"] = (old["weather"] or {}).get("source")
        experimental["hdfs_inputs"] = report["hdfs_inputs"]
        experimental["qualifying_sessions"] = [row["session_type"] for row in weekend.get(key, [])
            if "Qualifying" in row["session_type"] and row.get("scheduled_end_utc")
            and timestamp(row["scheduled_end_utc"]) < timestamp(event["cutoff_utc"])]
        attach_pirelli(experimental, event)
        experimental["sector_pace"] = attach_curves(experimental, event, metrics, sessions, nominations,
                                                    [session for edition in weekend.values() for session in edition])
        absolute_model = event.get("absolute_sector_model")
        if absolute_model:
            filename = absolute_model["file"]
            target_root = report["hdfs_inputs"].get("dated_targets")
            attach_absolute_curves(experimental, event, sessions, args.targets / filename, absolute_model["name"],
                                   f"{target_root}/{filename}" if target_root else filename)
        old["planner"] = experimental
    args.output.write_text(json.dumps(report, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    print(f"Generated {len(forecasts)} forecasts and {len(audits['races'])} chronological replays")


if __name__ == "__main__":
    main()
