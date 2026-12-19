"""Built-in end-to-end desktop smoke test for packaged applications."""

from __future__ import annotations

import contextlib
import tempfile
from collections.abc import Callable
from pathlib import Path
from time import monotonic, sleep
from typing import Any

from .baseline_review import BaselinePreview


def _wait_for(root: Any, condition: Callable[[], bool], label: str, timeout: float = 20.0) -> None:
    deadline = monotonic() + timeout
    while not condition() and monotonic() < deadline:
        root.update()
        sleep(0.01)
    if not condition():
        raise RuntimeError(f"桌面自检超时：{label}")


def run_gui_self_test() -> None:
    """Exercise import, default contract, drift detail, preview writeback, and export."""

    import tkinter as tk
    from tkinter import filedialog, messagebox

    from . import gui

    root = tk.Tk()
    root.withdraw()
    original_save = filedialog.asksaveasfilename
    original_yesno = messagebox.askyesno
    original_info = messagebox.showinfo
    original_warning = messagebox.showwarning
    original_error = messagebox.showerror
    errors: list[str] = []
    preview_details: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="metriccontract-selftest-") as temp:
            base = Path(temp)
            sql_dir = base / "sql"
            sql_dir.mkdir()
            sql_file = sql_dir / "orders.sql"
            sql_file.write_text(
                "SELECT region_id, SUM(amount) AS revenue FROM orders "
                "WHERE status = 'PAID' GROUP BY region_id;\n",
                encoding="utf-8",
            )
            config_path = base / "metriccontract.yaml"
            report_path = base / "metriccontract-report.html"

            def save_dialog(**kwargs: Any) -> str:
                title = str(kwargs.get("title", ""))
                return str(report_path if "HTML" in title else config_path)

            def reject_dialog(*args: Any, **_kwargs: Any) -> bool:
                errors.append(": ".join(str(arg) for arg in args))
                return False

            def show_info(*_args: Any, **_kwargs: Any) -> str:
                return "ok"

            def record_error(*args: Any, **_kwargs: Any) -> str:
                errors.append(": ".join(str(arg) for arg in args))
                return "ok"

            filedialog.asksaveasfilename = save_dialog
            messagebox.askyesno = reject_dialog
            messagebox.showinfo = show_info
            messagebox.showwarning = record_error
            messagebox.showerror = record_error

            app = gui.MetricContractApp(root, config_path=config_path, paths=[sql_dir])
            app.new_dialect_var.set("PostgreSQL")
            app._create_default_contract()
            _wait_for(
                root,
                lambda: config_path.is_file() and app.report is not None and not app._busy,
                "生成默认契约",
            )
            if errors:
                raise RuntimeError("；".join(errors))

            sql_file.write_text(
                "SELECT region_id, SUM(amount) AS revenue FROM orders "
                "WHERE status = 'REFUNDED' GROUP BY region_id;\n",
                encoding="utf-8",
            )
            app.run_check()
            _wait_for(
                root,
                lambda: (
                    not app._busy
                    and app.report is not None
                    and any(row.status == "drift" for row in app.rows.values())
                ),
                "检查漂移",
            )
            if errors:
                raise RuntimeError("；".join(errors))

            metric_iid = next(iid for iid, row in app.rows.items() if row.status == "drift")
            app.metric_tree.selection_set(metric_iid)
            app._on_metric_select()
            field_iid = next(
                (
                    iid
                    for iid in app.detail_tree.get_children()
                    if app.detail_tree.item(iid, "values")[0] == "filters"
                ),
                None,
            )
            if field_iid is None:
                raise RuntimeError("未能定位 filters 字段差异")
            app.detail_tree.selection_set(field_iid)
            app._on_field_select()
            before = app.before_text.get("1.0", "end-1c")
            after = app.after_text.get("1.0", "end-1c")
            if "PAID" not in before or "REFUNDED" not in after:
                raise RuntimeError("桌面详情未显示完整变更前后值")

            app.reason_var.set("桌面发布自检")

            def confirm_preview(preview: BaselinePreview) -> bool:
                preview_details.append(preview.details)
                return True

            app._confirm_preview = confirm_preview  # type: ignore[method-assign]
            app._accept_selected()
            _wait_for(
                root,
                lambda: (
                    not app._busy
                    and app.report is not None
                    and bool(app.rows)
                    and all(row.status == "pass" for row in app.rows.values())
                ),
                "预览写回后复检",
            )
            if not preview_details or not all(
                expected in preview_details[0] for expected in ("filters", "PAID", "REFUNDED")
            ):
                raise RuntimeError("写回预览未展示完整字段前后值")
            if not list(base.glob(".*.bak")):
                raise RuntimeError("写回未生成本地备份")

            app._export_html()
            if not report_path.is_file():
                raise RuntimeError("未能导出 HTML 报告")
            html = report_path.read_text(encoding="utf-8")
            if "<!doctype html>" not in html.lower() or "revenue" not in html:
                raise RuntimeError("导出的 HTML 报告缺少指标内容")
            if errors:
                raise RuntimeError("；".join(errors))
    finally:
        filedialog.asksaveasfilename = original_save
        messagebox.askyesno = original_yesno
        messagebox.showinfo = original_info
        messagebox.showwarning = original_warning
        messagebox.showerror = original_error
        with contextlib.suppress(Exception):
            root.destroy()
