#!/usr/bin/env python3
"""Hadoop Streaming reducer for per-stint clean-lap summary statistics.

Reads tab-delimited mapper output sorted by (session_id, entrant_id, stint)
and emits one JSON Lines summary record per stint.
"""

from collections import Counter
import json
from statistics import median
import sys


def percentile_linear(sorted_values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile (0 <= p <= 1) on sorted values."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def finalize_stint(session_id: str, entrant_id: str, rows: list[dict]) -> dict:
    """Aggregate all lap records belonging to a single (session, entrant, stint)."""
    lap_numbers = [r["lap_number"] for r in rows if r.get("lap_number") is not None]
    compounds = [r["compound"] for r in rows if r.get("compound") is not None]
    tire_ages = [r["tire_age_laps"] for r in rows if r.get("tire_age_laps") is not None]

    clean_times = sorted(
        r["lap_time_s"]
        for r in rows
        if r.get("clean_lap") and r.get("lap_time_s") is not None
    )

    exclusion_counts: Counter[str] = Counter()
    for r in rows:
        for reason in r.get("exclusion_reasons") or []:
            exclusion_counts[reason] += 1

    median_s = round(median(clean_times), 6) if clean_times else None
    iqr_s = None
    if len(clean_times) >= 2:
        q1 = percentile_linear(clean_times, 0.25)
        q3 = percentile_linear(clean_times, 0.75)
        iqr_s = round(q3 - q1, 6)
    elif len(clean_times) == 1:
        iqr_s = 0.0

    first = rows[0]
    return {
        "session_id": session_id,
        "entrant_id": entrant_id,
        "driver_number": first.get("driver_number"),
        "team_id": first.get("team_id"),
        "stint": first.get("stint"),
        "compound": Counter(compounds).most_common(1)[0][0] if compounds else None,
        "start_lap": min(lap_numbers) if lap_numbers else None,
        "end_lap": max(lap_numbers) if lap_numbers else None,
        "laps_completed": len(rows),
        "eligible_lap_count": len(clean_times),
        "median_lap_time_s": median_s,
        "iqr_lap_time_s": iqr_s,
        "starting_tire_age_laps": min(tire_ages) if tire_ages else None,
        "max_tire_age_laps": max(tire_ages) if tire_ages else None,
        "exclusion_counts": dict(sorted(exclusion_counts.items())),
    }


def main() -> None:
    current_key: tuple[str, str, str] | None = None
    buffer: list[dict] = []

    for raw_line in sys.stdin:
        line = raw_line.rstrip("\n")
        if not line:
            continue

        parts = line.split("\t", 3)
        if len(parts) != 4:
            continue

        session_id, entrant_id, stint_key, payload_raw = parts
        key = (session_id, entrant_id, stint_key)
        payload = json.loads(payload_raw)

        if current_key is not None and key != current_key:
            summary = finalize_stint(current_key[0], current_key[1], buffer)
            print(json.dumps(summary, separators=(",", ":")))
            buffer = []

        current_key = key
        buffer.append(payload)

    if current_key is not None and buffer:
        summary = finalize_stint(current_key[0], current_key[1], buffer)
        print(json.dumps(summary, separators=(",", ":")))


if __name__ == "__main__":
    main()
