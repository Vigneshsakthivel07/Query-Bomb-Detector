"""Unit tests for M9 (app.verifier)."""

from __future__ import annotations

import unittest

from app.verifier import compute_improvement_pct, results_equal


class TestVerifierHelpers(unittest.TestCase):
    def test_results_equal_ignores_row_order(self) -> None:
        self.assertTrue(results_equal([(1, "a"), (2, "b")], [(2, "b"), (1, "a")]))

    def test_results_equal_detects_missing_or_extra_rows(self) -> None:
        self.assertFalse(results_equal([(1, "a"), (1, "a")], [(1, "a")]))
        self.assertFalse(results_equal([(1, "a")], [(1, "b")]))

    def test_compute_improvement_pct(self) -> None:
        self.assertEqual(compute_improvement_pct(100.0, 25.0), 75.0)
        self.assertEqual(compute_improvement_pct(100.0, 120.0), -20.0)
        self.assertIsNone(compute_improvement_pct(None, 10.0))
        self.assertIsNone(compute_improvement_pct(0.0, 10.0))


if __name__ == "__main__":
    unittest.main()
