# Two-race data pilot

The [pilot package](pilot) contains normalized FastF1 records for Bahrain and Melbourne 2024. The data was loaded from a working copy of the local cache with FastF1 offline mode enabled and direct socket connections blocked.

| File | Contents |
|---|---|
| `laps/*.jsonl` | Hadoop input. Each file is one race, with one line per driver and lap number. Includes sectors, tire age and compound, timing and track flags, clean-lap eligibility, and exclusion reasons. |
| `sessions.jsonl` | Race edition, circuit, round, timestamps, and race distance. |
| `entrants.jsonl` | Teams and drivers in each race. Join on `entrant_id` or scope team choices by `session_id`. |
| `pit_visits.jsonl` | Pit entry and plausible paired exit, with lap track status and an explicit unpaired state. |
| `conditions.jsonl` | Weather observations and track-status changes, identified by `kind`. |
| `manifest.json` | Record counts, checksums, clean-lap coverage by team, and reference stint and pit calculations. |

The pilot uses JSON Lines so Hadoop Streaming can read one lap per line. Upload the two files in `pilot/laps` to the job input directory. Keep the lookup tables and manifest beside the input directory for downstream joins and checks. Group laps by `session_id`, `entrant_id`, and `stint` to build the stint table. Use `clean_lap` to test pace eligibility and retain the excluded rows when measuring coverage. FastF1's normalized lap rows may differ from the cached feed's raw fields because FastF1 reconciles session information while loading.

- All fields ending in `_s` are in seconds. Session-relative timestamps use `session_clock_origin_utc` from the session record. Fields ending in `_utc` are ISO 8601 timestamps with a UTC offset.
- Pit-lane elapsed time is exit minus entry. For strategy, estimate the time lost relative to staying on track separately.
- The exporter reads telemetry to recover the FastF1 clock origin. The package carries lap and timing records only.

## Reproduce on the Mac

Use Python 3.12 and FastF1 3.7.0, the tested combination for these cached sessions. From the project directory:

```sh
pilot_tmp=$(mktemp -d)
python3.12 -m venv "$pilot_tmp/venv"
"$pilot_tmp/venv/bin/pip" install fastf1==3.7.0 pandas==2.3.3
mkdir -p "$pilot_tmp/cache/2024"
cp -c f1_cache/fastf1_http_cache.sqlite "$pilot_tmp/cache/"
cp -R f1_cache/2024/2024-03-02_Bahrain_Grand_Prix f1_cache/2024/2024-03-24_Australian_Grand_Prix "$pilot_tmp/cache/2024/"
"$pilot_tmp/venv/bin/python" data/export_pilot.py --cache "$pilot_tmp/cache"
```
