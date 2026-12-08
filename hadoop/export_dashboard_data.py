#!/usr/bin/env python3
"""Build compact dashboard serving files from Hadoop stint_summary + pilot tables.

Writes:
  - dashboard/data/pilot_dashboard.json
  - dashboard/data/pilot_dashboard.js  (for zero-server file:// preview support)
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def load_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def load_stints(stint_path: Path) -> list[dict]:
    if stint_path.is_dir():
        files = sorted(
            p
            for p in stint_path.iterdir()
            if p.is_file() and not p.name.startswith("_") and not p.name.startswith(".")
        )
    else:
        files = [stint_path]
    rows: list[dict] = []
    for file_path in files:
        rows.extend(load_jsonl(file_path))
    return rows


def percentile_linear(sorted_values: list[float], p: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Export dashboard serving JSON/JS from Hadoop output.")
    parser.add_argument(
        "--stints",
        type=Path,
        default=repo_root / "hadoop/out/stint_summary_hadoop",
        help="Path to Hadoop stint_summary output directory or file.",
    )
    parser.add_argument(
        "--pace",
        type=Path,
        default=None,
        help="Optional path to Hadoop pace_analysis output directory or file.",
    )
    parser.add_argument(
        "--strategy",
        type=Path,
        action="append",
        help="Optional path to a strategy replay report. Repeat for multiple seasons.",
    )
    parser.add_argument(
        "--pilot-dir",
        type=Path,
        default=repo_root / "data/pilot",
        help="Path to pilot JSONL directory.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=repo_root / "dashboard/data",
        help="Output directory for serving files.",
    )
    parser.add_argument("--bundle-name", choices=("pilot_dashboard", "archive_dashboard"), default="pilot_dashboard")
    args = parser.parse_args()

    stint_path = args.stints
    if not stint_path.exists():
        fallback = repo_root / "hadoop/out/stint_summary/part-00000.jsonl"
        if fallback.exists():
            stint_path = fallback
        else:
            raise FileNotFoundError(f"Could not find stint summary output at {args.stints} or {fallback}")

    pace_path = args.pace
    if pace_path is None:
        for candidate in [
            repo_root / "hadoop/out/pace_analysis_hadoop",
            repo_root / "hadoop/out/pace_analysis/part-00000.jsonl",
        ]:
            if candidate.exists():
                pace_path = candidate
                break

    stints = load_stints(stint_path)
    pace_rows = load_stints(pace_path) if pace_path and pace_path.exists() else []
    strategy_sessions: dict[str, dict] = {}
    forecast_targets = []
    for path in args.strategy or [repo_root / "spark/out/strategy_replay.json"]:
        if path.exists():
            report = json.loads(path.read_text(encoding="utf-8"))
            strategy_sessions.update(report.get("sessions", {}))
            forecast_targets.extend(report.get("forecast_targets", []))
    sessions = load_jsonl(args.pilot_dir / "sessions.jsonl")
    entrants = load_jsonl(args.pilot_dir / "entrants.jsonl")
    pit_visits = load_jsonl(args.pilot_dir / "pit_visits.jsonl")
    conditions = load_jsonl(args.pilot_dir / "conditions.jsonl")
    coverage_path = args.pilot_dir / "coverage.json"
    feed_rows = {}
    if coverage_path.is_file():
        report = json.loads(coverage_path.read_text(encoding="utf-8"))
        feed_rows = {race["session_id"]: race["feed_rows"] for race in report["sessions"]}

    laps: list[dict] = []
    for lap_file in sorted((args.pilot_dir / "laps").glob("*.jsonl")):
        laps.extend(load_jsonl(lap_file))

    stints_by_session: dict[str, list[dict]] = defaultdict(list)
    for row in stints:
        stints_by_session[row["session_id"]].append(row)

    entrants_by_session: dict[str, list[dict]] = defaultdict(list)
    entrant_lookup: dict[str, dict] = {}
    for row in entrants:
        entrants_by_session[row["session_id"]].append(row)
        entrant_lookup[row["entrant_id"]] = row

    pits_by_session: dict[str, list[dict]] = defaultdict(list)
    for row in pit_visits:
        pits_by_session[row["session_id"]].append(row)

    cond_by_session: dict[str, list[dict]] = defaultdict(list)
    for row in conditions:
        cond_by_session[row["session_id"]].append(row)

    laps_by_session: dict[str, list[dict]] = defaultdict(list)
    for row in laps:
        laps_by_session[row["session_id"]].append(row)

    pace_by_session: dict[str, list[dict]] = defaultdict(list)
    for row in pace_rows:
        pace_by_session[row["session_id"]].append(row)

    payload_sessions: dict[str, dict] = {}
    for sess in sessions:
        sid = sess["session_id"]
        circuit_key = str(sess["fastf1_circuit_key"])
        edition_id = sess["scheduled_start_utc"][:10]
        lookup_key = f"{circuit_key}:{edition_id}"

        sess_entrants = sorted(entrants_by_session[sid], key=lambda r: (r["team_id"], int(r["driver_number"])))
        sess_stints = sorted(stints_by_session[sid], key=lambda r: (r["team_id"], int(r["driver_number"]), r["stint"]))
        sess_pits = sorted(pits_by_session[sid], key=lambda r: (
            r["entrant_id"], r["entry_lap"] is None, r["entry_lap"] or 0
        ))
        sess_laps = laps_by_session[sid]

        # Teams present in session
        teams_map: dict[str, str] = {}
        for e in sess_entrants:
            teams_map[e["team_id"]] = e["team_name"]

        # Team clean-lap pace by lap number (median of eligible drivers at each lap)
        lap_times_by_team_lap: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
        clean_times_by_team: dict[str, list[float]] = defaultdict(list)
        clean_times_by_driver: dict[str, list[float]] = defaultdict(list)
        sectors_by_team: dict[str, dict[str, list[float]]] = defaultdict(lambda: {"s1": [], "s2": [], "s3": []})
        tire_age_times: dict[str, dict[str, dict[int, list[float]]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(list))
        )

        for lap in sess_laps:
            if not lap.get("clean_lap") or lap.get("lap_time_s") is None:
                continue
            tid = lap["team_id"]
            eid = lap["entrant_id"]
            lt = lap["lap_time_s"]
            lap_times_by_team_lap[tid][lap["lap_number"]].append(lt)
            clean_times_by_team[tid].append(lt)
            clean_times_by_driver[eid].append(lt)
            if lap.get("sector_1_s") is not None:
                sectors_by_team[tid]["s1"].append(lap["sector_1_s"])
            if lap.get("sector_2_s") is not None:
                sectors_by_team[tid]["s2"].append(lap["sector_2_s"])
            if lap.get("sector_3_s") is not None:
                sectors_by_team[tid]["s3"].append(lap["sector_3_s"])
            if lap.get("compound") and lap.get("tire_age_laps") is not None:
                tire_age_times[tid][lap["compound"]][int(lap["tire_age_laps"])].append(lt)

        team_pace_by_lap: dict[str, list[dict]] = {}
        mr_sectors: dict[str, dict[str, float | None]] = {}
        tire_age_curves: dict[str, dict[str, list[dict]]] = {}

        sess_pace = pace_by_session.get(sid, [])
        if sess_pace:
            by_team_lap: dict[str, list[dict]] = defaultdict(list)
            by_team_comp: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
            for row in sess_pace:
                mt = row["metric_type"]
                tid = row["team_id"]
                if mt == "lap_pace":
                    by_team_lap[tid].append({"lap": row["lap"], "median_s": row["median_s"], "n": row["n"]})
                elif mt == "tire_age":
                    by_team_comp[tid][row["compound"]].append({"age": row["age"], "median_s": row["median_s"], "n": row["n"]})
                elif mt == "sector_split":
                    mr_sectors[tid] = {"s1": row["s1"], "s2": row["s2"], "s3": row["s3"]}
            for tid, items in by_team_lap.items():
                team_pace_by_lap[tid] = sorted(items, key=lambda r: r["lap"])
            for tid, comp_dict in by_team_comp.items():
                tire_age_curves[tid] = {
                    comp: sorted(items, key=lambda r: r["age"])
                    for comp, items in comp_dict.items()
                }
        else:
            for tid, lap_dict in lap_times_by_team_lap.items():
                team_pace_by_lap[tid] = [
                    {"lap": lap_no, "median_s": round(median(vals), 3), "n": len(vals)}
                    for lap_no, vals in sorted(lap_dict.items())
                ]
            for tid, comp_dict in tire_age_times.items():
                tire_age_curves[tid] = {}
                for comp, age_dict in comp_dict.items():
                    tire_age_curves[tid][comp] = [
                        {"age": age, "median_s": round(median(vals), 3), "n": len(vals)}
                        for age, vals in sorted(age_dict.items())
                    ]

        team_summary: dict[str, dict] = {}
        for tid, team_name in sorted(teams_map.items()):
            times = sorted(clean_times_by_team.get(tid, []))
            med = round(median(times), 3) if times else None
            iqr = None
            if len(times) >= 2:
                iqr = round(percentile_linear(times, 0.75) - percentile_linear(times, 0.25), 3)
            elif len(times) == 1:
                iqr = 0.0

            sec = sectors_by_team[tid]
            sectors_val = mr_sectors.get(tid) or {
                "s1": round(median(sec["s1"]), 3) if sec["s1"] else None,
                "s2": round(median(sec["s2"]), 3) if sec["s2"] else None,
                "s3": round(median(sec["s3"]), 3) if sec["s3"] else None,
            }
            team_summary[tid] = {
                "team_id": tid,
                "team_name": team_name,
                "clean_laps": len(times),
                "median_s": med,
                "iqr_s": iqr,
                "stints": sum(1 for s in sess_stints if s["team_id"] == tid),
                "pit_visits": sum(1 for p in sess_pits if entrant_lookup[p["entrant_id"]]["team_id"] == tid),
                "sectors": sectors_val,
            }

        driver_distributions: list[dict] = []
        for e in sess_entrants:
            eid = e["entrant_id"]
            times = sorted(clean_times_by_driver.get(eid, []))
            driver_distributions.append(
                {
                    "entrant_id": eid,
                    "driver_code": e["driver_code"],
                    "driver_number": e["driver_number"],
                    "team_id": e["team_id"],
                    "clean_laps": len(times),
                    "min_s": round(times[0], 3) if times else None,
                    "q1_s": round(percentile_linear(times, 0.25), 3) if times else None,
                    "median_s": round(median(times), 3) if times else None,
                    "q3_s": round(percentile_linear(times, 0.75), 3) if times else None,
                    "max_s": round(times[-1], 3) if times else None,
                }
            )

        weather = [
            {
                "time_s": round(c["time_s"], 1),
                "track_temp_c": c.get("track_temp_c"),
                "air_temp_c": c.get("air_temp_c"),
                "rainfall": bool(c.get("rainfall", False)),
            }
            for c in cond_by_session[sid]
            if c.get("kind") == "weather" and c.get("track_temp_c") is not None
        ]
        track_status = [
            {
                "time_s": round(c["time_s"], 1),
                "status": c.get("track_status"),
                "message": c.get("message"),
            }
            for c in cond_by_session[sid]
            if c.get("kind") == "track_status"
        ]

        compact_laps = [
            {
                "entrant_id": l["entrant_id"],
                "driver_code": entrant_lookup[l["entrant_id"]]["driver_code"],
                "team_id": l["team_id"],
                "lap": l["lap_number"],
                "lap_time_s": round(l["lap_time_s"], 3) if l.get("lap_time_s") is not None else None,
                "compound": l.get("compound"),
                "clean": bool(l.get("clean_lap", False)),
                "exclusions": l.get("exclusion_reasons") or [],
            }
            for l in sorted(sess_laps, key=lambda r: (r["lap_number"], int(r["driver_number"])))
        ]

        payload_sessions[lookup_key] = {
            "session": sess,
            "teams": team_summary,
            "entrants": sess_entrants,
            "stints": sess_stints,
            "pit_visits": sess_pits,
            "team_pace_by_lap": team_pace_by_lap,
            "driver_distributions": driver_distributions,
            "tire_age_curves": tire_age_curves,
            "weather": weather,
            "track_status": track_status,
            "laps": compact_laps,
            "telemetry_available": all(feed_rows.get(sid, {}).get(feed, 0) > 0 for feed in ("car", "position")),
            "strategy": strategy_sessions.get(sid),
        }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    bundle = {
        "source": "hadoop_stint_summary",
        "sessions": payload_sessions,
        "forecast_targets": {
            f'{target["fastf1_circuit_key"]}:{target["scheduled_start_utc"][:10]}': {
                "session": target, "strategy": strategy_sessions[target["session_id"]],
            }
            for target in forecast_targets if target["session_id"] in strategy_sessions
        },
    }

    json_path = args.out_dir / f"{args.bundle_name}.json"
    js_path = args.out_dir / f"{args.bundle_name}.js"
    json_text = json.dumps(bundle, separators=(",", ":"))
    json_path.write_text(json_text, encoding="utf-8")
    js_path.write_text(f"window.F1_SERVING_DATA = {json_text};\n", encoding="utf-8")

    print(
        f"Exported {len(payload_sessions)} session(s) from {stint_path} -> "
        f"{json_path} ({len(json_text) // 1024} KB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
