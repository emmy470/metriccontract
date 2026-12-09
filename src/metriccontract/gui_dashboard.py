"""Small, dependency-free dashboard model for the desktop checker."""

from __future__ import annotations

from dataclasses import dataclass

from .models import CheckReport

STATUS_ORDER = ("pass", "drift", "new", "missing", "error", "unscanned")
STATUS_LABELS = {
    "pass": "通过",
    "drift": "漂移",
    "new": "新增",
    "missing": "缺失",
    "error": "错误",
    "unscanned": "未检查",
}
STATUS_COLORS = {
    "pass": "#1a7f37",
    "drift": "#cf222e",
    "new": "#0969da",
    "missing": "#9a6700",
    "error": "#6e7781",
    "unscanned": "#57606a",
}

SEVERITY_ORDER = ("breaking", "warn", "info")
SEVERITY_LABELS = {
    "breaking": "BREAKING",
    "warn": "WARN",
    "info": "INFO",
}
SEVERITY_COLORS = {
    "breaking": "#cf222e",
    "warn": "#9a6700",
    "info": "#0969da",
}


@dataclass(frozen=True)
class DashboardData:
    total: int
    checked: int
    status_counts: dict[str, int]
    severity_counts: dict[str, int]
    pass_rate: float
    drift_metrics: tuple[str, ...]
    missing_metrics: tuple[str, ...]
    error_issues: int


def build_dashboard(report: CheckReport) -> DashboardData:
    """Summarize a report into values the Tk canvas and HTML cards can render."""

    counts = {"unscanned": 0, **report.counts()}
    total = sum(counts.values())
    checked = report.checked_count
    return DashboardData(
        total=total,
        checked=checked,
        status_counts=counts,
        severity_counts=report.change_counts,
        pass_rate=(counts["pass"] / checked) if checked else 0.0,
        drift_metrics=tuple(sorted(item.metric for item in report.items if item.status == "drift")),
        missing_metrics=tuple(
            sorted(item.metric for item in report.items if item.status == "missing")
        ),
        error_issues=sum(issue.severity == "error" for issue in report.scan_issues),
    )
