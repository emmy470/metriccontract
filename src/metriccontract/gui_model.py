"""Headless state helpers for the desktop visualizer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .checker import AcceptResult, accept_baselines, check_contract
from .errors import ConfigError
from .models import CheckItem, CheckReport

STATUS_LABELS = {
    "pass": "通过",
    "drift": "漂移",
    "new": "新增",
    "missing": "缺失",
    "error": "错误",
}

SEVERITY_LABELS = {
    "breaking": "BREAKING",
    "warn": "WARN",
    "info": "INFO",
}


@dataclass(frozen=True)
class MetricRow:
    metric: str
    status: str
    status_label: str
    severity: str
    change_count: int
    source: str
    message: str
    can_accept: bool


def item_can_accept(item: CheckItem) -> bool:
    """Return whether ``accept`` can update this report item."""

    if item.status == "drift":
        return True
    return item.status == "new" and item.message == "契约中未登记 baseline"


def build_metric_rows(report: CheckReport) -> list[MetricRow]:
    rows: list[MetricRow] = []
    for item in report.items:
        diff = item.diff
        severity = diff.max_severity.value if diff is not None else "info"
        rows.append(
            MetricRow(
                metric=item.metric,
                status=item.status,
                status_label=STATUS_LABELS.get(item.status, item.status),
                severity=SEVERITY_LABELS.get(severity, severity),
                change_count=len(diff.changes) if diff is not None else 0,
                source=item.source or "",
                message=item.message or "",
                can_accept=item_can_accept(item),
            )
        )
    return rows


@dataclass
class GuiController:
    """Check and accept workflow shared by the Tkinter view and tests."""

    config_path: Path
    paths: tuple[Path, ...] = ()
    report: CheckReport | None = None

    def check(self) -> CheckReport:
        self.report = check_contract(
            self.config_path,
            path_override=self.paths or None,
        )
        return self.report

    def accept(
        self,
        metrics: Sequence[str],
        reason: str,
        *,
        dry_run: bool = False,
    ) -> AcceptResult:
        if self.report is None:
            raise ConfigError("请先运行检查")
        names = tuple(dict.fromkeys(name for name in metrics if name))
        if not names:
            raise ConfigError("请选择需要接受基线的指标")
        audit_reason = reason.strip()
        if not audit_reason:
            raise ConfigError("接受基线的 reason 不能为空")
        rows = {row.metric: row for row in build_metric_rows(self.report)}
        invalid = [name for name in names if not rows.get(name) or not rows[name].can_accept]
        if invalid:
            raise ConfigError("以下指标不能写回基线: " + ", ".join(invalid))
        return accept_baselines(
            self.config_path,
            path_override=self.paths or None,
            metric_patterns=names,
            reason=audit_reason,
            dry_run=dry_run,
        )
