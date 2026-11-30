# Apache Hive Warehouse

Defines external Hive tables over the Pig-curated outputs and runs analytical HiveQL queries for team pace, sector splits, tire-age degradation, and pit-lane times.

## Run in local mode (Ubuntu VM)

```sh
hive -f hive/schema.hql
hive -f hive/analytics.hql
```
