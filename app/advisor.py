"""M8: Index candidate advisor with duplicate-index suppression."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
import re

from app.analyzer import AnalysisResult, Finding
from app.db import ConnectionLike, validate_identifier

SCHEMA_COLUMNS: dict[str, frozenset[str]] = {
    "customers": frozenset({"id", "name", "email", "country", "created_at"}),
    "orders": frozenset({"id", "customer_id", "status", "total_amount", "created_at"}),
    "order_items": frozenset({"id", "order_id", "product_id", "quantity", "unit_price"}),
}

DEFAULT_EXISTING_INDEXES: tuple[ExistingIndex, ...] = ()

_INDEX_COLS_RE = re.compile(r"\(([^)]+)\)")


@dataclass(frozen=True)
class ExistingIndex:
    """Representation of an index already present in PostgreSQL."""

    name: str
    table: str
    columns: tuple[str, ...]


@dataclass(frozen=True)
class IndexCandidate:
    """A suggested B-tree index along with safe CREATE and DROP DDL."""

    name: str
    schema: str
    table: str
    columns: tuple[str, ...]
    create_sql: str
    drop_sql: str
    reason: str


def _default_pk_indexes() -> list[ExistingIndex]:
    return [
        ExistingIndex(name="customers_pkey", table="customers", columns=("id",)),
        ExistingIndex(name="orders_pkey", table="orders", columns=("id",)),
        ExistingIndex(name="order_items_pkey", table="order_items", columns=("id",)),
    ]


def parse_indexdef_columns(indexdef: str) -> tuple[str, ...]:
    """Extract ordered column names from a PostgreSQL pg_indexes.indexdef string."""
    match = _INDEX_COLS_RE.search(indexdef)
    if not match:
        return ()
    cols: list[str] = []
    for raw in match.group(1).split(","):
        token = raw.strip().split()[0].strip('"')
        if token:
            cols.append(token)
    return tuple(cols)


def fetch_existing_indexes(
    conn: ConnectionLike,
    schema: str = "public",
) -> list[ExistingIndex]:
    """Query pg_indexes for existing indexes in the given schema."""
    safe_schema = validate_identifier(schema, "DB_SCHEMA")
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT indexname, tablename, indexdef "
            "FROM pg_indexes WHERE schemaname = %s;",
            (safe_schema,),
        )
        rows = cur.fetchall()
    finally:
        cur.close()

    indexes: list[ExistingIndex] = []
    for name, table, indexdef in rows:
        cols = parse_indexdef_columns(str(indexdef))
        if cols:
            indexes.append(ExistingIndex(name=str(name), table=str(table), columns=cols))
    return indexes


def _is_covered_by(
    table: str,
    columns: tuple[str, ...],
    existing: Sequence[ExistingIndex],
) -> bool:
    """Return True if an existing index on `table` already has `columns` as a prefix."""
    for idx in existing:
        if idx.table != table:
            continue
        if len(idx.columns) >= len(columns) and idx.columns[: len(columns)] == columns:
            return True
    return False


def _make_index_name(table: str, columns: tuple[str, ...]) -> str:
    raw = f"idx_{table}_{'_'.join(columns)}"
    return raw[:63]


def _filter_valid_columns(table: str, columns: Sequence[str]) -> tuple[str, ...]:
    allowed = SCHEMA_COLUMNS.get(table)
    valid: list[str] = []
    for col in columns:
        col_clean = col.strip()
        if not col_clean:
            continue
        if allowed is not None and col_clean not in allowed:
            continue
        if col_clean not in valid:
            valid.append(col_clean)
    return tuple(valid)


def suggest_indexes(
    findings_or_analysis: Sequence[Finding] | AnalysisResult,
    *,
    schema: str = "public",
    existing_indexes: Sequence[ExistingIndex] = (),
) -> list[IndexCandidate]:
    """Convert analyzer findings into non-duplicate B-tree index candidates."""
    safe_schema = validate_identifier(schema, "DB_SCHEMA")
    findings = (
        findings_or_analysis.findings
        if isinstance(findings_or_analysis, AnalysisResult)
        else findings_or_analysis
    )

    known: list[ExistingIndex] = [*_default_pk_indexes(), *existing_indexes]
    seen_candidates: list[ExistingIndex] = list(known)
    candidates: list[IndexCandidate] = []

    for finding in findings:
        if finding.kind not in ("seq_scan", "costly_sort"):
            continue
        if not finding.table:
            continue
        table = validate_identifier(finding.table, "table")
        cols = _filter_valid_columns(table, finding.columns)
        if not cols:
            continue

        for col in cols:
            validate_identifier(col, "column")

        if _is_covered_by(table, cols, seen_candidates):
            continue

        idx_name = validate_identifier(_make_index_name(table, cols), "index")
        col_list = ", ".join(cols)
        candidate = IndexCandidate(
            name=idx_name,
            schema=safe_schema,
            table=table,
            columns=cols,
            create_sql=f"CREATE INDEX IF NOT EXISTS {idx_name} ON {safe_schema}.{table} ({col_list});",
            drop_sql=f"DROP INDEX IF EXISTS {safe_schema}.{idx_name};",
            reason=f"Addresses {finding.kind}: {finding.message}",
        )
        candidates.append(candidate)
        seen_candidates.append(ExistingIndex(name=idx_name, table=table, columns=cols))

    return candidates
