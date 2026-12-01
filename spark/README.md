# Apache Spark Strategy Replay

Fits per-compound tire-degradation models (`lap_time_s ~ tire_age`) from clean laps and ranks candidate pit-window strategies with pit-loss sensitivity.

## Run with PySpark (Ubuntu VM)

```sh
spark-submit --master local[*] spark/strategy_replay.py
```

## Run local fallback (without Spark)

```sh
python3 spark/strategy_replay.py --local-fallback
```

Output: `spark/out/strategy_replay.json` (consumed by `hadoop/export_dashboard_data.py` for the **Strategy replay** dashboard tab).
