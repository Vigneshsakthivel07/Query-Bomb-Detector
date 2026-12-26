"""Integration test for M4 (guard) -> M5 (runner) -> M6 (analyzer)."""

from __future__ import annotations

from typing import Any
import unittest

from app.analyzer import analyze_plan
from app.config import load_settings
from app.runner import SAMPLE_QUERIES, benchmark_query


class _FakePlanCursor:
    def __init__(self, plan_doc: dict[str, Any]) -> None:
        self._plan_doc = plan_doc

    def execute(self, query: str, params: Any = None) -> None:
        pass

    def fetchone(self) -> tuple[list[dict[str, Any]]]:
        return ([self._plan_doc],)

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        pass


class _FakePlanConnection:
    def __init__(self, plan_doc: dict[str, Any]) -> None:
        self._plan_doc = plan_doc

    def cursor(self) -> _FakePlanCursor:
        return _FakePlanCursor(self._plan_doc)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class TestRunnerAnalyzerIntegration(unittest.TestCase):
    def test_benchmark_to_analyze_detects_inner_seq_scan(self) -> None:
        plan_doc = {
            "Execution Time": 42.5,
            "Plan": {
                "Node Type": "Nested Loop",
                "Plan Rows": 100,
                "Actual Rows": 6000,
                "Total Cost": 3200.0,
                "Plans": [
                    {
                        "Node Type": "Seq Scan",
                        "Relation Name": "customers",
                        "Plan Rows": 100,
                        "Actual Rows": 100,
                        "Actual Loops": 1,
                    },
                    {
                        "Node Type": "Seq Scan",
                        "Relation Name": "orders",
                        "Plan Rows": 10,
                        "Actual Rows": 60,
                        "Actual Loops": 100,
                        "Filter": "(customer_id = c.id)",
                    },
                ],
            },
        }
        settings = load_settings(overrides={"BENCHMARK_RUNS": "3"})
        conn = _FakePlanConnection(plan_doc)

        run = benchmark_query(conn, settings, SAMPLE_QUERIES["unindexed_fk_join"], row_count=10_000)
        assert run.plan_json is not None
        analysis = analyze_plan(run.plan_json)

        kinds = {f.kind for f in analysis.findings}
        self.assertIn("nested_loop_risk", kinds)
        self.assertIn("bad_row_estimate", kinds)
        self.assertIn("seq_scan", kinds)
        seq = next(f for f in analysis.findings if f.kind == "seq_scan")
        self.assertEqual(seq.table, "orders")
        self.assertEqual(seq.severity, "high")
        self.assertIn("customer_id", seq.columns)


if __name__ == "__main__":
    unittest.main()
