"""Recognize metric implementations in parsed SQL."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import cast

from sqlglot import exp

from ..models import Candidate, MetricFingerprint
from .normalizer import (
    column_names,
    infer_grain_from_expression,
    infer_rolling_window,
    infer_time_column_from_predicates,
    normalize_expression,
    normalize_fingerprint,
    normalize_predicate,
    split_conjunction,
)

_ALIAS_SAFE_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def _safe_name(value: str) -> str:
    name = _ALIAS_SAFE_RE.sub("_", value.strip()).strip("_").lower()
    return name or "metric"


def _table_name(node: exp.Expression | None, dialect: str) -> str:
    if node is None:
        return ""
    if isinstance(node, exp.Table):
        parts = [part for part in (node.catalog, node.db, node.name) if part]
        return ".".join(str(part).lower() for part in parts)
    if isinstance(node, exp.Subquery):
        return _model_name(node.this, dialect)
    return normalize_expression(node, dialect=dialect, strip_qualifiers=False).lower()


def _model_name(select: exp.Select, dialect: str) -> str:
    from_clause = select.args.get("from_")
    if not from_clause:
        return ""
    return _table_name(from_clause.this, dialect)


def _join_names(select: exp.Select, dialect: str) -> tuple[str, ...]:
    result: set[str] = set()
    for join in select.args.get("joins") or []:
        if not isinstance(join, exp.Join):
            continue
        table = _table_name(join.this, dialect)
        if not table:
            continue
        kind = str(join.args.get("kind") or "").lower()
        side = str(join.args.get("side") or "").lower()
        prefix = " ".join(part for part in (side, kind) if part)
        if "join" not in prefix.split():
            prefix = f"{prefix} join".strip()
        label = f"{prefix} {table}".strip()
        on = join.args.get("on")
        if isinstance(on, exp.Expression):
            result.add(
                f"{label} ON {normalize_expression(on, dialect=dialect, strip_qualifiers=False)}"
            )
            continue
        using = join.args.get("using")
        if using:
            columns = sorted(
                str(item.name).lower() for item in using if isinstance(item, exp.Expression)
            )
            result.add(f"{label} USING ({', '.join(columns)})")
        else:
            result.add(label)
    return tuple(sorted(result))


def _filters(select: exp.Select, dialect: str) -> tuple[str, ...]:
    result: set[str] = set()
    where = select.args.get("where")
    if where and isinstance(where.this, exp.Expression):
        for predicate in split_conjunction(where.this):
            result.add(normalize_predicate(predicate, dialect=dialect))
    having = select.args.get("having")
    if having and isinstance(having.this, exp.Expression):
        for predicate in split_conjunction(having.this):
            result.add("having: " + normalize_predicate(predicate, dialect=dialect))
    return tuple(sorted(result))


def _group_expressions(select: exp.Select) -> list[exp.Expression]:
    group = select.args.get("group")
    if not group:
        return []
    result: list[exp.Expression] = []
    for node in group.expressions:
        if isinstance(node, exp.Literal) and node.is_number:
            try:
                index = int(str(node.this)) - 1
            except ValueError:
                result.append(node)
                continue
            if 0 <= index < len(select.expressions):
                projection = select.expressions[index]
                result.append(projection.this if isinstance(projection, exp.Alias) else projection)
                continue
        if isinstance(node, exp.Alias):
            result.append(node.this)
        else:
            result.append(node)
    return result


def _time_grain(
    select: exp.Select,
    filters: tuple[str, ...],
) -> tuple[str, str | None, dict[str, str]]:
    extras: dict[str, str] = {}
    grain = "none"
    time_column: str | None = None
    for node in _group_expressions(select):
        candidate_grain, candidate_column = infer_grain_from_expression(node)
        if candidate_grain:
            grain = candidate_grain
            time_column = candidate_column
            break

    rolling = infer_rolling_window(filters)
    if rolling:
        if grain == "none":
            grain = rolling
        else:
            extras["window"] = rolling
    if time_column is None:
        time_column = infer_time_column_from_predicates(filters)
    return grain, time_column, extras


def _distinct_keys(node: exp.Expression) -> tuple[str, ...]:
    result: set[str] = set()
    for distinct in node.find_all(exp.Distinct):
        for column in distinct.find_all(exp.Column):
            result.add(str(column.name).lower())
    return tuple(sorted(result))


def _aggregate_kind(node: exp.Expression) -> str:
    if isinstance(node, exp.Window):
        return _aggregate_kind(node.this)
    if isinstance(node, exp.Div) and list(node.find_all(exp.AggFunc)):
        return "ratio"
    aggregates = list(node.find_all(exp.AggFunc))
    if not aggregates:
        return "unknown"
    if len(aggregates) > 1:
        return "ratio" if isinstance(node, exp.Div) else "mixed"
    aggregate = aggregates[0]
    if isinstance(aggregate, exp.Count):
        if aggregate.find(exp.Distinct):
            return "count_distinct"
        return "count"
    if isinstance(aggregate, exp.Sum):
        return "sum"
    if isinstance(aggregate, exp.Avg):
        return "avg"
    if isinstance(aggregate, exp.Min):
        return "min"
    if isinstance(aggregate, exp.Max):
        return "max"
    return aggregate.sql_name().lower()


def _derive_name(expression: exp.Expression, aggregate: str, alias: str | None) -> str:
    if alias:
        return _safe_name(alias)
    aggregates = list(expression.find_all(exp.AggFunc))
    columns: list[str] = []
    if aggregates:
        columns = list(column_names(cast(exp.Expression, aggregates[0])))
    if aggregate == "ratio":
        return _safe_name("ratio_" + "_".join(columns or ("metric",)))
    if aggregate == "count_distinct":
        return _safe_name("count_distinct_" + "_".join(columns or ("metric",)))
    return _safe_name(aggregate + "_" + "_".join(columns or ("metric",)))


def _window_extras(expression: exp.Expression, dialect: str) -> dict[str, str]:
    windows = list(expression.find_all(exp.Window))
    if not windows:
        return {}
    window = windows[0]
    spec = window.args.get("window") or window.args.get("spec") or window.args.get("partition_by")
    if isinstance(spec, exp.Expression):
        return {"window": normalize_expression(spec, dialect=dialect, strip_qualifiers=True)}
    if spec:
        return {"window": normalize_expression(str(spec), dialect=dialect)}
    return {"window": "over"}


def _iter_selects(statement: exp.Expression) -> Iterable[exp.Select]:
    seen: set[int] = set()
    if isinstance(statement, exp.Select):
        seen.add(id(statement))
        yield statement
    for select in statement.find_all(exp.Select):
        if id(select) not in seen:
            seen.add(id(select))
            yield select


def extract_candidates(
    statement: exp.Expression,
    *,
    source: str,
    statement_index: int = 0,
    line: int = 1,
    dialect: str = "hive",
    timezone: str | None = None,
    currency: str | None = None,
) -> list[Candidate]:
    """Extract every aggregate projection from one parsed statement."""

    result: list[Candidate] = []
    for select in _iter_selects(statement):
        projections = list(select.expressions)
        for projection in projections:
            if isinstance(projection, exp.Alias):
                expression = projection.this
                alias = projection.alias
            else:
                expression = projection
                alias = None
            if not isinstance(expression, exp.Expression):
                continue
            aggregates = list(expression.find_all(exp.AggFunc))
            if not aggregates and not isinstance(expression, exp.AggFunc):
                continue
            aggregate = _aggregate_kind(expression)
            if aggregate == "unknown":
                continue
            filters = _filters(select, dialect)
            grain, time_column, extras = _time_grain(select, filters)
            extras.update(_window_extras(expression, dialect))
            fingerprint = MetricFingerprint(
                metric=_derive_name(expression, aggregate, alias),
                model=_model_name(select, dialect),
                aggregate=aggregate,
                expression=normalize_expression(expression, dialect=dialect, strip_qualifiers=True),
                filters=filters,
                time_grain=grain,
                time_column=time_column,
                distinct_keys=_distinct_keys(expression),
                joins=_join_names(select, dialect),
                currency=currency,
                timezone=timezone,
                extras=extras,
            )
            fingerprint = normalize_fingerprint(fingerprint, dialect=dialect)
            result.append(
                Candidate(
                    fingerprint=fingerprint,
                    source=source,
                    line=line,
                    statement_index=statement_index,
                )
            )
    return result
