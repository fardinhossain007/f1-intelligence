import unittest

import numpy as np

from export_telemetry import export_lap


class TelemetryExportTest(unittest.TestCase):
    def setUp(self):
        self.lap = {"lap_start_utc": "1970-01-01T00:00:01+00:00", "lap_time_s": 20}
        self.times = np.arange(23, dtype=float)

    def test_speed_integration_and_missing_position(self):
        channels = {"Speed": self.times * 0 + 180, "Throttle": self.times * 0 + 100,
                    "Brake": self.times * 0, "nGear": self.times * 0 + 5}
        trace = export_lap(self.lap, (self.times, channels), None)
        self.assertEqual(trace["distance"], list(range(0, 1001, 20)))
        self.assertEqual(trace["speed"], [180] * 51)
        self.assertEqual(trace["gear"], [5] * 51)
        self.assertEqual(trace["x"], [None] * 51)

    def test_incomplete_speed_lap_is_omitted(self):
        times = self.times[(self.times < 8) | (self.times > 12)]
        car = (times, {"Speed": times * 0 + 180})
        self.assertIsNone(export_lap(self.lap, car, None))
