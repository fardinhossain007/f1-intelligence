"""Protect the Austin holdout and FastF1 request limits."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from prepare_hadoop import DownloadPaused, RequestPacer, eligible_race, has_auth


class AustinCutoffTest(unittest.TestCase):
    def test_only_prior_races_are_eligible(self):
        self.assertTrue(eligible_race(2025, "United States Grand Prix", "Austin", date(2025, 10, 19)))
        self.assertTrue(eligible_race(2026, "Singapore Grand Prix", "Singapore", date(2026, 10, 11)))
        self.assertFalse(eligible_race(2026, "United States Grand Prix", "Austin", date(2026, 10, 25)))
        self.assertFalse(eligible_race(2026, "United States Grand Prix", "Austin", date(2026, 10, 22)))
        self.assertFalse(eligible_race(2026, "Mexico City Grand Prix", "Mexico City", date(2026, 11, 1)))
        self.assertFalse(eligible_race(2026, "Example Grand Prix", "Example", None))


class RequestPacerTest(unittest.TestCase):
    def test_budget_spacing_and_cooldown_persist(self):
        clock = [10_000.0]
        sends = []
        request = SimpleNamespace(url="https://livetiming.formula1.com/")
        ok = SimpleNamespace(status_code=200, headers={})
        limited = SimpleNamespace(status_code=429, headers={"Retry-After": "600"}, close=lambda: None)

        def advance(seconds):
            clock[0] += seconds

        def send(_adapter, _request):
            sends.append(clock[0])
            return limited if len(sends) == 2 else ok

        with TemporaryDirectory() as temp, patch("prepare_hadoop.time", lambda: clock[0]), patch(
            "prepare_hadoop.sleep", advance
        ):
            state = Path(temp) / "state.json"
            first = RequestPacer(state, interval=10, budget=1)
            self.assertIs(first.send(send, None, request), ok)
            with self.assertRaisesRegex(DownloadPaused, "budget"):
                first.send(send, None, request)

            second = RequestPacer(state, interval=10, budget=2)
            with self.assertRaisesRegex(DownloadPaused, "429"):
                second.send(send, None, request)
            self.assertEqual(sends, [10_000, 10_010])

            third = RequestPacer(state, interval=10, budget=2)
            with self.assertRaisesRegex(DownloadPaused, "backoff"):
                third.send(send, None, request)
            self.assertEqual(len(sends), 2)


class AuthStatusTest(unittest.TestCase):
    def test_requires_a_valid_cached_token(self):
        for status, expected in (
            ("Not authenticated", False),
            ("Token Status: EXPIRED", False),
            ("Token Status: Expires 2026-12-09 11:00:00", True),
        ):
            response = SimpleNamespace(returncode=0, stdout=f"Sign-in method: password\n{status}\n")
            with self.subTest(status=status), patch("prepare_hadoop.subprocess.run", return_value=response):
                self.assertEqual(has_auth(), expected)
