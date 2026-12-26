"""Unit tests for M1 (app.config)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from app.config import ConfigError, Settings, load_settings


class TestConfig(unittest.TestCase):
    def test_defaults_are_valid(self) -> None:
        settings = Settings()
        self.assertEqual(settings.db_port, 5432)
        self.assertEqual(settings.data_sizes, (1_000, 10_000, 100_000, 1_000_000))
        self.assertEqual(settings.benchmark_runs, 5)
        self.assertIn("qtb_readonly", settings.readonly_dsn)
        self.assertIn("qtb_admin", settings.admin_dsn)

    def test_loads_from_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "# comment\nDB_PORT=5544\nDATA_SIZES=100,1000,10000\nSAFE_THRESHOLD_MS=150\nTICKING_THRESHOLD_MS=1500\n",
                encoding="utf-8",
            )
            settings = load_settings(env_file=env_path)
            self.assertEqual(settings.db_port, 5544)
            self.assertEqual(settings.data_sizes, (100, 1_000, 10_000))
            self.assertEqual(settings.safe_threshold_ms, 150.0)
            self.assertEqual(settings.ticking_threshold_ms, 1_500.0)

    def test_rejects_bad_port(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"DB_PORT": "99999"})
        self.assertIn("DB_PORT", str(ctx.exception))

    def test_rejects_non_integer_port(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"DB_PORT": "abc"})
        self.assertIn("DB_PORT", str(ctx.exception))

    def test_rejects_same_readonly_and_admin_user(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"DB_READONLY_USER": "same", "DB_ADMIN_USER": "same"})
        self.assertIn("different roles", str(ctx.exception))

    def test_rejects_unsorted_data_sizes(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"DATA_SIZES": "10000,1000,100000"})
        self.assertIn("strictly ascending", str(ctx.exception))

    def test_rejects_inverted_thresholds(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"SAFE_THRESHOLD_MS": "500", "TICKING_THRESHOLD_MS": "200"})
        self.assertIn("TICKING_THRESHOLD_MS", str(ctx.exception))

    def test_rejects_missing_env_file(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(env_file=Path("does_not_exist_12345.env"))
        self.assertIn("not found", str(ctx.exception))

    def test_rejects_malformed_env_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("NOT_A_PAIR\n", encoding="utf-8")
            with self.assertRaises(ConfigError) as ctx:
                load_settings(env_file=env_path)
            self.assertIn("expected KEY=VALUE", str(ctx.exception))

    def test_rejects_same_data_and_results_schema(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_settings(overrides={"DB_SCHEMA": "public", "RESULTS_SCHEMA": "public"})
        self.assertIn("RESULTS_SCHEMA", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
