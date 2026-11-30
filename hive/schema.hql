-- Apache Hive warehouse schema for F1 Intelligence
-- Run after Pig ETL (pig/prepare_tsv.py + pig/enrich_laps.pig):
--   hive -f hive/schema.hql

CREATE DATABASE IF NOT EXISTS f1_intelligence;
USE f1_intelligence;

DROP TABLE IF EXISTS sessions;
CREATE EXTERNAL TABLE sessions (
    session_id STRING,
    circuit_id STRING,
    circuit_name STRING,
    event_name STRING,
    season INT,
    round INT,
    race_laps INT
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '${env:PWD}/pig/tsv/sessions_dir';

DROP TABLE IF EXISTS entrants;
CREATE EXTERNAL TABLE entrants (
    entrant_id STRING,
    session_id STRING,
    driver_number STRING,
    driver_code STRING,
    team_id STRING,
    team_name STRING
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '${env:PWD}/pig/tsv/entrants_dir';

DROP TABLE IF EXISTS enriched_laps;
CREATE EXTERNAL TABLE enriched_laps (
    session_id STRING,
    circuit_name STRING,
    season INT,
    team_id STRING,
    team_name STRING,
    driver_code STRING,
    lap_number INT,
    stint INT,
    compound STRING,
    tire_age_laps INT,
    lap_time_s DOUBLE,
    sector_1_s DOUBLE,
    sector_2_s DOUBLE,
    sector_3_s DOUBLE
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '${env:PWD}/pig/out/enriched_laps';

DROP TABLE IF EXISTS team_pit_summary;
CREATE EXTERNAL TABLE team_pit_summary (
    session_id STRING,
    team_id STRING,
    paired_stops BIGINT,
    avg_pit_lane_s DOUBLE,
    min_pit_lane_s DOUBLE
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '${env:PWD}/pig/out/team_pit_summary';
