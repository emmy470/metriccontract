from __future__ import annotations

import unittest

from metriccontract.checker import check_contract, init_from_paths
from metriccontract.config import load_contract, write_contract_file
from metriccontract.errors import ScanError
from metriccontract.extract.scanner import scan_paths
from metriccontract.extract.sqlglot_adapter import SUPPORTED_DIALECTS
from metriccontract.gui_model import GuiController

from .helpers import remove_scratch, run_cli, scratch_dir, write

_DIALECT_CASES = (
    (
        "SQL Server",
        "tsql",
        """SELECT TOP (10) DATETRUNC(month, o.[paid_at]) AS month_key,
                  SUM(ISNULL(o.[amount], 0)) AS revenue
           FROM [dbo].[orders] AS o LEFT JOIN [dbo].[regions] AS r ON o.region_id = r.id
           WHERE o.[status] = 'PAID' AND o.[paid_at] >= DATEADD(day, -30, GETDATE())
           GROUP BY DATETRUNC(month, o.[paid_at]) ORDER BY revenue DESC;
           GO""",
        "DATETRUNC(month,",
        "DATETRUNC(day,",
        "rolling_30d",
        "[dbo].[orders]",
    ),
    (
        "mysql",
        "mysql",
        """SELECT DATE_FORMAT(o.`paid_at`, '%Y-%m') AS month_key,
                  SUM(IFNULL(o.amount, 0)) AS revenue
           FROM `orders` AS o LEFT JOIN `regions` AS r ON o.region_id = r.id
           WHERE o.status = 'PAID' AND o.`paid_at` >= DATE_SUB(CURRENT_DATE, INTERVAL 30 DAY)
           GROUP BY month_key LIMIT 10""",
        "%Y-%m",
        "%Y-%m-%d",
        "rolling_30d",
        "`orders`",
    ),
    (
        "postgresql",
        "postgres",
        """WITH Paid AS (
               SELECT * FROM accounting."Orders" WHERE status = 'PAID'
           )
           SELECT DATE_TRUNC('month', o.paid_at) AS month_key,
                  SUM(o.amount) FILTER (WHERE o.is_reportable) AS revenue
           FROM Paid AS o LEFT JOIN accounting.regions AS r ON o.region_id = r.id
           WHERE o.paid_at >= CURRENT_DATE - INTERVAL '30 days'
           GROUP BY month_key""",
        "'month'",
        "'day'",
        "rolling_30d",
        'accounting."Orders"',
    ),
    (
        "pl/sql",
        "oracle",
        """DECLARE
               total NUMBER;
           BEGIN
               SELECT SUM(NVL(o.amount, 0)) AS revenue INTO total
               FROM accounting.orders o LEFT JOIN accounting.regions r ON o.region_id = r.id
               WHERE o.status = 'PAID' AND o.paid_at >= ADD_MONTHS(SYSDATE, -1)
               GROUP BY TRUNC(o.paid_at, 'MM');
           END;
           /""",
        "'MM'",
        "'DD'",
        "rolling_1m",
        "accounting.orders",
    ),
)


class DialectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("dialects")
        self.addCleanup(remove_scratch, self.root)

    def test_init_rejects_partial_scan_in_every_dialect(self) -> None:
        valid = write(self.root / "valid.sql", "SELECT SUM(amount) AS revenue FROM orders;")
        invalid = write(self.root / "broken.sql", "SELECT COUNT( FROM ;")
        for dialect in SUPPORTED_DIALECTS:
            with (
                self.subTest(dialect=dialect),
                self.assertRaisesRegex(ScanError, r"broken\.sql:1: SQL 解析失败"),
            ):
                init_from_paths(
                    [valid, invalid], dialect=dialect, output_path=self.root / "metriccontract.yaml"
                )

    def test_common_features_and_date_grain_drift_in_every_dialect(self) -> None:
        buckets = (
            ("hive", "DATE_FORMAT(o.paid_at, '{unit}')", "yyyy-MM", "yyyy-MM-dd"),
            ("doris", "DATE_TRUNC(o.paid_at, '{unit}')", "month", "day"),
            ("presto", "DATE_TRUNC('{unit}', o.paid_at)", "month", "day"),
            ("clickhouse", "dateTrunc('{unit}', o.paid_at)", "month", "day"),
            ("spark", "DATE_TRUNC('{unit}', o.paid_at)", "MONTH", "DAY"),
            ("trino", "DATE_TRUNC('{unit}', o.paid_at)", "month", "day"),
            ("tsql", "DATETRUNC({unit}, o.paid_at)", "month", "day"),
            ("mysql", "DATE_FORMAT(o.paid_at, '{unit}')", "%Y-%m", "%Y-%m-%d"),
            ("postgres", "DATE_TRUNC('{unit}', o.paid_at)", "month", "day"),
            ("oracle", "TRUNC(o.paid_at, '{unit}')", "MM", "DD"),
        )
        selection = (
            "SELECT {bucket} AS month_key, SUM(o.amount) AS revenue, "
            "COUNT(DISTINCT o.order_id) AS order_count FROM orders o "
            "LEFT JOIN regions r ON o.region_id = r.id WHERE o.status = 'PAID' "
            "GROUP BY {bucket} HAVING COUNT(*) > 0"
        )
        for dialect, template, month, day in buckets:
            with self.subTest(dialect=dialect):
                monthly = selection.format(bucket=template.format(unit=month))
                daily = selection.format(bucket=template.format(unit=day))
                source = write(self.root / dialect / "metric.sql", monthly)
                config = source.with_suffix(".yaml")
                contract, scan = init_from_paths([source], dialect=dialect, output_path=config)
                self.assertEqual(scan.issues, [])
                fingerprints = {
                    item.fingerprint.metric: item.fingerprint for item in scan.candidates
                }
                self.assertEqual(set(fingerprints), {"revenue", "order_count"})
                self.assertEqual(fingerprints["revenue"].aggregate, "sum")
                self.assertEqual(fingerprints["order_count"].distinct_keys, ("order_id",))
                for fingerprint in fingerprints.values():
                    self.assertEqual(fingerprint.time_grain, "month")
                    self.assertEqual(fingerprint.time_column, "paid_at")
                    self.assertEqual(fingerprint.model, "orders")
                    self.assertEqual(len(fingerprint.joins), 1)
                    self.assertEqual(
                        fingerprint.filters, ("having: COUNT(*) > 0", "status = 'PAID'")
                    )
                write_contract_file(config, contract)
                unchanged = check_contract(config)
                self.assertEqual([item.status for item in unchanged.items], ["pass", "pass"])

                write(source, daily)
                changed = check_contract(config)
                self.assertEqual([item.status for item in changed.items], ["drift", "drift"])
                for item in changed.items:
                    assert item.diff is not None
                    self.assertIn("time_grain", [change.field for change in item.diff.changes])

    def test_cte_and_derived_subquery_filter_drift_in_every_dialect(self) -> None:
        variants = (
            (
                "WITH paid AS (SELECT * FROM orders WHERE status = 'PAID') "
                "SELECT SUM(amount) AS revenue FROM paid",
                "'PAID'",
                "'REFUNDED'",
            ),
            (
                "SELECT SUM(amount) AS revenue FROM "
                "(SELECT * FROM orders WHERE status = 'PAID') source_data",
                "'PAID'",
                "'REFUNDED'",
            ),
        )
        for dialect in SUPPORTED_DIALECTS:
            for index, (sql, before, after) in enumerate(variants, start=1):
                with self.subTest(dialect=dialect, variant=index):
                    source = write(self.root / dialect / f"cte{index}.sql", sql)
                    config = source.with_suffix(".yaml")
                    contract, scan = init_from_paths([source], dialect=dialect, output_path=config)
                    self.assertEqual(scan.issues, [])
                    self.assertEqual(len(scan.candidates), 1)
                    self.assertEqual(scan.candidates[0].fingerprint.filters, ("status = 'PAID'",))
                    write_contract_file(config, contract)
                    self.assertEqual(check_contract(config).items[0].status, "pass")
                    write(source, sql.replace(before, after))
                    changed = check_contract(config)
                    self.assertEqual(changed.items[0].status, "drift")
                    assert changed.items[0].diff is not None
                    self.assertIn(
                        "filters", [change.field for change in changed.items[0].diff.changes]
                    )

    def test_unsupported_union_source_is_blocked_in_every_dialect(self) -> None:
        sql = (
            "SELECT SUM(amount) AS revenue FROM "
            "(SELECT amount FROM orders UNION ALL SELECT amount FROM archive) source_data;"
        )
        for dialect in SUPPORTED_DIALECTS:
            with self.subTest(dialect=dialect):
                source = write(self.root / dialect / "unsupported.sql", sql)
                scan = scan_paths([source], base_dir=self.root, dialect=dialect)
                self.assertEqual(scan.candidates, [])
                self.assertEqual(len(scan.issues), 1)
                self.assertIn("暂不支持", scan.issues[0].message)
                with self.assertRaisesRegex(ScanError, "暂不支持"):
                    init_from_paths(
                        [source],
                        dialect=dialect,
                        output_path=self.root / dialect / "metriccontract.yaml",
                    )

    def test_top_level_distinct_drift_in_every_dialect(self) -> None:
        base = "SELECT SUM(amount) AS revenue FROM orders;"
        distinct = "SELECT DISTINCT SUM(amount) AS revenue FROM orders;"
        for dialect in SUPPORTED_DIALECTS:
            with self.subTest(dialect=dialect):
                source = write(self.root / dialect / "distinct.sql", base)
                config = source.with_suffix(".yaml")
                contract, scan = init_from_paths([source], dialect=dialect, output_path=config)
                self.assertEqual(scan.issues, [])
                write_contract_file(config, contract)
                self.assertEqual(check_contract(config).items[0].status, "pass")
                write(source, distinct)
                changed = check_contract(config)
                self.assertEqual(changed.items[0].status, "drift")
                assert changed.items[0].diff is not None
                self.assertEqual(
                    [
                        (change.field, change.severity.value)
                        for change in changed.items[0].diff.changes
                    ],
                    [("extras.query.select_distinct", "breaking")],
                )

    def test_outer_join_order_drift_in_every_dialect(self) -> None:
        base = (
            "SELECT COUNT(*) AS total FROM orders o "
            "LEFT JOIN refunds r ON o.id = r.id "
            "INNER JOIN channels c ON o.id = c.id;"
        )
        reordered = (
            "SELECT COUNT(*) AS total FROM orders o "
            "INNER JOIN channels c ON o.id = c.id "
            "LEFT JOIN refunds r ON o.id = r.id;"
        )
        for dialect in SUPPORTED_DIALECTS:
            with self.subTest(dialect=dialect):
                source = write(self.root / dialect / "join_order.sql", base)
                config = source.with_suffix(".yaml")
                contract, scan = init_from_paths([source], dialect=dialect, output_path=config)
                self.assertEqual(scan.issues, [])
                write_contract_file(config, contract)
                self.assertEqual(check_contract(config).items[0].status, "pass")
                write(source, reordered)
                changed = check_contract(config)
                self.assertEqual(changed.items[0].status, "drift")
                assert changed.items[0].diff is not None
                self.assertEqual(
                    [
                        (change.field, change.severity.value)
                        for change in changed.items[0].diff.changes
                    ],
                    [("extras.query.join_order", "warn")],
                )

    def test_top_level_distinct_on_is_rejected(self) -> None:
        source = write(
            self.root / "distinct_on.sql",
            "SELECT DISTINCT ON (region_id) region_id, SUM(amount) AS revenue "
            "FROM orders GROUP BY region_id ORDER BY region_id;",
        )
        scan = scan_paths([source], base_dir=self.root, dialect="postgres")
        self.assertEqual(scan.candidates, [])
        self.assertEqual(len(scan.issues), 1)
        self.assertIn("DISTINCT ON", scan.issues[0].message)
        with self.assertRaisesRegex(ScanError, "DISTINCT ON"):
            init_from_paths(
                [source],
                dialect="postgres",
                output_path=self.root / "metriccontract.yaml",
            )

    def test_native_fingerprints_round_trip_and_detect_drift(self) -> None:
        for alias, dialect, sql, before, after, window, model in _DIALECT_CASES:
            with self.subTest(dialect=dialect):
                source = write(self.root / dialect / "metric.sql", sql)
                config = source.with_suffix(".yaml")
                contract, scan = init_from_paths([source], dialect=alias, output_path=config)
                self.assertEqual(scan.issues, [])
                self.assertEqual(len(scan.candidates), 1)
                fingerprint = scan.candidates[0].fingerprint
                self.assertEqual(fingerprint.model, model)
                self.assertEqual(fingerprint.time_grain, "month")
                self.assertEqual(fingerprint.extras["rolling_window"], window)
                self.assertTrue(fingerprint.joins)
                self.assertTrue(any("'PAID'" in text for text in fingerprint.filters))
                write_contract_file(config, contract)
                self.assertEqual(load_contract(config).defaults.dialect, dialect)
                write(
                    config,
                    config.read_text(encoding="utf-8").replace(
                        f"dialect: {dialect}", f"dialect: {alias}"
                    ),
                )
                self.assertEqual(check_contract(config).items[0].status, "pass")

                write(source, sql.replace(before, after).replace("'PAID'", "'SETTLED'"))
                controller = GuiController(config, (source,))
                item = controller.check().items[0]
                self.assertEqual(item.status, "drift")
                assert item.diff is not None
                self.assertTrue(
                    {"time_grain", "filters"}.issubset(change.field for change in item.diff.changes)
                )
                if dialect == "mysql":
                    controller.accept(["revenue"], "reviewed synthetic change")
                    self.assertEqual(controller.check().items[0].status, "pass")

    def test_wrapped_cte_filter_drift_is_visible_to_check(self) -> None:
        sql = (
            "WITH eligible AS (SELECT amount FROM orders WHERE status = 'PAID') "
            "INSERT INTO TABLE totals SELECT SUM(amount) AS revenue FROM eligible"
        )
        source = write(self.root / "write_metric.sql", sql)
        config = self.root / "metriccontract.yaml"
        contract, scan = init_from_paths([source], dialect="hive", output_path=config)
        self.assertEqual(scan.issues, [])
        write_contract_file(config, contract)
        self.assertEqual(check_contract(config).items[0].status, "pass")

        write(source, sql.replace("'PAID'", "'REFUNDED'"))
        item = check_contract(config).items[0]
        self.assertEqual(item.status, "drift")
        assert item.diff is not None
        self.assertEqual([change.field for change in item.diff.changes], ["filters"])

    def test_sql_server_go_preserves_source_lines_and_literals(self) -> None:
        source = write(
            self.root / "batches.sql",
            "SELECT SUM([amount]) AS revenue FROM [dbo].[orders] WHERE [note] = 'pre\nGO\npost';\n"
            "GO -- next batch\n/*\nGO\n*/\n"
            "SELECT COUNT(*) AS order_count FROM dbo.orders\nGO\n"
            "SELECT SUM(quantity) AS units FROM dbo.orders;",
        )
        scan = scan_paths([source], base_dir=self.root, dialect="tsql")
        self.assertEqual(scan.issues, [])
        self.assertEqual([candidate.line for candidate in scan.candidates], [1, 8, 10])
        self.assertEqual(
            scan.candidates[0].fingerprint.filters[0].replace("\r\n", "\n"),
            "[note] = 'pre\nGO\npost'",
        )

    def test_plsql_procedure_can_scan_multiple_queries_and_into_targets(self) -> None:
        source = write(
            self.root / "procedure.sql",
            "CREATE OR REPLACE PROCEDURE reporting.measure(p_total OUT NUMBER) IS\n"
            "  p_count NUMBER;\n"
            "BEGIN\n"
            "  WITH Paid AS (SELECT amount FROM orders WHERE status = 'PAID')\n"
            "  SELECT SUM(amount) AS revenue, COUNT(*) AS orders_paid INTO p_total, p_count FROM Paid;\n"
            "  NULL;\n"
            "  SELECT SUM(tax) AS tax INTO p_total FROM orders WHERE note = q'[END; BEGIN]';\n"
            "END measure;\n/",
        )
        scan = scan_paths([source], base_dir=self.root, dialect="oracle")
        self.assertEqual(scan.issues, [])
        self.assertEqual(
            [(item.fingerprint.metric, item.line) for item in scan.candidates],
            [("revenue", 4), ("orders_paid", 4), ("tax", 7)],
        )
        self.assertIn("status = 'PAID'", scan.candidates[0].fingerprint.filters)

    def test_unsupported_scripts_report_error_without_partial_candidates(self) -> None:
        scenarios = (
            ("oracle", "BEGIN\nEXECUTE IMMEDIATE 'SELECT 1' INTO total;\nEND;\n/", 2),
            (
                "oracle",
                "BEGIN\nSELECT SUM(amount) INTO total FROM orders;\n"
                "IF total > 0 THEN NULL; END IF;\nEND;",
                3,
            ),
            ("oracle", "DECLARE\n total NUMBER := 1;\nBEGIN NULL; END;", 2),
            ("oracle", "CREATE OR REPLACE PACKAGE BODY measures AS END measures;\n/", 1),
            ("oracle", "SELECT 1 FROM dual;\nBEGIN NULL; END;", 2),
            ("tsql", "SELECT SUM(amount) FROM orders;\nGO 2\n", 2),
        )
        for dialect, sql, line in scenarios:
            with self.subTest(sql=sql):
                source = write(self.root / "bad.sql", sql)
                scan = scan_paths([source], base_dir=self.root, dialect=dialect)
                self.assertEqual(scan.candidates, [])
                self.assertEqual(
                    [(issue.line, issue.severity) for issue in scan.issues], [(line, "error")]
                )

    def test_cli_rejects_unsupported_plsql_without_replacing_baseline(self) -> None:
        source = write(
            self.root / "revenue.sql",
            "BEGIN SELECT SUM(amount) AS revenue INTO total FROM orders; END;\n/",
        )
        config = self.root / "metriccontract.yaml"
        arguments = ["init", "--path", str(source), "--dialect", "plsql", "--out", str(config)]
        generated = run_cli(arguments)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertEqual(load_contract(config).defaults.dialect, "oracle")
        original = config.read_bytes()
        write(source, "BEGIN\nEXECUTE IMMEDIATE 'SELECT 1';\nEND;")
        generated = run_cli([*arguments, "--force"])
        self.assertEqual(generated.returncode, 2, generated.stderr)
        self.assertIn("revenue.sql:2", generated.stderr)
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(run_cli(["check", "--config", str(config)]).returncode, 2)

    def test_row_limit_and_quoted_identifier_changes_are_visible(self) -> None:
        sql = 'SELECT SUM("Amount") AS revenue FROM "Orders" ORDER BY revenue DESC LIMIT 10'
        source = write(self.root / "revenue.sql", sql)
        controller = GuiController(self.root / "metriccontract.yaml", (source,))
        controller.create_default_contract(dialect="postgres")
        write(
            source,
            sql.replace('"Amount"', '"amount"').replace('"Orders"', '"orders"').replace("10", "20"),
        )
        item = controller.check().items[0]
        assert item.diff is not None
        self.assertTrue(
            {"expression", "model", "extras.query.limit"}.issubset(
                change.field for change in item.diff.changes
            )
        )


if __name__ == "__main__":
    unittest.main()
