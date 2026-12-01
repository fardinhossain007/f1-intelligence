# Apache Pig ETL

Cleans and joins `laps`, `entrants`, `sessions`, and `pit_visits` using Pig Latin.

## Run in local mode (Ubuntu VM)

```sh
python3 pig/prepare_tsv.py
rm -rf pig/out/enriched_laps pig/out/team_pit_summary
pig -x local pig/enrich_laps.pig
```

Outputs:
- `pig/out/enriched_laps/part-*`
- `pig/out/team_pit_summary/part-*`
