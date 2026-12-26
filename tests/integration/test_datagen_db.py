"""Integration tests for M1 (config) + M2 (db) + M3 (datagen)."""

from __future__ import annotations

from typing import Any
import unittest

from app.config import load_settings
from app.datagen import seed_database
from app.db import create_schema


class _FakeRecordingCursor:
    def __init__(self, conn: _FakeRecordingConnection) -> None:
        self._conn = conn

    def execute(self, query: str, params: Any = None) -> None:
        self._conn.statements.append(query)

    def executemany(self, query: str, seq_of_params: list[tuple[object, ...]]) -> None:
        self._conn.statements.append(query)
        self._conn.rows.setdefault(query, []).extend(seq_of_params)

    def fetchone(self) -> tuple[int]:
        return (1,)

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        pass


class _FakeRecordingConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.rows: dict[str, list[tuple[object, ...]]] = {}
        self.commits = 0
        self.rollbacks = 0

    def cursor(self) -> _FakeRecordingCursor:
        return _FakeRecordingCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        pass


class TestDatagenDbIntegration(unittest.TestCase):
    def test_create_and_seed_is_deterministic_and_fk_valid(self) -> None:
        settings = load_settings(overrides={"DB_SCHEMA": "ecom", "RANDOM_SEED": "123"})
        conn1 = _FakeRecordingConnection()
        conn2 = _FakeRecordingConnection()

        create_schema(conn1, settings)
        counts1 = seed_database(conn1, settings, order_count=100, batch_size=25)

        create_schema(conn2, settings)
        counts2 = seed_database(conn2, settings, order_count=100, batch_size=25)

        self.assertEqual(counts1, counts2)
        self.assertEqual(counts1.orders, 100)
        self.assertEqual(counts1.order_items, 200)
        self.assertEqual(conn1.rows, conn2.rows)

        # Verify ANALYZE ran on all three tables after seeding
        joined = "\n".join(conn1.statements)
        self.assertIn("ANALYZE ecom.customers;", joined)
        self.assertIn("ANALYZE ecom.orders;", joined)
        self.assertIn("ANALYZE ecom.order_items;", joined)

        # Verify FK integrity on captured rows
        cust_key = next(k for k in conn1.rows if "ecom.customers" in k)
        ord_key = next(k for k in conn1.rows if "ecom.orders" in k)
        item_key = next(k for k in conn1.rows if "ecom.order_items" in k)
        customer_ids = {r[0] for r in conn1.rows[cust_key]}
        order_ids = {r[0] for r in conn1.rows[ord_key]}
        self.assertTrue(all(r[1] in customer_ids for r in conn1.rows[ord_key]))
        self.assertTrue(all(r[1] in order_ids for r in conn1.rows[item_key]))
        self.assertEqual(conn1.rollbacks, 0)


if __name__ == "__main__":
    unittest.main()
