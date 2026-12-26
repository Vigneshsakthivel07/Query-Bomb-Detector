"""M1: Typed, validated configuration loaded from environment / .env file."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
import os


class ConfigError(ValueError):
    """Raised when configuration values are missing or invalid."""


@dataclass(frozen=True)
class Settings:
    """Typed application settings for Query Time Bomb Detector."""

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "timebomb"
    db_schema: str = "public"
    results_schema: str = "results"

    db_readonly_user: str = "qtb_readonly"
    db_readonly_password: str = "readonly_pass"
    db_admin_user: str = "qtb_admin"
    db_admin_password: str = "admin_pass"

    data_sizes: tuple[int, ...] = (1_000, 10_000, 100_000, 1_000_000)
    random_seed: int = 42
    benchmark_runs: int = 5
    statement_timeout_ms: int = 5_000

    target_row_count: int = 10_000_000
    safe_threshold_ms: float = 200.0
    ticking_threshold_ms: float = 2_000.0
    min_r2_for_confident_fit: float = 0.80

    api_host: str = "127.0.0.1"
    api_port: int = 8000

    def __post_init__(self) -> None:
        errors: list[str] = []

        if not self.db_host.strip():
            errors.append("DB_HOST must not be empty.")
        if not (1 <= self.db_port <= 65535):
            errors.append(f"DB_PORT must be between 1 and 65535, got {self.db_port}.")
        if not self.db_name.strip():
            errors.append("DB_NAME must not be empty.")
        if not self.db_schema.strip():
            errors.append("DB_SCHEMA must not be empty.")
        if not self.results_schema.strip():
            errors.append("RESULTS_SCHEMA must not be empty.")
        if self.db_schema == self.results_schema:
            errors.append(
                "RESULTS_SCHEMA must be different from DB_SCHEMA so results stay separate."
            )

        if not self.db_readonly_user.strip():
            errors.append("DB_READONLY_USER must not be empty.")
        if not self.db_admin_user.strip():
            errors.append("DB_ADMIN_USER must not be empty.")
        if self.db_readonly_user == self.db_admin_user:
            errors.append(
                "DB_READONLY_USER and DB_ADMIN_USER must be different roles for safety."
            )

        if len(self.data_sizes) < 2:
            errors.append("DATA_SIZES must contain at least 2 positive integers.")
        elif any(size <= 0 for size in self.data_sizes):
            errors.append("All values in DATA_SIZES must be positive integers.")
        elif list(self.data_sizes) != sorted(self.data_sizes) or len(set(self.data_sizes)) != len(self.data_sizes):
            errors.append("DATA_SIZES must be strictly ascending without duplicates.")

        if self.benchmark_runs < 1:
            errors.append(f"BENCHMARK_RUNS must be >= 1, got {self.benchmark_runs}.")
        if self.statement_timeout_ms < 100:
            errors.append(
                f"STATEMENT_TIMEOUT_MS must be >= 100, got {self.statement_timeout_ms}."
            )
        if self.target_row_count <= 0:
            errors.append(f"TARGET_ROW_COUNT must be > 0, got {self.target_row_count}.")

        if self.safe_threshold_ms <= 0:
            errors.append(f"SAFE_THRESHOLD_MS must be > 0, got {self.safe_threshold_ms}.")
        if self.ticking_threshold_ms <= self.safe_threshold_ms:
            errors.append(
                "TICKING_THRESHOLD_MS must be greater than SAFE_THRESHOLD_MS "
                f"({self.ticking_threshold_ms} <= {self.safe_threshold_ms})."
            )
        if not (0.0 <= self.min_r2_for_confident_fit <= 1.0):
            errors.append(
                "MIN_R2_FOR_CONFIDENT_FIT must be between 0.0 and 1.0, "
                f"got {self.min_r2_for_confident_fit}."
            )

        if not self.api_host.strip():
            errors.append("API_HOST must not be empty.")
        if not (1 <= self.api_port <= 65535):
            errors.append(f"API_PORT must be between 1 and 65535, got {self.api_port}.")

        if errors:
            raise ConfigError("Invalid configuration:\n- " + "\n- ".join(errors))

    @property
    def readonly_dsn(self) -> str:
        """PostgreSQL DSN for the read-only execution role."""
        return (
            f"postgresql://{self.db_readonly_user}:{self.db_readonly_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def admin_dsn(self) -> str:
        """PostgreSQL DSN for the admin setup/index role."""
        return (
            f"postgresql://{self.db_admin_user}:{self.db_admin_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file without external dependencies."""
    if not path.exists():
        raise ConfigError(f"Settings file not found: {path}")

    values: dict[str, str] = {}
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigError(f"Invalid line {line_no} in {path}: expected KEY=VALUE.")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            raise ConfigError(f"Invalid line {line_no} in {path}: empty key.")
        values[key] = value
    return values


def _parse_int(raw: str, name: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}.") from exc


def _parse_float(raw: str, name: str) -> float:
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}.") from exc


def _parse_sizes(raw: str) -> tuple[int, ...]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ConfigError("DATA_SIZES must contain at least 2 positive integers.")
    return tuple(_parse_int(p, "DATA_SIZES") for p in parts)


def load_settings(
    env_file: str | Path | None = None,
    overrides: Mapping[str, str] | None = None,
) -> Settings:
    """Build validated Settings from an optional .env file, os.environ, and overrides."""
    merged: dict[str, str] = {}
    if env_file is not None:
        merged.update(parse_env_file(Path(env_file)))
    else:
        default_env = Path(".env")
        if default_env.exists():
            merged.update(parse_env_file(default_env))

    merged.update(os.environ)
    if overrides:
        merged.update(overrides)

    defaults = Settings()

    return Settings(
        db_host=merged.get("DB_HOST", defaults.db_host),
        db_port=_parse_int(merged["DB_PORT"], "DB_PORT") if "DB_PORT" in merged else defaults.db_port,
        db_name=merged.get("DB_NAME", defaults.db_name),
        db_schema=merged.get("DB_SCHEMA", defaults.db_schema),
        results_schema=merged.get("RESULTS_SCHEMA", defaults.results_schema),
        db_readonly_user=merged.get("DB_READONLY_USER", defaults.db_readonly_user),
        db_readonly_password=merged.get("DB_READONLY_PASSWORD", defaults.db_readonly_password),
        db_admin_user=merged.get("DB_ADMIN_USER", defaults.db_admin_user),
        db_admin_password=merged.get("DB_ADMIN_PASSWORD", defaults.db_admin_password),
        data_sizes=_parse_sizes(merged["DATA_SIZES"]) if "DATA_SIZES" in merged else defaults.data_sizes,
        random_seed=_parse_int(merged["RANDOM_SEED"], "RANDOM_SEED") if "RANDOM_SEED" in merged else defaults.random_seed,
        benchmark_runs=_parse_int(merged["BENCHMARK_RUNS"], "BENCHMARK_RUNS") if "BENCHMARK_RUNS" in merged else defaults.benchmark_runs,
        statement_timeout_ms=_parse_int(merged["STATEMENT_TIMEOUT_MS"], "STATEMENT_TIMEOUT_MS") if "STATEMENT_TIMEOUT_MS" in merged else defaults.statement_timeout_ms,
        target_row_count=_parse_int(merged["TARGET_ROW_COUNT"], "TARGET_ROW_COUNT") if "TARGET_ROW_COUNT" in merged else defaults.target_row_count,
        safe_threshold_ms=_parse_float(merged["SAFE_THRESHOLD_MS"], "SAFE_THRESHOLD_MS") if "SAFE_THRESHOLD_MS" in merged else defaults.safe_threshold_ms,
        ticking_threshold_ms=_parse_float(merged["TICKING_THRESHOLD_MS"], "TICKING_THRESHOLD_MS") if "TICKING_THRESHOLD_MS" in merged else defaults.ticking_threshold_ms,
        min_r2_for_confident_fit=_parse_float(merged["MIN_R2_FOR_CONFIDENT_FIT"], "MIN_R2_FOR_CONFIDENT_FIT") if "MIN_R2_FOR_CONFIDENT_FIT" in merged else defaults.min_r2_for_confident_fit,
        api_host=merged.get("API_HOST", defaults.api_host),
        api_port=_parse_int(merged["API_PORT"], "API_PORT") if "API_PORT" in merged else defaults.api_port,
    )
