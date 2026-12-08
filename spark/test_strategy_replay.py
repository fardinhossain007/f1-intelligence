"""Regression test for the pre-race evidence cutoff."""

from copy import deepcopy
import unittest

from strategy_replay import compute_strategies, include_forecast


class StrategyCutoffTest(unittest.TestCase):
    def test_target_observations_cannot_change_recommendations(self):
        def session(session_id, season, circuit):
            return {
                "session_id": session_id,
                "event_name": "Test Grand Prix",
                "season": season,
                "race_laps": 32,
                "fastf1_circuit_key": circuit,
                "scheduled_start_utc": f"{season}-03-20T15:00:00+00:00",
                "actual_start_session_s": 0.0,
            }

        def lap(compound, age, pace):
            return {
                "clean_lap": True,
                "compound": compound,
                "tire_age_laps": age,
                "lap_time_s": pace,
                "lap_end_s": 3000.0,
                "lap_number": age,
                "entrant_id": "test-driver",
                "stint": 1,
            }

        sessions = [
            session("old", 2023, 63),
            session("recent", 2024, 63),
            session("other-circuit", 2024, 10),
            session("target", 2025, 63),
            session("future", 2026, 63),
        ]
        history = [
            lap(compound, age, pace + age / 10)
            for compound, pace in (("MEDIUM", 92), ("HARD", 93))
            for age in range(2, 22)
            for _ in range(3)
        ]
        laps = {"old": history, "recent": history, "target": [lap("HARD", 15, 101)]}
        entrants = {"target": {"test-driver": {"driver_code": "TST"}}}
        baseline = compute_strategies(sessions, laps, {}, {}, entrants, target_season=2025)["target"]
        self.assertEqual(baseline["evidence_sessions"], ["old", "recent"])
        self.assertEqual(baseline["actual_review"]["driver"], "TST")
        self.assertTrue(baseline["plans"])

        changed_sessions = deepcopy(sessions)
        changed_sessions[3]["race_laps"] = 12
        changed_laps = {**laps, "target": [], "other-circuit": history, "future": history}
        altered = compute_strategies(
            changed_sessions, changed_laps, {}, {}, entrants, target_season=2025
        )["target"]
        self.assertIsNone(altered["actual_review"])
        self.assertEqual(
            {k: v for k, v in baseline.items() if k != "actual_review"},
            {k: v for k, v in altered.items() if k != "actual_review"},
        )

        forecast_target = {
            **sessions[3], "session_id": "forecast", "race_laps": 34,
            "forecast_cutoff_utc": "2025-03-19T00:00:00+00:00",
        }
        forecast = compute_strategies(
            include_forecast(sessions, forecast_target), laps, {}, {}, entrants, target_season=2025
        )["forecast"]
        self.assertEqual(forecast["evidence_sessions"], ["old", "recent"])
        self.assertEqual(forecast["cutoff_utc"], forecast_target["forecast_cutoff_utc"])
        self.assertEqual(forecast["race_laps"], 34)
        self.assertIsNone(forecast["actual_review"])
        self.assertTrue(forecast["plans"])
        with self.assertRaises(ValueError):
            include_forecast(sessions, sessions[3])


if __name__ == "__main__":
    unittest.main()
