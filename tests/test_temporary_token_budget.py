import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import config


class TemporaryBudgetTest(unittest.TestCase):
    def test_baseline_without_dated_policy(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(config, "BASE_DIR", Path(directory)):
            limits = config.run_limits_at(datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
        self.assertEqual((limits["token_budget"], limits["max_daily_tokens"]), (80000, 150000))
        self.assertEqual((limits["max_tasks"], limits["max_ms"]), (3, 40 * 60 * 1000))

    def test_owner_test_window_covers_spent_tokens_and_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "agent").mkdir()
            (root / "agent" / "temporary-token-budget.json").write_text(json.dumps({
                "starts_at": "2026-12-17T22:00:00Z",
                "expires_at": "2026-12-18T00:00:00Z",
                "token_budget": 80000,
                "max_daily_tokens": 800000,
            }))
            with patch.object(config, "BASE_DIR", root):
                inside = config.run_limits_at(datetime(2026, 12, 17, 23, tzinfo=timezone.utc))
                expired = config.run_limits_at(datetime(2026, 12, 18, 0, tzinfo=timezone.utc))
        self.assertEqual((inside["token_budget"], inside["max_daily_tokens"]), (80000, 800000))
        self.assertEqual((expired["token_budget"], expired["max_daily_tokens"]), (80000, 150000))

    def test_dated_policy_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "agent").mkdir()
            (root / "agent" / "temporary-token-budget.json").write_text(json.dumps({
                "starts_at": "2026-12-20T00:00:00Z",
                "expires_at": "2026-12-21T00:00:00Z",
                "token_budget": 100000,
                "max_daily_tokens": 200000,
            }))
            with patch.object(config, "BASE_DIR", root):
                inside = config.run_limits_at(datetime(2026, 12, 20, 12, tzinfo=timezone.utc))
                outside = config.run_limits_at(datetime(2026, 12, 21, 12, tzinfo=timezone.utc))
        self.assertEqual((inside["token_budget"], inside["max_daily_tokens"]), (100000, 200000))
        self.assertEqual((outside["token_budget"], outside["max_daily_tokens"]), (80000, 150000))
