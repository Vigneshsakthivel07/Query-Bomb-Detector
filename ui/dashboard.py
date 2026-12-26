"""M11: Streamlit dashboard for submitting queries, viewing verdicts, and graphs."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import json
import sys
import urllib.error
import urllib.request

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from app.runner import SAMPLE_QUERIES

DEFAULT_API_URL = "http://127.0.0.1:8000"

VERDICT_BADGES: dict[str, str] = {
    "Safe": "SAFE (under threshold)",
    "Ticking": "TICKING (watch growth)",
    "Bomb": "BOMB (likely slow at scale)",
    "Uncertain": "UNCERTAIN (weak fit / insufficient data)",
}


def format_verdict_badge(verdict: str) -> str:
    """Return a clear display label for a prediction verdict."""
    return VERDICT_BADGES.get(verdict, f"UNKNOWN ({verdict})")


def build_timing_rows(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transform API run entries into rows suitable for Streamlit tables/charts."""
    rows: list[dict[str, Any]] = []
    for run in runs:
        if run.get("timed_out") or run.get("median_ms") is None:
            continue
        rows.append(
            {
                "row_count": int(run["row_count"]),
                "median_ms": float(run["median_ms"]),
            }
        )
    return sorted(rows, key=lambda r: r["row_count"])


def summarize_verifications(verifications: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format M9 verification results into concise table rows."""
    summary: list[dict[str, Any]] = []
    for v in verifications:
        summary.append(
            {
                "index": v.get("candidate_name", ""),
                "before_ms": v.get("before_ms"),
                "after_ms": v.get("after_ms"),
                "improvement_pct": v.get("improvement_pct"),
                "results_match": v.get("results_match"),
                "recommended": v.get("kept_recommended"),
                "dropped_after_test": v.get("index_dropped"),
                "reason": v.get("reason", ""),
            }
        )
    return summary


def fetch_samples(api_url: str = DEFAULT_API_URL, timeout: float = 5.0) -> dict[str, str]:
    """Fetch sample queries from the FastAPI service, falling back to local defaults."""
    url = f"{api_url.rstrip('/')}/samples"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            samples = data.get("samples")
            if isinstance(samples, dict) and samples:
                return {str(k): str(v) for k, v in samples.items()}
    except Exception:
        pass
    return dict(SAMPLE_QUERIES)


def post_analyze(
    sql: str,
    api_url: str = DEFAULT_API_URL,
    *,
    reseed: bool = False,
    verify_fixes: bool = True,
    timeout: float = 60.0,
) -> tuple[int, dict[str, Any]]:
    """Call POST /analyze on the FastAPI service using stdlib urllib."""
    url = f"{api_url.rstrip('/')}/analyze"
    body = json.dumps(
        {
            "sql": sql,
            "reseed": reseed,
            "verify_fixes": verify_fixes,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"error": raw}
        return int(exc.code), payload
    except urllib.error.URLError as exc:
        return 503, {"error": f"Could not reach API at {api_url}: {exc.reason}"}


def render_app() -> None:
    """Render the Streamlit Query Time Bomb Detector dashboard."""
    import streamlit as st  # type: ignore[import-not-found]

    st.set_page_config(page_title="Query Time Bomb Detector", layout="wide")
    st.title("Query Time Bomb Detector")
    st.caption("Benchmark PostgreSQL SELECT queries across scales, predict 10M-row latency, and verify index fixes.")

    with st.sidebar:
        st.header("Configuration")
        api_url = st.text_input("FastAPI URL", value=DEFAULT_API_URL)
        samples = fetch_samples(api_url)
        choice = st.selectbox("Sample query", options=["custom", *samples.keys()])
        reseed = st.checkbox("Reseed DB for each scale", value=False)
        verify_fixes = st.checkbox("Verify index fixes", value=True)

    default_sql = samples[choice] if choice != "custom" else SAMPLE_QUERIES["unindexed_filter"]
    sql = st.text_area("SQL query (single read-only SELECT)", value=default_sql, height=130)

    if st.button("Analyze Query", type="primary"):
        with st.spinner("Running benchmark & analysis pipeline..."):
            status, result = post_analyze(
                sql, api_url=api_url, reseed=reseed, verify_fixes=verify_fixes
            )
        if status != 200:
            st.error(f"HTTP {status}: {result.get('error', 'Request failed.')}")
            return

        pred = result.get("prediction", {})
        verdict = str(pred.get("verdict", "Uncertain"))
        badge = format_verdict_badge(verdict)
        if verdict == "Safe":
            st.success(badge)
        elif verdict == "Ticking":
            st.warning(badge)
        elif verdict == "Bomb":
            st.error(badge)
        else:
            st.info(badge)

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Predicted at 10M", f"{pred.get('predicted_ms')} ms" if pred.get("predicted_ms") is not None else "N/A")
        col2.metric("Growth slope (b)", f"{pred.get('slope')}" if pred.get("slope") is not None else "N/A")
        col3.metric("Growth class", str(pred.get("growth_class", "unknown")))
        col4.metric("Fit R²", f"{pred.get('r_squared')}" if pred.get("r_squared") is not None else "N/A")
        st.caption(pred.get("reason", ""))

        timing_rows = build_timing_rows(result.get("runs", []))
        if timing_rows:
            st.subheader("Median latency vs row count")
            st.line_chart(data=timing_rows, x="row_count", y="median_ms")
            st.dataframe(timing_rows, use_container_width=True)

        findings = (result.get("analysis") or {}).get("findings", [])
        st.subheader("Plan findings")
        if findings:
            st.dataframe(findings, use_container_width=True)
        else:
            st.write("No scaling risks detected in the plan.")

        candidates = result.get("index_candidates", [])
        st.subheader("Index suggestions")
        if candidates:
            for cand in candidates:
                st.code(cand.get("create_sql", ""), language="sql")
                st.caption(cand.get("reason", ""))
        else:
            st.write("No non-duplicate index candidates suggested.")

        verifications = summarize_verifications(result.get("verifications", []))
        if verifications:
            st.subheader("Before / after verification")
            st.dataframe(verifications, use_container_width=True)


if __name__ == "__main__":
    render_app()
