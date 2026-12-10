# Race data preparation

The normalized archive combines cached FastF1 records with OpenF1 coverage. The submitted Hadoop outputs cover 131 races from 2021 through Singapore 2026.

| File | Contents |
|---|---|
| `laps/*.jsonl` | Hadoop input. Each file is one race, with one line per driver and lap number. Includes sectors, tire age and compound, timing and track flags, clean-lap eligibility, and exclusion reasons. |
| `sessions.jsonl` | Race edition, circuit, round, timestamps, and race distance. |
| `entrants.jsonl` | Teams and drivers in each race. Join on `entrant_id` or scope team choices by `session_id`. |
| `pit_visits.jsonl` | Pit entry and plausible paired exit, with lap track status and an explicit unpaired state. |
| `conditions.jsonl` | Weather observations and track-status changes, identified by `kind`. |
| `coverage.json` | Race calendar, normalized record counts, feed coverage and request status. |

Hadoop Streaming reads one lap per line. Keep the lookup tables next to the lap directory for downstream joins. Group laps by `session_id`, `entrant_id`, and `stint` for the stint table. Use `clean_lap` for pace eligibility and retain the excluded rows when measuring coverage.

- All fields ending in `_s` are in seconds. Session-relative timestamps use `session_clock_origin_utc` from the session record. Fields ending in `_utc` are ISO 8601 timestamps with a UTC offset.
- Pit-lane elapsed time is exit minus entry. For strategy, estimate the time lost relative to staying on track separately.
## Full Hadoop archive and Austin 2026 cutoff

The exporter supports Formula 1 race sessions from 2018 until the start of the October 23–25, 2026 Austin weekend. The pipeline filters the calendar before opening any race session, explicitly excludes Austin 2026, and ignores all later dates. Historical Austin races are eligible. The Austin 2026 target can be defined separately with published pre-race metadata, such as circuit and scheduled distance.

The output defaults to `data/hadoop_ready/`. Hadoop Streaming reads `laps/*.jsonl`. The side tables contain sessions, driver and team results, pit visits, conditions, and race-control messages. Car and position samples are stored separately in compressed Parquet, partitioned by season and session ID. Sample timestamps are in UTC with microsecond precision, and elapsed-time columns ending in `_us` use microseconds. Use Spark to read the Parquet files. The two race-processing jobs take only the lap directory as input.

`coverage.json` records the race calendar, exported counts, missing feeds, and paused requests. Completed races are checkpointed.

The cached baseline is staged on the Ubuntu VM under `~/f1-hadoop-lab/hadoop_ready/` and in HDFS at `/f1/archive/pre-austin-2026/`. The expanded OpenF1 archive is in HDFS at `/f1/archive/pre-austin-2026-openf1/`. Pass its `laps/` subdirectory to Hadoop Streaming to use the expanded dataset. See the [Hadoop guide](../hadoop/README.md) for the job commands.

### Prepare from the cache

From the project folder:

```sh
python3.12 -m venv .venv/fastf1-online
.venv/fastf1-online/bin/python -m pip install -r data/requirements-hadoop.txt
.venv/fastf1-online/bin/python data/prepare_hadoop.py --years 2021 2022 2023 2024 2025
```

The default mode loads cached data offline. Run with `--plan` to refresh the public calendar inventory without opening race sessions.

### Download missing races

```sh
.venv/fastf1-online/bin/python -m fastf1 auth f1tv --authenticate
.venv/fastf1-online/bin/python data/prepare_hadoop.py --fetch-missing
```

FastF1 requires an active F1TV subscription for its archive. Sign in directly in Terminal. The fetcher starts with the newest eligible season and skips complete exports. It sends requests serially at least 10 seconds apart, spaces Jolpica requests at least 20 seconds apart, and limits a batch to 180 uncached HTTP requests by default. A rate-limit response pauses the run and saves the retry time. Run the same command again after the cooldown or batch limit to resume. Use `--years 2026` to run only the pre-Austin 2026 batch. [FastF1 archive authentication](https://github.com/theOehrly/Fast-F1/blob/v3.9.2/docs/api_reference/accounts_auth.rst) · [2026 F1 calendar](https://www.formula1.com/en/racing/2026)

### Fill available gaps with OpenF1

Use the calendar inventory in `data/hadoop_ready/coverage.json` to find missing or partial races. OpenF1 offers free historical data from 2023. Both download phases use the same lock and cache, space requests by at least 2.3 seconds, and honor `Retry-After`. Run again to resume from the cached responses. [OpenF1 coverage and limits](https://openf1.org/#access)

```sh
.venv/fastf1-online/bin/python data/prepare_hadoop.py --openf1 core
.venv/fastf1-online/bin/python data/prepare_hadoop.py --openf1 telemetry
```

Each stage imports what it downloads. Use `--openf1 import` to re-import without network requests. The core stage writes entrant and lap records used to scope telemetry requests. Telemetry is downloaded in driver batches from 15 minutes before the scheduled start to five minutes after the last recorded lap. OpenF1 race round numbers come from the approved calendar. The 2026 session lookup applies the Austin cutoff at the API and validates the approved race dates.

The importer preserves existing FastF1 laps when supplementing missing feeds. For new OpenF1 laps, eligibility uses positive, consistent sector times, pit-lap matching, and flags reconstructed from race-control messages. OpenF1's approximate lap start timestamps and derived eligibility are labeled. Pit lane duration is separate from stationary stop time. Reported pit lap numbers are retained for review alongside matches inferred from the driver's out-lap and the pit-event timestamp. [OpenF1 API fields](https://openf1.org/docs/)
