#!/usr/bin/env python3
"""Hadoop Streaming mapper for lap pace, tire-age degradation, and sector splits.

Reads normalized lap JSON Lines from stdin, filters to eligible clean laps,
and emits 5-part tab-delimited keys:
    <metric_type>\t<session_id>\t<team_id>\t<dim1>\t<dim2>\t<json_payload>
"""

import json
from math import isfinite
import os
import sys


def emit(metric_type: str, session_id: str, team_id: str, dim1: str, dim2: str, payload: dict) -> None:
    print(f"{metric_type}\t{session_id}\t{team_id}\t{dim1}\t{dim2}\t{json.dumps(payload, separators=(',', ':'))}")


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue

        record = json.loads(line)
        strategy = os.environ.get("F1_STRATEGY_METRICS") == "1"
        session_id = record.get("session_id")
        lap_number = record.get("lap_number")
        lap_end = record.get("lap_end_s")
        if (strategy and session_id and record.get("team_id") and lap_number == 1
                and record.get("stint") == 1 and record.get("compound") in {"SOFT", "MEDIUM", "HARD"}):
            emit("strategy_start", session_id, record["team_id"], record["entrant_id"], "-", {
                "compound": record["compound"],
            })
        if strategy and session_id and lap_number and lap_end is not None and isfinite(lap_end):
            emit("strategy_rejoin", session_id, "-", f"{int(lap_number):04d}", "-", {
                "lap": lap_number, "driver": record["driver_number"], "end_s": lap_end,
                "clean": bool(record.get("clean_lap")),
            })
        if not record.get("clean_lap") or record.get("lap_time_s") is None:
            continue

        session_id = record.get("session_id")
        team_id = record.get("team_id")
        lap_number = record.get("lap_number")
        lap_time_s = record.get("lap_time_s")

        if session_id is None or team_id is None:
            continue

        if lap_number is not None:
            emit(
                "lap_pace",
                session_id,
                team_id,
                f"{int(lap_number):04d}",
                "-",
                {"lap": int(lap_number), "lap_time_s": lap_time_s},
            )

        compound = record.get("compound")
        tire_age = record.get("tire_age_laps")
        if (strategy and lap_number and compound in {"SOFT", "MEDIUM", "HARD", "INTERMEDIATE", "WET"}
                and tire_age and tire_age > 0 and isfinite(tire_age) and lap_time_s > 0 and isfinite(lap_time_s)):
            bucket = (lap_number - 1) // 5
            age_phase = f"{int(tire_age):03d}:{bucket:03d}"
            emit("strategy_pace", session_id, team_id, compound, age_phase,
                 {"age": tire_age, "lap": lap_number, "lap_time_s": lap_time_s})
            sectors = {}
            for number in (1, 2, 3):
                value = record.get(f"sector_{number}_s")
                if type(value) in (int, float) and isfinite(value) and value > 0:
                    sectors[f"s{number}"] = value
            if sectors:
                emit("strategy_sector", session_id, team_id, compound, age_phase,
                     {"age": tire_age, "phase": bucket, **sectors})
        if compound and tire_age is not None:
            emit(
                "tire_age",
                session_id,
                team_id,
                str(compound),
                f"{int(tire_age):04d}",
                {"compound": str(compound), "age": int(tire_age), "lap_time_s": lap_time_s},
            )

        emit(
            "sector_split",
            session_id,
            team_id,
            "-",
            "-",
            {
                "s1": record.get("sector_1_s"),
                "s2": record.get("sector_2_s"),
                "s3": record.get("sector_3_s"),
            },
        )


if __name__ == "__main__":
    main()
