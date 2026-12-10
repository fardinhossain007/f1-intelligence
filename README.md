# F1 Intelligence

A Big Data Analytics coursework project for Formula 1 competitor analysis and pre-race strategy. The dashboard design supports selecting a circuit and race edition, comparing teams and drivers, and exploring pace, stints, and pit history.

## Open the dashboard

Download the repository using **Code → Download ZIP**, extract it, and open `dashboard/preview.html` in Chrome. The repository includes the full published dashboard data. Hadoop, Python, and an internet connection are unnecessary for viewing it after download.

The dashboard includes **131 historical races**, **98 Weekend Briefing sessions**, telemetry and the Red Bull forecast at **Strategy → Austin → 2026 forecast**. The [published manifest](dashboard/data/published/manifest.json) lists the HDFS sources and file checksums. All three [Hadoop reducer outputs](hadoop/results/README.md) are included as compressed JSON Lines.

## Rebuild the full project

- [Data preparation](data/README.md) · Build the race archive and backfill missing data with OpenF1.
- [Hadoop](hadoop/README.md) · Run the race and weekend jobs locally or on the VM.
- [Strategy modeling](spark/README.md) · Train, backtest, and build the next-race forecast.
- [Dashboard](dashboard/README.md) · Refresh the full race archive and generate telemetry overlays.

The raw provider cache and normalized input archive are used for rebuilding. Viewing the dashboard uses the bundled Hadoop release.
