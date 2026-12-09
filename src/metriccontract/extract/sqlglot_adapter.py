"""Small adapter around sqlglot so dialect behavior stays in one place."""

from __future__ import annotations

from typing import cast

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import ParseError

SUPPORTED_DIALECTS = ("hive", "doris", "presto", "clickhouse", "spark", "trino")


def validate_dialect(dialect: str) -> str:
    value = dialect.strip().lower()
    if value not in SUPPORTED_DIALECTS:
        raise ValueError(f"不支持的方言 {dialect!r}，可选: {', '.join(SUPPORTED_DIALECTS)}")
    return value


def parse_statements(sql: str, dialect: str) -> list[exp.Expression]:
    return [
        cast(exp.Expression, statement)
        for statement in sqlglot.parse(sql, read=dialect)
        if statement is not None
    ]


def statement_start_lines(sql: str, dialect: str) -> list[int]:
    """Return approximate 1-based start lines for semicolon-separated statements."""

    try:
        tokens = Dialect.get_or_raise(dialect).tokenize(sql)
    except Exception:
        return [1]
    lines: list[int] = []
    expect_start = True
    for token in tokens:
        if expect_start:
            lines.append(int(token.line))
            expect_start = False
        if token.token_type.name == "SEMICOLON":
            expect_start = True
    return lines or [1]


def parse_error_line(exc: Exception) -> int:
    if isinstance(exc, ParseError) and exc.errors:
        line = exc.errors[0].get("line")
        if isinstance(line, int):
            return max(1, line)
    return int(getattr(exc, "line", 1) or 1)
