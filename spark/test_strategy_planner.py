from collections import Counter
import unittest

import numpy as np

from forecast_plans import candidates, unstacked
from strategy_planner import paired, simulate_scenarios, validate_event


class StrategyPlannerTests(unittest.TestCase):
    @staticmethod
    def event():
        return {
            "scheduled_start_utc": "2026-10-25T20:00:00Z",
            "training_cutoff_utc": "2026-10-23T00:00:00Z",
            "cutoff_utc": "2026-10-25T19:30:00Z",
            "evidence_utc": {"grid": "2026-10-25T19:06:00Z"},
            "race_laps": 36, "allocation": {"HARD": "C2", "MEDIUM": "C3", "SOFT": "C4"},
            "mandatory_race_compounds": ["HARD", "MEDIUM"], "green_pit_loss_s": 20,
            "drivers": {code: {"fresh": {"HARD": 1, "MEDIUM": 0, "SOFT": 1}}
                        for code in ("VER", "HAD")},
        }

    def setUp(self):
        self.codes = ("VER", "HAD")
        self.case = self.event()
        self.options = {code: candidates(
            lambda samples: np.asarray([row["age"] * 0.07 for row in samples]),
            0, "red_bull", 9, 36, {"HARD": 26, "MEDIUM": 22, "SOFT": 19},
            20, {}, inventory=self.case["drivers"][code]["fresh"],
            mandatory=self.case["mandatory_race_compounds"], opening="SOFT",
        ) for code in self.codes}
        self.base = paired(self.options, self.codes)

    def test_cutoff_and_inventory(self):
        validate_event(self.case)
        self.assertTrue(self.base)
        for code, plans in self.options.items():
            for plan in plans:
                self.assertEqual(plan["tyres"], ("SOFT", "HARD"))
                self.assertLessEqual(Counter(plan["tyres"])["SOFT"], self.case["drivers"][code]["fresh"]["SOFT"])
        self.case["evidence_utc"]["grid"] = self.case["cutoff_utc"]
        with self.assertRaisesRegex(ValueError, "must precede"):
            validate_event(self.case)

    def test_pit_box_and_restart(self):
        first, second = (self.base[code] for code in self.codes)
        self.assertTrue(unstacked(first, second))
        self.assertNotIn(second["stops"][0], first["windows"][0])
        self.assertNotIn(first["stops"][0], second["windows"][0])
        scenarios = simulate_scenarios(self.case, self.options, self.base, self.codes, None, {
            "control_lap": 16, "vsc_pit_loss_s": 10,
            "red_flag": {"lap": 16, "rule_source": "https://www.fia.com/"},
            "early_rain_lap": 9, "late_rain_lap": 27,
        }, {"wet_laps": 0})
        self.assertTrue(unstacked(*(scenarios["vsc"]["plans"][code] for code in self.codes)))
        self.assertEqual([scenarios["red"]["plans"][code]["stops"] for code in self.codes], [(16,), (16,)])
        self.assertIsNone(scenarios["traffic"]["plans"])
        self.assertIn("crossover", scenarios["late"]["detail"].lower())
        self.assertIsNone(scenarios["sc"]["plans"])


if __name__ == "__main__":
    unittest.main()
