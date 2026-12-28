from __future__ import annotations

import unittest
from unittest import mock

from metriccontract.errors import ScanError
from metriccontract.extract.scanner import expand_sql_paths, path_matches_patterns, scan_paths

from .helpers import remove_scratch, scratch_dir, write


class ScannerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("scanner")
        self.addCleanup(remove_scratch, self.root)

    def test_recursive_scan(self) -> None:
        write(self.root / "sql" / "a.sql", "SELECT SUM(x) AS s FROM t")
        write(self.root / "sql" / "nested" / "b.sql", "SELECT COUNT(*) AS c FROM t")
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(result.files_scanned, 2)
        self.assertEqual(len(result.candidates), 2)

    def test_glob_pattern(self) -> None:
        write(self.root / "sql" / "a.sql", "SELECT SUM(x) AS s FROM t")
        write(self.root / "other" / "b.sql", "SELECT SUM(y) AS s2 FROM t")
        paths = expand_sql_paths(["sql/**/*.sql"], base_dir=self.root)
        self.assertEqual([path.name for path in paths], ["a.sql"])

    def test_empty_directory_raises(self) -> None:
        with self.assertRaises(ScanError):
            scan_paths([self.root], base_dir=self.root)

    def test_invalid_dialect_raises(self) -> None:
        write(self.root / "a.sql", "SELECT 1")
        with self.assertRaises(ValueError):
            scan_paths([self.root], base_dir=self.root, dialect="not-a-dialect")

    def test_parse_error_becomes_issue_with_line(self) -> None:
        write(self.root / "bad.sql", "SELECT SUM(\nFROM t")
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(result.candidates, [])
        self.assertTrue(result.issues)
        self.assertGreaterEqual(result.issues[0].line, 1)
        self.assertEqual(result.issues[0].severity, "error")

    def test_unknown_parser_line_retains_legacy_value_without_claiming_location(self) -> None:
        write(self.root / "bad.sql", "SELECT 1")
        with mock.patch(
            "metriccontract.extract.scanner.parse_statements", side_effect=ValueError()
        ):
            result = scan_paths([self.root], base_dir=self.root)
        [issue] = result.issues
        self.assertEqual(issue.model_dump()["line"], 1)
        self.assertIsNone(issue.reported_line)

    def test_gbk_file_is_decoded_and_warned(self) -> None:
        write(
            self.root / "gbk.sql",
            "-- 中文注释\nSELECT SUM(x) AS s FROM t",
            encoding="gbk",
        )
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.issues[0].severity, "warn")
        self.assertIsNone(result.issues[0].reported_line)
        self.assertIn("GB18030", result.issues[0].message.upper())

    def test_statement_line_numbers(self) -> None:
        write(
            self.root / "multi.sql",
            "SELECT SUM(x) AS a FROM t;\n\nSELECT SUM(y) AS b FROM t;",
        )
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual([item.line for item in result.candidates], [1, 3])

    def test_duplicate_candidates_are_deduplicated(self) -> None:
        write(
            self.root / "dup.sql",
            "SELECT SUM(x) AS s FROM t; SELECT SUM(x) AS s FROM t;",
        )
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(len(result.candidates), 1)

    def test_same_alias_and_expression_can_have_different_models(self) -> None:
        write(
            self.root / "shared_alias.sql",
            "SELECT SUM(amount) AS total FROM orders; SELECT SUM(amount) AS total FROM refunds;",
        )
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(
            [item.fingerprint.model for item in result.candidates], ["orders", "refunds"]
        )

    def test_schema_ddl_is_ignored(self) -> None:
        write(self.root / "schema.sql", "CREATE TABLE t (id INT)")
        write(self.root / "metric.sql", "SELECT SUM(x) AS s FROM t")
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].fingerprint.metric, "s")

    def test_hidden_cache_directories_are_ignored(self) -> None:
        write(self.root / ".venv" / "a.sql", "SELECT SUM(x) AS s FROM t")
        write(self.root / "sql" / "a.sql", "SELECT SUM(x) AS s FROM t")
        paths = expand_sql_paths([self.root], base_dir=self.root)
        self.assertEqual([path.name for path in paths], ["a.sql"])

    def test_explicit_external_sql_is_not_filtered_by_root_ignored_dirs(self) -> None:
        base = self.root / "base"
        base.mkdir()
        external = write(
            self.root / "build" / "external.sql",
            "SELECT SUM(x) AS s FROM t",
        )
        paths = expand_sql_paths([external], base_dir=base)
        self.assertEqual(paths, [external.resolve()])

    def test_directory_scan_accepts_uppercase_sql_extension(self) -> None:
        write(self.root / "upper.SQL", "SELECT SUM(x) AS s FROM t")
        write(self.root / "nested" / "mixed.Sql", "SELECT COUNT(*) AS c FROM t")
        write(self.root / "lower.sql", "SELECT DISTINCT a AS d FROM t")
        names = sorted(path.name for path in expand_sql_paths([self.root], base_dir=self.root))
        self.assertEqual(names, ["lower.sql", "mixed.Sql", "upper.SQL"])

    def test_excluded_directories_are_not_scanned(self) -> None:
        write(self.root / "legacy" / "old.sql", "SELECT SUM(x) AS old FROM t")
        write(self.root / "sql" / "current.sql", "SELECT SUM(x) AS current FROM t")
        result = scan_paths(
            [self.root],
            base_dir=self.root,
            exclude_paths=["legacy/"],
        )
        self.assertEqual(result.files_scanned, 1)
        self.assertEqual(result.candidates[0].fingerprint.metric, "current")

    def test_path_pattern_matching_is_case_insensitive(self) -> None:
        path = self.root / "Legacy" / "Old.sql"
        self.assertTrue(
            path_matches_patterns(
                path,
                ["legacy/*.sql"],
                root=self.root,
            )
        )

    def test_source_is_relative_to_base(self) -> None:
        write(self.root / "sql" / "a.sql", "SELECT SUM(x) AS s FROM t")
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(result.candidates[0].source, "sql/a.sql")

    def test_empty_sql_file(self) -> None:
        write(self.root / "empty.sql", "")
        result = scan_paths([self.root], base_dir=self.root)
        self.assertEqual(result.candidates, [])
        self.assertEqual(result.issues, [])

    def test_multiple_statements_and_dialects(self) -> None:
        write(self.root / "a.sql", "SELECT SUM(x) AS s FROM t")
        result = scan_paths([self.root], base_dir=self.root, dialect="clickhouse")
        self.assertEqual(len(result.candidates), 1)


if __name__ == "__main__":
    unittest.main()
