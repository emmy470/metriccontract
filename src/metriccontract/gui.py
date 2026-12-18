"""Desktop visualizer for importing SQL files and confirming baseline updates."""

from __future__ import annotations

import contextlib
import ctypes
import sys
import tkinter as tk
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from functools import partial
from math import ceil
from pathlib import Path
from threading import Thread
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Literal, TypeVar

from . import __version__
from .baseline_review import BaselinePreview
from .checker import AcceptResult
from .config import ContractConfig
from .errors import MetricContractError, StaleCheckError
from .extract.scanner import ScanResult
from .extract.sqlglot_adapter import SUPPORTED_DIALECTS
from .gui_dashboard import (
    SEVERITY_COLORS,
    SEVERITY_LABELS,
    STATUS_COLORS,
    STATUS_LABELS,
    STATUS_ORDER,
    DashboardData,
    build_dashboard,
)
from .gui_model import GuiController, MetricRow, build_metric_rows, format_metric_diff
from .models import CheckItem, CheckReport, FieldChange
from .report import render_html
from .report.common import format_value, scan_issue_rows

BACKGROUND = "#edf2f8"
SURFACE = "#ffffff"
TEXT = "#172b44"
MUTED = "#475a71"
BORDER = "#c9d6e6"
ACCENT = "#1558a7"
FOCUS = "#2876cf"
BEFORE = "#f4f6fa"
AFTER = "#ecf5ff"
ALL_STATUSES = "全部状态"
ALL_SEVERITIES = "全部等级"
_DIALECT_LABELS = {
    "tsql": "SQL Server (T-SQL)",
    "mysql": "MySQL",
    "postgres": "PostgreSQL",
    "oracle": "Oracle / PL/SQL",
}
_DIALECT_CHOICES = {_DIALECT_LABELS.get(code, code): code for code in SUPPORTED_DIALECTS}

_Result = TypeVar("_Result")


def _run_work(work: Callable[[], _Result], future: Future[_Result]) -> None:
    try:
        result = work()
    except Exception as exc:
        future.set_exception(exc)
    else:
        future.set_result(result)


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
        self._launch_directory = Path.cwd()
        self.controller = GuiController(
            self._input_path(config_path), tuple(self._input_path(path) for path in paths)
        )
        self.imported_paths = list(dict.fromkeys(str(path) for path in self.controller.paths))
        self.rows: dict[str, MetricRow] = {}
        self.items_by_metric: dict[str, CheckItem] = {}
        self.report: CheckReport | None = None
        self.dashboard_data: DashboardData | None = None
        self.dashboard_cards: dict[str, ttk.Label] = {}
        self._changes: list[FieldChange] = []
        self._busy = False
        self._writing = False
        self._result_stale = False
        self._initial_check_id: str | None = None
        self._poll_id: str | None = None
        self._scope_id: str | None = None
        self._scope_revision = 0
        self._scope_task: tuple[int, Future[int | None]] | None = None
        self._scale = max(1.0, self.root.winfo_fpixels("1i") / 96)
        self._icon_image = _set_window_icon(root)

        self.contract_var = tk.StringVar(root, value=str(config_path))
        self.new_dialect_var = tk.StringVar(root, value="hive")
        self.reason_var = tk.StringVar(root)
        self.summary_var = tk.StringVar(root, value="尚未运行检查")
        self.status_var = tk.StringVar(root, value="就绪")
        self.scope_var = tk.StringVar(root)
        self.search_var = tk.StringVar(root)
        self.status_filter_var = tk.StringVar(root, value=ALL_STATUSES)
        self.severity_filter_var = tk.StringVar(root, value=ALL_SEVERITIES)
        self.visible_count_var = tk.StringVar(root, value="显示 0 / 0")
        self.health_var = tk.StringVar(root, value="已判定项通过率 —")
        self.detail_title_var = tk.StringVar(root, value="请选择一项指标")
        self.source_var = tk.StringVar(root, value="—")
        self.detail_message_var = tk.StringVar(root, value="选择变更字段后查看完整值。")
        self.issue_title_var = tk.StringVar(root, value="扫描诊断")

        self._build()
        self.contract_var.trace_add("write", self._on_inputs_changed)
        for variable in (self.search_var, self.status_filter_var, self.severity_filter_var):
            variable.trace_add("write", self._on_filter_changed)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<Destroy>", self._cancel_on_destroy, add="+")
        if self.controller.config_path.is_file():
            self._initial_check_id = self.root.after(100, self.run_check)

    def _px(self, value: int) -> int:
        return round(value * self._scale)

    def _build(self) -> None:
        self.root.title(f"metriccontract {__version__} — 指标口径可视化")
        width = min(self._px(1240), self.root.winfo_screenwidth() - self._px(54))
        height = min(self._px(790), self.root.winfo_screenheight() - self._px(86))
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(width, self._px(890)), min(height, self._px(605)))
        self.root.configure(background=BACKGROUND)
        self._configure_styles()

        outer = ttk.Frame(self.root, padding=self._px(12))
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew", pady=(0, self._px(8)))
        header.columnconfigure(1, weight=1)
        if self._icon_image is not None:
            factor = max(1, ceil(self._icon_image.width() / self._px(42)))
            self._header_icon = self._icon_image.subsample(factor)
            ttk.Label(header, image=self._header_icon).grid(row=0, column=0, padx=(0, self._px(10)))
        ttk.Label(header, text="MetricContract · 指标口径检查", style="Title.TLabel").grid(
            row=0, column=1, sticky="w"
        )
        ttk.Label(header, text=f"v{__version__}  ·  离线工作区", style="Muted.TLabel").grid(
            row=0, column=2, sticky="e"
        )

        self._build_inputs(outer)
        self._build_dashboard(outer)
        self._build_results(outer)
        self._build_footer(outer)
        self._refresh_paths()
        self.root.bind("<F5>", lambda _event: self.run_check())
        self.root.bind("<Control-Return>", lambda _event: self.run_check())

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        self._family = str(tkfont.nametofont("TkDefaultFont", self.root).actual("family"))
        if sys.platform == "win32":
            self._family = "Microsoft YaHei UI"
        elif "Noto Sans CJK SC" in tkfont.families(self.root):
            self._family = "Noto Sans CJK SC"
        style.configure(".", font=(self._family, 10), foreground=TEXT, background=BACKGROUND)
        style.configure("TLabel", padding=0)
        style.configure("Title.TLabel", font=(self._family, 17, "bold"))
        style.configure("Muted.TLabel", font=(self._family, 9), foreground=MUTED)
        style.configure("Panel.TFrame", background=SURFACE)
        style.configure("Panel.TLabel", background=SURFACE)
        style.configure("Muted.Panel.TLabel", background=SURFACE, foreground=MUTED)
        style.configure("Heading.Panel.TLabel", font=(self._family, 10, "bold"))
        style.configure("TButton", padding=(self._px(9), self._px(4)), bordercolor=BORDER)
        style.map("TButton", bordercolor=[("focus", FOCUS)])
        style.configure("Accent.TButton", foreground=SURFACE, background=ACCENT)
        style.map(
            "Accent.TButton",
            background=[("disabled", "#dce6f1"), ("active", "#104987")],
            foreground=[("disabled", MUTED)],
        )
        style.configure("TEntry", fieldbackground=SURFACE, bordercolor=BORDER)
        style.map("TEntry", bordercolor=[("focus", FOCUS)])
        style.configure(
            "Treeview",
            background=SURFACE,
            fieldbackground=SURFACE,
            bordercolor=BORDER,
            rowheight=max(
                self._px(25),
                tkfont.Font(root=self.root, family=self._family, size=10).metrics("linespace")
                + self._px(4),
            ),
        )
        style.configure("Treeview.Heading", font=(self._family, 9, "bold"), background="#e8f0fa")
        style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", SURFACE)])
        style.configure("TPanedwindow", background=BACKGROUND, sashwidth=self._px(8))
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#dce6f1")
        for orient, sticky in (("Vertical", "ns"), ("Horizontal", "ew")):
            style_name = f"{orient}.TScrollbar"
            style.layout(
                style_name,
                [
                    (
                        f"{orient}.Scrollbar.trough",
                        {
                            "sticky": sticky,
                            "children": [(f"{orient}.Scrollbar.thumb", {"sticky": "nswe"})],
                        },
                    )
                ],
            )
            style.configure(
                style_name,
                arrowsize=self._px(10),
                gripcount=0,
                bordercolor=SURFACE,
                background=BORDER,
                troughcolor=SURFACE,
                lightcolor=BORDER,
                darkcolor=BORDER,
            )

    def _build_inputs(self, outer: ttk.Frame) -> None:
        contract_frame = ttk.Frame(outer, padding=self._px(9), style="Panel.TFrame")
        contract_frame.grid(row=1, column=0, sticky="ew", pady=(0, self._px(8)))
        contract_frame.columnconfigure(1, weight=1)

        ttk.Label(contract_frame, text="契约文件", style="Heading.Panel.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, self._px(8))
        )
        self.contract_entry = ttk.Entry(contract_frame, textvariable=self.contract_var)
        self.contract_entry.grid(row=0, column=1, sticky="ew")
        choose = ttk.Button(contract_frame, text="选择契约…", command=self._choose_contract)
        create = ttk.Button(
            contract_frame, text="生成默认契约…", command=self._create_default_contract
        )
        self.check_button = ttk.Button(
            contract_frame, text="运行检查  F5", command=self.run_check, style="Accent.TButton"
        )
        for column, button in enumerate((choose, create, self.check_button), start=2):
            button.grid(row=0, column=column, padx=(self._px(7), 0), sticky="ew")

        ttk.Label(contract_frame, text="导入 SQL", style="Heading.Panel.TLabel").grid(
            row=1, column=0, sticky="nw", pady=(self._px(5), 0)
        )
        path_box = ttk.Frame(contract_frame, style="Panel.TFrame")
        path_box.grid(row=1, column=1, sticky="ew", pady=(self._px(5), 0))
        path_box.columnconfigure(0, weight=1)
        self.paths_list = tk.Listbox(
            path_box,
            height=2,
            width=1,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=FOCUS,
            background=SURFACE,
            foreground=TEXT,
            selectbackground=ACCENT,
            selectforeground=SURFACE,
            font=(self._family, 9),
            activestyle="none",
            selectmode=tk.EXTENDED,
            exportselection=False,
        )
        self.paths_list.grid(row=0, column=0, sticky="ew")
        self.paths_list.bind("<<ListboxSelect>>", lambda _event: self._refresh_actions())
        self.paths_list.bind("<Delete>", lambda _event: self._remove_selected_paths())
        path_scroll = ttk.Scrollbar(path_box, orient=tk.VERTICAL, command=self.paths_list.yview)
        path_scroll.grid(row=0, column=1, sticky="ns")
        path_x = ttk.Scrollbar(path_box, orient=tk.HORIZONTAL, command=self.paths_list.xview)
        path_x.grid(row=1, column=0, sticky="ew")
        self.paths_list.configure(yscrollcommand=path_scroll.set, xscrollcommand=path_x.set)
        imports = ttk.Frame(contract_frame, style="Panel.TFrame")
        imports.grid(row=1, column=2, columnspan=3, sticky="ne", pady=(self._px(5), 0))
        add_files = ttk.Button(imports, text="导入文件…", command=self._import_sql_files)
        add_dir = ttk.Button(imports, text="导入目录…", command=self._import_sql_directory)
        self.remove_paths_button = ttk.Button(
            imports, text="移除选中", command=self._remove_selected_paths
        )
        self.clear_paths_button = ttk.Button(imports, text="清空导入", command=self._clear_paths)
        for index, button in enumerate(
            (add_files, add_dir, self.remove_paths_button, self.clear_paths_button)
        ):
            button.grid(
                row=index // 2,
                column=index % 2,
                padx=(self._px(7), 0),
                pady=(self._px(3) if index >= 2 else 0, 0),
                sticky="ew",
            )
        ttk.Label(contract_frame, textvariable=self.scope_var, style="Muted.Panel.TLabel").grid(
            row=2, column=1, sticky="w", pady=(self._px(3), 0)
        )
        dialect_row = ttk.Frame(contract_frame, style="Panel.TFrame")
        dialect_row.grid(row=2, column=2, columnspan=3, sticky="e", pady=(self._px(3), 0))
        ttk.Label(dialect_row, text="新契约方言", style="Muted.Panel.TLabel").pack(
            side=tk.LEFT, padx=(0, self._px(6))
        )
        self.dialect_combo = ttk.Combobox(
            dialect_row,
            textvariable=self.new_dialect_var,
            values=tuple(_DIALECT_CHOICES),
            state="readonly",
            width=19,
        )
        self.dialect_combo.pack(side=tk.LEFT)
        self._input_controls: tuple[ttk.Widget, ...] = (
            self.check_button,
            self.contract_entry,
            self.dialect_combo,
            choose,
            create,
            add_files,
            add_dir,
        )

    def _build_dashboard(self, outer: ttk.Frame) -> None:
        dashboard = ttk.Frame(outer, padding=(self._px(9), self._px(5)), style="Panel.TFrame")
        dashboard.grid(row=2, column=0, sticky="ew", pady=(0, self._px(8)))
        dashboard.columnconfigure(0, weight=1)
        ttk.Label(dashboard, text="检查概览", style="Heading.Panel.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        overview = ttk.Frame(dashboard, style="Panel.TFrame")
        overview.grid(row=0, column=1, sticky="e")
        for label in (self.summary_var, self.health_var):
            ttk.Label(overview, textvariable=label, style="Muted.Panel.TLabel").pack(
                side=tk.LEFT, padx=(self._px(12), 0)
            )
        cards = ttk.Frame(dashboard, style="Panel.TFrame")
        cards.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(self._px(3), self._px(3)))
        for index, status in enumerate(STATUS_ORDER):
            cards.columnconfigure(index, uniform="status", weight=1)
            card = ttk.Frame(cards, style="Panel.TFrame")
            card.grid(row=0, column=index, sticky="w")
            ttk.Label(card, text=STATUS_LABELS[status], style="Muted.Panel.TLabel").pack(
                side=tk.LEFT
            )
            value = ttk.Label(
                card, text="—", foreground=STATUS_COLORS[status], style="Heading.Panel.TLabel"
            )
            value.pack(side=tk.LEFT, padx=(self._px(6), 0))
            self.dashboard_cards[status] = value

        self.dashboard_canvas = tk.Canvas(
            dashboard,
            height=self._px(5),
            width=1,
            highlightthickness=0,
            background="#e4edf7",
        )
        self.dashboard_canvas.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.dashboard_canvas.bind(
            "<Configure>",
            lambda _event: self._draw_dashboard(self.dashboard_data),
        )

    def _build_results(self, outer: ttk.Frame) -> None:
        self.panes = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        self.panes.grid(row=3, column=0, sticky="nsew")

        metrics = ttk.Frame(self.panes, padding=self._px(8), style="Panel.TFrame")
        metrics.columnconfigure(0, weight=1)
        metrics.rowconfigure(2, weight=1)
        title = ttk.Frame(metrics, style="Panel.TFrame")
        title.grid(row=0, column=0, sticky="ew", pady=(0, self._px(5)))
        ttk.Label(title, text="指标结果", style="Heading.Panel.TLabel").pack(side=tk.LEFT)
        ttk.Label(title, textvariable=self.visible_count_var, style="Muted.Panel.TLabel").pack(
            side=tk.RIGHT
        )
        self._build_filters(metrics)
        self.metric_tree = self._tree(
            metrics,
            2,
            "extended",
            (
                ("metric", "指标", 145, "w"),
                ("status", "状态", 60, "center"),
                ("severity", "最高等级", 86, "center"),
                ("changes", "差异数", 57, "center"),
                ("source", "SQL 来源", 128, "w"),
            ),
            height=4,
        )
        self.metric_tree.bind("<<TreeviewSelect>>", self._on_metric_select)
        for status, color in STATUS_COLORS.items():
            self.metric_tree.tag_configure(status, foreground=color)
        source_row = ttk.Frame(metrics, style="Panel.TFrame")
        source_row.grid(row=3, column=0, sticky="ew", pady=(self._px(4), 0))
        source_row.columnconfigure(1, weight=1)
        ttk.Label(source_row, text="来源", style="Muted.Panel.TLabel").grid(
            row=0, column=0, padx=(0, self._px(6)), sticky="w"
        )
        ttk.Entry(source_row, textvariable=self.source_var, state="readonly", width=1).grid(
            row=0, column=1, sticky="ew"
        )
        self.copy_source_button = ttk.Button(source_row, text="复制来源", command=self._copy_source)
        self.copy_source_button.grid(row=0, column=2, padx=(self._px(6), 0))
        self.panes.add(metrics, weight=2)

        details = ttk.Frame(self.panes, padding=self._px(8), style="Panel.TFrame")
        details.columnconfigure(1, weight=1)
        details.rowconfigure(1, weight=1)
        detail_header = ttk.Frame(details, style="Panel.TFrame")
        detail_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, self._px(5)))
        detail_header.columnconfigure(0, weight=1)
        ttk.Label(
            detail_header, textvariable=self.detail_title_var, style="Heading.Panel.TLabel", width=1
        ).grid(row=0, column=0, sticky="ew")
        self.copy_diff_button = ttk.Button(
            detail_header, text="复制本指标差异", command=self._copy_diff
        )
        self.copy_diff_button.grid(row=0, column=1, padx=(self._px(6), 0))
        fields = ttk.Frame(details, style="Panel.TFrame")
        fields.grid(row=1, column=0, sticky="nsew", padx=(0, self._px(7)))
        fields.columnconfigure(0, weight=1)
        fields.rowconfigure(0, weight=1)
        self.detail_tree = self._tree(
            fields,
            0,
            "browse",
            (("field", "变更字段", 97, "w"), ("severity", "等级", 80, "w")),
            height=2,
            horizontal=False,
        )
        for severity, color in SEVERITY_COLORS.items():
            self.detail_tree.tag_configure(severity, foreground=color)
        self.detail_tree.bind("<<TreeviewSelect>>", self._on_field_select)
        detail_message = ttk.Label(
            details, textvariable=self.detail_message_var, style="Muted.Panel.TLabel"
        )
        detail_message.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(self._px(4), 0))
        detail_message.bind(
            "<Configure>", lambda event: detail_message.configure(wraplength=event.width)
        )

        values = ttk.Frame(details, style="Panel.TFrame")
        values.grid(row=1, column=1, sticky="nsew")
        values.columnconfigure((0, 1), weight=1, uniform="diff")
        values.rowconfigure(0, weight=1)
        self.before_text = self._value_panel(values, 0, "变更前 · 基线", BEFORE)
        self.after_text = self._value_panel(values, 1, "变更后 · SQL", AFTER)
        self.panes.add(details, weight=3)
        self.panes.bind("<Map>", self._set_initial_split)
        self._show_change(None)

    def _build_filters(self, parent: ttk.Frame) -> None:
        filters = ttk.Frame(parent, style="Panel.TFrame")
        filters.grid(row=1, column=0, sticky="ew", pady=(0, self._px(5)))
        filters.columnconfigure(1, weight=1)
        ttk.Label(filters, text="指标 / 来源", style="Muted.Panel.TLabel").grid(
            row=0, column=0, padx=(0, self._px(5))
        )
        self.search_entry = ttk.Entry(filters, textvariable=self.search_var, width=10)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        for column, (variable, values) in enumerate(
            (
                (self.status_filter_var, (ALL_STATUSES, *STATUS_LABELS.values())),
                (self.severity_filter_var, (ALL_SEVERITIES, *SEVERITY_LABELS.values())),
            ),
            start=2,
        ):
            ttk.Combobox(
                filters, textvariable=variable, values=values, width=8, state="readonly"
            ).grid(row=0, column=column, padx=(self._px(5), 0))

    def _set_initial_split(self, _event: object) -> None:
        if self.panes.winfo_width() > 1:
            self.panes.tk.call(
                str(self.panes), "sashpos", 0, round(self.panes.winfo_width() * 0.43)
            )
            self.panes.unbind("<Map>")

    def _tree(
        self,
        parent: ttk.Frame,
        row: int,
        mode: Literal["browse", "extended"],
        specs: Sequence[tuple[str, str, int, Literal["w", "center"]]],
        *,
        height: int,
        horizontal: bool = True,
    ) -> ttk.Treeview:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.grid(row=row, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(
            frame,
            columns=[column[0] for column in specs],
            show="headings",
            selectmode=mode,
            height=height,
        )
        for index, (column, title, width, anchor) in enumerate(specs):
            tree.heading(column, text=title)
            tree.column(
                column,
                width=self._px(width),
                anchor=anchor,
                stretch=index == (len(specs) - 1 if horizontal else 0),
            )
        tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=vertical.set)
        if horizontal:
            scrollbar = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=tree.xview)
            scrollbar.grid(row=1, column=0, sticky="ew")
            tree.configure(xscrollcommand=scrollbar.set)
        return tree

    def _value_panel(self, parent: ttk.Frame, column: int, title: str, background: str) -> tk.Text:
        panel = ttk.Frame(parent, style="Panel.TFrame")
        panel.grid(
            row=0, column=column, sticky="nsew", padx=(0, self._px(6)) if column == 0 else (0, 0)
        )
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        ttk.Label(panel, text=title, style="Heading.Panel.TLabel").grid(row=0, column=0, sticky="w")
        return self._text_panel(panel, 1, background, height=2, sticky="nsew")

    def _text_panel(
        self,
        parent: ttk.Frame,
        row: int,
        background: str,
        *,
        height: int,
        sticky: str,
    ) -> tk.Text:
        widget = tk.Text(
            parent,
            width=1,
            height=height,
            wrap="word",
            state=tk.DISABLED,
            takefocus=True,
            background=background,
            foreground=TEXT,
            font=(self._family, 9),
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=FOCUS,
            padx=self._px(5),
            pady=self._px(2),
            exportselection=False,
        )
        widget.grid(row=row, column=0, sticky=sticky)
        scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=widget.yview)
        scrollbar.grid(row=row, column=1, sticky="ns")
        widget.configure(yscrollcommand=scrollbar.set)
        widget.bind("<Tab>", lambda _event: self._move_focus(widget.tk_focusNext()))
        widget.bind("<Shift-Tab>", lambda _event: self._move_focus(widget.tk_focusPrev()))
        return widget

    @staticmethod
    def _move_focus(target: tk.Misc | None) -> str:
        if target is not None:
            target.focus_set()
        return "break"

    def _build_footer(self, outer: ttk.Frame) -> None:
        actions = ttk.Frame(outer)
        actions.grid(row=4, column=0, sticky="ew", pady=(self._px(6), self._px(5)))
        actions.columnconfigure(1, weight=1)
        ttk.Label(actions, text="变更原因").grid(row=0, column=0, padx=(0, self._px(8)))
        self.reason_entry = ttk.Entry(actions, textvariable=self.reason_var)
        self.reason_entry.grid(row=0, column=1, sticky="ew")
        self.accept_button = ttk.Button(
            actions, text="预览并写回…", command=self._accept_selected, state=tk.DISABLED
        )
        self.export_button = ttk.Button(
            actions, text="导出 HTML…", command=self._export_html, state=tk.DISABLED
        )
        for column, button in enumerate((self.accept_button, self.export_button), start=2):
            button.grid(row=0, column=column, padx=(self._px(7), 0))

        diagnostics = ttk.Frame(outer, style="Panel.TFrame", padding=(self._px(8), self._px(4)))
        diagnostics.grid(row=5, column=0, sticky="ew")
        diagnostics.columnconfigure(0, weight=1)
        ttk.Label(
            diagnostics, textvariable=self.issue_title_var, style="Heading.Panel.TLabel"
        ).grid(row=0, column=0, sticky="w", pady=(0, self._px(2)))
        self.issue_text = self._text_panel(diagnostics, 1, SURFACE, height=1, sticky="ew")
        self._set_text(self.issue_text, "检查完成后显示文件、行号及提示。")

        footer = ttk.Frame(outer)
        footer.grid(row=6, column=0, sticky="ew", pady=(self._px(4), 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").grid(
            row=0, column=0, sticky="ew"
        )
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=self._px(90))
        self.progress.grid(row=0, column=1, padx=(self._px(12), 0))
        self.progress.grid_remove()

    def _choose_contract(self) -> None:
        if self._busy:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 metriccontract 契约",
            filetypes=(("YAML", "*.yaml *.yml"), ("所有文件", "*.*")),
        )
        if not path:
            return
        self.contract_var.set(path)

    def _import_sql_files(self) -> None:
        if self._busy:
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="导入 SQL 文件",
            filetypes=(("SQL", "*.sql"), ("所有文件", "*.*")),
        )
        if paths:
            self._add_paths(paths)

    def _import_sql_directory(self) -> None:
        if self._busy:
            return
        path = filedialog.askdirectory(parent=self.root, title="导入 SQL 目录")
        if path:
            self._add_paths([path])

    def _add_paths(self, paths: Sequence[str | Path]) -> None:
        if self._busy:
            return
        existing = set(self.imported_paths)
        count = len(existing)
        for path in paths:
            resolved = str(self._input_path(path))
            if resolved not in existing:
                existing.add(resolved)
                self.imported_paths.append(resolved)
        if len(existing) != count:
            self._refresh_paths()

    def _clear_paths(self) -> None:
        if not self._busy and self.imported_paths:
            self.imported_paths.clear()
            self._refresh_paths()

    def _selected_path_indices(self) -> set[int]:
        selected = self.paths_list.tk.call(str(self.paths_list), "curselection")
        return {int(index) for index in self.paths_list.tk.splitlist(selected)}

    def _remove_selected_paths(self) -> None:
        if self._busy or not (selection := self._selected_path_indices()):
            return
        self.imported_paths = [
            path for index, path in enumerate(self.imported_paths) if index not in selection
        ]
        self._refresh_paths()

    def _refresh_paths(self) -> None:
        self.paths_list.delete(0, tk.END)
        for path in self.imported_paths:
            self.paths_list.insert(tk.END, path)
        self._on_inputs_changed()

    def _on_inputs_changed(self, *_args: str) -> None:
        self._cancel_initial_check()
        self._request_scope_count()
        if self.report is not None:
            self._mark_stale("契约或导入项已变更")
        elif not self._busy:
            self.summary_var.set("尚未运行检查")
            self.status_var.set("就绪 · 可运行检查，或从导入的 SQL 生成默认契约。")
        self._refresh_actions()

    def _show_scope(self, files: int | None, *, failed: bool = False) -> None:
        imported = len(self.imported_paths)
        mode = f"仅检查导入项 · 已选 {imported} 个路径" if imported else "按完整契约检查"
        count = str(files) if files is not None else "无法统计" if failed else "待统计"
        self.scope_var.set(f"{mode}  ·  SQL 文件数：{count}")

    def _cancel_scope_count(self) -> None:
        if self._scope_id is not None:
            self.root.after_cancel(self._scope_id)
            self._scope_id = None

    def _request_scope_count(self) -> None:
        self._scope_revision += 1
        self._show_scope(None)
        self._cancel_scope_count()
        self._scope_id = self.root.after(160, self._poll_scope_count)

    def _poll_scope_count(self) -> None:
        self._scope_id = None
        task = self._scope_task
        if task is not None and not task[1].done():
            self._scope_id = self.root.after(50, self._poll_scope_count)
            return
        self._scope_task = None
        if self._busy or (self.report is not None and not self._result_stale):
            return
        if task is not None and task[0] == self._scope_revision:
            try:
                self._show_scope(task[1].result())
            except (MetricContractError, OSError, RuntimeError, ValueError):
                self._show_scope(None, failed=True)
            return
        future: Future[int | None] = Future()
        self._scope_task = (self._scope_revision, future)
        try:
            Thread(
                target=_run_work, args=(self._controller().count_files, future), daemon=True
            ).start()
        except (OSError, RuntimeError, ValueError) as exc:
            future.set_exception(exc)
        self._scope_id = self.root.after(50, self._poll_scope_count)

    def _mark_stale(self, reason: str) -> None:
        self._result_stale = True
        self.summary_var.set("上次结果 · 需重查")
        self.status_var.set(f"{reason} · 请运行检查（F5）。")
        self._refresh_actions()

    def _cancel_on_destroy(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self._cancel_scope_count()
            self._cancel_initial_check()

    def _cancel_initial_check(self) -> None:
        if self._initial_check_id is not None:
            self.root.after_cancel(self._initial_check_id)
            self._initial_check_id = None

    def _close(self) -> None:
        if self._writing:
            self.status_var.set("正在处理写入操作；完成后可关闭窗口。")
            return
        self._cancel_initial_check()
        self._cancel_scope_count()
        if self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
            self._poll_id = None
        self.progress.stop()
        self.root.destroy()

    def _input_path(self, path: str | Path) -> Path:
        return (self._launch_directory / Path(path).expanduser()).resolve()

    def _controller(self) -> GuiController:
        return GuiController(
            self._input_path(self.contract_var.get().strip()),
            tuple(Path(path) for path in self.imported_paths),
        )

    def _create_default_contract(self) -> None:
        if self._busy:
            return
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

    def _generate_default_contract(self, controller: GuiController, target: Path) -> None:
        overwrite = target.exists()
        if overwrite and not messagebox.askyesno(
            "覆盖契约",
            f"契约文件已存在：\n{target}\n\n是否用当前导入 SQL 重新生成？",
            parent=self.root,
        ):
            return
        self._start_work(
            partial(
                controller.create_default_contract,
                target,
                dialect=_DIALECT_CHOICES[self.new_dialect_var.get()],
                overwrite=overwrite,
            ),
            partial(self._on_default_contract, controller),
            "正在扫描 SQL 并生成默认契约…",
            "生成失败",
            target,
            writing=True,
        )

    def _on_default_contract(
        self, controller: GuiController, result: tuple[ContractConfig, ScanResult]
    ) -> None:
        contract, scan = result
        self.contract_var.set(str(controller.config_path))
        warning_count = sum(issue.severity in ("warn", "error") for issue in scan.issues)
        messagebox.showinfo(
            "默认契约已生成",
            f"已从导入 SQL 生成 {len(contract.metrics)} 个指标。\n"
            f"契约：{controller.config_path}"
            + (f"\n扫描提示：{warning_count} 条" if warning_count else ""),
            parent=self.root,
        )
        self.run_check()

    def run_check(self) -> None:
        if self._busy:
            return
        self._cancel_initial_check()
        self._clear_results()
        config_text = self.contract_var.get().strip()
        controller = self._controller()
        if not config_text or not controller.config_path.is_file():
            self.summary_var.set("尚无可用契约")
            self.status_var.set("未找到契约 · 请选择契约或从 SQL 生成。")
            if self.imported_paths:
                try:
                    suggested = controller.default_contract_path()
                except MetricContractError:
                    suggested = None
                if suggested is not None and messagebox.askyesno(
                    "未找到契约",
                    f"当前契约不存在：\n{config_text or '（空）'}\n\n"
                    f"是否按 {self.new_dialect_var.get()} 方言生成默认契约？\n{suggested}",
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
        self.summary_var.set("检查中…")
        self._set_text(self.issue_text, "正在扫描，完成后显示诊断。")
        self._start_work(
            controller.check,
            partial(self._render_report, controller, scope_revision=self._scope_revision),
            "正在扫描 SQL 并比较契约…",
            "检查失败",
            controller.config_path,
        )

    def _start_work(
        self,
        work: Callable[[], _Result],
        on_success: Callable[[_Result], None],
        status: str,
        failure_title: str,
        context_path: Path,
        *,
        writing: bool = False,
    ) -> None:
        self._cancel_initial_check()
        self._writing = writing
        self._set_busy(True)
        self.status_var.set(status)
        future: Future[_Result] = Future()
        try:
            Thread(target=_run_work, args=(work, future), daemon=not writing).start()
        except RuntimeError as exc:
            future.set_exception(exc)
        self._poll_id = self.root.after(
            40, self._poll_work, future, on_success, failure_title, context_path
        )

    def _poll_work(
        self,
        future: Future[_Result],
        on_success: Callable[[_Result], None],
        failure_title: str,
        context_path: Path,
    ) -> None:
        if not future.done():
            self._poll_id = self.root.after(
                40, self._poll_work, future, on_success, failure_title, context_path
            )
            return
        self._poll_id = None
        self._writing = False
        self._set_busy(False)
        try:
            result = future.result()
        except Exception as exc:
            if isinstance(exc, StaleCheckError):
                self._request_scope_count()
                self._mark_stale("检查输入已变化或无法核对")
            else:
                if self.report is None:
                    self.summary_var.set(failure_title)
                self.status_var.set(f"{failure_title} · 请查看扫描诊断后重试。")
            self.issue_title_var.set("操作诊断 · 1 条")
            detail = f"{context_path}\n{exc}"
            self.issue_text.configure(height=2)
            self._set_text(self.issue_text, detail)
            messagebox.showerror(failure_title, detail, parent=self.root)
        else:
            on_success(result)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for control in (*self._input_controls, self.reason_entry):
            control.state(["disabled" if busy else "!disabled"])
        self.paths_list.configure(state=tk.DISABLED if busy else tk.NORMAL)
        if busy:
            self.progress.grid()
            self.progress.start(25)
        else:
            self.progress.stop()
            self.progress.grid_remove()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        self.remove_paths_button.state(
            ["!disabled" if not self._busy and self._selected_path_indices() else "disabled"]
        )
        self.clear_paths_button.state(
            ["!disabled" if not self._busy and self.imported_paths else "disabled"]
        )
        ready = not self._busy and not self._result_stale and self.report is not None
        selected = [self.rows[iid] for iid in self.metric_tree.selection() if iid in self.rows]
        can_accept = (
            ready
            and self.report is not None
            and not self.report.has_error
            and bool(selected)
            and all(row.can_accept for row in selected)
        )
        self.accept_button.state(["!disabled" if can_accept else "disabled"])
        self.export_button.state(["!disabled" if ready else "disabled"])
        current = self._selected_item()
        self.copy_source_button.state(["!disabled" if current and current.source else "disabled"])
        self.copy_diff_button.state(
            ["!disabled" if current and current.diff and current.diff.changes else "disabled"]
        )

    def _render_report(
        self, controller: GuiController, report: CheckReport, *, scope_revision: int
    ) -> None:
        self.controller = controller
        self.report = report
        rows = build_metric_rows(report)
        self.rows = {f"row-{index}": row for index, row in enumerate(rows)}
        self.items_by_metric = {item.metric: item for item in report.items}
        self._render_filtered_rows(initial=True)
        self._render_dashboard(report)
        self._populate_issues()
        if scope_revision != self._scope_revision:
            self._request_scope_count()
            self._mark_stale("契约或导入项已变更")
            return
        self._show_scope(report.scanned_files)
        self.summary_var.set(f"扫描 {report.scanned_files} 个文件")
        if report.has_error or report.unverified_items:
            self.status_var.set("检查结束：存在未检查或无法判定的项目")
        else:
            self.status_var.set(f"检查完成：{len(report.items)} 个指标结果")

    def _on_filter_changed(self, *_args: str) -> None:
        self._render_filtered_rows()

    def _render_filtered_rows(self, *, initial: bool = False) -> None:
        query = self.search_var.get()
        status = self.status_filter_var.get()
        severity = self.severity_filter_var.get()
        selected = self.metric_tree.selection()
        self.metric_tree.delete(*self.metric_tree.get_children())
        visible: list[str] = []
        for iid, row in self.rows.items():
            if not row.matches(
                query,
                None if status == ALL_STATUSES else status,
                None if severity == ALL_SEVERITIES else severity,
            ):
                continue
            visible.append(iid)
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
        self.visible_count_var.set(f"显示 {len(visible)} / {len(self.rows)}")
        visible_set = set(visible)
        retained = tuple(iid for iid in selected if iid in visible_set)
        if initial and visible:
            retained = (next((iid for iid in visible if self.rows[iid].can_accept), visible[0]),)
        if retained:
            self.metric_tree.selection_set(*retained)
            self.metric_tree.focus(retained[0])
            self.metric_tree.see(retained[0])
        self._on_metric_select()

    def _clear_results(self) -> None:
        self.metric_tree.delete(*self.metric_tree.get_children())
        self.rows.clear()
        self.items_by_metric.clear()
        self.report = None
        self._result_stale = False
        self.dashboard_data = None
        self.visible_count_var.set("显示 0 / 0")
        self._on_metric_select()
        for value in self.dashboard_cards.values():
            value.configure(text="—")
        self.health_var.set("已判定项通过率 —")
        self._draw_dashboard(None)
        self.issue_title_var.set("扫描诊断")
        self.issue_text.configure(height=1)
        self._set_text(self.issue_text, "检查完成后显示文件、行号及提示。")

    def _render_dashboard(self, report: CheckReport) -> None:
        self.dashboard_data = build_dashboard(report)
        for status in STATUS_ORDER:
            self.dashboard_cards[status].configure(
                text=str(self.dashboard_data.status_counts[status])
            )
        pass_rate = f"{self.dashboard_data.pass_rate:.0%}" if self.dashboard_data.checked else "—"
        counts = self.dashboard_data.severity_counts
        unverified = (
            self.dashboard_data.status_counts["error"]
            + self.dashboard_data.status_counts["unscanned"]
        )
        health = (
            f"已判定项通过率 {pass_rate} · {self.dashboard_data.checked}/"
            f"{self.dashboard_data.total} 已判定"
        )
        if unverified:
            health += f" · 未判定 {unverified}"
        health += (
            f" · 字段差异 {sum(counts.values())}"
            f"（BREAKING {counts['breaking']} / WARN {counts['warn']} / INFO {counts['info']}）"
        )
        self.health_var.set(health)
        self._draw_dashboard(self.dashboard_data)

    def _draw_dashboard(self, data: DashboardData | None) -> None:
        canvas = self.dashboard_canvas
        canvas.delete("all")
        if data is None or data.total == 0:
            return
        width = canvas.winfo_width()
        start = cumulative = 0
        for status in STATUS_ORDER:
            cumulative += data.status_counts[status]
            end = round(width * cumulative / data.total)
            if end > start:
                canvas.create_rectangle(
                    start, 0, end, self._px(5), fill=STATUS_COLORS[status], outline=""
                )
                start = end

    def _on_metric_select(self, _event: object | None = None) -> None:
        self.detail_tree.delete(*self.detail_tree.get_children())
        self._changes.clear()
        self._show_change(None)
        self._refresh_actions()
        item = self._selected_item()
        if item is None:
            title = "请选择一项指标"
            if self.report is not None and not self.metric_tree.get_children():
                title = "没有符合筛选条件的指标" if self.rows else "没有指标结果"
            self.detail_title_var.set(title)
            self.source_var.set("—")
            self.detail_message_var.set("运行检查后，选择指标与变更字段查看完整值。")
            return
        row = self.rows[self.metric_tree.selection()[0]]
        self.detail_title_var.set(
            f"{row.metric}  ·  {row.status_label}  ·  {row.change_count} 处差异"
        )
        self.source_var.set(row.source or "无 SQL 来源")
        if item.diff is None or not item.diff.changes:
            self.detail_message_var.set(row.message or "无字段差异。")
            return
        self._changes = item.diff.changes.copy()
        for index, change in enumerate(self._changes):
            self.detail_tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(change.field, change.severity.value.upper()),
                tags=(change.severity.value,),
            )
        self.detail_tree.selection_set("0")
        self.detail_tree.focus("0")
        self._show_change(self._changes[0])

    def _selected_item(self) -> CheckItem | None:
        selection = self.metric_tree.selection()
        row = self.rows.get(selection[0]) if selection else None
        return self.items_by_metric.get(row.metric) if row is not None else None

    def _copy_text(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def _copy_source(self) -> None:
        item = self._selected_item()
        if item is not None and item.source:
            self._copy_text(item.source)

    def _copy_diff(self) -> None:
        item = self._selected_item()
        if item is not None and (text := format_metric_diff(item)):
            self._copy_text(text)

    def _on_field_select(self, _event: object | None = None) -> None:
        selected = self.detail_tree.selection()
        if selected:
            self._show_change(self._changes[int(selected[0])])

    def _show_change(self, change: FieldChange | None) -> None:
        self._set_text(
            self.before_text, format_value(change.before if change else None, limit=None)
        )
        self._set_text(self.after_text, format_value(change.after if change else None, limit=None))
        if change is not None:
            self.detail_message_var.set(change.message)

    @staticmethod
    def _set_text(widget: tk.Text, text: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", text)
        widget.yview_moveto(0)
        widget.configure(state=tk.DISABLED)

    def _populate_issues(self) -> None:
        report = self.report
        if report is None:
            return
        issue_rows = scan_issue_rows(report)
        lines = []
        for issue in issue_rows:
            location = (
                f"{issue['source']}:{issue['line']}" if issue["line"] > 0 else issue["source"]
            )
            lines.append(f"{location} [{issue['severity']}] {issue['message']}")
        for item in report.unverified_items:
            label = STATUS_LABELS.get(item.status, item.status)
            lines.append(f"指标 {item.metric} [{label}] {item.message or item.status}")
        if report.excluded_metrics:
            lines.append("排除指标: " + ", ".join(report.excluded_metrics))
        diagnostic_count = len(report.scan_issues) + len(report.unverified_items)
        self.issue_title_var.set(f"扫描诊断 · {diagnostic_count} 条")
        self.issue_text.configure(height=2 if lines else 1)
        self._set_text(self.issue_text, "\n".join(lines) if lines else "无扫描问题。")

    def _accept_selected(self) -> None:
        if self._busy or self._result_stale or self.report is None or self.report.has_error:
            return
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
        controller = self.controller
        try:
            preview = controller.prepare_accept([row.metric for row in selected], reason)
        except StaleCheckError as exc:
            self._mark_stale("契约或导入项已变更")
            messagebox.showwarning("不能写回", str(exc), parent=self.root)
            return
        except MetricContractError as exc:
            messagebox.showwarning("不能写回", str(exc), parent=self.root)
            return
        if not self._confirm_preview(preview):
            return
        if (
            self._busy
            or self._result_stale
            or self.report is None
            or self.controller is not controller
        ):
            return
        self._start_work(
            partial(controller.write_preview, preview),
            self._on_accept,
            "正在复核并写回选中基线…",
            "写回失败",
            self.controller.config_path,
            writing=True,
        )

    def _confirm_preview(self, preview: BaselinePreview) -> bool:
        confirmed = False
        dialog = tk.Toplevel(self.root)
        dialog.title("复核基线变更")
        dialog.transient(self.root)
        width = min(self._px(820), self.root.winfo_screenwidth() - self._px(60))
        height = min(self._px(550), self.root.winfo_screenheight() - self._px(110))
        dialog.geometry(f"{width}x{height}")
        panel = ttk.Frame(dialog, padding=self._px(12))
        panel.pack(fill=tk.BOTH, expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        total = len(preview.updated) + len(preview.added)
        ttk.Label(
            panel,
            text=f"将写回 {total} 个选中指标。写回前复核文件并保存原始备份；YAML 的排版和注释可能改变。",
            wraplength=width - self._px(30),
            justify=tk.LEFT,
        ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, self._px(8)))
        changes = self._text_panel(panel, 1, SURFACE, height=12, sticky="nsew")
        self._set_text(changes, preview.details)

        def approve() -> None:
            nonlocal confirmed
            confirmed = True
            dialog.destroy()

        actions = ttk.Frame(panel)
        actions.grid(row=2, column=0, columnspan=2, sticky="e", pady=(self._px(8), 0))
        cancel = ttk.Button(actions, text="取消", command=dialog.destroy)
        cancel.pack(side=tk.LEFT, padx=(0, self._px(8)))
        ttk.Button(actions, text="确认写回", style="Accent.TButton", command=approve).pack(
            side=tk.LEFT
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.wait_visibility()
        dialog.grab_set()
        cancel.focus_set()
        self.root.wait_window(dialog)
        return confirmed

    def _on_accept(self, result: AcceptResult) -> None:
        details = []
        if result.updated:
            details.append("更新: " + ", ".join(result.updated))
        if result.added:
            details.append("补基线: " + ", ".join(result.added))
        if result.skipped_missing:
            details.append("跳过缺失: " + ", ".join(result.skipped_missing))
        if result.written:
            details.append("已写回 " + result.config_path)
        if result.backup_path is not None:
            details.append(f"原始备份：{result.backup_path}")
        messagebox.showinfo(
            "基线已更新", "\n".join(details) or "没有需要写回的变更。", parent=self.root
        )
        self.run_check()

    def _export_html(self) -> None:
        if self._busy or self._result_stale or self.report is None:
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
    root = tk.Tk()
    try:
        MetricContractApp(root, config_path=config_path, paths=paths)
        root.mainloop()
    finally:
        with contextlib.suppress(tk.TclError):
            root.destroy()
    return 0
