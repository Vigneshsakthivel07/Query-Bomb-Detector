"""Unit tests for M4 (app.guard)."""

from __future__ import annotations

import unittest

from app.guard import UnsafeQueryError, check_sql, require_safe_select


class TestGuard(unittest.TestCase):
    def test_accepts_simple_select(self) -> None:
        res = check_sql("SELECT id, email FROM customers WHERE id = 42;")
        self.assertTrue(res.allowed)
        self.assertEqual(res.normalized_sql, "SELECT id, email FROM customers WHERE id = 42")

    def test_accepts_cte_select(self) -> None:
        sql = "WITH top_orders AS (SELECT * FROM orders LIMIT 10) SELECT * FROM top_orders"
        self.assertTrue(check_sql(sql).allowed)

    def test_accepts_keywords_and_semicolon_inside_string_literal(self) -> None:
        sql = "SELECT * FROM orders WHERE status = 'DROP; DELETE FROM orders'"
        self.assertTrue(check_sql(sql).allowed)

    def test_rejects_empty_and_comment_only(self) -> None:
        self.assertFalse(check_sql("").allowed)
        self.assertFalse(check_sql("   -- just a comment").allowed)

    def test_rejects_delete_and_drop(self) -> None:
        self.assertFalse(check_sql("DELETE FROM orders WHERE id = 1").allowed)
        self.assertFalse(check_sql("DROP TABLE customers").allowed)

    def test_rejects_stacked_statements(self) -> None:
        res = check_sql("SELECT * FROM orders; DROP TABLE orders;")
        self.assertFalse(res.allowed)
        self.assertIn("Multiple", res.reason or "")

    def test_rejects_writable_cte(self) -> None:
        sql = "WITH gone AS (DELETE FROM orders RETURNING id) SELECT * FROM gone"
        self.assertFalse(check_sql(sql).allowed)

    def test_rejects_select_into_and_for_update(self) -> None:
        self.assertFalse(check_sql("SELECT * INTO new_tbl FROM orders").allowed)
        self.assertFalse(check_sql("SELECT * FROM orders FOR UPDATE").allowed)

    def test_rejects_side_effect_functions(self) -> None:
        self.assertFalse(check_sql("SELECT pg_sleep(10)").allowed)
        self.assertFalse(check_sql("SELECT set_config('work_mem', '1MB', false)").allowed)

    def test_require_safe_select_raises_on_reject(self) -> None:
        with self.assertRaises(UnsafeQueryError):
            require_safe_select("UPDATE orders SET status = 'cancelled'")


if __name__ == "__main__":
    unittest.main()
