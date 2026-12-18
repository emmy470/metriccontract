from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from metriccontract.baseline_review import _write_backup
from metriccontract.checker import init_from_path
from metriccontract.config import (
    ExclusionsConfig,
    load_contract,
    load_data_file,
    write_contract_file,
)
from metriccontract.diff.engine import compare_fingerprints
from metriccontract.errors import ConfigError, StaleCheckError
from metriccontract.gui_dashboard import build_dashboard
from metriccontract.gui_model import GuiController, build_metric_rows
from metriccontract.models import (
    CheckItem,
    CheckReport,
    FieldChange,
    MetricDiff,
    MetricFingerprint,
    ScanIssue,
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

    def _check_drift(self) -> GuiController:
        write(self.gmv, "SELECT SUM(order_amount) AS gmv_daily FROM demo_orders")
        controller = GuiController(self.config, paths=(self.root / "sql",))
        self.assertEqual(controller.check().counts()["drift"], 1)
        return controller

    def test_preview_writes_only_selected_entry_and_backup_restores_original_bytes(self) -> None:
        original = ("\ufeff# 合成契约\n" + self.config.read_text(encoding="utf-8")).replace(
            "\n", "\r\n"
        )
        self.config.write_bytes(original.encode("utf-8"))
        before = load_data_file(self.config)
        controller = self._check_drift()
        write(self.refund, "SELECT SUM(refund_total) AS refund_daily FROM demo_orders")
        self.assertEqual(controller.check().counts()["drift"], 2)
        preview = controller.prepare_accept(["gmv_daily"], "复核示例")
        self.assertIn("baseline.fingerprint.expression", preview.details)
        for value in ("paid_amount", "order_amount", "复核示例"):
            self.assertIn(value, preview.details)
        self.assertNotIn("refund_daily", preview.details)
        self.assertFalse(controller.accept(["gmv_daily"], "复核示例", dry_run=True).written)
        self.assertEqual(self.config.read_bytes(), original.encode("utf-8"))
        self.assertFalse(list(self.root.glob("*.bak")))

        result = controller.write_preview(preview)
        self.assertEqual(result.updated, ["gmv_daily"])
        self.assertEqual(self.config.read_text(encoding="utf-8"), preview.replacement)
        self.assertEqual(result.backup_path.parent, self.config.parent)
        self.assertEqual(result.backup_path.read_bytes(), original.encode("utf-8"))
        after = load_data_file(self.config)
        self.assertEqual(after | {"metrics": before["metrics"]}, before)
        before_metrics = {metric["name"]: metric for metric in before["metrics"]}
        after_metrics = {metric["name"]: metric for metric in after["metrics"]}
        self.assertEqual(after_metrics["refund_daily"], before_metrics["refund_daily"])
        self.assertEqual(after_metrics["gmv_daily"]["baseline"]["reason"], "复核示例")
        self.assertEqual(controller.check().counts()["drift"], 1)
        self.config.write_bytes(result.backup_path.read_bytes())
        self.assertEqual(controller.check().counts()["drift"], 2)

    def test_preview_selects_literal_metric_names_not_globs(self) -> None:
        original_sql = (
            "SELECT SUM(paid_amount) AS `gmv[ab]`, SUM(refund_amount) AS gmva FROM demo_orders"
        )
        write(self.gmv, original_sql)
        contract, _ = init_from_path(self.gmv, dialect="hive", output_path=self.config)
        literal_metric = next(metric for metric in contract.metrics if metric.name != "gmva")
        literal_metric.sql_alias = literal_metric.sql_alias or literal_metric.name
        literal_metric.name = "gmv[ab]"
        write_contract_file(self.config, contract)
        write(self.gmv, original_sql.replace("amount", "total"))
        controller = GuiController(self.config)
        self.assertEqual(controller.check().counts()["drift"], 2)
        self.assertEqual(controller.accept(["gmv[ab]"], "仅接受此项").updated, ["gmv[ab]"])
        self.assertEqual(
            {item.metric: item.status for item in controller.check().items},
            {"gmv[ab]": "pass", "gmva": "drift"},
        )

    def test_preview_first_baseline_shows_actual_fields_and_preserves_json_format(self) -> None:
        document = load_data_file(self.config)
        for metric in document["metrics"]:
            if metric["name"] == "gmv_daily":
                del metric["baseline"]
        json_file = write(self.config.with_suffix(".json"), json.dumps(document))
        controller = GuiController(json_file)
        controller.check()
        preview = controller.prepare_accept(["gmv_daily"], "首次登记")
        self.assertIn("baseline.fingerprint.expression", preview.details)
        self.assertIn("paid_amount", preview.details)
        self.assertEqual(controller.write_preview(preview).added, ["gmv_daily"])
        self.assertEqual(json.loads(json_file.read_text(encoding="utf-8"))["version"], 1)
        self.assertEqual(controller.check().counts()["pass"], 2)

    def test_stale_sql_content_scope_and_contract_are_rejected(self) -> None:
        original = self.config.read_bytes()
        for mutation in ("sql", "add", "remove", "contract", "selection"):
            with self.subTest(mutation=mutation):
                self.config.write_bytes(original)
                refund = self.refund.read_bytes()
                controller = self._check_drift()
                preview = controller.prepare_accept(["gmv_daily"], "复核示例")
                extra = self.root / "sql" / "new.sql"
                if mutation == "sql":
                    times = self.refund.stat()
                    self.refund.write_bytes(refund.replace(b"refund_amount", b"refund_source"))
                    os.utime(self.refund, ns=(times.st_atime_ns, times.st_mtime_ns))
                elif mutation == "add":
                    extra.write_bytes(refund)
                elif mutation == "remove":
                    self.refund.unlink()
                elif mutation == "contract":
                    self.config.write_bytes(original + b"\n# edit after check\n")
                else:
                    controller.paths = (self.gmv,)
                expected = self.config.read_bytes()
                with self.assertRaisesRegex(StaleCheckError, "重新检查"):
                    controller.write_preview(preview)
                self.assertEqual(self.config.read_bytes(), expected)
                self.assertFalse(list(self.root.glob("*.bak")))
                extra.unlink(missing_ok=True)
                self.refund.write_bytes(refund)

    def test_new_check_invalidates_previous_preview(self) -> None:
        controller = self._check_drift()
        previous = controller.prepare_accept(["gmv_daily"], "旧预览")
        controller.check()
        with self.assertRaisesRegex(StaleCheckError, "预览已过期"):
            controller.write_preview(previous)

    def test_change_after_backup_is_detected_before_atomic_replace(self) -> None:
        controller = self._check_drift()
        original = self.config.read_bytes()
        newer = original + b"\n# external editor\n"

        def edit_after_backup(*args):
            backup = _write_backup(*args)
            self.config.write_bytes(newer)
            return backup

        with (
            mock.patch(
                "metriccontract.baseline_review._write_backup", side_effect=edit_after_backup
            ),
            self.assertRaisesRegex(StaleCheckError, "已保留原始备份"),
        ):
            controller.accept(["gmv_daily"], "复核示例")
        self.assertEqual(self.config.read_bytes(), newer)
        self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_backup_and_replace_failure_do_not_modify_contract(self) -> None:
        controller = self._check_drift()
        original = self.config.read_bytes()
        preview = controller.prepare_accept(["gmv_daily"], "复核示例")
        with (
            mock.patch(
                "metriccontract.baseline_review.os.fsync", side_effect=OSError("backup failed")
            ),
            self.assertRaisesRegex(ConfigError, "无法创建本地备份"),
        ):
            controller.write_preview(preview)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.bak")))
        with (
            mock.patch("metriccontract.config.os.replace", side_effect=PermissionError("locked")),
            self.assertRaisesRegex(ConfigError, "已保留原始备份"),
        ):
            controller.write_preview(preview)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_ambiguous_matches_cannot_open_writeback_preview(self) -> None:
        sql = "SELECT SUM(paid_amount) AS gmv_daily FROM demo_orders;\n"
        write(self.gmv, sql + sql.replace("paid_amount", "order_amount"))
        contract, _ = init_from_path(self.gmv, dialect="hive", output_path=self.config)
        write_contract_file(self.config, contract)
        original = self.config.read_bytes()
        write(self.gmv, sql.replace("paid_amount", "cost") + sql.replace("paid_amount", "net"))
        controller = GuiController(self.config)
        self.assertEqual(controller.check().counts()["error"], 2)
        with self.assertRaisesRegex(ConfigError, "不能写回"):
            controller.prepare_accept(["gmv_daily_2"], "复核示例")
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.bak")))

    def test_count_files_honors_scope_exclusions_and_overlapping_imports(self) -> None:
        contract = load_contract(self.config)
        contract.exclude = ExclusionsConfig(paths=["sql/refund.sql"])
        write_contract_file(self.config, contract)
        literal_file = self.gmv.rename(self.gmv.with_name("gmv[v2].sql"))
        whole = GuiController(self.config)
        limited = GuiController(self.config, paths=(literal_file, self.root / "sql", self.refund))
        self.assertEqual(whole.count_files(), 1)
        self.assertEqual(limited.count_files(), 1)
        self.assertEqual(GuiController(self.config, paths=(literal_file,)).check().scanned_files, 1)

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

    def test_controller_creates_default_contract_from_imported_sql(self) -> None:
        target = self.root / "defaults" / "metriccontract.yaml"
        controller = GuiController(target, paths=(self.gmv, self.refund))
        contract, scan = controller.create_default_contract()
        self.assertTrue(target.is_file())
        self.assertEqual(controller.config_path, target.resolve())
        self.assertEqual(
            {metric.name for metric in contract.metrics}, {"gmv_daily", "refund_daily"}
        )
        self.assertEqual(scan.files_scanned, 2)
        self.assertIn("sql/gmv.sql", contract.sql_paths[0])
        self.assertEqual(controller.check().counts()["pass"], 2)
        with self.assertRaisesRegex(ConfigError, "已存在"):
            controller.create_default_contract()

    def test_controller_default_contract_requires_imported_paths(self) -> None:
        controller = GuiController(self.root / "empty.yaml")
        with self.assertRaisesRegex(ConfigError, "请先导入"):
            controller.create_default_contract()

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
                    diff=MetricDiff(
                        metric="baseline_missing", new_metric=True, head_digest=head.digest
                    ),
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

    def test_dashboard_summarizes_status_and_severity(self) -> None:
        base = MetricFingerprint(metric="gmv", expression="SUM(a)")
        head = base.model_copy(update={"expression": "SUM(b)"})
        report = CheckReport(
            items=[
                CheckItem(
                    metric="gmv",
                    status="drift",
                    diff=compare_fingerprints(base, head),
                ),
                CheckItem(metric="orders", status="pass"),
            ],
            scan_issues=[],
        )
        data = build_dashboard(report)
        self.assertEqual(data.total, 2)
        self.assertEqual(data.status_counts["pass"], 1)
        self.assertEqual(data.status_counts["drift"], 1)
        self.assertEqual(data.severity_counts["warn"], 1)
        self.assertEqual(data.pass_rate, 0.5)
        self.assertEqual(data.drift_metrics, ("gmv",))
        self.assertEqual(data.error_issues, 0)

    def test_dashboard_counts_metric_and_scan_errors(self) -> None:
        report = CheckReport(
            items=[
                CheckItem(metric="ok", status="pass"),
                CheckItem(metric="ambiguous", status="error", message="匹配有歧义"),
            ],
            scan_issues=[
                ScanIssue(source="sql/broken.sql", line=1, message="解析失败", severity="error")
            ],
        )
        data = build_dashboard(report)
        self.assertEqual(data.status_counts["error"], 1)
        self.assertEqual(data.checked, 1)
        self.assertEqual(data.error_issues, 2)


if __name__ == "__main__":
    unittest.main()
