"""Small adapter around sqlglot so dialect behavior stays in one place."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import cast

from sqlglot import Token, TokenType, exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.tsql import TSQL
from sqlglot.errors import ParseError

from .plsql import unwrap_plsql

NATIVE_DIALECTS = ("tsql", "mysql", "postgres", "oracle")
SUPPORTED_DIALECTS = ("hive", "doris", "presto", "clickhouse", "spark", "trino", *NATIVE_DIALECTS)
_DIALECT_ALIASES = {
    "mssql": "tsql",
    "sql server": "tsql",
    "sqlserver": "tsql",
    "postgresql": "postgres",
    "plsql": "oracle",
    "pl/sql": "oracle",
}


class _TsqlBatchTokenizer(TSQL.Tokenizer):
    KEYWORDS = {**TSQL.Tokenizer.KEYWORDS, "GO": TokenType.VAR}


def validate_dialect(dialect: str) -> str:
    value = dialect.strip().lower()
    value = _DIALECT_ALIASES.get(value, value)
    if value not in SUPPORTED_DIALECTS:
        raise ValueError(f"不支持的方言 {dialect!r}，可选: {', '.join(SUPPORTED_DIALECTS)}")
    return value


def _tsql_batches(sql: str) -> str:
    separators: list[int] = []
    for token in _TsqlBatchTokenizer(dialect=TSQL()).tokenize(sql):
        if token.token_type != TokenType.VAR or token.text.upper() != "GO":
            continue
        line_start = sql.rfind("\n", 0, token.start) + 1
        if sql[line_start : token.start].strip():
            continue
        line_end = sql.find("\n", token.end + 1)
        suffix = sql[token.end + 1 : line_end if line_end >= 0 else len(sql)].strip()
        if re.fullmatch(r"\d+\s*(?:--.*)?", suffix):
            raise ParseError.new("暂不支持带重复次数的 GO 批次分隔符", line=token.line)
        if not suffix or suffix.startswith("--"):
            separators.append(token.start)
    if not separators:
        return sql
    prepared = list(sql)
    for start in separators:
        prepared[start : start + 2] = "; "
    return "".join(prepared)


def parse_statements(sql: str, dialect: str) -> list[tuple[exp.Expression, int]]:
    """Parse statements with source lines, including supported script wrappers."""

    parser_dialect = Dialect.get_or_raise(dialect)
    if dialect == "oracle":
        sql = unwrap_plsql(sql, parser_dialect.tokenize(sql))
    elif dialect == "tsql" and re.search(r"(?im)^\s*GO\b", sql):
        sql = _tsql_batches(sql)
    tokens = parser_dialect.tokenize(sql)
    starts = _statement_start_lines(tokens)
    result: list[tuple[exp.Expression, int]] = []
    for statement in parser_dialect.parser().parse(tokens, sql):
        if statement is None or isinstance(statement, exp.Semicolon):
            continue
        line = next(starts, 0)
        if dialect in NATIVE_DIALECTS and isinstance(statement, exp.Command):
            raise ParseError.new("暂不支持该 SQL 命令，请单独导出静态查询", line=line)
        result.append((cast(exp.Expression, statement), line))
    return result


def _statement_start_lines(tokens: list[Token]) -> Iterator[int]:
    expect_start = True
    for token in tokens:
        if token.token_type == TokenType.SEMICOLON:
            expect_start = True
        elif expect_start:
            yield token.line
            expect_start = False


def parse_error_line(exc: Exception) -> int | None:
    if isinstance(exc, ParseError) and exc.errors:
        line = exc.errors[0].get("line")
    else:
        line = getattr(exc, "line", None)
    return line if isinstance(line, int) and line > 0 else None
