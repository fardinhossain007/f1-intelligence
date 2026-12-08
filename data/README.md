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
- The exporter reads telemetry to recover the FastF1 clock origin. The pilot package contains lap and timing records. Use the archive mode to export telemetry.

## Reproduce on the Mac

Use Python 3.12 and the pinned dependencies. From the project directory:

```sh
pilot_tmp=$(mktemp -d)
python3.12 -m venv "$pilot_tmp/venv"
"$pilot_tmp/venv/bin/pip" install -r data/requirements-hadoop.txt
mkdir -p "$pilot_tmp/cache/2024"
cp -c f1_cache/fastf1_http_cache.sqlite "$pilot_tmp/cache/"
cp -R f1_cache/2024/2024-03-02_Bahrain_Grand_Prix f1_cache/2024/2024-03-24_Australian_Grand_Prix "$pilot_tmp/cache/2024/"
"$pilot_tmp/venv/bin/python" data/prepare_hadoop.py --pilot --cache "$pilot_tmp/cache" --output "$pilot_tmp/pilot"
```

## Export race history for Strategy Replay

With FastF1 and pandas installed as above, run from the project directory:

```sh
python data/prepare_hadoop.py --cache f1_cache --years 2022 2023 2024 2025 \
  --events "Bahrain Grand Prix" "Australian Grand Prix" \
  --output data/strategy_replay
```

The exporter reads from the cache by default. Check `data/strategy_replay/coverage.json` for eight sessions. Use 2022–2024 as historical evidence and reserve each 2025 edition for evaluation. The same tables carry both sets of records, and the strategy code needs to enforce the cutoff when selecting model inputs.

## Full Hadoop archive and Austin 2026 cutoff

The archive covers Formula 1 race sessions from 2018 until the start of the October 23–25, 2026 Austin weekend. The pipeline filters the calendar before opening any race session, explicitly excludes Austin 2026, and ignores all later dates. Historical Austin races are eligible. The Austin 2026 target can be defined separately with published pre-race metadata, such as circuit and scheduled distance.

The output defaults to `data/hadoop_ready/`. Hadoop Streaming reads `laps/*.jsonl`. The side tables contain sessions, driver and team results, pit visits, conditions, and race-control messages. Car and position samples are stored separately in compressed Parquet, partitioned by season and session ID. Sample timestamps are in UTC with microsecond precision, and elapsed-time columns ending in `_us` use microseconds. Use Spark to read the Parquet files. The two race-processing jobs take only the lap directory as input.

`coverage.json` records the race calendar, exported counts, missing feeds, and paused requests. Completed races are checkpointed. The original two-race pilot and new archive have separate output directories.

The cached baseline is staged on the Ubuntu VM under `~/f1-hadoop-lab/hadoop_ready/` and in HDFS at `/f1/archive/pre-austin-2026/`. The expanded OpenF1 archive is in HDFS at `/f1/archive/pre-austin-2026-openf1/`. Pass its `laps/` subdirectory to Hadoop Streaming to use the expanded dataset. The chapter on Hadoop shows the separate pilot and full archive commands.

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
