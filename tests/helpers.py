"""Test helpers that avoid system temp directories.

Some Windows sandbox profiles deny writes inside directories created with
``tempfile.mkdtemp`` (mode 0700).  Tests therefore use a project-local
scratch root created with normal directory permissions.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def scratch_dir(name: str = "case") -> Path:
    path = ROOT / "tests" / ".scratch" / f"{name}-{uuid.uuid4().hex}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def remove_scratch(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)
    return path


@contextlib.contextmanager
def clean_git_environment() -> Iterator[None]:
    names = [
        "GIT_CONFIG_COUNT",
        *[name for name in os.environ if name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))],
    ]
    saved = {name: os.environ.pop(name) for name in names if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def _clean_git_env(env: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in env.items()
        if key != "GIT_CONFIG_COUNT"
        and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
    }


def run_git(args: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["git", "-C", str(cwd), *args],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        env=_clean_git_env(os.environ.copy()),
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    return completed


def init_git_repo(path: Path) -> None:
    run_git(["init"], cwd=path)
    run_git(["config", "user.email", "metriccontract-tests@example.com"], cwd=path)
    run_git(["config", "user.name", "metriccontract tests"], cwd=path)
    run_git(["config", "core.autocrlf", "false"], cwd=path)


def commit_all(path: Path, message: str = "test snapshot") -> None:
    run_git(["add", "-A"], cwd=path)
    run_git(["commit", "-m", message], cwd=path)


def _absolute_pythonpath(value: str) -> str:
    entries: list[str] = []
    for item in value.split(os.pathsep):
        if not item:
            continue
        path = Path(item)
        if not path.is_absolute():
            path = ROOT / path
        entries.append(str(path))
    return os.pathsep.join(entries)


def run_cli(
    args: list[str],
    *,
    cwd: Path | None = None,
    stdio_encoding: str = "utf-8",
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env = _clean_git_env(env)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + _absolute_pythonpath(existing) if existing else "")
    env["PYTHONIOENCODING"] = stdio_encoding
    if env.get("COVERAGE_PROCESS_START"):
        # Subprocesses otherwise write coverage data into their temporary cwd,
        # where the parent's ``coverage combine`` cannot see it.
        env["COVERAGE_FILE"] = str(ROOT / ".coverage")
    return subprocess.run(
        [sys.executable, "-m", "metriccontract", *args],
        cwd=str(cwd or ROOT),
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
