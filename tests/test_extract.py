from __future__ import annotations

import json
import unittest

import sqlglot

from metriccontract.extract.candidate import extract_candidates
from metriccontract.models import (
    JOIN_ORDER_KEY,
    JOIN_REPEATS_KEY,
    QUALIFY_KEY,
    SELECT_DISTINCT_KEY,
    Candidate,
)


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

    def test_min_and_max_projection(self) -> None:
        candidates = extract(
            "SELECT MIN(amount) AS min_amount, MAX(amount) AS max_amount FROM orders"
        )
        self.assertEqual(
            [item.fingerprint.aggregate for item in candidates],
            ["min", "max"],
        )

    def test_ratio_projection(self) -> None:
        candidates = extract("SELECT SUM(a) / SUM(b) AS ratio FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "ratio")

    def test_ratio_without_alias(self) -> None:
        candidates = extract("SELECT SUM(a) / COUNT(*) FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "ratio")
        self.assertEqual(candidates[0].fingerprint.metric, "ratio_a")

    def test_mixed_aggregate_without_alias(self) -> None:
        candidates = extract("SELECT SUM(a) + COUNT(*) FROM orders")
        self.assertEqual(candidates[0].fingerprint.aggregate, "mixed")
        self.assertEqual(candidates[0].fingerprint.metric, "mixed_a")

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

    def test_group_by_alias_has_no_grain(self) -> None:
        candidates = extract("SELECT region AS r, SUM(x) AS s FROM t GROUP BY r")
        self.assertEqual(candidates[0].fingerprint.time_grain, "none")

    def test_group_by_out_of_range_ordinal_has_no_grain(self) -> None:
        candidates = extract("SELECT region, SUM(x) AS s FROM t GROUP BY 99")
        self.assertEqual(candidates[0].fingerprint.time_grain, "none")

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

    def test_join_using_is_extracted(self) -> None:
        candidates = extract("SELECT SUM(o.amount) AS s FROM orders o JOIN dim d USING (order_id)")
        self.assertEqual(candidates[0].fingerprint.joins, ("join dim using (order_id)",))

    def test_join_without_condition_is_extracted(self) -> None:
        candidates = extract("SELECT SUM(o.amount) AS s FROM orders o CROSS JOIN regions")
        self.assertEqual(candidates[0].fingerprint.joins, ("cross join regions",))

    def test_subquery_model_is_inner_table(self) -> None:
        candidates = extract("SELECT s FROM (SELECT SUM(x) AS s FROM base_table) sub")
        self.assertEqual(candidates[0].fingerprint.model, "base_table")

    def test_aggregate_without_from_clause(self) -> None:
        candidates = extract("SELECT SUM(1) AS one")
        self.assertEqual(candidates[0].fingerprint.model, "")

    def test_catalog_and_schema_are_part_of_model(self) -> None:
        candidates = extract("SELECT SUM(x) AS s FROM prod.sales.orders")
        self.assertEqual(candidates[0].fingerprint.model, "prod.sales.orders")

    def test_ctas_inner_select_is_extracted(self) -> None:
        candidates = extract("CREATE TABLE foo AS SELECT SUM(x) AS s FROM t")
        self.assertEqual(candidates[0].fingerprint.model, "t")

    def test_wrapped_queries_keep_the_select_scope(self) -> None:
        cte = "WITH eligible AS (SELECT amount FROM orders WHERE status = 'PAID') "
        query = "SELECT SUM(amount) AS revenue FROM eligible"
        for dialect, sql in (
            ("hive", "CREATE TABLE totals AS " + cte + query),
            ("postgres", "CREATE VIEW totals AS " + cte + query),
            ("hive", cte + "INSERT INTO TABLE totals " + query),
            ("mysql", "INSERT INTO totals " + cte + query),
        ):
            with self.subTest(dialect=dialect, sql=sql):
                expected = extract(cte + query, dialect)[0].fingerprint
                actual = extract(sql, dialect)[0].fingerprint
                self.assertEqual(actual.digest, expected.digest)
                self.assertEqual(actual.model, "orders")
                self.assertEqual(actual.filters, ("status = 'PAID'",))

    def test_wrapped_set_operation_does_not_yield_partial_metrics(self) -> None:
        union = (
            "SELECT SUM(amount) AS revenue FROM orders "
            "UNION ALL SELECT SUM(amount) AS revenue FROM returns"
        )
        for sql in (
            union,
            f"({union})",
            f"CREATE VIEW totals AS {union}",
            f"CREATE VIEW totals AS ({union})",
            f"INSERT INTO totals ({union})",
        ):
            with self.subTest(sql=sql), self.assertRaisesRegex(ValueError, "UNION"):
                extract(sql, "postgres")

    def test_no_aggregate_returns_nothing(self) -> None:
        self.assertEqual(extract("SELECT order_id FROM orders"), [])

    def test_ddl_returns_nothing(self) -> None:
        self.assertEqual(extract("CREATE TABLE t (id INT)"), [])

    def test_window_function_is_extracted(self) -> None:
        candidates = extract(
            "SELECT SUM(amount) OVER (PARTITION BY region_id ORDER BY dt) AS running FROM orders"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.aggregate, "sum")
        self.assertEqual(fingerprint.extras["window.1.partition_by"], "region_id")
        self.assertEqual(fingerprint.extras["window.1.order_by"], "dt ASC")
        self.assertEqual(fingerprint.extras["window.1.frame"], "DEFAULT")
        self.assertNotIn("COLUMN(", " ".join(fingerprint.extras.values()))

    def test_window_partition_change_changes_digest(self) -> None:
        first = extract("SELECT SUM(amount) OVER (PARTITION BY region_id) AS running FROM orders")[
            0
        ].fingerprint
        second = extract("SELECT SUM(amount) OVER (PARTITION BY shop_id) AS running FROM orders")[
            0
        ].fingerprint
        self.assertNotEqual(first.digest, second.digest)

    def test_window_frame_is_canonical(self) -> None:
        candidates = extract(
            "SELECT SUM(amount) OVER ("
            "PARTITION BY region_id ORDER BY dt "
            "ROWS BETWEEN 6 PRECEDING AND CURRENT ROW"
            ") AS running FROM orders"
        )
        self.assertEqual(
            candidates[0].fingerprint.extras["window.1.frame"],
            "ROWS BETWEEN 6 PRECEDING AND CURRENT ROW",
        )

    def test_window_without_partition_and_desc_order(self) -> None:
        candidates = extract("SELECT SUM(amount) OVER (ORDER BY dt DESC) AS running FROM orders")
        extras = candidates[0].fingerprint.extras
        self.assertNotIn("window.1.partition_by", extras)
        self.assertEqual(extras["window.1.order_by"], "dt DESC")
        self.assertEqual(extras["window.1.frame"], "DEFAULT")

    def test_multiple_windows_are_indexed(self) -> None:
        candidates = extract(
            "SELECT "
            "SUM(amount) OVER (PARTITION BY region_id) / "
            "SUM(amount) OVER (PARTITION BY shop_id) AS ratio "
            "FROM orders"
        )
        extras = candidates[0].fingerprint.extras
        self.assertEqual(extras["window.1.partition_by"], "region_id")
        self.assertEqual(extras["window.2.partition_by"], "shop_id")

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

    def test_six_data_warehouse_dialects_extract_same_core(self) -> None:
        sql = "SELECT SUM(amount) AS s FROM orders WHERE status = 'PAID'"
        for dialect in ("hive", "doris", "presto", "clickhouse", "spark", "trino"):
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
        self.assertEqual(fingerprint.time_grain, "rolling_30d")
        self.assertEqual(fingerprint.time_column, "dt")

    def test_rolling_window_with_group_goes_to_extras(self) -> None:
        candidates = extract(
            "SELECT date_trunc('month', dt) AS m, SUM(x) AS s "
            "FROM t WHERE dt >= date_sub(current_date, 30) GROUP BY 1"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.time_grain, "month")
        self.assertEqual(fingerprint.extras["rolling_window"], "rolling_30d")

    def test_fractional_rolling_window_is_not_truncated(self) -> None:
        fractional = extract(
            "SELECT SUM(x) AS s FROM t WHERE dt >= current_date - interval '1.5 days'",
            dialect="postgres",
        )[0].fingerprint
        self.assertEqual(fractional.time_grain, "none")
        self.assertNotIn("rolling_window", fractional.extras)
        self.assertIn("1.5", fractional.filters[0])
        whole = extract(
            "SELECT SUM(x) AS s FROM t WHERE dt >= current_date - interval '1 days'",
            dialect="postgres",
        )[0].fingerprint
        self.assertEqual(whole.time_grain, "rolling_1d")
        self.assertNotEqual(fractional.digest, whole.digest)

    def test_cte_filters_are_propagated(self) -> None:
        candidates = extract(
            "WITH base AS ("
            "SELECT order_id, paid_amount, pay_date FROM orders "
            "WHERE pay_status = 'PAID' AND dt >= '2020-01-01'"
            ") "
            "SELECT SUM(paid_amount) AS gmv FROM base"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.model, "orders")
        self.assertEqual(
            fingerprint.filters,
            ("dt >= '2020-01-01'", "pay_status = 'PAID'"),
        )

    def test_nested_cte_filters_and_joins_are_propagated(self) -> None:
        candidates = extract(
            "WITH base AS ("
            "SELECT order_id, paid_amount, pay_date, region_id FROM orders "
            "WHERE pay_status = 'PAID'"
            "), enriched AS ("
            "SELECT b.*, r.region_name FROM base b "
            "LEFT JOIN regions r ON b.region_id = r.region_id "
            "WHERE b.paid_amount > 0"
            ") "
            "SELECT date_trunc('month', pay_date) AS m, SUM(paid_amount) AS gmv "
            "FROM enriched GROUP BY date_trunc('month', pay_date)"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.model, "orders")
        self.assertEqual(fingerprint.time_grain, "month")
        self.assertIn("paid_amount > 0", fingerprint.filters)
        self.assertIn("pay_status = 'PAID'", fingerprint.filters)
        self.assertEqual(
            fingerprint.joins, ("left join regions ON `@source1`.region_id = `regions`.region_id",)
        )
        self.assertEqual(
            candidates[0].legacy_joins, ("left join regions ON b.region_id = r.region_id",)
        )

    def test_join_between_two_ctes_propagates_both_filters(self) -> None:
        candidates = extract(
            "WITH a AS (SELECT id, x FROM t1 WHERE a = 1), "
            "b AS (SELECT id, y FROM t2 WHERE b = 2) "
            "SELECT SUM(a.x) AS total FROM a JOIN b ON a.id = b.id"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.model, "t1")
        self.assertEqual(fingerprint.filters, ("a = 1", "b = 2"))
        self.assertEqual(fingerprint.joins, ("join @source2(t2) ON `@source1`.id = `@source2`.id",))
        self.assertEqual(candidates[0].legacy_joins, ("join b ON a.id = b.id",))

    def test_subquery_filters_are_propagated(self) -> None:
        candidates = extract(
            "SELECT SUM(x) AS total FROM ("
            "SELECT x FROM t WHERE dt >= date_sub(current_date, 7) AND status = 'OK'"
            ") sub"
        )
        fingerprint = candidates[0].fingerprint
        self.assertEqual(fingerprint.model, "t")
        self.assertEqual(fingerprint.time_grain, "rolling_7d")
        self.assertEqual(fingerprint.time_column, "dt")
        self.assertIn("status = 'OK'", fingerprint.filters)

    def test_cte_group_alias_resolves_grain(self) -> None:
        candidates = extract(
            "WITH monthly AS ("
            "SELECT date_trunc('month', pay_date) AS pay_month, "
            "SUM(paid_amount) AS paid FROM orders WHERE pay_status = 'PAID' "
            "GROUP BY date_trunc('month', pay_date)"
            ") "
            "SELECT pay_month, SUM(paid) AS gmv FROM monthly GROUP BY pay_month"
        )
        gmv = next(item.fingerprint for item in candidates if item.fingerprint.metric == "gmv")
        self.assertEqual(gmv.time_grain, "month")
        self.assertEqual(gmv.time_column, "pay_date")

    def test_cte_rename_does_not_change_digest(self) -> None:
        first = extract(
            "WITH base AS (SELECT SUM(x) AS s FROM t WHERE status = 'OK') "
            "SELECT SUM(s) AS total FROM base"
        )[0].fingerprint
        second = extract(
            "WITH renamed AS (SELECT SUM(x) AS s FROM t WHERE status = 'OK') "
            "SELECT SUM(s) AS total FROM renamed"
        )[0].fingerprint
        self.assertEqual(first.digest, second.digest)

    def test_cte_filter_change_changes_digest(self) -> None:
        first = extract(
            "WITH base AS (SELECT paid_amount FROM orders WHERE pay_status = 'PAID') "
            "SELECT SUM(paid_amount) AS gmv FROM base"
        )[0].fingerprint
        second = extract(
            "WITH base AS (SELECT paid_amount FROM orders WHERE pay_status = 'REFUNDED') "
            "SELECT SUM(paid_amount) AS gmv FROM base"
        )[0].fingerprint
        self.assertNotEqual(first.digest, second.digest)

    def test_union_cte_raises_semantic_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "UNION"):
            extract(
                "WITH all_orders AS ("
                "SELECT order_id, paid_amount FROM orders WHERE pay_status = 'PAID' "
                "UNION ALL "
                "SELECT order_id, paid_amount FROM archived_orders WHERE pay_status = 'PAID'"
                ") "
                "SELECT SUM(paid_amount) AS gmv FROM all_orders"
            )

    def test_query_shape_extras_are_structured_and_keep_shared_cte_paths(self) -> None:
        fingerprint = extract(
            "WITH base AS ("
            "SELECT o.id FROM orders o LEFT JOIN refunds r ON o.id = r.order_id"
            ") "
            "SELECT COUNT(*) AS total FROM base b1 "
            "JOIN base b2 ON b1.id = b2.id "
            "CROSS JOIN regions g CROSS JOIN regions g "
            "QUALIFY ROW_NUMBER() OVER (ORDER BY b1.id) <= 3",
            dialect="postgres",
        )[0].fingerprint
        expected_order = [
            "FROM orders",
            'left join refunds ON "orders".id = "refunds".order_id',
        ]
        self.assertEqual(
            json.loads(fingerprint.extras[JOIN_ORDER_KEY]),
            {"1": expected_order, "2": expected_order},
        )
        self.assertEqual(
            json.loads(fingerprint.extras[JOIN_REPEATS_KEY]),
            {"top": {"cross join regions": 2}},
        )
        self.assertEqual(
            json.loads(fingerprint.extras[QUALIFY_KEY]),
            {"top": "ROW_NUMBER() OVER (ORDER BY id) <= 3"},
        )
        self.assertEqual(json.loads(fingerprint.extras[SELECT_DISTINCT_KEY]), {})


if __name__ == "__main__":
    unittest.main()
