from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from frozen_sector_pace import attach_absolute_curves, predict
from sector_pace import plan_curve, practice_rows, sector_rows


ROOT = Path(__file__).resolve().parents[1]


class SectorPaceTests(unittest.TestCase):
    def test_frozen_austin_fit_matches_reference_predictor(self):
        file = ROOT / "data" / "strategy_planner" / "austin_2026_frozen_sector_models.json"
        fit = json.loads(file.read_text())["models"]["Similar races + Austin practice"]
        # Verified using the experiment's model_core.predict on the same inputs.
        expected = [
            (26, 26, "C4", [26.655565961291813, 40.158310822943584, 33.77442417013097]),
            (27, 1, "C2", [27.184186160084195, 40.48819822210347, 33.48350636691499]),
        ]
        for lap, age, code, times in expected:
            actual = predict(fit["coefficients"], fit["wear_s_per_age_lap"], code, age, lap, 56, "red_bull")
            for value, reference in zip(actual, times):
                self.assertAlmostEqual(value, reference, places=12)

    def test_frozen_austin_fit_rejects_wrong_cutoff(self):
        file = ROOT / "data" / "strategy_planner" / "austin_2026_frozen_sector_models.json"
        event = {"session_id": "2026-r18-race", "training_cutoff_utc": "2026-10-23T00:00:00Z",
                 "cutoff_utc": "2026-10-25T19:31:00Z"}
        with self.assertRaisesRegex(ValueError, "does not match the forecast target and cutoffs"):
            attach_absolute_curves({}, event, [], file, "Similar races + Austin practice", str(file))

    def test_practice_reducer_excludes_cooldown_lap(self):
        lap = {"session_id": "practice", "team_id": "red_bull", "driver_number": "3",
               "eligible": True, "practice_wear_eligible": True, "compound": "SOFT",
               "stint": 1, "sector_1_s": 25}
        rows = [{**lap, "lap_number": age, "tire_age_laps": age, "lap_time_s": seconds}
                for age, seconds in [(3, 90), (4, 91), (5, 103)]]
        reducer = subprocess.run(
            [sys.executable, ROOT / "hadoop" / "weekend_briefing.py", "reduce"],
            input="\n".join("practice\t" + json.dumps(row) for row in rows),
            text=True, capture_output=True, check=True,
        )
        driver = json.loads(reducer.stdout)["drivers"]["3"]
        self.assertEqual([row["age"] for row in driver["practice_sector_wear"]], [3, 4])

    def test_streaming_sectors_count_independently(self):
        lap = {"session_id": "race", "team_id": "red_bull", "clean_lap": True,
               "compound": "SOFT", "tire_age_laps": 8, "lap_number": 16, "lap_time_s": 90}
        samples = [
            {**lap, "sector_1_s": 25, "sector_2_s": 30, "sector_3_s": 35},
            {**lap, "sector_1_s": 26, "sector_2_s": None, "sector_3_s": -2},
            {**lap, "sector_1_s": 100, "clean_lap": False},
        ]
        commands = ROOT / "hadoop" / "pace_analysis"
        mapped = subprocess.run(
            [sys.executable, commands / "mapper.py"], input="\n".join(map(json.dumps, samples)),
            text=True, capture_output=True, check=True, env={**os.environ, "F1_STRATEGY_METRICS": "1"},
        )
        reduced = subprocess.run(
            [sys.executable, commands / "reducer.py"], input="\n".join(sorted(mapped.stdout.splitlines())),
            text=True, capture_output=True, check=True,
        )
        row = next(row for row in map(json.loads, reduced.stdout.splitlines()) if row["metric_type"] == "strategy_sector")
        self.assertEqual(row["phase"], 3)
        self.assertEqual(row["sectors"], {
            "s1": {"median_s": 25.5, "n": 2},
            "s2": {"median_s": 30.0, "n": 1},
            "s3": {"median_s": 35.0, "n": 1},
        })
        result = sector_rows([row, {**row, "session_id": "target"}],
                             {"race": ["C1", "C2", "C3"], "target": ["C1", "C2", "C3"]}, {"race"})
        self.assertEqual([(item["code"], item["session_id"]) for item in result["s1"]], [("C3", "race")])

    def test_age_resets_and_unsupported_sector_stays_missing(self):
        curve = plan_curve({"tyres": ["SOFT", "HARD"], "stops": [2]}, 4,
                           {"SOFT": "C4", "HARD": "C2"},
                           {"s1": {"C4": {1: 0, 2: 0.04}, "C2": {1: 0, 2: 0.02}},
                            "s2": {}, "s3": {}})
        self.assertEqual([point["age"] for point in curve], [1, 2, 1, 2])
        self.assertEqual(curve[2], {"lap": 3, "tyre": "HARD", "age": 1, "loss_s": [0, None, None]})

    def test_practice_requires_earlier_sessions_and_distinct_ages_in_one_run(self):
        end = "2026-10-25T19:15:00+00:00"
        practice = {"race_id": "target", "session_id": "practice", "session_type": "Practice 3",
                    "scheduled_end_utc": end, "drivers": [{
                        "driver_number": "3", "practice_sector_wear": [
                            {"stint": stint, "compound": "SOFT", "age": age,
                             "sectors": {"s1": {"n": 1, "median_s": 25}}}
                            for stint, age in [(1, 3), (1, 4), (1, 6), (2, 9)]
                        ],
                    }]}
        dates = {"target": datetime.fromisoformat("2026-10-25T20:00:00+00:00")}
        nominations = {"target": ["C2", "C3", "C4"]}
        self.assertFalse(practice_rows([practice], nominations, dates, "target", datetime.fromisoformat(end))["s1"])
        included = practice_rows([practice], nominations, dates, "target", dates["target"])["s1"]
        self.assertEqual([(row["code"], row["target"], row["age"]) for row in included],
                         [("C4", True, 3), ("C4", True, 4), ("C4", True, 6)])


if __name__ == "__main__":
    unittest.main()
