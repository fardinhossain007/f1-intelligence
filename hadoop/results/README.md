# Submitted Hadoop MapReduce outputs

These files contain the complete reducer output from the Ubuntu VM. Each gzip holds the merged Hadoop `part-*` files as JSON Lines, with one JSON record per line.

| Dataset | Records | Hadoop output directory |
|---|---:|---|
| [Stint summary](stints.jsonl.gz) | 7,479 | `/f1/out/archive-strategy-20261207/stint_summary/` |
| [Pace analysis](pace.jsonl.gz) | 240,218 | `/f1/out/archive-strategy-20261207/pace_analysis/` |
| [Weekend Briefing](weekend_briefing.jsonl.gz) | 98 | `/f1/out/weekend-briefing-tyre-ages-20261207/` |

Stint summary and pace analysis cover 131 races through Singapore 2026. Weekend Briefing covers 98 observed sessions and includes later practice sessions published separately from the forecast inputs. The output files contain timing summaries, while raw telemetry and the FastF1 cache are generated or stored locally.

Extract the files from the repository root:

```sh
mkdir -p hadoop/out/submitted
for file in hadoop/results/*.jsonl.gz; do
  gzip -dc "$file" > "hadoop/out/submitted/$(basename "$file" .gz)"
done
wc -l hadoop/out/submitted/*.jsonl
```

See the [MapReduce guide](../README.md) for the job commands and the [strategy guide](../../spark/README.md) for using pace and stint outputs in the forecast.
