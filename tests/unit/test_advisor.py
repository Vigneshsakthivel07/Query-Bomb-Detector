"""Unit tests for M8 (app.advisor)."""

from __future__ import annotations

import unittest

from app.advisor import ExistingIndex, parse_indexdef_columns, suggest_indexes
from app.analyzer import Finding


class TestAdvisor(unittest.TestCase):
    def test_suggests_index_for_seq_scan_finding(self) -> None:
        findings = [
            Finding(
                kind="seq_scan",
                severity="high",
                message="Seq scan on orders",
                table="orders",
                columns=("status",),
            )
        ]
        cands = suggest_indexes(findings, schema="public")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].name, "idx_orders_status")
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_orders_status ON public.orders (status);", cands[0].create_sql)
        self.assertIn("DROP INDEX IF EXISTS public.idx_orders_status;", cands[0].drop_sql)

    def test_skips_exact_and_prefix_duplicate_indexes(self) -> None:
        findings = [
            Finding("seq_scan", "high", "scan", table="orders", columns=("customer_id",)),
            Finding("seq_scan", "high", "pk", table="customers", columns=("id",)),
        ]
        existing = [
            ExistingIndex(
                name="idx_orders_cust_created",
                table="orders",
                columns=("customer_id", "created_at"),
            )
        ]
        cands = suggest_indexes(findings, existing_indexes=existing)
        self.assertEqual(cands, [])

    def test_deduplicates_identical_findings(self) -> None:
        findings = [
            Finding("seq_scan", "medium", "scan1", table="orders", columns=("status",)),
            Finding("seq_scan", "high", "scan2", table="orders", columns=("status",)),
        ]
        cands = suggest_indexes(findings)
        self.assertEqual(len(cands), 1)

    def test_ignores_unknown_column_names(self) -> None:
        findings = [
            Finding("seq_scan", "medium", "scan", table="orders", columns=("nonexistent_col",)),
        ]
        self.assertEqual(suggest_indexes(findings), [])

    def test_parse_indexdef_columns(self) -> None:
        sql = "CREATE INDEX idx_orders_cust_status ON public.orders USING btree (customer_id, status DESC)"
        self.assertEqual(parse_indexdef_columns(sql), ("customer_id", "status"))


if __name__ == "__main__":
    unittest.main()
