"""Contract checking and ``init`` candidate generation."""

from __future__ import annotations

import os
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Literal

from .config import (
    BaselineConfig,
    ContractConfig,
    DefaultsConfig,
    MetricConfig,
    load_contract,
    resolve_path,
)
from .diff.engine import compare_fingerprints
from .errors import ScanError
from .extract.normalizer import normalize_fingerprint
from .extract.scanner import ScanResult, scan_paths
from .models import (
    Candidate,
    CheckItem,
    CheckReport,
    FieldChange,
    MetricDiff,
    MetricFingerprint,
    ScanIssue,
    Severity,
)


def _normalized_baseline(
    fingerprint: MetricFingerprint,
    *,
    name: str,
    dialect: str,
) -> MetricFingerprint:
    value = fingerprint
    if value.metric != name:
        value = value.model_copy(update={"metric": name})
    return normalize_fingerprint(value, dialect=dialect)


def _missing_diff(name: str, baseline: MetricFingerprint) -> MetricDiff:
    return MetricDiff(
        metric=name,
        base_digest=baseline.digest,
        removed_metric=True,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.WARN,
                before=name,
                after=None,
                message="本次扫描未找到该指标的实现",
            )
        ],
    )


def _new_diff(name: str, candidate: MetricFingerprint | None) -> MetricDiff:
    return MetricDiff(
        metric=name,
        head_digest=candidate.digest if candidate else None,
        new_metric=True,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.INFO,
                before=None,
                after=name,
                message="新增指标，尚未登记基线",
            )
        ],
    )


def _candidate_for_metric(
    metric: MetricConfig,
    candidates: list[Candidate],
    *,
    base_dir: Path,
) -> Candidate | None:
    named = [item for item in candidates if item.fingerprint.metric == metric.name]
    if not named:
        return None
    if not metric.source:
        return named[0]
    expected = resolve_path(base_dir, metric.source)
    for item in named:
        candidate_path = resolve_path(base_dir, item.source)
        if candidate_path == expected:
            return item
    # A path override can change the display root; matching by name is still
    # preferable to falsely reporting a metric as missing.
    return named[0]


def _scan_for_contract(
    contract: ContractConfig,
    *,
    base_dir: Path,
    path_override: str | Path | None,
) -> ScanResult:
    defaults = contract.defaults
    if path_override is not None:
        override = Path(path_override)
        if not override.is_absolute():
            override = (Path.cwd() / override).resolve()
        return scan_paths(
            [override],
            base_dir=base_dir,
            dialect=defaults.dialect,
            timezone=defaults.timezone,
            currency=defaults.currency,
        )

    patterns: list[str] = list(contract.sql_paths)
    for metric in contract.metrics:
        if metric.source and metric.source not in patterns:
            patterns.append(metric.source)
    if not patterns:
        raise ScanError("契约中没有 sql_paths，也没有为指标配置 source")
    return scan_paths(
        patterns,
        base_dir=base_dir,
        dialect=defaults.dialect,
        timezone=defaults.timezone,
        currency=defaults.currency,
    )


def check_contract(
    config_path: str | Path,
    *,
    path_override: str | Path | None = None,
    include_unregistered: bool = True,
) -> CheckReport:
    """Load a contract, scan its SQL, and compare current fingerprints to baselines."""

    config_file = Path(config_path)
    contract = load_contract(config_file)
    base_dir = config_file.parent.resolve()
    try:
        scan = _scan_for_contract(contract, base_dir=base_dir, path_override=path_override)
    except ScanError as exc:
        # A registered metric whose SQL file disappeared should surface as a
        # missing metric (exit 1), not as an opaque scan failure.
        scan = ScanResult(
            issues=[
                ScanIssue(
                    source=str(config_file),
                    line=1,
                    message=str(exc),
                    severity="warn",
                )
            ]
        )
    report = CheckReport(
        config_path=str(config_file),
        scan_issues=list(scan.issues),
        scanned_files=scan.files_scanned,
        fail_on=contract.fail_on,
    )
    dialect = contract.defaults.dialect

    registered: set[str] = set()
    for metric in contract.metrics:
        registered.add(metric.name)
        candidate = _candidate_for_metric(metric, scan.candidates, base_dir=base_dir)
        if metric.baseline is None:
            report.items.append(
                CheckItem(
                    metric=metric.name,
                    source=metric.source,
                    status="new",
                    diff=_new_diff(metric.name, candidate.fingerprint if candidate else None),
                    message="契约中未登记 baseline",
                )
            )
            continue
        baseline = _normalized_baseline(
            metric.baseline.fingerprint,
            name=metric.name,
            dialect=dialect,
        )
        if candidate is None:
            report.items.append(
                CheckItem(
                    metric=metric.name,
                    source=metric.source,
                    status="missing",
                    diff=_missing_diff(metric.name, baseline),
                    message="未找到当前 SQL 实现",
                )
            )
            continue
        diff = compare_fingerprints(baseline, candidate.fingerprint, rules=metric.severity)
        status: Literal["pass", "drift"] = "drift" if diff.has_warn_or_breaking else "pass"
        report.items.append(
            CheckItem(
                metric=metric.name,
                source=candidate.source,
                status=status,
                diff=diff,
            )
        )

    if include_unregistered:
        for candidate in scan.candidates:
            name = candidate.fingerprint.metric
            if name in registered:
                continue
            registered.add(name)
            report.items.append(
                CheckItem(
                    metric=name,
                    source=candidate.source,
                    status="new",
                    diff=_new_diff(name, candidate.fingerprint),
                    message="SQL 中存在未登记指标",
                )
            )
    return report


def _unique_name(name: str, used: set[str]) -> str:
    if name not in used:
        used.add(name)
        return name
    index = 2
    while f"{name}_{index}" in used:
        index += 1
    result = f"{name}_{index}"
    used.add(result)
    return result


def _relative_for_config(path: str, *, base_dir: Path) -> str:
    value = Path(path)
    if not value.is_absolute():
        value = (Path.cwd() / value).resolve()
    try:
        return value.relative_to(base_dir).as_posix()
    except ValueError:
        return os.path.relpath(value, base_dir).replace(os.sep, "/")


def build_init_contract(
    scan: ScanResult,
    *,
    dialect: str,
    output_path: Path,
    sql_paths: Iterable[str] | None = None,
    timezone: str | None = None,
    currency: str | None = None,
) -> ContractConfig:
    """Turn discovered candidates into an editable contract with baselines."""

    base_dir = output_path.parent.resolve()
    used: set[str] = set()
    metrics: list[MetricConfig] = []
    for candidate in sorted(
        scan.candidates,
        key=lambda item: (item.source, item.line, item.fingerprint.metric),
    ):
        name = _unique_name(candidate.fingerprint.metric, used)
        fingerprint = candidate.fingerprint
        if name != fingerprint.metric:
            fingerprint = fingerprint.model_copy(update={"metric": name})
        source = _relative_for_config(candidate.source, base_dir=base_dir)
        metrics.append(
            MetricConfig(
                name=name,
                description=f"自动发现：{source}:{candidate.line}",
                source=source,
                baseline=BaselineConfig(
                    fingerprint=fingerprint,
                    recorded_at=date.today().isoformat(),
                    reason="init 自动生成，需人工确认",
                ),
            )
        )
    return ContractConfig(
        version=1,
        defaults=DefaultsConfig(
            dialect=dialect,
            timezone=timezone,
            currency=currency,
        ),
        sql_paths=list(sql_paths or []),
        metrics=metrics,
    )


def init_from_path(
    path: str | Path,
    *,
    dialect: str,
    output_path: str | Path,
    timezone: str | None = None,
    currency: str | None = None,
) -> tuple[ContractConfig, ScanResult]:
    source = Path(path)
    if not source.is_absolute():
        source = (Path.cwd() / source).resolve()
    scan = scan_paths(
        [source],
        base_dir=Path.cwd(),
        dialect=dialect,
        timezone=timezone,
        currency=currency,
    )
    output = Path(output_path)
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    if source.is_dir():
        try:
            relative = source.relative_to(output.parent.resolve()).as_posix()
        except ValueError:
            relative = os.path.relpath(source, output.parent).replace(os.sep, "/")
        pattern = f"{relative}/**/*.sql" if relative not in (".", "") else "**/*.sql"
        sql_paths = [pattern]
    else:
        sql_paths = [_relative_for_config(str(source), base_dir=output.parent)]
    contract = build_init_contract(
        scan,
        dialect=dialect,
        output_path=output,
        sql_paths=sql_paths,
        timezone=timezone,
        currency=currency,
    )
    return contract, scan
