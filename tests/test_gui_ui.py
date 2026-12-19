from __future__ import annotations

import os
import shutil
import unittest
from collections.abc import Callable
from contextlib import chdir
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest import mock

from metriccontract.checker import init_from_path
from metriccontract.config import load_contract, write_contract_file
from metriccontract.gui_model import GuiController
from metriccontract.models import (
    CheckItem,
    CheckReport,
    FieldChange,
    MetricDiff,
    ScanIssue,
    Severity,
)

from .helpers import remove_scratch, scratch_dir, write

try:
    import tkinter as tk

    from metriccontract.gui import MetricContractApp, gui_runtime_check
except ImportError:
    tk = None  # type: ignore[assignment]
    MetricContractApp = None  # type: ignore[assignment,misc]
    gui_runtime_check = None  # type: ignore[assignment]


@unittest.skipUnless(
    os.environ.get("METRICCONTRACT_RUN_GUI_TESTS") == "1",
    "set METRICCONTRACT_RUN_GUI_TESTS=1 to run desktop GUI tests",
)
class GuiUiTest(unittest.TestCase):
    def setUp(self) -> None:
        if tk is None or MetricContractApp is None:
            self.skipTest("Tkinter is not available")
        self.root = scratch_dir("gui-ui")
        self.addCleanup(remove_scratch, self.root)
        self.demo = self.root / "demo"
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "examples" / "demo-warehouse",
            self.demo,
        )
        drift = self.demo / "drift" / "ads_gmv_daily.sql"
        shutil.copyfile(drift, self.demo / "sql" / "ads_gmv_daily.sql")
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display is not available: {exc}")
        self.window.withdraw()
        self.addCleanup(self._destroy_window)

    def _destroy_window(self) -> None:
        if self.window.children:
            self.window.destroy()

    def _wait_for(self, condition: Callable[[], bool]) -> None:
        deadline = monotonic() + 8
        while not condition() and monotonic() < deadline:
            self.window.update()
            sleep(0.01)
        self.assertTrue(condition(), "Tk did not reach the expected state")

    def _wait_for_check(self, app: MetricContractApp) -> None:
        self._wait_for(lambda: not app._busy)

    def _run_check(self, app: MetricContractApp) -> None:
        app.run_check()
        self._wait_for_check(app)

    def test_runtime_check_and_import_controls(self) -> None:
        self.assertTrue(gui_runtime_check())
        app = MetricContractApp(
            self.window,
            config_path=self.demo / "metriccontract.yaml",
        )
        sql_one = self.demo / "sql" / "ads_gmv_daily.sql"
        sql_two = self.demo / "sql" / "ads_aov_daily.sql"
        with mock.patch(
            "metriccontract.gui.filedialog.askopenfilenames",
            return_value=(str(sql_one), str(sql_two)),
        ):
            app._import_sql_files()
        self.assertEqual(len(app.imported_paths), 2)
        with mock.patch(
            "metriccontract.gui.filedialog.askdirectory",
            return_value=str(self.demo / "sql"),
        ):
            app._import_sql_directory()
        self.assertEqual(len(app.imported_paths), 3)
        app._clear_paths()
        self.assertEqual(app.imported_paths, [])

    def test_default_contract_uses_selected_sql_dialect(self) -> None:
        sql = write(
            self.root / "revenue.sql",
            "SELECT TOP (5) SUM([amount]) AS revenue FROM [dbo].[orders]\nGO",
        )
        config = self.root / "metriccontract.yaml"
        app = MetricContractApp(self.window, config_path=config, paths=[sql])
        app.dialect_combo.set("SQL Server (T-SQL)")
        with (
            mock.patch("metriccontract.gui.filedialog.asksaveasfilename", return_value=str(config)),
            mock.patch("metriccontract.gui.messagebox.showinfo") as info,
            mock.patch("metriccontract.gui.messagebox.showerror") as error,
        ):
            app._create_default_contract()
            self._wait_for_check(app)
        info.assert_called_once()
        error.assert_not_called()
        self.assertEqual(load_contract(config).defaults.dialect, "tsql")
        assert app.report is not None
        self.assertEqual(app.report.items[0].status, "pass")

        app.dialect_combo.set("MySQL")
        self._run_check(app)
        assert app.report is not None
        self.assertEqual(app.report.items[0].status, "pass")

    def test_removing_import_and_switching_contract_marks_old_results_stale(self) -> None:
        config = self.demo / "metriccontract.yaml"
        sql_dir = self.demo / "sql"
        gmv = sql_dir / "ads_gmv_daily.sql"
        app = MetricContractApp(self.window, config_path=config)
        app._add_paths([sql_dir, gmv, gmv])
        self._wait_for(lambda: "SQL 文件数：4" in app.scope_var.get())
        self.assertIn("仅检查导入项 · 已选 2 个路径", app.scope_var.get())
        self._run_check(app)
        report = app.report
        self.assertTrue(app.accept_button.instate(["!disabled"]))
        app.paths_list.selection_set(0)
        app._refresh_actions()
        self.assertTrue(app.remove_paths_button.instate(["!disabled"]))
        app.remove_paths_button.invoke()
        self.assertEqual(app.imported_paths, [str(gmv)])
        self.assertIs(app.report, report)
        self.assertIn("需重查", app.summary_var.get())
        self.assertTrue(app.accept_button.instate(["disabled"]))
        self.assertTrue(app.export_button.instate(["disabled"]))
        self._wait_for(lambda: "SQL 文件数：1" in app.scope_var.get())
        self._run_check(app)
        self.assertTrue(app.accept_button.instate(["!disabled"]))
        app._clear_paths()
        self.assertIn("按完整契约检查", app.scope_var.get())
        self._wait_for(lambda: "SQL 文件数：4" in app.scope_var.get())
        self._run_check(app)
        alternate = config.with_name("alternate.yaml")
        shutil.copyfile(config, alternate)
        with mock.patch(
            "metriccontract.gui.filedialog.askopenfilename", return_value=str(alternate)
        ):
            app._choose_contract()
        self.assertTrue(app.accept_button.instate(["disabled"]))
        self.assertIn("需重查", app.summary_var.get())
        self._run_check(app)
        self.assertEqual(app.controller.config_path, alternate)
        self.assertTrue(app.accept_button.instate(["!disabled"]))

    def test_background_file_count_ignores_superseded_scope(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        entered, release = Event(), Event()

        def count(controller: GuiController) -> int:
            if len(controller.paths) == 1:
                entered.set()
                release.wait(5)
                return 99
            return 2

        with mock.patch.object(GuiController, "count_files", autospec=True, side_effect=count):
            app._add_paths([self.demo / "sql" / "ads_gmv_daily.sql"])
            try:
                self._wait_for(entered.is_set)
                self.assertTrue(app.check_button.instate(["!disabled"]))
                app._add_paths([self.demo / "sql" / "ads_aov_daily.sql"])
                self.assertIn("待统计", app.scope_var.get())
            finally:
                release.set()
            self._wait_for(lambda: "SQL 文件数：2" in app.scope_var.get())

    def test_relative_contract_survives_a_change_of_working_directory(self) -> None:
        with chdir(self.demo):
            app = MetricContractApp(self.window, config_path="metriccontract.yaml", paths=["sql"])
        self._run_check(app)
        self.assertEqual(app.controller.config_path, self.demo / "metriccontract.yaml")
        self.assertEqual(app.controller.paths, (self.demo / "sql",))
        self.assertIsNotNone(app.report)

    def test_partial_import_renders_unchecked_metrics(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        app._add_paths([str(self.demo / "sql" / "ads_aov_daily.sql")])
        self._run_check(app)
        self.assertIsNotNone(app.report)
        assert app.report is not None
        self.assertEqual(app.report.counts()["pass"], 1)
        self.assertEqual(app.report.counts()["missing"], 0)
        self.assertEqual(app.report.counts()["unscanned"], 3)
        self.assertEqual(app.dashboard_cards["unscanned"].cget("text"), "3")
        self.assertIn("已判定项通过率 100%", app.health_var.get())
        self.assertIn("未检查", app.status_var.get())

    def test_empty_reason_is_rejected_before_write(self) -> None:
        app = MetricContractApp(
            self.window,
            config_path=self.demo / "metriccontract.yaml",
        )
        self._run_check(app)
        gmv_id = next(iid for iid, row in app.rows.items() if row.metric == "gmv_daily")
        app.metric_tree.selection_set(gmv_id)
        app.reason_var.set("")
        with (
            mock.patch.object(app, "_confirm_preview") as ask,
            mock.patch("metriccontract.gui.messagebox.showwarning") as warning,
        ):
            app._accept_selected()
        ask.assert_not_called()
        warning.assert_called_once_with(
            "缺少原因",
            "请填写变更原因。",
            parent=self.window,
        )

    def test_check_render_diff_and_confirm_accept(self) -> None:
        app = MetricContractApp(
            self.window,
            config_path=self.demo / "metriccontract.yaml",
        )
        self._run_check(app)
        rows = {row.metric: row for row in app.rows.values()}
        self.assertEqual(rows["gmv_daily"].status, "drift")
        self.assertEqual(app.dashboard_cards["drift"].cget("text"), "1")
        self.assertGreater(len(app.dashboard_canvas.find_all()), 0)
        self.assertIn("通过率", app.health_var.get())
        gmv_id = next(iid for iid, row in app.rows.items() if row.metric == "gmv_daily")
        app.metric_tree.selection_set(gmv_id)
        app._on_metric_select()
        self.assertGreater(len(app.detail_tree.get_children()), 0)

        app.reason_var.set("GUI 冒烟确认")
        with (
            mock.patch.object(app, "_confirm_preview", return_value=True) as confirm,
            mock.patch("metriccontract.gui.messagebox.showinfo"),
            mock.patch("metriccontract.gui.messagebox.showwarning"),
            mock.patch("metriccontract.gui.messagebox.showerror"),
        ):
            app._accept_selected()
            self._wait_for_check(app)
        self.assertIn("baseline.fingerprint.filters", confirm.call_args.args[0].details)
        rows = {row.metric: row for row in app.rows.values()}
        self.assertEqual(rows["gmv_daily"].status, "pass")

        report_file = self.root / "report.html"
        with (
            mock.patch(
                "metriccontract.gui.filedialog.asksaveasfilename",
                return_value=str(report_file),
            ),
            mock.patch("metriccontract.gui.messagebox.showinfo"),
        ):
            app._export_html()
        self.assertIn("<!doctype html>", report_file.read_text(encoding="utf-8"))

    def test_cancel_in_real_preview_leaves_contract_and_backups_untouched(self) -> None:
        config = self.demo / "metriccontract.yaml"
        original = config.read_bytes()
        app = MetricContractApp(self.window, config_path=config)
        self.window.deiconify()
        self._run_check(app)
        app.reason_var.set("仅预览不提交")
        details: list[str] = []
        deadline = monotonic() + 5

        def cancel_preview() -> None:
            dialog = next(
                (
                    widget
                    for widget in self.window.winfo_children()
                    if isinstance(widget, tk.Toplevel)
                ),
                None,
            )
            if monotonic() >= deadline:
                if dialog is not None:
                    dialog.destroy()
                return
            if dialog is None or self.window.grab_current() is not dialog:
                self.window.after(20, cancel_preview)
                return
            try:
                panel = dialog.winfo_children()[0]
                text = next(
                    widget for widget in panel.winfo_children() if isinstance(widget, tk.Text)
                )
                details.append(text.get("1.0", "end-1c"))
                actions = panel.winfo_children()[-1]
                cancel = next(
                    button for button in actions.winfo_children() if button.cget("text") == "取消"
                )
                cancel.invoke()
            finally:
                if dialog.winfo_exists():
                    dialog.destroy()

        self.window.after(100, cancel_preview)
        app._accept_selected()
        self.assertFalse(app._busy)
        self.assertEqual(len(details), 1)
        for expected in ("仅预览不提交", "变更前", "变更后", "baseline.fingerprint.filters"):
            self.assertIn(expected, details[0])
        self.assertEqual(config.read_bytes(), original)
        self.assertFalse(list(self.demo.glob("*.bak")))

    def test_contract_change_during_confirmation_requires_recheck(self) -> None:
        config = self.demo / "metriccontract.yaml"
        edited = config.read_bytes() + b"\n# change while reviewing\n"
        app = MetricContractApp(self.window, config_path=config)
        self._run_check(app)
        app.reason_var.set("复核示例")

        def confirm(_preview) -> bool:
            config.write_bytes(edited)
            return True

        with (
            mock.patch.object(app, "_confirm_preview", side_effect=confirm),
            mock.patch("metriccontract.gui.messagebox.showerror") as error,
        ):
            app._accept_selected()
            self._wait_for_check(app)
        error.assert_called_once()
        self.assertIn("需重查", app.summary_var.get())
        self.assertTrue(app.accept_button.instate(["disabled"]))
        self.assertEqual(config.read_bytes(), edited)
        self.assertFalse(list(self.demo.glob("*.bak")))
        self._run_check(app)
        self.assertTrue(app.accept_button.instate(["!disabled"]))

    def test_filter_combines_query_status_and_severity_but_keeps_full_export(self) -> None:
        sql = "SELECT SUM(amount) AS {metric} FROM demo_orders"
        scope = self.root / "scope"
        actual = write(scope / "actual.sql", sql.format(metric="active_metric"))
        absent = write(scope / "removed.sql", sql.format(metric="absent_metric"))
        write(self.root / "outside" / "untouched.sql", sql.format(metric="outside_metric"))
        config = self.root / "mixed.yaml"
        contract, _ = init_from_path(self.root, dialect="hive", output_path=config)
        contract.sql_paths = ["scope", "outside"]
        contract.metrics = [
            metric for metric in contract.metrics if metric.name.endswith("_metric")
        ]
        write_contract_file(config, contract)
        write(actual, sql.format(metric="active_metric") + " WHERE is_paid = 1")
        absent.unlink()
        app = MetricContractApp(self.window, config_path=config, paths=[scope])
        self._run_check(app)
        self.assertEqual(
            {row.metric: row.status for row in app.rows.values()},
            {"active_metric": "drift", "absent_metric": "missing", "outside_metric": "unscanned"},
        )

        def visible() -> list[str]:
            return [app.rows[iid].metric for iid in app.metric_tree.get_children()]

        app.search_var.set("SCOPE\\ACTUAL.SQL")
        app.status_filter_var.set("漂移")
        app.severity_filter_var.set("BREAKING")
        self.assertEqual(visible(), ["active_metric"])
        self.assertEqual(app.visible_count_var.get(), "显示 1 / 3")
        self.assertEqual(app.dashboard_cards["missing"].cget("text"), "1")
        self.assertEqual(app.dashboard_cards["unscanned"].cget("text"), "1")
        report_file = self.root / "filtered-view.html"
        with (
            mock.patch(
                "metriccontract.gui.filedialog.asksaveasfilename", return_value=str(report_file)
            ),
            mock.patch("metriccontract.gui.messagebox.showinfo"),
        ):
            app._export_html()
        text = report_file.read_text(encoding="utf-8")
        for metric in ("active_metric", "absent_metric", "outside_metric"):
            self.assertIn(metric, text)

        app.severity_filter_var.set("WARN")
        self.assertFalse(visible())
        self.assertFalse(app.metric_tree.selection())
        self.assertTrue(app.accept_button.instate(["disabled"]))
        app.search_var.set("ABSENT_METRIC")
        app.status_filter_var.set("缺失")
        self.assertEqual(visible(), ["absent_metric"])
        app.search_var.set("")
        app.severity_filter_var.set("全部等级")
        app.status_filter_var.set("未检查")
        self.assertEqual(visible(), ["outside_metric"])

    def test_missing_contract_can_be_generated_from_imported_sql(self) -> None:
        standalone = self.root / "standalone"
        shutil.copytree(self.demo / "sql", standalone / "sql")
        with (standalone / "sql" / "ads_gmv_daily.sql").open("a", encoding="utf-8") as handle:
            handle.write("\nSELECT SUM(order_amount) AS gmv_daily FROM demo_orders;\n")
        app = MetricContractApp(
            self.window,
            config_path=standalone / "metriccontract.yaml",
        )
        app._add_paths([standalone / "sql"])
        with (
            mock.patch("metriccontract.gui.messagebox.askyesno", return_value=True),
            mock.patch("metriccontract.gui.messagebox.showinfo"),
            mock.patch("metriccontract.gui.messagebox.showwarning"),
            mock.patch("metriccontract.gui.messagebox.showerror"),
        ):
            self._run_check(app)
        self.assertTrue((standalone / "sql" / "metriccontract.yaml").is_file())
        self.assertEqual({row.status for row in app.rows.values()}, {"pass"})
        self.assertIn("gmv_daily_2", {row.metric for row in app.rows.values()})
        self.assertEqual(len(app.rows), 5)

    def test_scan_keeps_tk_responsive_and_blocks_repeat_or_write(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        self._run_check(app)
        entered = Event()
        release = Event()
        tick = Event()
        real_check = GuiController.check

        def delayed_check(controller: GuiController) -> CheckReport:
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test did not release the check")
            return real_check(controller)

        with (
            mock.patch.object(
                GuiController, "check", autospec=True, side_effect=delayed_check
            ) as check,
            mock.patch.object(GuiController, "accept", autospec=True) as accept,
            mock.patch("metriccontract.gui.messagebox.showerror") as error,
        ):
            try:
                app.run_check()
                self.window.after(1, tick.set)
                self._wait_for(lambda: entered.is_set() and tick.is_set())
                self.assertTrue(app.check_button.instate(["disabled"]))
                self.assertTrue(app.accept_button.instate(["disabled"]))
                self.assertTrue(app.export_button.instate(["disabled"]))
                self.assertIsNone(app.report)
                self.assertFalse(app.metric_tree.get_children())
                app.run_check()
                app._accept_selected()
                check.assert_called_once()
                accept.assert_not_called()
            finally:
                release.set()
            self._wait_for_check(app)
        error.assert_not_called()
        self.assertTrue(app.check_button.instate(["!disabled"]))
        self.assertTrue(app.export_button.instate(["!disabled"]))

    def test_failed_recheck_clears_previous_result_and_can_retry(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        self._run_check(app)
        self.assertTrue(app.detail_tree.get_children())
        with (
            mock.patch.object(GuiController, "check", side_effect=OSError("synthetic read error")),
            mock.patch("metriccontract.gui.messagebox.showerror") as error,
        ):
            self._run_check(app)
        error.assert_called_once()
        self.assertIsNone(app.report)
        self.assertFalse(app.detail_tree.get_children())
        self.assertTrue(app.check_button.instate(["!disabled"]))
        self.assertTrue(app.export_button.instate(["disabled"]))
        self.assertIn(str(self.demo / "metriccontract.yaml"), app.issue_text.get("1.0", "end-1c"))
        self.assertIn("synthetic read error", app.issue_text.get("1.0", "end-1c"))

        self._run_check(app)
        self.assertIsNotNone(app.report)
        self.assertNotIn("synthetic read error", app.issue_text.get("1.0", "end-1c"))

    def test_close_cancels_read_only_poll_before_destroying_widgets(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        entered, release, finished = Event(), Event(), Event()

        def delayed_check() -> CheckReport:
            entered.set()
            release.wait(5)
            finished.set()
            return CheckReport()

        with mock.patch.object(GuiController, "check", side_effect=delayed_check):
            try:
                app.run_check()
                self._wait_for(entered.is_set)
                self.assertIsNotNone(app._poll_id)
                app._close()
                self.assertIsNone(app._poll_id)
            finally:
                release.set()
                self.assertTrue(finished.wait(5))

    def test_field_details_keep_complete_values_and_selection(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        before = " AND ".join(f"field_{index} = 1" for index in range(80))
        after = f"{before}\nAND status = 'active'"
        report = CheckReport(
            items=[
                CheckItem(
                    metric="demo_metric",
                    source="long path/demo.sql",
                    status="drift",
                    diff=MetricDiff(
                        metric="demo_metric",
                        changes=[
                            FieldChange(
                                field="sources",
                                severity=Severity.WARN,
                                before=["a"],
                                after=["b"],
                                message="来源变化",
                            ),
                            FieldChange(
                                field="filters",
                                severity=Severity.BREAKING,
                                before=before,
                                after=after,
                                message="过滤条件变化",
                            ),
                        ],
                    ),
                )
            ]
        )
        with mock.patch.object(GuiController, "check", return_value=report):
            self._run_check(app)
        self.assertEqual(app.source_var.get(), "long path/demo.sql")
        self.assertEqual(app.before_text.get("1.0", "end-1c"), "a")
        app.detail_tree.selection_set("1")
        self.window.update()
        self.assertEqual(app.detail_message_var.get(), "过滤条件变化")
        self.assertEqual(app.before_text.get("1.0", "end-1c"), before)
        self.assertEqual(app.after_text.get("1.0", "end-1c"), after)
        with (
            mock.patch.object(self.window, "clipboard_clear") as clear,
            mock.patch.object(self.window, "clipboard_append") as copy,
        ):
            app.copy_source_button.invoke()
            copy.assert_called_once_with("long path/demo.sql")
            app.copy_diff_button.invoke()
        self.assertEqual(clear.call_count, 2)
        copied = copy.call_args.args[0]
        for expected in (before, after, "sources [WARN]", "filters [BREAKING]"):
            self.assertIn(expected, copied)
        self.assertNotIn("…", copied)

    def test_unverified_items_are_visible_in_dashboard_and_diagnostics(self) -> None:
        app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        report = CheckReport(
            items=[
                CheckItem(metric="checked", status="pass"),
                CheckItem(
                    metric="ambiguous",
                    source="sql/a.sql",
                    status="error",
                    message="同名指标匹配有歧义",
                ),
                CheckItem(
                    metric="outside",
                    source="sql/b.sql",
                    status="unscanned",
                    message="指标来源不在本次导入范围",
                ),
            ],
            scan_issues=[
                ScanIssue(source="sql/a.sql", line=2, message="SQL 解析失败", severity="error")
            ],
            scanned_files=1,
        )
        with mock.patch.object(GuiController, "check", return_value=report):
            self._run_check(app)
        self.assertEqual(app.dashboard_cards["pass"].cget("text"), "1")
        self.assertEqual(app.dashboard_cards["error"].cget("text"), "1")
        self.assertEqual(app.dashboard_cards["unscanned"].cget("text"), "1")
        health = app.health_var.get()
        self.assertIn("已判定项通过率 100%", health)
        self.assertIn("1/3 已判定", health)
        self.assertIn("未判定 2", health)
        self.assertEqual(app.status_var.get(), "检查结束：存在未检查或无法判定的项目")
        self.assertEqual(app.issue_title_var.get(), "扫描诊断 · 3 条")
        diagnostics = app.issue_text.get("1.0", "end-1c")
        for expected in (
            "sql/a.sql:2 [ERROR] SQL 解析失败",
            "指标 ambiguous [错误] 同名指标匹配有歧义",
            "指标 outside [未检查] 指标来源不在本次导入范围",
        ):
            self.assertIn(expected, diagnostics)

    def test_compact_layout_keeps_both_values_and_controls_visible(self) -> None:
        self.window.tk.call("tk", "scaling", 96 / 72)
        with (
            mock.patch.object(self.window, "winfo_screenwidth", return_value=1280),
            mock.patch.object(self.window, "winfo_screenheight", return_value=720),
        ):
            app = MetricContractApp(self.window, config_path=self.demo / "metriccontract.yaml")
        self.window.deiconify()
        self._run_check(app)
        self.window.update_idletasks()
        for widget in (app.before_text, app.after_text):
            self.assertGreaterEqual(widget.winfo_height(), 55)
        for widget in (
            app.check_button,
            app.remove_paths_button,
            app.search_entry,
            app.copy_diff_button,
            app.export_button,
            app.issue_text,
        ):
            self.assertTrue(widget.winfo_viewable())
            self.assertLessEqual(
                widget.winfo_rooty() + widget.winfo_height(),
                self.window.winfo_rooty() + self.window.winfo_height(),
            )
            self.assertLessEqual(
                widget.winfo_rootx() + widget.winfo_width(),
                self.window.winfo_rootx() + self.window.winfo_width(),
            )


@unittest.skipUnless(
    os.environ.get("METRICCONTRACT_RUN_GUI_TESTS") == "1",
    "set METRICCONTRACT_RUN_GUI_TESTS=1 to run desktop GUI tests",
)
class DesktopSelfTest(unittest.TestCase):
    def test_builtin_self_test_exercises_real_desktop_workflow(self) -> None:
        if tk is None:
            self.skipTest("Tkinter is not available")
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display is not available: {exc}")
        window.withdraw()
        window.destroy()
        from metriccontract.desktop_selftest import run_gui_self_test

        run_gui_self_test()


if __name__ == "__main__":
    unittest.main()
