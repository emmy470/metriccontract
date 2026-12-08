from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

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
        self.addCleanup(self.window.destroy)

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

    def test_empty_reason_is_rejected_before_write(self) -> None:
        app = MetricContractApp(
            self.window,
            config_path=self.demo / "metriccontract.yaml",
        )
        app.run_check()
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
        app.run_check()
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
            app.run_check()
        self.assertTrue((standalone / "sql" / "metriccontract.yaml").is_file())
        self.assertEqual({row.status for row in app.rows.values()}, {"pass"})
        self.assertIn("gmv_daily_2", {row.metric for row in app.rows.values()})
        self.assertEqual(len(app.rows), 5)


if __name__ == "__main__":
    unittest.main()
