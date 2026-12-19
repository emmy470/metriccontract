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


def group_and_owner_cases() -> tuple[Case, ...]:
    joined = "FROM orders o JOIN refunds r ON o.id = r.order_id"
    total = f"SELECT SUM(o.amount) AS order_total {joined}"
    from_cte = (
        f"WITH Base AS (SELECT o.amount AS amount {joined}) "
        "SELECT SUM(snapshot.amount) AS order_total FROM BASE snapshot"
    )
    from_derived = (
        "SELECT SUM(incoming.qty) AS order_total FROM orders o "
        "JOIN (SELECT amount AS qty, order_id FROM refunds) incoming ON o.id = incoming.order_id"
    )
    self_join = (
        "SELECT SUM(newer.amount) AS order_total FROM orders newer "
        "JOIN orders older ON newer.previous_id = older.id"
    )
    grouping = drift(("extras.query.group_by", "breaking"))
    ownership = drift(("extras.metric.column_sources", "warn"))
    unresolved = Expected("error", diagnostic="无法确定列归属")
    return (
        *(
            pair(
                "qualified-group-owner-changed",
                f"{total} GROUP BY o.region_id",
                f"{total} GROUP BY r.region_id",
                grouping,
                dialect,
            )
            for dialect in ("hive", "tsql", "mysql", "postgres", "oracle")
        ),
        *(
            pair(
                "qualified-measure-owner-changed",
                total,
                total.replace("SUM(o.amount)", "SUM(r.amount)"),
                ownership,
                dialect,
            )
            for dialect in ("hive", "tsql", "mysql", "oracle")
        ),
        pair(
            "self-join-column-role",
            self_join,
            self_join.replace("SUM(newer", "SUM(older"),
            ownership,
        ),
        pair(
            "self-join-alias-rename",
            self_join,
            self_join.replace("newer", "active").replace("older", "archived"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "cte-name-case",
            from_cte,
            from_cte.replace("FROM BASE", "FROM base"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "cte-column-owner",
            from_cte,
            from_cte.replace("SELECT o.amount", "SELECT r.amount"),
            ownership,
            "postgres",
        ),
        pair(
            "derived-table-alias-rename",
            from_derived,
            from_derived.replace("incoming", "renamed"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "derived-table-replaced",
            from_derived,
            from_derived.replace("FROM refunds", "FROM credits"),
            drift(("extras.metric.column_sources", "warn"), ("joins", "warn")),
            "postgres",
        ),
        pair(
            "unqualified-group-owner",
            f"{total} GROUP BY o.region_id",
            f"{total} GROUP BY region_id",
            unresolved,
            "postgres",
        ),
        pair(
            "qualified-name-with-wrong-schema",
            "SELECT SUM(east.orders.amount) AS order_total "
            "FROM east.orders JOIN refunds r ON orders.id = r.order_id",
            "SELECT SUM(west.orders.amount) AS order_total "
            "FROM east.orders JOIN refunds r ON orders.id = r.order_id",
            unresolved,
            "postgres",
        ),
        pair(
            "derived-table-column-alias-list",
            from_derived,
            from_derived.replace(") incoming ON", ") incoming(qty, order_id) ON"),
            unresolved,
            "postgres",
        ),
        pair(
            "group-output-alias-may-clash-with-source-column",
            "SELECT LOWER('ALL') AS region_id, SUM(amount) AS order_total FROM orders GROUP BY LOWER('ALL')",
            "SELECT LOWER('ALL') AS region_id, SUM(amount) AS order_total FROM orders GROUP BY region_id",
            grouping,
            "postgres",
        ),
        pair(
            "group-output-alias-projection-changed",
            'SELECT region_id AS "bucket", SUM(amount) AS order_total FROM orders GROUP BY bucket',
            'SELECT channel_id AS "bucket", SUM(amount) AS order_total FROM orders GROUP BY bucket',
            grouping,
            "postgres",
        ),
        pair(
            "join-in-parenthesized-source-is-not-flattened",
            total,
            "SELECT SUM(o.amount) AS order_total "
            "FROM (orders o JOIN refunds r ON o.id = r.order_id)",
            unresolved,
            "postgres",
        ),
        *(
            pair(
                f"complex-group-{clause}",
                query(suffix="GROUP BY region_id"),
                query(suffix=f"GROUP BY {clause} (region_id)"),
                Expected("error", diagnostic="暂不支持复杂 GROUP BY"),
                "postgres",
            )
            for clause in ("ROLLUP", "CUBE", "GROUPING SETS")
        ),
    )


def source_row_cases() -> tuple[Case, ...]:
    distinct = (
        "WITH source_data AS (SELECT DISTINCT gross_amount, order_id FROM demo_orders) "
        "SELECT SUM(gross_amount) AS order_total FROM source_data"
    )
    limited = query(
        source="(SELECT gross_amount, order_id FROM demo_orders "
        "ORDER BY order_id LIMIT 10 OFFSET 2) source_data"
    )
    joined = (
        "WITH first_source AS (SELECT gross_amount, order_id FROM demo_orders LIMIT 10), "
        "second_source AS (SELECT gross_amount, order_id FROM demo_orders LIMIT 20) "
        "SELECT SUM(left_source.gross_amount) AS order_total FROM first_source left_source "
        "JOIN second_source right_source ON left_source.order_id = right_source.order_id"
    )
    dedupe = drift(("extras.query.source_distinct", "breaking"))
    slice_change = drift(("extras.query.source_slice", "breaking"))
    return (
        pair(
            "source-distinct-removed",
            distinct,
            distinct.replace("DISTINCT ", ""),
            dedupe,
            "postgres",
        ),
        pair("source-distinct-added", distinct.replace("DISTINCT ", ""), distinct, dedupe, "hive"),
        pair(
            "source-distinct-projection-changed",
            distinct,
            distinct.replace(", order_id", ""),
            dedupe,
            "postgres",
        ),
        pair(
            "source-distinct-projection-reordered",
            distinct,
            distinct.replace("gross_amount, order_id", "order_id, gross_amount"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "source-distinct-wildcard-removed",
            query(source="(SELECT DISTINCT * FROM demo_orders) source_data"),
            query(source="(SELECT * FROM demo_orders) source_data"),
            dedupe,
            "postgres",
        ),
        pair(
            "source-distinct-on-unresolved",
            distinct,
            distinct.replace("DISTINCT ", "DISTINCT ON (order_id) "),
            Expected("error", diagnostic="DISTINCT ON"),
            "postgres",
        ),
        *(
            pair(
                f"source-slice-{name}",
                limited,
                limited.replace(before, after),
                slice_change,
                "postgres",
            )
            for name, before, after in (
                ("limit", "LIMIT 10", "LIMIT 20"),
                ("offset", "OFFSET 2", "OFFSET 3"),
                ("sort-direction", "ORDER BY order_id", "ORDER BY order_id DESC"),
                ("null-order", "ORDER BY order_id", "ORDER BY order_id NULLS FIRST"),
                ("slice-removed", " LIMIT 10 OFFSET 2", ""),
            )
        ),
        pair(
            "source-slice-ordinal-or-column",
            limited,
            limited.replace("ORDER BY order_id", "ORDER BY 2 ASC NULLS LAST"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "source-slice-sort-through-projection",
            limited,
            limited.replace(
                "order_id FROM demo_orders ORDER BY order_id",
                "order_id AS sort_key FROM demo_orders ORDER BY sort_key",
            ),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "source-slices-stay-with-their-join-input",
            joined,
            joined.replace("LIMIT 10),", "LIMIT 20),").replace(
                "LIMIT 20) SELECT", "LIMIT 10) SELECT"
            ),
            slice_change,
            "postgres",
        ),
        pair(
            "source-slice-only-used-ctes",
            "WITH unused AS (SELECT gross_amount FROM demo_orders LIMIT 10) " + query(),
            "WITH unused AS (SELECT DISTINCT gross_amount FROM demo_orders LIMIT 20) " + query(),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "mysql-source-slice-offset-equivalent",
            limited,
            limited.replace("LIMIT 10 OFFSET 2", "LIMIT 2, 10"),
            Expected("pass"),
            "mysql",
        ),
        pair(
            "tsql-source-top-drift",
            query(source="(SELECT TOP (10) gross_amount FROM demo_orders) source_data"),
            query(source="(SELECT TOP (20) gross_amount FROM demo_orders) source_data"),
            slice_change,
            "tsql",
        ),
        pair(
            "oracle-source-fetch-drift",
            limited.replace("LIMIT 10 OFFSET 2", "OFFSET 2 ROWS FETCH NEXT 10 ROWS ONLY"),
            limited.replace("LIMIT 10 OFFSET 2", "OFFSET 2 ROWS FETCH NEXT 20 ROWS ONLY"),
            slice_change,
            "oracle",
        ),
        pair(
            "source-slice-ordinal-with-wildcard-unresolved",
            limited,
            limited.replace("gross_amount, order_id", "*").replace(
                "ORDER BY order_id", "ORDER BY 1"
            ),
            Expected("error", diagnostic="排序序号"),
            "postgres",
        ),
        pair(
            "source-limit-by-unresolved",
            limited.replace(" OFFSET 2", ""),
            limited.replace(" OFFSET 2", " BY order_id"),
            Expected("error", diagnostic="LIMIT BY"),
            "clickhouse",
        ),
        pair(
            "source-cut-after-filter-is-not-cut-before-filter",
            query(
                source="(SELECT gross_amount, status FROM demo_orders WHERE status = 'PAID' LIMIT 10) src"
            ),
            query(
                source="(SELECT gross_amount, status FROM demo_orders LIMIT 10) src",
                suffix="WHERE status = 'PAID'",
            ),
            slice_change,
            "postgres",
        ),
        pair(
            "postgres-all-and-zero-offset-do-not-restrict-rows",
            query(source="(SELECT gross_amount FROM demo_orders) source_data"),
            query(source="(SELECT gross_amount FROM demo_orders LIMIT ALL OFFSET 0) source_data"),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "source-fetch-with-ties",
            limited.replace("LIMIT 10 OFFSET 2", "FETCH FIRST 10 ROWS ONLY"),
            limited.replace("LIMIT 10 OFFSET 2", "FETCH FIRST 10 ROWS WITH TIES"),
            slice_change,
            "postgres",
        ),
        pair(
            "source-limit-on-query-wrapper-is-not-ignored",
            limited,
            query(source="((SELECT gross_amount FROM demo_orders) LIMIT 20) source_data"),
            Expected("error", diagnostic="括号外再截行"),
            "postgres",
        ),
    )


def named_window_cases() -> tuple[Case, ...]:
    partition = "PARTITION BY region_id"
    ordering = "ORDER BY order_id ROWS BETWEEN 2 PRECEDING AND CURRENT ROW"
    named = query(
        "SUM(gross_amount) OVER active_window",
        suffix=f"WINDOW active_window AS ({partition} {ordering})",
    )
    inline = query(f"SUM(gross_amount) OVER ({partition} {ordering})")
    inherited = query(
        "SUM(gross_amount) OVER active_window",
        suffix=f"WINDOW base_window AS ({partition}), active_window AS (base_window {ordering})",
    )
    source_window = (
        "WITH ranked AS (SELECT ROW_NUMBER() OVER active_window AS row_rank FROM demo_orders "
        "WINDOW active_window AS (PARTITION BY region_id ORDER BY order_id)) "
        "SELECT SUM(row_rank) AS order_total FROM ranked"
    )
    rank_slice = query(
        source="(SELECT gross_amount, ROW_NUMBER() OVER active_window AS row_rank "
        "FROM demo_orders WINDOW active_window AS (PARTITION BY region_id ORDER BY order_id) "
        "ORDER BY row_rank LIMIT 10) source_data"
    )
    joined = query(
        "SUM(o.gross_amount) OVER active_window",
        source="demo_orders o JOIN demo_refunds r ON o.order_id = r.order_id",
        suffix="WINDOW active_window AS (PARTITION BY o.region_id)",
    )
    spec = ("extras.metric.window_specs", "warn")
    changed = drift(("expression", "warn"), spec)
    unresolved = Expected("error", diagnostic="命名窗口")
    return (
        *(
            pair(
                "named-window-partition",
                named,
                named.replace("region_id", "channel_id"),
                changed,
                dialect,
            )
            for dialect in ("postgres", "mysql", "spark")
        ),
        pair(
            "named-window-order",
            named,
            named.replace("ORDER BY order_id", "ORDER BY order_id DESC"),
            changed,
            "postgres",
        ),
        pair(
            "named-window-frame",
            named,
            named.replace("2 PRECEDING", "4 PRECEDING"),
            changed,
            "postgres",
        ),
        pair(
            "named-window-rename",
            named,
            named.replace("active_window", "renamed_window"),
            Expected("pass"),
            "postgres",
        ),
        pair("named-window-inline-equivalent", named, inline, Expected("pass"), "postgres"),
        pair("named-window-inherited-equivalent", inherited, inline, Expected("pass"), "postgres"),
        pair(
            "named-window-copy-with-order-and-frame",
            inherited,
            query(
                f"SUM(gross_amount) OVER (base_window {ordering})",
                suffix=f"WINDOW base_window AS ({partition})",
            ),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "named-window-unused-definition-ignored",
            named,
            named.rstrip(";\n") + ", unused_window AS (PARTITION BY channel_id)",
            Expected("pass"),
            "postgres",
        ),
        pair(
            "named-window-missing",
            named,
            named.replace("OVER active_window", "OVER missing_window"),
            unresolved,
            "postgres",
        ),
        pair(
            "named-window-cycle",
            named,
            query(
                "SUM(gross_amount) OVER active_window",
                suffix="WINDOW active_window AS (base_window), base_window AS (active_window)",
            ),
            unresolved,
            "postgres",
        ),
        pair(
            "named-window-conflicting-order",
            named,
            named.replace("OVER active_window", "OVER (active_window ORDER BY region_id)").replace(
                f" {ordering}", " ORDER BY order_id"
            ),
            unresolved,
            "postgres",
        ),
        pair(
            "named-window-copy-of-framed-window",
            named,
            named.replace("OVER active_window", "OVER (active_window)"),
            unresolved,
            "postgres",
        ),
        pair(
            "named-window-projected-in-cte",
            source_window,
            source_window.replace("PARTITION BY region_id", "PARTITION BY channel_id"),
            drift(spec),
            "postgres",
        ),
        pair(
            "named-window-cannot-use-a-definition-from-another-select",
            source_window,
            source_window.replace(
                "WINDOW active_window AS (PARTITION BY region_id ORDER BY order_id))", ")"
            )
            + " WINDOW active_window AS (PARTITION BY region_id)",
            unresolved,
            "postgres",
        ),
        pair(
            "unused-window-projection-does-not-change-the-outer-window",
            query(
                f"SUM(gross_amount) OVER ({partition})",
                source="(SELECT gross_amount, region_id FROM demo_orders) src",
            ),
            query(
                f"SUM(gross_amount) OVER ({partition})",
                source=(
                    "(SELECT gross_amount, region_id, ROW_NUMBER() OVER active_window AS row_rank "
                    "FROM demo_orders WINDOW active_window AS (ORDER BY order_id)) src"
                ),
            ),
            Expected("pass"),
            "postgres",
        ),
        pair(
            "named-window-used-to-select-source-rows",
            rank_slice,
            rank_slice.replace("PARTITION BY region_id", "PARTITION BY channel_id"),
            drift(("extras.query.source_slice", "breaking")),
            "postgres",
        ),
        pair(
            "named-window-join-partition-owner",
            joined,
            joined.replace("BY o.region_id", "BY r.region_id"),
            drift(("extras.metric.column_sources", "warn"), spec),
            "postgres",
        ),
    )


def cases() -> tuple[Case, ...]:
    gross = query()
    grouped = query(suffix="GROUP BY region_id")
    joined = "FROM orders o JOIN refunds r ON o.id = r.order_id"
    order_amount = f"SELECT SUM(o.amount) AS order_total {joined}"
    return (
        *(
            case
            for dialect in ("hive", "doris", "presto", "clickhouse")
            for case in equivalent_and_drift_cases(dialect)
        ),
        pair("spark-smoke", gross, gross, Expected("pass"), "spark"),
        pair("trino-smoke", gross, gross, Expected("pass"), "trino"),
        pair(
            "ordinary-group-changed",
            grouped,
            query(suffix="GROUP BY channel_id"),
            drift(("extras.query.group_by", "breaking")),
            "postgres",
        ),
        pair(
            "ordinary-group-removed",
            grouped,
            gross,
            drift(("extras.query.group_by", "breaking")),
        ),
        pair(
            "ordinary-group-added",
            gross,
            grouped,
            drift(("extras.query.group_by", "breaking")),
        ),
        pair(
            "ordinary-group-reordered-and-ordinal",
            "SELECT region_id, channel_id, SUM(amount) AS order_total "
            "FROM orders GROUP BY region_id, channel_id",
            "SELECT region_id, channel_id, SUM(amount) AS order_total FROM orders GROUP BY 2, 1",
            Expected("pass"),
            "postgres",
        ),
        pair(
            "column-owner-changed",
            order_amount,
            f"SELECT SUM(r.amount) AS order_total {joined}",
            drift(("extras.metric.column_sources", "warn")),
            "postgres",
        ),
        pair(
            "column-owner-unchanged-after-alias-rename",
            order_amount,
            "SELECT SUM(source.amount) AS order_total "
            "FROM orders source JOIN refunds target ON target.order_id = source.id",
            Expected("pass"),
            "postgres",
        ),
        pair(
            "column-owner-positions-swapped",
            f"SELECT SUM(o.amount - r.amount) AS order_total {joined}",
            f"SELECT SUM(r.amount - o.amount) AS order_total {joined}",
            drift(("extras.metric.column_sources", "warn")),
            "postgres",
        ),
        pair(
            "column-owner-unqualified",
            order_amount,
            f"SELECT SUM(amount) AS order_total {joined}",
            Expected("error", diagnostic="无法确定列归属"),
            "postgres",
        ),
        *group_and_owner_cases(),
        *source_row_cases(),
        *named_window_cases(),
        Case(
            "unregistered-same-alias-in-other-file",
            "hive",
            {FILE: gross},
            {FILE: gross, OTHER_FILE: gross.replace("demo_orders", "demo_refunds")},
            (Expected("pass"), Expected("new", "order_total_2")),
        ),
        Case(
            "unregistered-same-alias-in-two-other-files",
            "hive",
            {FILE: gross},
            {
                FILE: gross,
                OTHER_FILE: gross.replace("demo_orders", "demo_refunds"),
                "sql/archive.sql": gross.replace("demo_orders", "demo_archive"),
            },
            (
                Expected("pass"),
                Expected("new", "order_total_2"),
                Expected("new", "order_total_3"),
            ),
        ),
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
            drift(("extras.query.group_by", "breaking"), ("time_grain", "breaking")),
        ),
        pair(
            "time-column",
            query(suffix="GROUP BY pay_date"),
            query(suffix="GROUP BY order_date"),
            drift(("extras.query.group_by", "breaking"), ("time_column", "breaking")),
        ),
        pair(
            "hive-date-cast-grain",
            "SELECT CAST(event_time AS DATE) AS event_time, SUM(amount) AS order_total "
            "FROM orders GROUP BY CAST(event_time AS DATE)",
            "SELECT CAST(event_time AS TIMESTAMP) AS event_time, SUM(amount) AS order_total "
            "FROM orders GROUP BY CAST(event_time AS TIMESTAMP)",
            drift(("extras.query.group_by", "breaking")),
            "hive",
        ),
        pair(
            "clickhouse-date-trunc-timezone",
            "SELECT dateTrunc('day', event_time, 'UTC') AS event_time, "
            "SUM(amount) AS order_total FROM orders "
            "GROUP BY dateTrunc('day', event_time, 'UTC')",
            "SELECT dateTrunc('day', event_time, 'Asia/Shanghai') AS event_time, "
            "SUM(amount) AS order_total FROM orders "
            "GROUP BY dateTrunc('day', event_time, 'Asia/Shanghai')",
            drift(("extras.query.group_by", "breaking")),
            "clickhouse",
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
            drift(("expression", "warn"), ("extras.metric.window_specs", "warn")),
        ),
        pair(
            "window-frame",
            query(
                "SUM(gross_amount) OVER (ORDER BY pay_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)"
            ),
            query(
                "SUM(gross_amount) OVER (ORDER BY pay_date ROWS BETWEEN 5 PRECEDING AND CURRENT ROW)"
            ),
            drift(("expression", "warn"), ("extras.metric.window_specs", "warn")),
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
        pair(
            "cross-join-duplicate-multiplies-rows",
            "SELECT COUNT(*) AS order_total FROM orders o CROSS JOIN regions r1",
            "SELECT COUNT(*) AS order_total FROM orders o CROSS JOIN regions r1 "
            "CROSS JOIN regions r1",
            drift(("extras.query.join_repeats", "warn")),
            "postgres",
        ),
        pair(
            "full-and-inner-join-order",
            "SELECT COUNT(*) AS order_total FROM orders o FULL JOIN refunds r ON o.id = r.id "
            "INNER JOIN channels c ON o.id = c.id",
            "SELECT COUNT(*) AS order_total FROM orders o INNER JOIN channels c ON o.id = c.id "
            "FULL JOIN refunds r ON o.id = r.id",
            drift(("extras.query.join_order", "warn")),
            "postgres",
        ),
        pair(
            "ordinary-inner-join-reordered-is-equivalent",
            "SELECT COUNT(*) AS order_total FROM orders o JOIN refunds r ON o.id = r.id "
            "JOIN channels c ON o.id = c.id",
            "SELECT COUNT(*) AS order_total FROM orders o JOIN channels c ON o.id = c.id "
            "JOIN refunds r ON o.id = r.id",
            Expected("pass"),
            "postgres",
        ),
        pair(
            "left-and-inner-join-order",
            "SELECT COUNT(*) AS order_total FROM orders o LEFT JOIN refunds r ON o.id = r.id "
            "INNER JOIN channels c ON o.id = c.id",
            "SELECT COUNT(*) AS order_total FROM orders o INNER JOIN channels c ON o.id = c.id "
            "LEFT JOIN refunds r ON o.id = r.id",
            drift(("extras.query.join_order", "warn")),
            "postgres",
        ),
        pair(
            "clickhouse-qualify-threshold",
            "SELECT id, SUM(amount) AS order_total FROM orders GROUP BY id "
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY ts) <= 1",
            "SELECT id, SUM(amount) AS order_total FROM orders GROUP BY id "
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY ts) <= 2",
            drift(("extras.query.qualify", "breaking")),
            "clickhouse",
        ),
        pair(
            "clickhouse-qualify-formatting-is-equivalent",
            "SELECT id, SUM(amount) AS order_total FROM orders GROUP BY id "
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY ts) <= 1",
            "select id, sum(amount) as order_total from orders group by id "
            "qualify row_number() over (partition by id order by ts) <= 1",
            Expected("pass"),
            "clickhouse",
        ),
        pair(
            "top-level-select-distinct-on-window",
            "SELECT SUM(amount) OVER (PARTITION BY region_id) AS order_total FROM orders",
            "SELECT DISTINCT SUM(amount) OVER (PARTITION BY region_id) AS order_total FROM orders",
            drift(("extras.query.select_distinct", "breaking")),
            "postgres",
        ),
        pair(
            "top-level-select-distinct-on-aggregate",
            "SELECT region_id, SUM(amount) AS order_total FROM orders GROUP BY region_id",
            "SELECT DISTINCT region_id, SUM(amount) AS order_total FROM orders GROUP BY region_id",
            drift(("extras.query.select_distinct", "breaking")),
            "postgres",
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
        expected_names = {expected.metric for expected in case.expected}
        if verdicts.keys() - expected_names:
            failures.append(f"{key}: unexpected registered verdicts")
        for extra_name in expected_names - verdicts.keys():
            failures.append(f"{key}/{extra_name}: expected result is absent")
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
