"""Small, dependency-free dashboard model for the desktop checker."""

from __future__ import annotations

from dataclasses import dataclass

from .models import CheckReport
from .report.common import (
    SEVERITY_LABELS,
    SEVERITY_ORDER,
    STATUS_LABELS,
    STATUS_ORDER,
)

STATUS_COLORS = {
    "pass": "#1a7f37",
    "drift": "#cf222e",
    "new": "#0969da",
    "missing": "#9a6700",
    "error": "#6e7781",
    "unscanned": "#57606a",
}

SEVERITY_COLORS = {
    "breaking": "#cf222e",
    "warn": "#9a6700",
    "info": "#0969da",
}

__all__ = [
    "DashboardData",
    "SEVERITY_COLORS",
    "SEVERITY_LABELS",
    "SEVERITY_ORDER",
    "STATUS_COLORS",
    "STATUS_LABELS",
    "STATUS_ORDER",
    "build_dashboard",
]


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

    counts = {status: 0 for status in STATUS_ORDER}
    counts.update(report.counts())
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
        error_issues=counts["error"]
        + sum(issue.severity == "error" for issue in report.scan_issues),
    )
