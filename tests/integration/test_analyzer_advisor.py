"""Integration test for M6 (analyzer) -> M8 (advisor)."""

from __future__ import annotations

import unittest

from app.advisor import ExistingIndex, suggest_indexes
from app.analyzer import analyze_plan


class TestAnalyzerAdvisorIntegration(unittest.TestCase):
    def test_plan_to_non_duplicate_index_candidate(self) -> None:
        plan = {
            "Plan": {
                "Node Type": "Nested Loop",
                "Actual Rows": 6000,
                "Total Cost": 3500.0,
                "Plans": [
                    {
                        "Node Type": "Seq Scan",
                        "Relation Name": "orders",
                        "Actual Rows": 5000,
                        "Rows Removed by Filter": 5000,
                        "Filter": "(customer_id = c.id)",
                        "Actual Loops": 20,
                    },
                    {
                        "Node Type": "Seq Scan",
                        "Relation Name": "orders",
                        "Actual Rows": 5000,
                        "Filter": "(status = 'pending'::text)",
                    },
                ],
            }
        }
        analysis = analyze_plan(plan)
        existing = [ExistingIndex("idx_orders_status", "orders", ("status",))]
        candidates = suggest_indexes(analysis, schema="public", existing_indexes=existing)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].columns, ("customer_id",))
        self.assertEqual(candidates[0].table, "orders")


if __name__ == "__main__":
    unittest.main()
