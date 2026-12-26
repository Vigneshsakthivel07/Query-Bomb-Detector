"""Unit tests for M5 (app.runner)."""

from __future__ import annotations

import json
import unittest

from app.runner import (
    SAMPLE_QUERIES,
    build_explain_sql,
    extract_execution_time_ms,
    is_timeout_error,
    parse_plan_payload,
)


class _PgTimeoutError(Exception):
    sqlstate = "57014"


class TestRunnerHelpers(unittest.TestCase):
    def test_build_explain_sql(self) -> None:
        self.assertEqual(
            build_explain_sql("SELECT 1"),
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT 1",
        )

    def test_parse_and_extract_execution_time(self) -> None:
        raw = json.dumps([{"Plan": {"Node Type": "Seq Scan"}, "Execution Time": 12.34}])
        doc = parse_plan_payload(raw)
        self.assertEqual(extract_execution_time_ms(doc), 12.34)

    def test_extract_missing_execution_time_raises(self) -> None:
        with self.assertRaises(ValueError):
            extract_execution_time_ms({"Plan": {}})

    def test_is_timeout_error_variants(self) -> None:
        self.assertTrue(is_timeout_error(TimeoutError("too slow")))
        self.assertTrue(is_timeout_error(_PgTimeoutError("canceled")))
        self.assertTrue(is_timeout_error(RuntimeError("canceling statement due to statement timeout")))
        self.assertFalse(is_timeout_error(RuntimeError("syntax error")))

    def test_has_five_sample_queries(self) -> None:
        self.assertEqual(len(SAMPLE_QUERIES), 5)


if __name__ == "__main__":
    unittest.main()
