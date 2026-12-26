# Query Time Bomb Detector

Find PostgreSQL `SELECT` queries that are fast on small data but likely to become slow as tables grow, then test and verify an index fix on a disposable database.

## Folder Structure

```text
Query Time Bomb Detector/
├── app/                 # Core engine & API (M1–M10)
│   ├── config.py        # M1: Typed settings & validation
│   ├── db.py            # M2: Schema & connections
│   ├── datagen.py       # M3: Seeded synthetic data
│   ├── guard.py         # M4: Single read-only SELECT guard
│   ├── runner.py        # M5: EXPLAIN ANALYZE median runner
│   ├── analyzer.py      # M6: Plan JSON findings detector
│   ├── predictor.py     # M7: Log-log growth predictor
│   ├── advisor.py       # M8: Index candidate advisor
│   ├── verifier.py      # M9: Index before/after verifier
│   └── api.py           # M10: FastAPI service
├── ui/                  # M11: Streamlit dashboard
├── tests/
│   ├── unit/            # Fast isolated module tests
│   ├── integration/     # Multi-module & PostgreSQL tests
│   └── e2e/             # API & full pipeline tests
├── .env.example         # Example configuration
├── docker-compose.yml   # Disposable PostgreSQL container (added in M2)
└── README.md
```

## Module Build Status

| ID | Module | Status | Done When |
|----|--------|--------|-----------|
| M1 | `config` | Built & tested | Bad settings are rejected with a clear message |
| M2 | `db` | Built & tested | Schema can be created and reset repeatedly |
| M3 | `datagen` | Built & tested | Same seed gives same data; no broken foreign keys |
| M4 | `guard` | Built & tested | Only one read-only SELECT passes |
| M5 | `runner` | Built & tested | Median of 5 runs; timeout recorded, not crashed |
| M6 | `analyzer` | Built & tested | Detects large seq scans, costly sorts, bad row estimates |
| M7 | `predictor` | Built & tested | Correct on synthetic linear & quadratic series |
| M8 | `advisor` | Built & tested | No duplicate of an existing index |
| M9 | `verifier` | Built & tested | Keeps index only if it helps; then removes it |
| M10 | `api` | Built & tested | Valid/invalid requests return correct HTTP codes |
| M11 | `dashboard` | Built & tested | Full demo works from the browser |

---

## Module Explanations

### M1: `config` (`app/config.py`)

**Purpose:** Loads settings from a `.env` file, environment variables, and optional overrides into an immutable, typed `Settings` dataclass.

**Key design choices:**
- Zero external runtime dependencies (uses Python stdlib `dataclasses`, `os`, `pathlib`).
- Enforces safety invariants at startup: `DB_READONLY_USER` and `DB_ADMIN_USER` must be distinct, and `RESULTS_SCHEMA` must differ from `DB_SCHEMA`.
- Validates ports (`1..65535`), strictly ascending `DATA_SIZES`, `BENCHMARK_RUNS >= 1`, `STATEMENT_TIMEOUT_MS >= 100`, `SAFE_THRESHOLD_MS < TICKING_THRESHOLD_MS`, and `0 <= MIN_R2_FOR_CONFIDENT_FIT <= 1`.
- Exposes `readonly_dsn` and `admin_dsn` properties so downstream modules never mix privileges.
- Rejects malformed `.env` lines, missing explicit files, and invalid types with a clear `ConfigError`.

**Tests:** `tests/unit/test_config.py` (10 unit tests covering defaults, `.env` loading, type parsing, range checks, safety invariants, and malformed input).

**Run tests:**
```powershell
python -m unittest tests/unit/test_config.py -v
```

### M2: `db` (`app/db.py`, `docker-compose.yml`, `db/init/01_roles.sql`)

**Purpose:** Manages PostgreSQL connections (admin vs read-only), creates the fixed e-commerce schema (`customers`, `orders`, `order_items`) and separate `results.query_runs` table, and resets schemas cleanly and repeatedly.

**Key design choices:**
- Strict identifier validation (`^[A-Za-z_][A-Za-z0-9_]*$`) prevents SQL injection in DDL builders.
- Declares foreign keys (`orders.customer_id`, `order_items.order_id`) without auto-indexing them so PostgreSQL enforces integrity while preserving realistic unindexed FK join bottlenecks for later modules.
- Separates privileges: `qtb_readonly` only receives `USAGE`/`SELECT` on the data schema (and `default_transaction_read_only = on` + `statement_timeout`), with all privileges revoked on `results`.
- Lazy `psycopg` import keeps unit tests runnable without Docker or the DB driver installed.
- `docker-compose.yml` + `db/init/01_roles.sql` start the disposable PostgreSQL 16 container in one command (`docker compose up -d`).

**Tests:**
- Unit: `tests/unit/test_db.py` (identifier validation, DDL tables & grants, FK-safe drop order, truncate SQL)
- Integration (M1 + M2): `tests/integration/test_config_db.py` (custom settings from `load_settings` -> repeated `create_schema` / `reset_schema` / `truncate_data`)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M3: `datagen` (`app/datagen.py`)

**Purpose:** Generates deterministic synthetic e-commerce rows (`customers`, `orders`, `order_items`) at any configured scale and loads them into PostgreSQL in batches.

**Key design choices:**
- Uses seeded `random.Random` streams and a fixed UTC base timestamp so the same seed always produces identical rows across runs and machines.
- Derives `customers = max(10, order_count // 10)` (capped by `order_count`) and `order_items = 2 * order_count` so joins and correlated subqueries behave realistically.
- Streams rows via generators in configurable batches to keep memory flat at 1M rows.
- Truncates via M2 `truncate_data`, loads in FK-safe order (`customers` → `orders` → `order_items`), and runs `ANALYZE` so PostgreSQL planner statistics stay accurate.
- Provides `find_fk_violations()` to verify referential integrity before database insertion.

**Tests:**
- Unit: `tests/unit/test_datagen.py` (determinism, seed variation, FK integrity, scaling, validation)
- Integration (M1 + M2 + M3): `tests/integration/test_datagen_db.py` (repeated seeding yields identical rows, valid FKs, and runs `ANALYZE`)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M4: `guard` (`app/guard.py`)

**Purpose:** First line of defense that accepts only a single read-only `SELECT` (or read-only `WITH ... SELECT`) query and rejects destructive, stacked, or side-effect SQL before execution.

**Key design choices:**
- Strips line/block comments and masks single-quoted literals (handling escaped `''`) so keywords inside strings don't trigger false positives and comments can't bypass checks.
- Allows at most one trailing semicolon to block stacked statements.
- Blocks DDL/DML keywords (`DELETE`, `DROP`, `INSERT`, `UPDATE`, `INTO`, etc.), row-locking clauses (`FOR UPDATE`/`SHARE`), and dangerous PostgreSQL functions (`pg_sleep`, `set_config`, `pg_read_file`, etc.).
- Paired with M2's read-only PostgreSQL role, `default_transaction_read_only = on`, and `statement_timeout` for defense-in-depth.
- Exposes `check_sql() -> GuardResult` and `require_safe_select() -> str` (raises `UnsafeQueryError`).

**Tests:** `tests/unit/test_guard.py` (10 unit tests covering valid SELECT/CTE, string literals, comments, DDL/DML, stacked queries, writable CTEs, locking clauses, and side-effect functions).

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M5: `runner` (`app/runner.py`)

**Purpose:** Safely benchmarks validated `SELECT` queries using `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` over multiple runs, returning the median latency and representative plan JSON.

**Key design choices:**
- Calls M4 `require_safe_select()` before touching the database, so unsafe SQL never executes.
- Runs each probe in a `SET TRANSACTION READ ONLY` transaction with `SET LOCAL statement_timeout`, and always rolls back instead of committing.
- Records PostgreSQL timeouts (`SQLSTATE 57014`, `TimeoutError`, or timeout message) as `timed_out=True` instead of crashing the pipeline.
- Executes `settings.benchmark_runs` (default 5) runs, computes `statistics.median(timings)`, and selects the plan JSON closest to the median run.
- Bundles the 5 reference queries (`SAMPLE_QUERIES`): PK lookup, unindexed filter, unindexed FK join, sort with limit, and correlated subquery.

**Tests:**
- Unit: `tests/unit/test_runner.py` (EXPLAIN builder, JSON parsing, timing extraction, timeout detection, 5 sample queries)
- Integration (M1 + M4 + M5): `tests/integration/test_guard_runner.py` (median of 5 runs, read-only tx + timeout enforcement, timeout recording, unsafe SQL blocked before DB)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M6: `analyzer` (`app/analyzer.py`)

**Purpose:** Walks a PostgreSQL `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plan tree and turns raw execution metrics into structured performance findings.

**Key design choices:**
- Detects large `Seq Scan` nodes (including inner-loop scans inside `Nested Loop`), extracting table and filter columns for downstream index advice.
- Detects costly or disk-spilling `Sort` nodes (`external merge Disk`, high row count, or high cost) and extracts `Sort Key` columns.
- Detects planner misestimations (`bad_row_estimate`) when `max(actual/plan, plan/actual)` exceeds the configured ratio (default 10×).
- Flags large `Nested Loop` joins as quadratic growth risks.
- Aggregates buffer hit/read and temp read/written block counts across all nodes in `AnalysisResult`.

**Tests:**
- Unit: `tests/unit/test_analyzer.py` (seq scan, external sort, bad row estimate, clean PK lookup, missing root error)
- Integration (M4 + M5 + M6): `tests/integration/test_runner_analyzer.py` (guarded benchmark plan → nested loop inner seq scan & bad estimate findings)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M7: `predictor` (`app/predictor.py`)

**Purpose:** Fits a log-log growth curve `log(time) = a + b * log(rows)` across benchmark sizes to predict latency at the target row count (default 10M) and assign a verdict (`Safe`, `Ticking`, `Bomb`, or `Uncertain`).

**Key design choices:**
- Uses exact ordinary least squares in stdlib `math` (zero external runtime dependency) to compute intercept `a`, slope `b`, and `R²`.
- Maps slope `b` to growth class: `flat` (`< 0.4`), `linear` (`0.4..1.5`), `quadratic` (`1.5..2.5`), or `super-quadratic`.
- Uses configurable thresholds from M1 `Settings` (`SAFE_THRESHOLD_MS`, `TICKING_THRESHOLD_MS`, `MIN_R2_FOR_CONFIDENT_FIT`).
- Marks weak fits (`R² < threshold` or fewer than 2 points) as `Uncertain`, while any timeout is always classified as `Bomb`.
- Exposes `predict_from_runs()` to consume M5 `RunResult` sequences directly.

**Tests:**
- Unit: `tests/unit/test_predictor.py` (linear, quadratic, flat, noisy/uncertain, timeout, too few points)
- Integration (M1 + M5 + M7): `tests/integration/test_runner_predictor.py` (custom threshold verdict from `RunResult` list, timeout handling)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M8: `advisor` (`app/advisor.py`)

**Purpose:** Converts M6 `AnalysisResult` / `Finding` items into safe, non-duplicate PostgreSQL B-tree `CREATE INDEX` and `DROP INDEX` candidate DDL statements.

**Key design choices:**
- Validates table, column, schema, and index names via M2 `validate_identifier()` and checks columns against the fixed e-commerce `SCHEMA_COLUMNS`.
- Suppresses duplicates against built-in primary key indexes, existing indexes from `pg_indexes` (`fetch_existing_indexes()`), and earlier candidates in the same run.
- Uses prefix coverage matching so an existing index on `(customer_id, created_at)` suppresses a redundant suggestion on `(customer_id)`.
- Truncates generated index names to PostgreSQL's 63-character identifier limit.
- Emits paired `create_sql` / `drop_sql` DDL for M9 (`verifier`) to test and clean up.

**Tests:**
- Unit: `tests/unit/test_advisor.py` (candidate DDL, exact & prefix duplicate suppression, deduplication, unknown column filtering, `indexdef` parsing)
- Integration (M6 + M8): `tests/integration/test_analyzer_advisor.py` (EXPLAIN plan → analysis → non-duplicate FK index candidate)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M9: `verifier` (`app/verifier.py`)

**Purpose:** Tests a candidate index from M8 on the disposable database by benchmarking before and after creation, checking that query results are unchanged, recommending it only if it helps, and always dropping the temporary index afterward.

**Key design choices:**
- Strict role separation: `admin_conn` runs only `CREATE INDEX`, `ANALYZE`, and `DROP INDEX`; `readonly_conn` runs query benchmarks and result checks.
- Always drops the test index inside a `finally:` block so the database returns to its original state even if benchmarking fails.
- Verifies order-independent multiset equality (`collections.Counter`) so valid queries without `ORDER BY` pass even if row order changes under an index scan.
- Recommends keeping an index (`kept_recommended=True`) only when results match and median latency improves by at least `min_improvement_pct` (default `10%`).

**Tests:**
- Unit: `tests/unit/test_verifier.py` (order-independent equality, mismatch detection, improvement %)
- Integration (M5 + M8 + M9): `tests/integration/test_advisor_verifier.py` (helpful index kept & dropped, unhelpful rejected & dropped, mismatched results rejected & dropped)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M10: `api` (`app/api.py`, `requirements.txt`)

**Purpose:** Orchestrates the full M4 → M9 detection pipeline and exposes HTTP endpoints (`GET /health`, `GET /samples`, `POST /analyze`, `GET /runs`, `GET /runs/{run_id}`) with proper status codes (`200`, `400`, `404`, `503`).

**Key design choices:**
- Pure, framework-free handler functions return `(status_code, json_body)` so the entire pipeline and status-code contract are tested without installing FastAPI.
- `create_fastapi_app()` lazily imports FastAPI and binds those exact handlers for `uvicorn`.
- Rejects empty SQL, unsafe queries (via M4 `require_safe_select()`), and invalid `sizes` with `400` before touching the database.
- Returns `503` if PostgreSQL or `psycopg` is unavailable, and `404` for unknown `run_id` lookups.
- Tracks completed runs in `RunStore` so the dashboard (M11) can inspect history.

**Tests:**
- Unit: `tests/unit/test_api.py` (`200` health/samples, `400` invalid/unsafe SQL, `404` missing run, `503` DB unavailable)
- End-to-end (M1–M10): `tests/e2e/test_api_pipeline.py` (full pipeline from `POST /analyze` → `Bomb` verdict → index suggestion → verified speedup → index dropped → run retrieved)

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

### M11: `dashboard` (`ui/dashboard.py`)

**Purpose:** Provides the browser UI in Streamlit for submitting queries, picking any of the 5 sample queries, viewing the verdict and growth-curve metrics, inspecting plan findings, and reviewing verified before/after index improvements.

**Key design choices:**
- Talks to the FastAPI service (`GET /samples`, `POST /analyze`) using stdlib `urllib.request` with no extra HTTP client dependency.
- Pure helper functions (`format_verdict_badge`, `build_timing_rows`, `summarize_verifications`) keep formatting logic unit-testable without launching Streamlit.
- Falls back gracefully to local `SAMPLE_QUERIES` if the API isn't running yet, and shows clear HTTP error messages on `400`/`503`.
- Displays verdict banner, 10M-row prediction, slope `b`, `R²`, median latency line chart, findings table, suggested `CREATE INDEX` SQL, and before/after verification results.

**Tests:** `tests/unit/test_dashboard.py` (verdict badges, timeout-safe sorted chart rows, verification summary formatting).

**Run tests:**
```powershell
python -m unittest discover -s tests -v
```

---

## Quick Start (Full Local Demo)

```powershell
# 1. Start disposable PostgreSQL container
docker compose up -d

# 2. Install Python dependencies
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Copy example config
copy .env.example .env

# 4. Run the test suite
python -m unittest discover -s tests -v

# 5. Start FastAPI service (terminal 1)
uvicorn app.api:create_fastapi_app --factory --reload

# 6. Start Streamlit dashboard (terminal 2)
streamlit run ui/dashboard.py
```
