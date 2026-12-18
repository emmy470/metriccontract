"""Headless state helpers for the desktop visualizer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .baseline_review import BaselinePreview, BaselineReview, item_can_accept
from .checker import AcceptResult, discover_contract_sql, init_from_paths
from .config import ContractConfig, load_contract, write_contract_file
from .errors import ConfigError, StaleCheckError
from .extract.scanner import ScanResult
from .gui_dashboard import SEVERITY_LABELS, STATUS_LABELS
from .models import CheckItem, CheckReport
from .report.common import format_value, metric_status_rows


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

    def matches(self, query: str, status: str | None, severity: str | None) -> bool:
        if status is not None and self.status_label != status:
            return False
        if severity is not None and self.severity != severity:
            return False
        normalized = query.strip().casefold().replace("\\", "/")
        return normalized in self.metric.casefold() or normalized in self.source.casefold().replace(
            "\\", "/"
        )


def format_metric_diff(item: CheckItem) -> str:
    if item.diff is None or not item.diff.changes:
        return ""
    sections = [f"指标：{item.metric}\n来源：{item.source or '—'}"]
    for change in item.diff.changes:
        sections.append(
            f"{change.field} [{change.severity.value.upper()}]\n"
            f"变更前：\n{format_value(change.before, limit=None)}\n"
            f"变更后：\n{format_value(change.after, limit=None)}"
        )
    return "\n\n".join(sections)


def build_metric_rows(report: CheckReport) -> list[MetricRow]:
    rows: list[MetricRow] = []
    status_rows = metric_status_rows(report)
    for item, status_row in zip(report.items, status_rows, strict=True):
        severity = status_row["severity"]
        rows.append(
            MetricRow(
                metric=item.metric,
                status=item.status,
                status_label=STATUS_LABELS.get(item.status, item.status),
                severity=SEVERITY_LABELS.get(severity.lower(), severity),
                change_count=status_row["change_count"],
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
    _review: BaselineReview | None = field(default=None, init=False, repr=False)

    def count_files(self) -> int | None:
        if self.config_path.is_file():
            contract = load_contract(self.config_path)
        elif self.paths:
            contract = ContractConfig()
        else:
            return None
        return len(discover_contract_sql(self.config_path, contract, self.paths or None))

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
        self._review = None
        return contract, scan

    def check(self) -> CheckReport:
        self.report = None
        self._review = None
        self._review = BaselineReview.check(
            self.config_path.resolve(), tuple(path.resolve() for path in self.paths)
        )
        self.report = self._review.report
        return self.report

    def _checked_review(self) -> BaselineReview:
        review = self._review
        if review is None:
            raise ConfigError("请先运行检查")
        if (
            self.config_path.resolve() != review.config_path
            or tuple(path.resolve() for path in self.paths) != review.paths
        ):
            raise StaleCheckError("契约或导入范围已变化，请重新检查。")
        return review

    def prepare_accept(self, metrics: Sequence[str], reason: str) -> BaselinePreview:
        return self._checked_review().preview(metrics, reason)

    def write_preview(self, preview: BaselinePreview) -> AcceptResult:
        result = self._checked_review().write(preview)
        self._review = None
        self.report = None
        return result

    def accept(
        self,
        metrics: Sequence[str],
        reason: str,
        *,
        dry_run: bool = False,
    ) -> AcceptResult:
        preview = self.prepare_accept(metrics, reason)
        return preview.result() if dry_run else self.write_preview(preview)
