from __future__ import annotations

import unittest

from metriccontract.checker import (
    build_init_contract,
    check_contract,
    init_from_path,
)
from metriccontract.extract.scanner import scan_paths

from .helpers import remove_scratch, scratch_dir, write

SQL = """
SELECT
    pay_date AS stat_date,
    SUM(paid_amount) AS gmv_daily
FROM demo_orders
WHERE pay_status = 'PAID'
GROUP BY pay_date;
"""


class CheckerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("checker")
        self.addCleanup(remove_scratch, self.root)
        self.sql = write(self.root / "sql" / "gmv.sql", SQL)

    def _contract(self, *, sql_paths: str = '  - "sql/**/*.sql"') -> str:
        return f"""
version: 1
sql_paths:
{sql_paths}
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
    baseline:
      fingerprint:
        model: demo_orders
        aggregate: sum
        expression: SUM(paid_amount)
        filters: ["pay_status = 'PAID'"]
        time_grain: day
        time_column: pay_date
"""

    def test_check_contract_passes(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)
        self.assertEqual(report.scanned_files, 1)

    def test_missing_sql_becomes_scan_issue_and_missing_metric(self) -> None:
        path = write(
            self.root / "metriccontract.yaml",
            self._contract(sql_paths='  - "missing/**/*.sql"').replace(
                "source: sql/gmv.sql", "source: missing/gmv.sql"
            ),
        )
        report = check_contract(path)
        self.assertTrue(report.scan_issues)
        self.assertEqual(report.counts()["missing"], 1)

    def test_unregistered_metric_can_be_hidden(self) -> None:
        write(
            self.root / "sql" / "extra.sql",
            "SELECT SUM(order_amount) AS extra_metric FROM demo_orders",
        )
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path, include_unregistered=False)
        self.assertEqual(report.counts()["new"], 0)

    def test_unregistered_metric_is_new(self) -> None:
        write(
            self.root / "sql" / "extra.sql",
            "SELECT SUM(order_amount) AS extra_metric FROM demo_orders",
        )
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path)
        self.assertEqual(report.counts()["new"], 1)

    def test_contract_without_paths_becomes_scan_issue(self) -> None:
        text = """
version: 1
metrics:
  - name: gmv_daily
    baseline:
      fingerprint:
        aggregate: sum
        expression: SUM(paid_amount)
"""
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertTrue(report.scan_issues)
        self.assertEqual(report.counts()["missing"], 1)

    def test_baseline_metric_name_is_replaced_by_contract_name(self) -> None:
        text = self._contract().replace(
            "      fingerprint:\n",
            "      fingerprint:\n        metric: old_name\n",
        )
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)

    def test_source_mismatch_falls_back_to_name(self) -> None:
        text = self._contract().replace("source: sql/gmv.sql", "source: other/gmv.sql")
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)

    def test_build_init_contract_makes_names_unique(self) -> None:
        write(
            self.root / "sql" / "b.sql",
            "SELECT SUM(amount) AS gmv_daily FROM demo_orders",
        )
        scan = scan_paths([self.root / "sql"], base_dir=self.root)
        contract = build_init_contract(
            scan,
            dialect="hive",
            output_path=self.root / "out" / "metriccontract.yaml",
        )
        names = [metric.name for metric in contract.metrics]
        self.assertEqual(names, ["gmv_daily", "gmv_daily_2"])

    def test_init_from_directory_and_file(self) -> None:
        contract, _ = init_from_path(
            self.root / "sql",
            dialect="hive",
            output_path=self.root / "metriccontract.yaml",
        )
        self.assertEqual(contract.sql_paths, ["sql/**/*.sql"])
        file_contract, _ = init_from_path(
            self.sql,
            dialect="hive",
            output_path=self.root / "single.yaml",
        )
        self.assertEqual(file_contract.sql_paths, ["sql/gmv.sql"])


if __name__ == "__main__":
    unittest.main()
