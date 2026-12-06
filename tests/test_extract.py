from __future__ import annotations

import unittest

import sqlglot

from metriccontract.extract.candidate import extract_candidates
from metriccontract.models import Candidate


def extract(sql: str, dialect: str = "hive") -> list[Candidate]:
    statement = sqlglot.parse_one(sql, read=dialect)
    return extract_candidates(
        statement,
        source="test.sql",
        line=1,
        dialect=dialect,
        timezone="Asia/Shanghai",
        currency="CNY",
    )


class ExtractTest(unittest.TestCase):
    def test_sum_projection(self) -> None:
        candidates = extract("SELECT SUM(paid_amount) AS gmv FROM orders")
        self.assertEqual(len(candidates), 1)
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.metric, "gmv")
        self.assertEqual(fingerprint.aggregate, "sum")
        self.assertEqual(fingerprint.expression, "SUM(paid_amount)")
        self.assertEqual(fingerprint.model, "orders")
        self.assertEqual(fingerprint.currency, "CNY")

    def test_count_projection(self) -> None:
        candidates = extract("SELECT COUNT(*) AS cnt FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "count")

    def test_count_distinct_projection(self) -> None:
        candidates = extract("SELECT COUNT(DISTINCT order_id) AS users FROM orders")
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.aggregate, "count_distinct")
        self.assertEqual(fingerprint.distinct_keys, ("order_id",))

    def test_avg_projection(self) -> None:
        candidates = extract("SELECT AVG(amount) AS avg_amount FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "avg")

    def test_ratio_projection(self) -> None:
        candidates = extract("SELECT SUM(a) / SUM(b) AS ratio FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "ratio")

    def test_case_when_inside_sum(self) -> None:
        candidates = extract(
            "SELECT SUM(CASE WHEN status = 'PAID' THEN amount ELSE 0 END) AS paid FROM orders"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.aggregate, "sum")
        self.assertIn("CASE WHEN", fingerprint.expression)

    def test_multiple_aggregates_in_one_select(self) -> None:
        candidates = extract("SELECT SUM(amount) AS gmv, COUNT(DISTINCT order_id) AS orders FROM t")
        self.assertEqual([item.fingerprint.metric for item in candidates], ["gmv", "orders"])

    def test_filters_are_split_and_sorted(self) -> None:
        candidates = extract(
            "SELECT SUM(x) AS s FROM t WHERE dt >= '2020-01-01' AND status = 'PAID'"
        )
        self.assertEqual(
            candidates[0].fingerprint.filters,
            ("dt >= '2020-01-01'", "status = 'PAID'"),
        )

    def test_having_is_included(self) -> None:
        candidates = extract("SELECT region, SUM(x) AS s FROM t GROUP BY region HAVING SUM(x) > 10")
        self.assertIn("having: SUM(x) > 10", candidates[0].fingerprint.filters)

    def test_group_by_date_trunc_month(self) -> None:
        candidates = extract(
            "SELECT date_trunc('month', dt) AS m, SUM(x) AS s FROM t "
            "GROUP BY date_trunc('month', dt)"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.time_grain, "month")
        self.assertEqual(fingerprint.time_column, "dt")

    def test_group_by_ordinal_resolves_projection(self) -> None:
        candidates = extract(
            "SELECT date_trunc('day', pay_date) AS d, SUM(x) AS s FROM t GROUP BY 1"
        )
        self.assertEqual(candidates[0].fingerprint.time_grain, "day")
        self.assertEqual(candidates[0].fingerprint.time_column, "pay_date")

    def test_direct_date_column_is_day_grain(self) -> None:
        candidates = extract("SELECT pay_date, SUM(x) AS s FROM t GROUP BY pay_date")
        self.assertEqual(candidates[0].fingerprint.time_grain, "day")

    def test_dimension_group_has_no_grain(self) -> None:
        candidates = extract("SELECT region, SUM(x) AS s FROM t GROUP BY region")
        self.assertEqual(candidates[0].fingerprint.time_grain, "none")

    def test_join_is_extracted(self) -> None:
        candidates = extract(
            "SELECT SUM(o.amount) AS s FROM orders o "
            "LEFT JOIN regions r ON o.region_id = r.region_id"
        )
        joins = candidates[0].fingerprint.joins
        self.assertEqual(len(joins), 1)
        self.assertIn("regions", joins[0])
        self.assertIn("LEFT JOIN".lower(), joins[0].lower())

    def test_subquery_model_is_inner_table(self) -> None:
        candidates = extract("SELECT s FROM (SELECT SUM(x) AS s FROM base_table) sub")
        self.assertEqual(candidates[0].fingerprint.model, "base_table")

    def test_no_aggregate_returns_nothing(self) -> None:
        self.assertEqual(extract("SELECT order_id FROM orders"), [])

    def test_ddl_returns_nothing(self) -> None:
        self.assertEqual(extract("CREATE TABLE t (id INT)"), [])

    def test_window_function_is_extracted(self) -> None:
        candidates = extract(
            "SELECT SUM(amount) OVER (PARTITION BY region_id ORDER BY dt) AS running FROM orders"
        )
        self.assertEqual(candidates[0].fingerprint.aggregate, "sum")
        self.assertIn("window", candidates[0].fingerprint.extras)

    def test_alias_derivation_without_alias(self) -> None:
        candidates = extract("SELECT COUNT(DISTINCT order_id) FROM orders")
        self.assertEqual(candidates[0].fingerprint.metric, "count_distinct_order_id")

    def test_multiple_statements_are_scanned_independently(self) -> None:
        statements = sqlglot.parse(
            "SELECT SUM(x) AS a FROM t1; SELECT SUM(y) AS b FROM t2",
            read="hive",
        )
        candidates = []
        for statement in statements:
            candidates.extend(extract_candidates(statement, source="multi.sql", line=1))
        self.assertEqual([item.fingerprint.metric for item in candidates], ["a", "b"])

    def test_four_dialects_extract_same_core(self) -> None:
        sql = "SELECT SUM(amount) AS s FROM orders WHERE status = 'PAID'"
        for dialect in ("hive", "doris", "presto", "clickhouse"):
            with self.subTest(dialect=dialect):
                candidates = extract(sql, dialect=dialect)
                self.assertEqual(len(candidates), 1)
                fingerprint = candidates[0].fingerprint
                self.assertEqual(fingerprint.aggregate, "sum")
                self.assertEqual(fingerprint.expression, "SUM(amount)")
                self.assertEqual(fingerprint.filters, ("status = 'PAID'",))

    def test_comments_do_not_create_candidates(self) -> None:
        candidates = extract("-- SUM(ignored) AS x\nSELECT COUNT(*) AS cnt FROM orders")
        self.assertEqual([item.fingerprint.metric for item in candidates], ["cnt"])

    def test_quoted_identifier_is_lowercased(self) -> None:
        candidates = extract("SELECT SUM(`Amount`) AS s FROM orders")
        self.assertEqual(candidates[0].fingerprint.expression, "SUM(amount)")

    def test_rolling_window_extras_or_grain(self) -> None:
        candidates = extract("SELECT SUM(x) AS s FROM t WHERE dt >= date_sub(current_date, 30)")
        fingerprint = candidates[0].fingerprint
        self.assertIn(fingerprint.time_grain, {"rolling_30d", "none"})
        self.assertEqual(fingerprint.time_column, "dt")


if __name__ == "__main__":
    unittest.main()
