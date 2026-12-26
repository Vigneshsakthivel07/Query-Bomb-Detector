"""Unit tests for M2 (app.db)."""

from __future__ import annotations

import unittest

from app.config import Settings
from app.db import (
    DatabaseError,
    build_create_schema_sql,
    build_reset_schema_sql,
    build_truncate_data_sql,
    validate_identifier,
)


class TestDbSqlBuilders(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings()

    def test_validate_identifier_accepts_safe_names(self) -> None:
        self.assertEqual(validate_identifier("public"), "public")
        self.assertEqual(validate_identifier("qtb_readonly"), "qtb_readonly")

    def test_validate_identifier_rejects_unsafe_names(self) -> None:
        for bad in ("public; DROP TABLE x;", "1bad", "bad-name", ""):
            with self.assertRaises(DatabaseError):
                validate_identifier(bad)

    def test_create_schema_sql_contains_all_tables_and_grants(self) -> None:
        joined = "\n".join(build_create_schema_sql(self.settings))
        self.assertIn("CREATE TABLE IF NOT EXISTS public.customers", joined)
        self.assertIn("CREATE TABLE IF NOT EXISTS public.orders", joined)
        self.assertIn("CREATE TABLE IF NOT EXISTS public.order_items", joined)
        self.assertIn("CREATE TABLE IF NOT EXISTS results.query_runs", joined)
        self.assertIn("GRANT SELECT ON ALL TABLES IN SCHEMA public TO qtb_readonly", joined)
        self.assertIn("REVOKE ALL ON SCHEMA results FROM qtb_readonly", joined)

    def test_reset_schema_drops_in_fk_safe_order_then_recreates(self) -> None:
        stmts = build_reset_schema_sql(self.settings)
        self.assertIn("order_items", stmts[0])
        self.assertIn("orders", stmts[1])
        self.assertIn("customers", stmts[2])
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS public.customers" in s for s in stmts))

    def test_truncate_sql_targets_data_schema(self) -> None:
        sql = build_truncate_data_sql(self.settings)
        self.assertIn("TRUNCATE TABLE public.order_items, public.orders, public.customers", sql)


if __name__ == "__main__":
    unittest.main()
