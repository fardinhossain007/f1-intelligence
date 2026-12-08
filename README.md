# F1 Intelligence

A Big Data Analytics coursework project for Formula 1 competitor analysis and pre-race strategy. The dashboard design supports selecting a circuit and race edition, comparing teams and drivers, and exploring pace, stints, and pit history.

## Run the submission demo

Open [dashboard/preview.html](dashboard/preview.html) locally. The repository ships the race pilot, Weekend Briefing data, and the Red Bull Austin 2026 pre-race forecast. For that forecast, open **Strategy → Austin → 2026 forecast**.

From the repository root, run the two MapReduce jobs on the included Bahrain and Melbourne 2024 lap records with Python 3:

```sh
bash hadoop/run_mapreduce.sh local pilot data/pilot/laps hadoop/out/pilot
```

The runner verifies stint and pace output against [the pilot manifest](data/pilot/manifest.json).

The complete [Hadoop reducer outputs](hadoop/results/README.md) are bundled as compressed JSONL for grading and reuse.

## Rebuild the full project

- [Data preparation](data/README.md) · Build the race archive, reproduce the pilot, or backfill OpenF1 from one race-data command.
- [Hadoop](hadoop/README.md) · Run the race and weekend jobs locally or on the VM.
- [Strategy modeling](spark/README.md) · Train, backtest, and build the next-race forecast.
- [Dashboard](dashboard/README.md) · Refresh the full race archive and generate telemetry overlays.
- [Pig](pig/README.md) and [Hive](hive/README.md) · Coursework ETL and query examples.

The full FastF1 cache, normalized archive, and telemetry bundles are generated locally. The bundled demo works without them.
