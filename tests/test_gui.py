from __future__ import annotations

import unittest

from metriccontract.checker import init_from_path
from metriccontract.config import write_contract_file
from metriccontract.diff.engine import compare_fingerprints
from metriccontract.errors import ConfigError
from metriccontract.gui_model import GuiController, build_metric_rows
from metriccontract.models import (
    CheckItem,
    CheckReport,
    FieldChange,
    MetricDiff,
    MetricFingerprint,
    Severity,
)

from .helpers import remove_scratch, scratch_dir, write


class GuiModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("gui")
        self.addCleanup(remove_scratch, self.root)
        self.config = self.root / "metriccontract.yaml"
        self.gmv = write(
            self.root / "sql" / "gmv.sql",
            "SELECT SUM(paid_amount) AS gmv_daily FROM demo_orders",
        )
        self.refund = write(
            self.root / "sql" / "refund.sql",
            "SELECT SUM(refund_amount) AS refund_daily FROM demo_orders",
        )
        contract, _ = init_from_path(
            self.root / "sql",
            dialect="hive",
            output_path=self.config,
        )
        write_contract_file(self.config, contract)

    def test_controller_imports_multiple_files_and_accepts_selected_drift(self) -> None:
        write(
            self.gmv,
            "SELECT SUM(order_amount) AS gmv_daily FROM demo_orders",
        )
        controller = GuiController(self.config, paths=(self.gmv, self.refund))
        report = controller.check()
        self.assertEqual(report.scanned_files, 2)
        rows = {row.metric: row for row in build_metric_rows(report)}
        self.assertEqual(rows["gmv_daily"].status, "drift")
        self.assertTrue(rows["gmv_daily"].can_accept)
        self.assertEqual(rows["refund_daily"].status, "pass")
        self.assertFalse(rows["refund_daily"].can_accept)

        result = controller.accept(["gmv_daily"], "已复核金额字段调整")
        self.assertEqual(result.updated, ["gmv_daily"])
        self.assertTrue(result.written)
        self.assertEqual(controller.check().counts()["pass"], 2)

    def test_controller_rejects_empty_or_invalid_selection(self) -> None:
        controller = GuiController(self.config, paths=(self.gmv, self.refund))
        with self.assertRaisesRegex(ConfigError, "请先运行检查"):
            controller.accept(["gmv_daily"], "reason")
        controller.check()
        with self.assertRaisesRegex(ConfigError, "请选择"):
            controller.accept([], "reason")
        with self.assertRaisesRegex(ConfigError, "不能为空"):
            controller.accept(["gmv_daily"], "   ")
        with self.assertRaisesRegex(ConfigError, "不能写回"):
            controller.accept(["missing_metric"], "reason")
        with self.assertRaisesRegex(ConfigError, "不能写回"):
            controller.accept(["refund_daily"], "reason")

    def test_metric_rows_mark_only_accept_compatible_items(self) -> None:
        base = MetricFingerprint(metric="gmv", expression="SUM(a)")
        head = base.model_copy(update={"expression": "SUM(b)"})
        report = CheckReport(
            items=[
                CheckItem(
                    metric="drift",
                    status="drift",
                    diff=compare_fingerprints(base, head),
                ),
                CheckItem(
                    metric="baseline_missing",
                    status="new",
                    message="契约中未登记 baseline",
                    diff=MetricDiff(metric="baseline_missing", new_metric=True),
                ),
                CheckItem(
                    metric="unregistered",
                    status="new",
                    message="SQL 中存在未登记指标",
                    diff=MetricDiff(metric="unregistered", new_metric=True),
                ),
                CheckItem(
                    metric="missing",
                    status="missing",
                    diff=MetricDiff(
                        metric="missing",
                        removed_metric=True,
                        changes=[
                            FieldChange(
                                field="metric",
                                severity=Severity.WARN,
                                before="missing",
                                after=None,
                            )
                        ],
                    ),
                ),
            ]
        )
        rows = {row.metric: row for row in build_metric_rows(report)}
        self.assertTrue(rows["drift"].can_accept)
        self.assertTrue(rows["baseline_missing"].can_accept)
        self.assertFalse(rows["unregistered"].can_accept)
        self.assertFalse(rows["missing"].can_accept)
        self.assertEqual(rows["missing"].severity, "WARN")


if __name__ == "__main__":
    unittest.main()
