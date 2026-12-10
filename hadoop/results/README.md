# Hadoop MapReduce outputs

These files contain the complete reducer output from the Ubuntu VM. Each gzip holds the merged Hadoop `part-*` files as JSON Lines, with one JSON record per line.

| Dataset | Records | Hadoop output directory |
|---|---:|---|
| [Stint summary](stints.jsonl.gz) | 7,479 | `/f1/out/planner-sector-20261209-races/stint_summary/` |
| [Pace analysis](pace.jsonl.gz) | 339,346 | `/f1/out/planner-sector-20261209-races/pace_analysis/` |
| [Weekend Briefing](weekend_briefing.jsonl.gz) | 98 | `/f1/out/weekend-practice-wear-filtered-20261209/weekend_briefing/` |

Stint summary and pace analysis cover 131 races through Singapore 2026. Weekend Briefing covers 98 observed sessions, including practice after the Austin forecast cutoff. The strategy job applies its cutoffs before fitting. Open the dashboard with its [bundled HDFS release](../../dashboard/data/published/manifest.json). The browser already has the converted telemetry files.

Extract the files from the repository root:

```sh
mkdir -p hadoop/out/submitted
for file in hadoop/results/*.jsonl.gz; do
  gzip -dc "$file" > "hadoop/out/submitted/$(basename "$file" .gz)"
done
wc -l hadoop/out/submitted/*.jsonl
```

See the [MapReduce guide](../README.md) for the job commands and the [strategy guide](../../spark/README.md) for using pace and stint outputs in the forecast.
