"""Fill sprint race feeds for the weekends in an existing OpenF1 download."""

import argparse
from datetime import datetime
import json
from pathlib import Path

from openf1_download import OpenF1
from prepare_hadoop import AUSTIN_WEEKEND, write_jsonl


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def fetch(api, cache, endpoint, keys):
    path = cache / endpoint / ("-".join(map(str, keys)) + ".json")
    api.get(endpoint, {"session_key": keys}, path)
    rows = json.loads(path.read_text())
    found = {row["session_key"] for row in rows}
    if not found.issubset(keys):
        raise ValueError(f"Unexpected session in {endpoint}")
    if len(keys) > 1:
        for key in set(keys) - found:
            rows.extend(fetch(api, cache, endpoint, [key]))
    return rows


def run(source, output):
    weekends = {row["meeting_key"]: row for row in read_rows(source / "sessions.jsonl")}
    selected = {}
    for path in sorted((source / ".openf1").glob("catalog-*.json")):
        catalog = json.loads(path.read_text())
        for row in catalog:
            if row["session_name"] != "Sprint" or row.get("is_cancelled") or row["meeting_key"] not in weekends:
                continue
            weekend = weekends[row["meeting_key"]]
            if datetime.fromisoformat(row["date_end"]).date() >= AUSTIN_WEEKEND:
                raise ValueError("Sprint crosses the Austin 2026 cutoff")
            selected[row["session_key"]] = {
                **row, "archive_race_id": weekend["archive_race_id"], "event_name": weekend["event_name"],
                "source": "OpenF1",
            }
    cache = output / ".openf1"
    cache.mkdir(parents=True, exist_ok=True)
    api = OpenF1(cache)
    for endpoint in ("laps", "drivers", "session_result", "stints", "race_control"):
        keys = sorted(selected)
        rows = []
        for offset in range(0, len(keys), 3):
            rows.extend(fetch(api, cache, endpoint, keys[offset:offset + 3]))
        write_jsonl(output / f"{endpoint}.jsonl", rows)
        print(f"{endpoint}: {len(rows)} rows for sprint races", flush=True)
    write_jsonl(output / "sessions.jsonl", list(selected.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.source, args.output)
