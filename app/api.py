"""M10: Pipeline orchestrator and FastAPI HTTP service."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Callable
import uuid

from app.advisor import fetch_existing_indexes, suggest_indexes
from app.analyzer import AnalysisResult, analyze_plan
from app.config import Settings, load_settings
from app.datagen import seed_database
from app.db import ConnectionLike, DatabaseError, connect_admin, connect_readonly
from app.guard import UnsafeQueryError, require_safe_select
from app.predictor import predict_from_runs
from app.runner import SAMPLE_QUERIES, RunResult, benchmark_query
from app.verifier import VerificationResult, verify_index_candidate


class RunStore:
    """Thread-safe-enough in-memory store for tracking recent analysis runs."""

    def __init__(self) -> None:
        self._runs: dict[str, dict[str, Any]] = {}

    def save(self, record: dict[str, Any]) -> None:
        self._runs[str(record["run_id"])] = record

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self._runs.get(run_id)

    def list_all(self) -> list[dict[str, Any]]:
        return list(reversed(list(self._runs.values())))


def _run_result_to_dict(run: RunResult) -> dict[str, Any]:
    return {
        "row_count": run.row_count,
        "timings_ms": list(run.timings_ms),
        "median_ms": run.median_ms,
        "timed_out": run.timed_out,
        "error": run.error,
    }


def _analysis_to_dict(analysis: AnalysisResult | None) -> dict[str, Any] | None:
    if analysis is None:
        return None
    return {
        "node_count": analysis.node_count,
        "total_cost": analysis.total_cost,
        "shared_hit_blocks": analysis.shared_hit_blocks,
        "shared_read_blocks": analysis.shared_read_blocks,
        "temp_read_blocks": analysis.temp_read_blocks,
        "temp_written_blocks": analysis.temp_written_blocks,
        "findings": [asdict(f) for f in analysis.findings],
    }


def run_pipeline(
    sql: str,
    settings: Settings,
    admin_conn: ConnectionLike,
    readonly_conn: ConnectionLike,
    *,
    sizes: tuple[int, ...] | None = None,
    reseed: bool = False,
    verify_fixes: bool = True,
    check_results: bool = True,
) -> dict[str, Any]:
    """Execute the full M4 -> M5 -> M6 -> M7 -> M8 -> M9 detection pipeline."""
    safe_sql = require_safe_select(sql)
    target_sizes = sizes if sizes is not None else settings.data_sizes

    runs: list[RunResult] = []
    for size in target_sizes:
        if reseed:
            seed_database(admin_conn, settings, order_count=size)
        run = benchmark_query(readonly_conn, settings, safe_sql, row_count=size)
        runs.append(run)
        if run.timed_out:
            break

    # Analyze the largest non-timeout plan available.
    plan_runs = [r for r in runs if r.plan_json is not None]
    analysis: AnalysisResult | None = None
    if plan_runs and plan_runs[-1].plan_json is not None:
        analysis = analyze_plan(plan_runs[-1].plan_json)

    prediction = predict_from_runs(runs, settings)

    existing_indexes = fetch_existing_indexes(readonly_conn, settings.db_schema) if analysis else []
    candidates = (
        suggest_indexes(
            analysis,
            schema=settings.db_schema,
            existing_indexes=existing_indexes,
        )
        if analysis
        else []
    )

    verifications: list[VerificationResult] = []
    if verify_fixes and candidates and plan_runs:
        largest_size = plan_runs[-1].row_count
        for cand in candidates:
            verifications.append(
                verify_index_candidate(
                    admin_conn,
                    readonly_conn,
                    settings,
                    safe_sql,
                    cand,
                    row_count=largest_size,
                    check_results=check_results,
                )
            )

    return {
        "run_id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sql": safe_sql,
        "runs": [_run_result_to_dict(r) for r in runs],
        "prediction": asdict(prediction),
        "analysis": _analysis_to_dict(analysis),
        "index_candidates": [asdict(c) for c in candidates],
        "verifications": [asdict(v) for v in verifications],
    }


def handle_health() -> tuple[int, dict[str, Any]]:
    return 200, {"status": "ok"}


def handle_samples() -> tuple[int, dict[str, Any]]:
    return 200, {"samples": dict(SAMPLE_QUERIES)}


def handle_list_runs(store: RunStore) -> tuple[int, dict[str, Any]]:
    return 200, {"runs": store.list_all()}


def handle_get_run(store: RunStore, run_id: str) -> tuple[int, dict[str, Any]]:
    record = store.get(run_id)
    if record is None:
        return 404, {"error": f"Run not found: {run_id}"}
    return 200, record


def handle_analyze_request(
    payload: dict[str, Any],
    settings: Settings,
    store: RunStore,
    admin_conn_factory: Callable[[Settings], ConnectionLike] = connect_admin,
    readonly_conn_factory: Callable[[Settings], ConnectionLike] = connect_readonly,
) -> tuple[int, dict[str, Any]]:
    """Framework-free POST /analyze handler returning (http_status, json_body)."""
    raw_sql = payload.get("sql")
    if not isinstance(raw_sql, str) or not raw_sql.strip():
        return 400, {"error": "Field 'sql' must be a non-empty string."}

    # Validate SQL first so invalid/unsafe queries return 400 even without a live DB.
    try:
        require_safe_select(raw_sql)
    except UnsafeQueryError as exc:
        return 400, {"error": str(exc)}

    raw_sizes = payload.get("sizes")
    sizes: tuple[int, ...] | None = None
    if raw_sizes is not None:
        if (
            not isinstance(raw_sizes, list)
            or len(raw_sizes) < 1
            or not all(isinstance(x, int) and x > 0 for x in raw_sizes)
        ):
            return 400, {"error": "Field 'sizes' must be a list of positive integers."}
        sizes = tuple(raw_sizes)

    reseed = bool(payload.get("reseed", False))
    verify_fixes = bool(payload.get("verify_fixes", True))

    admin_conn: ConnectionLike | None = None
    readonly_conn: ConnectionLike | None = None
    try:
        admin_conn = admin_conn_factory(settings)
        readonly_conn = readonly_conn_factory(settings)
        result = run_pipeline(
            raw_sql,
            settings,
            admin_conn,
            readonly_conn,
            sizes=sizes,
            reseed=reseed,
            verify_fixes=verify_fixes,
        )
    except DatabaseError as exc:
        return 503, {"error": f"Database unavailable: {exc}"}
    except UnsafeQueryError as exc:
        return 400, {"error": str(exc)}
    finally:
        if readonly_conn is not None:
            readonly_conn.close()
        if admin_conn is not None:
            admin_conn.close()

    store.save(result)
    return 200, result


def create_fastapi_app(
    settings: Settings | None = None,
    store: RunStore | None = None,
    admin_conn_factory: Callable[[Settings], ConnectionLike] = connect_admin,
    readonly_conn_factory: Callable[[Settings], ConnectionLike] = connect_readonly,
) -> Any:
    """Create a FastAPI app wrapping the framework-free handlers."""
    from fastapi import FastAPI  # type: ignore[import-not-found]
    from fastapi.responses import JSONResponse  # type: ignore[import-not-found]

    cfg = settings or load_settings()
    run_store = store or RunStore()
    app = FastAPI(title="Query Time Bomb Detector", version="1.0.0")

    @app.get("/health")
    def health() -> JSONResponse:
        code, body = handle_health()
        return JSONResponse(status_code=code, content=body)

    @app.get("/samples")
    def samples() -> JSONResponse:
        code, body = handle_samples()
        return JSONResponse(status_code=code, content=body)

    @app.get("/runs")
    def list_runs() -> JSONResponse:
        code, body = handle_list_runs(run_store)
        return JSONResponse(status_code=code, content=body)

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> JSONResponse:
        code, body = handle_get_run(run_store, run_id)
        return JSONResponse(status_code=code, content=body)

    @app.post("/analyze")
    def analyze(payload: dict[str, Any]) -> JSONResponse:
        code, body = handle_analyze_request(
            payload,
            cfg,
            run_store,
            admin_conn_factory=admin_conn_factory,
            readonly_conn_factory=readonly_conn_factory,
        )
        return JSONResponse(status_code=code, content=body)

    return app
