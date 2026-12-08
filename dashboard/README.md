# F1 Intelligence dashboard

Open [preview.html](preview.html) in a browser. The archive dashboard opens at the most recent race in its serving bundle. Choose a circuit and race edition to see observed pace, stints, and conditions. Weekend Briefing offers the available practice, qualifying, sprint qualifying, and sprint sessions. Strategy is for Red Bull. Completed editions show observed driver stints and stops. Select **Austin → 2026 forecast** for both drivers’ pre-race plans. The published starting grid decides priority when available. Model and assumptions shows how practice informed each driver’s forecast.

After updating the local Hadoop archive, run `bash scripts/refresh_archive_dashboard.sh` from the project root and refresh the browser. The script runs the MapReduce stages locally and chooses the next target from the project's `data/*_target.json` files. Once the target race appears in the archive, its observed edition takes over. Pass an archive and a target file or directory as positional arguments to override these defaults.

## Telemetry

In **Telemetry**, use the shared circuit, race edition, and team filters, then select a driver and lap for each side. The distance slider moves the cursor on all four charts and the position markers on the circuit trace. A brake value of 1 means the brake was applied.

Build or refresh the telemetry bundles from the local Parquet archive using the same Python environment as the Hadoop export:

```sh
.venv/fastf1-online/bin/python data/export_telemetry.py
```

The page loads one race bundle at a time and works when opened directly on the Mac. The exporter estimates lap distance by integrating recorded speed, then samples every 20 meters. Overlays use the distance shared by both laps. Laps with incomplete speed coverage are skipped. Position gaps are visible on the map.

## Screen plan

| Screen | What the strategist sees | Delivery |
|---|---|---|
| Weekend briefing | Race context, median clean-lap pace for each team, gap, lap coverage, pace by race lap, and a pit-lap and compound timeline. Each team line shows the median of its selected eligible drivers at each lap. | MVP |
| Competitor comparison | Side-by-side pace, consistency, and sector summaries, lap-time distribution, pace by tire age, and a contributing-laps table. | MVP |
| Stints & conditions | Driver stint timeline, pit laps, clean-lap pace by tire age, and a track temperature and flag timeline. | MVP |
| Strategy replay | Historical evidence as of a visible pre-race cutoff, scenario assumptions, ranked candidate plans, pit windows, and sensitivity. Reveal the target race in a separate review section after the recommendation. | First expansion |
| Telemetry | Two selected laps overlaid by estimated lap distance, with speed, throttle, brake application, gear, and a circuit trace. | Available |

## Filters and states

The circuit selector is shared. Observed race views remember their race edition separately from the Strategy Replay target, so opening a replay preserves the historical briefing. When switching circuits, restore the last selection for that circuit and view type. Otherwise preserve the selected observed year if there is an edition in that year. When it does not, select the latest usable edition and show the selected year explicitly. If a venue hosts multiple events in one year, show the Grand Prix name next to the year, as with Austria and Styria at Spielberg in 2021. The catalog should cover every circuit and edition in the chosen seasons and record which feeds are available for each. Compare the calendar with the cache inventory so missing editions and incomplete feeds can be surfaced. Session defaults to Race and becomes selectable as coverage expands. Choose two teams independently, then optionally narrow either team to a driver. Apply compound filters only where tire data matters. Strategy uses a target race and cutoff. Telemetry uses a specific driver and lap on each side. Scope changes should reset incompatible selections, and missing options should show why they are unavailable.

Show distinct states for an empty selection, an unavailable source field, and too few comparable laps. Each pace chart should state eligibility rules and show baseline and rival lap counts. In the MVP, a clean race lap has valid timing, is accurate and has no deletion flag, excludes lap one and pit-in/out laps, and has green track status throughout. Keep the source flags and exclusion reasons so the user can inspect the decision. For tire-age charts, additionally require known compound and tire age. Keep poor or missing coverage visible.

## Data contracts

Use a stable circuit key for the venue and a separate layout key where comparable laps require a layout match. Use unique event and session keys so separate races at the same circuit and season remain distinct. Derive the selector catalog from the coverage manifest, with the circuit label, season, event name, session type, and availability by feed. Store timestamps in UTC, session-relative elapsed times in seconds, and render durations consistently. Session feeds should carry source, coverage, and when they were available for analysis.

| Dataset and grain | Required fields | Used by |
|---|---|---|
| Session, one row per session | Event and circuit/layout keys, season, round, event name, session type, scheduled and actual start when available, race distance in laps, source and coverage | Filters, context, strategy cutoff |
| Entrant, one row per driver per session | Session key, stable driver and team keys, driver number, abbreviation, team display name | Filters, labels, grouping |
| Lap, one row per driver per session and lap number | Session and entrant keys, lap number, start/end time, lap and sector durations, stint index, compound, tire age, fresh-tire flag, accuracy/deletion flags, track status, pit-in/out timestamps, eligibility and exclusion reasons | Pace charts, sectors, lap drill-down, stint aggregation |
| Stint, one row per entrant and stint | Start/end lap, compound, starting tire age, laps completed, eligible lap count, median pace, interquartile range, observed tire-age range, exclusion counts | Stint cards and timeline, strategy evidence |
| Pit event, one row per observed visit | Entrant and session keys, pit-entry lap, entry/exit timestamps if paired, compounds before/after if known, matching confidence | Pit history, strategy evidence |
| Conditions, one row per weather sample or track-status change | Session key, elapsed time, track and air temperature in °C, rainfall flag, track status and change times | Conditions timeline, lap quality |
| Strategy scenario and candidates, one row per scenario and one per candidate | Target, cutoff, source session IDs, pace model or baseline version, race distance, tire inventory, rule version, temperature assumption, pit-loss assumption or range, stint compounds and pit laps, modeled time and sensitivity | Strategy replay |
| Telemetry, one row per sample per selected lap | Session, entrant and lap keys, elapsed time, lap distance in meters, speed in km/h, throttle percentage, brake applied, gear, position coordinates and interpolation/source flags | Lap overlays, circuit trace |

## Metric and presentation decisions

- Calculate pace as median eligible lap duration. Use a shared eligible race-lap range when comparing rivals and show each side’s counts. Give the gap as rival minus baseline in seconds per lap so positive means the rival was slower. When comparing teams, compute each team’s median pace for each shared race lap, then take the median across those laps. Use lap-time interquartile range for consistency and label the statistic.
- Show sector splits from comparable laps, with missing sectors omitted from that sector's denominator. Plot pace by tire age within compound, with sample count and a warning where age coverage is sparse. Treat apparent degradation as a pace pattern that can reflect fuel, traffic, or conditions.
- Show pit entry laps and observed pit-lane elapsed time when entry and exit can be paired. Strategy uses a separate estimated race-time loss from pitting. Keep unknown compounds, visits, and gaps visible.
- Each strategy card should explain its rank, pit window, and the input most likely to change the choice. Only calculate windows inside supported tire-age ranges and show closely ranked options. Compare with actual pit laps and modeled error on the observed plan in the replay review.
- Publish compact lap, stint, stop, and conditions tables first. Export selected-lap telemetry separately and keep its chart and circuit view tied to the identical lap selections.

## Class demo

Start with Bahrain 2024 for the race comparison, then switch to Melbourne to show the same views with a different circuit. For a chronological 2025 demo, start at Melbourne (Round 1), then switch to Bahrain (Round 4). In Strategy replay, the selected edition becomes the pre-race target. Use earlier editions of the same circuit as primary evidence and hold the target race out until the review. [Official 2025 F1 calendar](https://www.formula1.com/en/racing/2025)

## Visual references

The preview uses a navy, red, and yellow palette inspired by Oracle Red Bull Racing. The logos link to their respective organizations. This is an independent coursework project.

[Oracle Red Bull Racing logo](https://www.redbullracing.com/_next/static/media/ORBR_logo_2026.4059dac5.svg) · [Formula 1 logo](https://media.formula1.com/image/upload/v1677237319/etc/designs/fom-website/images/f1_logo.svg) · [FIA logo](https://www.fia.com/sites/all/themes/penceo_theme/images/fia-footer-logo.png)
