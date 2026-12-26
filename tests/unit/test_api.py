"""Unit tests for M10 (app.api)."""

from __future__ import annotations

import unittest

from app.api import (
    RunStore,
    handle_analyze_request,
    handle_get_run,
    handle_health,
    handle_list_runs,
    handle_samples,
)
from app.config import Settings
from app.db import DatabaseError


class TestApiHandlers(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings()
        self.store = RunStore()

    def test_health_and_samples(self) -> None:
        code, body = handle_health()
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "ok")

        code, body = handle_samples()
        self.assertEqual(code, 200)
        self.assertEqual(len(body["samples"]), 5)

    def test_invalid_payloads_return_400(self) -> None:
        code, _ = handle_analyze_request({}, self.settings, self.store)
        self.assertEqual(code, 400)

        code, body = handle_analyze_request(
            {"sql": "DROP TABLE orders;"}, self.settings, self.store
        )
        self.assertEqual(code, 400)
        self.assertIn("Only SELECT", body["error"])

        code, _ = handle_analyze_request(
            {"sql": "SELECT 1", "sizes": [-10]}, self.settings, self.store
        )
        self.assertEqual(code, 400)

    def test_missing_run_returns_404(self) -> None:
        code, _ = handle_get_run(self.store, "nonexistent")
        self.assertEqual(code, 404)
        code, body = handle_list_runs(self.store)
        self.assertEqual(code, 200)
        self.assertEqual(body["runs"], [])

    def test_db_unavailable_returns_503(self) -> None:
        def fail_connect(_: Settings) -> None:
            raise DatabaseError("no postgres")

        code, body = handle_analyze_request(
            {"sql": "SELECT * FROM orders"},
            self.settings,
            self.store,
            admin_conn_factory=fail_connect,  # type: ignore[arg-type]
        )
        self.assertEqual(code, 503)
        self.assertIn("unavailable", body["error"].lower())


if __name__ == "__main__":
    unittest.main()
