"""Regression tests for race matching and cross-source normalization."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from requests import HTTPError, Response

from fill_openf1 import control_records, map_pits
from openf1_download import match_session, telemetry_batches


class RaceMatchingTest(unittest.TestCase):
    def test_postponed_event_uses_approved_date(self):
        plan = {"id": "2026-r16-race", "event": "Bahrain Grand Prix",
                "scheduled_start_utc": "2026-10-04T07:00:00+00:00"}
        candidates = [
            {"session_name": "Race", "date_start": "2026-04-12T15:00:00+00:00", "location": "Sakhir"},
            {"session_name": "Race", "date_start": "2026-10-04T07:00:00+00:00", "location": "Kuala Lumpur"},
        ]
        self.assertEqual(match_session(candidates, plan), candidates[1])

    def test_austin_is_rejected_even_if_it_appears_in_plan(self):
        plan = {"id": "2026-r18-race", "event": "United States Grand Prix",
                "scheduled_start_utc": "2026-10-25T20:00:00+00:00"}
        race = {"session_name": "Race", "date_start": plan["scheduled_start_utc"], "location": "Austin"}
        with self.assertRaises(ValueError):
            match_session([race], plan)


class TelemetryDownloadTest(unittest.TestCase):
    def test_oversized_batch_splits_and_resumes(self):
        class LimitedAPI:
            def get(self, endpoint, query, target, sample_window):
                if target.is_file():
                    return
                drivers = query["driver_number"]
                calls.append(drivers)
                if len(drivers) > 2:
                    response = Response()
                    response.status_code = 422
                    raise HTTPError(response=response)
                target.parent.mkdir(exist_ok=True)
                target.write_text("driver_number\n" + "".join(f"{driver}\n" for driver in drivers))

        calls = []
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            api = LimitedAPI()
            telemetry_batches(api, "car_data", folder, {"session_key": 123}, [1, 2, 3, 4], None)
            target = folder / "car_data.csv"
            self.assertEqual(target.read_text().splitlines(), ["driver_number", "1", "2", "3", "4"])
            self.assertEqual(calls, [[1, 2, 3, 4], [1, 2], [3, 4]])
            target.unlink()
            calls.clear()
            telemetry_batches(api, "car_data", folder, {"session_key": 123}, [1, 2, 3, 4], None)
            self.assertEqual(calls, [[1, 2, 3, 4]])


class NormalizationTest(unittest.TestCase):
    def setUp(self):
        self.origin = datetime.fromisoformat("2026-03-08T04:00:00+00:00")

    def test_pit_time_aligns_with_out_lap_instead_of_wrong_reported_lap(self):
        pit = {"driver_number": 1, "date": "2026-03-08T04:19:43+00:00",
               "lap_number": 46, "lane_duration": 18.3, "stop_duration": 2.8}
        laps = {1: [{"lap_number": 12, "date_start": "2026-03-08T04:19:38+00:00",
                     "is_pit_out_lap": True}]}
        rows, flagged = map_pits([pit], laps, {1: {"entrant_id": "race:1"}}, "race", self.origin)
        self.assertEqual((rows[0]["entry_lap"], rows[0]["exit_lap"], rows[0]["reported_lap"]), (11, 12, 46))
        self.assertEqual(set(flagged), {(1, 11)})
        self.assertIsNone(rows[0]["exit_s"])

    def test_vsc_ending_is_not_yet_green(self):
        def message(minute, category, text, flag=None, scope=None):
            return {"date": f"2026-03-08T04:{minute:02d}:00+00:00", "category": category,
                    "message": text, "flag": flag, "scope": scope, "sector": None}

        events = [
            message(3, "SessionStatus", "SESSION STARTED"),
            message(19, "SafetyCar", "VSC DEPLOYED"),
            message(23, "SafetyCar", "VSC ENDING"),
            message(24, "Flag", "TRACK CLEAR", flag="CLEAR", scope="Track"),
        ]
        result = control_records(events, "race", self.origin)
        self.assertEqual([(row["time_s"], row["track_status"]) for row in result],
                         [(180, "1"), (1140, "6"), (1440, "1")])
