from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from metriccontract import desktop

from .helpers import remove_scratch, scratch_dir


class DesktopTest(unittest.TestCase):
    def test_direct_launch_and_runtime_mode(self) -> None:
        gui = SimpleNamespace(run_gui=mock.Mock(return_value=0), gui_runtime_check=mock.Mock())
        with mock.patch.dict(sys.modules, {"metriccontract.gui": gui}):
            self.assertEqual(desktop.main(["--config", "sample.yaml", "--path", "sql"]), 0)
            gui.run_gui.assert_called_once_with("sample.yaml", ["sql"])
            with mock.patch("sys.stdout", None):
                self.assertEqual(desktop.main(["--check-runtime"]), 0)
            gui.gui_runtime_check.assert_called_once_with()

    def test_failure_is_logged_even_without_standard_streams(self) -> None:
        folder = scratch_dir("desktop-startup")
        self.addCleanup(remove_scratch, folder)
        gui = SimpleNamespace(
            gui_runtime_check=mock.Mock(side_effect=RuntimeError("synthetic startup error")),
            run_gui=mock.Mock(),
        )
        with (
            mock.patch.dict(sys.modules, {"metriccontract.gui": gui}),
            mock.patch.dict(
                os.environ, {"LOCALAPPDATA": str(folder), "XDG_STATE_HOME": str(folder)}
            ),
            mock.patch("sys.stderr", None),
        ):
            self.assertEqual(desktop.main(["--check-runtime"]), 2)
        log = folder / "metriccontract" / "startup-error.log"
        self.assertIn("synthetic startup error", log.read_text(encoding="utf-8"))

    def test_self_test_mode_dispatches_without_opening_the_gui(self) -> None:
        with (
            mock.patch("metriccontract.desktop.run_gui_self_test") as self_test,
            mock.patch("sys.stdout", None),
        ):
            self.assertEqual(desktop.main(["--self-test"]), 0)
        self_test.assert_called_once_with()

    def test_self_test_failure_returns_two_and_writes_startup_log(self) -> None:
        folder = scratch_dir("desktop-self-test")
        self.addCleanup(remove_scratch, folder)
        with (
            mock.patch(
                "metriccontract.desktop.run_gui_self_test",
                side_effect=RuntimeError("synthetic self-test failure"),
            ),
            mock.patch.dict(
                os.environ, {"LOCALAPPDATA": str(folder), "XDG_STATE_HOME": str(folder)}
            ),
            mock.patch("sys.stderr", None),
        ):
            self.assertEqual(desktop.main(["--self-test"]), 2)
        log = folder / "metriccontract" / "startup-error.log"
        self.assertIn("synthetic self-test failure", log.read_text(encoding="utf-8"))
