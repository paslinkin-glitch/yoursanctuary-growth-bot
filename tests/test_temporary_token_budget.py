import unittest
from datetime import datetime, timezone
from config import run_limits_at


class TemporaryBudgetTest(unittest.TestCase):
    def test_original_before_and_after(self):
        for stamp in ("2026-12-16T23:59:59+00:00", "2026-12-18T00:00:00+00:00"):
            limits = run_limits_at(datetime.fromisoformat(stamp))
            self.assertEqual((limits["token_budget"], limits["max_daily_tokens"]), (30000, 150000))

    def test_temporary_window(self):
        limits = run_limits_at(datetime.fromisoformat("2026-12-17T12:00:00+00:00"))
        self.assertEqual((limits["token_budget"], limits["max_daily_tokens"]), (60000, 360000))
        self.assertEqual((limits["max_tasks"], limits["max_ms"]), (3, 40 * 60 * 1000))
