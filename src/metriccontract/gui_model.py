"""Headless state helpers for the desktop visualizer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .checker import AcceptResult, accept_baselines, check_contract, init_from_paths
from .config import ContractConfig, write_contract_file
from .errors import ConfigError
from .extract.scanner import ScanResult
from .models import CheckItem, CheckReport

STATUS_LABELS = {
    "pass": "通过",
    "drift": "漂移",
    "new": "新增",
    "missing": "缺失",
    "error": "错误",
    "unscanned": "未检查",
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

    def default_contract_path(self) -> Path:
        """Return the suggested contract path for the imported SQL."""

        if not self.paths:
            raise ConfigError("请先导入 SQL 文件或目录")
        first = self.paths[0].resolve()
        base = first if first.is_dir() else first.parent
        return base / "metriccontract.yaml"

    def create_default_contract(
        self,
        output_path: str | Path | None = None,
        *,
        dialect: str = "hive",
        overwrite: bool = False,
    ) -> tuple[ContractConfig, ScanResult]:
        """Generate a usable default contract from the imported SQL."""

        if not self.paths:
            raise ConfigError("请先导入 SQL 文件或目录")
        if output_path is not None:
            target = Path(output_path)
        elif self.config_path.is_absolute() or self.config_path.parent != Path("."):
            target = self.config_path
        else:
            target = self.default_contract_path()
        if target.exists() and not overwrite:
            raise ConfigError(f"契约文件已存在: {target}")
        contract, scan = init_from_paths(
            self.paths,
            dialect=dialect,
            output_path=target,
        )
        write_contract_file(target, contract)
        self.config_path = target.resolve()
        self.report = None
        return contract, scan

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
