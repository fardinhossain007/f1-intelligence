# F1 Intelligence

A Big Data Analytics coursework project for Formula 1 competitor analysis and pre-race strategy. The dashboard design supports selecting a circuit and race edition, comparing teams and drivers, and exploring pace, stints, and pit history.

## Start here

- [Dashboard preview](dashboard/preview.html) · Open locally to explore the bundled race pilot, Weekend Briefing sessions, and the Red Bull Austin 2026 forecast. See the [dashboard guide](dashboard/README.md) to build the full race archive and telemetry views.
- [Dashboard and data design](dashboard/README.md) · Screen plan, metrics, and data contracts.
- [Strategy Replay](spark/README.md) · Pre-race evidence cutoff, model assumptions, and run instructions.
- [Two-race data pilot](data/README.md) · Offline FastF1 export for Bahrain and Melbourne 2024, with 2,127 normalized lap records and supporting tables.

## Hadoop handoff

Clone this repository on Ubuntu. The first Hadoop Streaming job should read the two JSON Lines files in [`data/pilot/laps`](data/pilot/laps), group records by session, entrant, and stint, and calculate clean-lap summary statistics. Use the counts and reference results in the [pilot manifest](data/pilot/manifest.json) to verify the output. The companion tables provide race details, entrants, pit visits, and conditions.

The full FastF1 cache belongs in the local `f1_cache/` directory. The .gitignore excludes it, and the checked-in pilot provides the data needed for the first Hadoop run.
