"""M7: Log-log growth curve predictor and verdict classifier."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
import math

from app.config import Settings
from app.runner import RunResult


@dataclass(frozen=True)
class PredictionResult:
    """Growth-curve fit and verdict at the target row count (default 10M)."""

    target_row_count: int
    predicted_ms: float | None
    slope: float | None
    intercept: float | None
    r_squared: float | None
    growth_class: str  # "flat" | "linear" | "quadratic" | "super-quadratic" | "unknown"
    verdict: str  # "Safe" | "Ticking" | "Bomb" | "Uncertain"
    uncertain: bool
    reason: str
    points_used: int


def classify_growth(slope: float) -> str:
    """Map log-log slope b to a human-readable growth class."""
    if slope < 0.4:
        return "flat"
    if slope < 1.5:
        return "linear"
    if slope < 2.5:
        return "quadratic"
    return "super-quadratic"


def _fit_log_log_ols(
    points: Sequence[tuple[int, float]],
) -> tuple[float, float, float]:
    """Fit log(time_ms) = intercept + slope * log(rows) via OLS and return (a, b, r2)."""
    xs = [math.log(rows) for rows, _ in points]
    ys = [math.log(ms) for _, ms in points]
    n = len(xs)

    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0.0:
        raise ValueError("At least two distinct row counts are required to fit growth.")

    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    if ss_tot == 0.0:
        r_squared = 1.0
    else:
        r_squared = max(0.0, 1.0 - (ss_res / ss_tot))

    return intercept, slope, r_squared


def predict_growth(
    timings_by_size: Sequence[tuple[int, float]],
    settings: Settings,
    *,
    any_timeout: bool = False,
) -> PredictionResult:
    """Fit log(time) on log(rows), predict latency at target_row_count, and assign a verdict."""
    target = settings.target_row_count

    if any_timeout:
        return PredictionResult(
            target_row_count=target,
            predicted_ms=None,
            slope=None,
            intercept=None,
            r_squared=None,
            growth_class="unknown",
            verdict="Bomb",
            uncertain=False,
            reason="Query timed out during benchmarking.",
            points_used=len(timings_by_size),
        )

    valid = [(rows, ms) for rows, ms in timings_by_size if rows > 0 and ms > 0]
    if len(valid) < 2:
        return PredictionResult(
            target_row_count=target,
            predicted_ms=None,
            slope=None,
            intercept=None,
            r_squared=None,
            growth_class="unknown",
            verdict="Uncertain",
            uncertain=True,
            reason="Need at least 2 positive (row_count, timing_ms) points to predict.",
            points_used=len(valid),
        )

    intercept, slope, r_squared = _fit_log_log_ols(valid)
    log_pred = intercept + slope * math.log(target)
    # Guard against numeric overflow on extreme slopes.
    predicted_ms = float("inf") if log_pred > 700 else math.exp(log_pred)
    growth_class = classify_growth(slope)

    if r_squared < settings.min_r2_for_confident_fit:
        return PredictionResult(
            target_row_count=target,
            predicted_ms=round(predicted_ms, 3) if math.isfinite(predicted_ms) else None,
            slope=round(slope, 4),
            intercept=round(intercept, 4),
            r_squared=round(r_squared, 4),
            growth_class=growth_class,
            verdict="Uncertain",
            uncertain=True,
            reason=(
                f"Weak log-log fit (R²={r_squared:.3f} < "
                f"{settings.min_r2_for_confident_fit:.2f})."
            ),
            points_used=len(valid),
        )

    if predicted_ms > settings.ticking_threshold_ms:
        verdict = "Bomb"
        reason = f"Estimated {predicted_ms:.1f} ms at {target:,} rows exceeds {settings.ticking_threshold_ms:.0f} ms."
    elif predicted_ms >= settings.safe_threshold_ms:
        verdict = "Ticking"
        reason = f"Estimated {predicted_ms:.1f} ms at {target:,} rows is between {settings.safe_threshold_ms:.0f} and {settings.ticking_threshold_ms:.0f} ms."
    else:
        verdict = "Safe"
        reason = f"Estimated {predicted_ms:.1f} ms at {target:,} rows is under {settings.safe_threshold_ms:.0f} ms."

    return PredictionResult(
        target_row_count=target,
        predicted_ms=round(predicted_ms, 3) if math.isfinite(predicted_ms) else None,
        slope=round(slope, 4),
        intercept=round(intercept, 4),
        r_squared=round(r_squared, 4),
        growth_class=growth_class,
        verdict=verdict,
        uncertain=False,
        reason=reason,
        points_used=len(valid),
    )


def predict_from_runs(
    runs: Sequence[RunResult],
    settings: Settings,
) -> PredictionResult:
    """Build a growth prediction directly from M5 RunResult objects."""
    any_timeout = any(run.timed_out for run in runs)
    points = [
        (run.row_count, run.median_ms)
        for run in runs
        if not run.timed_out and run.median_ms is not None and run.median_ms > 0
    ]
    return predict_growth(points, settings, any_timeout=any_timeout)
