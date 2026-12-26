"""Unit tests for M7 (app.predictor)."""

from __future__ import annotations

import unittest

from app.config import Settings
from app.predictor import predict_growth


class TestPredictor(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings()

    def test_linear_series_fit_and_prediction(self) -> None:
        # time = 0.0001 * rows  -> at 10M rows: 1000 ms (Ticking)
        points = [(1_000, 0.1), (10_000, 1.0), (100_000, 10.0), (1_000_000, 100.0)]
        res = predict_growth(points, self.settings)
        self.assertEqual(res.growth_class, "linear")
        self.assertAlmostEqual(res.slope or 0.0, 1.0, places=3)
        self.assertAlmostEqual(res.r_squared or 0.0, 1.0, places=3)
        self.assertAlmostEqual(res.predicted_ms or 0.0, 1_000.0, places=1)
        self.assertEqual(res.verdict, "Ticking")
        self.assertFalse(res.uncertain)

    def test_quadratic_series_predicts_bomb(self) -> None:
        # time = 1e-8 * rows^2 -> at 10M rows: 1e6 ms (Bomb)
        points = [(1_000, 0.01), (10_000, 1.0), (100_000, 100.0), (1_000_000, 10_000.0)]
        res = predict_growth(points, self.settings)
        self.assertEqual(res.growth_class, "quadratic")
        self.assertAlmostEqual(res.slope or 0.0, 2.0, places=3)
        self.assertEqual(res.verdict, "Bomb")

    def test_flat_series_predicts_safe(self) -> None:
        points = [(1_000, 0.5), (10_000, 0.5), (100_000, 0.5), (1_000_000, 0.5)]
        res = predict_growth(points, self.settings)
        self.assertEqual(res.growth_class, "flat")
        self.assertAlmostEqual(res.slope or 0.0, 0.0, places=3)
        self.assertEqual(res.verdict, "Safe")

    def test_noisy_series_marked_uncertain(self) -> None:
        points = [(1_000, 50.0), (10_000, 2.0), (100_000, 80.0), (1_000_000, 3.0)]
        res = predict_growth(points, self.settings)
        self.assertTrue(res.uncertain)
        self.assertEqual(res.verdict, "Uncertain")

    def test_timeout_always_verdict_bomb(self) -> None:
        res = predict_growth([(1_000, 1.0)], self.settings, any_timeout=True)
        self.assertEqual(res.verdict, "Bomb")
        self.assertFalse(res.uncertain)

    def test_too_few_points_returns_uncertain(self) -> None:
        res = predict_growth([(1_000, 1.0)], self.settings)
        self.assertEqual(res.verdict, "Uncertain")
        self.assertTrue(res.uncertain)


if __name__ == "__main__":
    unittest.main()
