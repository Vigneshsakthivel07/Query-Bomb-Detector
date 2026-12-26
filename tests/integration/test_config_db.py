"""Integration tests for M1 (config) + M2 (db)."""

from __future__ import annotations

from typing import Any
import unittest

from app.config import load_settings
from app.db import create_schema, reset_schema, truncate_data, verify_connection


class _FakeCursor:
    def __init__(self, log: list[str]) -> None:
        self._log = log
        self._last_sql = ""

    def execute(self, query: str, params: Any = None) -> None:
        self._last_sql = query
        self._log.append(query)

    def fetchone(self) -> tuple[int]:
        return (1,) if self._last_sql.strip().upper().startswith("SELECT 1") else (0,)

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        pass


class _FakeConnection:
    def __init__(self) -> None:
        self.executed: list[str] = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.executed)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        pass


class TestConfigDbIntegration(unittest.TestCase):
    def test_create_reset_repeat_with_custom_schemas(self) -> None:
        settings = load_settings(
            overrides={
                "DB_SCHEMA": "shop_data",
                "RESULTS_SCHEMA": "shop_results",
                "DB_READONLY_USER": "shop_ro",
                "DB_ADMIN_USER": "shop_admin",
            }
        )
        conn = _FakeConnection()

        self.assertTrue(verify_connection(conn))

        create_schema(conn, settings)
        reset_schema(conn, settings)
        reset_schema(conn, settings)
        truncate_data(conn, settings)

        joined = "\n".join(conn.executed)
        self.assertIn("CREATE TABLE IF NOT EXISTS shop_data.customers", joined)
        self.assertIn("CREATE TABLE IF NOT EXISTS shop_results.query_runs", joined)
        self.assertIn("GRANT SELECT ON ALL TABLES IN SCHEMA shop_data TO shop_ro", joined)
        self.assertIn("DROP TABLE IF EXISTS shop_data.order_items CASCADE;", joined)
        self.assertEqual(conn.commits, 4)
        self.assertEqual(conn.rollbacks, 0)


if __name__ == "__main__":
    unittest.main()
