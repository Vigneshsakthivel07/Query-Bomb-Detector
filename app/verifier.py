"""M9: Index before/after verifier with result-equivalence check and cleanup."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Sequence

from app.advisor import IndexCandidate
from app.config import Settings
from app.db import ConnectionLike, validate_identifier
from app.guard import require_safe_select
from app.runner import benchmark_query


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of testing one candidate index against a query."""

    candidate_name: str
    create_sql: str
    drop_sql: str
    before_ms: float | None
    after_ms: float | None
    improvement_pct: float | None
    results_match: bool
    kept_recommended: bool
    index_dropped: bool
    reason: str


def _normalize_row(row: Sequence[Any]) -> tuple[str, ...]:
    """Convert a DB row to a hashable tuple for order-independent comparison."""
    return tuple(repr(v) for v in row)


def results_equal(
    before_rows: Sequence[Sequence[Any]],
    after_rows: Sequence[Sequence[Any]],
) -> bool:
    """Return True if two query result sets contain the same rows (multiset equality)."""
    return Counter(_normalize_row(r) for r in before_rows) == Counter(
        _normalize_row(r) for r in after_rows
    )


def compute_improvement_pct(before_ms: float | None, after_ms: float | None) -> float | None:
    """Compute percentage latency reduction from before_ms to after_ms."""
    if before_ms is None or after_ms is None or before_ms <= 0:
        return None
    return round(((before_ms - after_ms) / before_ms) * 100.0, 2)


def _fetch_rows_readonly(
    conn: ConnectionLike,
    safe_sql: str,
    timeout_ms: int,
) -> list[Any]:
    cur = conn.cursor()
    try:
        cur.execute("SET TRANSACTION READ ONLY;")
        cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)};")
        cur.execute(safe_sql)
        return cur.fetchall()
    finally:
        cur.close()
        conn.rollback()


def _exec_admin_ddl(conn: ConnectionLike, sql: str) -> None:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def verify_index_candidate(
    admin_conn: ConnectionLike,
    readonly_conn: ConnectionLike,
    settings: Settings,
    sql: str,
    candidate: IndexCandidate,
    *,
    row_count: int = 0,
    min_improvement_pct: float = 10.0,
    check_results: bool = True,
) -> VerificationResult:
    """Benchmark before/after creating a test index, verify identical results, then drop it."""
    safe_sql = require_safe_select(sql)
    safe_schema = validate_identifier(candidate.schema, "DB_SCHEMA")
    safe_table = validate_identifier(candidate.table, "table")

    before_run = benchmark_query(readonly_conn, settings, safe_sql, row_count=row_count)
    before_rows = (
        _fetch_rows_readonly(readonly_conn, safe_sql, settings.statement_timeout_ms)
        if check_results
        else []
    )

    index_created = False
    index_dropped = False
    after_ms: float | None = None
    match = True

    try:
        _exec_admin_ddl(admin_conn, candidate.create_sql)
        index_created = True
        _exec_admin_ddl(admin_conn, f"ANALYZE {safe_schema}.{safe_table};")

        after_run = benchmark_query(readonly_conn, settings, safe_sql, row_count=row_count)
        after_ms = after_run.median_ms
        if check_results:
            after_rows = _fetch_rows_readonly(
                readonly_conn, safe_sql, settings.statement_timeout_ms
            )
            match = results_equal(before_rows, after_rows)
    finally:
        if index_created:
            _exec_admin_ddl(admin_conn, candidate.drop_sql)
            index_dropped = True

    before_ms = before_run.median_ms
    improvement_pct = compute_improvement_pct(before_ms, after_ms)

    if not match:
        kept = False
        reason = "Query results differed after adding the index."
    elif improvement_pct is None:
        kept = False
        reason = "Could not measure both before and after median timings."
    elif improvement_pct >= min_improvement_pct:
        kept = True
        reason = (
            f"Index reduced median latency by {improvement_pct:.1f}% "
            f"({before_ms:.2f} ms -> {after_ms:.2f} ms)."
        )
    else:
        kept = False
        reason = (
            f"Improvement ({improvement_pct:.1f}%) below minimum threshold "
            f"({min_improvement_pct:.1f}%)."
        )

    return VerificationResult(
        candidate_name=candidate.name,
        create_sql=candidate.create_sql,
        drop_sql=candidate.drop_sql,
        before_ms=before_ms,
        after_ms=after_ms,
        improvement_pct=improvement_pct,
        results_match=match,
        kept_recommended=kept,
        index_dropped=index_dropped,
        reason=reason,
    )
