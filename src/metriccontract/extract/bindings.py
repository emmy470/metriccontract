"""Resolve SQL column owners without guessing a database schema."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from sqlglot import Dialect, exp
from sqlglot.optimizer.scope import Scope

from .windows import expand_windows


def source_nodes(select: exp.Select) -> Iterator[exp.Expression]:
    from_clause = select.args.get("from_")
    if from_clause and isinstance(from_clause.this, exp.Expression):
        yield from_clause.this
    for join in select.args.get("joins") or []:
        if isinstance(join, exp.Join) and isinstance(join.this, exp.Expression):
            yield join.this
    yield from select.args.get("laterals") or []


@dataclass(frozen=True)
class _Relation:
    node: exp.Expression
    alias: str
    label: str
    scope: Scope | None


class ColumnBindings:
    def __init__(self, dialect: str) -> None:
        self.dialect = Dialect.get_or_raise(dialect)
        self._relations: dict[int, tuple[_Relation, ...]] = {}

    def identifier_key(self, node: exp.Expression) -> str:
        return self.dialect.normalize_identifier(node.copy()).name

    def resolve_windows(self, expression: exp.Expression, scope: Scope) -> exp.Expression:
        if isinstance(scope.expression, exp.Select):
            return expand_windows(expression, scope.expression, self.identifier_key)
        return expression

    def source_scope(self, scope: Scope, node: exp.Expression) -> Scope | None:
        if isinstance(node, exp.Table):
            if node.db or node.catalog or not isinstance(node.this, exp.Identifier):
                return None
            matches = []
            name = self.identifier_key(node.this)
            for source in scope.cte_sources.values():
                if not isinstance(source, Scope):
                    continue
                cte = source.expression.find_ancestor(exp.CTE)
                alias = cte.args["alias"].this if cte else None
                if isinstance(alias, exp.Identifier) and self.identifier_key(alias) == name:
                    matches.append(source)
            if len(matches) > 1:
                raise ValueError(f"无法确定列归属: CTE {node.name} 不唯一")
            return matches[0] if matches else None
        origin = scope.sources.get(str(node.alias_or_name))
        return origin if isinstance(origin, Scope) else None

    def _sources(self, scope: Scope) -> tuple[_Relation, ...]:
        if id(scope) in self._relations:
            return self._relations[id(scope)]
        select = scope.expression
        if not isinstance(select, exp.Select):
            return ()
        pending: list[tuple[exp.Expression, str, str, Scope | None]] = []
        for position, node in enumerate(source_nodes(select), start=1):
            if node.args.get("joins") or (
                isinstance(node, exp.Subquery) and not isinstance(node.this, exp.Query)
            ):
                raise ValueError("无法确定列归属: 暂不支持括号内的表与 JOIN 组合")
            alias_node = node.args.get("alias")
            alias = alias_node.this if alias_node else node.this
            name = (
                self.identifier_key(alias)
                if isinstance(alias, exp.Identifier)
                else str(node.alias_or_name)
            )
            child = self.source_scope(scope, node)
            label = (
                ".".join(
                    self.dialect.normalize_identifier(part.copy()).sql(self.dialect)
                    for part in node.parts
                )
                if child is None
                and isinstance(node, exp.Table)
                and isinstance(node.this, exp.Identifier)
                else f"@source{position}"
            )
            pending.append((node, name, label, child))
        counts = Counter(label for _, _, label, _ in pending)
        relations = tuple(
            _Relation(node, name, f"{label}#{position}" if counts[label] > 1 else label, child)
            for position, (node, name, label, child) in enumerate(pending, start=1)
        )
        self._relations[id(scope)] = relations
        return relations

    def uses_multiple_sources(self, scope: Scope, active: frozenset[int] = frozenset()) -> bool:
        if id(scope) in active:
            return True
        sources = self._sources(scope)
        return len(sources) > 1 or any(
            source.scope is not None
            and self.uses_multiple_sources(source.scope, active | {id(scope)})
            for source in sources
        )

    def _owner(self, column: exp.Column, scope: Scope) -> _Relation | None:
        sources = self._sources(scope)
        qualifier = column.args.get("table")
        if not isinstance(qualifier, exp.Identifier):
            return sources[0] if len(sources) == 1 else None
        name = self.identifier_key(qualifier)
        matched = []
        for source in sources:
            if source.alias != name:
                continue
            parts = (key for key in ("db", "catalog") if column.args.get(key))
            if all(
                isinstance(source.node, exp.Table)
                and not source.node.alias
                and (part := source.node.args.get(key)) is not None
                and self.identifier_key(column.args[key]) == self.identifier_key(part)
                for key in parts
            ):
                matched.append(source)
        return matched[0] if len(matched) == 1 else None

    @staticmethod
    def _qualified(column: exp.Column, label: str) -> exp.Column:
        return exp.Column(this=column.this.copy(), table=exp.to_identifier(label, quoted=True))

    def join_source(self, node: exp.Expression, scope: Scope) -> tuple[str, Scope] | None:
        for relation in self._sources(scope):
            if relation.node is node and relation.scope is not None:
                return relation.label, relation.scope
        return None

    def join_condition(self, expression: exp.Expression, scope: Scope) -> exp.Expression:
        condition = expression.copy()
        for column in condition.walk(prune=lambda node: isinstance(node, exp.Query)):
            if (
                isinstance(column, exp.Column)
                and column.table
                and (owner := self._owner(column, scope)) is not None
            ):
                replacement = self._qualified(column, owner.label)
                if column is condition:
                    return replacement
                column.replace(replacement)
        return condition

    def _projected_expression(self, column: exp.Column, scope: Scope) -> exp.Expression:
        select = scope.expression
        if not isinstance(select, exp.Select) or scope.outer_columns or column.is_star:
            raise ValueError(f"无法确定列归属: {column.sql(self.dialect)} 的派生列映射不受支持")
        name = self.identifier_key(column.this)
        matches: list[exp.Expression] = []
        stars: list[exp.Expression] = []
        for projection in select.expressions:
            if projection.is_star:
                stars.append(projection)
                continue
            if (
                isinstance(projection, exp.Alias)
                and self.identifier_key(projection.args["alias"]) == name
            ):
                matches.append(projection.this)
            elif (
                isinstance(projection, exp.Column) and self.identifier_key(projection.this) == name
            ):
                matches.append(projection)
        if len(matches) == 1 and not stars:
            return matches[0]
        if not matches and len(stars) == 1:
            star = stars[0]
            wildcard = star.this if isinstance(star, exp.Column) else star
            if isinstance(wildcard, exp.Star) and not any(wildcard.args.values()):
                qualifier = star.args.get("table")
                return exp.Column(
                    this=column.this.copy(),
                    table=qualifier.copy() if qualifier is not None else None,
                )
        raise ValueError(f"无法确定列归属: {column.sql(self.dialect)} 的派生列映射不唯一")

    def bind_expression(
        self,
        expression: exp.Expression,
        scope: Scope,
        *,
        path: str = "",
        active: frozenset[int] = frozenset(),
        resolve_windows: bool = True,
    ) -> exp.Expression:
        resolved = self.resolve_windows(expression, scope) if resolve_windows else expression
        if id(scope) in active or resolved.find(exp.Query):
            raise ValueError("无法确定列归属: 暂不支持递归来源或表达式内子查询")

        def bind(node: exp.Expression) -> exp.Expression:
            if not isinstance(node, exp.Column):
                return node
            owner = self._owner(node, scope)
            if owner is None:
                raise ValueError(f"无法确定列归属: {node.sql(self.dialect)}，请使用明确的表限定符")
            if owner.node.alias_column_names:
                raise ValueError(f"无法确定列归属: {node.sql(self.dialect)} 使用了数据源列别名列表")
            if owner.scope is None:
                if not isinstance(owner.node, exp.Table) or not isinstance(
                    owner.node.this, exp.Identifier
                ):
                    raise ValueError(f"无法确定列归属: {node.sql(self.dialect)} 的数据源不受支持")
                return self._qualified(node, path + owner.label)
            inner = self._projected_expression(node, owner.scope)
            prefix = path + (f"{owner.label}/" if len(self._sources(scope)) > 1 else "")
            bound = self.bind_expression(
                inner,
                owner.scope,
                path=prefix,
                active=active | {id(scope)},
                resolve_windows=resolve_windows,
            )
            return bound if isinstance(bound, (exp.Column, exp.Literal)) else exp.Paren(this=bound)

        return resolved.transform(bind)
