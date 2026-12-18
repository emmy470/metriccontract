"""Rich terminal rendering with a plain-text fallback."""

from __future__ import annotations

from io import StringIO

from ..models import CheckReport
from .common import (
    STATUS_LABELS,
    change_rows,
    incomplete_notice,
    scan_issue_rows,
    summary_line,
)


def _plain(report: CheckReport) -> str:
    lines = ["metriccontract — 指标口径检查", summary_line(report), ""]
    rows = change_rows(report)
    issue_rows = scan_issue_rows(report)
    notice = incomplete_notice(report)
    if notice:
        lines.append(notice)
    if not rows and not notice:
        lines.append("OK: 未发现口径漂移")
    for row in rows:
        lines.append(
            f"[{row['severity']}] {row['metric']}.{row['field']}: "
            f"{row['before']} -> {row['after']}  {row['message']}"
        )
    for item in report.unverified_items:
        label = STATUS_LABELS.get(item.status, item.status)
        lines.append(f"- {item.metric} [{label}]: {item.message or item.status}")
    if issue_rows:
        lines.append("")
        lines.append("扫描问题:")
        for issue in issue_rows:
            lines.append(
                f"- {issue['source']}:{issue['line']} [{issue['severity']}] {issue['message']}"
            )
    if report.excluded_metrics:
        lines.append("排除指标: " + ", ".join(report.excluded_metrics))
    return "\n".join(lines) + "\n"


def render_text(report: CheckReport, *, ci: bool = False) -> str:
    """Render a compact report; rich is optional at runtime."""

    try:
        from rich.console import Console
        from rich.markup import escape
        from rich.table import Table
    except Exception:
        return _plain(report)

    stream = StringIO()
    console = Console(
        file=stream,
        force_terminal=False,
        no_color=ci,
        width=160,
        highlight=False,
    )
    console.print("[bold]metriccontract[/bold] — 指标口径检查")
    console.print(summary_line(report))
    rows = change_rows(report)
    issue_rows = scan_issue_rows(report)
    notice = incomplete_notice(report)
    if notice:
        console.print(notice)
    if not rows and not notice:
        console.print("[green]OK: 未发现口径漂移[/green]")
    if rows:
        table = Table(show_header=True, header_style="bold", box=None)
        table.add_column("指标")
        table.add_column("字段")
        table.add_column("等级")
        table.add_column("变更前", overflow="fold")
        table.add_column("变更后", overflow="fold")
        table.add_column("说明", overflow="fold")
        for row in rows:
            style = {
                "BREAKING": "red",
                "WARN": "yellow",
                "INFO": "cyan",
            }.get(row["severity"], "")
            table.add_row(
                escape(row["metric"]),
                escape(row["field"]),
                f"[{style}]{row['severity']}[/{style}]" if style else row["severity"],
                escape(row["before"]),
                escape(row["after"]),
                escape(row["message"]),
            )
        console.print(table)
    for item in report.unverified_items:
        label = STATUS_LABELS.get(item.status, item.status)
        console.print(
            f"- {item.metric} [{label}]: {item.message or item.status}",
            markup=False,
        )
    if issue_rows:
        console.print("\n[bold]扫描问题[/bold]")
        for issue in issue_rows:
            severity = str(issue["severity"])
            color = "red" if severity == "ERROR" else "yellow"
            console.print(
                f"[{color}]{severity}[/{color}] {escape(str(issue['source']))}:"
                f"{issue['line']} {escape(str(issue['message']))}"
            )
    if report.excluded_metrics:
        console.print("排除指标: " + ", ".join(report.excluded_metrics), markup=False)
    return stream.getvalue()
