"""Integration tests for M1 (config) + M4 (guard) + M5 (runner)."""

from __future__ import annotations

from typing import Any
import unittest

from app.config import load_settings
from app.guard import UnsafeQueryError
from app.runner import SAMPLE_QUERIES, benchmark_query


class _FakeExplainCursor:
    def __init__(self, conn: _FakeExplainConnection) -> None:
        self._conn = conn
        self._row: tuple[Any, ...] | None = None

    def execute(self, query: str, params: Any = None) -> None:
        self._conn.statements.append(query)
        if query.startswith("EXPLAIN"):
            if self._conn.timeout_on_run and self._conn.explain_calls + 1 == self._conn.timeout_on_run:
                self._conn.explain_calls += 1
                raise RuntimeError("canceling statement due to statement timeout")
            ms = self._conn.timings[self._conn.explain_calls]
            self._conn.explain_calls += 1
            self._row = ([{"Plan": {"Node Type": "Seq Scan"}, "Execution Time": ms}],)
        else:
            self._row = None

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._row

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        pass


class _FakeExplainConnection:
    def __init__(self, timings: list[float], timeout_on_run: int | None = None) -> None:
        self.timings = timings
        self.timeout_on_run = timeout_on_run
        self.explain_calls = 0
        self.statements: list[str] = []
        self.rollbacks = 0
        self.commits = 0

    def cursor(self) -> _FakeExplainCursor:
        return _FakeExplainCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        pass


class TestGuardRunnerIntegration(unittest.TestCase):
    def test_computes_median_of_five_runs_in_readonly_tx(self) -> None:
        settings = load_settings(overrides={"BENCHMARK_RUNS": "5", "STATEMENT_TIMEOUT_MS": "2500"})
        conn = _FakeExplainConnection(timings=[50.0, 10.0, 30.0, 20.0, 40.0])

        res = benchmark_query(conn, settings, SAMPLE_QUERIES["unindexed_filter"], row_count=10_000)
        self.assertFalse(res.timed_out)
        self.assertIsNone(res.error)
        self.assertEqual(res.median_ms, 30.0)
        self.assertEqual(res.row_count, 10_000)
        self.assertEqual(conn.rollbacks, 5)
        self.assertEqual(conn.commits, 0)
        self.assertIn("SET TRANSACTION READ ONLY;", conn.statements)
        self.assertIn("SET LOCAL statement_timeout = 2500;", conn.statements)

    def test_timeout_is_recorded_without_crashing(self) -> None:
        settings = load_settings(overrides={"BENCHMARK_RUNS": "5"})
        conn = _FakeExplainConnection(timings=[10.0, 20.0], timeout_on_run=2)

        res = benchmark_query(conn, settings, SAMPLE_QUERIES["correlated_subquery"], row_count=100_000)
        self.assertTrue(res.timed_out)
        self.assertIsNone(res.median_ms)
        self.assertIn("timeout", (res.error or "").lower())
        self.assertEqual(conn.rollbacks, 2)

    def test_unsafe_query_is_blocked_before_touching_db(self) -> None:
        settings = load_settings()
        conn = _FakeExplainConnection(timings=[])
        with self.assertRaises(UnsafeQueryError):
            benchmark_query(conn, settings, "DROP TABLE orders;")
        self.assertEqual(conn.statements, [])


if __name__ == "__main__":
    unittest.main()
