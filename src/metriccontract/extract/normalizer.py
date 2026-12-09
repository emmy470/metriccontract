"""Semantic normalization for SQL expressions and fingerprints.

Normalization deliberately removes syntactic noise (case, whitespace, table
qualifiers, IN ordering, AND/OR ordering) while preserving values that can
change the meaning of a metric (string literals, comparison direction, join
tables, and date windows).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import cast

import sqlglot
from sqlglot import exp

from ..models import MetricFingerprint

_DATE_NAME_RE = re.compile(
    r"(^dt$|^ds$|date|_date$|_dt$|_time$|_day$|_month$|_at$)",
    re.IGNORECASE,
)
_HAVING_PREFIX_RE = re.compile(r"^\s*having\s*:\s*", re.IGNORECASE)


def _collapse_ws(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def parse_expression(value: str | exp.Expression, dialect: str = "hive") -> exp.Expression:
    """Parse a scalar SQL expression.

    The public API accepts either an AST node or a string such as
    ``sum(paid_amount)`` / ``status = 'PAID'``.
    """

    if isinstance(value, exp.Expression):
        return value
    text = value.strip()
    if not text:
        raise ValueError("表达式为空")
    try:
        parsed = sqlglot.parse_one(f"SELECT {text}", read=dialect)
    except Exception as exc:  # sqlglot uses several ParseError subclasses
        raise ValueError(f"无法解析表达式: {text}") from exc
    if not isinstance(parsed, exp.Select) or not parsed.expressions:
        raise ValueError(f"不是有效的标量表达式: {text}")
    result = parsed.expressions[0]
    if isinstance(result, exp.Alias):
        result = result.this
    return cast(exp.Expression, result)


def _canonical_number(text: str) -> str:
    try:
        value = Decimal(text)
    except InvalidOperation:
        return text
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    normalized = format(value.normalize(), "f")
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def _literal_value(node: exp.Expression) -> str | None:
    if isinstance(node, exp.Literal):
        return str(node.this)
    if isinstance(node, exp.Var):
        return str(node.this)
    return None


def _data_type_name(node: exp.Expression | None) -> str:
    if not isinstance(node, exp.DataType):
        return ""
    raw = node.this
    value = getattr(raw, "value", raw)
    return str(value).lower()


def _strip_qualifiers(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.Column):
        return exp.column(str(node.name).lower())
    return node


def _normalize_leaf(node: exp.Expression, *, strip_qualifiers: bool) -> exp.Expression:
    if isinstance(node, exp.Identifier):
        node.set("this", str(node.this).lower())
        return node
    if isinstance(node, exp.Column) and strip_qualifiers:
        return _strip_qualifiers(node)
    if isinstance(node, exp.Literal):
        if node.is_number:
            node.set("this", _canonical_number(str(node.this)))
        return node
    if isinstance(node, exp.Cast):
        inner = node.this
        target = node.args.get("to")
        target_name = _data_type_name(target)
        if (
            target_name in {"varchar", "char", "text", "string"}
            and isinstance(inner, exp.Literal)
            and inner.is_string
        ):
            return inner
        if (
            target_name in {"date", "datetime", "timestamp"}
            and isinstance(inner, exp.Literal)
            and inner.is_string
        ):
            return inner
        return node
    return node


def _unparenthesized(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _flatten_connector(node: exp.Expression, cls: type[exp.Expression]) -> list[exp.Expression]:
    inner = _unparenthesized(node)
    if isinstance(inner, cls):
        return _flatten_connector(inner.this, cls) + _flatten_connector(inner.expression, cls)
    return [node]


def _rewrite_commutative(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.Paren):
        inner = _rewrite_commutative(_unparenthesized(node))
        if isinstance(inner, (exp.Column, exp.Literal)) or (
            isinstance(node.parent, exp.Connector) and isinstance(inner, (exp.Predicate, exp.Not))
        ):
            return inner
        node.set("this", inner)
        return node
    if isinstance(node, exp.And):
        children = [_rewrite_commutative(item) for item in _flatten_connector(node, exp.And)]
        children.sort(key=lambda item: item.sql(dialect="hive", comments=False))
        return cast(exp.Expression, exp.and_(*children))
    if isinstance(node, exp.Or):
        children = [_rewrite_commutative(item) for item in _flatten_connector(node, exp.Or)]
        children.sort(key=lambda item: item.sql(dialect="hive", comments=False))
        return cast(exp.Expression, exp.or_(*children))
    if isinstance(node, exp.In):
        values = [
            _rewrite_commutative(item)
            for item in node.expressions
            if isinstance(item, exp.Expression)
        ]
        values.sort(key=lambda item: item.sql(dialect="hive", comments=False))
        node.set("expressions", values)
        node.set("this", _rewrite_commutative(node.this))
        return node
    if isinstance(node, (exp.EQ, exp.NEQ)):
        left = _rewrite_commutative(node.this)
        right = _rewrite_commutative(node.expression)
        left_sql = left.sql(dialect="hive", comments=False)
        right_sql = right.sql(dialect="hive", comments=False)
        left_is_column = isinstance(left, exp.Column)
        right_is_column = isinstance(right, exp.Column)
        if (
            right_is_column
            and not left_is_column
            or left_is_column == right_is_column
            and right_sql < left_sql
        ):
            left, right = right, left
        node.set("this", left)
        node.set("expression", right)
        return node

    for key, value in list(node.args.items()):
        if isinstance(value, exp.Expression):
            node.set(key, _rewrite_commutative(value))
        elif isinstance(value, list):
            node.set(
                key,
                [
                    _rewrite_commutative(item) if isinstance(item, exp.Expression) else item
                    for item in value
                ],
            )
    return node


def normalize_expression(
    value: str | exp.Expression,
    *,
    dialect: str = "hive",
    strip_qualifiers: bool = True,
) -> str:
    """Return a canonical SQL string for a scalar expression."""

    try:
        node = parse_expression(value, dialect=dialect)
    except ValueError:
        return _collapse_ws(str(value)).upper()
    node = _unparenthesized(node).copy()
    node = node.transform(lambda item: _normalize_leaf(item, strip_qualifiers=strip_qualifiers))
    node = _rewrite_commutative(node)
    return node.sql(dialect="hive", comments=False, pretty=False).strip()


def normalize_predicate(
    value: str | exp.Expression,
    *,
    dialect: str = "hive",
) -> str:
    if isinstance(value, str):
        match = _HAVING_PREFIX_RE.match(value)
        if match:
            return "having: " + normalize_expression(
                value[match.end() :], dialect=dialect, strip_qualifiers=True
            )
    text = normalize_expression(value, dialect=dialect, strip_qualifiers=True)
    return text


def split_conjunction(node: exp.Expression) -> list[exp.Expression]:
    """Split ``a AND b AND c`` into three predicates, preserving OR groups."""

    node = _unparenthesized(node)
    if isinstance(node, exp.And):
        return split_conjunction(node.this) + split_conjunction(node.expression)
    return [node]


def _normalized_filter_parts(text: str, dialect: str) -> tuple[str, ...]:
    match = _HAVING_PREFIX_RE.match(text)
    prefix = "having: " if match else ""
    try:
        node = parse_expression(text[match.end() :] if match else text, dialect=dialect)
    except ValueError:
        return (normalize_predicate(text, dialect=dialect),)
    return tuple(
        prefix + normalize_expression(item, dialect=dialect) for item in split_conjunction(node)
    )


def column_names(node: exp.Expression, *, lower: bool = True) -> tuple[str, ...]:
    values = {str(column.name) for column in node.find_all(exp.Column)}
    if lower:
        values = {value.lower() for value in values}
    return tuple(sorted(values))


def _grain_from_format(value: str | None) -> str | None:
    if not value:
        return None
    lowered = value.lower()
    if any(token in lowered for token in ("%y-%m-%d %h:%i", "yyyy-mm-dd hh:mm")):
        return "minute"
    if any(token in lowered for token in ("%y-%m-%d %h", "yyyy-mm-dd hh")):
        return "hour"
    if any(token in lowered for token in ("%y-%m-%d", "yyyy-mm-dd")):
        return "day"
    if any(token in lowered for token in ("%y-%m", "yyyy-mm")):
        return "month"
    if any(token in lowered for token in ("%y", "yyyy")):
        return "year"
    return None


def _unit_grain(value: str | None) -> str | None:
    if not value:
        return None
    lowered = value.lower()
    mapping = {
        "year": "year",
        "yyyy": "year",
        "quarter": "quarter",
        "month": "month",
        "mm": "month",
        "week": "week",
        "day": "day",
        "dd": "day",
        "hour": "hour",
        "hh": "hour",
        "minute": "minute",
        "mi": "minute",
    }
    return mapping.get(lowered)


def _first_column(node: exp.Expression | None) -> str | None:
    if node is None:
        return None
    for column in node.find_all(exp.Column):
        return str(column.name).lower()
    return None


def infer_grain_from_expression(node: exp.Expression) -> tuple[str | None, str | None]:
    """Infer ``(grain, time_column)`` from a GROUP BY expression."""

    if isinstance(node, exp.Alias):
        node = node.this

    if isinstance(node, exp.Paren):
        return infer_grain_from_expression(node.this)

    date_trunc_cls = getattr(exp, "DateTrunc", None)
    if date_trunc_cls is not None and isinstance(node, date_trunc_cls):
        unit = _literal_value(node.args.get("unit")) if node.args.get("unit") else None
        return _unit_grain(unit), _first_column(node.this)

    time_to_str_cls = getattr(exp, "TimeToStr", None)
    if time_to_str_cls is not None and isinstance(node, time_to_str_cls):
        fmt = _literal_value(node.args.get("format")) if node.args.get("format") else None
        return _grain_from_format(fmt), _first_column(node.this)

    if isinstance(node, exp.Cast):
        target = node.args.get("to")
        target_name = _data_type_name(target)
        if target_name in {"date", "datetime", "timestamp"}:
            return "day", _first_column(node.this)

    substring_cls = getattr(exp, "Substring", None)
    if substring_cls is not None and isinstance(node, substring_cls):
        start = _literal_value(node.args.get("start")) if node.args.get("start") else None
        length = _literal_value(node.args.get("length")) if node.args.get("length") else None
        if start == "1":
            if length == "10":
                return "day", _first_column(node.this)
            if length == "7":
                return "month", _first_column(node.this)
            if length == "4":
                return "year", _first_column(node.this)

    if isinstance(node, exp.Anonymous):
        name = str(node.name).lower()
        args = list(node.expressions)
        if name in {"date_trunc", "trunc", "timestamp_trunc"} and len(args) >= 2:
            return _unit_grain(_literal_value(args[0])), _first_column(args[1])
        if name in {"date_format", "to_char", "format_datetime"} and len(args) >= 2:
            return _grain_from_format(_literal_value(args[1])), _first_column(args[0])
        if name in {"to_date", "date", "to_days"} and args:
            return "day", _first_column(args[0])
        if name in {"substr", "substring"} and args:
            start = _literal_value(args[1]) if len(args) >= 2 else None
            length = _literal_value(args[2]) if len(args) >= 3 else None
            if start == "1" and length == "10":
                return "day", _first_column(args[0])
            if start == "1" and length == "7":
                return "month", _first_column(args[0])
            if start == "1" and length == "4":
                return "year", _first_column(args[0])

    if isinstance(node, exp.Column) and _DATE_NAME_RE.search(str(node.name)):
        return "day", str(node.name).lower()

    return None, None


def infer_rolling_window(texts: Iterable[str]) -> str | None:
    """Detect a lookback window anchored on ``CURRENT_DATE``.

    Normalization turns ``date_sub(current_date, 30)`` into
    ``DATE_ADD(CURRENT_DATE, 30 * -1)``.  Inspecting the AST, rather than the
    original text, keeps detection stable across those equivalent forms.
    """

    for text in texts:
        try:
            node = parse_expression(text)
        except ValueError:
            continue
        result = _lookback_window_from_predicate(node)
        if result:
            return result
    return None


def _is_current_date(node: exp.Expression | None) -> bool:
    return isinstance(node, (exp.CurrentDate, exp.CurrentTimestamp))


def _numeric_expression_value(node: exp.Expression | None) -> Decimal | None:
    if node is None:
        return None
    if isinstance(node, exp.Paren):
        return _numeric_expression_value(node.this)
    if isinstance(node, exp.Literal) and node.is_number:
        try:
            return Decimal(str(node.this))
        except InvalidOperation:
            return None
    if isinstance(node, exp.Neg):
        value = _numeric_expression_value(node.this)
        return -value if value is not None else None
    if isinstance(node, exp.Mul):
        left = _numeric_expression_value(node.this)
        right = _numeric_expression_value(node.expression)
        return left * right if left is not None and right is not None else None
    if isinstance(node, exp.Add):
        left = _numeric_expression_value(node.this)
        right = _numeric_expression_value(node.expression)
        return left + right if left is not None and right is not None else None
    if isinstance(node, exp.Sub):
        left = _numeric_expression_value(node.this)
        right = _numeric_expression_value(node.expression)
        return left - right if left is not None and right is not None else None
    return None


def _unit_name(node: exp.Expression) -> str:
    raw = node.args.get("unit")
    return str(getattr(raw, "this", raw) or "").lower()


def _lookback_suffix(node: exp.Expression) -> str | None:
    unit = _unit_name(node)
    if unit.startswith("day") or unit in {"d", "dd"}:
        return "d"
    if unit.startswith("month") or unit in {"m", "mm", "mon"}:
        return "m"
    return None


def _interval_lookback(node: exp.Interval) -> str | None:
    value = _literal_value(node.this)
    if value is None:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    if amount <= 0:
        return None
    suffix = _lookback_suffix(node)
    if suffix is None:
        return None
    return f"rolling_{int(amount)}{suffix}"


def _lookback_window(node: exp.Expression | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, exp.TsOrDsAdd):
        if not _is_current_date(node.this):
            return None
        value = _numeric_expression_value(node.expression)
        if value is None or value >= 0:
            return None
        suffix = _lookback_suffix(node)
        if suffix is None:
            return None
        return f"rolling_{abs(int(value))}{suffix}"
    if isinstance(node, exp.Interval):
        return _interval_lookback(node)
    if isinstance(node, exp.Sub) and _is_current_date(node.this):
        interval = node.expression
        if isinstance(interval, exp.Interval):
            return _interval_lookback(interval)
        value = _numeric_expression_value(interval)
        if value is not None and value > 0:
            return f"rolling_{int(value)}d"
    return None


def _lookback_window_from_predicate(node: exp.Expression) -> str | None:
    if isinstance(node, (exp.GTE, exp.GT)):
        return _lookback_window(node.expression)
    if isinstance(node, exp.Between):
        low = node.args.get("low")
        if isinstance(low, exp.Expression):
            return _lookback_window(low)
    return None


def infer_time_column_from_predicates(predicates: Iterable[str]) -> str | None:
    for text in predicates:
        lowered = text.lower()
        if not any(token in lowered for token in ("date", "dt", "time", "day")):
            continue
        try:
            node = parse_expression(text)
        except ValueError:
            continue
        for column in node.find_all(exp.Column):
            name = str(column.name).lower()
            if _DATE_NAME_RE.search(name):
                return name
    return None


def normalize_join_text(value: str, *, dialect: str = "hive") -> str:
    match = re.match(r"^(.*?)\s+on\s+(.+)$", value.strip(), flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return _collapse_ws(value).lower()
    table = _collapse_ws(match.group(1)).lower()
    condition = normalize_expression(match.group(2), dialect=dialect, strip_qualifiers=False)
    return f"{table} ON {condition}"


def normalize_fingerprint(
    fingerprint: MetricFingerprint,
    *,
    dialect: str = "hive",
) -> MetricFingerprint:
    """Canonicalize a fingerprint before comparison or persistence."""

    filters = tuple(
        sorted(
            {
                part
                for item in fingerprint.filters
                if item.strip()
                for part in _normalized_filter_parts(item, dialect)
            }
        )
    )
    joins = tuple(
        sorted(
            {
                normalize_join_text(item, dialect=dialect)
                for item in fingerprint.joins
                if item.strip()
            }
        )
    )
    extras = {
        str(key).strip(): _collapse_ws(str(value))
        for key, value in fingerprint.extras.items()
        if str(key).strip()
    }
    return MetricFingerprint(
        metric=fingerprint.metric.strip(),
        model=fingerprint.model.strip().lower(),
        aggregate=fingerprint.aggregate.strip().lower(),
        expression=normalize_expression(
            fingerprint.expression, dialect=dialect, strip_qualifiers=True
        )
        if fingerprint.expression.strip()
        else "",
        filters=filters,
        time_grain=fingerprint.time_grain.strip().lower() or "none",
        time_column=(
            fingerprint.time_column.strip().lower()
            if fingerprint.time_column and fingerprint.time_column.strip()
            else None
        ),
        distinct_keys=tuple(
            sorted({item.strip().lower() for item in fingerprint.distinct_keys if item.strip()})
        ),
        joins=joins,
        currency=(
            fingerprint.currency.strip().upper()
            if fingerprint.currency and fingerprint.currency.strip()
            else None
        ),
        timezone=(
            fingerprint.timezone.strip()
            if fingerprint.timezone and fingerprint.timezone.strip()
            else None
        ),
        extras={key: extras[key] for key in sorted(extras)},
    )
