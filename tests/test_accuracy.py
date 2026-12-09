"""Synthetic SQL verdict corpus, runnable against either the release or working tree."""

from __future__ import annotations

import json
import unittest
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from metriccontract.checker import check_contract, init_from_paths
from metriccontract.config import write_contract_file

from .helpers import remove_scratch, scratch_dir, write

FILE = "sql/orders.sql"
OTHER_FILE = "sql/refunds.sql"


@dataclass(frozen=True)
class Expected:
    status: str
    metric: str = "order_total"
    fields: tuple[tuple[str, str], ...] = ()
    diagnostic: str = ""


@dataclass(frozen=True)
class Case:
    name: str
    dialect: str
    baseline: dict[str, str]
    current: dict[str, str]
    expected: tuple[Expected, ...]
    imports: tuple[str, ...] = ()
    legacy: bool = False


@dataclass(frozen=True)
class Verdict:
    status: str
    fields: tuple[tuple[str, str], ...]
    message: str


def query(
    expression: str = "SUM(gross_amount)",
    *,
    source: str = "demo_orders",
    suffix: str = "",
) -> str:
    return f"SELECT {expression} AS order_total FROM {source} {suffix};\n"


def pair(name: str, baseline: str, current: str, expected: Expected, dialect: str = "hive") -> Case:
    return Case(name, dialect, {FILE: baseline}, {FILE: current}, (expected,))


def drift(*fields: tuple[str, str], metric: str = "order_total") -> Expected:
    return Expected("drift", metric, tuple(sorted(fields)))


def equivalent_and_drift_cases(dialect: str) -> tuple[Case, ...]:
    baseline = query(suffix="WHERE region_id IN (10, 20) AND pay_status = 'PAID'")
    return (
        pair(
            "aliases-and-formatting",
            query(),
            "/* synthetic */ Select\n SuM(source.gross_amount) AS ORDER_TOTAL FROM demo_orders source;",
            Expected("pass"),
            dialect,
        ),
        pair(
            "filter-order",
            baseline,
            query(suffix="WHERE 'PAID' = pay_status AND region_id IN (20, 10)"),
            Expected("pass"),
            dialect,
        ),
        pair(
            "filter-widened",
            baseline,
            query(suffix="WHERE region_id IN (10, 20, 30) AND pay_status = 'PAID'"),
            drift(("filters", "breaking")),
            dialect,
        ),
        pair(
            "comparison-direction",
            query(suffix="WHERE gross_amount > 10"),
            query(suffix="WHERE gross_amount < 10"),
            drift(("filters", "breaking")),
            dialect,
        ),
        pair(
            "aggregation-input",
            query(),
            query("SUM(net_amount)"),
            drift(("expression", "warn")),
            dialect,
        ),
        pair(
            "deduplication",
            query("COUNT(DISTINCT order_id)"),
            query("COUNT(order_id)"),
            drift(("aggregate", "warn"), ("distinct_keys", "warn"), ("expression", "warn")),
            dialect,
        ),
    )


def matching_cases() -> tuple[Case, ...]:
    gross = query()
    net = query("SUM(net_amount)")
    refund = query("SUM(refund_amount)", source="demo_refunds")
    gross_changed = query("SUM(adjusted_amount)")
    net_changed = query("SUM(after_tax_amount)")
    refund_changed = query("SUM(settled_amount)", source="demo_refunds")
    first_passed = Expected("pass")
    second_passed = Expected("pass", "order_total_2")
    first_missing = Expected("missing", fields=(("metric", "warn"),))
    second_missing = Expected("missing", "order_total_2", (("metric", "warn"),))
    ambiguous = (
        Expected("error", diagnostic="匹配有歧义"),
        Expected("error", "order_total_2", diagnostic="匹配有歧义"),
    )
    return (
        Case(
            "same-alias-reordered",
            "hive",
            {FILE: gross + net},
            {FILE: net + gross},
            (first_passed, second_passed),
        ),
        Case(
            "same-alias-one-drift-legacy",
            "hive",
            {FILE: gross + net},
            {FILE: net_changed + gross},
            (first_passed, drift(("expression", "warn"), metric="order_total_2")),
            legacy=True,
        ),
        Case(
            "same-alias-two-known-models",
            "hive",
            {FILE: gross + refund},
            {FILE: refund_changed + gross_changed},
            (drift(("expression", "warn")), drift(("expression", "warn"), metric="order_total_2")),
        ),
        Case(
            "same-alias-two-ambiguous",
            "hive",
            {FILE: gross + net},
            {FILE: net_changed + gross_changed},
            ambiguous,
        ),
        Case(
            "same-alias-one-unidentified",
            "hive",
            {FILE: gross + net},
            {FILE: gross_changed},
            ambiguous,
        ),
        Case(
            "same-alias-identifiable-removal",
            "hive",
            {FILE: gross + net},
            {FILE: gross},
            (first_passed, second_missing),
        ),
        Case(
            "partial-import-same-alias-other-file",
            "hive",
            {FILE: gross, OTHER_FILE: refund},
            {FILE: gross, OTHER_FILE: refund},
            (Expected("unscanned", diagnostic="不在本次"), second_passed),
            imports=(OTHER_FILE,),
        ),
        Case(
            "confirmed-deletion-same-alias-in-other-file",
            "hive",
            {FILE: gross, OTHER_FILE: gross},
            {OTHER_FILE: gross},
            (first_missing, second_passed),
        ),
        Case(
            "confirmed-missing-alias-in-scanned-file",
            "hive",
            {FILE: gross, OTHER_FILE: gross},
            {FILE: "SELECT gross_amount FROM demo_orders;", OTHER_FILE: gross},
            (first_missing, second_passed),
        ),
    )


def cases() -> tuple[Case, ...]:
    gross = query()
    return (
        *(
            case
            for dialect in ("hive", "doris", "presto", "clickhouse")
            for case in equivalent_and_drift_cases(dialect)
        ),
        pair("spark-smoke", gross, gross, Expected("pass"), "spark"),
        pair("trino-smoke", gross, gross, Expected("pass"), "trino"),
        pair(
            "and-parentheses",
            query(suffix="WHERE (a = 1 AND b = 2)"),
            query(suffix="WHERE b = 2 AND a = 1"),
            Expected("pass"),
        ),
        pair(
            "arithmetic-precedence",
            query("SUM((gross_amount + fee_amount) * tax_rate)"),
            query("SUM(gross_amount + fee_amount * tax_rate)"),
            drift(("expression", "warn")),
        ),
        pair(
            "negated-boolean-precedence",
            query(suffix="WHERE NOT (a = 1 OR b = 2)"),
            query(suffix="WHERE NOT a = 1 OR b = 2"),
            drift(("filters", "breaking")),
        ),
        pair(
            "text-spaces",
            query(suffix="WHERE region_name = 'New  Area'"),
            query(suffix="WHERE region_name = 'New Area'"),
            drift(("filters", "breaking")),
        ),
        pair(
            "text-leading-zero",
            query(suffix="WHERE region_code = '001'"),
            query(suffix="WHERE region_code = '1'"),
            drift(("filters", "breaking")),
        ),
        pair(
            "cte-filter",
            "WITH cleaned AS (SELECT * FROM demo_orders WHERE a = 1) " + query(source="cleaned"),
            "WITH cleaned AS (SELECT * FROM demo_orders WHERE a = 2) " + query(source="cleaned"),
            drift(("filters", "breaking")),
        ),
        pair(
            "subquery-filter",
            query(source="(SELECT * FROM demo_orders WHERE a = 1) source_data"),
            query(source="(SELECT * FROM demo_orders WHERE a = 2) source_data"),
            drift(("filters", "breaking")),
        ),
        pair(
            "time-grain",
            query(suffix="GROUP BY pay_date"),
            query(suffix="GROUP BY SUBSTR(pay_date, 1, 7)"),
            drift(("time_grain", "breaking")),
        ),
        pair(
            "time-column",
            query(suffix="GROUP BY pay_date"),
            query(suffix="GROUP BY order_date"),
            drift(("time_column", "breaking")),
        ),
        pair(
            "rolling-window",
            query(suffix="WHERE dt >= DATE_SUB(CURRENT_DATE, 30)"),
            query(suffix="WHERE dt >= DATE_SUB(CURRENT_DATE, 7)"),
            drift(("filters", "breaking"), ("time_grain", "breaking")),
        ),
        pair(
            "window-partition",
            query("SUM(gross_amount) OVER (PARTITION BY region_id)"),
            query("SUM(gross_amount) OVER (PARTITION BY channel_id)"),
            drift(("expression", "warn")),
        ),
        pair(
            "window-frame",
            query(
                "SUM(gross_amount) OVER (ORDER BY pay_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)"
            ),
            query(
                "SUM(gross_amount) OVER (ORDER BY pay_date ROWS BETWEEN 5 PRECEDING AND CURRENT ROW)"
            ),
            drift(("expression", "warn")),
        ),
        *matching_cases(),
        pair(
            "sql-parse-error",
            gross,
            "SELECT SUM(\nFROM demo_orders",
            Expected("error", diagnostic="解析"),
        ),
        pair(
            "unsupported-derived-union",
            gross,
            query(
                source="(SELECT gross_amount FROM demo_orders UNION ALL SELECT gross_amount FROM demo_archive) source_data"
            ),
            Expected("error", diagnostic="暂不支持"),
        ),
        pair(
            "unsupported-result-union",
            gross,
            gross.strip().rstrip(";") + " UNION ALL " + query(source="demo_archive"),
            Expected("error", diagnostic="暂不支持"),
        ),
    )


def observe(case: Case, root: Path) -> dict[str, Verdict]:
    path = root / "metriccontract.yaml"
    for name, sql in case.baseline.items():
        write(root / name, sql)
    contract, scan = init_from_paths([root / "sql"], dialect=case.dialect, output_path=path)
    if not contract.metrics or any(issue.severity == "error" for issue in scan.issues):
        raise AssertionError(f"Invalid baseline fixture: {case.dialect}/{case.name}: {scan.issues}")
    if case.legacy:
        for metric in contract.metrics:
            metric.sql_alias = None
    write_contract_file(path, contract)
    for name in case.baseline.keys() - case.current.keys():
        (root / name).unlink()
    for name, sql in case.current.items():
        write(root / name, sql)
    imports = [root / name for name in case.imports]
    report = check_contract(path, path_override=imports or None)
    return {
        item.metric: Verdict(
            item.status,
            tuple(
                sorted(
                    (change.field, change.severity.value)
                    for change in item.diff.changes
                    if change.severity.value != "info"
                )
            )
            if item.diff
            else (),
            item.message or "",
        )
        for item in report.items
        if item.status != "new"
    }


def measure() -> dict[str, object]:
    counts: Counter[str] = Counter()
    by_dialect: Counter[str] = Counter()
    failures: list[str] = []
    for case in cases():
        by_dialect[case.dialect] += 1
        root = scratch_dir("accuracy")
        try:
            verdicts = observe(case, root)
        finally:
            remove_scratch(root)
        counts.update("actual_" + verdict.status for verdict in verdicts.values())
        key = f"{case.dialect}/{case.name}"
        if verdicts.keys() - {expected.metric for expected in case.expected}:
            failures.append(f"{key}: unexpected registered verdicts")
        for expected in case.expected:
            counts["expected_" + expected.status] += 1
            actual = verdicts.get(expected.metric, Verdict("absent", (), ""))
            if (
                actual.status == expected.status
                and actual.fields == expected.fields
                and expected.diagnostic in actual.message
            ):
                continue
            if expected.status in {"error", "unscanned"}:
                counts["unverified_misclassified"] += 1
                if actual.status == "pass":
                    counts["unverified_as_pass"] += 1
            elif expected.status == "pass":
                counts["false_positive"] += 1
            elif actual.status == "pass" or actual.status == "absent":
                counts["false_negative"] += 1
            else:
                counts["wrong_verdict_or_fields"] += 1
            failures.append(
                f"{key}/{expected.metric}: expected {expected.status} {expected.fields} "
                f"{expected.diagnostic}, got {actual.status} {actual.fields} {actual.message}"
            )
    return {
        "cases": sum(by_dialect.values()),
        "dialects": dict(by_dialect),
        "counts": dict(counts),
        "failures": failures,
    }


class AccuracyCorpusTest(unittest.TestCase):
    def test_fixed_labeled_corpus(self) -> None:
        result = measure()
        self.assertGreaterEqual(result["cases"], 40)
        self.assertEqual(result["failures"], [], json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    print(json.dumps(measure(), ensure_ascii=False, indent=2))
