#!/usr/bin/env python3
"""Hadoop Streaming reducer for lap pace, tire-age degradation, and sector splits."""

import json
from statistics import median
import sys


def finalize_group(key: tuple[str, str, str, str, str], rows: list[dict]) -> dict:
    metric_type, session_id, team_id, _dim1, _dim2 = key

    if metric_type == "lap_pace":
        times = [r["lap_time_s"] for r in rows]
        return {
            "metric_type": "lap_pace",
            "session_id": session_id,
            "team_id": team_id,
            "lap": rows[0]["lap"],
            "median_s": round(median(times), 3),
            "n": len(times),
        }

    if metric_type == "tire_age":
        times = [r["lap_time_s"] for r in rows]
        return {
            "metric_type": "tire_age",
            "session_id": session_id,
            "team_id": team_id,
            "compound": rows[0]["compound"],
            "age": rows[0]["age"],
            "median_s": round(median(times), 3),
            "n": len(times),
        }

    if metric_type == "sector_split":
        s1 = [r["s1"] for r in rows if r.get("s1") is not None]
        s2 = [r["s2"] for r in rows if r.get("s2") is not None]
        s3 = [r["s3"] for r in rows if r.get("s3") is not None]
        return {
            "metric_type": "sector_split",
            "session_id": session_id,
            "team_id": team_id,
            "s1": round(median(s1), 3) if s1 else None,
            "s2": round(median(s2), 3) if s2 else None,
            "s3": round(median(s3), 3) if s3 else None,
            "n_s1": len(s1),
            "n_s2": len(s2),
            "n_s3": len(s3),
        }

    raise ValueError(f"Unknown metric_type: {metric_type}")


def main() -> None:
    current_key: tuple[str, str, str, str, str] | None = None
    buffer: list[dict] = []

    for raw_line in sys.stdin:
        line = raw_line.rstrip("\n")
        if not line:
            continue

        parts = line.split("\t", 5)
        if len(parts) != 6:
            continue

        key = (parts[0], parts[1], parts[2], parts[3], parts[4])
        payload = json.loads(parts[5])

        if current_key is not None and key != current_key:
            print(json.dumps(finalize_group(current_key, buffer), separators=(",", ":")))
            buffer = []

        current_key = key
        buffer.append(payload)

    if current_key is not None and buffer:
        print(json.dumps(finalize_group(current_key, buffer), separators=(",", ":")))


if __name__ == "__main__":
    main()
