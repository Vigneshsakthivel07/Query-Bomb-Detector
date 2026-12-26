"""Integration test for M8 (advisor) + M5 (runner) + M9 (verifier)."""

from __future__ import annotations

from typing import Any
import unittest

from app.advisor import suggest_indexes
from app.analyzer import Finding
from app.config import load_settings
from app.verifier import verify_index_candidate


class _FakeAdminCursor:
    def __init__(self, conn: _FakeAdminConn) -> None:
        self._conn = conn

    def execute(self, query: str, params: Any = None) -> None:
        self._conn.ddl.append(query)
        if query.startswith("CREATE INDEX"):
            self._conn.state["indexed"] = True
        elif query.startswith("DROP INDEX"):
            self._conn.state["indexed"] = False

    def fetchone(self) -> Any:
        return None

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        pass


class _FakeAdminConn:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        self.ddl: list[str] = []

    def cursor(self) -> _FakeAdminCursor:
        return _FakeAdminCursor(self)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeReadonlyCursor:
    def __init__(self, conn: _FakeReadonlyConn) -> None:
        self._conn = conn
        self._last_sql = ""

    def execute(self, query: str, params: Any = None) -> None:
        self._last_sql = query

    def fetchone(self) -> Any:
        if self._last_sql.startswith("EXPLAIN"):
            ms = self._conn.after_ms if self._conn.state["indexed"] else self._conn.before_ms
            return ([{"Plan": {"Node Type": "Seq Scan"}, "Execution Time": ms}],)
        return None

    def fetchall(self) -> list[tuple[Any, ...]]:
        if self._conn.state["indexed"]:
            return self._conn.after_rows
        return self._conn.before_rows

    def close(self) -> None:
        pass


class _FakeReadonlyConn:
    def __init__(
        self,
        state: dict[str, Any],
        before_ms: float,
        after_ms: float,
        before_rows: list[tuple[Any, ...]],
        after_rows: list[tuple[Any, ...]],
    ) -> None:
        self.state = state
        self.before_ms = before_ms
        self.after_ms = after_ms
        self.before_rows = before_rows
        self.after_rows = after_rows

    def cursor(self) -> _FakeReadonlyCursor:
        return _FakeReadonlyCursor(self)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class TestAdvisorVerifierIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = load_settings(overrides={"BENCHMARK_RUNS": "3"})
        self.candidate = suggest_indexes(
            [Finding("seq_scan", "high", "scan", table="orders", columns=("status",))]
        )[0]

    def test_recommends_helpful_index_and_always_drops_it(self) -> None:
        state = {"indexed": False}
        admin = _FakeAdminConn(state)
        ro = _FakeReadonlyConn(
            state,
            before_ms=100.0,
            after_ms=10.0,
            before_rows=[(1, "pending"), (2, "pending")],
            after_rows=[(2, "pending"), (1, "pending")],
        )
        res = verify_index_candidate(
            admin, ro, self.settings, "SELECT id, status FROM orders WHERE status = 'pending'", self.candidate
        )
        self.assertTrue(res.kept_recommended)
        self.assertTrue(res.results_match)
        self.assertTrue(res.index_dropped)
        self.assertEqual(res.improvement_pct, 90.0)
        self.assertFalse(state["indexed"])

    def test_rejects_unhelpful_index_and_drops_it(self) -> None:
        state = {"indexed": False}
        admin = _FakeAdminConn(state)
        ro = _FakeReadonlyConn(
            state, before_ms=50.0, after_ms=48.0, before_rows=[(1,)], after_rows=[(1,)]
        )
        res = verify_index_candidate(admin, ro, self.settings, "SELECT id FROM orders", self.candidate)
        self.assertFalse(res.kept_recommended)
        self.assertTrue(res.index_dropped)
        self.assertFalse(state["indexed"])

    def test_rejects_when_results_differ_and_drops_it(self) -> None:
        state = {"indexed": False}
        admin = _FakeAdminConn(state)
        ro = _FakeReadonlyConn(
            state, before_ms=100.0, after_ms=5.0, before_rows=[(1,)], after_rows=[(2,)]
        )
        res = verify_index_candidate(admin, ro, self.settings, "SELECT id FROM orders", self.candidate)
        self.assertFalse(res.results_match)
        self.assertFalse(res.kept_recommended)
        self.assertTrue(res.index_dropped)
        self.assertFalse(state["indexed"])


if __name__ == "__main__":
    unittest.main()
