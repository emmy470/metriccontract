"""Typed data structures used across extraction, diffing, and reporting."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

GROUP_BY_KEY = "query.group_by"
COLUMN_SOURCES_KEY = "metric.column_sources"
SOURCE_DISTINCT_KEY = "query.source_distinct"
SOURCE_SLICE_KEY = "query.source_slice"
WINDOW_SPECS_KEY = "metric.window_specs"
JOIN_ORDER_KEY = "query.join_order"
SELECT_DISTINCT_KEY = "query.select_distinct"
QUALIFY_KEY = "query.qualify"
JOIN_REPEATS_KEY = "query.join_repeats"
CORE_SEMANTIC_EXTRAS = frozenset(
    {
        GROUP_BY_KEY,
        COLUMN_SOURCES_KEY,
        SOURCE_DISTINCT_KEY,
        SOURCE_SLICE_KEY,
        WINDOW_SPECS_KEY,
    }
)
SEMANTIC_EXTRAS = CORE_SEMANTIC_EXTRAS | {
    JOIN_ORDER_KEY,
    SELECT_DISTINCT_KEY,
    QUALIFY_KEY,
    JOIN_REPEATS_KEY,
}


class Severity(StrEnum):
    """Change severity, ordered from informational to blocking."""

    INFO = "info"
    WARN = "warn"
    BREAKING = "breaking"

    @property
    def rank(self) -> int:
        return {"info": 0, "warn": 1, "breaking": 2}[self.value]


class SeverityRules(BaseModel):
    """Per-field severity overrides.

    Defaults implement the v0.1 rule table from the project plan.  A contract
    can override any field, for example ``filters: warn`` for a legacy metric.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: Severity = Severity.WARN
    aggregate: Severity = Severity.WARN
    expression: Severity = Severity.WARN
    filters: Severity = Severity.BREAKING
    time_grain: Severity = Severity.BREAKING
    time_column: Severity = Severity.BREAKING
    distinct_keys: Severity = Severity.WARN
    joins: Severity = Severity.WARN
    currency: Severity = Severity.BREAKING
    timezone: Severity = Severity.BREAKING
    extras: Severity = Severity.INFO


class MetricFingerprint(BaseModel):
    """A semantic fingerprint for one metric implementation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric: str = ""
    model: str = ""
    aggregate: str = "unknown"
    expression: str = ""
    filters: tuple[str, ...] = ()
    time_grain: str = "none"
    time_column: str | None = None
    distinct_keys: tuple[str, ...] = ()
    joins: tuple[str, ...] = ()
    currency: str | None = None
    timezone: str | None = None
    extras: dict[str, str] = Field(default_factory=dict)

    def canonical_dict(self) -> dict[str, Any]:
        """Return a deterministic representation suitable for hashing."""

        return {
            "metric": self.metric,
            "model": self.model,
            "aggregate": self.aggregate,
            "expression": self.expression,
            "filters": sorted(self.filters),
            "time_grain": self.time_grain,
            "time_column": self.time_column,
            "distinct_keys": sorted(self.distinct_keys),
            "joins": sorted(self.joins),
            "currency": self.currency,
            "timezone": self.timezone,
            "extras": {key: self.extras[key] for key in sorted(self.extras)},
        }

    @property
    def digest(self) -> str:
        payload = json.dumps(
            self.canonical_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def as_yaml_dict(self) -> dict[str, Any]:
        data = self.canonical_dict()
        return data


class FieldChange(BaseModel):
    """A single semantic field changed between two fingerprints."""

    model_config = ConfigDict(extra="forbid")

    field: str
    severity: Severity
    before: Any = None
    after: Any = None
    message: str = ""


class MetricDiff(BaseModel):
    """Diff result for one metric."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    base_digest: str | None = None
    head_digest: str | None = None
    changes: list[FieldChange] = Field(default_factory=list)
    new_metric: bool = False
    removed_metric: bool = False
    error: str | None = None

    @property
    def has_warn_or_breaking(self) -> bool:
        return any(change.severity in (Severity.WARN, Severity.BREAKING) for change in self.changes)

    @property
    def has_breaking(self) -> bool:
        return any(change.severity == Severity.BREAKING for change in self.changes)

    @property
    def max_severity(self) -> Severity:
        if self.error:
            return Severity.BREAKING
        if not self.changes:
            return Severity.INFO
        return max((change.severity for change in self.changes), key=lambda s: s.rank)

    def counts(self) -> dict[str, int]:
        result = {"breaking": 0, "warn": 0, "info": 0}
        for change in self.changes:
            result[change.severity.value] += 1
        return result


class ScanIssue(BaseModel):
    """A scope, file or statement diagnostic."""

    model_config = ConfigDict(extra="forbid")

    source: str
    line: int = 1
    message: str
    severity: Literal["info", "warn", "error"] = "error"
    is_scope_issue: bool = Field(default=False, exclude=True, repr=False)

    @property
    def reported_line(self) -> int | None:
        """Omit the legacy line-1 default when the scanner has no position."""
        return self.line if "line" in self.model_fields_set and self.line > 0 else None

    @property
    def location(self) -> str:
        return f"{self.source}:{self.line}" if self.reported_line else self.source


class Candidate(BaseModel):
    """A metric implementation discovered in SQL."""

    model_config = ConfigDict(extra="forbid")

    fingerprint: MetricFingerprint
    source: str
    line: int = 1
    statement_index: int = 0
    legacy_joins: tuple[str, ...] | None = None
    legacy_window: MetricFingerprint | None = None


class CheckItem(BaseModel):
    """One metric's outcome in a contract check."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    source: str | None = None
    status: Literal["pass", "drift", "new", "missing", "error", "unscanned"] = "pass"
    diff: MetricDiff | None = None
    message: str | None = None
    sql_location: tuple[str, int] | None = Field(default=None, exclude=True, repr=False)


class CheckReport(BaseModel):
    """Full result of a ``metriccontract check`` run."""

    model_config = ConfigDict(extra="forbid")

    config_path: str | None = None
    items: list[CheckItem] = Field(default_factory=list)
    scan_issues: list[ScanIssue] = Field(default_factory=list)
    scanned_files: int = 0
    excluded_metrics: list[str] = Field(default_factory=list)
    fail_on: Literal["breaking", "warn", "never"] = "warn"

    def counts(self) -> dict[str, int]:
        result = {"pass": 0, "drift": 0, "new": 0, "missing": 0, "error": 0, "unscanned": 0}
        for item in self.items:
            result[item.status] += 1
        if result["unscanned"] == 0:
            del result["unscanned"]
        return result

    @property
    def unverified_items(self) -> list[CheckItem]:
        return [item for item in self.items if item.status in {"error", "unscanned"}]

    @property
    def checked_count(self) -> int:
        return len(self.items) - len(self.unverified_items)

    @property
    def change_counts(self) -> dict[str, int]:
        result = {"breaking": 0, "warn": 0, "info": 0}
        for item in self.items:
            if item.diff is None:
                continue
            for key, value in item.diff.counts().items():
                result[key] += value
        return result

    @property
    def has_error(self) -> bool:
        return any(issue.severity == "error" for issue in self.scan_issues) or any(
            item.status == "error" for item in self.items
        )

    @property
    def has_warn_or_breaking(self) -> bool:
        return any(item.diff is not None and item.diff.has_warn_or_breaking for item in self.items)

    @property
    def has_breaking(self) -> bool:
        return any(item.diff is not None and item.diff.has_breaking for item in self.items)
