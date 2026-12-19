"""Field-level semantic diff and severity classification."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from ..errors import DiffError
from ..models import (
    COLUMN_SOURCES_KEY,
    GROUP_BY_KEY,
    JOIN_ORDER_KEY,
    JOIN_REPEATS_KEY,
    QUALIFY_KEY,
    SELECT_DISTINCT_KEY,
    SEMANTIC_EXTRAS,
    SOURCE_DISTINCT_KEY,
    SOURCE_SLICE_KEY,
    WINDOW_SPECS_KEY,
    FieldChange,
    MetricDiff,
    MetricFingerprint,
    Severity,
    SeverityRules,
)

_SEQUENCE_FIELDS = ("filters", "distinct_keys", "joins")
_OPTIONAL_EXTRAS = frozenset({JOIN_ORDER_KEY, JOIN_REPEATS_KEY, QUALIFY_KEY, SELECT_DISTINCT_KEY})
_NEUTRAL_EXTRAS = frozenset({"", "{}", "[]"})
_SCALAR_FIELDS = (
    "metric",
    "model",
    "aggregate",
    "expression",
    "time_grain",
    "time_column",
    "currency",
    "timezone",
)


def iter_document_changes(before: Any, after: Any, prefix: str) -> Iterator[tuple[str, Any, Any]]:
    if before == after:
        return
    if (isinstance(before, dict) or before is None) and isinstance(after, dict) and after:
        previous = before or {}
        for key in dict.fromkeys((*previous, *after)):
            yield from iter_document_changes(previous.get(key), after.get(key), f"{prefix}.{key}")
    else:
        yield prefix, before, after


def _severity_for(rules: SeverityRules, field: str) -> Severity:
    value = getattr(rules, field, Severity.WARN)
    return value if isinstance(value, Severity) else Severity(str(value))


def _scalar_change(
    field: str,
    base: MetricFingerprint,
    head: MetricFingerprint,
    rules: SeverityRules,
) -> FieldChange | None:
    before = getattr(base, field)
    after = getattr(head, field)
    if before == after:
        return None
    severity = _severity_for(rules, field)
    return FieldChange(
        field=field,
        severity=severity,
        before=before,
        after=after,
        message=f"{field} 由 {before!r} 变为 {after!r}",
    )


def _sequence_change(
    field: str,
    base_values: Iterable[str],
    head_values: Iterable[str],
    rules: SeverityRules,
) -> FieldChange | None:
    before_set = set(base_values)
    after_set = set(head_values)
    if before_set == after_set:
        return None
    removed = sorted(before_set - after_set)
    added = sorted(after_set - before_set)
    detail: list[str] = []
    if removed:
        detail.append("移除: " + ", ".join(removed))
    if added:
        detail.append("新增: " + ", ".join(added))
    return FieldChange(
        field=field,
        severity=_severity_for(rules, field),
        before=sorted(before_set),
        after=sorted(after_set),
        message=f"{field} 集合变化；" + "；".join(detail),
    )


def _extras_changes(
    base: MetricFingerprint,
    head: MetricFingerprint,
    rules: SeverityRules,
) -> list[FieldChange]:
    result: list[FieldChange] = []
    for key in sorted(set(base.extras) | set(head.extras)):
        before = base.extras.get(key)
        after = head.extras.get(key)
        if before == after:
            continue
        if (
            key in _OPTIONAL_EXTRAS
            and (before is None or before in _NEUTRAL_EXTRAS)
            and (after is None or after in _NEUTRAL_EXTRAS)
        ):
            continue
        severity = rules.extras
        message = f"extras[{key}] 由 {before!r} 变为 {after!r}"
        if key in SEMANTIC_EXTRAS and (before is None or after is None):
            severity = Severity.WARN
            side = "旧基线" if before is None else "对照指纹"
            message = f"{side}未记录 {key}，无法判断历史口径；请对照原始 SQL 复核后补录"
        elif key == GROUP_BY_KEY:
            severity = Severity.BREAKING
            message = "GROUP BY 分组维度发生变化"
        elif key == SOURCE_DISTINCT_KEY:
            severity = Severity.BREAKING
            message = "下层查询的 DISTINCT 去重发生变化"
        elif key == SOURCE_SLICE_KEY:
            severity = Severity.BREAKING
            message = "下层查询的截行数量、偏移、选行排序或选行方式发生变化"
        elif key == COLUMN_SOURCES_KEY:
            severity = rules.expression
            message = "带列来源的指标表达式发生变化"
        elif key == WINDOW_SPECS_KEY:
            severity = rules.expression
            message = "指标使用的窗口定义发生变化"
        elif key == JOIN_ORDER_KEY:
            severity = rules.joins
            message = "外连接及同层关联的书写顺序发生变化，可能改变结果行"
        elif key == JOIN_REPEATS_KEY:
            severity = rules.joins
            message = "重复的关联签名发生变化，可能成倍放大结果行"
        elif key == SELECT_DISTINCT_KEY:
            severity = Severity.BREAKING
            message = "顶层查询的结果去重规则发生变化"
        elif key == QUALIFY_KEY:
            severity = rules.filters
            message = "QUALIFY 窗口过滤条件发生变化"
        result.append(
            FieldChange(
                field=f"extras.{key}",
                severity=severity,
                before=before,
                after=after,
                message=message,
            )
        )
    return result


def compare_fingerprints(
    base: MetricFingerprint,
    head: MetricFingerprint,
    *,
    rules: SeverityRules | None = None,
) -> MetricDiff:
    """Compare two fingerprints field by field using the v0.1 rule table."""

    severity_rules = rules or SeverityRules()
    changes: list[FieldChange] = []
    for field in _SCALAR_FIELDS:
        change = _scalar_change(field, base, head, severity_rules)
        if change:
            changes.append(change)
    for field in _SEQUENCE_FIELDS:
        change = _sequence_change(
            field,
            getattr(base, field),
            getattr(head, field),
            severity_rules,
        )
        if change:
            changes.append(change)
    changes.extend(_extras_changes(base, head, severity_rules))
    return MetricDiff(
        metric=head.metric or base.metric,
        base_digest=base.digest,
        head_digest=head.digest,
        changes=changes,
    )


def _new_metric(name: str, fingerprint: MetricFingerprint | None = None) -> MetricDiff:
    return MetricDiff(
        metric=name,
        head_digest=fingerprint.digest if fingerprint else None,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.INFO,
                before=None,
                after=name,
                message="新增指标，尚未登记基线",
            )
        ],
        new_metric=True,
    )


def _removed_metric(name: str, fingerprint: MetricFingerprint | None = None) -> MetricDiff:
    return MetricDiff(
        metric=name,
        base_digest=fingerprint.digest if fingerprint else None,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.WARN,
                before=name,
                after=None,
                message="指标在本次扫描中消失",
            )
        ],
        removed_metric=True,
    )


def compare_documents(
    base: Iterable[MetricFingerprint],
    head: Iterable[MetricFingerprint],
    *,
    rules_by_metric: dict[str, SeverityRules] | None = None,
    rules: SeverityRules | None = None,
) -> list[MetricDiff]:
    """Pair metrics by name and return one diff per metric."""

    base_list = list(base)
    head_list = list(head)
    for label, items in (("基线", base_list), ("新指纹", head_list)):
        duplicates = _duplicate_metric_names(items)
        if duplicates:
            rendered = "、".join(name or "<空指标名>" for name in duplicates)
            raise DiffError(f"{label}指标名重复: {rendered}")
    base_by_name = {item.metric: item for item in base_list}
    head_by_name = {item.metric: item for item in head_list}
    result: list[MetricDiff] = []
    for name in sorted(set(base_by_name) | set(head_by_name)):
        before = base_by_name.get(name)
        after = head_by_name.get(name)
        if before is None:
            result.append(_new_metric(name, after))
        elif after is None:
            result.append(_removed_metric(name, before))
        else:
            metric_rules = (rules_by_metric or {}).get(name) or rules
            result.append(compare_fingerprints(before, after, rules=metric_rules))
    return result


def _duplicate_metric_names(items: list[MetricFingerprint]) -> list[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for item in items:
        if item.metric in seen:
            duplicates.add(item.metric)
        seen.add(item.metric)
    return sorted(duplicates)


def change_summary(diff: MetricDiff) -> dict[str, Any]:
    return {
        "metric": diff.metric,
        "new_metric": diff.new_metric,
        "removed_metric": diff.removed_metric,
        "counts": diff.counts(),
        "changes": [change.model_dump(mode="json") for change in diff.changes],
    }
