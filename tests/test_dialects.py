from __future__ import annotations

import unittest

from metriccontract.checker import check_contract, init_from_paths
from metriccontract.config import load_contract, write_contract_file
from metriccontract.extract.scanner import scan_paths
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
