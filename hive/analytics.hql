-- Analytical HiveQL queries for F1 Intelligence
USE f1_intelligence;

-- 1. Constructor race pace & sector splits per session
SELECT
    session_id,
    circuit_name,
    team_name,
    COUNT(*) AS clean_laps,
    ROUND(PERCENTILE_APPROX(lap_time_s, 0.5), 3) AS median_lap_s,
    ROUND(PERCENTILE_APPROX(sector_1_s, 0.5), 3) AS median_s1_s,
    ROUND(PERCENTILE_APPROX(sector_2_s, 0.5), 3) AS median_s2_s,
    ROUND(PERCENTILE_APPROX(sector_3_s, 0.5), 3) AS median_s3_s
FROM enriched_laps
GROUP BY session_id, circuit_name, team_name
ORDER BY session_id, median_lap_s ASC;

-- 2. Tire-age pace summary by compound
SELECT
    session_id,
    team_id,
    compound,
    tire_age_laps,
    COUNT(*) AS sample_count,
    ROUND(PERCENTILE_APPROX(lap_time_s, 0.5), 3) AS median_lap_s
FROM enriched_laps
WHERE compound IS NOT NULL AND tire_age_laps IS NOT NULL
GROUP BY session_id, team_id, compound, tire_age_laps
ORDER BY session_id, team_id, compound, tire_age_laps;

-- 3. Pit-lane elapsed time leaderboard
SELECT
    session_id,
    team_id,
    paired_stops,
    ROUND(avg_pit_lane_s, 3) AS avg_pit_lane_s,
    ROUND(min_pit_lane_s, 3) AS min_pit_lane_s
FROM team_pit_summary
ORDER BY session_id, avg_pit_lane_s ASC;
