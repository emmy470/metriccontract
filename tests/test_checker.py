from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from metriccontract.checker import (
    accept_baselines,
    build_init_contract,
    check_contract,
    init_from_path,
    init_from_paths,
)
from metriccontract.config import (
    ContractConfig,
    ExclusionsConfig,
    load_contract,
    write_contract_file,
)
from metriccontract.errors import ChangeError, ConfigError, ScanError
from metriccontract.extract.scanner import scan_paths
from metriccontract.models import (
    CORE_SEMANTIC_EXTRAS,
    JOIN_ORDER_KEY,
    JOIN_REPEATS_KEY,
    QUALIFY_KEY,
    SELECT_DISTINCT_KEY,
)

from .helpers import (
    clean_git_environment,
    commit_all,
    init_git_repo,
    remove_scratch,
    scratch_dir,
    write,
)

SQL = """
SELECT
    pay_date AS stat_date,
    SUM(paid_amount) AS gmv_daily
FROM demo_orders
WHERE pay_status = 'PAID'
GROUP BY pay_date;
"""


class CheckerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("checker")
        self.addCleanup(remove_scratch, self.root)
        context = clean_git_environment()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.sql = write(self.root / "sql" / "gmv.sql", SQL)

    def _contract(self, *, sql_paths: str = '  - "sql/**/*.sql"') -> str:
        return f"""
version: 1
sql_paths:
{sql_paths}
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
    baseline:
      fingerprint:
        model: demo_orders
        aggregate: sum
        expression: SUM(paid_amount)
        filters: ["pay_status = 'PAID'"]
        time_grain: day
        time_column: pay_date
        extras:
          metric.column_sources: ''
          metric.window_specs: '[]'
          query.group_by: '["`demo_orders`.pay_date"]'
          query.source_distinct: '{{}}'
          query.source_slice: '{{}}'
"""

    def test_check_contract_passes(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)
        self.assertEqual(report.scanned_files, 1)

    def test_legacy_join_and_unrecorded_group_require_read_only_review(self) -> None:
        write(
            self.sql,
            "SELECT SUM(o.amount) AS gmv_daily FROM orders o JOIN refunds r ON o.id = r.order_id",
        )
        legacy = """version: 1
defaults:
  dialect: postgres
sql_paths: [sql/gmv.sql]
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
    baseline:
      fingerprint:
        model: orders
        aggregate: sum
        expression: SUM(amount)
        joins: [join refunds ON o.id = r.order_id]
"""
        path = write(self.root / "metriccontract.yaml", legacy)
        original = path.read_bytes()
        (item,) = check_contract(path).items
        self.assertEqual(item.status, "drift")
        assert item.diff is not None
        changes = {change.field: change for change in item.diff.changes}
        self.assertEqual(set(changes), {f"extras.{key}" for key in CORE_SEMANTIC_EXTRAS})
        self.assertFalse(item.diff.has_breaking)
        for change in changes.values():
            self.assertEqual(change.severity, "warn")
            self.assertIsNone(change.before)
            self.assertIn("旧基线未记录", change.message)
        self.assertEqual(changes["extras.query.group_by"].after, "[]")
        preview = accept_baselines(path, dry_run=True, reason="复核原始 SQL")
        self.assertFalse(preview.written)
        (pending,) = preview.preview
        self.assertIn(
            {"field": "baseline.fingerprint.extras.query.group_by", "before": None, "after": "[]"},
            pending.fields,
        )
        self.assertEqual(path.read_bytes(), original)

        copy = write(self.root / "reviewed.yaml", legacy)
        self.assertTrue(accept_baselines(copy, reason="复核原始 SQL").written)
        self.assertEqual(check_contract(copy).counts()["pass"], 1)
        self.assertEqual(path.read_bytes(), original)

    def test_legacy_named_window_before_definition_tracking_is_not_confirmed_drift(self) -> None:
        write(
            self.sql,
            "SELECT SUM(amount) OVER region_window AS gmv_daily FROM orders "
            "WINDOW region_window AS (PARTITION BY region_id)",
        )
        legacy = """version: 1
defaults:
  dialect: postgres
sql_paths: [sql/gmv.sql]
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
    baseline:
      fingerprint:
        model: orders
        aggregate: sum
        expression: SUM(amount) OVER region_window
        extras:
          window.1.frame: DEFAULT
          metric.column_sources: ''
          query.group_by: '[]'
"""
        path = write(self.root / "metriccontract.yaml", legacy)
        original = path.read_bytes()
        (item,) = check_contract(path).items
        assert item.diff is not None
        self.assertEqual(
            {(change.field, change.severity, change.before) for change in item.diff.changes},
            {
                ("extras.metric.window_specs", "warn", None),
                ("extras.query.source_distinct", "warn", None),
                ("extras.query.source_slice", "warn", None),
            },
        )
        preview = accept_baselines(path, dry_run=True, reason="复核原始 SQL")
        self.assertFalse(preview.written)
        (pending,) = preview.preview
        expanded = next(
            change["after"]
            for change in pending.fields
            if change["field"] == "baseline.fingerprint.expression"
        )
        self.assertIn("PARTITION BY region_id", str(expanded))
        copy = write(self.root / "reviewed.yaml", legacy)
        self.assertTrue(accept_baselines(copy, reason="复核原始 SQL").written)
        self.assertEqual(check_contract(copy).counts()["pass"], 1)
        self.assertEqual(path.read_bytes(), original)

    def test_missing_sql_becomes_scan_issue_and_missing_metric(self) -> None:
        path = write(
            self.root / "metriccontract.yaml",
            self._contract(sql_paths='  - "missing/**/*.sql"').replace(
                "source: sql/gmv.sql", "source: missing/gmv.sql"
            ),
        )
        report = check_contract(path)
        self.assertTrue(report.scan_issues)
        self.assertEqual(report.counts()["missing"], 1)

    def test_unregistered_metric_can_be_hidden(self) -> None:
        write(
            self.root / "sql" / "extra.sql",
            "SELECT SUM(order_amount) AS extra_metric FROM demo_orders",
        )
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path, include_unregistered=False)
        self.assertEqual(report.counts()["new"], 0)

    def test_unregistered_metric_is_new(self) -> None:
        write(
            self.root / "sql" / "extra.sql",
            "SELECT SUM(order_amount) AS extra_metric FROM demo_orders",
        )
        path = write(self.root / "metriccontract.yaml", self._contract())
        report = check_contract(path)
        self.assertEqual(report.counts()["new"], 1)

    def test_same_alias_unregistered_in_other_files_and_same_source(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(
            self.root / "sql" / "extra_one.sql",
            "SELECT SUM(order_amount) AS gmv_daily FROM demo_orders",
        )
        write(
            self.root / "sql" / "extra_two.sql",
            "SELECT SUM(net_amount) AS gmv_daily FROM demo_orders",
        )
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)
        self.assertEqual(report.counts()["new"], 2)
        new_items = {item.metric: item for item in report.items if item.status == "new"}
        self.assertEqual(set(new_items), {"gmv_daily_2", "gmv_daily_3"})
        self.assertEqual(
            {item.source for item in new_items.values()},
            {"sql/extra_one.sql", "sql/extra_two.sql"},
        )
        for item in new_items.values():
            assert item.diff is not None
            self.assertEqual(item.diff.changes[0].field, "metric")
            self.assertIn("gmv_daily", item.diff.changes[0].message)

        write(self.sql, SQL + "\nSELECT SUM(gross_amount) AS gmv_daily FROM demo_orders;\n")
        report = check_contract(path, path_override=self.root / "sql" / "gmv.sql")
        self.assertEqual(
            {item.metric: item.status for item in report.items},
            {"gmv_daily": "pass", "gmv_daily_2": "new"},
        )

    def test_ambiguous_registered_candidates_are_not_also_new(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(
            self.sql,
            SQL.replace("paid_amount", "total_fee") + SQL.replace("paid_amount", "net_fee"),
        )
        report = check_contract(path)
        self.assertEqual(report.counts()["error"], 1)
        self.assertEqual(report.counts()["new"], 0)
        self.assertEqual([item.metric for item in report.items], ["gmv_daily"])

    def test_v090_contract_matches_same_file_aliases_without_optional_extras(self) -> None:
        gross = SQL.replace("paid_amount", "order_amount")
        write(self.sql, SQL + gross)
        path = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(self.sql, dialect="hive", output_path=path)
        optional = {JOIN_ORDER_KEY, JOIN_REPEATS_KEY, QUALIFY_KEY, SELECT_DISTINCT_KEY}
        for metric in contract.metrics:
            assert metric.baseline is not None
            fingerprint = metric.baseline.fingerprint
            metric.baseline.fingerprint = fingerprint.model_copy(
                update={
                    "extras": {
                        key: value
                        for key, value in fingerprint.extras.items()
                        if key not in optional
                    }
                }
            )
        write_contract_file(path, contract)
        self.assertEqual(check_contract(path).counts()["pass"], 2)

        write(self.sql, gross + SQL.replace("paid_amount", "net_amount"))
        items = {item.metric: item for item in check_contract(path).items}
        self.assertEqual(items["gmv_daily"].status, "drift")
        assert items["gmv_daily"].diff is not None
        self.assertEqual(
            [(change.field, change.severity.value) for change in items["gmv_daily"].diff.changes],
            [("expression", "warn")],
        )
        self.assertEqual(items["gmv_daily_2"].status, "pass")

    def test_v090_contract_reports_new_optional_semantics_as_unknown_warn(self) -> None:
        original = (
            "SELECT COUNT(*) AS gmv_daily FROM orders o "
            "LEFT JOIN refunds r ON o.id = r.order_id "
            "INNER JOIN channels c ON o.id = c.id"
        )
        reordered = (
            "SELECT COUNT(*) AS gmv_daily FROM orders o "
            "INNER JOIN channels c ON o.id = c.id "
            "LEFT JOIN refunds r ON o.id = r.order_id"
        )
        write(self.sql, original)
        path = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(self.sql, dialect="postgres", output_path=path)
        optional = {JOIN_ORDER_KEY, JOIN_REPEATS_KEY, QUALIFY_KEY, SELECT_DISTINCT_KEY}
        (metric,) = contract.metrics
        assert metric.baseline is not None
        fingerprint = metric.baseline.fingerprint
        metric.baseline.fingerprint = fingerprint.model_copy(
            update={
                "extras": {
                    key: value for key, value in fingerprint.extras.items() if key not in optional
                }
            }
        )
        write_contract_file(path, contract)
        original_contract = path.read_bytes()
        write(self.sql, reordered)

        report = check_contract(path)
        self.assertEqual(report.counts()["drift"], 1)
        (item,) = report.items
        assert item.diff is not None
        self.assertEqual(
            [(change.field, change.severity.value, change.before) for change in item.diff.changes],
            [(f"extras.{JOIN_ORDER_KEY}", "warn", None)],
        )
        self.assertIn("旧基线未记录", item.diff.changes[0].message)
        preview = accept_baselines(path, dry_run=True, reason="复核外连接顺序")
        self.assertEqual([change.metric for change in preview.preview], ["gmv_daily"])
        self.assertIn(
            f"baseline.fingerprint.extras.{JOIN_ORDER_KEY}",
            {field["field"] for field in preview.preview[0].fields},
        )
        self.assertEqual(path.read_bytes(), original_contract)

    def test_contract_without_paths_becomes_scan_issue(self) -> None:
        text = """
version: 1
metrics:
  - name: gmv_daily
    baseline:
      fingerprint:
        aggregate: sum
        expression: SUM(paid_amount)
"""
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertTrue(report.scan_issues)
        self.assertTrue(report.has_error)
        self.assertEqual(report.counts()["missing"], 0)
        self.assertEqual(report.counts()["error"], 1)

    def test_metric_without_baseline_is_new(self) -> None:
        text = """
version: 1
sql_paths:
  - "sql/**/*.sql"
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
"""
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertEqual(report.counts()["new"], 1)
        self.assertIsNotNone(report.items[0].diff)

    def test_excluded_metric_is_skipped_and_reported(self) -> None:
        path = write(
            self.root / "metriccontract.yaml",
            self._contract() + '\nexclude:\n  metrics:\n    - "gmv_*"\n',
        )
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 0)
        self.assertEqual(report.excluded_metrics, ["gmv_daily"])

    def test_excluded_path_does_not_report_missing_metric(self) -> None:
        legacy = write(self.root / "legacy" / "gmv.sql", SQL)
        self.sql.unlink()
        text = self._contract(sql_paths='  - "legacy/**/*.sql"').replace(
            "source: sql/gmv.sql",
            "source: legacy/gmv.sql",
        )
        path = write(
            self.root / "metriccontract.yaml",
            text + '\nexclude:\n  paths:\n    - "legacy/"\n',
        )
        report = check_contract(path)
        self.assertEqual(report.counts()["missing"], 0)
        self.assertEqual(report.excluded_metrics, ["gmv_daily"])
        self.assertFalse(report.has_error)
        self.assertTrue(legacy.exists())

    def test_excluded_unregistered_metric_is_not_new(self) -> None:
        write(
            self.root / "sql" / "debug.sql",
            "SELECT SUM(debug_value) AS debug_metric FROM demo_orders",
        )
        path = write(
            self.root / "metriccontract.yaml",
            self._contract() + '\nexclude:\n  metrics:\n    - "debug_*"\n',
        )
        report = check_contract(path)
        self.assertEqual(report.counts()["new"], 0)
        self.assertIn("debug_metric", report.excluded_metrics)

    def test_baseline_metric_name_is_replaced_by_contract_name(self) -> None:
        text = self._contract().replace(
            "      fingerprint:\n",
            "      fingerprint:\n        metric: old_name\n",
        )
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertEqual(report.counts()["pass"], 1)

    def test_missing_declared_source_does_not_fall_back_to_name(self) -> None:
        text = self._contract().replace("source: sql/gmv.sql", "source: other/gmv.sql")
        path = write(self.root / "metriccontract.yaml", text)
        report = check_contract(path)
        self.assertEqual(report.counts()["missing"], 1)
        self.assertEqual(report.items[0].source, "other/gmv.sql")
        self.assertFalse(accept_baselines(path).written)

    def test_contract_without_source_can_still_match_a_unique_alias(self) -> None:
        text = self._contract().replace("    source: sql/gmv.sql\n", "")
        report = check_contract(write(self.root / "metriccontract.yaml", text))
        self.assertEqual(report.counts()["pass"], 1)

    def test_build_init_contract_makes_names_unique(self) -> None:
        write(
            self.root / "sql" / "b.sql",
            "SELECT SUM(amount) AS gmv_daily FROM demo_orders",
        )
        scan = scan_paths([self.root / "sql"])
        contract = build_init_contract(
            scan,
            dialect="hive",
            output_path=self.root / "out" / "metriccontract.yaml",
        )
        names = [metric.name for metric in contract.metrics]
        self.assertEqual(names, ["gmv_daily", "gmv_daily_2"])
        config_path = self.root / "out" / "metriccontract.yaml"
        write_contract_file(config_path, contract)
        self.assertEqual(check_contract(config_path).counts()["pass"], 2)
        report = check_contract(config_path, path_override=self.sql)
        self.assertEqual(
            {item.metric: item.status for item in report.items},
            {"gmv_daily": "unscanned", "gmv_daily_2": "pass"},
        )
        result = accept_baselines(config_path, path_override=self.sql)
        self.assertEqual(result.skipped_out_of_scope, 1)
        self.assertEqual(result.skipped_missing, [])

    def test_same_file_aliases_follow_their_baselines_after_reordering(self) -> None:
        gross = SQL.replace("paid_amount", "order_amount")
        path = self.root / "metriccontract.yaml"
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                write(self.sql, SQL + gross)
                contract, _ = init_from_path(self.sql, dialect="hive", output_path=path)
                if legacy:
                    for metric in contract.metrics:
                        metric.sql_alias = None
                write_contract_file(path, contract)
                self.assertEqual(check_contract(path).counts()["pass"], 2)

                write(self.sql, gross.replace("order_amount", "gross_amount") + SQL)
                items = {item.metric: item for item in check_contract(path).items}
                self.assertEqual(items["gmv_daily"].status, "pass")
                self.assertEqual(items["gmv_daily_2"].status, "drift")
                diff = items["gmv_daily_2"].diff
                assert diff is not None
                self.assertEqual(diff.metric, "gmv_daily_2")
                self.assertEqual(diff.changes[0].after, "SUM(gross_amount)")

                result = accept_baselines(path, metric_patterns=["gmv_daily_2"])
                self.assertEqual(result.updated, ["gmv_daily_2"])
                second_metric = load_contract(path).metric("gmv_daily_2")
                assert second_metric is not None
                self.assertEqual(second_metric.sql_alias, "gmv_daily")
                self.assertEqual(check_contract(path).counts()["pass"], 2)

                write(self.sql, gross.replace("order_amount", "gross_amount"))
                items = {item.metric: item.status for item in check_contract(path).items}
                self.assertEqual(items, {"gmv_daily": "missing", "gmv_daily_2": "pass"})

    def test_same_file_aliases_can_converge_on_the_same_fingerprint(self) -> None:
        write(self.sql, SQL + SQL.replace("paid_amount", "order_amount"))
        path = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(self.sql, dialect="hive", output_path=path)
        write_contract_file(path, contract)
        write(self.sql, SQL + SQL)
        items = {item.metric: item.status for item in check_contract(path).items}
        self.assertEqual(items, {"gmv_daily": "pass", "gmv_daily_2": "drift"})
        self.assertEqual(accept_baselines(path).updated, ["gmv_daily_2"])
        self.assertEqual(check_contract(path).counts()["pass"], 2)
        write(self.sql, SQL)
        self.assertEqual(check_contract(path).counts()["error"], 2)

    def test_ambiguous_alias_refuses_selected_write_and_dry_run(self) -> None:
        write(self.sql, SQL + SQL.replace("paid_amount", "order_amount"))
        config = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(self.sql, dialect="hive", output_path=config)
        write_contract_file(config, contract)
        original = config.read_bytes()
        write(
            self.sql,
            SQL.replace("paid_amount", "total_fee") + SQL.replace("paid_amount", "net_fee"),
        )
        self.assertEqual(check_contract(config).counts()["error"], 2)
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(ScanError, "匹配有歧义"):
                accept_baselines(config, metric_patterns=["gmv_daily_2"], dry_run=dry_run)
        self.assertEqual(config.read_bytes(), original)

    def test_generated_suffix_and_sql_alias_can_share_the_same_name(self) -> None:
        numbered = SQL.replace("gmv_daily", "gmv_daily_2")
        gross = SQL.replace("paid_amount", "order_amount")
        write(self.sql, SQL + gross + numbered)
        path = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(self.sql, dialect="hive", output_path=path)
        self.assertEqual(
            [metric.name for metric in contract.metrics],
            ["gmv_daily", "gmv_daily_2", "gmv_daily_2_2"],
        )
        write_contract_file(path, contract)
        self.assertEqual(check_contract(path).counts()["pass"], 3)

        write(self.sql, SQL + numbered)
        items = {item.metric: item.status for item in check_contract(path).items}
        self.assertEqual(
            items, {"gmv_daily": "pass", "gmv_daily_2": "missing", "gmv_daily_2_2": "pass"}
        )

    def test_init_from_directory_and_file(self) -> None:
        contract, _ = init_from_path(
            self.root / "sql",
            dialect="hive",
            output_path=self.root / "metriccontract.yaml",
        )
        self.assertEqual(contract.sql_paths, ["sql/**/*.sql"])
        file_contract, _ = init_from_path(
            self.sql,
            dialect="hive",
            output_path=self.root / "single.yaml",
        )
        self.assertEqual(file_contract.sql_paths, ["sql/gmv.sql"])

    def test_init_from_multiple_paths_generates_combined_contract(self) -> None:
        extra = write(
            self.root / "more" / "refund.sql",
            "SELECT SUM(refund_amount) AS refund_daily FROM demo_orders",
        )
        contract, scan = init_from_paths(
            [self.root / "sql", extra],
            dialect="hive",
            output_path=self.root / "metriccontract.yaml",
        )
        self.assertEqual(contract.sql_paths, ["sql/**/*.sql", "more/refund.sql"])
        self.assertEqual(
            {metric.name for metric in contract.metrics}, {"gmv_daily", "refund_daily"}
        )
        self.assertEqual(scan.files_scanned, 2)

    def test_accept_updates_baseline_and_check_passes(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        result = accept_baselines(path, reason="已复核金额字段调整")
        self.assertEqual(result.updated, ["gmv_daily"])
        self.assertTrue(result.written)
        contract = load_contract(path)
        baseline = contract.metric("gmv_daily").baseline  # type: ignore[union-attr]
        assert baseline is not None
        self.assertEqual(baseline.reason, "已复核金额字段调整")
        self.assertIn("SUM(order_amount)", baseline.fingerprint.expression)
        self.assertEqual(check_contract(path).counts()["pass"], 1)

    def test_accept_write_failure_raises_config_error(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        with (
            mock.patch(
                "metriccontract.checker.write_contract_file",
                side_effect=OSError("磁盘已满"),
            ),
            self.assertRaises(ConfigError) as caught,
        ):
            accept_baselines(path)
        self.assertIn("无法写入契约文件", str(caught.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), self._contract())

    def test_accept_adds_missing_baseline(self) -> None:
        text = """
version: 1
sql_paths:
  - "sql/**/*.sql"
metrics:
  - name: gmv_daily
    source: sql/gmv.sql
"""
        path = write(self.root / "metriccontract.yaml", text)
        original = path.read_bytes()
        preview = accept_baselines(path, reason="首次登记", dry_run=True)
        (item,) = preview.preview
        self.assertEqual((item.metric, item.action), ("gmv_daily", "add"))
        self.assertIn(
            {"field": "baseline.reason", "before": None, "after": "首次登记"}, item.fields
        )
        self.assertEqual(path.read_bytes(), original)
        result = accept_baselines(path, reason="首次登记")
        self.assertEqual(result.added, ["gmv_daily"])
        self.assertTrue(result.written)
        self.assertEqual(check_contract(path).counts()["pass"], 1)

    def test_accept_dry_run_does_not_write(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        before = path.read_text(encoding="utf-8")
        result = accept_baselines(path, reason="preview", dry_run=True)
        self.assertEqual(result.updated, ["gmv_daily"])
        self.assertFalse(result.written)
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_accept_missing_metric_is_not_deleted(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        self.sql.unlink()
        result = accept_baselines(path)
        self.assertEqual(result.skipped_missing, ["gmv_daily"])
        self.assertFalse(result.written)
        self.assertIsNotNone(load_contract(path).metric("gmv_daily"))

    def test_accept_excluded_metric_is_not_written(self) -> None:
        path = write(
            self.root / "metriccontract.yaml",
            self._contract() + '\nexclude:\n  metrics:\n    - "gmv_*"\n',
        )
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        result = accept_baselines(path)
        self.assertEqual(result.excluded, ["gmv_daily"])
        self.assertFalse(result.written)

    def test_accept_parse_error_aborts_without_writing(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        write(self.sql, "SELECT SUM(\nFROM t")
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(ScanError):
            accept_baselines(path)
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def _two_metric_git_contract(self) -> tuple[Path, ContractConfig]:
        write(
            self.root / "sql" / "refund.sql",
            "SELECT SUM(refund_amount) AS refund_daily FROM demo_orders",
        )
        config = self.root / "metriccontract.yaml"
        contract, _ = init_from_path(
            self.root / "sql",
            dialect="hive",
            output_path=config,
        )
        write_contract_file(config, contract)
        init_git_repo(self.root)
        commit_all(self.root)
        return config, contract

    def test_changed_only_scans_only_modified_sql(self) -> None:
        config, _ = self._two_metric_git_contract()
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        report = check_contract(config, changed_only=True)
        self.assertEqual(report.scanned_files, 1)
        self.assertEqual(report.counts()["drift"], 1)
        self.assertEqual(report.counts()["missing"], 0)
        self.assertEqual(report.items[0].metric, "gmv_daily")

    def test_changed_only_detects_deleted_metric_source(self) -> None:
        config, _ = self._two_metric_git_contract()
        self.sql.unlink()
        report = check_contract(config, changed_only=True)
        self.assertEqual(report.scanned_files, 0)
        self.assertEqual(report.counts()["missing"], 1)
        self.assertEqual(
            next(item.metric for item in report.items if item.status == "missing"),
            "gmv_daily",
        )

    def test_changed_only_without_changed_sql_is_empty(self) -> None:
        config, _ = self._two_metric_git_contract()
        write(self.root / "README.md", "docs only")
        for scope in (None, self.sql, self.sql.parent, self.sql.parent / "**/*.sql"):
            with self.subTest(scope=scope):
                report = check_contract(config, path_override=scope, changed_only=True)
                self.assertFalse(report.has_error)
                self.assertEqual(report.scanned_files, 0)
                self.assertEqual(report.items, [])
                (notice,) = report.scan_issues
                self.assertEqual(notice.severity, "info")
                self.assertIn("没有变更的 SQL", notice.message)
                result = accept_baselines(config, path_override=scope, changed_only=True)
                self.assertEqual(result.skipped_out_of_scope, 2)
                self.assertFalse(result.written)

    def test_changed_deletion_in_explicit_file_and_globs(self) -> None:
        config, _ = self._two_metric_git_contract()
        self.sql.unlink()
        for scope in (self.sql, self.sql.parent / "gm*.sql", self.sql.parent / "**/*.sql"):
            with self.subTest(scope=scope):
                report = check_contract(config, path_override=scope, changed_only=True)
                self.assertFalse(report.has_error)
                self.assertEqual(report.scanned_files, 0)
                self.assertEqual(report.scan_issues, [])
                self.assertEqual(report.counts()["missing"], 1)
                result = accept_baselines(config, path_override=scope, changed_only=True)
                self.assertEqual(result.skipped_missing, ["gmv_daily"])
                self.assertFalse(result.written)

    def test_changed_partial_scope_preserves_unscanned_and_metric_filter(self) -> None:
        config, _ = self._two_metric_git_contract()
        write(self.sql, SQL.replace("paid_amount", "net_amount"))
        refund = self.sql.parent / "refund.sql"
        refund.unlink()
        report = check_contract(config, path_override=self.sql, changed_only=True)
        self.assertEqual(
            {item.metric: item.status for item in report.items},
            {"gmv_daily": "drift", "refund_daily": "unscanned"},
        )
        result = accept_baselines(
            config, path_override=self.sql, changed_only=True, metric_patterns=["refund_*"]
        )
        self.assertEqual(result.skipped_out_of_scope, 1)
        self.assertFalse(result.written)

    def test_changed_recursive_glob_respects_deleted_source_directory(self) -> None:
        nested = write(
            self.sql.parent / "nested" / "daily" / "orders.sql",
            "SELECT COUNT(*) AS order_total FROM demo_orders",
        )
        config, _ = self._two_metric_git_contract()
        nested.unlink()
        write(self.sql, SQL.replace("paid_amount", "net_amount"))
        for pattern, expected in (("*.sql", "unscanned"), ("**/*.sql", "missing")):
            with self.subTest(pattern=pattern):
                report = check_contract(
                    config, path_override=self.sql.parent / pattern, changed_only=True
                )
                self.assertEqual(report.scanned_files, 1)
                self.assertEqual(
                    {item.metric: item.status for item in report.items},
                    {"gmv_daily": "drift", "order_total": expected},
                )

    def test_changed_invalid_import_blocks_other_valid_updates(self) -> None:
        config, _ = self._two_metric_git_contract()
        original = config.read_bytes()
        write(self.sql, SQL.replace("paid_amount", "net_amount"))
        scope = [self.sql, self.sql.parent / "typo.sql"]
        report = check_contract(config, path_override=scope, changed_only=True)
        self.assertTrue(report.has_error)
        with self.assertRaisesRegex(ScanError, "typo.sql"):
            accept_baselines(config, path_override=scope, changed_only=True)
        self.assertEqual(config.read_bytes(), original)

    def test_changed_excluded_file_and_untracked_sql(self) -> None:
        config, contract = self._two_metric_git_contract()
        contract.exclude = ExclusionsConfig(paths=["sql/gmv.sql"])
        write_contract_file(config, contract)
        write(self.sql, "SELECT SUM( FROM ;")
        write(self.sql.parent / "extra.sql", "SELECT COUNT(*) AS extra FROM demo_orders")
        report = check_contract(config, changed_only=True)
        self.assertFalse(report.has_error)
        self.assertEqual(report.excluded_metrics, ["gmv_daily"])
        self.assertEqual(report.scanned_files, 1)
        self.assertEqual([(item.metric, item.status) for item in report.items], [("extra", "new")])
        excluded = check_contract(config, path_override=self.sql, changed_only=True)
        self.assertFalse(excluded.has_error)
        self.assertEqual(excluded.scanned_files, 0)
        self.assertEqual(excluded.excluded_metrics, ["gmv_daily"])
        result = accept_baselines(config, path_override=self.sql, changed_only=True)
        self.assertEqual(result.excluded, ["gmv_daily"])
        self.assertFalse(result.written)

    def test_changed_only_accept_updates_only_changed_metric(self) -> None:
        config, _ = self._two_metric_git_contract()
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        result = accept_baselines(config, changed_only=True, reason="只接受本次变更")
        self.assertEqual(result.updated, ["gmv_daily"])
        self.assertEqual(result.skipped_out_of_scope, 1)
        self.assertTrue(result.written)
        self.assertEqual(check_contract(config).counts()["pass"], 2)

    def test_changed_only_metric_without_source_uses_candidate_name(self) -> None:
        config = write(
            self.root / "metriccontract.yaml",
            self._contract().replace("    source: sql/gmv.sql\n", ""),
        )
        init_git_repo(self.root)
        commit_all(self.root)
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        report = check_contract(config, changed_only=True)
        self.assertEqual(report.counts()["drift"], 1)
        self.assertEqual(report.items[0].metric, "gmv_daily")

    def test_changed_only_outside_git_is_config_error(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        with (
            mock.patch.dict(
                os.environ,
                {"GIT_CEILING_DIRECTORIES": str(self.root.parent.resolve())},
            ),
            self.assertRaises(ChangeError),
        ):
            check_contract(path, changed_only=True)

    def test_changed_only_missing_git_is_config_error(self) -> None:
        path = write(self.root / "metriccontract.yaml", self._contract())
        original = path.read_bytes()
        with mock.patch(
            "metriccontract.changes.subprocess.run", side_effect=FileNotFoundError("git")
        ):
            with self.assertRaises(ChangeError):
                check_contract(path, changed_only=True)
            with self.assertRaises(ChangeError):
                accept_baselines(path, changed_only=True)
        self.assertEqual(path.read_bytes(), original)

    def test_accept_metric_filter_updates_only_selected(self) -> None:
        config, _ = self._two_metric_git_contract()
        write(self.sql, SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        write(
            self.root / "sql" / "refund.sql",
            "SELECT SUM(refund_fee) AS refund_daily FROM demo_orders",
        )
        result = accept_baselines(config, metric_patterns=["gmv_daily"])
        self.assertEqual(result.updated, ["gmv_daily"])
        report = check_contract(config)
        self.assertEqual(report.counts()["drift"], 1)
        by_metric = {item.metric: item for item in report.items}
        self.assertEqual(by_metric["gmv_daily"].status, "pass")
        self.assertEqual(by_metric["refund_daily"].status, "drift")


if __name__ == "__main__":
    unittest.main()
