"""Standalone desktop startup and diagnostics when no console is attached."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import os
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .desktop_selftest import run_gui_self_test


def _write_startup_log(error: Exception) -> Path | None:
    try:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        else:
            base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        log = base / "metriccontract" / "startup-error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(traceback.format_exception(error)), encoding="utf-8")
    except (OSError, RuntimeError):
        return None
    return log


def _show_startup_error(error: Exception, *, check_runtime: bool) -> int:
    message = f"无法启动 MetricContract 图形界面：\n{error}"
    if (log := _write_startup_log(error)) is not None:
        message += f"\n\n诊断日志：{log}"
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    if sys.platform == "win32" and not check_runtime:
        with contextlib.suppress(AttributeError, OSError):
            ctypes.windll.user32.MessageBoxW(None, message, "MetricContract", 0x10)  # type: ignore[attr-defined]
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="metriccontract-gui", description="本地指标口径检查")
    parser.add_argument("--version", action="version", version=f"metriccontract {__version__}")
    parser.add_argument("--config", default="metriccontract.yaml", help="契约文件")
    parser.add_argument("--path", action="append", default=[], help="SQL 文件或目录，可重复指定")
    parser.add_argument("--check-runtime", action="store_true", help="检查图形环境，不打开主窗口")
    parser.add_argument("--self-test", action="store_true", help="运行本地桌面流程自检")
    args = parser.parse_args(argv)

    try:
        if args.self_test:
            run_gui_self_test()
            if sys.stdout is not None:
                print("桌面流程自检通过")
            return 0

        from .gui import gui_runtime_check, run_gui

        if args.check_runtime:
            version = gui_runtime_check()
            if sys.stdout is not None:
                print(f"Tkinter {version} 可用")
            return 0
        return run_gui(args.config, args.path)
    except Exception as exc:
        return _show_startup_error(exc, check_runtime=args.check_runtime or args.self_test)
