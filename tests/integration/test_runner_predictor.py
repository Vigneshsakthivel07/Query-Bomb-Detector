"""Integration test for M1 (config) + M5 (runner) + M7 (predictor)."""

from __future__ import annotations

import unittest

from app.config import load_settings
from app.predictor import predict_from_runs
from app.runner import RunResult


class TestRunnerPredictorIntegration(unittest.TestCase):
    def test_predict_from_runs_classifies_linear_bomb_with_custom_threshold(self) -> None:
        settings = load_settings(
            overrides={
                "TARGET_ROW_COUNT": "10000000",
                "SAFE_THRESHOLD_MS": "100",
                "TICKING_THRESHOLD_MS": "500",
            }
        )
        runs = [
            RunResult("SELECT * FROM orders", 1_000, (0.1,), 0.1, None),
            RunResult("SELECT * FROM orders", 10_000, (1.0,), 1.0, None),
            RunResult("SELECT * FROM orders", 100_000, (10.0,), 10.0, None),
            RunResult("SELECT * FROM orders", 1_000_000, (100.0,), 100.0, None),
        ]
        pred = predict_from_runs(runs, settings)
        self.assertEqual(pred.growth_class, "linear")
        self.assertEqual(pred.verdict, "Bomb")
        self.assertAlmostEqual(pred.predicted_ms or 0.0, 1_000.0, places=1)

    def test_predict_from_runs_handles_timeout_run(self) -> None:
        settings = load_settings()
        runs = [
            RunResult("SELECT 1", 1_000, (1.0,), 1.0, None),
            RunResult("SELECT 1", 100_000, (), None, None, timed_out=True, error="timeout"),
        ]
        pred = predict_from_runs(runs, settings)
        self.assertEqual(pred.verdict, "Bomb")


if __name__ == "__main__":
    unittest.main()
