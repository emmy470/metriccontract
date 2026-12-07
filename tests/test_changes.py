from __future__ import annotations

import os
import unittest
from unittest import mock

from metriccontract.changes import changed_paths, repository_root
from metriccontract.errors import ChangeError

from .helpers import (
    clean_git_environment,
    commit_all,
    init_git_repo,
    remove_scratch,
    run_git,
    scratch_dir,
    write,
)


class ChangesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("changes")
        self.addCleanup(remove_scratch, self.root)
        context = clean_git_environment()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def test_working_tree_changes_and_deletions(self) -> None:
        source = write(self.root / "sql" / "a.sql", "SELECT 1")
        other = write(self.root / "sql" / "b.sql", "SELECT 2")
        init_git_repo(self.root)
        commit_all(self.root)
        write(source, "SELECT 3")
        other.unlink()
        paths = changed_paths(None, base_dir=self.root)
        self.assertEqual(
            {path.relative_to(self.root).as_posix() for path in paths},
            {"sql/a.sql", "sql/b.sql"},
        )

    def test_base_ref_changes(self) -> None:
        source = write(self.root / "sql" / "a.sql", "SELECT 1")
        init_git_repo(self.root)
        commit_all(self.root, "initial")
        write(source, "SELECT 2")
        commit_all(self.root, "change")
        paths = changed_paths("HEAD~1", base_dir=self.root)
        self.assertIn(source.resolve(), paths)

    def test_untracked_file_is_included(self) -> None:
        write(self.root / "a.sql", "SELECT 1")
        init_git_repo(self.root)
        commit_all(self.root)
        untracked = write(self.root / "b.sql", "SELECT 2")
        self.assertIn(untracked.resolve(), changed_paths(None, base_dir=self.root))

    def test_repository_without_head_returns_index_and_untracked(self) -> None:
        indexed = write(self.root / "a.sql", "SELECT 1")
        untracked = write(self.root / "b.sql", "SELECT 2")
        init_git_repo(self.root)
        run_git(["add", "a.sql"], cwd=self.root)
        paths = changed_paths(None, base_dir=self.root)
        self.assertIn(indexed.resolve(), paths)
        self.assertIn(untracked.resolve(), paths)

    def test_nested_base_dir_still_uses_repository_root(self) -> None:
        write(self.root / "sql" / "a.sql", "SELECT 1")
        init_git_repo(self.root)
        commit_all(self.root)
        self.assertEqual(repository_root(self.root / "sql"), self.root.resolve())

    def test_non_git_directory_is_rejected(self) -> None:
        with (
            mock.patch.dict(
                os.environ,
                {"GIT_CEILING_DIRECTORIES": str(self.root.parent.resolve())},
            ),
            self.assertRaises(ChangeError),
        ):
            changed_paths(None, base_dir=self.root)


if __name__ == "__main__":
    unittest.main()
