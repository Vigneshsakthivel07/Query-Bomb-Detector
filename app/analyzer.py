"""M6: PostgreSQL EXPLAIN JSON plan analyzer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import re

_FILTER_COL_RE = re.compile(
    r"(?:\b[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|<>|!=|<=|>=|<|>|ILIKE|LIKE|IN\b)",
    re.IGNORECASE,
)
_SORT_KEY_RE = re.compile(
    r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)"
)


@dataclass(frozen=True)
class Finding:
    """One performance risk detected inside an EXPLAIN JSON plan."""

    kind: str  # "seq_scan" | "costly_sort" | "bad_row_estimate" | "nested_loop_risk"
    severity: str  # "high" | "medium" | "low"
    message: str
    table: str | None = None
    columns: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AnalysisResult:
    """Summary of findings and buffer metrics for a single EXPLAIN plan."""

    findings: tuple[Finding, ...]
    node_count: int
    total_cost: float
    shared_hit_blocks: int
    shared_read_blocks: int
    temp_read_blocks: int
    temp_written_blocks: int


def _extract_filter_columns(expr: str) -> tuple[str, ...]:
    seen: list[str] = []
    for match in _FILTER_COL_RE.finditer(expr):
        col = match.group(1)
        if col.upper() in {"AND", "OR", "NOT", "NULL", "TRUE", "FALSE", "ANY", "ALL"}:
            continue
        if col not in seen:
            seen.append(col)
    return tuple(seen)


def _extract_sort_columns(sort_keys: list[str]) -> tuple[str, ...]:
    cols: list[str] = []
    for key in sort_keys:
        m = _SORT_KEY_RE.match(str(key))
        if m:
            col = m.group(1)
            if col not in cols:
                cols.append(col)
    return tuple(cols)


def _walk_plan(
    node: dict[str, Any],
    findings: list[Finding],
    stats: dict[str, int],
    *,
    seq_scan_row_threshold: int,
    sort_row_threshold: int,
    sort_cost_threshold: float,
    bad_estimate_ratio: float,
    nested_loop_threshold: int,
    inside_nested_loop_inner: bool = False,
) -> None:
    stats["node_count"] += 1
    stats["shared_hit"] += int(node.get("Shared Hit Blocks", 0) or 0)
    stats["shared_read"] += int(node.get("Shared Read Blocks", 0) or 0)
    stats["temp_read"] += int(node.get("Temp Read Blocks", 0) or 0)
    stats["temp_written"] += int(node.get("Temp Written Blocks", 0) or 0)

    node_type = str(node.get("Node Type", ""))
    relation = node.get("Relation Name")
    table = str(relation) if relation else None
    plan_rows = float(node.get("Plan Rows", 0) or 0)
    actual_rows = float(node.get("Actual Rows", 0) or 0)
    actual_loops = max(1, int(node.get("Actual Loops", 1) or 1))
    rows_removed = int(node.get("Rows Removed by Filter", 0) or 0)
    total_cost = float(node.get("Total Cost", 0.0) or 0.0)
    scanned_rows = actual_rows + rows_removed

    # 1. Large sequential scan
    if node_type == "Seq Scan" and (
        scanned_rows >= seq_scan_row_threshold
        or (inside_nested_loop_inner and actual_loops > 1)
    ):
        filter_expr = str(node.get("Filter", ""))
        cols = _extract_filter_columns(filter_expr) if filter_expr else ()
        severity = "high" if (inside_nested_loop_inner or scanned_rows >= seq_scan_row_threshold * 10) else "medium"
        findings.append(
            Finding(
                kind="seq_scan",
                severity=severity,
                message=(
                    f"Sequential scan on {table or 'table'} processed "
                    f"{int(scanned_rows)} rows/loop across {actual_loops} loop(s)."
                ),
                table=table,
                columns=cols,
                details={
                    "actual_rows": actual_rows,
                    "rows_removed_by_filter": rows_removed,
                    "actual_loops": actual_loops,
                    "filter": filter_expr or None,
                },
            )
        )

    # 2. Costly or disk-spilling sort
    if node_type == "Sort":
        sort_method = str(node.get("Sort Method", ""))
        sort_keys = node.get("Sort Key") or []
        is_external = "external" in sort_method.lower()
        if is_external or actual_rows >= sort_row_threshold or total_cost >= sort_cost_threshold:
            cols = _extract_sort_columns(list(sort_keys))
            severity = "high" if is_external else "medium"
            findings.append(
                Finding(
                    kind="costly_sort",
                    severity=severity,
                    message=(
                        f"Costly sort ({sort_method or 'unknown method'}) on "
                        f"{int(actual_rows)} rows (cost {total_cost:.1f})."
                    ),
                    table=table,
                    columns=cols,
                    details={
                        "sort_method": sort_method or None,
                        "sort_keys": list(sort_keys),
                        "actual_rows": actual_rows,
                        "total_cost": total_cost,
                        "external_spill": is_external,
                    },
                )
            )

    # 3. Bad row estimate (planner misestimation)
    if plan_rows > 0 and actual_rows > 0:
        ratio = max(actual_rows / plan_rows, plan_rows / actual_rows)
        if ratio >= bad_estimate_ratio:
            findings.append(
                Finding(
                    kind="bad_row_estimate",
                    severity="high" if ratio >= bad_estimate_ratio * 5 else "medium",
                    message=(
                        f"Bad row estimate on {node_type}"
                        f"{f' ({table})' if table else ''}: "
                        f"planned {int(plan_rows)}, actual {int(actual_rows)} ({ratio:.1f}x off)."
                    ),
                    table=table,
                    details={
                        "node_type": node_type,
                        "plan_rows": plan_rows,
                        "actual_rows": actual_rows,
                        "ratio": round(ratio, 2),
                    },
                )
            )

    # 4. Large nested loop join
    if node_type == "Nested Loop" and actual_rows >= nested_loop_threshold:
        findings.append(
            Finding(
                kind="nested_loop_risk",
                severity="high",
                message=f"Nested Loop produced {int(actual_rows)} rows (quadratic growth risk).",
                details={"actual_rows": actual_rows, "total_cost": total_cost},
            )
        )

    children = node.get("Plans") or []
    for idx, child in enumerate(children):
        if isinstance(child, dict):
            child_inner = node_type == "Nested Loop" and idx > 0
            _walk_plan(
                child,
                findings,
                stats,
                seq_scan_row_threshold=seq_scan_row_threshold,
                sort_row_threshold=sort_row_threshold,
                sort_cost_threshold=sort_cost_threshold,
                bad_estimate_ratio=bad_estimate_ratio,
                nested_loop_threshold=nested_loop_threshold,
                inside_nested_loop_inner=inside_nested_loop_inner or child_inner,
            )


def analyze_plan(
    plan_doc: dict[str, Any],
    *,
    seq_scan_row_threshold: int = 1_000,
    sort_row_threshold: int = 5_000,
    sort_cost_threshold: float = 1_000.0,
    bad_estimate_ratio: float = 10.0,
    nested_loop_threshold: int = 5_000,
) -> AnalysisResult:
    """Analyze a normalized PostgreSQL EXPLAIN JSON document for scaling risks."""
    root = plan_doc.get("Plan")
    if not isinstance(root, dict):
        raise ValueError("EXPLAIN JSON document is missing root 'Plan' object.")

    findings: list[Finding] = []
    stats = {
        "node_count": 0,
        "shared_hit": 0,
        "shared_read": 0,
        "temp_read": 0,
        "temp_written": 0,
    }
    _walk_plan(
        root,
        findings,
        stats,
        seq_scan_row_threshold=seq_scan_row_threshold,
        sort_row_threshold=sort_row_threshold,
        sort_cost_threshold=sort_cost_threshold,
        bad_estimate_ratio=bad_estimate_ratio,
        nested_loop_threshold=nested_loop_threshold,
    )
    return AnalysisResult(
        findings=tuple(findings),
        node_count=stats["node_count"],
        total_cost=float(root.get("Total Cost", 0.0) or 0.0),
        shared_hit_blocks=stats["shared_hit"],
        shared_read_blocks=stats["shared_read"],
        temp_read_blocks=stats["temp_read"],
        temp_written_blocks=stats["temp_written"],
    )
