"""Recognize metric implementations in parsed SQL."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import cast

from sqlglot import exp
from sqlglot.optimizer.scope import Scope, build_scope

from ..models import (
    COLUMN_SOURCES_KEY,
    GROUP_BY_KEY,
    JOIN_ORDER_KEY,
    JOIN_REPEATS_KEY,
    QUALIFY_KEY,
    SELECT_DISTINCT_KEY,
    WINDOW_SPECS_KEY,
    Candidate,
    MetricFingerprint,
)
from .bindings import ColumnBindings, source_nodes
from .normalizer import (
    column_names,
    identifier_name,
    infer_grain_from_expression,
    infer_rolling_window,
    infer_time_column_from_predicates,
    normalize_expression,
    normalize_fingerprint,
    normalize_join_text,
    normalize_predicate,
    split_conjunction,
)
from .sqlglot_adapter import NATIVE_DIALECTS
from .subqueries import source_row_extras
from .windows import expression_windows, window_specs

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
    if isinstance(node, exp.Subquery) and isinstance(node.this, exp.Select):
        return _model_name(node.this, dialect)
    return normalize_expression(node, dialect=dialect, strip_qualifiers=False).lower()


def _model_name(select: exp.Select, dialect: str) -> str:
    from_clause = select.args.get("from_")
    if not from_clause:
        return ""
    return _table_name(from_clause.this, dialect)


def _join_names(
    select: exp.Select,
    dialect: str,
    *,
    scope: Scope | None = None,
    bindings: ColumnBindings | None = None,
) -> tuple[str, ...]:
    return tuple(_join_signatures(select, dialect, scope=scope, bindings=bindings))


def _join_signatures(
    select: exp.Select,
    dialect: str,
    *,
    scope: Scope | None = None,
    bindings: ColumnBindings | None = None,
) -> list[str]:
    result: list[str] = []
    for join in select.args.get("joins") or []:
        if not isinstance(join, exp.Join):
            continue
        derived = bindings.join_source(join.this, scope) if scope and bindings else None
        table = _table_name(join.this, dialect)
        if derived is not None and bindings is not None:
            label, source_scope = derived
            source_select = source_scope.expression
            if isinstance(source_select, exp.Select):
                model = _resolve_model(source_select, source_scope, dialect, bindings, set())
                table = f"{label}({model})" if model else label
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
            if scope and bindings:
                on = bindings.join_condition(on, scope)
            result.append(
                f"{label} ON {normalize_expression(on, dialect=dialect, strip_qualifiers=False)}"
            )
            continue
        using = join.args.get("using")
        if using:
            columns = sorted(
                identifier_name(item, dialect) for item in using if isinstance(item, exp.Expression)
            )
            result.append(f"{label} USING ({', '.join(columns)})")
        else:
            result.append(label)
    return result


def _join_order(
    select: exp.Select, dialect: str, *, scope: Scope, bindings: ColumnBindings
) -> list[str] | None:
    """Record source order only when join order can change the result rows."""

    joins = [join for join in select.args.get("joins") or [] if isinstance(join, exp.Join)]
    if not joins:
        return None
    sides = [str(join.args.get("side") or "").lower() for join in joins]
    if not any(side in {"left", "right", "full"} for side in sides):
        return None
    ordered: list[str] = []
    from_clause = select.args.get("from_")
    from_node = (
        from_clause.this if from_clause and isinstance(from_clause.this, exp.Expression) else None
    )
    if from_node is not None:
        ordered.append("FROM " + _table_name(from_node, dialect))
    ordered.extend(
        normalize_join_text(item, dialect=dialect)
        for item in _join_signatures(select, dialect, scope=scope, bindings=bindings)
    )
    return ordered


def _join_repeats(
    select: exp.Select, dialect: str, *, scope: Scope, bindings: ColumnBindings
) -> dict[str, int] | None:
    """Count identical join signatures so repeated cross joins are not collapsed."""

    counts: dict[str, int] = {}
    for signature in _join_signatures(select, dialect, scope=scope, bindings=bindings):
        key = normalize_join_text(signature, dialect=dialect)
        counts[key] = counts.get(key, 0) + 1
    repeats = {key: value for key, value in sorted(counts.items()) if value > 1}
    return repeats or None


def _select_distinct(select: exp.Select, dialect: str) -> str:
    distinct = select.args.get("distinct")
    if distinct is None:
        return ""
    if not isinstance(distinct, exp.Distinct) or any(
        value is not None for value in distinct.args.values()
    ):
        raise ValueError("暂不支持顶层 SELECT DISTINCT ON 或其他复杂去重的口径判定")
    return "DISTINCT"


def _qualify(select: exp.Select, dialect: str) -> str:
    qualify = select.args.get("qualify")
    if qualify is None or not isinstance(qualify.this, exp.Expression):
        return ""
    return normalize_expression(qualify.this, dialect=dialect, strip_qualifiers=True)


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
    legacy_joins: frozenset[str]
    model: str
    source_windows: bool = False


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


def _direct_source_scopes(
    select: exp.Select, scope: Scope, bindings: ColumnBindings
) -> list[Scope]:
    result: list[Scope] = []
    seen: set[int] = set()
    for node in source_nodes(select):
        source = bindings.source_scope(scope, node)
        if source is not None and id(source) not in seen:
            seen.add(id(source))
            result.append(source)
    return result


def _resolve_model(
    select: exp.Select,
    scope: Scope,
    dialect: str,
    bindings: ColumnBindings,
    seen: set[int],
) -> str:
    if id(scope) in seen:
        return ""
    seen.add(id(scope))
    from_clause = select.args.get("from_")
    if not from_clause or not isinstance(from_clause.this, exp.Expression):
        return ""
    node = from_clause.this
    source = bindings.source_scope(scope, node)
    if source is not None and isinstance(source.expression, exp.Select):
        return _resolve_model(source.expression, source, dialect, bindings, seen)
    if isinstance(node, exp.Table):
        return _table_name(node, dialect)
    if isinstance(node, exp.Subquery) and isinstance(node.this, exp.Select):
        return _model_name(node.this, dialect)
    return ""


def _collect_scope_context(
    scope: Scope, dialect: str, bindings: ColumnBindings, seen: set[int]
) -> _ScopeContext:
    if id(scope) in seen:
        return _ScopeContext(frozenset(), frozenset(), frozenset(), "")
    seen.add(id(scope))
    select = scope.expression
    if not isinstance(select, exp.Select):
        raise ValueError("暂不支持 UNION/非 SELECT 数据源的口径语义穿透")
    filters = set(_filters(select, dialect))
    legacy_joins = set(_join_names(select, dialect))
    joins = set(_join_names(select, dialect, scope=scope, bindings=bindings))
    model = _resolve_model(select, scope, dialect, bindings, set())
    source_windows = False
    for source_scope in _direct_source_scopes(select, scope, bindings):
        child = _collect_scope_context(source_scope, dialect, bindings, seen)
        filters.update(child.filters)
        joins.update(child.joins)
        legacy_joins.update(child.legacy_joins)
        source_windows |= child.source_windows or any(
            next(expression_windows(projection), None) is not None
            for projection in source_scope.expression.expressions
        )
        if not model:
            model = child.model
    return _ScopeContext(
        frozenset(filters), frozenset(joins), frozenset(legacy_joins), model, source_windows
    )


def _collect_query_shape(
    scope: Scope,
    dialect: str,
    bindings: ColumnBindings,
    active: frozenset[int],
    *,
    path: str = "",
    top_level: bool = True,
) -> dict[str, dict[str, object]]:
    """Collect join order, repeated relations, top-level DISTINCT and QUALIFY semantics."""

    if id(scope) in active:
        raise ValueError("无法确定递归来源的查询结构")
    if not isinstance(scope.expression, exp.Select):
        raise ValueError("暂不支持 UNION/非 SELECT 数据源的口径语义穿透")
    active = active | {id(scope)}
    select = scope.expression
    key = path or "top"
    shape: dict[str, dict[str, object]] = {
        JOIN_ORDER_KEY: {},
        JOIN_REPEATS_KEY: {},
        SELECT_DISTINCT_KEY: {},
        QUALIFY_KEY: {},
    }
    join_order = _join_order(select, dialect, scope=scope, bindings=bindings)
    if join_order is not None:
        shape[JOIN_ORDER_KEY][key] = join_order
    repeats = _join_repeats(select, dialect, scope=scope, bindings=bindings)
    if repeats:
        shape[JOIN_REPEATS_KEY][key] = repeats
    if top_level:
        select_distinct = _select_distinct(select, dialect)
        if select_distinct:
            shape[SELECT_DISTINCT_KEY][key] = select_distinct
    qualify = _qualify(select, dialect)
    if qualify:
        shape[QUALIFY_KEY][key] = qualify
    for position, node in enumerate(source_nodes(select), start=1):
        source_scope = bindings.source_scope(scope, node)
        if source_scope is None:
            continue
        child_path = f"{path}.{position}" if path else str(position)
        child = _collect_query_shape(
            source_scope,
            dialect,
            bindings,
            active,
            path=child_path,
            top_level=False,
        )
        for key, values in child.items():
            shape.setdefault(key, {}).update(values)
    return shape


def _resolve_group_alias(
    node: exp.Expression, scope: Scope, bindings: ColumnBindings
) -> exp.Expression:
    if not isinstance(node, exp.Column) or node.table:
        return node
    if not isinstance(scope.expression, exp.Select):
        return node
    name = str(node.name).lower()
    matches: dict[str, exp.Expression] = {}
    for source in _direct_source_scopes(scope.expression, scope, bindings):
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


def _group_expressions(
    select: exp.Select, dialect: str, bindings: ColumnBindings
) -> Iterable[tuple[exp.Expression, str | None]]:
    group = select.args.get("group")
    if not group:
        return
    aliases: dict[str, list[exp.Expression]] = defaultdict(list)
    if dialect in {"mysql", "postgres"}:
        for projection in select.expressions:
            if isinstance(projection, exp.Alias):
                aliases[bindings.identifier_key(projection.args["alias"])].append(projection.this)
    for node in group.expressions:
        if isinstance(node, exp.Literal) and node.is_number:
            try:
                index = int(str(node.this)) - 1
            except ValueError:
                yield node, None
                continue
            if 0 <= index < len(select.expressions):
                projection = select.expressions[index]
                yield projection.this if isinstance(projection, exp.Alias) else projection, None
                continue
        if isinstance(node, exp.Alias):
            yield node.this, None
        elif isinstance(node, exp.Column) and not node.table:
            name = bindings.identifier_key(node.this)
            matches = aliases.get(name, [])
            if len(matches) > 1:
                raise ValueError(f"无法确定 GROUP BY 维度: 输出别名 {name} 不唯一")
            yield (matches[0], name) if matches else (node, None)
        else:
            yield node, None


def _time_grain(
    select: exp.Select,
    filters: tuple[str, ...],
    dialect: str,
    *,
    scope: Scope,
    bindings: ColumnBindings,
) -> tuple[str, str | None, dict[str, str]]:
    extras: dict[str, str] = {}
    grain = "none"
    time_column: str | None = None
    buckets: list[tuple[str, str, str | None]] = []
    for node, _ in _group_expressions(select, dialect, bindings):
        node = _resolve_group_alias(node, scope, bindings)
        candidate_grain, candidate_column = infer_grain_from_expression(node, dialect=dialect)
        if candidate_grain:
            buckets.append(
                (normalize_expression(node, dialect=dialect), candidate_grain, candidate_column)
            )
    if buckets:
        bucket, grain, time_column = min(
            buckets, key=lambda item: (item[0], item[1], item[2] or "")
        )
        if dialect in NATIVE_DIALECTS:
            extras["time_bucket"] = bucket

    rolling = infer_rolling_window(filters, dialect=dialect)
    if rolling:
        if grain == "none":
            grain = rolling
        else:
            extras["rolling_window"] = rolling
    if time_column is None:
        time_column = infer_time_column_from_predicates(filters, dialect=dialect)
    return grain, time_column, extras


def _ordinary_group_by(
    select: exp.Select, dialect: str, scope: Scope, bindings: ColumnBindings
) -> str:
    group = select.args.get("group")
    if not isinstance(group, exp.Group):
        return "[]"
    if any(
        name != "expressions" and value is not None for name, value in group.args.items()
    ) or group.find(exp.GroupingSets, exp.Rollup, exp.Cube):
        raise ValueError("暂不支持复杂 GROUP BY 的维度判定（ALL、ROLLUP、CUBE 或 GROUPING SETS）")
    keys = set()
    for node, alias in _group_expressions(select, dialect, bindings):
        bound = bindings.bind_expression(node, scope)
        key = normalize_expression(bound, dialect=dialect, strip_qualifiers=False)
        keys.add(f"{alias} => {key}" if alias is not None else key)
    return json.dumps(sorted(keys), ensure_ascii=False, separators=(",", ":"))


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


def _qualified_measure(expression: exp.Expression, dialect: str) -> str:
    if expression.find(exp.Column):
        return normalize_expression(expression, dialect=dialect, strip_qualifiers=False)
    return ""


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
    bindings = ColumnBindings(dialect)
    for select in _iter_selects(statement):
        projections = list(_aggregate_projections(select))
        if not projections:
            continue
        scope = scopes.get(id(select))
        if scope is None:
            raise ValueError("无法确定指标查询的 SQL 作用域")
        context = _collect_scope_context(scope, dialect, bindings, set())
        filters = tuple(sorted(context.filters))
        joins = tuple(sorted(context.joins))
        legacy_joins = tuple(
            sorted({normalize_join_text(item, dialect=dialect) for item in context.legacy_joins})
        )
        model = context.model or _model_name(select, dialect)
        has_multiple_sources = bindings.uses_multiple_sources(scope)
        group_by = _ordinary_group_by(select, dialect, scope, bindings)
        grain, time_column, query_extras = _time_grain(
            select, filters, dialect, scope=scope, bindings=bindings
        )
        query_extras.update(_query_slice(select, dialect))
        query_extras.update(source_row_extras(scope, bindings, dialect))
        shape = _collect_query_shape(scope, dialect, bindings, frozenset())
        query_extras.update(
            {
                key: json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                for key, values in shape.items()
            }
        )
        for expression, alias, aggregate in projections:
            extras = {**query_extras, GROUP_BY_KEY: group_by, COLUMN_SOURCES_KEY: ""}
            resolved = bindings.resolve_windows(expression, scope)
            qualify = (
                has_multiple_sources
                or context.source_windows
                or next(expression_windows(resolved), None) is not None
            )
            bound = bindings.bind_expression(resolved, scope) if qualify else resolved
            if has_multiple_sources:
                extras[COLUMN_SOURCES_KEY] = _qualified_measure(bound, dialect)
            extras[WINDOW_SPECS_KEY] = window_specs(bound, dialect)
            extras.update(_window_extras(resolved, dialect))
            fingerprint = MetricFingerprint(
                metric=_derive_name(expression, aggregate, alias),
                model=model,
                aggregate=aggregate,
                expression=normalize_expression(resolved, dialect=dialect, strip_qualifiers=True),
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
            legacy_window = None
            if resolved is not expression or (has_multiple_sources and context.source_windows):
                legacy_extras = {
                    key: value for key, value in extras.items() if not key.startswith("window.")
                }
                legacy_extras.update(_window_extras(expression, dialect))
                if has_multiple_sources:
                    legacy_bound = bindings.bind_expression(
                        expression, scope, resolve_windows=False
                    )
                    legacy_extras[COLUMN_SOURCES_KEY] = _qualified_measure(legacy_bound, dialect)
                legacy_window = normalize_fingerprint(
                    fingerprint.model_copy(
                        update={
                            "expression": normalize_expression(expression, dialect=dialect),
                            "extras": legacy_extras,
                        }
                    ),
                    dialect=dialect,
                )
            result.append(
                Candidate(
                    fingerprint=fingerprint,
                    source=source,
                    line=line,
                    statement_index=statement_index,
                    legacy_joins=legacy_joins if fingerprint.joins != legacy_joins else None,
                    legacy_window=legacy_window,
                )
            )
    return result
