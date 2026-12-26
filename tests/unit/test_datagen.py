"""Unit tests for M3 (app.datagen)."""

from __future__ import annotations

import unittest

from app.datagen import compute_counts, find_fk_violations, generate_dataset


class TestDatagen(unittest.TestCase):
    def test_same_seed_produces_identical_data(self) -> None:
        d1 = generate_dataset(order_count=50, seed=42)
        d2 = generate_dataset(order_count=50, seed=42)
        self.assertEqual(d1, d2)

    def test_different_seed_produces_different_data(self) -> None:
        d1 = generate_dataset(order_count=50, seed=42)
        d2 = generate_dataset(order_count=50, seed=99)
        self.assertNotEqual(d1.orders, d2.orders)

    def test_no_broken_foreign_keys(self) -> None:
        dataset = generate_dataset(order_count=200, seed=7)
        self.assertEqual(find_fk_violations(dataset), [])

    def test_compute_counts_scales_correctly(self) -> None:
        c = compute_counts(1_000)
        self.assertEqual(c.customers, 100)
        self.assertEqual(c.orders, 1_000)
        self.assertEqual(c.order_items, 2_000)

    def test_rejects_non_positive_order_count(self) -> None:
        with self.assertRaises(ValueError):
            compute_counts(0)


if __name__ == "__main__":
    unittest.main()
