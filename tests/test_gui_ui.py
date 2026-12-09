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

from metriccontract.gui_model import GuiController
from metriccontract.models import CheckItem, CheckReport, FieldChange, MetricDiff, Severity

from .helpers import remove_scratch, scratch_dir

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
            mock.patch("metriccontract.gui.messagebox.askyesno") as ask,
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
            mock.patch("metriccontract.gui.messagebox.askyesno", return_value=True),
            mock.patch("metriccontract.gui.messagebox.showinfo"),
            mock.patch("metriccontract.gui.messagebox.showwarning"),
            mock.patch("metriccontract.gui.messagebox.showerror"),
        ):
            app._accept_selected()
            self._wait_for_check(app)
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
        for widget in (app.check_button, app.export_button, app.issue_text):
            self.assertTrue(widget.winfo_viewable())
            self.assertLessEqual(
                widget.winfo_rooty() + widget.winfo_height(),
                self.window.winfo_rooty() + self.window.winfo_height(),
            )


if __name__ == "__main__":
    unittest.main()
