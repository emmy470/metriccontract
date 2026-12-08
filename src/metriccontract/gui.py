"""Desktop visualizer for importing SQL files and confirming baseline updates."""

from __future__ import annotations

import contextlib
import ctypes
import sys
import tkinter as tk
from collections.abc import Sequence
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Literal

from . import __version__
from .errors import MetricContractError
from .gui_dashboard import (
    SEVERITY_COLORS,
    SEVERITY_LABELS,
    SEVERITY_ORDER,
    STATUS_COLORS,
    STATUS_LABELS,
    STATUS_ORDER,
    DashboardData,
    build_dashboard,
)
from .gui_model import GuiController, MetricRow, build_metric_rows
from .models import CheckItem, CheckReport
from .report import render_html
from .report.common import format_value, summary_line


def _enable_high_dpi() -> None:
    if sys.platform != "win32":
        return
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]


def gui_runtime_check() -> str:
    """Verify that Tk can create a window and return its Tcl/Tk version."""

    root = tk.Tk()
    root.withdraw()
    try:
        return str(root.tk.call("info", "patchlevel"))
    finally:
        root.destroy()


def _set_window_icon(root: tk.Tk) -> tk.PhotoImage | None:
    """Load the packaged PNG mark when the asset is available."""

    icon_path = Path(__file__).resolve().parent / "assets" / "metriccontract.png"
    if not icon_path.is_file():
        return None
    try:
        image = tk.PhotoImage(file=str(icon_path))
        root.iconphoto(True, image)
        return image
    except tk.TclError:
        return None


class MetricContractApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        config_path: str | Path = "metriccontract.yaml",
        paths: Sequence[str | Path] = (),
    ) -> None:
        self.root = root
        self.controller = GuiController(Path(config_path), tuple(Path(path) for path in paths))
        self.imported_paths = [str(Path(path)) for path in paths]
        self.rows: dict[str, MetricRow] = {}
        self.items_by_metric: dict[str, CheckItem] = {}
        self.report: CheckReport | None = None
        self.dashboard_data: DashboardData | None = None
        self.dashboard_cards: dict[str, tk.Label] = {}
        self._icon_image = _set_window_icon(root)

        self.contract_var = tk.StringVar(value=str(config_path))
        self.reason_var = tk.StringVar(value="")
        self.summary_var = tk.StringVar(value="尚未运行检查")
        self.status_var = tk.StringVar(value="就绪")

        self._build()
        if Path(config_path).is_file():
            self.root.after(100, self.run_check)

    def _build(self) -> None:
        self.root.title(f"metriccontract {__version__} — 指标口径可视化")
        self.root.geometry("1360x920")
        self.root.minsize(1100, 720)

        style = ttk.Style(self.root)
        for theme in ("vista", "clam", "default"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"))
        style.configure("Summary.TLabel", font=("Segoe UI", 10))
        style.configure("Metric.Treeview", rowheight=27)
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))

        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="metriccontract 可视化", style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            header,
            text="导入 SQL → 查看字段级差异 → 选择指标 → 确认写回基线",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        contract_frame = ttk.LabelFrame(outer, text="契约与 SQL 文件", padding=10)
        contract_frame.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        contract_frame.columnconfigure(1, weight=1)

        ttk.Label(contract_frame, text="契约文件").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.contract_entry = ttk.Entry(contract_frame, textvariable=self.contract_var)
        self.contract_entry.grid(row=0, column=1, sticky="ew")
        ttk.Button(contract_frame, text="选择契约…", command=self._choose_contract).grid(
            row=0, column=2, padx=(8, 0)
        )
        ttk.Button(
            contract_frame,
            text="生成默认契约…",
            command=self._create_default_contract,
        ).grid(row=0, column=3, padx=(8, 0))
        ttk.Button(
            contract_frame, text="运行检查", command=self.run_check, style="Accent.TButton"
        ).grid(row=0, column=4, padx=(8, 0))

        ttk.Label(contract_frame, text="导入路径").grid(
            row=1, column=0, sticky="nw", padx=(0, 8), pady=(9, 0)
        )
        path_box = ttk.Frame(contract_frame)
        path_box.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(9, 0))
        path_box.columnconfigure(0, weight=1)
        self.paths_list = tk.Listbox(
            path_box,
            height=3,
            activestyle="none",
            selectmode=tk.EXTENDED,
            exportselection=False,
        )
        self.paths_list.grid(row=0, column=0, sticky="ew")
        path_scroll = ttk.Scrollbar(path_box, orient=tk.VERTICAL, command=self.paths_list.yview)
        path_scroll.grid(row=0, column=1, sticky="ns")
        self.paths_list.configure(yscrollcommand=path_scroll.set)
        ttk.Label(
            path_box,
            text="没有契约时，导入 SQL 后可直接运行检查或点「生成默认契约」；导入路径只扫描这些路径。",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        path_buttons = ttk.Frame(contract_frame)
        path_buttons.grid(row=1, column=3, sticky="ne", pady=(9, 0), padx=(8, 0))
        ttk.Button(path_buttons, text="导入 SQL…", command=self._import_sql_files).pack(fill=tk.X)
        ttk.Button(path_buttons, text="导入目录…", command=self._import_sql_directory).pack(
            fill=tk.X, pady=(4, 0)
        )
        ttk.Button(path_buttons, text="清空导入", command=self._clear_paths).pack(
            fill=tk.X, pady=(4, 0)
        )
        self._refresh_paths()

        action_frame = ttk.Frame(outer)
        action_frame.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        action_frame.columnconfigure(1, weight=1)
        ttk.Label(action_frame, text="变更原因").grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(action_frame, textvariable=self.reason_var).grid(row=0, column=1, sticky="ew")
        self.accept_button = ttk.Button(
            action_frame,
            text="接受选中基线…",
            command=self._accept_selected,
            state=tk.DISABLED,
        )
        self.accept_button.grid(row=0, column=2, padx=(8, 0))
        self.export_button = ttk.Button(
            action_frame,
            text="导出 HTML…",
            command=self._export_html,
            state=tk.DISABLED,
        )
        self.export_button.grid(row=0, column=3, padx=(8, 0))

        dashboard = ttk.LabelFrame(outer, text="口径健康概览", padding=8)
        dashboard.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        dashboard.columnconfigure(1, weight=1)

        cards = tk.Frame(dashboard)
        cards.grid(row=0, column=0, sticky="nw")
        for index, status in enumerate(STATUS_ORDER):
            card = tk.Frame(cards, bg=STATUS_COLORS[status], padx=10, pady=5)
            card.grid(row=0, column=index, padx=(0, 6))
            tk.Label(
                card,
                text=STATUS_LABELS[status],
                bg=STATUS_COLORS[status],
                fg="#ffffff",
                font=("Segoe UI", 8),
            ).pack(anchor="w")
            value = tk.Label(
                card,
                text="—",
                bg=STATUS_COLORS[status],
                fg="#ffffff",
                font=("Segoe UI", 16, "bold"),
            )
            value.pack(anchor="w")
            self.dashboard_cards[status] = value

        visual = ttk.Frame(dashboard)
        visual.grid(row=0, column=1, sticky="ew", padx=(14, 0))
        visual.columnconfigure(0, weight=1)
        self.health_var = tk.StringVar(value="通过率 —")
        ttk.Label(visual, textvariable=self.health_var).grid(row=0, column=0, sticky="w")
        self.dashboard_canvas = tk.Canvas(
            visual,
            height=62,
            width=560,
            highlightthickness=0,
            background="#ffffff",
        )
        self.dashboard_canvas.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.dashboard_canvas.bind(
            "<Configure>",
            lambda _event: self._draw_dashboard(self.dashboard_data),
        )

        ttk.Label(outer, textvariable=self.summary_var, style="Summary.TLabel").grid(
            row=4, column=0, sticky="w", pady=(0, 8)
        )

        paned = ttk.Panedwindow(outer, orient=tk.VERTICAL)
        paned.grid(row=5, column=0, sticky="nsew")
        outer.rowconfigure(5, weight=1)

        metrics_frame = ttk.LabelFrame(paned, text="指标结果", padding=6)
        metrics_frame.columnconfigure(0, weight=1)
        metrics_frame.rowconfigure(0, weight=1)
        self.metric_tree = ttk.Treeview(
            metrics_frame,
            columns=("metric", "status", "severity", "changes", "source"),
            show="headings",
            selectmode="extended",
            style="Metric.Treeview",
        )
        column_specs: tuple[tuple[str, str, int, Literal["w", "center"]], ...] = (
            ("metric", "指标", 260, "w"),
            ("status", "状态", 90, "center"),
            ("severity", "最高等级", 100, "center"),
            ("changes", "变更数", 80, "center"),
            ("source", "SQL 来源", 520, "w"),
        )
        for column, title, width, anchor in column_specs:
            self.metric_tree.heading(column, text=title)
            self.metric_tree.column(column, width=width, anchor=anchor, stretch=column == "source")
        self.metric_tree.grid(row=0, column=0, sticky="nsew")
        metric_scroll = ttk.Scrollbar(
            metrics_frame, orient=tk.VERTICAL, command=self.metric_tree.yview
        )
        metric_scroll.grid(row=0, column=1, sticky="ns")
        self.metric_tree.configure(yscrollcommand=metric_scroll.set)
        self.metric_tree.bind("<<TreeviewSelect>>", self._on_metric_select)
        self.metric_tree.tag_configure("drift", foreground="#cf222e")
        self.metric_tree.tag_configure("new", foreground="#0969da")
        self.metric_tree.tag_configure("missing", foreground="#9a6700")
        self.metric_tree.tag_configure("error", foreground="#cf222e")
        self.metric_tree.tag_configure("pass", foreground="#1a7f37")
        paned.add(metrics_frame, weight=3)

        detail_frame = ttk.LabelFrame(paned, text="字段级差异", padding=6)
        detail_frame.columnconfigure(0, weight=1)
        detail_frame.rowconfigure(0, weight=1)
        self.detail_tree = ttk.Treeview(
            detail_frame,
            columns=("field", "severity", "before", "after", "message"),
            show="headings",
        )
        for column, title, width in (
            ("field", "字段", 150),
            ("severity", "等级", 90),
            ("before", "变更前", 360),
            ("after", "变更后", 360),
            ("message", "说明", 260),
        ):
            self.detail_tree.heading(column, text=title)
            self.detail_tree.column(column, width=width, anchor="w")
        self.detail_tree.grid(row=0, column=0, sticky="nsew")
        detail_y = ttk.Scrollbar(detail_frame, orient=tk.VERTICAL, command=self.detail_tree.yview)
        detail_y.grid(row=0, column=1, sticky="ns")
        detail_x = ttk.Scrollbar(detail_frame, orient=tk.HORIZONTAL, command=self.detail_tree.xview)
        detail_x.grid(row=1, column=0, sticky="ew")
        self.detail_tree.configure(yscrollcommand=detail_y.set, xscrollcommand=detail_x.set)
        self.detail_tree.tag_configure("breaking", foreground="#cf222e")
        self.detail_tree.tag_configure("warn", foreground="#9a6700")
        self.detail_tree.tag_configure("info", foreground="#0969da")
        paned.add(detail_frame, weight=2)

        issue_frame = ttk.LabelFrame(outer, text="扫描提示", padding=6)
        issue_frame.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        issue_frame.columnconfigure(0, weight=1)
        self.issue_text = tk.Text(issue_frame, height=3, wrap="word", state=tk.DISABLED)
        self.issue_text.grid(row=0, column=0, sticky="ew")
        issue_scroll = ttk.Scrollbar(issue_frame, orient=tk.VERTICAL, command=self.issue_text.yview)
        issue_scroll.grid(row=0, column=1, sticky="ns")
        self.issue_text.configure(yscrollcommand=issue_scroll.set)

        ttk.Label(self.root, textvariable=self.status_var, anchor="w", padding=(14, 4)).pack(
            fill=tk.X, side=tk.BOTTOM
        )

        self.root.bind("<F5>", lambda _event: self.run_check())
        self.root.bind("<Control-Return>", lambda _event: self.run_check())

    def _choose_contract(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 metriccontract 契约",
            filetypes=(("YAML", "*.yaml *.yml"), ("所有文件", "*.*")),
        )
        if not path:
            return
        self.contract_var.set(path)
        self.run_check()

    def _import_sql_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="导入 SQL 文件",
            filetypes=(("SQL", "*.sql"), ("所有文件", "*.*")),
        )
        if paths:
            self._add_paths(paths)

    def _import_sql_directory(self) -> None:
        path = filedialog.askdirectory(parent=self.root, title="导入 SQL 目录")
        if path:
            self._add_paths([path])

    def _add_paths(self, paths: Sequence[str]) -> None:
        existing = {str(Path(path).resolve()) for path in self.imported_paths}
        for path in paths:
            resolved = str(Path(path).resolve())
            if resolved not in existing:
                existing.add(resolved)
                self.imported_paths.append(resolved)
        self._refresh_paths()

    def _clear_paths(self) -> None:
        self.imported_paths.clear()
        self._refresh_paths()

    def _refresh_paths(self) -> None:
        self.paths_list.delete(0, tk.END)
        for path in self.imported_paths:
            self.paths_list.insert(tk.END, path)
        count = len(self.imported_paths)
        if count and not Path(self.contract_var.get().strip()).is_file():
            self.status_var.set(f"已导入 {count} 个路径；契约不存在，可生成默认契约")
        else:
            self.status_var.set(
                f"已导入 {count} 个路径" if count else "未导入 SQL；将使用契约中的扫描路径"
            )

    def _controller(self) -> GuiController:
        return GuiController(
            Path(self.contract_var.get().strip()),
            tuple(Path(path) for path in self.imported_paths),
        )

    def _create_default_contract(self) -> None:
        if not self.imported_paths:
            messagebox.showwarning(
                "缺少 SQL",
                "请先导入 SQL 文件或目录，再生成默认契约。",
                parent=self.root,
            )
            return
        controller = self._controller()
        try:
            suggested = controller.default_contract_path()
        except MetricContractError as exc:
            messagebox.showerror("无法生成契约", str(exc), parent=self.root)
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="保存默认契约",
            initialdir=str(suggested.parent),
            initialfile=suggested.name,
            defaultextension=".yaml",
            filetypes=(("YAML", "*.yaml *.yml"), ("所有文件", "*.*")),
        )
        if not path:
            return
        self._generate_default_contract(controller, Path(path))

    def _generate_default_contract(self, controller: GuiController, target: Path) -> bool:
        if target.exists() and not messagebox.askyesno(
            "覆盖契约",
            f"契约文件已存在：\n{target}\n\n是否用当前导入 SQL 重新生成？",
            parent=self.root,
        ):
            return False
        self.root.configure(cursor="watch")
        self.status_var.set("正在生成默认契约…")
        self.root.update_idletasks()
        try:
            contract, scan = controller.create_default_contract(target, overwrite=True)
        except (MetricContractError, ValueError, OSError) as exc:
            messagebox.showerror("生成失败", str(exc), parent=self.root)
            return False
        finally:
            self.root.configure(cursor="")
        self.controller = controller
        self.contract_var.set(str(target.resolve()))
        self._clear_results()
        warning_count = sum(issue.severity in ("warn", "error") for issue in scan.issues)
        messagebox.showinfo(
            "默认契约已生成",
            f"已从导入 SQL 生成 {len(contract.metrics)} 个指标。\n"
            f"契约：{target.resolve()}"
            + (f"\n扫描提示：{warning_count} 条" if warning_count else ""),
            parent=self.root,
        )
        self.run_check()
        return True

    def run_check(self) -> None:
        config_text = self.contract_var.get().strip()
        if not config_text or not Path(config_text).is_file():
            if self.imported_paths:
                controller = self._controller()
                try:
                    suggested = controller.default_contract_path()
                except MetricContractError:
                    suggested = None
                if suggested is not None and messagebox.askyesno(
                    "未找到契约",
                    f"当前契约不存在：\n{config_text or '（空）'}\n\n"
                    f"是否根据导入 SQL 生成默认契约？\n{suggested}",
                    parent=self.root,
                ):
                    self._generate_default_contract(controller, suggested)
                return
            messagebox.showerror(
                "缺少契约",
                "请选择 metriccontract.yaml，或先导入 SQL 后生成默认契约。",
                parent=self.root,
            )
            return
        self.root.configure(cursor="watch")
        self.status_var.set("正在扫描 SQL…")
        self.root.update_idletasks()
        try:
            controller = self._controller()
            report = controller.check()
        except (MetricContractError, ValueError, OSError) as exc:
            self.root.configure(cursor="")
            self.summary_var.set("检查失败")
            self.status_var.set(str(exc))
            self._clear_results()
            messagebox.showerror("检查失败", str(exc), parent=self.root)
            return
        finally:
            self.root.configure(cursor="")

        self._clear_results()
        self.controller = controller
        self.report = report
        rows = build_metric_rows(report)
        self.rows = {f"row-{index}": row for index, row in enumerate(rows)}
        self.items_by_metric = {item.metric: item for item in report.items}
        for iid, row in self.rows.items():
            self.metric_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(
                    row.metric,
                    row.status_label,
                    row.severity,
                    row.change_count,
                    row.source,
                ),
                tags=(row.status,),
            )
        self.summary_var.set(
            summary_line(report)
            + f" · 扫描 {report.scanned_files} 个文件"
            + (f" · 配置 {report.config_path}" if report.config_path else "")
        )
        self._render_dashboard(report)
        self._populate_issues()
        self.accept_button.configure(
            state=tk.NORMAL
            if not report.has_error and any(row.can_accept for row in rows)
            else tk.DISABLED
        )
        self.export_button.configure(state=tk.NORMAL)
        first_accept = next(
            (iid for iid, row in self.rows.items() if row.can_accept),
            next(iter(self.rows), None),
        )
        if first_accept is not None:
            self.metric_tree.selection_set(first_accept)
            self.metric_tree.focus(first_accept)
            self._on_metric_select()
        self.status_var.set(f"检查完成：{len(report.items)} 个指标结果")

    def _clear_results(self) -> None:
        self.metric_tree.delete(*self.metric_tree.get_children())
        self.detail_tree.delete(*self.detail_tree.get_children())
        self.rows.clear()
        self.items_by_metric.clear()
        self.rows = {}
        self.report = None
        self.dashboard_data = None
        self.accept_button.configure(state=tk.DISABLED)
        self.export_button.configure(state=tk.DISABLED)
        for value in self.dashboard_cards.values():
            value.configure(text="—")
        self.health_var.set("通过率 —")
        self.dashboard_canvas.delete("all")

    def _render_dashboard(self, report: CheckReport) -> None:
        self.dashboard_data = build_dashboard(report)
        for status in STATUS_ORDER:
            self.dashboard_cards[status].configure(
                text=str(self.dashboard_data.status_counts[status])
            )
        drift = len(self.dashboard_data.drift_metrics)
        missing = len(self.dashboard_data.missing_metrics)
        self.health_var.set(
            f"通过率 {self.dashboard_data.pass_rate:.0%} · 漂移指标 {drift} 个 · 缺失 {missing} 个"
        )
        self._draw_dashboard(self.dashboard_data)

    def _draw_dashboard(self, data: DashboardData | None) -> None:
        canvas = self.dashboard_canvas
        canvas.delete("all")
        if data is None or data.total == 0:
            canvas.create_text(
                12,
                24,
                anchor="w",
                text="尚无检查结果",
                fill="#57606a",
                font=("Segoe UI", 10),
            )
            return

        width = max(canvas.winfo_width(), 560)
        left_width = int(width * 0.55)
        bar_y = 8
        bar_height = 16
        x = 0
        for status in STATUS_ORDER:
            count = data.status_counts[status]
            if count == 0:
                continue
            segment = int(left_width * count / data.total)
            canvas.create_rectangle(
                x,
                bar_y,
                x + max(segment, 2),
                bar_y + bar_height,
                fill=STATUS_COLORS[status],
                outline="",
            )
            x += max(segment, 2)
        canvas.create_text(
            0,
            34,
            anchor="nw",
            text="指标状态",
            fill="#57606a",
            font=("Segoe UI", 8, "bold"),
        )

        legend_x = 0
        for status in STATUS_ORDER:
            text = f"{STATUS_LABELS[status]} {data.status_counts[status]}"
            canvas.create_rectangle(
                legend_x,
                49,
                legend_x + 7,
                56,
                fill=STATUS_COLORS[status],
                outline="",
            )
            canvas.create_text(
                legend_x + 10,
                48,
                anchor="nw",
                text=text,
                fill="#57606a",
                font=("Segoe UI", 8),
            )
            legend_x += 72

        right_x = int(width * 0.61)
        max_changes = max(data.severity_counts.values(), default=0)
        canvas.create_text(
            right_x,
            0,
            anchor="nw",
            text="字段变更等级",
            fill="#57606a",
            font=("Segoe UI", 8, "bold"),
        )
        for index, severity in enumerate(SEVERITY_ORDER):
            y = 14 + index * 14
            label = SEVERITY_LABELS[severity]
            count = data.severity_counts[severity]
            canvas.create_text(
                right_x,
                y,
                anchor="nw",
                text=f"{label} {count}",
                fill=SEVERITY_COLORS[severity],
                font=("Segoe UI", 8, "bold"),
            )
            bar_max = max(width - right_x - 105, 30)
            bar_width = int(bar_max * count / max_changes) if max_changes else 0
            canvas.create_rectangle(
                right_x + 82,
                y + 2,
                right_x + 82 + max(bar_width, 2 if count else 0),
                y + 10,
                fill=SEVERITY_COLORS[severity],
                outline="",
            )
        if not any(data.severity_counts.values()):
            canvas.create_text(
                right_x + 82,
                14,
                anchor="nw",
                text="无字段变更",
                fill="#57606a",
                font=("Segoe UI", 8),
            )

    def _on_metric_select(self, _event: object | None = None) -> None:
        self.detail_tree.delete(*self.detail_tree.get_children())
        selection = self.metric_tree.selection()
        if not selection:
            return
        row = self.rows.get(selection[0])
        if row is None:
            return
        item = self.items_by_metric.get(row.metric)
        if item is None:
            return
        changes = item.diff.changes if item.diff is not None else ()
        if not changes:
            self.detail_tree.insert(
                "",
                tk.END,
                values=("—", "INFO", "—", "—", row.message or "无字段差异"),
                tags=("info",),
            )
            return
        for change in changes:
            self.detail_tree.insert(
                "",
                tk.END,
                values=(
                    change.field,
                    change.severity.value.upper(),
                    format_value(change.before, limit=300),
                    format_value(change.after, limit=300),
                    change.message,
                ),
                tags=(change.severity.value,),
            )

    def _populate_issues(self) -> None:
        report = self.report
        if report is None:
            return
        lines = [
            f"{issue.source}:{issue.line} [{issue.severity}] {issue.message}"
            for issue in report.scan_issues
        ]
        if report.excluded_metrics:
            lines.append("排除指标: " + ", ".join(report.excluded_metrics))
        self.issue_text.configure(state=tk.NORMAL)
        self.issue_text.delete("1.0", tk.END)
        self.issue_text.insert("1.0", "\n".join(lines) if lines else "无扫描问题。")
        self.issue_text.configure(state=tk.DISABLED)

    def _accept_selected(self) -> None:
        selection = self.metric_tree.selection()
        selected = [self.rows[iid] for iid in selection if iid in self.rows]
        if not selected:
            messagebox.showinfo("未选择指标", "请选择需要接受基线的指标。", parent=self.root)
            return
        invalid = [row.metric for row in selected if not row.can_accept]
        if invalid:
            messagebox.showwarning(
                "不能写回",
                "以下指标无法通过 accept 写回：\n" + "\n".join(invalid),
                parent=self.root,
            )
            return
        reason = self.reason_var.get().strip()
        if not reason:
            messagebox.showwarning("缺少原因", "请填写变更原因。", parent=self.root)
            return
        names = [row.metric for row in selected]
        preview = "\n".join(
            f"• {row.metric}（{row.status_label}，{row.change_count} 项）" for row in selected
        )
        confirmed = messagebox.askyesno(
            "确认写回基线",
            f"将接受以下 {len(names)} 个指标：\n\n{preview}\n\n"
            f"原因：{reason}\n"
            f"契约：{self.contract_var.get().strip()}\n\n"
            "该操作会重写 YAML，提交前请检查 diff。继续？",
            parent=self.root,
        )
        if not confirmed:
            return
        self.root.configure(cursor="watch")
        try:
            result = self.controller.accept(names, reason)
        except (MetricContractError, ValueError, OSError) as exc:
            self.root.configure(cursor="")
            messagebox.showerror("写回失败", str(exc), parent=self.root)
            return
        finally:
            self.root.configure(cursor="")
        details = []
        if result.updated:
            details.append("更新: " + ", ".join(result.updated))
        if result.added:
            details.append("补基线: " + ", ".join(result.added))
        if result.skipped_missing:
            details.append("跳过缺失: " + ", ".join(result.skipped_missing))
        if result.written:
            details.append("已写回 " + result.config_path)
        messagebox.showinfo(
            "基线已更新", "\n".join(details) or "没有需要写回的变更。", parent=self.root
        )
        self.run_check()

    def _export_html(self) -> None:
        if self.report is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出 HTML 报告",
            defaultextension=".html",
            initialfile="metriccontract-report.html",
            filetypes=(("HTML", "*.html"),),
        )
        if not path:
            return
        try:
            Path(path).write_text(render_html(self.report), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)
            return
        messagebox.showinfo("导出完成", f"报告已写入\n{path}", parent=self.root)


def run_gui(
    config_path: str | Path = "metriccontract.yaml",
    paths: Sequence[str | Path] = (),
) -> int:
    _enable_high_dpi()
    try:
        root = tk.Tk()
    except Exception as exc:
        print(f"错误: 无法启动图形界面: {exc}", file=sys.stderr)
        return 2
    MetricContractApp(root, config_path=config_path, paths=paths)
    root.mainloop()
    return 0
