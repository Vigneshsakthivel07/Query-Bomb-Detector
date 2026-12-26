"""Unit tests for M11 (ui.dashboard helpers)."""

from __future__ import annotations

import unittest

from ui.dashboard import (
    build_timing_rows,
    format_verdict_badge,
    summarize_verifications,
)


class TestDashboardHelpers(unittest.TestCase):
    def test_format_verdict_badge(self) -> None:
        self.assertIn("SAFE", format_verdict_badge("Safe"))
        self.assertIn("TICKING", format_verdict_badge("Ticking"))
        self.assertIn("BOMB", format_verdict_badge("Bomb"))
        self.assertIn("UNCERTAIN", format_verdict_badge("Uncertain"))

    def test_build_timing_rows_skips_timeouts_and_sorts(self) -> None:
        runs = [
            {"row_count": 100_000, "median_ms": 50.0, "timed_out": False},
            {"row_count": 1_000, "median_ms": 1.2, "timed_out": False},
            {"row_count": 1_000_000, "median_ms": None, "timed_out": True},
        ]
        rows = build_timing_rows(runs)
        self.assertEqual(
            rows,
            [
                {"row_count": 1_000, "median_ms": 1.2},
                {"row_count": 100_000, "median_ms": 50.0},
            ],
        )

    def test_summarize_verifications(self) -> None:
        raw = [
            {
                "candidate_name": "idx_orders_status",
                "before_ms": 100.0,
                "after_ms": 10.0,
                "improvement_pct": 90.0,
                "results_match": True,
                "kept_recommended": True,
                "index_dropped": True,
                "reason": "Reduced by 90%",
            }
        ]
        summary = summarize_verifications(raw)
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["index"], "idx_orders_status")
        self.assertTrue(summary[0]["recommended"])
        self.assertTrue(summary[0]["dropped_after_test"])


if __name__ == "__main__":
    unittest.main()
