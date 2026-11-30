#!/usr/bin/env python3
"""Hadoop Streaming mapper for per-stint clean-lap summary statistics.

Reads normalized lap JSON Lines from stdin and emits:
    <session_id>\t<entrant_id>\t<stint_padded>\t<json_payload>
"""

import json
import sys


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue

        record = json.loads(line)
        session_id = record.get("session_id")
        entrant_id = record.get("entrant_id")
        stint = record.get("stint")

        if session_id is None or entrant_id is None or stint is None:
            continue

        stint_key = f"{int(stint):04d}"
        payload = {
            "driver_number": record.get("driver_number"),
            "team_id": record.get("team_id"),
            "stint": int(stint),
            "lap_number": record.get("lap_number"),
            "lap_time_s": record.get("lap_time_s"),
            "compound": record.get("compound"),
            "tire_age_laps": record.get("tire_age_laps"),
            "clean_lap": bool(record.get("clean_lap", False)),
            "exclusion_reasons": record.get("exclusion_reasons") or [],
        }
        print(f"{session_id}\t{entrant_id}\t{stint_key}\t{json.dumps(payload, separators=(',', ':'))}")


if __name__ == "__main__":
    main()
