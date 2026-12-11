"""Fingerprint row selection in FROM and JOIN dependencies."""

from __future__ import annotations

import json

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from ..models import SOURCE_DISTINCT_KEY, SOURCE_SLICE_KEY
from .bindings import ColumnBindings, source_nodes
from .normalizer import normalize_expression

_Slice = dict[str, str | bool | list[str]]
_SourceEffects = tuple[dict[str, list[str]], dict[str, _Slice]]


def _bound_sql(node: exp.Expression, scope: Scope, bindings: ColumnBindings, dialect: str) -> str:
    bound = bindings.bind_expression(node, scope)
    return normalize_expression(bound, dialect=dialect, strip_qualifiers=False)


def _projection_value(node: exp.Expression) -> exp.Expression:
    return node.this if isinstance(node, exp.Alias) else node


def _distinct_keys(
    select: exp.Select, scope: Scope, bindings: ColumnBindings, dialect: str
) -> list[str] | None:
    distinct = select.args.get("distinct")
    if distinct is None:
        return None
    if not isinstance(distinct, exp.Distinct) or any(distinct.args.values()):
        raise ValueError("暂不支持下层查询的 DISTINCT ON 或其他复杂去重")
    keys = set()
    for projection in select.expressions:
        node = _projection_value(projection)
        if node.is_star:
            wildcard = node.this if isinstance(node, exp.Column) else node
            if not isinstance(wildcard, exp.Star) or any(wildcard.args.values()):
                raise ValueError("无法确定下层 DISTINCT 的通配字段，请显式列出投影")
            if isinstance(node, exp.Star) and any(
                bindings.source_scope(scope, source) is not None for source in source_nodes(select)
            ):
                raise ValueError("无法确定下层 DISTINCT 的派生通配字段，请显式列出投影")
        keys.add(_bound_sql(node, scope, bindings, dialect))
    return sorted(keys)


def _order_value(
    node: exp.Expression, select: exp.Select, bindings: ColumnBindings
) -> exp.Expression:
    if isinstance(node, exp.Literal) and node.is_int:
        position = int(node.this)
        if not 1 <= position <= len(select.expressions) or any(
            projection.is_star for projection in select.expressions[:position]
        ):
            raise ValueError("无法确定下层查询的排序序号，请显式指定 ORDER BY 表达式")
        return _projection_value(select.expressions[position - 1])
    if isinstance(node, exp.Column) and not node.table:
        name = bindings.identifier_key(node.this)
        matches = []
        for projection in select.expressions:
            if isinstance(projection, (exp.Alias, exp.Column)):
                output = (
                    projection.args["alias"]
                    if isinstance(projection, exp.Alias)
                    else projection.this
                )
                if bindings.identifier_key(output) == name:
                    matches.append(_projection_value(projection))
        if len(matches) > 1:
            raise ValueError(f"无法确定下层查询的排序字段: 输出名 {name} 不唯一")
        if matches:
            return matches[0]
    return node


def _order_keys(
    select: exp.Select, scope: Scope, bindings: ColumnBindings, dialect: str
) -> list[str]:
    order = select.args.get("order")
    if order is None:
        return []
    if not isinstance(order, exp.Order) or order.args.get("siblings") or order.this:
        raise ValueError("暂不支持下层截行的复杂 ORDER BY")
    keys = []
    for item in order.expressions:
        if (
            not isinstance(item, exp.Ordered)
            or item.args.get("with_fill")
            or (isinstance(item.this, exp.Var) and item.this.name.upper() == "ALL")
        ):
            raise ValueError("暂不支持下层截行的复杂 ORDER BY")
        value = _bound_sql(_order_value(item.this, select, bindings), scope, bindings, dialect)
        direction = "DESC" if item.args.get("desc") else "ASC"
        nulls = "FIRST" if item.args.get("nulls_first") else "LAST"
        keys.append(f"{value} {direction} NULLS {nulls}")
    return keys


def _row_slice(select: exp.Select, scope: Scope, bindings: ColumnBindings, dialect: str) -> _Slice:
    limit, offset = select.args.get("limit"), select.args.get("offset")
    if select.args.get("limit_by"):
        raise ValueError("暂不支持下层查询的 LIMIT BY")
    if limit is None and offset is None:
        return {}
    if any(select.args.get(key) for key in ("sort", "cluster", "distribute")):
        raise ValueError("暂不支持与 SORT BY、CLUSTER BY 或 DISTRIBUTE BY 组合的下层截行")
    result: _Slice = {}
    if limit is not None:
        if isinstance(limit, exp.Limit) and not limit.this and not limit.args.get("offset"):
            if limit.expressions:
                raise ValueError("暂不支持下层查询的 LIMIT BY")
            count = limit.expression
        elif isinstance(limit, exp.Fetch):
            count = limit.args.get("count") or exp.Literal.number(1)
        else:
            raise ValueError("无法确定下层查询的 LIMIT/TOP/FETCH")
        if not isinstance(count, exp.Expression) or count.find(exp.Query):
            raise ValueError("无法确定下层查询的截行数量")
        if not (
            dialect == "postgres" and isinstance(count, exp.Var) and count.name.upper() == "ALL"
        ):
            result["limit"] = normalize_expression(count, dialect=dialect, strip_qualifiers=False)
        options = limit.args.get("limit_options")
        if options:
            for key in ("percent", "with_ties"):
                if options.args.get(key):
                    result[key] = True
    if offset is not None:
        if not isinstance(offset, exp.Offset) or offset.this or offset.expressions:
            raise ValueError("无法确定下层查询的 OFFSET")
        count = offset.expression
        if not isinstance(count, exp.Expression) or count.find(exp.Query):
            raise ValueError("无法确定下层查询的偏移数量")
        value = normalize_expression(count, dialect=dialect, strip_qualifiers=False)
        if value != "0":
            result["offset"] = value
    if result:
        if order := _order_keys(select, scope, bindings, dialect):
            result["order"] = order
        for key in ("where", "having"):
            predicate = select.args.get(key)
            if predicate is not None:
                result[key] = _bound_sql(predicate.this, scope, bindings, dialect)
    return result


def source_row_extras(scope: Scope, bindings: ColumnBindings, dialect: str) -> dict[str, str]:
    cache: dict[int, _SourceEffects] = {}

    def visit(parent: Scope, active: frozenset[int]) -> _SourceEffects:
        if id(parent) in active or not isinstance(parent.expression, exp.Select):
            raise ValueError("无法确定递归或非 SELECT 来源的下层去重和截行")
        if id(parent) in cache:
            return cache[id(parent)]
        distinct: dict[str, list[str]] = {}
        sliced: dict[str, _Slice] = {}
        for position, node in enumerate(source_nodes(parent.expression), start=1):
            child = bindings.source_scope(parent, node)
            if child is None:
                continue
            select = child.expression
            if not isinstance(select, exp.Select):
                raise ValueError("无法确定非 SELECT 来源的下层去重和截行")
            wrapper = select.parent
            while isinstance(wrapper, exp.Subquery):
                if wrapper.args.get("limit") or wrapper.args.get("offset"):
                    raise ValueError("暂不支持括号外再截行的下层查询")
                wrapper = wrapper.parent
            path = str(position)
            keys = _distinct_keys(select, child, bindings, dialect)
            if keys is not None:
                distinct[path] = keys
            if row_slice := _row_slice(select, child, bindings, dialect):
                sliced[path] = row_slice
            inner_distinct, inner_sliced = visit(child, active | {id(parent)})
            distinct.update((f"{path}.{key}", value) for key, value in inner_distinct.items())
            sliced.update((f"{path}.{key}", value) for key, value in inner_sliced.items())
        cache[id(parent)] = distinct, sliced
        return distinct, sliced

    distinct, sliced = visit(scope, frozenset())
    return {
        key: json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for key, value in ((SOURCE_DISTINCT_KEY, distinct), (SOURCE_SLICE_KEY, sliced))
    }
