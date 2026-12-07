"""Shared formatting helpers for report renderers."""

from __future__ import annotations

from typing import Any

from ..models import CheckReport, MetricDiff, Severity

SEVERITY_LABEL = {
    Severity.BREAKING: "BREAKING",
    Severity.WARN: "WARN",
    Severity.INFO: "INFO",
}


def format_value(value: Any, limit: int = 100) -> str:
    if value is None:
        return "—"
    if isinstance(value, (list, tuple)):
        text = "\n".join(str(item) for item in value)
    elif isinstance(value, dict):
        text = "\n".join(f"{key}={item}" for key, item in value.items())
    else:
        text = str(value)
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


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
                    "before": format_value(change.before),
                    "after": format_value(change.after),
                    "message": change.message,
                }
            )
    return rows


def summary_line(report: CheckReport) -> str:
    counts = report.counts()
    changes = report.change_counts
    excluded = f" · 排除 {len(report.excluded_metrics)}" if report.excluded_metrics else ""
    return (
        f"通过 {counts['pass']} · 漂移 {counts['drift']} · 新增 {counts['new']} · "
        f"缺失 {counts['missing']} · 错误 {counts['error']}{excluded}；"
        f"变更 breaking={changes['breaking']} warn={changes['warn']} info={changes['info']}"
    )


def diff_is_empty(diff: MetricDiff | None) -> bool:
    return diff is None or not diff.changes
