from __future__ import annotations

import unittest

from metriccontract.diff.engine import compare_documents, compare_fingerprints
from metriccontract.errors import DiffError
from metriccontract.models import MetricFingerprint, Severity, SeverityRules


def base(**updates: object) -> MetricFingerprint:
    values = {
        "metric": "gmv_daily",
        "model": "orders",
        "aggregate": "sum",
        "expression": "SUM(paid_amount)",
        "filters": ("pay_status = 'PAID'",),
        "time_grain": "day",
        "time_column": "pay_date",
        "distinct_keys": (),
        "joins": (),
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "extras": {},
    }
    values.update(updates)
    return MetricFingerprint(**values)  # type: ignore[arg-type]


def fields(diff) -> dict[str, Severity]:
    return {change.field: change.severity for change in diff.changes}


class DiffTest(unittest.TestCase):
    def test_identical_fingerprints_have_no_changes(self) -> None:
        diff = compare_fingerprints(base(), base())
        self.assertEqual(diff.changes, [])
        self.assertFalse(diff.has_warn_or_breaking)

    def test_filter_added_is_breaking(self) -> None:
        diff = compare_fingerprints(
            base(),
            base(filters=("pay_status = 'PAID'", "dt >= '2020-01-01'")),
        )
        self.assertEqual(fields(diff)["filters"], Severity.BREAKING)

    def test_filter_removed_is_breaking(self) -> None:
        diff = compare_fingerprints(
            base(filters=("a = 1", "b = 2")),
            base(filters=("a = 1",)),
        )
        self.assertEqual(fields(diff)["filters"], Severity.BREAKING)

    def test_time_grain_change_is_breaking(self) -> None:
        diff = compare_fingerprints(base(), base(time_grain="week"))
        self.assertEqual(fields(diff)["time_grain"], Severity.BREAKING)

    def test_time_column_change_is_breaking(self) -> None:
        diff = compare_fingerprints(base(), base(time_column="created_at"))
        self.assertEqual(fields(diff)["time_column"], Severity.BREAKING)

    def test_expression_change_is_warn(self) -> None:
        diff = compare_fingerprints(base(), base(expression="SUM(order_amount)"))
        self.assertEqual(fields(diff)["expression"], Severity.WARN)

    def test_aggregate_change_is_warn(self) -> None:
        diff = compare_fingerprints(base(), base(aggregate="avg"))
        self.assertEqual(fields(diff)["aggregate"], Severity.WARN)

    def test_distinct_keys_change_is_warn(self) -> None:
        diff = compare_fingerprints(base(), base(distinct_keys=("order_id",)))
        self.assertEqual(fields(diff)["distinct_keys"], Severity.WARN)

    def test_joins_change_is_warn(self) -> None:
        diff = compare_fingerprints(
            base(),
            base(joins=("left join regions ON region_id = region_id",)),
        )
        self.assertEqual(fields(diff)["joins"], Severity.WARN)

    def test_currency_change_is_breaking(self) -> None:
        diff = compare_fingerprints(base(), base(currency="USD"))
        self.assertEqual(fields(diff)["currency"], Severity.BREAKING)

    def test_timezone_change_is_breaking(self) -> None:
        diff = compare_fingerprints(base(), base(timezone="UTC"))
        self.assertEqual(fields(diff)["timezone"], Severity.BREAKING)

    def test_extras_change_is_info(self) -> None:
        diff = compare_fingerprints(base(), base(extras={"refund_policy": "excluded"}))
        self.assertEqual(fields(diff)["extras.refund_policy"], Severity.INFO)

    def test_model_change_is_warn(self) -> None:
        diff = compare_fingerprints(base(), base(model="orders_v2"))
        self.assertEqual(fields(diff)["model"], Severity.WARN)

    def test_sequence_order_is_not_a_change(self) -> None:
        diff = compare_fingerprints(
            base(filters=("b = 2", "a = 1")),
            base(filters=("a = 1", "b = 2")),
        )
        self.assertNotIn("filters", fields(diff))

    def test_severity_override(self) -> None:
        rules = SeverityRules(filters=Severity.WARN)
        diff = compare_fingerprints(
            base(),
            base(filters=("pay_status = 'PAID'", "dt >= '2020-01-01'")),
            rules=rules,
        )
        self.assertEqual(fields(diff)["filters"], Severity.WARN)

    def test_max_severity(self) -> None:
        diff = compare_fingerprints(
            base(),
            base(expression="SUM(order_amount)", time_grain="week"),
        )
        self.assertEqual(diff.max_severity, Severity.BREAKING)
        self.assertEqual(diff.counts()["breaking"], 1)
        self.assertEqual(diff.counts()["warn"], 1)

    def test_new_metric_is_info(self) -> None:
        diffs = compare_documents([], [base(metric="new_metric")])
        self.assertEqual(len(diffs), 1)
        self.assertTrue(diffs[0].new_metric)
        self.assertEqual(diffs[0].max_severity, Severity.INFO)

    def test_removed_metric_is_warn(self) -> None:
        diffs = compare_documents([base(metric="old_metric")], [])
        self.assertEqual(len(diffs), 1)
        self.assertTrue(diffs[0].removed_metric)
        self.assertEqual(diffs[0].max_severity, Severity.WARN)

    def test_documents_pair_by_metric_name(self) -> None:
        diffs = compare_documents(
            [base(metric="a"), base(metric="b")],
            [base(metric="b"), base(metric="a", time_grain="week")],
        )
        self.assertEqual([item.metric for item in diffs], ["a", "b"])
        self.assertEqual(fields(diffs[0])["time_grain"], Severity.BREAKING)
        self.assertNotIn("time_grain", fields(diffs[1]))

    def test_duplicate_metric_names_are_rejected(self) -> None:
        with self.assertRaises(DiffError) as caught:
            compare_documents([base(metric="m"), base(metric="m")], [base(metric="m")])
        self.assertIn("m", str(caught.exception))
        with self.assertRaises(DiffError):
            compare_documents([base(metric="m")], [base(metric="m"), base(metric="m")])

    def test_digest_changes_after_semantic_change(self) -> None:
        self.assertNotEqual(base().digest, base(time_grain="week").digest)


if __name__ == "__main__":
    unittest.main()
