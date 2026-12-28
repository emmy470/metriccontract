"""Git-backed changed-file discovery for incremental checks."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .errors import ChangeError


def _git(root: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise ChangeError(f"无法执行 Git 命令: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "未知 Git 错误"
        raise ChangeError(f"Git 命令失败: {detail}")
    return completed.stdout


def _git_paths(root: Path, *args: str) -> set[str]:
    return {item for item in _git(root, *args).split("\0") if item}


def repository_root(base_dir: str | Path) -> Path:
    root = Path(base_dir).resolve()
    output = _git(root, "rev-parse", "--show-toplevel").strip()
    if not output:
        raise ChangeError("无法确定 Git 仓库根目录")
    return Path(output).resolve()


def changed_paths(
    base_ref: str | None,
    *,
    base_dir: str | Path,
) -> tuple[Path, ...]:
    """Return absolute paths changed relative to a Git ref or ``HEAD``.

    Deleted files are retained because a registered metric sourced from a
    deleted SQL file must still be reported as missing.
    """

    if base_ref is not None and not base_ref.strip():
        raise ChangeError("--base-ref 不能为空")
    root = repository_root(base_dir)
    names: set[str] = set()
    if base_ref:
        names.update(_git_paths(root, "diff", "--name-only", "-z", "--no-renames", base_ref, "--"))
    else:
        try:
            _git(root, "rev-parse", "--verify", "HEAD")
        except ChangeError:
            names.update(
                _git_paths(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
            )
        else:
            names.update(
                _git_paths(root, "diff", "--name-only", "-z", "--no-renames", "HEAD", "--")
            )
    names.update(_git_paths(root, "ls-files", "--others", "--exclude-standard", "-z"))
    return tuple(sorted((root / name).resolve(strict=False) for name in names))
