"""Unwrap the statically analyzable subset of Oracle PL/SQL."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

from sqlglot import Token, TokenType
from sqlglot.errors import ParseError

_IDENTIFIERS = {TokenType.VAR, TokenType.IDENTIFIER}
_CREATE_UNITS = {"PROCEDURE", "FUNCTION", "PACKAGE", "TRIGGER", "TYPE BODY"}


def _word(token: Token) -> str:
    if token.token_type in {TokenType.IDENTIFIER, TokenType.STRING, TokenType.RAW_STRING}:
        return ""
    return token.text.upper()


def _unit_kind(tokens: Sequence[Token], start: int) -> tuple[str, int] | None:
    head = tokens[start]
    if head.token_type == TokenType.BEGIN:
        return "BEGIN", start
    if head.token_type in {TokenType.VAR, TokenType.DECLARE} and _word(head) == "DECLARE":
        return "DECLARE", start
    if head.token_type != TokenType.CREATE:
        return None
    index = start + 1
    while index < len(tokens) and _word(tokens[index]) in {
        "OR",
        "REPLACE",
        "EDITIONABLE",
        "NONEDITIONABLE",
    }:
        index += 1
    if index == len(tokens):
        return None
    kind = _word(tokens[index])
    if kind == "TYPE" and index + 1 < len(tokens) and _word(tokens[index + 1]) == "BODY":
        kind = "TYPE BODY"
    return (kind, index) if kind in _CREATE_UNITS else None


def _top_level(tokens: Sequence[Token]) -> Iterator[tuple[int, Token]]:
    depth = 0
    for index, token in enumerate(tokens):
        if token.token_type == TokenType.R_PAREN:
            depth -= 1
        if depth == 0:
            yield index, token
        if token.token_type == TokenType.L_PAREN:
            depth += 1


def _identifier_path(tokens: Sequence[Token]) -> bool:
    return (
        bool(tokens)
        and len(tokens) % 2 == 1
        and all(
            token.token_type in _IDENTIFIERS
            if index % 2 == 0
            else token.token_type == TokenType.DOT
            for index, token in enumerate(tokens)
        )
    )


def _into_span(tokens: Sequence[Token]) -> tuple[int, int]:
    into: int | None = None
    for index, token in _top_level(tokens):
        if token.token_type == TokenType.INTO:
            into = index
        elif token.token_type == TokenType.FROM and into is not None:
            start = into + 1
            for end in range(start, index + 1):
                if end == index or tokens[end].token_type == TokenType.COMMA:
                    target = tokens[start:end]
                    if target and target[0].token_type == TokenType.COLON:
                        target = target[1:]
                    if not _identifier_path(target):
                        raise ParseError.new("不支持的 PL/SQL INTO 目标", line=tokens[into].line)
                    start = end + 1
            return tokens[into].start, token.start
    raise ParseError.new("PL/SQL 只分析包含 FROM 的静态 SELECT ... INTO", line=tokens[0].line)


def _procedure_name(tokens: Sequence[Token]) -> str:
    end = next(
        (
            index
            for index, token in enumerate(tokens)
            if token.token_type == TokenType.L_PAREN or _word(token) in {"AS", "IS"}
        ),
        len(tokens),
    )
    if not _identifier_path(tokens[:end]) or not any(
        _word(token) in {"AS", "IS"} for _, token in _top_level(tokens[end:])
    ):
        raise ParseError.new("无法识别 PL/SQL 过程头（需要 AS 或 IS）", line=tokens[0].line)
    return _oracle_identifier(tokens[end - 1])


def _oracle_identifier(token: Token) -> str:
    return token.text if token.token_type == TokenType.IDENTIFIER else token.text.upper()


def unwrap_plsql(sql: str, tokens: Sequence[Token]) -> str:
    """Expose static SELECTs without changing their original line or column positions."""

    starts = (
        index
        for index in range(len(tokens))
        if not index or tokens[index - 1].token_type == TokenType.SEMICOLON
    )
    unit: tuple[str, int] | None = None
    for start in starts:
        unit = _unit_kind(tokens, start)
        if unit:
            if start:
                raise ParseError.new("PL/SQL 单元须放在独立的 .sql 文件中", line=tokens[start].line)
            break
    if unit is None:
        return sql

    kind, head = unit
    if kind not in {"BEGIN", "DECLARE", "PROCEDURE"}:
        raise ParseError.new(f"暂不支持 PL/SQL {kind}，请单独导出静态查询", line=tokens[head].line)
    begin = next(
        (
            index
            for index in range(head, len(tokens))
            if tokens[index].token_type == TokenType.BEGIN
        ),
        None,
    )
    if begin is None:
        raise ParseError.new("PL/SQL 缺少 BEGIN", line=tokens[head].line)
    header = tokens[head + 1 : begin]
    name = _procedure_name(header) if kind == "PROCEDURE" and header else None
    if kind == "PROCEDURE" and name is None:
        raise ParseError.new("PL/SQL 缺少过程名", line=tokens[head].line)
    for token in header:
        if token.token_type == TokenType.COLON_EQ or _word(token) in {
            "CURSOR",
            "DEFAULT",
            "FUNCTION",
            "PROCEDURE",
            "PRAGMA",
        }:
            raise ParseError.new("暂不支持 PL/SQL 变量初始化、游标或嵌套程序", line=token.line)

    masked = re.sub(r"[^\r\n]", " ", sql)
    output = list(masked)
    start = begin + 1
    queries = 0
    for end in range(start, len(tokens)):
        if tokens[end].token_type != TokenType.SEMICOLON or end == start:
            continue
        statement = tokens[start:end]
        first = statement[0]
        if first.token_type == TokenType.END:
            footer_name = statement[1:]
            if footer_name and (
                len(footer_name) != 1
                or footer_name[0].token_type not in _IDENTIFIERS
                or _oracle_identifier(footer_name[0]) != name
            ):
                raise ParseError.new("不支持的 PL/SQL END 或过程名不匹配", line=first.line)
            tail = tokens[end + 1 :]
            if tail and not (len(tail) == 1 and tail[0].token_type == TokenType.SLASH):
                raise ParseError.new("PL/SQL 单元须放在独立的 .sql 文件中", line=tail[0].line)
            if not queries:
                raise ParseError.new("PL/SQL 没有可分析的 SELECT ... INTO", line=first.line)
            return "".join(output)
        if first.token_type in {TokenType.SELECT, TokenType.WITH}:
            into_start, from_start = _into_span(statement)
            stop = tokens[end].end + 1
            output[first.start : into_start] = sql[first.start : into_start]
            output[from_start:stop] = sql[from_start:stop]
            queries += 1
        elif first.token_type != TokenType.NULL or len(statement) != 1:
            raise ParseError.new(
                "PL/SQL 只支持直写的静态 SELECT ... INTO，不分析控制流或动态 SQL", line=first.line
            )
        start = end + 1

    raise ParseError.new("PL/SQL 缺少 END;", line=tokens[-1].line)
