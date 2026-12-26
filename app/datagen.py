"""M3: Deterministic synthetic e-commerce data generator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator
import random

from app.config import Settings
from app.db import ConnectionLike, truncate_data, validate_identifier

COUNTRIES: tuple[str, ...] = ("US", "IN", "UK", "DE", "CA", "AU", "FR", "JP", "SG", "BR")
ORDER_STATUSES: tuple[str, ...] = ("pending", "paid", "shipped", "delivered", "cancelled")
_BASE_TS = datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class DatasetCounts:
    """Row counts generated for a given target order size."""

    customers: int
    orders: int
    order_items: int


@dataclass(frozen=True)
class Dataset:
    """In-memory generated rows (suited for small sizes and unit tests)."""

    customers: list[tuple[int, str, str, str, datetime]]
    orders: list[tuple[int, int, str, float, datetime]]
    order_items: list[tuple[int, int, int, int, float]]


def compute_counts(order_count: int) -> DatasetCounts:
    """Compute customer, order, and approximate order_item counts for a scale."""
    if order_count <= 0:
        raise ValueError(f"order_count must be > 0, got {order_count}.")
    customer_count = max(1, min(order_count, max(10, order_count // 10)))
    return DatasetCounts(
        customers=customer_count,
        orders=order_count,
        order_items=order_count * 2,
    )


def iter_customers(
    customer_count: int, seed: int
) -> Iterator[tuple[int, str, str, str, datetime]]:
    """Yield deterministic (id, name, email, country, created_at) tuples."""
    rng = random.Random(seed)
    for cid in range(1, customer_count + 1):
        country = rng.choice(COUNTRIES)
        created_at = _BASE_TS + timedelta(seconds=rng.randint(0, 365 * 86_400))
        yield (
            cid,
            f"Customer {cid}",
            f"customer{cid}@example.com",
            country,
            created_at,
        )


def iter_orders(
    order_count: int, customer_count: int, seed: int
) -> Iterator[tuple[int, int, str, float, datetime]]:
    """Yield deterministic (id, customer_id, status, total_amount, created_at) tuples."""
    rng = random.Random(seed + 1)
    for oid in range(1, order_count + 1):
        customer_id = rng.randint(1, customer_count)
        status = rng.choice(ORDER_STATUSES)
        total_amount = round(rng.uniform(10.0, 2_500.0), 2)
        created_at = _BASE_TS + timedelta(seconds=rng.randint(0, 365 * 86_400))
        yield (oid, customer_id, status, total_amount, created_at)


def iter_order_items(
    order_count: int, seed: int, items_per_order: int = 2
) -> Iterator[tuple[int, int, int, int, float]]:
    """Yield deterministic (id, order_id, product_id, quantity, unit_price) tuples."""
    rng = random.Random(seed + 2)
    item_id = 1
    for oid in range(1, order_count + 1):
        for _ in range(items_per_order):
            product_id = rng.randint(1, 5_000)
            quantity = rng.randint(1, 5)
            unit_price = round(rng.uniform(5.0, 500.0), 2)
            yield (item_id, oid, product_id, quantity, unit_price)
            item_id += 1


def generate_dataset(order_count: int, seed: int) -> Dataset:
    """Materialize a deterministic e-commerce dataset in memory."""
    counts = compute_counts(order_count)
    return Dataset(
        customers=list(iter_customers(counts.customers, seed)),
        orders=list(iter_orders(counts.orders, counts.customers, seed)),
        order_items=list(iter_order_items(counts.orders, seed)),
    )


def find_fk_violations(dataset: Dataset) -> list[str]:
    """Return a list of broken foreign key descriptions (empty if valid)."""
    customer_ids = {row[0] for row in dataset.customers}
    order_ids = {row[0] for row in dataset.orders}
    violations: list[str] = []

    for oid, customer_id, *_ in dataset.orders:
        if customer_id not in customer_ids:
            violations.append(f"orders.id={oid} references missing customer_id={customer_id}")

    for item_id, order_id, *_ in dataset.order_items:
        if order_id not in order_ids:
            violations.append(f"order_items.id={item_id} references missing order_id={order_id}")

    return violations


def _batched(
    rows: Iterator[tuple[object, ...]], batch_size: int
) -> Iterator[list[tuple[object, ...]]]:
    batch: list[tuple[object, ...]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def _insert_batches(
    conn: ConnectionLike,
    sql: str,
    rows: Iterator[tuple[object, ...]],
    batch_size: int,
) -> int:
    cur = conn.cursor()
    inserted = 0
    try:
        for batch in _batched(rows, batch_size):
            if hasattr(cur, "executemany"):
                cur.executemany(sql, batch)
            else:
                for row in batch:
                    cur.execute(sql, row)
            inserted += len(batch)
    finally:
        cur.close()
    return inserted


def seed_database(
    conn: ConnectionLike,
    settings: Settings,
    order_count: int,
    seed: int | None = None,
    batch_size: int = 1_000,
) -> DatasetCounts:
    """Truncate and seed customers, orders, and order_items deterministically."""
    if batch_size <= 0:
        raise ValueError(f"batch_size must be > 0, got {batch_size}.")

    data_schema = validate_identifier(settings.db_schema, "DB_SCHEMA")
    use_seed = settings.random_seed if seed is None else seed
    counts = compute_counts(order_count)

    truncate_data(conn, settings)

    try:
        cust_inserted = _insert_batches(
            conn,
            f"INSERT INTO {data_schema}.customers (id, name, email, country, created_at) "
            "VALUES (%s, %s, %s, %s, %s);",
            iter_customers(counts.customers, use_seed),
            batch_size,
        )
        ord_inserted = _insert_batches(
            conn,
            f"INSERT INTO {data_schema}.orders (id, customer_id, status, total_amount, created_at) "
            "VALUES (%s, %s, %s, %s, %s);",
            iter_orders(counts.orders, counts.customers, use_seed),
            batch_size,
        )
        item_inserted = _insert_batches(
            conn,
            f"INSERT INTO {data_schema}.order_items (id, order_id, product_id, quantity, unit_price) "
            "VALUES (%s, %s, %s, %s, %s);",
            iter_order_items(counts.orders, use_seed),
            batch_size,
        )
        # Refresh planner statistics so EXPLAIN plans reflect the newly seeded scale.
        cur = conn.cursor()
        try:
            for table in ("customers", "orders", "order_items"):
                cur.execute(f"ANALYZE {data_schema}.{table};")
        finally:
            cur.close()
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return DatasetCounts(
        customers=cust_inserted,
        orders=ord_inserted,
        order_items=item_inserted,
    )
