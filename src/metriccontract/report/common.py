"""Shared formatting helpers for report renderers."""

from __future__ import annotations

from typing import Any, TypedDict

from ..models import CheckItem, CheckReport, MetricDiff, Severity

STATUS_ORDER = ("pass", "drift", "new", "missing", "error", "unscanned")
STATUS_LABELS = {
    "pass": "通过",
    "drift": "漂移",
    "new": "新增",
    "missing": "缺失",
    "error": "错误",
    "unscanned": "未检查",
}
SEVERITY_ORDER = ("breaking", "warn", "info")
SEVERITY_LABELS = {
    "breaking": "BREAKING",
    "warn": "WARN",
    "info": "INFO",
}
SEVERITY_LABEL = {
    Severity.BREAKING: "BREAKING",
    Severity.WARN: "WARN",
    Severity.INFO: "INFO",
}


class MetricStatusRow(TypedDict):
    metric: str
    status: str
    status_label: str
    severity: str
    severity_key: str | None
    change_count: int
    source: str
    message: str


class ScanIssueRow(TypedDict):
    source: str
    line: int
    location: str
    severity: str
    message: str


def format_value(value: Any, limit: int | None = 100) -> str:
    if value is None:
        return "—"
    if isinstance(value, (list, tuple)):
        text = "\n".join(str(item) for item in value)
    elif isinstance(value, dict):
        text = "\n".join(f"{key}={item}" for key, item in value.items())
    else:
        text = str(value)
    if limit is not None and len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def metric_details(item: CheckItem) -> str:
    """Complete, plain-text evidence for a single CI finding."""
    lines = [f"{item.metric}：{STATUS_LABELS[item.status]}"]
    if item.source:
        lines.append(f"SQL 来源：{item.source}")
    if item.message:
        lines.append(item.message)
    if item.diff:
        for change in item.diff.changes:
            before = format_value(change.before, limit=None)
            after = format_value(change.after, limit=None)
            lines.append(f"[{change.severity.upper()}] {change.field}: {before} → {after}")
            if change.message:
                lines.append(change.message)
    return "\n".join(lines)


def change_rows(report: CheckReport) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for item in report.items:
        if item.diff is None:
            continue
        for change in item.diff.changes:
            rows.append(
                {
                    "metric": item.metric,
                    "source": item.source or "",
                    "field": change.field,
                    "severity": SEVERITY_LABEL.get(change.severity, change.severity.value),
                    "before": format_value(change.before, limit=None),
                    "after": format_value(change.after, limit=None),
                    "message": change.message,
                }
            )
    return rows


def metric_status_rows(report: CheckReport) -> list[MetricStatusRow]:
    rows: list[MetricStatusRow] = []
    for item in report.items:
        diff = item.diff
        changes = diff.changes if diff is not None else []
        severity_key: str | None = None
        severity = "—"
        if diff is not None and diff.error:
            severity_key = "breaking"
            severity = SEVERITY_LABELS[severity_key]
        elif changes:
            highest = max(changes, key=lambda change: change.severity.rank)
            severity_key = highest.severity.value
            severity = SEVERITY_LABELS[severity_key]
        rows.append(
            {
                "metric": item.metric,
                "status": item.status,
                "status_label": STATUS_LABELS.get(item.status, item.status),
                "severity": severity,
                "severity_key": severity_key,
                "change_count": len(changes),
                "source": item.source or "",
                "message": item.message or "",
            }
        )
    return rows


def scan_issue_rows(report: CheckReport) -> list[ScanIssueRow]:
    return [
        {
            "source": issue.source,
            "line": issue.line,
            "location": issue.location,
            "severity": issue.severity.upper(),
            "message": issue.message,
        }
        for issue in report.scan_issues
    ]


def summary_line(report: CheckReport) -> str:
    counts = report.counts()
    changes = report.change_counts
    excluded = f" · 排除 {len(report.excluded_metrics)}" if report.excluded_metrics else ""
    unscanned = f" · 未检查 {counts['unscanned']}" if counts.get("unscanned") else ""
    return (
        f"通过 {counts['pass']} · 漂移 {counts['drift']} · 新增 {counts['new']} · "
        f"缺失 {counts['missing']} · 错误 {counts['error']}{unscanned}{excluded}；"
        f"变更 breaking={changes['breaking']} warn={changes['warn']} info={changes['info']}"
    )


def incomplete_notice(report: CheckReport) -> str | None:
    if report.has_error or report.unverified_items:
        return "检查不完整：存在未检查或无法判定的项目。"
    return None


def diff_is_empty(diff: MetricDiff | None) -> bool:
    return diff is None or not diff.changes
