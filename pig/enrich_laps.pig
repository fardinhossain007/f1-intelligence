-- Apache Pig ETL: Filter clean laps and join with entrants, sessions, and pit visits.
-- Run locally: pig -x local pig/enrich_laps.pig

laps = LOAD 'pig/tsv/laps.tsv' USING PigStorage('\t') AS (
    session_id:chararray,
    entrant_id:chararray,
    lap_number:int,
    lap_time_s:double,
    sector_1_s:double,
    sector_2_s:double,
    sector_3_s:double,
    stint:int,
    compound:chararray,
    tire_age_laps:int,
    clean_lap:int
);

entrants = LOAD 'pig/tsv/entrants.tsv' USING PigStorage('\t') AS (
    entrant_id:chararray,
    session_id:chararray,
    driver_number:chararray,
    driver_code:chararray,
    team_id:chararray,
    team_name:chararray
);

sessions = LOAD 'pig/tsv/sessions.tsv' USING PigStorage('\t') AS (
    session_id:chararray,
    circuit_id:chararray,
    circuit_name:chararray,
    event_name:chararray,
    season:int,
    round:int,
    race_laps:int
);

pit_visits = LOAD 'pig/tsv/pit_visits.tsv' USING PigStorage('\t') AS (
    session_id:chararray,
    entrant_id:chararray,
    entry_lap:int,
    exit_lap:int,
    pit_lane_elapsed_s:double,
    compound_before:chararray,
    compound_after:chararray,
    pairing:chararray
);

-- 1. Filter to eligible clean laps with valid timing
clean_laps = FILTER laps BY clean_lap == 1 AND lap_time_s IS NOT NULL;

-- 2. Join clean laps with entrant & session metadata
laps_with_entrant = JOIN clean_laps BY entrant_id, entrants BY entrant_id;
laps_with_session = JOIN laps_with_entrant BY clean_laps::session_id, sessions BY session_id;

enriched_laps = FOREACH laps_with_session GENERATE
    sessions::session_id AS session_id,
    sessions::circuit_name AS circuit_name,
    sessions::season AS season,
    entrants::team_id AS team_id,
    entrants::team_name AS team_name,
    entrants::driver_code AS driver_code,
    clean_laps::lap_number AS lap_number,
    clean_laps::stint AS stint,
    clean_laps::compound AS compound,
    clean_laps::tire_age_laps AS tire_age_laps,
    clean_laps::lap_time_s AS lap_time_s,
    clean_laps::sector_1_s AS sector_1_s,
    clean_laps::sector_2_s AS sector_2_s,
    clean_laps::sector_3_s AS sector_3_s;

STORE enriched_laps INTO 'pig/out/enriched_laps' USING PigStorage('\t');

-- 3. Aggregate paired pit-lane elapsed times per team and session
paired_pits = FILTER pit_visits BY pit_lane_elapsed_s IS NOT NULL;
pits_with_entrant = JOIN paired_pits BY entrant_id, entrants BY entrant_id;
pits_grouped = GROUP pits_with_entrant BY (paired_pits::session_id, entrants::team_id);

team_pit_summary = FOREACH pits_grouped GENERATE
    group.session_id AS session_id,
    group.team_id AS team_id,
    COUNT(pits_with_entrant) AS paired_stops,
    AVG(pits_with_entrant.paired_pits::pit_lane_elapsed_s) AS avg_pit_lane_s,
    MIN(pits_with_entrant.paired_pits::pit_lane_elapsed_s) AS min_pit_lane_s;

STORE team_pit_summary INTO 'pig/out/team_pit_summary' USING PigStorage('\t');
