"""Resolve referenced WINDOW definitions within one SELECT."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterator

from sqlglot import exp

from .normalizer import normalize_expression


def expression_windows(expression: exp.Expression) -> Iterator[exp.Window]:
    for node in expression.walk(prune=lambda item: isinstance(item, exp.Query)):
        if isinstance(node, exp.Window):
            yield node


def expand_windows(
    expression: exp.Expression,
    select: exp.Select,
    identifier_key: Callable[[exp.Expression], str],
) -> exp.Expression:
    if not any(window.args.get("alias") for window in expression_windows(expression)):
        return expression
    definitions: dict[str, list[exp.Window]] = defaultdict(list)
    for window in select.args.get("windows") or []:
        if isinstance(window, exp.Window) and isinstance(window.this, exp.Identifier):
            definitions[identifier_key(window.this)].append(window)
    cache: dict[str, exp.Window] = {}

    def resolve(name: str, active: frozenset[str]) -> exp.Window:
        if name in active:
            raise ValueError(f"命名窗口 {name} 存在循环引用")
        if name not in definitions:
            raise ValueError(f"当前 SELECT 内找不到命名窗口 {name}")
        if len(definitions[name]) != 1:
            raise ValueError(f"当前 SELECT 内的命名窗口 {name} 不唯一")
        if name not in cache:
            cache[name] = expand(definitions[name][0], active | {name})
        return cache[name]

    def expand(window: exp.Window, active: frozenset[str]) -> exp.Window:
        reference = window.args.get("alias")
        if reference is None:
            return window
        if not isinstance(reference, exp.Identifier):
            raise ValueError("无法确定命名窗口的引用")
        name = identifier_key(reference)
        inherited = resolve(name, active)
        if inherited.args.get("spec") and (
            isinstance(window.this, exp.Identifier) or "partition_by" in window.args
        ):
            raise ValueError(f"无法从已有窗口框架的命名窗口 {name} 继承")
        result = window.copy()
        for key in ("partition_by", "order", "spec"):
            previous = inherited.args.get(key)
            if not previous:
                continue
            if window.args.get(key):
                raise ValueError(f"命名窗口 {name} 的 {key} 被重复定义")
            result.set(
                key,
                [item.copy() for item in previous]
                if isinstance(previous, list)
                else previous.copy(),
            )
        result.set("alias", None)
        return result

    resolved = expression.copy()
    for window in reversed(list(expression_windows(resolved))):
        expanded = expand(window, frozenset())
        if expanded is window:
            continue
        if window is resolved:
            return expanded
        window.replace(expanded)
    return resolved


def window_specs(expression: exp.Expression, dialect: str) -> str:
    specs = []
    for window in expression_windows(expression):
        spec = window.copy()
        spec.set("this", exp.Var(this="WINDOW"))
        rendered = normalize_expression(spec, dialect=dialect, strip_qualifiers=False)
        specs.append(rendered.removeprefix("WINDOW "))
    return json.dumps(specs, ensure_ascii=False, separators=(",", ":"))
