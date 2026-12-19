from __future__ import annotations

import unittest

from sqlglot import exp

from metriccontract.extract.normalizer import (
    column_names,
    infer_grain_from_expression,
    infer_rolling_window,
    infer_time_column_from_predicates,
    normalize_expression,
    normalize_fingerprint,
    normalize_join_text,
    normalize_predicate,
    parse_expression,
    split_conjunction,
)
from metriccontract.models import MetricFingerprint


class NormalizerTest(unittest.TestCase):
    def test_whitespace_and_case_are_noise(self) -> None:
        self.assertEqual(normalize_expression("sum( x )"), "SUM(x)")
        self.assertEqual(normalize_expression("SUM(x)"), "SUM(x)")

    def test_table_qualifier_is_noise_for_filters(self) -> None:
        self.assertEqual(
            normalize_expression("o.pay_status = 'PAID'"),
            normalize_expression("pay_status = 'PAID'"),
        )

    def test_and_order_is_ignored(self) -> None:
        self.assertEqual(
            normalize_expression("a = 1 AND b = 2"),
            normalize_expression("b = 2 and a = 1"),
        )

    def test_or_order_is_ignored(self) -> None:
        self.assertEqual(
            normalize_expression("a = 1 OR b = 2"),
            normalize_expression("b = 2 or a = 1"),
        )

    def test_in_order_is_ignored(self) -> None:
        self.assertEqual(
            normalize_expression("status IN ('PAID','SHIPPED','NEW')"),
            normalize_expression("status in ('NEW','PAID','SHIPPED')"),
        )

    def test_numeric_literal_forms_are_equivalent(self) -> None:
        self.assertEqual(normalize_expression("amount = 1.0"), normalize_expression("amount = 1"))

    def test_large_numeric_literals_do_not_raise(self) -> None:
        self.assertEqual(
            normalize_expression("amount = 1000000000000000000000000000000"),
            "amount = 1000000000000000000000000000000",
        )
        self.assertEqual(
            normalize_expression("amount = 1e50"),
            "amount = " + "1" + "0" * 50,
        )
        self.assertEqual(normalize_expression("amount = 1e999999"), "amount = 1e999999")

    def test_high_precision_numeric_literals_are_not_rounded_together(self) -> None:
        self.assertEqual(
            normalize_expression("amount = 0.123456789012345678901234567890"),
            "amount = 0.12345678901234567890123456789",
        )
        self.assertEqual(
            normalize_expression("amount = 0.123456789012345678901234567891"),
            "amount = 0.123456789012345678901234567891",
        )

    def test_numeric_string_keeps_its_type_and_leading_zero(self) -> None:
        self.assertNotEqual(normalize_expression("id = '123'"), normalize_expression("id = 123"))
        self.assertNotEqual(normalize_expression("id = '001'"), normalize_expression("id = '1'"))

    def test_string_case_is_preserved(self) -> None:
        self.assertNotEqual(
            normalize_expression("status = 'PAID'"),
            normalize_expression("status = 'paid'"),
        )

    def test_date_cast_is_equivalent_to_string_literal(self) -> None:
        self.assertEqual(
            normalize_expression("dt >= date '2020-01-01'"),
            normalize_expression("dt >= '2020-01-01'"),
        )

    def test_equality_keeps_column_on_the_left(self) -> None:
        self.assertEqual(normalize_expression("'PAID' = status"), "status = 'PAID'")

    def test_parse_expression_rejects_empty(self) -> None:
        with self.assertRaises(ValueError):
            parse_expression("")

    def test_parse_expression_accepts_expression(self) -> None:
        node = exp.column("pay_date")
        self.assertIs(parse_expression(node), node)

    def test_parse_expression_rejects_non_expression(self) -> None:
        with self.assertRaises(ValueError):
            parse_expression("SELECT 1")

    def test_parentheses_are_noise(self) -> None:
        self.assertEqual(
            normalize_expression("(a = 1)"),
            normalize_expression("a = 1"),
        )

    def test_having_prefix_is_preserved(self) -> None:
        self.assertEqual(normalize_predicate("HAVING: SUM(x) > 1"), "having: SUM(x) > 1")

    def test_varchar_cast_is_removed(self) -> None:
        self.assertEqual(
            normalize_expression("cast('PAID' as varchar(10))"),
            normalize_expression("'PAID'"),
        )

    def test_non_date_cast_is_preserved(self) -> None:
        self.assertIn("INT", normalize_expression("cast(amount as int)"))

    def test_column_names_lower_option(self) -> None:
        node = parse_expression("a + B")
        self.assertEqual(column_names(node), ("a", "b"))
        self.assertEqual(column_names(node, lower=False), ("B", "a"))

    def test_split_conjunction(self) -> None:
        node = parse_expression("a = 1 AND b = 2")
        self.assertEqual(len(split_conjunction(node)), 2)
        self.assertEqual(len(split_conjunction(parse_expression("a = 1"))), 1)

    def test_fingerprint_digest_ignores_filter_order(self) -> None:
        first = MetricFingerprint(
            metric="gmv",
            aggregate="sum",
            expression="sum(amount)",
            filters=("a = 1", "b = 2"),
        )
        second = first.model_copy(update={"filters": ("b = 2", "a = 1")})
        self.assertEqual(first.digest, second.digest)

    def test_fingerprint_digest_ignores_extras_insertion_order(self) -> None:
        first = MetricFingerprint(metric="m", extras={"a": "1", "b": "2"})
        second = MetricFingerprint(metric="m", extras={"b": "2", "a": "1"})
        self.assertEqual(first.digest, second.digest)

    def test_fingerprint_normalization_sorts_filters(self) -> None:
        value = MetricFingerprint(
            metric="m",
            aggregate="sum",
            expression="sum( x )",
            filters=("b=2", "a=1"),
        )
        normalized = normalize_fingerprint(value)
        self.assertEqual(normalized.filters, ("a = 1", "b = 2"))
        self.assertEqual(normalized.expression, "SUM(x)")

    def test_legacy_combined_filter_keeps_its_conjunction_components(self) -> None:
        value = MetricFingerprint(filters=("a = 1 AND b = 2", "HAVING: SUM(x) > 1 AND SUM(y) > 2"))
        self.assertEqual(
            normalize_fingerprint(value).filters,
            ("a = 1", "b = 2", "having: SUM(x) > 1", "having: SUM(y) > 2"),
        )

    def test_join_normalization(self) -> None:
        self.assertEqual(
            normalize_join_text("LEFT DEMO_REGIONS ON o.region_id = r.region_id"),
            "left demo_regions ON o.region_id = r.region_id",
        )

    def test_join_without_condition_is_lowercased(self) -> None:
        self.assertEqual(normalize_join_text("LEFT  DEMO_REGIONS"), "left demo_regions")

    def test_grain_day_from_date_trunc(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("date_trunc('day', pay_date)"))
        self.assertEqual((grain, column), ("day", "pay_date"))

    def test_grain_month_from_date_trunc(self) -> None:
        grain, column = infer_grain_from_expression(
            parse_expression("date_trunc('month', pay_date)")
        )
        self.assertEqual((grain, column), ("month", "pay_date"))

    def test_grain_week_from_date_trunc(self) -> None:
        grain, column = infer_grain_from_expression(
            parse_expression("date_trunc('week', pay_date)")
        )
        self.assertEqual((grain, column), ("week", "pay_date"))

    def test_grain_from_substr_day(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("substr(dt, 1, 10)"))
        self.assertEqual((grain, column), ("day", "dt"))

    def test_grain_from_substr_month(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("substr(dt, 1, 7)"))
        self.assertEqual((grain, column), ("month", "dt"))

    def test_grain_from_substr_year(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("substr(dt, 1, 4)"))
        self.assertEqual((grain, column), ("year", "dt"))

    def test_grain_from_date_format(self) -> None:
        node = exp.Anonymous(
            this="date_format",
            expressions=[
                exp.column("pay_date"),
                exp.Literal.string("yyyy-MM-dd HH:mm"),
            ],
        )
        grain, column = infer_grain_from_expression(node)
        self.assertEqual((grain, column), ("minute", "pay_date"))

    def test_grain_from_date_format_hour_day_and_year(self) -> None:
        cases = [
            ("yyyy-MM-dd HH", "hour"),
            ("yyyy-MM-dd", "day"),
            ("yyyy", "year"),
        ]
        for pattern, expected in cases:
            with self.subTest(pattern=pattern):
                node = exp.Anonymous(
                    this="date_format",
                    expressions=[exp.column("pay_date"), exp.Literal.string(pattern)],
                )
                grain, column = infer_grain_from_expression(node)
                self.assertEqual((grain, column), (expected, "pay_date"))

    def test_grain_from_unquoted_date_trunc_unit(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("date_trunc(month, pay_date)"))
        self.assertEqual((grain, column), ("month", "pay_date"))

    def test_grain_from_date_trunc_without_column(self) -> None:
        grain, column = infer_grain_from_expression(
            parse_expression("date_trunc('month', current_date)")
        )
        self.assertEqual((grain, column), ("month", None))

    def test_grain_from_date_cast(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("cast(pay_date as date)"))
        self.assertEqual((grain, column), ("day", "pay_date"))

    def test_grain_from_alias(self) -> None:
        grain, column = infer_grain_from_expression(
            parse_expression("date_trunc('month', pay_date) AS m")
        )
        self.assertEqual((grain, column), ("month", "pay_date"))

    def test_grain_from_parenthesized_expression(self) -> None:
        grain, column = infer_grain_from_expression(
            parse_expression("(date_trunc('year', pay_date))")
        )
        self.assertEqual((grain, column), ("year", "pay_date"))

    def test_grain_from_direct_date_column(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("pay_date"))
        self.assertEqual((grain, column), ("day", "pay_date"))

    def test_grain_none_for_dimension(self) -> None:
        grain, column = infer_grain_from_expression(parse_expression("region_id"))
        self.assertEqual((grain, column), (None, None))

    def test_rolling_window_days(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= date_sub(current_date, 30)"]),
            "rolling_30d",
        )

    def test_rolling_window_normalized_date_add(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= DATE_ADD(CURRENT_DATE, 30 * -1)"]),
            "rolling_30d",
        )

    def test_rolling_window_between(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt BETWEEN date_sub(current_date, 29) AND current_date"]),
            "rolling_29d",
        )

    def test_rolling_window_interval(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= current_date - interval 12 month"]),
            "rolling_12m",
        )

    def test_rolling_window_interval_day(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= current_timestamp - interval 7 day"]),
            "rolling_7d",
        )

    def test_rolling_window_parenthesized_arithmetic(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= current_date - (7 + 3)"]),
            "rolling_10d",
        )

    def test_rolling_window_numeric_subtraction(self) -> None:
        self.assertEqual(
            infer_rolling_window(["dt >= current_date - 30"]),
            "rolling_30d",
        )

    def test_rolling_window_rejects_unsupported_interval_units(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 1 year"]))
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 1 week"]))

    def test_rolling_window_rejects_non_positive_or_invalid_intervals(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 0 day"]))
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 'oops' day"]))

    def test_rolling_window_rejects_fractional_intervals(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval '1.5 days'"]))
        self.assertIsNone(infer_rolling_window(["dt >= date_sub(current_date, 1.5)"]))
        self.assertIsNone(infer_rolling_window(["dt >= current_date - 1.5"]))

    def test_rolling_window_rejects_non_finite_intervals(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 'NaN' day"]))
        self.assertIsNone(infer_rolling_window(["dt >= current_date - interval 'Infinity' day"]))

    def test_no_rolling_window(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= '2020-01-01'"]))

    def test_future_date_add_is_not_a_lookback_window(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt >= date_add(current_date, 30)"]))

    def test_upper_bound_is_not_a_lookback_window(self) -> None:
        self.assertIsNone(infer_rolling_window(["dt <= date_sub(current_date, 30)"]))

    def test_time_column_from_filter(self) -> None:
        self.assertEqual(
            infer_time_column_from_predicates(["pay_date >= '2020-01-01'"]),
            "pay_date",
        )

    def test_time_column_skips_non_date_and_invalid_filters(self) -> None:
        self.assertIsNone(infer_time_column_from_predicates(["status = 'PAID'", "date ("]))

    def test_invalid_expression_falls_back_to_compact_text(self) -> None:
        self.assertEqual(normalize_expression("date ("), "DATE (")

    def test_fingerprint_normalization_handles_blank_optional_fields(self) -> None:
        value = MetricFingerprint(
            metric="m",
            expression="",
            currency="",
            timezone=" ",
            filters=("", "  "),
            joins=("",),
        )
        normalized = normalize_fingerprint(value)
        self.assertEqual(normalized.expression, "")
        self.assertIsNone(normalized.currency)
        self.assertIsNone(normalized.timezone)
        self.assertEqual(normalized.filters, ())
        self.assertEqual(normalized.joins, ())


if __name__ == "__main__":
    unittest.main()
