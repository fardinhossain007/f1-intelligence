#!/usr/bin/env python3
"""Build one compressed, browser-readable telemetry bundle per archived race."""

import argparse
from base64 import b64encode
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
import gzip
from itertools import repeat
import json
from pathlib import Path
import re

import numpy as np
import pyarrow.parquet as pq


CAR = ("Speed", "Throttle", "Brake", "nGear")
POSITION = ("X", "Y")
MAX_GAP_S = 2.5
DISTANCE_STEP_M = 20
RACE_ID = re.compile(r"\d{4}-r\d{2}-race")


def read_drivers(path, channels):
    table = pq.ParquetFile(path).read(columns=["driver_number", "sample_utc", *channels])
    frame = table.to_pandas().dropna(subset=["sample_utc"])
    for driver, samples in frame.groupby("driver_number", sort=False):
        samples = samples.sort_values("sample_utc", kind="stable").drop_duplicates("sample_utc", keep="last")
        times = samples["sample_utc"].astype("int64").to_numpy() / 1_000_000
        values = {channel: samples[channel].to_numpy(dtype=float, na_value=np.nan) for channel in channels}
        yield driver, (times, values)


def linear_channel(times, values, targets):
    if len(times) < 2:
        return np.full(len(targets), np.nan)
    right = np.searchsorted(times, targets).clip(1, len(times) - 1)
    result = np.interp(targets, times, values, left=np.nan, right=np.nan)
    gaps = times[right] - times[right - 1]
    exact = (times[right] == targets) | (times[right - 1] == targets)
    result[(gaps > MAX_GAP_S) & ~exact] = np.nan
    return result


def rounded_values(values, digits=0):
    if digits:
        return [round(float(value), digits) if np.isfinite(value) else None for value in values]
    return [round(float(value)) if np.isfinite(value) else None for value in values]


def export_lap(lap, car, position):
    start_value = lap.get("lap_start_utc")
    duration = lap.get("lap_time_s")
    if not start_value or not duration or duration <= 0:
        return None
    start = datetime.fromisoformat(start_value).timestamp()
    end = start + duration
    times, channels = car
    lo = max(0, np.searchsorted(times, start, side="right") - 1)
    hi = min(len(times), np.searchsorted(times, end, side="left") + 1)
    times = times[lo:hi]
    speed = channels["Speed"][lo:hi]
    if (len(times) < 5 or times[0] > start or times[-1] < end
            or np.diff(times).max() > MAX_GAP_S
            or not np.isfinite(speed).all() or (speed < 0).any()):
        return None

    lap_times = np.r_[start, times[(times > start) & (times < end)], end]
    speeds = np.interp(lap_times, times, speed)
    segments = (speeds[:-1] + speeds[1:]) * np.diff(lap_times) / 7.2
    cumulative = np.r_[0, np.cumsum(segments)]
    if cumulative[-1] < 500:
        return None
    distances = np.r_[np.arange(0, cumulative[-1], DISTANCE_STEP_M), cumulative[-1]]
    # Keep the first timestamp at a distance so a stopped car does not shift lap start.
    increasing = np.r_[True, np.diff(cumulative) > 0]
    targets = np.interp(distances, cumulative[increasing], lap_times[increasing])
    previous = np.searchsorted(times, targets, side="right") - 1

    coords = [None] * len(targets), [None] * len(targets)
    if position:
        position_times, position_values = position
        coords = tuple(rounded_values(linear_channel(position_times, position_values[key], targets)) for key in POSITION)

    return {
        "distance": rounded_values(distances, 1),
        "speed": rounded_values(np.interp(targets, times, speed), 1),
        "throttle": rounded_values(linear_channel(times, channels["Throttle"][lo:hi], targets), 1),
        "brake": rounded_values(channels["Brake"][lo:hi][previous]),
        "gear": rounded_values(channels["nGear"][lo:hi][previous]),
        "x": coords[0], "y": coords[1],
    }


def export_race(lap_path, archive, output):
    sid = lap_path.stem
    if not RACE_ID.fullmatch(sid):
        return None
    partition = Path(f"season={sid[:4]}", f"session_id={sid}", "part-00000.parquet")
    car_path = archive / "telemetry" / "car" / partition
    position_path = archive / "telemetry" / "position" / partition
    if not car_path.is_file():
        return sid, 0
    grouped = {}
    with lap_path.open(encoding="utf-8") as stream:
        for line in stream:
            lap = json.loads(line)
            grouped.setdefault(lap["driver_number"], []).append(lap)
    positions = dict(read_drivers(position_path, POSITION)) if position_path.is_file() else {}
    drivers = {}
    for number, car in read_drivers(car_path, CAR):
        laps = {}
        for lap in grouped.get(number, []):
            if (trace := export_lap(lap, car, positions.get(number))) is not None:
                laps[lap["lap_number"]] = trace
        if laps:
            drivers[number] = laps

    target = output / f"{sid}.js"
    staged = target.with_suffix(".tmp")
    payload = b64encode(gzip.compress(json.dumps(drivers, separators=(",", ":")).encode(), compresslevel=3)).decode()
    staged.write_text(f'window.F1_TELEMETRY_BUNDLES[{json.dumps(sid)}] = "{payload}";\n', encoding="utf-8")
    staged.replace(target)
    return sid, sum(map(len, drivers.values()))


def main():
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=root / "data/hadoop_ready")
    parser.add_argument("--output", type=Path, default=root / "dashboard/data/telemetry")
    parser.add_argument("--race", action="append", help="Export only this race ID. Repeat to select several.")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    laps = sorted(path for path in (args.archive / "laps").glob("*.jsonl")
                  if not args.race or path.stem in args.race)
    if not laps or args.workers < 1:
        parser.error("At least one race and one worker are required")
    args.output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        exported = dict(result for result in pool.map(export_race, laps, repeat(args.archive), repeat(args.output))
                        if result is not None)
    print(f"Exported {sum(exported.values()):,} timed laps across {sum(n > 0 for n in exported.values())} races")


if __name__ == "__main__":
    main()
