"""GitHub-flavoured Markdown report suitable for PR comments."""

from __future__ import annotations

from ..models import CheckReport
from .common import (
    STATUS_LABELS,
    change_rows,
    incomplete_notice,
    metric_status_rows,
    scan_issue_rows,
    summary_line,
)

REPORT_MARKER = "<!-- metriccontract-report -->"


def _escape(value: str) -> str:
    return (
        str(value)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("|", "\\|")
        .replace("\n", "<br>")
    )


def render_markdown(report: CheckReport, *, marker: bool = True) -> str:
    lines: list[str] = []
    if marker:
        lines.append(REPORT_MARKER)
    lines.append("## metriccontract — 指标口径检查")
    lines.append("")
    lines.append(summary_line(report))
    lines.append("")
    rows = change_rows(report)
    status_rows = metric_status_rows(report)
    issue_rows = scan_issue_rows(report)
    notice = incomplete_notice(report)
    if notice:
        lines.extend((notice, ""))

    lines.extend(("### 指标状态", ""))
    if status_rows:
        lines.append("| 指标 | 状态 | 最高等级 | 差异数 | SQL 来源 | 说明 |")
        lines.append("|---|---|---|---|---|---|")
        for status_row in status_rows:
            lines.append(
                "| {metric} | {status} | {severity} | {count} | {source} | {message} |".format(
                    metric=_escape(status_row["metric"]),
                    status=_escape(status_row["status_label"]),
                    severity=_escape(status_row["severity"]),
                    count=status_row["change_count"],
                    source=_escape(status_row["source"]),
                    message=_escape(status_row["message"]),
                )
            )
    else:
        lines.append("未发现已登记指标。")
    lines.append("")

    lines.extend(("### 字段级差异", ""))
    if rows:
        lines.append("| 指标 | 字段 | 等级 | 变更前 | 变更后 | 说明 |")
        lines.append("|---|---|---|---|---|---|")
        for change_row in rows:
            lines.append(
                "| {metric} | {field} | **{severity}** | {before} | {after} | {message} |".format(
                    metric=_escape(change_row["metric"]),
                    field=_escape(change_row["field"]),
                    severity=_escape(change_row["severity"]),
                    before=_escape(change_row["before"]),
                    after=_escape(change_row["after"]),
                    message=_escape(change_row["message"]),
                )
            )
    elif notice:
        lines.append("已判定项无字段变更。")
    else:
        lines.append("✅ 未发现口径漂移。")
    if report.unverified_items:
        lines.extend(("", "### 未检查或无法判定"))
        for item in report.unverified_items:
            label = STATUS_LABELS.get(item.status, item.status)
            lines.append(f"- `{item.metric}` **{label}**: {_escape(item.message or item.status)}")
    if issue_rows:
        lines.append("")
        lines.append("### 扫描问题")
        for issue in issue_rows:
            location = (
                f"{issue['source']}:{issue['line']}" if issue["line"] > 0 else issue["source"]
            )
            lines.append(
                f"- `{_escape(location)}` **{issue['severity']}** {_escape(issue['message'])}"
            )
    lines.append("")
    lines.append(
        "> 修复后重跑；确有口径变更时更新 `metriccontract.yaml` 的 baseline 并写明 reason。"
    )
    return "\n".join(lines) + "\n"
