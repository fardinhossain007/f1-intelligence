# F1 Intelligence — Codex Project Handover

**Project title:** F1 Intelligence: A Big Data-Driven Pre-Race Strategy and Competitor Analysis Platform  
**Project type:** University Big Data Analytics coursework, developed locally on an Ubuntu VM  
**Status:** Finalized product direction; implementation not yet started  
**Primary user:** Formula 1 team strategist preparing for an upcoming Grand Prix  
**Core stack:** FastF1, Python, Hadoop HDFS, Hadoop MapReduce, Apache Spark/PySpark, Parquet, Plotly Dash; optional XGBoost for the strategy recommendation module

## 0. Project scope

This project builds a **pre-race historical intelligence and competitor-analysis dashboard**, with an **ML-assisted tire and pit-window recommendation** as its flagship feature.

**Core capabilities:** Historical data exploration for available teams and drivers; multi-season comparisons; race pace, tire/stint, pit-stop strategy, telemetry/circuit, and weather analysis; recommendations based on historical evidence.

**Scope:** The coursework product focuses on historical analysis and pre-race planning. Recommendations are estimates under stated assumptions, not guaranteed optimal race outcomes.

**Working principle:** build a solid, tested, reproducible end-to-end analytics system first. Scope the recommendation engine conservatively. We must use Hadoop and MapReduce meaningfully (not simply as file storage) and Spark for joins/feature engineering.

## 1. Problem statement

F1 strategists preparing for a Grand Prix must examine historical race pace, tire usage and degradation, stint lengths, pit-stop timing, driver performance, telemetry, and weather, including performance of competitors. These data reside in many separate sessions and streams, differ in granularity, and are difficult to compare consistently. Without integrated analysis, pre-race comparisons and tire-strategy planning require repetitive manual work and can overlook contextual differences.

**Goal:** create a unified historical F1 intelligence platform that lets a user explore and compare available drivers/teams across seasons and circuits, then generate transparent, data-driven recommendations for a tire sequence and approximate pit-stop window for an upcoming race.

**Example user story:** "I work for Red Bull, and Bahrain GP is coming up. Show Ferrari's prior-year race pace against ours. Compare stints, tires, pit windows, sector pace and braking/throttle/speed traces. Then, given an expected track temperature and my selected driver, recommend a plausible tire strategy and pit window with evidence and caveats."

The dashboard must remain useful even if the ML recommendation model proves inaccurate: descriptive analytics are independently valuable.

## 2. Scope: dashboard modules

### A. Global filters and data availability
- Season(s), event/circuit, session type (race, qualifying, practice as available), team(s), driver(s), and compare mode.
- Circuit and season selectors should only expose valid combinations. Include a coverage/data-quality indicator showing available fields and missing sessions.
- Team names, driver identifiers, car characteristics, and tire classifications can change across years: use canonical IDs and season-specific mapping; do not assume stable teams or drivers.

### B. Race pace / competitor comparison
- Lap time traces and distributions; clean-lap pace by driver/team; sector times; consistency; stint-based pace.
- Compare one user's selected team against another team, for example Red Bull versus Ferrari at Bahrain in 2025 or prior available years.
- Separate qualifying pace from race pace. Annotate or filter pit in/out laps, safety-car/VSC laps, inaccurate laps, and obvious outliers; retain transparent inclusion/exclusion counts.
- Avoid claiming driver/team pace differences are causal evidence of tire or car quality: traffic, fuel, weather, track evolution, and race conditions confound the comparisons.

### C. Tire & stint intelligence
- Stint sequences and lengths; compound frequencies; tire age versus observed lap time; degradation-like curves with caveats; team and driver comparisons.
- Slice by year, event, compound, stint, driver, and relevant weather.
- Tire compound naming/availability and allocation vary by year and event; interpret relative labels carefully.

### D. Pit-stop / historical strategy intelligence
- Pit-in/pit-out laps/times and inferred stops, tire sequence, stint boundaries, approximate pit-related time loss, and position changes when available.
- Compare teams' historical pit windows and observed results. Clearly distinguish descriptive pit-stop analysis from hypothetical future outcomes.

### E. Telemetry & circuit intelligence
- For supported FastF1 sessions/laps: speed, throttle, brake, RPM, gear and DRS traces versus distance; overlays for selected drivers/laps; circuit position/map and sectors where available.
- Align traces by distance and handle unequal sampling lengths. Clearly label lap and session, not just driver.
- Telemetry can be very large, so store partitioned data and load only requested subsets for interactive charts.

### F. Weather / race conditions
- Weather observations and descriptive relationships to pace/tire outcomes; track and air temperature, rainfall, humidity and wind when available.
- Join to lap-level records using appropriate timestamps (as-of joins) and label the approximation.

### G. Pre-race strategy recommender (flagship)
Inputs: race/circuit, selected team and driver, expected conditions (initially track temperature and dry/wet selection if supportable), and optionally assumed pit loss.
Outputs: recommended feasible tire sequence, approximate pit lap/window, ranked alternatives with estimated total race times or differences, and transparent model assumptions/uncertainty.

**Important:** This is decision support under simplified assumptions, not a guarantee of an optimal real-world strategy. A low-confidence or insufficient-data result must be displayed as such, not fabricated.

## 3. Data source: FastF1

Official resources:
- https://docs.fastf1.dev/
- https://docs.fastf1.dev/core.html
- https://github.com/theOehrly/Fast-F1

FastF1 is a Python library for public F1 timing/session data. Aim for historical seasons beginning in 2018, subject to availability and fields; do not assume equal completeness across all seasons.

Target datasets:
- Events / sessions and metadata: schedule, driver/team mapping, results.
- Laps: `Driver`, `Team` (when provided), `LapNumber`, `LapTime`, `Sector1Time`, `Sector2Time`, `Sector3Time`, `Stint`, `Compound`, `TyreLife`, `FreshTyre`, `PitInTime`, `PitOutTime`, `Position`, `TrackStatus`, `IsAccurate`, `LapStartTime` and other available lap fields.
- Weather: `Time`, `TrackTemp`, `AirTemp`, `Humidity`, `Rainfall`, plus optional wind fields.
- Car and position telemetry: sampled timestamps, speed, RPM, gear, throttle, brake, DRS and coordinates where available.
- Race control / status where supported.

Do not assume there is a uniform per-session `car_data` pandas DataFrame; inspect the current documented `session.laps`, `session.weather_data`, `session.results`, lap/driver telemetry access methods, and session attributes at implementation time.

### Minimal real FastF1 pilot example

```python
from pathlib import Path
import fastf1

Path("cache").mkdir(exist_ok=True)
fastf1.Cache.enable_cache("cache")

session = fastf1.get_session(2025, "Bahrain Grand Prix", "R")
session.load(telemetry=True, weather=True, messages=False)

laps = session.laps.copy()
weather = session.weather_data.copy()
results = session.results.copy()

print("Laps", len(laps), "Weather", len(weather), "Drivers", len(results))
print(laps.columns.tolist())

# Telemetry example for a single supported driver's fastest lap
laps_for_driver = laps.pick_drivers("VER")
if not laps_for_driver.empty:
    fastest = laps_for_driver.pick_fastest()
    if fastest is not None:
        telemetry = fastest.get_car_data().add_distance()
        print(telemetry[["Distance", "Speed", "Throttle", "Brake"]].head())
```

*This is an example for the pilot, not tested in this handover. Verify actual API behavior and coverage in the environment before generalizing.*

### Scale and ingestion policy
- Do **not** promise fixed row counts. Measure laps, telemetry, position records, file sizes and collection time during pilot ingestion; publish those metrics.
- Raw lap rows are relatively modest; high-frequency telemetry/position streams can provide millions of observations across many sessions/seasons.
- Start with one Bahrain race + one comparator season, then one complete season, expand if resources allow.
- Cache downloads; support incremental/resumable extraction; log failed/missing sessions and field coverage; preserve raw source records before cleansing.
- Separate ingestion data from analytics and retain source provenance (`year`, `event`, `session_type`, `driver`, `source_timestamp` where appropriate).

## 4. Data engineering architecture

```text
FastF1 (historical sessions)
  -> Python extraction + caching + validation
  -> local raw export / metadata manifests
  -> Hadoop HDFS raw zone (partitioned by year/event/session/data type)
      |-> Hadoop MapReduce jobs -> grouped summary outputs
      |-> PySpark ETL + cleaning + joins -> Parquet silver/gold tables
  -> combined analytics-ready datasets / local query layer
  -> Plotly Dash visualizations and comparisons
  -> optional ML pace model + strategy search -> recommendation tab
```

Hadoop MapReduce and Spark need not be chained serially for every job. Where useful, Spark can load reducer outputs. Otherwise each processes appropriate raw inputs, and a benchmark job uses the same task in both systems.

### HDFS organization (suggested)
```
/f1/raw/year=YYYY/event=.../session=R/{laps,weather,results,car_telemetry,position_telemetry}/
/f1/mapreduce/{lap_aggregates,stint_aggregates,pit_summaries}/
/f1/silver/{laps_enriched,stints,weather_joined,telemetry_aligned}/
/f1/gold/{race_pace,compound_pace,sector_pace,pit_patterns,strategy_features}/
```
Local processed copies or DuckDB may be used as a serving layer if necessary to keep Dash responsive on the VM. Record clear boundaries between HDFS storage, compute, and dashboard serving.

### Hadoop MapReduce jobs (must be implemented)
1. Average valid lap time per `(year, event, session, driver)` with mapper emission `(lap_time_seconds, 1)` and reducer `sum(time)/sum(count)`.
2. Tire/stint grouped aggregate by `(year, event, driver, compound, tire_age_bucket)` with count, total valid lap seconds, min/max if useful.
3. Optional sector or pit pattern summary.

**Sample job:**
```
Input:
2025,Bahrain,VER,MEDIUM,5,95.2
2025,Bahrain,VER,MEDIUM,5,95.6
2025,Bahrain,VER,MEDIUM,10,96.1

Map:
(2025,Bahrain,VER,MEDIUM,5)  -> (95.2,1)
(2025,Bahrain,VER,MEDIUM,5)  -> (95.6,1)
(2025,Bahrain,VER,MEDIUM,10) -> (96.1,1)

Shuffle by key.

Reduce:
(2025,Bahrain,VER,MEDIUM,5)  -> count=2,avg=95.4
(2025,Bahrain,VER,MEDIUM,10) -> count=1,avg=96.1
```
These are synthetic illustrative values. Filter invalid laps before aggregate and document the policy. Grouping on compound + tire age does **not** by itself identify causal degradation.

### Spark jobs
- Normalize schema, parse time and duration types, cast telemetry numerics, deduplicate only with traceable keys.
- Join lap, weather and event metadata. Derive team/driver identities carefully.
- Create stint/tire summary tables, lap pace by clean-lap criteria, sector comparisons, pit-stop features and telemetry sampling summaries.
- Write partitioned Parquet tables; test row counts, primary-key assumptions, null coverage, and summary accuracy.
- Benchmark at least one genuinely identical calculation using pandas, MapReduce and Spark on a consistent dataset/configuration. One VM demonstrates engine characteristics, **not** multi-node scalability.

## 5. Pre-race recommendation engine: reasonable MVP

Do not start by directly predicting pit laps from past observed pit stops; that largely imitates historical choices and can encode race-specific decisions rather than recommend based on pace.

**Approach:**
1. Train a simple baseline lap-time model from clean historical laps, with circuit, car/team/driver or proxy, compound, tire age, race lap, track/weather context (when known) and useful stint features.
2. Compare baseline regression (e.g., regularized regression or grouped pace curves) against optional XGBoost regression; retain the simpler model if it performs similarly.
3. Predict representative future stint lap-time profiles under explicit pre-race assumptions. Avoid using fields unavailable before the target race (including actual race outcome, future laps, realized weather or exact strategy) in the inference features.
4. Enumerate **feasible** strategies (start compound, next compound, pit lap; initially one-stop dry race only). Apply two-different-slick-compounds dry-race rule when relevant, with appropriate caveats for regulations/year; restrict allowable compounds by event allocation if available.
5. Estimate `total_time = sum(predicted_lap_times) + estimated_pit_time_loss`; rank candidates by total modeled time, and derive a window of near-optimal laps (e.g., laps within a configurable delta of best). Display alternatives, input assumptions and model/coverage caveats.
6. When evidence is insufficient, report "insufficient comparable historical data" or a broader uncertainty range rather than pretending precision.

**Crucial caveats:** pit-loss estimates differ by circuit; traffic and safety-car events are not forecast in this MVP. Changes in cars, regulations, tire design, weather and track evolution limit transferability across seasons. Treat this as a simplified pre-race baseline planner, not a race-winning oracle.

### Evaluation
- Use chronological or held-out-race evaluation; reserve 2025 races as holdout if model is trained on 2018–2024 (and do not leak 2025 into global aggregates, encoders, feature selection or hyperparameter tuning).
- Report lap-time MAE / RMSE and performance by circuit, compound, driver/team; compare against non-ML baseline.
- Validate observed pit timing/compound patterns descriptively, but **do not** claim an unchosen strategy's actual finishing time is known.
- Document uncertainty and realistic limitations; score recommendation quality by model-based assumptions, not invented ground truth.

## 6. Dashboard UX requirements

The layout should feel like a serious F1 performance engineering workspace, but remain readable and responsive.

**Global context controls:** chosen circuit, reference season(s), current team, competitor team, driver(s), session, compound and stint filters; ensure no impossible combinations. Chart headings must display the active filters, units, sample sizes and inclusion notes.

**Navigation tabs:**
1. Overview / historical coverage
2. Race pace and sectors
3. Tire degradation and stints
4. Pit-stop strategy history
5. Telemetry/circuit overlays
6. Weather/performance
7. Pre-race strategy recommendation
8. Data engineering / benchmarks (coursework evidence)

**Core workflow demo:** At Bahrain, select historical year 2025, Red Bull vs Ferrari, compare pace and sectors; inspect tire stints and telemetry; choose target team/driver and expected temperature; click *Generate pre-race strategy*; show recommended compound sequence, approximate pit window, alternatives and evidence/limitations. For a held-out 2025 pre-race evaluation, recommendation training must use pre-2025 data even though the historical analytics tab may visualize 2025 after the fact.

**Dashboard design:** filter-driven Plotly graphs, performant caching, pagination/sampling for telemetry, loading/error/empty states, consistent timing units. No hardcoded race outcomes or fake analytics masquerading as real outputs.

## 7. Data model: suggested normalized tables

- `events(year, round, event_name, event_date, circuit, ...)`
- `sessions(session_id, event_id, session_type, status, ...)`
- `drivers(driver_id, code, full_name, ...)`
- `entries(session_id, driver_id, team_id, car_number, ...)`
- `laps(session_id, driver_id, lap_no, lap_time_s, sector1_s, sector2_s, sector3_s, compound, tyre_life, stint, position, lap_start_time, pit_in_time, pit_out_time, track_status, is_accurate, ...)`
- `weather(session_id, timestamp, track_temp, air_temp, rainfall, humidity, ...)`
- `telemetry(session_id, driver_id, sample_timestamp, speed, rpm, throttle, brake, gear, drs, ..., source_lap_key)`
- `positions(session_id, driver_id, sample_timestamp, x, y, z, ...)`
- `stints`, `pit_events`, `lap_features`, `strategy_candidates`, `model_predictions` as derived tables.

Actual schemas should follow the pilot and source availability. Preserve timezone/time-offset semantics and avoid erroneous timestamp joins or merge duplication. For most comparisons use `session_id + driver_id + lap_no` as a candidate lap key, but validate duplicates and pit-related anomalies.

## 8. Nonfunctional requirements

- **Local only:** run on one Ubuntu VM on Apple Silicon if supported, Hadoop pseudo-distributed, Spark local mode. No mandatory cloud services or paid APIs.
- **Reproducibility:** pinned dependency versions after testing; one-command project setup where realistic; sample dataset for tests; configuration files for paths/cores/memory; README instructions.
- **Reliability:** idempotent ingestion, checkpoint/restart, offline working with cached sessions, logging and metrics.
- **Testability:** unit tests for transforms, filtering, aggregation, key joins, recommendation constraints; integration tests on a small race sample.
- **Performance:** do not load all telemetry into Dash or pandas. Favor partition pruning, precomputed gold tables and downsampling.
- **Integrity:** clearly label hypothetical outputs and estimates versus observations. Avoid inventing historical coverage or ML accuracy.

## 9. Build order — steps, not a calendar

**Step 1 — Create repository and baseline tooling.** Set up folder structure, Python environment, formatting, tests, configuration, gitignore, basic README. Document VM prerequisites. Do not assume Hadoop/Spark are installed until checked.

**Step 2 — FastF1 proof of feasibility.** Download one Bahrain race (e.g., 2025 for dashboard exploration), inspect all supported fields, manually overlay two drivers' telemetry, create dataset inventory and missingness/size report. Verify whether historic comparison filters are well supported.

**Step 3 — Define data contracts and raw ingestion.** Implement session enumerator, cached/resumable collector, file manifests, raw exports, failure handling, and coverage report. Keep training and holdout splits tagged.

**Step 4 — HDFS setup and upload.** Configure local pseudo-distributed HDFS, create partition layout, upload pilot data, verify readback and sizes.

**Step 5 — Hadoop MapReduce jobs.** Build at least two useful aggregate jobs and test them against a trusted local implementation.

**Step 6 — Spark silver/gold processing.** Normalize tables, join weather/events, compute pace/tire/pit/sector features, generate partitioned Parquet. Add data-quality tests.

**Step 7 — Dashboard MVP.** Build filters + race pace/sector comparison + tire/stint charts. Show real data and no ML yet.

**Step 8 — Expand exploratory modules.** Historical pit strategy, telemetry/circuit overlay, weather and an engineering metrics tab. Cache results to maintain responsiveness.

**Step 9 — ML baseline.** Prepare train/test split and feature sets; benchmark baseline regression against optional XGBoost; report holdout performance and unsupported conditions.

**Step 10 — Strategy search.** Enumerate valid tire sequences and stopping laps; estimate race time under explicit assumptions; rank candidates and generate a practical pit window and alternatives.

**Step 11 — Integrate recommendations.** Build user inputs, comparison charts, explanations, confidence/coverage indicators, invalid-state handling.

**Step 12 — Benchmark and finalize.** pandas vs MapReduce vs Spark, correctness/performance report, screenshots, complete demo script, reproducibility documentation and tests.

**Milestone gates:** Do not proceed to bulk ingestion before proving the pilot; do not start ML until cleaned data and sensible baselines exist; do not claim optimization accuracy without a legitimate evaluation.

## 10. Suggested repository structure

```
f1-intelligence/
  AGENTS.md
  README.md
  pyproject.toml
  config/
  docs/
    data_dictionary.md
    architecture.md
    methodology.md
  src/f1_intelligence/
    ingestion/
    validation/
    hdfs/
    mapreduce/
    spark_etl/
    analytics/
    strategy/
    dashboard/
  scripts/
  tests/
  notebooks/
  data/sample/       # small committed/redistributable samples only if permitted
  outputs/           # generated outputs ignored by git
```

Codex should adjust this to avoid unnecessary abstraction and document its decisions.

## 11. Definition of done

The completed coursework demonstrates a repeatable FastF1 → Python → HDFS → MapReduce / Spark → Parquet → Plotly Dash workflow using real data. A user can compare selected teams/drivers and sessions at the same circuit, investigate race pace/tire/pit/telemetry performance, and request an explainable pre-race tire-sequence and pit-window recommendation from a tested baseline model. The GitHub project documents its limitations, measured data scale, data-quality checks and benchmark results.

## 12. First prompt to paste into Codex

> You are implementing **F1 Intelligence**, a pre-race strategy and competitor-analysis platform for Big Data Analytics coursework. Read this entire handover carefully. Start with **Step 1 and Step 2 only**: inspect the repository and machine, propose the minimal project structure, verify current FastF1 APIs, implement a small Bahrain GP ingestion/coverage pilot with tests, and report the actual available fields, row counts, storage sizes, and gaps. Do not start bulk historical ingestion, Hadoop configuration, model training, or the dashboard yet. Explain any assumptions or blockers, and request approval before proceeding to Step 3. Keep development local, reproducible, and evidence-based. Do not invent data or metrics.

---

**Handover notes:** This is a specification, not implemented or validated code. This document alone is sufficient for Codex to understand the current goal without prior conversation context. Follow the relevant FastF1 documentation and verify all library behaviors in the actual environment.
