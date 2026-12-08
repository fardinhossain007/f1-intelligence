#!/usr/bin/env python3
"""Cache OpenF1 feeds for eligible gaps in the pre-Austin archive."""

import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
import json
from pathlib import Path
import shutil
from threading import Lock, local
from time import sleep, time
from urllib.parse import quote, urlencode

import requests

from prepare_hadoop import AUSTIN_WEEKEND, eligible_race, publish_json


CORE = ("laps", "drivers", "stints", "pit", "weather", "race_control", "session_result", "starting_grid")
TELEMETRY = ("car_data", "location")
REPAIR = {"weather": "weather", "track_status": "race_control",
          "race_control": "race_control", "car": "car_data", "position": "location"}
INTERVAL = 2.3  # At most 27 request starts per rolling minute.


class OpenF1:
    def __init__(self, directory):
        self.directory = directory
        self.state_path = directory / "rate.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.rate_lock = Lock()
        self.connections = local()

    def wait_for_slot(self):
        while True:
            with self.rate_lock:
                now = time()
                next_slot = max(self.state.get("last", 0) + INTERVAL, self.state.get("resume_after", 0))
                if now >= next_slot:
                    self.state["last"] = now
                    publish_json(self.state_path, self.state)
                    return
            sleep(next_slot - now)

    def get(self, endpoint, query, target, date_bound=None, sample_window=None):
        if target.is_file():
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://api.openf1.org/v1/{endpoint}?{urlencode(query, doseq=True)}"
        if date_bound:
            url += f"&date_start%3C{date_bound}"
        if sample_window:
            start, end = [quote(value.isoformat(), safe="") for value in sample_window]
            url += f"&date%3E={start}&date%3C{end}"
        if not hasattr(self.connections, "session"):
            self.connections.session = requests.Session()
        for attempt in range(3):
            self.wait_for_slot()
            staged = target.with_suffix(".tmp")
            try:
                with self.connections.session.get(url, timeout=(15, 180), stream=True) as response:
                    if response.status_code == 429:
                        retry = response.headers.get("Retry-After", "60")
                        try:
                            delay = int(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp() - time()
                        except (ValueError, TypeError):
                            delay = 60
                        with self.rate_lock:
                            self.state["resume_after"] = max(self.state.get("resume_after", 0),
                                                             time() + max(60, delay))
                            publish_json(self.state_path, self.state)
                        continue
                    if response.status_code == 404:
                        if endpoint == "sessions":
                            response.raise_for_status()
                        empty = "" if target.suffix == ".csv" else "[]"
                        staged.write_text(empty, encoding="utf-8")
                    else:
                        response.raise_for_status()
                        with staged.open("wb") as output:
                            for block in response.iter_content(1024 * 1024):
                                output.write(block)
                        if target.suffix == ".json":
                            if not isinstance(json.loads(staged.read_text()), list):
                                raise ValueError(f"Expected a list from {endpoint}")
                staged.replace(target)
                return
            except (requests.RequestException, ValueError) as exc:
                client_error = isinstance(exc, requests.HTTPError) and 400 <= exc.response.status_code < 500
                if attempt == 2 or client_error:
                    raise
                sleep(3 * (attempt + 1))
            finally:
                staged.unlink(missing_ok=True)
        raise RuntimeError(f"OpenF1 rate limit persisted for {endpoint}; rerun to resume.")


def match_session(candidates, planned):
    starts = datetime.fromisoformat(planned["scheduled_start_utc"])
    year = int(planned["id"][:4])
    matches = []
    for session in candidates:
        if session.get("is_cancelled") or session.get("session_name") != "Race":
            continue
        when = datetime.fromisoformat(session["date_start"])
        if (when.date() == starts.date() and
                eligible_race(year, planned["event"], session.get("location") or "", when.date())):
            matches.append(session)
    if len(matches) != 1:
        raise ValueError(f"{planned['id']}: expected one OpenF1 race on {starts.date()}, found {len(matches)}")
    return matches[0]


def endpoint_path(folder, endpoint):
    return folder / (f"{endpoint}.csv" if endpoint in TELEMETRY else f"{endpoint}.json")


def telemetry_batches(api, endpoint, folder, session, drivers, window):
    target = endpoint_path(folder, endpoint)
    if target.is_file():
        return

    def fetch(numbers):
        name = "-".join(map(str, numbers))
        part = folder / "telemetry-parts" / f"{endpoint}-{name}.csv"
        try:
            api.get(endpoint, {"session_key": session["session_key"], "csv": "true", "driver_number": numbers},
                    part, sample_window=window)
            yield part
        except requests.HTTPError as exc:
            if exc.response.status_code not in (413, 422) or len(numbers) == 1:
                raise
            middle = len(numbers) // 2
            yield from fetch(numbers[:middle])
            yield from fetch(numbers[middle:])

    parts = [part for i in range(0, len(drivers), 8) for part in fetch(drivers[i:i + 8])]
    staged = target.with_suffix(".tmp")
    header = None
    with staged.open("wb") as output:
        for part in parts:
            with part.open("rb") as source:
                first = source.readline()
                if not first:
                    continue
                if header is None:
                    header = first
                    output.write(first)
                elif header != first:
                    raise ValueError(f"Incompatible OpenF1 CSV headers for {endpoint}")
                shutil.copyfileobj(source, output)
    staged.replace(target)


def telemetry_scope(archive, sid, provider):
    race_dir = archive / ".races" / sid
    with (race_dir / "entrants.jsonl").open() as stream:
        drivers = sorted({int(row["driver_number"]) for row in map(json.loads, stream)})
    with (race_dir / "laps.jsonl").open() as stream:
        finishes = [
            datetime.fromisoformat(row["lap_start_utc"]) + timedelta(seconds=row["lap_time_s"])
            for row in map(json.loads, stream) if row["lap_start_utc"] and row["lap_time_s"]
        ]
    scheduled = datetime.fromisoformat(provider["date_start"])
    end = max(finishes) if finishes else datetime.fromisoformat(provider["date_end"])
    return drivers, (scheduled - timedelta(minutes=15), end + timedelta(minutes=5))


def download(archive, phase):
    report = json.loads((archive / "coverage.json").read_text())
    root = archive / ".openf1"
    root.mkdir(exist_ok=True)
    incomplete = {row["session_id"]: row["missing_feeds"] for row in report["sessions"]}
    planned = [row for row in report["calendar"] if int(row["id"][:4]) >= 2023
               and row["status"] in ("missing", "partial", "failed")]
    planned.sort(key=lambda row: (-int(row["id"][:4]), row["id"]))
    errors = []
    with (root / "download.lock").open("a") as lock, ThreadPoolExecutor(max_workers=2) as workers:
        fcntl.flock(lock, fcntl.LOCK_EX)
        api = OpenF1(root)
        for row in planned:
            sid = row["id"]
            year = int(sid[:4])
            folder = root / sid
            catalog = root / f"sessions-{year}.json"
            try:
                api.get("sessions", {"year": year, "session_name": "Race"}, catalog,
                        date_bound=str(AUSTIN_WEEKEND) if year == 2026 else None)
                session = match_session(json.loads(catalog.read_text()), row)
                folder.mkdir(exist_ok=True)
                publish_json(folder / "session.json", {"race": row, "provider": session})
                endpoints = set(CORE + TELEMETRY)
                if row["status"] == "partial":
                    endpoints = {REPAIR[key] for key in incomplete.get(sid, [])}
                endpoints &= set(CORE if phase == "core" else TELEMETRY)
                if phase == "telemetry" and endpoints:
                    drivers, window = telemetry_scope(archive, sid, session)
                    downloads = [workers.submit(telemetry_batches, api, endpoint, folder, session, drivers, window)
                                 for endpoint in sorted(endpoints)]
                    wait(downloads)
                    for future in downloads:
                        future.result()
                else:
                    for endpoint in sorted(endpoints):
                        api.get(endpoint, {"session_key": session["session_key"]}, endpoint_path(folder, endpoint))
                print(f"{phase}: {sid} {row['event']} ({len(endpoints)} feeds cached)", flush=True)
            except (ValueError, RuntimeError, requests.RequestException) as exc:
                errors.append(str(exc))
                print(f"{sid}: {exc}", flush=True)
        publish_json(root / f"{phase}-status.json",
                     {"errors": errors, "checked_at": datetime.now(timezone.utc).isoformat()})
    return bool(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/hadoop_ready"))
    parser.add_argument("--phase", choices=("core", "telemetry"), required=True)
    args = parser.parse_args()
    raise SystemExit(download(args.archive, args.phase))
