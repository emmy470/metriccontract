"""Recursive SQL file discovery, parsing, and candidate extraction."""

from __future__ import annotations

import contextlib
import fnmatch
import glob
import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from ..errors import ScanError
from ..models import Candidate, ScanIssue
from .candidate import extract_candidates
from .sqlglot_adapter import (
    parse_error_line,
    parse_statements,
    validate_dialect,
)

_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tmp",
    "dist",
    "build",
}


@dataclass
class ScanResult:
    candidates: list[Candidate] = field(default_factory=list)
    issues: list[ScanIssue] = field(default_factory=list)
    files_scanned: int = 0
    sources: set[str] = field(default_factory=set)
    file_digests: dict[Path, bytes] = field(default_factory=dict)


def _is_ignored(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    return any(part in _IGNORED_DIRS for part in relative.parts)


def _iter_directory_sql(directory: Path) -> Iterable[Path]:
    for dirpath, _dirnames, filenames in os.walk(directory):
        for filename in filenames:
            if Path(filename).suffix.lower() == ".sql":
                yield Path(dirpath) / filename


def in_sql_scope(path: Path, pattern: Path) -> bool:
    """Match an absolute source, including a deleted file, against a file, directory or glob."""

    if path.is_relative_to(pattern):
        return True
    if not glob.has_magic(str(pattern)) or pattern.exists():
        return False

    @cache
    def matches(parts: tuple[str, ...], tokens: tuple[str, ...]) -> bool:
        if not tokens:
            return True
        token = tokens[0]
        if token == "**" and matches(parts, tokens[1:]):
            return True
        if not parts or (parts[0].startswith(".") and not token.startswith(".")):
            return False
        if token == "**":
            return matches(parts[1:], tokens)
        return fnmatch.fnmatch(parts[0], token) and matches(parts[1:], tokens[1:])

    return matches(path.parts, pattern.parts)


def path_matches_patterns(
    path: str | Path,
    patterns: Iterable[str],
    *,
    root: str | Path | None = None,
) -> bool:
    """Match a path against shorthand, glob, or directory-prefix exclusions."""

    value = Path(path)
    normalized = value.as_posix()
    candidates = [normalized]
    if root is not None:
        with contextlib.suppress(ValueError):
            candidates.append(value.relative_to(Path(root).resolve()).as_posix())
    for pattern in patterns:
        needle = str(pattern).replace(os.sep, "/").strip().strip("/")
        if not needle:
            continue
        if any(fnmatch.fnmatch(candidate.lower(), needle.lower()) for candidate in candidates):
            return True
        if not any(char in needle for char in "*?[]") and any(
            candidate.lower() == needle.lower()
            or candidate.lower().startswith(needle.lower() + "/")
            for candidate in candidates
        ):
            return True
    return False


def expand_sql_paths(
    paths: Iterable[str | Path] | None,
    *,
    base_dir: str | Path | None = None,
    exclude_paths: Iterable[str] = (),
) -> list[Path]:
    """Expand files, directories, and glob patterns into sorted SQL paths."""

    root = Path(base_dir or Path.cwd()).resolve()
    values = list(paths) if paths else [root]
    found: set[Path] = set()
    for value in values:
        raw = str(value)
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        if candidate.is_dir():
            found.update(_iter_directory_sql(candidate))
        elif candidate.is_file() and candidate.suffix.lower() == ".sql":
            found.add(candidate)
        elif glob.has_magic(raw):
            for match in glob.glob(str(candidate), recursive=True):
                path = Path(match)
                if path.is_dir():
                    found.update(_iter_directory_sql(path))
                elif path.suffix.lower() == ".sql":
                    found.add(path)
    return sorted(
        {
            path.resolve()
            for path in found
            if path.is_file()
            and path.suffix.lower() == ".sql"
            and not _is_ignored(path, root)
            and not path_matches_patterns(path, exclude_paths, root=root)
        }
    )


def _relative_source(path: Path, base_dir: Path) -> str:
    try:
        return path.relative_to(base_dir).as_posix()
    except ValueError:
        return str(path)


def _read_sql(path: Path) -> tuple[str, str | None, bytes]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding), None if encoding == "utf-8-sig" else encoding, raw
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("utf-8", raw, 0, len(raw), f"无法解码 SQL 文件: {path}")


def scan_paths(
    paths: Iterable[str | Path] | None,
    *,
    base_dir: str | Path | None = None,
    exclude_paths: Iterable[str] = (),
    dialect: str = "hive",
    timezone: str | None = None,
    currency: str | None = None,
    deduplicate: bool = True,
    allow_empty: bool = False,
    capture_digests: bool = False,
) -> ScanResult:
    """Scan SQL paths, optionally retaining every occurrence of an identical fingerprint."""

    root = Path(base_dir or Path.cwd()).resolve()
    dialect = validate_dialect(dialect)
    files = expand_sql_paths(paths, base_dir=root, exclude_paths=exclude_paths)
    if not files and not allow_empty:
        raise ScanError(f"没有找到 .sql 文件: {', '.join(str(item) for item in (paths or [root]))}")

    result = ScanResult(files_scanned=len(files))
    seen: set[tuple[str, str]] = set()
    for path in files:
        source = _relative_source(path, root)
        result.sources.add(source)
        try:
            sql, fallback_encoding, content = _read_sql(path)
        except (OSError, UnicodeDecodeError) as exc:
            result.issues.append(ScanIssue(source=source, message=str(exc)))
            continue
        if capture_digests:
            result.file_digests[path] = hashlib.sha256(content).digest()
        if fallback_encoding:
            # Keep the scan useful on legacy exports, but make the encoding
            # visible in the report instead of silently guessing.
            result.issues.append(
                ScanIssue(
                    source=source,
                    message=f"非 UTF-8 文件，已按 {fallback_encoding} 解码",
                    severity="warn",
                )
            )
        try:
            statements = parse_statements(sql, dialect)
        except Exception as exc:
            reason = str(exc).splitlines() or [type(exc).__name__]
            issue = ScanIssue(source=source, message="SQL 解析失败: " + reason[0])
            if (position := parse_error_line(exc)) is not None:
                issue.line = position
            result.issues.append(issue)
            continue
        for index, (statement, line) in enumerate(statements):
            try:
                candidates = extract_candidates(
                    statement,
                    source=source,
                    statement_index=index,
                    line=line,
                    dialect=dialect,
                    timezone=timezone,
                    currency=currency,
                )
            except Exception as exc:
                result.issues.append(
                    ScanIssue(
                        source=source,
                        line=line,
                        message=f"抽取失败: {exc}",
                    )
                )
                continue
            if not deduplicate:
                result.candidates.extend(candidates)
                continue
            for candidate in candidates:
                key = (candidate.source, candidate.fingerprint.digest)
                if key in seen:
                    continue
                seen.add(key)
                result.candidates.append(candidate)
    return result


def matches_any(path: str, patterns: Iterable[str]) -> bool:
    """Case-insensitive convenience matcher used by the CLI's path filters."""

    normalized = path.replace(os.sep, "/")
    return any(fnmatch.fnmatch(normalized.lower(), pattern.lower()) for pattern in patterns)
