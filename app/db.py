"""M2: Database connections, fixed e-commerce schema, and safe reset helpers."""

from __future__ import annotations

from typing import Any, Protocol
import re

from app.config import Settings

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

ECOMMERCE_TABLES: tuple[str, ...] = ("customers", "orders", "order_items")


class DatabaseError(RuntimeError):
    """Raised when schema validation, connection, or DDL execution fails."""


class CursorLike(Protocol):
    """Minimal DBAPI-2 cursor interface."""

    def execute(self, query: str, params: Any = None) -> Any: ...
    def fetchone(self) -> Any: ...
    def fetchall(self) -> list[Any]: ...
    def close(self) -> None: ...


class ConnectionLike(Protocol):
    """Minimal DBAPI-2 connection interface."""

    def cursor(self) -> CursorLike: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


def validate_identifier(name: str, label: str = "identifier") -> str:
    """Validate a PostgreSQL identifier to prevent SQL injection in DDL."""
    if not _IDENT_RE.match(name):
        raise DatabaseError(
            f"Invalid {label} {name!r}: must match ^[A-Za-z_][A-Za-z0-9_]*$."
        )
    return name


def build_create_schema_sql(settings: Settings) -> list[str]:
    """Return ordered DDL statements to create data tables, results table, and grants."""
    data_schema = validate_identifier(settings.db_schema, "DB_SCHEMA")
    results_schema = validate_identifier(settings.results_schema, "RESULTS_SCHEMA")
    ro_user = validate_identifier(settings.db_readonly_user, "DB_READONLY_USER")

    return [
        f"CREATE SCHEMA IF NOT EXISTS {data_schema};",
        f"CREATE SCHEMA IF NOT EXISTS {results_schema};",
        f"""
        CREATE TABLE IF NOT EXISTS {data_schema}.customers (
            id BIGINT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            country TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        );
        """.strip(),
        f"""
        CREATE TABLE IF NOT EXISTS {data_schema}.orders (
            id BIGINT PRIMARY KEY,
            customer_id BIGINT NOT NULL REFERENCES {data_schema}.customers(id),
            status TEXT NOT NULL,
            total_amount NUMERIC(12, 2) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL
        );
        """.strip(),
        f"""
        CREATE TABLE IF NOT EXISTS {data_schema}.order_items (
            id BIGINT PRIMARY KEY,
            order_id BIGINT NOT NULL REFERENCES {data_schema}.orders(id),
            product_id BIGINT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price NUMERIC(10, 2) NOT NULL
        );
        """.strip(),
        f"""
        CREATE TABLE IF NOT EXISTS {results_schema}.query_runs (
            id BIGSERIAL PRIMARY KEY,
            sql_text TEXT NOT NULL,
            verdict TEXT NOT NULL,
            growth_slope DOUBLE PRECISION,
            r_squared DOUBLE PRECISION,
            predicted_10m_ms DOUBLE PRECISION,
            timings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            findings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            index_suggestion TEXT,
            verified_before_ms DOUBLE PRECISION,
            verified_after_ms DOUBLE PRECISION,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """.strip(),
        # Ensure read-only role can only SELECT from the e-commerce schema.
        f"GRANT USAGE ON SCHEMA {data_schema} TO {ro_user};",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {data_schema} TO {ro_user};",
        f"REVOKE ALL ON SCHEMA {results_schema} FROM {ro_user};",
        f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA {data_schema} FROM {ro_user};",
    ]


def build_reset_schema_sql(settings: Settings) -> list[str]:
    """Return ordered DDL statements to drop and recreate the e-commerce tables cleanly."""
    data_schema = validate_identifier(settings.db_schema, "DB_SCHEMA")
    return [
        f"DROP TABLE IF EXISTS {data_schema}.order_items CASCADE;",
        f"DROP TABLE IF EXISTS {data_schema}.orders CASCADE;",
        f"DROP TABLE IF EXISTS {data_schema}.customers CASCADE;",
        *build_create_schema_sql(settings),
    ]


def build_truncate_data_sql(settings: Settings) -> str:
    """Return SQL to clear all seeded rows while preserving table definitions."""
    data_schema = validate_identifier(settings.db_schema, "DB_SCHEMA")
    return (
        f"TRUNCATE TABLE {data_schema}.order_items, "
        f"{data_schema}.orders, {data_schema}.customers RESTART IDENTITY CASCADE;"
    )


def _import_psycopg() -> Any:
    """Import psycopg lazily so unit tests work without a DB driver installed."""
    try:
        import psycopg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise DatabaseError(
            "psycopg is not installed. Run: pip install 'psycopg[binary]'"
        ) from exc
    return psycopg


def connect_admin(settings: Settings) -> ConnectionLike:
    """Open an admin connection for schema setup, data seeding, and index tests."""
    psycopg = _import_psycopg()
    return psycopg.connect(settings.admin_dsn, autocommit=False)


def connect_readonly(settings: Settings) -> ConnectionLike:
    """Open a read-only connection configured with statement_timeout for user SQL."""
    psycopg = _import_psycopg()
    conn = psycopg.connect(settings.readonly_dsn, autocommit=False)
    cur = conn.cursor()
    try:
        cur.execute("SET default_transaction_read_only = on;")
        cur.execute(f"SET statement_timeout = {int(settings.statement_timeout_ms)};")
        conn.commit()
    finally:
        cur.close()
    return conn


def _run_statements(conn: ConnectionLike, statements: list[str]) -> None:
    cur = conn.cursor()
    try:
        for stmt in statements:
            cur.execute(stmt)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def create_schema(conn: ConnectionLike, settings: Settings) -> None:
    """Create the e-commerce schema, results schema, and read-only grants."""
    _run_statements(conn, build_create_schema_sql(settings))


def reset_schema(conn: ConnectionLike, settings: Settings) -> None:
    """Drop and recreate the e-commerce tables repeatedly with idempotent DDL."""
    _run_statements(conn, build_reset_schema_sql(settings))


def truncate_data(conn: ConnectionLike, settings: Settings) -> None:
    """Clear all rows in customers, orders, and order_items."""
    _run_statements(conn, [build_truncate_data_sql(settings)])


def verify_connection(conn: ConnectionLike) -> bool:
    """Run a lightweight health check query against a connection."""
    cur = conn.cursor()
    try:
        cur.execute("SELECT 1;")
        row = cur.fetchone()
        return row is not None and row[0] == 1
    finally:
        cur.close()
