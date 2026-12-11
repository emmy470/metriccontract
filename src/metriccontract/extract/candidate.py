"""Recognize metric implementations in parsed SQL."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import cast

from sqlglot import exp
from sqlglot.optimizer.scope import Scope, build_scope

from ..models import Candidate, MetricFingerprint
from .normalizer import (
    column_names,
    identifier_name,
    infer_grain_from_expression,
    infer_rolling_window,
    infer_time_column_from_predicates,
    normalize_expression,
    normalize_fingerprint,
    normalize_predicate,
    split_conjunction,
)
from .sqlglot_adapter import NATIVE_DIALECTS

_ALIAS_SAFE_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def _safe_name(value: str) -> str:
    name = _ALIAS_SAFE_RE.sub("_", value.strip()).strip("_").lower()
    return name or "metric"


def _table_name(node: exp.Expression | None, dialect: str) -> str:
    if node is None:
        return ""
    if isinstance(node, exp.Table):
        if dialect in NATIVE_DIALECTS:
            return ".".join(identifier_name(part, dialect) for part in node.parts)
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
                identifier_name(item, dialect) for item in using if isinstance(item, exp.Expression)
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


@dataclass(frozen=True)
class _ScopeContext:
    filters: frozenset[str]
    joins: frozenset[str]
    model: str


def _scope_index(statement: exp.Expression) -> dict[int, Scope]:
    if not isinstance(statement, (exp.Select, exp.Subquery, exp.Create, exp.Insert)):
        return {}
    try:
        root = build_scope(statement)
    except Exception as exc:
        raise ValueError(f"无法解析 SQL 作用域: {exc}") from exc
    if root is None:
        return {}
    return {id(scope.expression): scope for scope in root.traverse()}


def _direct_source_scopes(select: exp.Select, scope: Scope) -> list[Scope]:
    result: list[Scope] = []
    seen: set[int] = set()
    nodes: list[exp.Expression] = []
    from_clause = select.args.get("from_")
    if from_clause and isinstance(from_clause.this, exp.Expression):
        nodes.append(from_clause.this)
    for join in select.args.get("joins") or []:
        if isinstance(join, exp.Join) and isinstance(join.this, exp.Expression):
            nodes.append(join.this)
    for node in nodes:
        source = _scope_source(scope, str(node.alias_or_name))
        if isinstance(source, Scope) and id(source) not in seen:
            seen.add(id(source))
            result.append(source)
    return result


def _scope_source(scope: Scope, alias: str) -> Scope | exp.Expression | None:
    selected = scope.selected_sources.get(alias) or scope.selected_sources.get(alias.lower())
    if selected is not None:
        return selected[1]
    return scope.sources.get(alias) or scope.sources.get(alias.lower())


def _resolve_model(
    select: exp.Select,
    scope: Scope,
    dialect: str,
    seen: set[int],
) -> str:
    if id(scope) in seen:
        return ""
    seen.add(id(scope))
    from_clause = select.args.get("from_")
    if not from_clause or not isinstance(from_clause.this, exp.Expression):
        return ""
    node = from_clause.this
    source = _scope_source(scope, str(node.alias_or_name))
    if isinstance(source, Scope) and isinstance(source.expression, exp.Select):
        return _resolve_model(source.expression, source, dialect, seen)
    if isinstance(node, exp.Table):
        return _table_name(node, dialect)
    if isinstance(node, exp.Subquery) and isinstance(node.this, exp.Select):
        return _model_name(node.this, dialect)
    return ""


def _collect_scope_context(scope: Scope, dialect: str, seen: set[int]) -> _ScopeContext:
    if id(scope) in seen:
        return _ScopeContext(frozenset(), frozenset(), "")
    seen.add(id(scope))
    select = scope.expression
    if not isinstance(select, exp.Select):
        raise ValueError("暂不支持 UNION/非 SELECT 数据源的口径语义穿透")
    filters = set(_filters(select, dialect))
    joins = set(_join_names(select, dialect))
    model = _resolve_model(select, scope, dialect, set())
    for source_scope in _direct_source_scopes(select, scope):
        child = _collect_scope_context(source_scope, dialect, seen)
        filters.update(child.filters)
        joins.update(child.joins)
        if not model:
            model = child.model
    return _ScopeContext(frozenset(filters), frozenset(joins), model)


def _resolve_group_alias(node: exp.Expression, scope: Scope | None) -> exp.Expression:
    if scope is None or not isinstance(node, exp.Column) or node.table:
        return node
    if not isinstance(scope.expression, exp.Select):
        return node
    name = str(node.name).lower()
    matches: dict[str, exp.Expression] = {}
    for source in _direct_source_scopes(scope.expression, scope):
        inner = source.expression
        if not isinstance(inner, exp.Select):
            continue
        for projection in inner.expressions:
            if not isinstance(projection, exp.Alias) or projection.alias.lower() != name:
                continue
            matches.setdefault(projection.this.sql(dialect="hive"), projection.this)
    if len(matches) == 1:
        return next(iter(matches.values()))
    return node


def _group_expressions(select: exp.Select, dialect: str) -> list[exp.Expression]:
    group = select.args.get("group")
    if not group:
        return []
    result: list[exp.Expression] = []
    aliases = (
        {
            identifier_name(projection.args["alias"], dialect): projection.this
            for projection in select.expressions
            if isinstance(projection, exp.Alias)
        }
        if dialect in {"mysql", "postgres"}
        else {}
    )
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
        elif isinstance(node, exp.Column) and not node.table:
            result.append(aliases.get(identifier_name(node.this, dialect), node))
        else:
            result.append(node)
    return result


def _time_grain(
    select: exp.Select,
    filters: tuple[str, ...],
    dialect: str,
    *,
    scope: Scope | None = None,
) -> tuple[str, str | None, dict[str, str]]:
    extras: dict[str, str] = {}
    grain = "none"
    time_column: str | None = None
    for node in _group_expressions(select, dialect):
        node = _resolve_group_alias(node, scope)
        candidate_grain, candidate_column = infer_grain_from_expression(node, dialect=dialect)
        if candidate_grain:
            grain = candidate_grain
            time_column = candidate_column
            if dialect in NATIVE_DIALECTS:
                extras["time_bucket"] = normalize_expression(node, dialect=dialect)
            break

    rolling = infer_rolling_window(filters, dialect=dialect)
    if rolling:
        if grain == "none":
            grain = rolling
        else:
            extras["rolling_window"] = rolling
    if time_column is None:
        time_column = infer_time_column_from_predicates(filters, dialect=dialect)
    return grain, time_column, extras


def _distinct_keys(node: exp.Expression, dialect: str) -> tuple[str, ...]:
    result: set[str] = set()
    for distinct in node.find_all(exp.Distinct):
        for column in distinct.find_all(exp.Column):
            result.add(identifier_name(column.this, dialect))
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
    windows: list[exp.Window] = []
    seen: set[int] = set()
    for window in expression.find_all(exp.Window):
        if id(window) in seen:
            continue
        seen.add(id(window))
        windows.append(window)
    if not windows:
        return {}
    result: dict[str, str] = {}
    for index, window in enumerate(windows, start=1):
        prefix = f"window.{index}"
        partition = [
            normalize_expression(item, dialect=dialect, strip_qualifiers=True)
            for item in window.args.get("partition_by") or []
            if isinstance(item, exp.Expression)
        ]
        if partition:
            result[f"{prefix}.partition_by"] = ", ".join(sorted(partition))

        order = window.args.get("order")
        if isinstance(order, exp.Order):
            ordered: list[str] = []
            for item in order.expressions:
                if not isinstance(item, exp.Ordered):
                    continue
                direction = "DESC" if item.args.get("desc") else "ASC"
                ordered.append(
                    f"{normalize_expression(item.this, dialect=dialect, strip_qualifiers=True)} "
                    f"{direction}"
                )
            if ordered:
                result[f"{prefix}.order_by"] = ", ".join(ordered)

        spec = window.args.get("spec")
        if isinstance(spec, exp.Expression):
            result[f"{prefix}.frame"] = normalize_expression(
                spec, dialect=dialect, strip_qualifiers=True
            )
        else:
            result[f"{prefix}.frame"] = "DEFAULT"
    return result


def _iter_selects(statement: exp.Expression) -> Iterable[exp.Select]:
    seen: set[int] = set()
    if isinstance(statement, exp.Select):
        seen.add(id(statement))
        yield statement
    for select in statement.find_all(exp.Select):
        if id(select) not in seen:
            seen.add(id(select))
            yield select


def _aggregate_projections(select: exp.Select) -> Iterable[tuple[exp.Expression, str | None, str]]:
    for projection in select.expressions:
        if isinstance(projection, exp.Alias):
            expression = projection.this
            alias = projection.alias
        else:
            expression = projection
            alias = None
        if not isinstance(expression, exp.Expression):
            continue
        aggregate = _aggregate_kind(expression)
        if aggregate != "unknown":
            yield expression, alias, aggregate


def _query_slice(select: exp.Select, dialect: str) -> dict[str, str]:
    if dialect not in NATIVE_DIALECTS or not (
        select.args.get("limit") or select.args.get("offset")
    ):
        return {}
    return {
        f"query.{key}": normalize_expression(select.args[key], dialect=dialect)
        for key in ("limit", "offset", "order")
        if isinstance(select.args.get(key), exp.Expression)
    }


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

    query = statement.expression if isinstance(statement, (exp.Create, exp.Insert)) else statement
    while isinstance(query, exp.Subquery):
        query = query.this
    if isinstance(query, exp.SetOperation) and query.find(exp.AggFunc):
        raise ValueError("暂不支持 UNION/INTERSECT/EXCEPT 结果集的聚合口径判定")
    result: list[Candidate] = []
    scopes = _scope_index(statement)
    for select in _iter_selects(statement):
        projections = list(_aggregate_projections(select))
        if not projections:
            continue
        scope = scopes.get(id(select))
        if scope is not None:
            context = _collect_scope_context(scope, dialect, set())
            filters = tuple(sorted(context.filters))
            joins = tuple(sorted(context.joins))
            model = context.model or _model_name(select, dialect)
        else:
            filters = _filters(select, dialect)
            joins = _join_names(select, dialect)
            model = _model_name(select, dialect)
        for expression, alias, aggregate in projections:
            grain, time_column, extras = _time_grain(select, filters, dialect, scope=scope)
            extras.update(_window_extras(expression, dialect))
            extras.update(_query_slice(select, dialect))
            fingerprint = MetricFingerprint(
                metric=_derive_name(expression, aggregate, alias),
                model=model,
                aggregate=aggregate,
                expression=normalize_expression(expression, dialect=dialect, strip_qualifiers=True),
                filters=filters,
                time_grain=grain,
                time_column=time_column,
                distinct_keys=_distinct_keys(expression, dialect),
                joins=joins,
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
