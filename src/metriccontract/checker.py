"""Contract checking and ``init`` candidate generation."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from .changes import changed_paths as git_changed_paths
from .config import (
    BaselineConfig,
    ContractConfig,
    DefaultsConfig,
    MetricConfig,
    load_contract,
    resolve_path,
    write_contract_file,
)
from .diff.engine import compare_fingerprints
from .errors import ConfigError, ScanError
from .extract.normalizer import normalize_fingerprint
from .extract.scanner import (
    ScanResult,
    expand_sql_paths,
    matches_any,
    path_matches_patterns,
    scan_paths,
)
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

PathValue = str | Path
PathOverride = PathValue | Iterable[PathValue]
_INIT_BASELINE_REASON = "init 自动生成，需人工确认"


@dataclass
class AcceptResult:
    config_path: str
    updated: list[str]
    added: list[str]
    skipped_missing: list[str]
    skipped_out_of_scope: int
    excluded: list[str]
    written: bool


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


def _contract_baselines(contract: ContractConfig) -> dict[str, MetricFingerprint]:
    return {
        metric.name: _normalized_baseline(
            metric.baseline.fingerprint, name=metric.name, dialect=contract.defaults.dialect
        )
        for metric in contract.metrics
        if metric.baseline is not None
    }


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
        head_digest=candidate.model_copy(update={"metric": name}).digest if candidate else None,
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


def _path_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve(strict=False)))


def _exclusion_patterns(
    contract: ContractConfig, field: Literal["paths", "metrics"]
) -> tuple[str, ...]:
    if contract.exclude is None:
        return ()
    return tuple(getattr(contract.exclude, field))


def _metric_name_excluded(name: str, contract: ContractConfig) -> bool:
    return matches_any(name, _exclusion_patterns(contract, "metrics"))


def _metric_source_excluded(
    source: str | None,
    *,
    contract: ContractConfig,
    base_dir: Path,
) -> bool:
    patterns = _exclusion_patterns(contract, "paths")
    if source is None or not patterns:
        return False
    return path_matches_patterns(
        resolve_path(base_dir, source),
        patterns,
        root=base_dir,
    )


def _metric_is_excluded(
    metric: MetricConfig,
    *,
    contract: ContractConfig,
    base_dir: Path,
) -> bool:
    return _metric_name_excluded(metric.name, contract) or _metric_source_excluded(
        metric.source,
        contract=contract,
        base_dir=base_dir,
    )


def _metric_in_changed_scope(
    metric: MetricConfig,
    candidates: list[Candidate],
    *,
    base_dir: Path,
    changed: frozenset[Path],
) -> bool:
    changed_keys = {_path_key(item) for item in changed}
    if metric.source:
        return _path_key(resolve_path(base_dir, metric.source)) in changed_keys
    return any(
        candidate.fingerprint.metric == (metric.sql_alias or metric.name)
        and _path_key(resolve_path(base_dir, candidate.source)) in changed_keys
        for candidate in candidates
    )


def _contract_patterns(contract: ContractConfig) -> list[str]:
    patterns: list[str] = list(contract.sql_paths)
    for metric in contract.metrics:
        if metric.source and metric.source not in patterns:
            patterns.append(metric.source)
    if not patterns:
        raise ScanError("契约中没有 sql_paths，也没有为指标配置 source")
    return patterns


def _numbered_name_base(name: str) -> str | None:
    base, _, suffix = name.rpartition("_")
    if base and suffix.isascii() and suffix.isdecimal() and suffix[0] != "0" and suffix != "1":
        return base
    return None


def _legacy_sql_alias(metric: MetricConfig) -> str | None:
    if metric.sql_alias or not metric.source:
        return None
    if metric.baseline and metric.baseline.reason == _INIT_BASELINE_REASON:
        return _numbered_name_base(metric.name)
    prefix = f"自动发现：{metric.source}:"
    description = metric.description or ""
    if description.startswith(prefix) and description[len(prefix) :].isdecimal():
        return _numbered_name_base(metric.name)
    return None


def _match_candidates(
    contract: ContractConfig,
    candidates: list[Candidate],
    *,
    base_dir: Path,
    baselines: dict[str, MetricFingerprint],
) -> dict[str, Candidate]:
    """Assign each SQL occurrence once, keeping unchanged baselines paired first."""

    by_alias: dict[str, list[Candidate]] = defaultdict(list)
    by_source: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
    digests: dict[int, str] = {}
    for candidate in candidates:
        alias = candidate.fingerprint.metric
        source = _path_key(resolve_path(base_dir, candidate.source))
        by_alias[alias].append(candidate)
        by_source[source, alias].append(candidate)
        digests[id(candidate)] = candidate.fingerprint.model_copy(update={"metric": ""}).digest

    scoped: dict[str, list[Candidate]] = {}
    fallback: dict[str, list[Candidate]] = {}
    registered_names = {metric.name for metric in contract.metrics}
    for metric in contract.metrics:
        alias = metric.sql_alias or metric.name
        if metric.source:
            source = _path_key(resolve_path(base_dir, metric.source))
            options = by_source[source, alias]
            legacy_alias = _legacy_sql_alias(metric)
            if legacy_alias is not None and legacy_alias in registered_names:
                options = options + by_source[source, legacy_alias]
            if options:
                scoped[metric.name] = options
        if (
            metric.name not in scoped
            and (not metric.source or alias == metric.name)
            and alias in by_alias
        ):
            fallback[metric.name] = by_alias[alias]

    baseline_digests = {
        name: baseline.model_copy(update={"metric": ""}).digest
        for name, baseline in baselines.items()
        if name in scoped or name in fallback
    }
    matches: dict[str, Candidate] = {}
    available = set(digests)
    for pool in (scoped, fallback):
        for exact in (True, False):
            names = sorted(pool, key=lambda name: len(pool[name])) if exact else pool
            for name in names:
                if name in matches:
                    continue
                for candidate in pool[name]:
                    key = id(candidate)
                    if key in available and (
                        not exact or digests[key] == baseline_digests.get(name)
                    ):
                        matches[name] = candidate
                        available.remove(key)
                        break
    return matches


def _override_patterns(path_override: PathOverride) -> list[Path]:
    values = [path_override] if isinstance(path_override, (str, Path)) else list(path_override)
    patterns: list[Path] = []
    for value in values:
        override = Path(value)
        if not override.is_absolute():
            override = (Path.cwd() / override).resolve()
        patterns.append(override)
    if not patterns:
        raise ScanError("导入的 SQL 路径为空")
    return patterns


def _scan_for_contract(
    contract: ContractConfig,
    *,
    base_dir: Path,
    path_override: PathOverride | None,
    changed_only: bool,
    base_ref: str | None,
) -> tuple[ScanResult, frozenset[Path] | None]:
    defaults = contract.defaults
    exclude_paths = _exclusion_patterns(contract, "paths")
    if path_override is not None:
        patterns: list[str | Path] = list(_override_patterns(path_override))
    else:
        patterns = list(_contract_patterns(contract))

    changed: frozenset[Path] | None = None
    if changed_only:
        changed = frozenset(git_changed_paths(base_ref, base_dir=base_dir))
        existing = expand_sql_paths(
            patterns,
            base_dir=base_dir,
            exclude_paths=exclude_paths,
        )
        changed_keys = {_path_key(path) for path in changed}
        selected = sorted(path for path in existing if _path_key(path) in changed_keys)
        if not selected:
            return ScanResult(files_scanned=0), changed
        scan = scan_paths(
            selected,
            base_dir=base_dir,
            dialect=defaults.dialect,
            timezone=defaults.timezone,
            currency=defaults.currency,
            deduplicate=False,
        )
        return scan, changed

    return (
        scan_paths(
            patterns,
            base_dir=base_dir,
            exclude_paths=exclude_paths,
            dialect=defaults.dialect,
            timezone=defaults.timezone,
            currency=defaults.currency,
            deduplicate=False,
        ),
        None,
    )


def check_contract(
    config_path: str | Path,
    *,
    path_override: PathOverride | None = None,
    include_unregistered: bool = True,
    changed_only: bool = False,
    base_ref: str | None = None,
) -> CheckReport:
    """Load a contract, scan its SQL, and compare current fingerprints to baselines."""

    config_file = Path(config_path)
    contract = load_contract(config_file)
    base_dir = config_file.parent.resolve()
    try:
        scan, changed = _scan_for_contract(
            contract,
            base_dir=base_dir,
            path_override=path_override,
            changed_only=changed_only,
            base_ref=base_ref,
        )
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
        changed = None
    report = CheckReport(
        config_path=str(config_file),
        scan_issues=list(scan.issues),
        scanned_files=scan.files_scanned,
        fail_on=contract.fail_on,
    )
    baselines = _contract_baselines(contract)
    matches = _match_candidates(contract, scan.candidates, base_dir=base_dir, baselines=baselines)

    registered = {metric.name for metric in contract.metrics}
    registered.update(metric.sql_alias for metric in contract.metrics if metric.sql_alias)
    registered.update(candidate.fingerprint.metric for candidate in matches.values())
    excluded: list[str] = []
    for metric in contract.metrics:
        if _metric_is_excluded(metric, contract=contract, base_dir=base_dir):
            excluded.append(metric.name)
            continue
        if changed is not None and not _metric_in_changed_scope(
            metric,
            scan.candidates,
            base_dir=base_dir,
            changed=changed,
        ):
            continue
        candidate = matches.get(metric.name)
        baseline = baselines.get(metric.name)
        if baseline is None:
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
        head = candidate.fingerprint.model_copy(update={"metric": metric.name})
        diff = compare_fingerprints(baseline, head, rules=metric.severity)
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
            if _metric_name_excluded(name, contract):
                excluded.append(name)
                continue
            report.items.append(
                CheckItem(
                    metric=name,
                    source=candidate.source,
                    status="new",
                    diff=_new_diff(name, candidate.fingerprint),
                    message="SQL 中存在未登记指标",
                )
            )
    report.excluded_metrics = sorted(set(excluded))
    return report


def accept_baselines(
    config_path: str | Path,
    *,
    path_override: PathOverride | None = None,
    changed_only: bool = False,
    base_ref: str | None = None,
    metric_patterns: Iterable[str] = (),
    reason: str = "accept 命令确认口径变更",
    dry_run: bool = False,
) -> AcceptResult:
    """Write current candidate fingerprints back to the contract baseline."""

    config_file = Path(config_path)
    contract = load_contract(config_file)
    base_dir = config_file.parent.resolve()
    patterns = tuple(pattern.strip() for pattern in metric_patterns if pattern.strip())
    if patterns and not any(matches_any(metric.name, patterns) for metric in contract.metrics):
        raise ConfigError("--metric 没有匹配到契约中的指标")
    audit_reason = reason.strip()
    if not audit_reason:
        raise ConfigError("接受基线的 reason 不能为空")

    try:
        scan, changed = _scan_for_contract(
            contract,
            base_dir=base_dir,
            path_override=path_override,
            changed_only=changed_only,
            base_ref=base_ref,
        )
    except ScanError as exc:
        if not str(exc).startswith("没有找到 .sql 文件"):
            raise
        scan = ScanResult()
        changed = frozenset() if changed_only else None
    errors = [issue for issue in scan.issues if issue.severity == "error"]
    if errors:
        first = errors[0]
        raise ScanError(f"扫描存在错误，拒绝写回基线: {first.source}:{first.line} {first.message}")

    dialect = contract.defaults.dialect
    baselines = _contract_baselines(contract)
    matches = _match_candidates(contract, scan.candidates, base_dir=base_dir, baselines=baselines)
    updated: list[str] = []
    added: list[str] = []
    skipped_missing: list[str] = []
    excluded: list[str] = []
    skipped_out_of_scope = 0
    for metric in contract.metrics:
        if patterns and not matches_any(metric.name, patterns):
            continue
        if _metric_is_excluded(metric, contract=contract, base_dir=base_dir):
            excluded.append(metric.name)
            continue
        if changed is not None and not _metric_in_changed_scope(
            metric,
            scan.candidates,
            base_dir=base_dir,
            changed=changed,
        ):
            skipped_out_of_scope += 1
            continue
        candidate = matches.get(metric.name)
        if candidate is None:
            if metric.baseline is not None:
                skipped_missing.append(metric.name)
            continue
        current = _normalized_baseline(
            candidate.fingerprint,
            name=metric.name,
            dialect=dialect,
        )
        previous = baselines.get(metric.name)
        if previous is not None and previous.digest == current.digest:
            continue
        if candidate.fingerprint.metric != metric.name and metric.sql_alias is None:
            metric.sql_alias = candidate.fingerprint.metric
        metric.baseline = BaselineConfig(
            fingerprint=current,
            recorded_at=date.today().isoformat(),
            reason=audit_reason,
        )
        if previous is None:
            added.append(metric.name)
        else:
            updated.append(metric.name)

    written = bool(updated or added) and not dry_run
    if written:
        write_contract_file(config_file, contract)
    return AcceptResult(
        config_path=str(config_file),
        updated=updated,
        added=added,
        skipped_missing=skipped_missing,
        skipped_out_of_scope=skipped_out_of_scope,
        excluded=sorted(set(excluded)),
        written=written,
    )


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
        alias = candidate.fingerprint.metric
        name = _unique_name(alias, used)
        fingerprint = candidate.fingerprint
        if name != fingerprint.metric:
            fingerprint = fingerprint.model_copy(update={"metric": name})
        source = _relative_for_config(candidate.source, base_dir=base_dir)
        metrics.append(
            MetricConfig(
                name=name,
                description=f"自动发现：{source}:{candidate.line}",
                source=source,
                sql_alias=alias if name != alias or _numbered_name_base(name) else None,
                baseline=BaselineConfig(
                    fingerprint=fingerprint,
                    recorded_at=date.today().isoformat(),
                    reason=_INIT_BASELINE_REASON,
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


def init_from_paths(
    paths: Iterable[str | Path],
    *,
    dialect: str,
    output_path: str | Path,
    timezone: str | None = None,
    currency: str | None = None,
) -> tuple[ContractConfig, ScanResult]:
    sources: list[Path] = []
    for value in paths:
        source = Path(value)
        if not source.is_absolute():
            source = (Path.cwd() / source).resolve()
        sources.append(source)
    if not sources:
        raise ScanError("没有提供 SQL 路径")

    scan = scan_paths(
        sources,
        base_dir=Path.cwd(),
        dialect=dialect,
        timezone=timezone,
        currency=currency,
    )
    output = Path(output_path)
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()

    sql_paths: list[str] = []
    for source in sources:
        if source.is_dir():
            try:
                relative = source.relative_to(output.parent.resolve()).as_posix()
            except ValueError:
                relative = os.path.relpath(source, output.parent).replace(os.sep, "/")
            pattern = f"{relative}/**/*.sql" if relative not in (".", "") else "**/*.sql"
        else:
            pattern = _relative_for_config(str(source), base_dir=output.parent)
        if pattern not in sql_paths:
            sql_paths.append(pattern)

    contract = build_init_contract(
        scan,
        dialect=dialect,
        output_path=output,
        sql_paths=sql_paths,
        timezone=timezone,
        currency=currency,
    )
    return contract, scan


def init_from_path(
    path: str | Path,
    *,
    dialect: str,
    output_path: str | Path,
    timezone: str | None = None,
    currency: str | None = None,
) -> tuple[ContractConfig, ScanResult]:
    return init_from_paths(
        [path],
        dialect=dialect,
        output_path=output_path,
        timezone=timezone,
        currency=currency,
    )
