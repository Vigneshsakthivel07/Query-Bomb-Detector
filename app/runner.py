"""M5: Safe EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) benchmark runner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import json
import statistics

from app.config import Settings
from app.db import ConnectionLike
from app.guard import require_safe_select

SAMPLE_QUERIES: dict[str, str] = {
    "pk_lookup": "SELECT * FROM customers WHERE id = 42;",
    "unindexed_filter": "SELECT * FROM orders WHERE status = 'pending';",
    "unindexed_fk_join": (
        "SELECT o.id, o.total_amount, c.name "
        "FROM orders o JOIN customers c ON o.customer_id = c.id "
        "WHERE o.status = 'shipped';"
    ),
    "sort_limit": "SELECT id, total_amount FROM orders ORDER BY total_amount DESC LIMIT 20;",
    "correlated_subquery": (
        "SELECT o.id, o.total_amount "
        "FROM orders o "
        "WHERE o.total_amount > ("
        "SELECT AVG(o2.total_amount) FROM orders o2 WHERE o2.customer_id = o.customer_id"
        ");"
    ),
}


@dataclass(frozen=True)
class RunResult:
    """Benchmark outcome for one query at one dataset size."""

    sql: str
    row_count: int
    timings_ms: tuple[float, ...]
    median_ms: float | None
    plan_json: dict[str, Any] | None
    timed_out: bool = False
    error: str | None = None


def build_explain_sql(safe_sql: str) -> str:
    """Wrap validated SELECT SQL in EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)."""
    return f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {safe_sql}"


def parse_plan_payload(raw: Any) -> dict[str, Any]:
    """Normalize PostgreSQL JSON explain output into a single dict."""
    data = json.loads(raw) if isinstance(raw, str) else raw
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    if isinstance(data, dict):
        return data
    raise ValueError(f"Unexpected EXPLAIN JSON format: {type(data).__name__}.")


def extract_execution_time_ms(plan_doc: dict[str, Any]) -> float:
    """Extract Execution Time (ms) from a normalized EXPLAIN JSON document."""
    if "Execution Time" in plan_doc:
        return float(plan_doc["Execution Time"])
    raise ValueError("EXPLAIN JSON document is missing 'Execution Time'.")


def is_timeout_error(exc: Exception) -> bool:
    """Return True if an exception represents a PostgreSQL statement timeout."""
    if isinstance(exc, TimeoutError):
        return True
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate == "57014":
        return True
    msg = str(exc).lower()
    return "statement timeout" in msg or "query_canceled" in msg


def run_query_once(
    conn: ConnectionLike,
    safe_sql: str,
    timeout_ms: int,
) -> tuple[float, dict[str, Any]]:
    """Run one read-only, timeout-bounded EXPLAIN ANALYZE and roll back."""
    cur = conn.cursor()
    try:
        cur.execute("SET TRANSACTION READ ONLY;")
        cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)};")
        cur.execute(build_explain_sql(safe_sql))
        row = cur.fetchone()
        if not row:
            raise ValueError("EXPLAIN returned no rows.")
        plan_doc = parse_plan_payload(row[0])
        elapsed_ms = extract_execution_time_ms(plan_doc)
        return elapsed_ms, plan_doc
    finally:
        cur.close()
        conn.rollback()


def benchmark_query(
    conn: ConnectionLike,
    settings: Settings,
    sql: str,
    row_count: int = 0,
) -> RunResult:
    """Guard, run `settings.benchmark_runs` times, and return median timing + plan."""
    safe_sql = require_safe_select(sql)
    timings: list[float] = []
    plans: list[dict[str, Any]] = []

    for _ in range(settings.benchmark_runs):
        try:
            elapsed_ms, plan_doc = run_query_once(
                conn, safe_sql, settings.statement_timeout_ms
            )
        except Exception as exc:
            if is_timeout_error(exc):
                return RunResult(
                    sql=safe_sql,
                    row_count=row_count,
                    timings_ms=tuple(timings),
                    median_ms=None,
                    plan_json=plans[-1] if plans else None,
                    timed_out=True,
                    error=str(exc) or "Statement timed out.",
                )
            return RunResult(
                sql=safe_sql,
                row_count=row_count,
                timings_ms=tuple(timings),
                median_ms=None,
                plan_json=plans[-1] if plans else None,
                timed_out=False,
                error=str(exc),
            )
        timings.append(elapsed_ms)
        plans.append(plan_doc)

    median_ms = float(statistics.median(timings))
    # Pick the plan from the run closest to the median latency.
    rep_index = min(range(len(timings)), key=lambda i: abs(timings[i] - median_ms))
    return RunResult(
        sql=safe_sql,
        row_count=row_count,
        timings_ms=tuple(timings),
        median_ms=median_ms,
        plan_json=plans[rep_index],
    )
