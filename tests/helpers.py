"""Test helpers that avoid system temp directories.

Some Windows sandbox profiles deny writes inside directories created with
``tempfile.mkdtemp`` (mode 0700).  Tests therefore use a project-local
scratch root created with normal directory permissions.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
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
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + _absolute_pythonpath(existing) if existing else "")
    env["PYTHONIOENCODING"] = "utf-8"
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
