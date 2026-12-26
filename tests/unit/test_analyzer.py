"""Unit tests for M6 (app.analyzer)."""

from __future__ import annotations

import unittest

from app.analyzer import analyze_plan


class TestAnalyzer(unittest.TestCase):
    def test_detects_large_seq_scan_with_filter_column(self) -> None:
        plan = {
            "Plan": {
                "Node Type": "Seq Scan",
                "Relation Name": "orders",
                "Plan Rows": 1000,
                "Actual Rows": 500,
                "Rows Removed by Filter": 9500,
                "Filter": "(status = 'pending'::text)",
                "Total Cost": 250.0,
            }
        }
        res = analyze_plan(plan)
        kinds = [f.kind for f in res.findings]
        self.assertIn("seq_scan", kinds)
        seq = next(f for f in res.findings if f.kind == "seq_scan")
        self.assertEqual(seq.table, "orders")
        self.assertIn("status", seq.columns)

    def test_detects_costly_external_sort(self) -> None:
        plan = {
            "Plan": {
                "Node Type": "Sort",
                "Sort Key": ["total_amount DESC"],
                "Sort Method": "external merge Disk",
                "Plan Rows": 50000,
                "Actual Rows": 50000,
                "Total Cost": 4500.0,
                "Temp Written Blocks": 1200,
            }
        }
        res = analyze_plan(plan)
        sort = next(f for f in res.findings if f.kind == "costly_sort")
        self.assertEqual(sort.severity, "high")
        self.assertIn("total_amount", sort.columns)
        self.assertEqual(res.temp_written_blocks, 1200)

    def test_detects_bad_row_estimate(self) -> None:
        plan = {
            "Plan": {
                "Node Type": "Index Scan",
                "Relation Name": "orders",
                "Plan Rows": 10,
                "Actual Rows": 500,
                "Total Cost": 40.0,
            }
        }
        res = analyze_plan(plan)
        self.assertTrue(any(f.kind == "bad_row_estimate" for f in res.findings))

    def test_clean_small_pk_lookup_has_no_findings(self) -> None:
        plan = {
            "Plan": {
                "Node Type": "Index Scan",
                "Relation Name": "customers",
                "Plan Rows": 1,
                "Actual Rows": 1,
                "Shared Hit Blocks": 3,
                "Total Cost": 8.27,
            }
        }
        res = analyze_plan(plan)
        self.assertEqual(res.findings, ())
        self.assertEqual(res.shared_hit_blocks, 3)

    def test_missing_plan_root_raises(self) -> None:
        with self.assertRaises(ValueError):
            analyze_plan({})


if __name__ == "__main__":
    unittest.main()
