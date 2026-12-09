"""GitHub-flavoured Markdown report suitable for PR comments."""

from __future__ import annotations

from ..models import CheckReport
from .common import change_rows, incomplete_notice, summary_line

REPORT_MARKER = "<!-- metriccontract-report -->"


def _escape(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def render_markdown(report: CheckReport, *, marker: bool = True) -> str:
    lines: list[str] = []
    if marker:
        lines.append(REPORT_MARKER)
    lines.append("## metriccontract — 指标口径检查")
    lines.append("")
    lines.append(summary_line(report))
    lines.append("")
    rows = change_rows(report)
    notice = incomplete_notice(report)
    if notice:
        lines.extend((notice, ""))
    if rows:
        lines.append("| 指标 | 字段 | 等级 | 变更前 | 变更后 | 说明 |")
        lines.append("|---|---|---|---|---|---|")
        for row in rows:
            lines.append(
                "| {metric} | {field} | **{severity}** | {before} | {after} | {message} |".format(
                    metric=_escape(row["metric"]),
                    field=_escape(row["field"]),
                    severity=_escape(row["severity"]),
                    before=_escape(row["before"]),
                    after=_escape(row["after"]),
                    message=_escape(row["message"]),
                )
            )
    elif not notice:
        lines.append("✅ 未发现口径漂移。")
    if report.unverified_items:
        lines.extend(("", "### 未检查或无法判定"))
        for item in report.unverified_items:
            lines.append(f"- `{item.metric}`: {_escape(item.message or item.status)}")
    if report.scan_issues:
        lines.append("")
        lines.append("### 扫描问题")
        for issue in report.scan_issues:
            lines.append(f"- `{issue.source}:{issue.line}` **{issue.severity}** {issue.message}")
    lines.append("")
    lines.append(
        "> 修复后重跑；确有口径变更时更新 `metriccontract.yaml` 的 baseline 并写明 reason。"
    )
    return "\n".join(lines) + "\n"
