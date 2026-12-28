"""Contract checking and ``init`` candidate generation."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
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
    load_contract_document,
    resolve_path,
    write_contract_file,
)
from .diff.engine import compare_fingerprints, iter_document_changes
from .errors import ConfigError, ScanError
from .extract.normalizer import normalize_fingerprint
from .extract.scanner import (
    ScanResult,
    expand_sql_paths,
    in_sql_scope,
    matches_any,
    path_matches_patterns,
    scan_paths,
)
from .extract.sqlglot_adapter import validate_dialect
from .models import (
    COLUMN_SOURCES_KEY,
    SEMANTIC_EXTRAS,
    WINDOW_SPECS_KEY,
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


@dataclass(frozen=True)
class AcceptPreviewItem:
    metric: str
    source: str
    line: int
    action: Literal["update", "add"]
    fields: list[dict[str, object]]


@dataclass
class AcceptResult:
    config_path: str
    updated: list[str]
    added: list[str]
    skipped_missing: list[str]
    skipped_out_of_scope: int
    excluded: list[str]
    written: bool
    backup_path: Path | None = None
    preview: list[AcceptPreviewItem] = field(default_factory=list)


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


def _comparison_fingerprint(candidate: Candidate, baseline: MetricFingerprint) -> MetricFingerprint:
    fingerprint = candidate.fingerprint
    if candidate.legacy_window is not None and WINDOW_SPECS_KEY not in baseline.extras:
        fingerprint = candidate.legacy_window
    if candidate.legacy_joins is not None and COLUMN_SOURCES_KEY not in baseline.extras:
        return fingerprint.model_copy(update={"joins": candidate.legacy_joins})
    return fingerprint


def _legacy_matching_digest(
    candidate: Candidate, baseline: MetricFingerprint, missing: frozenset[str]
) -> str:
    fingerprint = _comparison_fingerprint(candidate, baseline)
    extras = {key: value for key, value in fingerprint.extras.items() if key not in missing}
    return fingerprint.model_copy(update={"metric": "", "extras": extras}).digest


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


def _unregistered_diff(name: str, alias: str, candidate: MetricFingerprint) -> MetricDiff:
    message = f"SQL 中存在未登记指标（别名 {alias}）" if name != alias else "SQL 中存在未登记指标"
    fingerprint = candidate.model_copy(update={"metric": name})
    return MetricDiff(
        metric=name,
        head_digest=fingerprint.digest,
        new_metric=True,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.INFO,
                before=None,
                after=name,
                message=message,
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
    changed: frozenset[str],
) -> bool:
    if metric.source:
        return _path_key(resolve_path(base_dir, metric.source)) in changed
    return any(
        candidate.fingerprint.metric == (metric.sql_alias or metric.name)
        and _path_key(resolve_path(base_dir, candidate.source)) in changed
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


def _pair_uncontested(
    options: dict[str, list[Candidate]],
    available: set[int],
    matches: dict[str, Candidate],
    *,
    exact: bool = False,
) -> dict[str, list[Candidate]]:
    """Consume unique pairs, or interchangeable exact matches in one source."""

    while True:
        pending = {
            name: remaining
            for name, candidates in options.items()
            if name not in matches
            and (remaining := [candidate for candidate in candidates if id(candidate) in available])
        }
        owners = Counter(
            id(candidate) for candidates in pending.values() for candidate in candidates
        )
        ready: dict[str, Candidate] = {}
        equivalent: dict[frozenset[int], list[str]] = defaultdict(list)
        for name, candidates in pending.items():
            interchangeable = exact and len({candidate.source for candidate in candidates}) == 1
            if len(candidates) == 1 or interchangeable:
                sole = next(
                    (candidate for candidate in candidates if owners[id(candidate)] == 1), None
                )
                if sole is not None:
                    ready[name] = sole
                    continue
            if interchangeable:
                equivalent[frozenset(id(candidate) for candidate in candidates)].append(name)
        for keys, names in equivalent.items():
            if len(keys) >= len(names) and all(owners[key] == len(names) for key in keys):
                ready.update(zip(names, pending[names[0]], strict=False))
        if not ready:
            return pending
        matches.update(ready)
        available.difference_update(id(candidate) for candidate in ready.values())


def _match_candidates(
    contract: ContractConfig,
    metrics: Iterable[MetricConfig],
    candidates: list[Candidate],
    *,
    base_dir: Path,
    baselines: dict[str, MetricFingerprint],
) -> tuple[dict[str, Candidate], set[str], set[int]]:
    """Prefer exact fingerprints and unique source/model evidence over SQL order."""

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
    for metric in metrics:
        alias = metric.sql_alias or metric.name
        if metric.source:
            source = _path_key(resolve_path(base_dir, metric.source))
            options = by_source[source, alias]
            legacy_alias = _legacy_sql_alias(metric)
            if legacy_alias is not None and legacy_alias in registered_names:
                options = options + by_source[source, legacy_alias]
            if options:
                scoped[metric.name] = options
        elif alias in by_alias:
            fallback[metric.name] = by_alias[alias]

    baseline_digests = {
        name: baseline.model_copy(update={"metric": ""}).digest
        for name, baseline in baselines.items()
        if name in scoped or name in fallback
    }
    matches: dict[str, Candidate] = {}
    ambiguous: set[str] = set()
    ambiguous_candidates: set[int] = set()
    available = set(digests)
    for pool in (scoped, fallback):
        exact = {
            name: [
                candidate
                for candidate in options
                if digests[id(candidate)] == baseline_digests[name]
            ]
            for name, options in pool.items()
            if name in baseline_digests
        }
        _pair_uncontested(exact, available, matches, exact=True)
        legacy: dict[str, list[Candidate]] = {}
        for name, options in pool.items():
            if name in matches or name not in baseline_digests:
                continue
            missing = SEMANTIC_EXTRAS.difference(baselines[name].extras)
            if missing:
                legacy[name] = [
                    candidate
                    for candidate in options
                    if _legacy_matching_digest(candidate, baselines[name], missing)
                    == baseline_digests[name]
                ]
        _pair_uncontested(legacy, available, matches)
        by_model = {
            name: [
                candidate
                for candidate in options
                if candidate.fingerprint.model == baselines[name].model
            ]
            for name, options in pool.items()
            if name not in matches and name in baselines and baselines[name].model
        }
        _pair_uncontested(by_model, available, matches)
        uncertain = _pair_uncontested(pool, available, matches)
        ambiguous.update(uncertain)
        for options in uncertain.values():
            ambiguous_candidates.update(
                id(candidate) for candidate in options if id(candidate) in available
            )
        available.difference_update(
            id(candidate) for options in uncertain.values() for candidate in options
        )
    return matches, ambiguous, ambiguous_candidates


def _override_patterns(path_override: PathOverride | None) -> tuple[Path, ...] | None:
    if path_override is None:
        return None
    values = [path_override] if isinstance(path_override, (str, Path)) else list(path_override)
    if not values or any(not str(value).strip() for value in values):
        raise ScanError("--path 导入的 SQL 路径不能为空")
    return tuple(Path(value).resolve() for value in values)


def _in_import_scope(path: Path, imported: tuple[Path, ...]) -> bool:
    return any(in_sql_scope(path, selected) for selected in imported)


@dataclass(frozen=True)
class _ScanCoverage:
    base_dir: Path
    imported: tuple[Path, ...] | None
    sources: set[str]
    failures: dict[str, ScanIssue]

    @classmethod
    def from_scan(
        cls, scan: ScanResult, base_dir: Path, imported: tuple[Path, ...] | None
    ) -> _ScanCoverage:
        return cls(
            base_dir,
            imported,
            {_path_key(resolve_path(base_dir, source)) for source in scan.sources},
            {
                _path_key(resolve_path(base_dir, issue.source)): issue
                for issue in scan.issues
                if issue.severity == "error"
            },
        )

    def unverified(
        self, metric: MetricConfig, candidate: Candidate | None
    ) -> tuple[Literal["unscanned", "error"], str] | None:
        if not metric.source:
            if self.failures:
                return "error", "指标未指定来源，且扫描有错误，无法核实实现"
            if self.imported is not None and candidate is None:
                return "unscanned", "指标未指定来源，无法确认是否在本次导入范围"
            if not self.sources:
                return "error", "未扫描到可核实该指标的 SQL，请指定来源或检查扫描路径"
            return None

        path = resolve_path(self.base_dir, metric.source)
        key = _path_key(path)
        issue = self.failures.get(key)
        if issue is not None:
            return "error", f"{issue.location} {issue.message}"
        if key in self.sources:
            return None
        if self.imported is not None and not _in_import_scope(path, self.imported):
            return "unscanned", "指标来源不在本次导入范围"
        try:
            path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            return "error", f"无法确认 SQL 来源: {exc}"
        return "error", "指标来源存在但未被扫描，请检查文件路径和扩展名"


def _eligible_metrics(
    contract: ContractConfig,
    scan: ScanResult,
    *,
    base_dir: Path,
    changed: frozenset[str] | None,
) -> list[MetricConfig]:
    return [
        metric
        for metric in contract.metrics
        if not _metric_is_excluded(metric, contract=contract, base_dir=base_dir)
        and (
            changed is None
            or _metric_in_changed_scope(metric, scan.candidates, base_dir=base_dir, changed=changed)
        )
    ]


def _scan_inputs(
    contract: ContractConfig, imported: tuple[Path, ...] | None
) -> tuple[list[str | Path], tuple[str, ...]]:
    patterns: list[str | Path] = list(
        imported if imported is not None else _contract_patterns(contract)
    )
    return patterns, _exclusion_patterns(contract, "paths")


def discover_contract_sql(
    config_path: Path, contract: ContractConfig, path_override: PathOverride | None = None
) -> list[Path]:
    patterns, exclude_paths = _scan_inputs(contract, _override_patterns(path_override))
    return expand_sql_paths(patterns, base_dir=config_path.parent, exclude_paths=exclude_paths)


def _changed_scope(
    patterns: tuple[PathValue, ...], *, base_dir: Path, deleted: set[Path]
) -> set[Path]:
    """Resolve the requested SQL scope before applying exclusions and the Git filter."""

    files = set(expand_sql_paths(patterns, base_dir=base_dir))
    if deleted:
        resolved = tuple(resolve_path(base_dir, pattern) for pattern in patterns)
        files.update(path for path in deleted if _in_import_scope(path, resolved))
    if not files:
        raise ScanError(f"没有找到 .sql 文件: {', '.join(map(str, patterns))}")
    return files


def _scan_for_contract(
    contract: ContractConfig,
    *,
    base_dir: Path,
    imported: tuple[Path, ...] | None,
    changed_only: bool,
    base_ref: str | None,
    capture_digests: bool = False,
) -> tuple[ScanResult, frozenset[str] | None]:
    defaults = contract.defaults
    patterns, exclude_paths = _scan_inputs(contract, imported)

    if changed_only:
        paths = git_changed_paths(base_ref, base_dir=base_dir)
        changed = frozenset(_path_key(path) for path in paths)
        deleted = {path for path in paths if path.suffix.lower() == ".sql" and not path.exists()}
        scope: set[Path] = set()
        groups = [(path,) for path in imported] if imported is not None else [tuple(patterns)]
        for group in groups:
            scope.update(_changed_scope(group, base_dir=base_dir, deleted=deleted))
        affected = {
            path
            for path in paths
            if path in scope and not path_matches_patterns(path, exclude_paths, root=base_dir)
        }
        if not affected:
            notice = ScanIssue(
                source=str(base_dir),
                is_scope_issue=True,
                line=0,
                severity="info",
                message="本次检查范围内没有变更的 SQL 文件",
            )
            return ScanResult(issues=[notice]), changed
        selected = sorted(affected - deleted)
        if not selected:
            return ScanResult(files_scanned=0), changed
        scan = scan_paths(
            selected,
            base_dir=base_dir,
            dialect=defaults.dialect,
            timezone=defaults.timezone,
            currency=defaults.currency,
            deduplicate=False,
            capture_digests=capture_digests,
        )
        return scan, changed

    scan = scan_paths(
        patterns,
        base_dir=base_dir,
        exclude_paths=exclude_paths,
        dialect=defaults.dialect,
        timezone=defaults.timezone,
        currency=defaults.currency,
        deduplicate=False,
        allow_empty=True,
        capture_digests=capture_digests,
    )
    if not scan.files_scanned:
        known_scope = imported is None or any(
            metric.source is not None
            and _in_import_scope(resolve_path(base_dir, metric.source), imported)
            for metric in contract.metrics
        )
        scan.issues.append(
            ScanIssue(
                source=str(base_dir),
                is_scope_issue=True,
                message=f"没有找到 .sql 文件: {', '.join(map(str, patterns))}",
                severity="warn" if known_scope else "error",
            )
        )
    return scan, None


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
    return check_loaded_contract(
        config_file,
        load_contract(config_file),
        path_override=path_override,
        include_unregistered=include_unregistered,
        changed_only=changed_only,
        base_ref=base_ref,
    )[0]


def check_loaded_contract(
    config_file: Path,
    contract: ContractConfig,
    *,
    path_override: PathOverride | None = None,
    include_unregistered: bool = True,
    changed_only: bool = False,
    base_ref: str | None = None,
    capture_digests: bool = False,
) -> tuple[CheckReport, ScanResult, dict[str, Candidate]]:
    base_dir = config_file.parent.resolve()
    imported = _override_patterns(path_override)
    try:
        scan, changed = _scan_for_contract(
            contract,
            base_dir=base_dir,
            imported=imported,
            changed_only=changed_only,
            base_ref=base_ref,
            capture_digests=capture_digests,
        )
    except ScanError as exc:
        issue = ScanIssue(source=str(config_file), is_scope_issue=True, message=str(exc))
        scan = ScanResult(issues=[issue])
        changed = None
    report = CheckReport(
        config_path=str(config_file),
        scan_issues=list(scan.issues),
        scanned_files=scan.files_scanned,
        fail_on=contract.fail_on,
    )
    baselines = _contract_baselines(contract)
    coverage = _ScanCoverage.from_scan(scan, base_dir, imported)
    metrics = _eligible_metrics(contract, scan, base_dir=base_dir, changed=changed)
    matches, ambiguous, ambiguous_candidates = _match_candidates(
        contract, metrics, scan.candidates, base_dir=base_dir, baselines=baselines
    )

    registered = {metric.name for metric in contract.metrics}
    registered.update(metric.sql_alias for metric in contract.metrics if metric.sql_alias)
    registered.update(candidate.fingerprint.metric for candidate in matches.values())
    excluded = [
        metric.name
        for metric in contract.metrics
        if _metric_is_excluded(metric, contract=contract, base_dir=base_dir)
    ]
    for metric in metrics:
        candidate = matches.get(metric.name)
        unverified = coverage.unverified(metric, candidate)
        if metric.name in ambiguous and (unverified is None or unverified[0] == "unscanned"):
            unverified = ("error", "同名指标匹配有歧义，请核对来源与 SQL 实现")
        if unverified is not None:
            status, message = unverified
            report.items.append(
                CheckItem(metric=metric.name, source=metric.source, status=status, message=message)
            )
            continue
        baseline = baselines.get(metric.name)
        if baseline is None:
            report.items.append(
                CheckItem(
                    metric=metric.name,
                    source=metric.source,
                    status="new",
                    diff=_new_diff(metric.name, candidate.fingerprint if candidate else None),
                    message="契约中未登记 baseline",
                    sql_location=(candidate.source, candidate.line) if candidate else None,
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
        comparable = _comparison_fingerprint(candidate, baseline)
        head = comparable.model_copy(update={"metric": metric.name})
        diff = compare_fingerprints(baseline, head, rules=metric.severity)
        if comparable is not candidate.fingerprint:
            diff.head_digest = candidate.fingerprint.model_copy(
                update={"metric": metric.name}
            ).digest
        report.items.append(
            CheckItem(
                metric=metric.name,
                source=candidate.source,
                status="drift" if diff.has_warn_or_breaking else "pass",
                diff=diff,
                sql_location=(candidate.source, candidate.line),
            )
        )

    if include_unregistered:
        matched_candidate_ids = {
            id(candidate) for candidate in matches.values()
        } | ambiguous_candidates
        for candidate in scan.candidates:
            if id(candidate) in matched_candidate_ids:
                continue
            name = candidate.fingerprint.metric
            if _metric_name_excluded(name, contract):
                excluded.append(name)
                continue
            display = _unique_name(name, registered)
            report.items.append(
                CheckItem(
                    metric=display,
                    source=candidate.source,
                    status="new",
                    diff=_unregistered_diff(display, name, candidate.fingerprint),
                    sql_location=(candidate.source, candidate.line),
                    message=f"SQL 中存在未登记指标（别名 {name}）"
                    if display != name
                    else "SQL 中存在未登记指标",
                )
            )
    report.excluded_metrics = sorted(set(excluded))
    return report, scan, matches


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
    contract, document, _ = load_contract_document(config_file)
    base_dir = config_file.parent.resolve()
    patterns = tuple(pattern.strip() for pattern in metric_patterns)
    if any(not pattern for pattern in patterns):
        raise ConfigError("--metric 指标名或匹配模式不能为空")
    if patterns and not any(matches_any(metric.name, patterns) for metric in contract.metrics):
        raise ConfigError("--metric 没有匹配到契约中的指标")
    audit_reason = reason.strip()
    if not audit_reason:
        raise ConfigError("接受基线的 reason 不能为空")

    imported = _override_patterns(path_override)
    scan, changed = _scan_for_contract(
        contract, base_dir=base_dir, imported=imported, changed_only=changed_only, base_ref=base_ref
    )
    errors = [issue for issue in scan.issues if issue.severity == "error"]
    if errors:
        first = errors[0]
        raise ScanError(f"扫描存在错误，拒绝写回基线: {first.source}:{first.line} {first.message}")

    dialect = contract.defaults.dialect
    baselines = _contract_baselines(contract)
    coverage = _ScanCoverage.from_scan(scan, base_dir, imported)
    metrics = _eligible_metrics(contract, scan, base_dir=base_dir, changed=changed)
    eligible = {metric.name for metric in metrics}
    matches, ambiguous, _ = _match_candidates(
        contract, metrics, scan.candidates, base_dir=base_dir, baselines=baselines
    )
    updated: list[str] = []
    added: list[str] = []
    skipped_missing: list[str] = []
    excluded: list[str] = []
    skipped_out_of_scope = 0
    preview: list[AcceptPreviewItem] = []
    for index, metric in enumerate(contract.metrics):
        if patterns and not matches_any(metric.name, patterns):
            continue
        if _metric_is_excluded(metric, contract=contract, base_dir=base_dir):
            excluded.append(metric.name)
            continue
        if metric.name not in eligible:
            skipped_out_of_scope += 1
            continue
        if metric.name in ambiguous:
            raise ScanError(f"{metric.name} 同名指标匹配有歧义，拒绝写回基线")
        candidate = matches.get(metric.name)
        unverified = coverage.unverified(metric, candidate)
        if unverified is not None:
            if unverified[0] == "error":
                raise ScanError(f"拒绝写回基线: {metric.name}: {unverified[1]}")
            skipped_out_of_scope += 1
            continue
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
        if dry_run:
            before = document["metrics"][index]
            after = (
                ("baseline", metric.baseline.model_dump(mode="json", exclude_none=True)),
                ("sql_alias", metric.sql_alias),
            )
            preview.append(
                AcceptPreviewItem(
                    metric=metric.name,
                    source=candidate.source,
                    line=candidate.line,
                    action="add" if previous is None else "update",
                    fields=[
                        {"field": path, "before": old, "after": new}
                        for key, value in after
                        for path, old, new in iter_document_changes(before.get(key), value, key)
                    ],
                )
            )

    written = bool(updated or added) and not dry_run
    if written:
        try:
            write_contract_file(config_file, contract)
        except OSError as exc:
            raise ConfigError(f"无法写入契约文件 {config_file}: {exc}") from exc
    return AcceptResult(
        config_path=str(config_file),
        updated=updated,
        added=added,
        skipped_missing=skipped_missing,
        skipped_out_of_scope=skipped_out_of_scope,
        excluded=sorted(set(excluded)),
        written=written,
        preview=preview,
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
    dialect = validate_dialect(dialect)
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
    issue = next((item for item in scan.issues if item.severity == "error"), None)
    if issue is not None:
        raise ScanError(f"{issue.source}:{issue.line}: {issue.message}")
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
