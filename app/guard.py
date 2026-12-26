"""M4: SQL guard ensuring only a single read-only SELECT query passes."""

from __future__ import annotations

from dataclasses import dataclass
import re

FORBIDDEN_KEYWORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "TRUNCATE",
        "GRANT",
        "REVOKE",
        "COPY",
        "CALL",
        "DO",
        "EXECUTE",
        "PREPARE",
        "DEALLOCATE",
        "VACUUM",
        "ANALYZE",
        "REINDEX",
        "CLUSTER",
        "LOCK",
        "SET",
        "RESET",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "SAVEPOINT",
        "MERGE",
        "EXPLAIN",
        "SHOW",
        "LISTEN",
        "NOTIFY",
        "INTO",
    }
)

FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "PG_SLEEP",
        "PG_TERMINATE_BACKEND",
        "PG_CANCEL_BACKEND",
        "PG_READ_FILE",
        "PG_WRITE_FILE",
        "PG_LS_DIR",
        "LO_IMPORT",
        "LO_EXPORT",
        "DBLINK",
        "SET_CONFIG",
        "NEXTVAL",
        "SETVAL",
    }
)

_LOCKING_CLAUSE_RE = re.compile(
    r"\bFOR\s+(?:UPDATE|SHARE|NO\s+KEY\s+UPDATE|KEY\s+SHARE)\b", re.IGNORECASE
)
_WORD_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_FUNC_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


class UnsafeQueryError(ValueError):
    """Raised when submitted SQL fails the read-only SELECT guard."""


@dataclass(frozen=True)
class GuardResult:
    """Outcome of validating a submitted SQL string."""

    allowed: bool
    normalized_sql: str | None = None
    reason: str | None = None


def _strip_comments_and_strings(sql: str) -> str:
    """Remove SQL comments and replace single-quoted string literals with spaces."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        # Line comment: -- ... \n
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # Block comment: /* ... */
        if ch == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                raise UnsafeQueryError("Unterminated block comment in SQL.")
            i = end + 2
            out.append(" ")
            continue

        # Single-quoted string literal (handles escaped '' quotes)
        if ch == "'":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise UnsafeQueryError("Unterminated string literal in SQL.")
            out.append("''")
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def check_sql(sql: str) -> GuardResult:
    """Validate that `sql` is a single read-only SELECT (or read-only WITH...SELECT)."""
    if not isinstance(sql, str) or not sql.strip():
        return GuardResult(allowed=False, reason="Query must not be empty.")

    try:
        sanitized = _strip_comments_and_strings(sql).strip()
    except UnsafeQueryError as exc:
        return GuardResult(allowed=False, reason=str(exc))

    if not sanitized:
        return GuardResult(allowed=False, reason="Query contains no SQL statement.")

    # Reject stacked statements (allow only a single optional trailing semicolon).
    without_trailing = sanitized[:-1].rstrip() if sanitized.endswith(";") else sanitized
    if ";" in without_trailing:
        return GuardResult(
            allowed=False,
            reason="Multiple (stacked) SQL statements are not allowed.",
        )

    words = [w.upper() for w in _WORD_RE.findall(without_trailing)]
    if not words:
        return GuardResult(allowed=False, reason="Query contains no recognizable SQL.")

    first = words[0]
    if first not in ("SELECT", "WITH"):
        return GuardResult(
            allowed=False,
            reason=f"Only SELECT queries are allowed (got {first}).",
        )
    if first == "WITH" and "SELECT" not in words:
        return GuardResult(
            allowed=False,
            reason="CTE queries must execute a SELECT statement.",
        )

    for word in words:
        if word in FORBIDDEN_KEYWORDS:
            return GuardResult(
                allowed=False,
                reason=f"Forbidden SQL keyword detected: {word}.",
            )

    if _LOCKING_CLAUSE_RE.search(without_trailing):
        return GuardResult(
            allowed=False,
            reason="Row-locking clauses (FOR UPDATE/SHARE) are not allowed.",
        )

    for match in _FUNC_CALL_RE.finditer(without_trailing):
        func_name = match.group(1).upper()
        if func_name in FORBIDDEN_FUNCTIONS:
            return GuardResult(
                allowed=False,
                reason=f"Forbidden function detected: {func_name}.",
            )

    normalized = sql.strip().rstrip(";").strip()
    return GuardResult(allowed=True, normalized_sql=normalized)


def require_safe_select(sql: str) -> str:
    """Return normalized SQL if safe, otherwise raise UnsafeQueryError."""
    result = check_sql(sql)
    if not result.allowed or result.normalized_sql is None:
        raise UnsafeQueryError(result.reason or "Rejected by SQL guard.")
    return result.normalized_sql
