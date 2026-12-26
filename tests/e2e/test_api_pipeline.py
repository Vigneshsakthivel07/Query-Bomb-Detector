"""End-to-end pipeline test through M10 API handler (M1 -> M10)."""

from __future__ import annotations

from typing import Any
import unittest

from app.api import RunStore, handle_analyze_request, handle_get_run, handle_list_runs
from app.config import load_settings
from app.runner import SAMPLE_QUERIES


class _PipelineCursor:
    def __init__(self, conn: _PipelineConn) -> None:
        self._conn = conn
        self._last_sql = ""

    def execute(self, query: str, params: Any = None) -> None:
        self._last_sql = query
        if query.startswith("CREATE INDEX"):
            self._conn.state["indexed"] = True
        elif query.startswith("DROP INDEX"):
            self._conn.state["indexed"] = False

    def fetchone(self) -> Any:
        if self._last_sql.startswith("EXPLAIN"):
            idx = self._conn.state["bench_step"]
            if self._conn.state["indexed"]:
                ms = 2.0
                node = {"Node Type": "Index Scan", "Relation Name": "orders", "Actual Rows": 50}
            else:
                # Simulate linear growth: 1 ms at 1K, 10 ms at 10K, 100 ms at 100K, 1000 ms at 1M
                # -> 10,000 ms at 10M (Bomb)
                scale_timings = [1.0, 10.0, 100.0, 1_000.0]
                ms = scale_timings[min(idx // 3, len(scale_timings) - 1)]
                self._conn.state["bench_step"] += 1
                node = {
                    "Node Type": "Seq Scan",
                    "Relation Name": "orders",
                    "Plan Rows": 100,
                    "Actual Rows": 5000,
                    "Rows Removed by Filter": 5000,
                    "Filter": "(status = 'pending'::text)",
                }
            return ([{"Plan": node, "Execution Time": ms}],)
        return None

    def fetchall(self) -> list[Any]:
        if "FROM pg_indexes" in self._last_sql:
            return []
        return [(1, "pending"), (2, "pending")]

    def close(self) -> None:
        pass


class _PipelineConn:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    def cursor(self) -> _PipelineCursor:
        return _PipelineCursor(self)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class TestApiEndToEndPipeline(unittest.TestCase):
    def test_full_pipeline_detects_bomb_and_verifies_index_fix(self) -> None:
        settings = load_settings(
            overrides={
                "BENCHMARK_RUNS": "3",
                "DATA_SIZES": "1000,10000,100000,1000000",
                "TARGET_ROW_COUNT": "10000000",
            }
        )
        state = {"indexed": False, "bench_step": 0}
        store = RunStore()

        code, body = handle_analyze_request(
            {"sql": SAMPLE_QUERIES["unindexed_filter"], "verify_fixes": True},
            settings,
            store,
            admin_conn_factory=lambda _: _PipelineConn(state),
            readonly_conn_factory=lambda _: _PipelineConn(state),
        )

        self.assertEqual(code, 200)
        self.assertEqual(body["prediction"]["verdict"], "Bomb")
        self.assertEqual(body["prediction"]["growth_class"], "linear")
        self.assertEqual(len(body["index_candidates"]), 1)
        self.assertEqual(body["index_candidates"][0]["name"], "idx_orders_status")

        verification = body["verifications"][0]
        self.assertTrue(verification["results_match"])
        self.assertTrue(verification["kept_recommended"])
        self.assertTrue(verification["index_dropped"])
        self.assertFalse(state["indexed"])

        # Run is tracked and retrievable
        get_code, fetched = handle_get_run(store, body["run_id"])
        self.assertEqual(get_code, 200)
        self.assertEqual(fetched["run_id"], body["run_id"])
        list_code, listing = handle_list_runs(store)
        self.assertEqual(list_code, 200)
        self.assertEqual(len(listing["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
