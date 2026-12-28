from __future__ import annotations

import json
import os
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from metriccontract.cli import _cmd_gui, main

from .helpers import (
    clean_git_environment,
    commit_all,
    init_git_repo,
    remove_scratch,
    run_cli,
    scratch_dir,
    write,
)

GMV_SQL = """
SELECT
    pay_date AS stat_date,
    SUM(paid_amount) AS gmv_daily
FROM demo_orders
WHERE pay_status = 'PAID'
  AND dt >= '2020-01-01'
GROUP BY pay_date;
"""


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("cli")
        self.addCleanup(remove_scratch, self.root)
        context = clean_git_environment()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.sql = self.root / "sql" / "gmv.sql"

    def _init(self) -> None:
        write(self.sql, GMV_SQL)
        result = run_cli(
            ["init", "--path", "sql", "--out", "metriccontract.yaml"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue((self.root / "metriccontract.yaml").exists())

    def test_help_lists_commands(self) -> None:
        result = run_cli(["--help"], cwd=self.root)
        self.assertEqual(result.returncode, 0)
        for command in ("init", "check", "accept", "gui", "diff", "report"):
            self.assertIn(command, result.stdout)

    def test_gui_help_lists_runtime_check(self) -> None:
        result = run_cli(["gui", "--help"], cwd=self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("--check-runtime", result.stdout)
        self.assertIn("--path", result.stdout)

    def test_no_arguments_opens_gui(self) -> None:
        with mock.patch("metriccontract.cli._cmd_gui", return_value=0) as command:
            self.assertEqual(main([]), 0)
        args = command.call_args.args[0]
        self.assertEqual(args.config, "metriccontract.yaml")
        self.assertEqual(args.path, [])

    def test_gui_runtime_check_reports_version(self) -> None:
        result = run_cli(["gui", "--check-runtime"], cwd=self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Tkinter", result.stdout)

    def test_gui_command_reports_runtime_failure(self) -> None:
        args = mock.Mock(check_runtime=True)
        with mock.patch(
            "metriccontract.gui.gui_runtime_check",
            side_effect=RuntimeError("no display"),
        ):
            self.assertEqual(_cmd_gui(args), 2)

    def test_gui_command_reports_start_failure(self) -> None:
        args = mock.Mock(check_runtime=False, config="metriccontract.yaml", path=[])
        with mock.patch(
            "metriccontract.gui.run_gui",
            side_effect=RuntimeError("no display"),
        ):
            self.assertEqual(_cmd_gui(args), 2)

    def test_init_empty_directory_has_friendly_message(self) -> None:
        result = run_cli(["init", "--path", "."], cwd=self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("未找到", result.stderr)
        self.assertFalse((self.root / "metriccontract.yaml").exists())

    def test_init_writes_candidate_contract(self) -> None:
        self._init()
        text = (self.root / "metriccontract.yaml").read_text(encoding="utf-8")
        self.assertIn("gmv_daily", text)
        self.assertIn("baseline:", text)

    def test_init_refuses_to_overwrite(self) -> None:
        self._init()
        result = run_cli(
            ["init", "--path", "sql", "--out", "metriccontract.yaml"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("已存在", result.stderr)

    def test_init_does_not_write_a_partial_contract(self) -> None:
        source = write(
            self.root / "sql" / "orders.sql", "SELECT COUNT(*) AS orders_count FROM orders;"
        )
        self._init()
        baseline = self.root / "metriccontract.yaml"
        original = baseline.read_bytes()
        self.assertIn(b"orders_count", original)
        write(source, "SELECT COUNT( FROM ;")

        for output, options in (
            ("new.yaml", []),
            (baseline.name, ["--force"]),
            ("preview.yaml", ["--dry-run"]),
        ):
            with self.subTest(output=output, options=options):
                result = run_cli(
                    ["init", "--path", "sql", "--out", output, *options], cwd=self.root
                )
                self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
                self.assertIn("sql/orders.sql:1: SQL 解析失败", result.stderr)
                self.assertEqual(baseline.read_bytes(), original)
                if output != baseline.name:
                    self.assertFalse((self.root / output).exists())

    def test_init_dry_run_does_not_write(self) -> None:
        write(self.sql, GMV_SQL)
        result = run_cli(
            ["init", "--path", "sql", "--out", "dry.yaml", "--dry-run"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("gmv_daily", result.stdout)
        self.assertFalse((self.root / "dry.yaml").exists())

    def test_check_passes_after_init(self) -> None:
        self._init()
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("未发现口径漂移", result.stdout)

    def test_check_markdown_redirect_stays_utf8_under_gbk(self) -> None:
        self._init()
        command = ["check", "--config", "metriccontract.yaml", "--format", "markdown"]
        unchanged = run_cli(command, cwd=self.root, stdio_encoding="gbk")
        self.assertEqual(unchanged.returncode, 0, unchanged.stderr)
        self.assertIn("✅", unchanged.stdout)

        write(self.sql, GMV_SQL.replace("'PAID'", "'REFUNDED'"))
        changed = run_cli(command, cwd=self.root, stdio_encoding="gbk")
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertIn("filters", changed.stdout)
        self.assertIn("gmv_daily", changed.stdout)

    def test_check_filter_change_returns_one(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("pay_status = 'PAID'", "pay_status IN ('PAID','SHIPPED')"))
        result = run_cli(["check", "--format", "markdown"], cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("filters", result.stdout)
        self.assertIn("BREAKING", result.stdout)

    def test_check_time_grain_change_returns_one(self) -> None:
        self._init()
        write(
            self.sql,
            GMV_SQL.replace("GROUP BY pay_date", "GROUP BY date_trunc('week', pay_date)"),
        )
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("time_grain", result.stdout)

    def test_group_dimensions_block_at_breaking_threshold(self) -> None:
        sql = "SELECT SUM(amount) AS revenue FROM orders GROUP BY region_id"
        write(self.sql, sql)
        init = run_cli(["init", "--path", "sql"], cwd=self.root)
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        write(self.sql, sql.replace("region_id", "channel_id"))
        checked = run_cli(["check", "--fail-on", "breaking", "--format", "json"], cwd=self.root)
        self.assertEqual(checked.returncode, 1, checked.stderr + checked.stdout)
        (change,) = json.loads(checked.stdout)["items"][0]["diff"]["changes"]
        self.assertEqual(
            (change["field"], change["severity"]), ("extras.query.group_by", "breaking")
        )

    def test_join_column_drift_is_distinct_from_unresolved_owner(self) -> None:
        sql = "SELECT SUM(o.amount) AS revenue FROM orders o JOIN refunds r ON o.id = r.order_id"
        write(self.sql, sql)
        init = run_cli(["init", "--path", "sql", "--dialect", "postgres"], cwd=self.root)
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        baseline = self.root / "metriccontract.yaml"
        original = baseline.read_bytes()
        write(self.sql, sql.replace("SUM(o.amount)", "SUM(r.amount)"))
        checked = run_cli(["check", "--format", "json"], cwd=self.root)
        self.assertEqual(checked.returncode, 1, checked.stderr + checked.stdout)
        (change,) = json.loads(checked.stdout)["items"][0]["diff"]["changes"]
        self.assertEqual(
            (change["field"], change["severity"]), ("extras.metric.column_sources", "warn")
        )
        self.assertIn("orders", change["before"])
        self.assertIn("refunds", change["after"])

        write(self.sql, sql.replace("SUM(o.amount)", "SUM(amount)"))
        unknown = run_cli(["check", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(unknown.returncode, 2, unknown.stderr + unknown.stdout)
        self.assertIn("无法确定列归属", unknown.stdout)
        preview = run_cli(["accept", "--dry-run", "--format", "json"], cwd=self.root)
        self.assertEqual(preview.returncode, 2, preview.stderr + preview.stdout)
        self.assertFalse(preview.stdout)
        self.assertEqual(baseline.read_bytes(), original)

    def test_source_row_changes_block_at_breaking_threshold(self) -> None:
        sql = (
            "WITH selected_orders AS (SELECT DISTINCT order_id, amount FROM orders "
            "ORDER BY order_id LIMIT 10) "
            "SELECT SUM(amount) AS revenue FROM selected_orders"
        )
        write(self.sql, sql)
        init = run_cli(["init", "--path", "sql", "--dialect", "postgres"], cwd=self.root)
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        write(self.sql, sql.replace("DISTINCT ", "").replace("LIMIT 10", "LIMIT 20"))
        checked = run_cli(["check", "--fail-on", "breaking", "--format", "json"], cwd=self.root)
        self.assertEqual(checked.returncode, 1, checked.stderr + checked.stdout)
        changes = json.loads(checked.stdout)["items"][0]["diff"]["changes"]
        self.assertEqual(
            {(change["field"], change["severity"]) for change in changes},
            {
                ("extras.query.source_distinct", "breaking"),
                ("extras.query.source_slice", "breaking"),
            },
        )

    def test_named_window_drift_and_undefined_reference_have_distinct_exit_codes(self) -> None:
        sql = (
            "SELECT SUM(amount) OVER region_window AS running FROM orders "
            "WINDOW region_window AS (PARTITION BY region_id)"
        )
        write(self.sql, sql)
        init = run_cli(["init", "--path", "sql", "--dialect", "postgres"], cwd=self.root)
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        baseline = self.root / "metriccontract.yaml"
        original = baseline.read_bytes()
        write(self.sql, sql.replace("region_id", "channel_id"))
        checked = run_cli(["check", "--format", "json"], cwd=self.root)
        self.assertEqual(checked.returncode, 1, checked.stderr + checked.stdout)
        changes = json.loads(checked.stdout)["items"][0]["diff"]["changes"]
        self.assertIn(
            ("extras.metric.window_specs", "warn"),
            {(change["field"], change["severity"]) for change in changes},
        )

        write(self.sql, sql.replace("OVER region_window", "OVER undefined_window"))
        unknown = run_cli(["check", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(unknown.returncode, 2, unknown.stderr + unknown.stdout)
        self.assertIn("找不到命名窗口", unknown.stdout)
        pending = run_cli(["accept", "--dry-run", "--format", "json"], cwd=self.root)
        self.assertEqual(pending.returncode, 2, pending.stderr + pending.stdout)
        self.assertEqual(pending.stdout, "")
        self.assertEqual(baseline.read_bytes(), original)

    def test_check_whitespace_only_change_passes(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM( paid_amount )"))
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_check_invalid_config_returns_two(self) -> None:
        write(self.root / "metriccontract.yaml", "version: [")
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("错误", result.stderr)

    def test_check_union_cte_returns_two(self) -> None:
        self._init()
        write(
            self.sql,
            "WITH all_orders AS ("
            "SELECT order_id, paid_amount FROM demo_orders WHERE pay_status = 'PAID' "
            "UNION ALL "
            "SELECT order_id, paid_amount FROM archived_orders WHERE pay_status = 'PAID'"
            ") "
            "SELECT SUM(paid_amount) AS gmv_daily FROM all_orders;",
        )
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("UNION", result.stdout + result.stderr)

    def test_check_ignores_unrelated_cte_but_rejects_a_used_union(self) -> None:
        select = "SELECT SUM(amount) AS revenue FROM "
        write(self.sql, f"CREATE VIEW totals AS {select}orders;")
        init = run_cli(["init", "--path", "sql", "--dialect", "postgres"], cwd=self.root)
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        cte = (
            "CREATE VIEW totals AS WITH combined AS ("
            "SELECT amount FROM online_orders UNION ALL SELECT amount FROM store_orders"
            "), unused AS (SELECT amount FROM combined) "
        )
        command = ["check", "--format", "json"]

        write(self.sql, f"{cte}{select}orders;")
        unaffected = run_cli(command, cwd=self.root)
        self.assertEqual(unaffected.returncode, 0, unaffected.stderr + unaffected.stdout)
        report = json.loads(unaffected.stdout)
        self.assertEqual(
            [(item["metric"], item["status"]) for item in report["items"]], [("revenue", "pass")]
        )
        self.assertEqual(report["scan_issues"], [])

        write(self.sql, f"{cte}{select}unused;")
        dependent = run_cli([*command, "--fail-on", "never"], cwd=self.root)
        self.assertEqual(dependent.returncode, 2, dependent.stderr + dependent.stdout)
        report = json.loads(dependent.stdout)
        self.assertEqual(report["items"][0]["status"], "error")
        self.assertIn("UNION", report["scan_issues"][0]["message"])

    def test_check_cte_inner_filter_change_returns_one(self) -> None:
        write(
            self.sql,
            "WITH base AS ("
            "SELECT order_id, paid_amount, pay_date FROM demo_orders "
            "WHERE pay_status = 'PAID' AND dt >= '2020-01-01'"
            ") "
            "SELECT pay_date AS stat_date, SUM(paid_amount) AS gmv_daily "
            "FROM base GROUP BY pay_date;",
        )
        init = run_cli(
            ["init", "--path", "sql", "--out", "metriccontract.yaml"],
            cwd=self.root,
        )
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        write(
            self.sql,
            self.sql.read_text(encoding="utf-8").replace(
                "pay_status = 'PAID'", "pay_status = 'REFUNDED'"
            ),
        )
        result = run_cli(["check", "--format", "markdown"], cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("filters", result.stdout)

    def test_check_rolling_window_change_returns_one(self) -> None:
        write(
            self.sql,
            "SELECT SUM(paid_amount) AS gmv_daily FROM demo_orders "
            "WHERE dt >= date_sub(current_date, 30);",
        )
        init = run_cli(
            ["init", "--path", "sql", "--out", "metriccontract.yaml"],
            cwd=self.root,
        )
        self.assertEqual(init.returncode, 0, init.stderr + init.stdout)
        write(
            self.sql,
            "SELECT SUM(paid_amount) AS gmv_daily FROM demo_orders "
            "WHERE dt >= date_sub(current_date, 7);",
        )
        result = run_cli(["check", "--format", "markdown"], cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("time_grain", result.stdout)

    def test_check_missing_metric_returns_one(self) -> None:
        self._init()
        self.sql.unlink()
        result = run_cli(["check"], cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("缺失", result.stdout)

    def test_check_unregistered_metric_is_info(self) -> None:
        self._init()
        write(
            self.root / "sql" / "extra.sql",
            "SELECT SUM(order_amount) AS extra_metric FROM demo_orders",
        )
        result = run_cli(["check", "--format", "json"], cwd=self.root)
        payload = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(payload["summary"]["items"]["new"], 1)

    def test_accept_updates_baseline_and_check_passes(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        accepted = run_cli(
            ["accept", "--reason", "已复核金额字段调整"],
            cwd=self.root,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr + accepted.stdout)
        self.assertIn("更新基线: gmv_daily", accepted.stdout)
        checked = run_cli(["check"], cwd=self.root)
        self.assertEqual(checked.returncode, 0, checked.stderr + checked.stdout)
        config = (self.root / "metriccontract.yaml").read_text(encoding="utf-8")
        self.assertIn("已复核金额字段调整", config)

    def test_accept_updates_json_contract_without_corrupting_format(self) -> None:
        write(self.sql, GMV_SQL)
        initial = run_cli(
            ["init", "--path", "sql", "--out", "metriccontract.json"],
            cwd=self.root,
        )
        self.assertEqual(initial.returncode, 0, initial.stderr + initial.stdout)
        config_path = self.root / "metriccontract.json"
        self.assertEqual(json.loads(config_path.read_text(encoding="utf-8"))["version"], 1)
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        accepted = run_cli(
            [
                "accept",
                "--config",
                "metriccontract.json",
                "--reason",
                "JSON 契约复核",
            ],
            cwd=self.root,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr + accepted.stdout)
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["metrics"][0]["baseline"]["reason"], "JSON 契约复核")
        checked = run_cli(["check", "--config", "metriccontract.json"], cwd=self.root)
        self.assertEqual(checked.returncode, 0, checked.stderr + checked.stdout)

    def test_accept_dry_run_does_not_write(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        before = (self.root / "metriccontract.yaml").read_text(encoding="utf-8")
        result = run_cli(["accept", "--dry-run"], cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("dry-run", result.stdout)
        self.assertEqual(
            (self.root / "metriccontract.yaml").read_text(encoding="utf-8"),
            before,
        )

    def test_accept_dry_run_json_previews_selected_baseline_fields(self) -> None:
        secondary = write(
            self.root / "sql" / "orders.sql", "SELECT COUNT(*) AS orders FROM orders;"
        )
        self._init()
        baseline = self.root / "metriccontract.yaml"
        original = baseline.read_bytes()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        write(secondary, "SELECT COUNT(*) AS orders FROM orders WHERE confirmed = 1;")
        result = run_cli(
            [
                "accept",
                "--dry-run",
                "--format",
                "json",
                "--metric",
                "gmv_daily",
                "--reason",
                "核对旧契约",
            ],
            cwd=self.root,
            stdio_encoding="gbk",
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        preview = json.loads(result.stdout)
        self.assertEqual(preview["version"], 1)
        self.assertFalse(preview["written"])
        (item,) = preview["changes"]
        self.assertEqual(
            (item["action"], item["metric"], item["source"]), ("update", "gmv_daily", "sql/gmv.sql")
        )
        fields = {change["field"]: (change["before"], change["after"]) for change in item["fields"]}
        self.assertEqual(
            fields["baseline.fingerprint.expression"], ("SUM(paid_amount)", "SUM(order_amount)")
        )
        self.assertEqual(fields["baseline.reason"][1], "核对旧契约")
        self.assertEqual(baseline.read_bytes(), original)

    def test_accept_json_requires_dry_run_and_rejects_scan_errors(self) -> None:
        self._init()
        baseline = self.root / "metriccontract.yaml"
        original = baseline.read_bytes()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        args = ["accept", "--format", "json"]
        without_preview = run_cli(args, cwd=self.root)
        self.assertEqual(without_preview.returncode, 2, without_preview.stderr)
        self.assertIn("--dry-run", without_preview.stderr)
        self.assertEqual(baseline.read_bytes(), original)

        write(self.root / "sql" / "broken.sql", "SELECT COUNT( FROM ;")
        blocked = run_cli([*args, "--dry-run"], cwd=self.root)
        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        self.assertIn("broken.sql:1", blocked.stderr)
        self.assertFalse(blocked.stdout)
        self.assertEqual(baseline.read_bytes(), original)

    def test_accept_metric_without_match_returns_two(self) -> None:
        self._init()
        result = run_cli(["accept", "--metric", "missing_*"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("没有匹配", result.stderr)

    def test_base_ref_requires_changed(self) -> None:
        self._init()
        result = run_cli(["check", "--base-ref", "HEAD"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--changed", result.stderr)

    def test_changed_outside_git_returns_two(self) -> None:
        self._init()
        with mock.patch.dict(
            os.environ,
            {"GIT_CEILING_DIRECTORIES": str(self.root.parent.resolve())},
        ):
            result = run_cli(["check", "--changed"], cwd=self.root)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Git", result.stderr)

    def test_check_json_format(self) -> None:
        self._init()
        result = run_cli(["check", "--format", "json"], cwd=self.root)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["summary"]["items"]["pass"], 1)
        self.assertEqual(payload["items"][0]["metric"], "gmv_daily")

    def test_check_fail_on_breaking_ignores_warn(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        result = run_cli(["check", "--fail-on", "breaking"], cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("expression", result.stdout)

    def test_diff_identical_fingerprints(self) -> None:
        base = write(
            self.root / "base.yaml",
            "metric: m\naggregate: sum\nexpression: sum(x)\n",
        )
        head = write(
            self.root / "head.yaml",
            "metric: m\naggregate: sum\nexpression: sum(x)\n",
        )
        result = run_cli(["diff", "--base", str(base), "--head", str(head)], cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_diff_changed_filter_returns_one(self) -> None:
        base = write(
            self.root / "base.yaml",
            'metric: m\naggregate: sum\nexpression: sum(x)\nfilters: ["a = 1"]\n',
        )
        head = write(
            self.root / "head.yaml",
            'metric: m\naggregate: sum\nexpression: sum(x)\nfilters: ["a = 1", "b = 2"]\n',
        )
        result = run_cli(
            ["diff", "--base", str(base), "--head", str(head), "--format", "markdown"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("filters", result.stdout)
        self.assertIn("BREAKING", result.stdout)

    def test_diff_duplicate_metric_names_returns_two(self) -> None:
        base = write(
            self.root / "base.yaml",
            "fingerprints:\n"
            "  - metric: m\n    aggregate: sum\n    expression: sum(x)\n"
            "  - metric: m\n    aggregate: sum\n    expression: sum(y)\n",
        )
        head = write(
            self.root / "head.yaml",
            "metric: m\naggregate: sum\nexpression: sum(x)\n",
        )
        result = run_cli(["diff", "--base", str(base), "--head", str(head)], cwd=self.root)
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        self.assertIn("重复", result.stderr)
        self.assertNotIn("Traceback", result.stderr + result.stdout)

    def test_init_write_failure_returns_two_without_traceback(self) -> None:
        write(self.sql, GMV_SQL)
        blocked = self.root / "blocked-output"
        blocked.mkdir()
        result = run_cli(
            ["init", "--path", "sql", "--out", blocked.name, "--force"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        self.assertIn("无法写入契约文件", result.stderr)
        self.assertNotIn("Traceback", result.stderr + result.stdout)
        self.assertEqual(list(self.root.glob(f".{blocked.name}.*")), [])

    def test_ci_reports_share_stdout_file_and_threshold_semantics(self) -> None:
        self._init()
        sql = "SELECT 1;\n-- 这是第二个语句\n" + GMV_SQL.replace("paid_amount", "net_amount")
        write(self.sql, sql)
        write(self.sql.parent / "新增 指标.sql", "SELECT COUNT(*) AS added FROM demo_orders;")
        for fmt, suffix in (("junit", "xml"), ("sarif", "sarif")):
            with self.subTest(fmt=fmt):
                checked = run_cli(
                    ["check", "--format", fmt, "--fail-on", "breaking"],
                    cwd=self.root,
                    stdio_encoding="gbk",
                )
                self.assertEqual(checked.returncode, 0, checked.stderr)
                exported = run_cli(
                    ["report", "--format", fmt, "--out", "验收报告", "--fail-on", "warn"],
                    cwd=self.root,
                )
                self.assertEqual(exported.returncode, 1, exported.stderr)
                path = self.root / "验收报告" / f"metriccontract-report.{suffix}"
                self.assertEqual(path.read_text(encoding="utf-8"), checked.stdout)
                self.assertIn("新增 指标.sql", checked.stdout)
                if fmt == "junit":
                    suite = ET.fromstring(checked.stdout)
                    self.assertEqual(suite.get("failures"), "1")
                    self.assertEqual(suite.get("skipped"), "1")
                else:
                    [run] = json.loads(checked.stdout)["runs"]
                    self.assertTrue(run["invocations"][0]["executionSuccessful"])
                    drift, added = run["results"]
                    self.assertEqual(drift["level"], "warning")
                    self.assertEqual(
                        drift["locations"][0]["physicalLocation"],
                        {"artifactLocation": {"uri": "sql/gmv.sql"}, "region": {"startLine": 4}},
                    )
                    self.assertEqual(added["ruleId"], "metriccontract.new")
                    self.assertEqual(
                        added["locations"][0]["physicalLocation"]["region"], {"startLine": 1}
                    )

    def test_ci_reports_replace_success_when_contract_is_unreadable(self) -> None:
        self._init()
        for fmt, suffix in (("junit", "xml"), ("sarif", "sarif")):
            with self.subTest(fmt=fmt):
                args = ["report", "--format", fmt, "--out", "reports", "--fail-on", "never"]
                path = self.root / "reports" / f"metriccontract-report.{suffix}"
                self.assertEqual(run_cli(args, cwd=self.root).returncode, 0)
                original = path.read_text(encoding="utf-8")
                failed = run_cli([*args, "--config", "missing.yaml"], cwd=self.root)
                self.assertEqual(failed.returncode, 2, failed.stdout + failed.stderr)
                self.assertIn("missing.yaml", failed.stderr)
                document = path.read_text(encoding="utf-8")
                self.assertNotEqual(original, document)
                self.assertIn("missing.yaml", document)
                if fmt == "junit":
                    self.assertEqual(ET.fromstring(original).get("errors"), "0")
                    self.assertEqual(ET.fromstring(document).get("errors"), "1")
                else:
                    self.assertEqual(json.loads(original)["runs"][0]["results"], [])
                    [run] = json.loads(document)["runs"]
                    self.assertFalse(run["invocations"][0]["executionSuccessful"])
                    [error] = run["results"]
                    self.assertEqual(error["level"], "error")
                    self.assertNotIn("locations", error)

    def test_ci_formats_preserve_sql_parse_error_and_line(self) -> None:
        self._init()
        write(self.sql, "-- 首行\n\nSELECT COUNT( FROM ;")
        args = ["check", "--fail-on", "never", "--format"]
        junit = run_cli([*args, "junit"], cwd=self.root)
        self.assertEqual(junit.returncode, 2, junit.stderr)
        cases = ET.fromstring(junit.stdout).findall(".//testcase")
        self.assertEqual(len(cases), 2)
        self.assertTrue(all(case.find("error") is not None for case in cases))
        sarif = run_cli([*args, "sarif"], cwd=self.root)
        self.assertEqual(sarif.returncode, 2, sarif.stderr)
        [run] = json.loads(sarif.stdout)["runs"]
        metric, issue = run["results"]
        self.assertEqual(metric["properties"]["status"], "error")
        self.assertNotIn("locations", metric)
        self.assertIn("SQL 解析失败", issue["message"]["text"])
        self.assertEqual(
            issue["locations"][0]["physicalLocation"],
            {"artifactLocation": {"uri": "sql/gmv.sql"}, "region": {"startLine": 3}},
        )

    def test_ci_decode_error_does_not_claim_a_first_line(self) -> None:
        self._init()
        self.sql.write_bytes(b"\xff")
        for fmt in ("junit", "sarif"):
            with self.subTest(fmt=fmt):
                result = run_cli(["check", "--format", fmt], cwd=self.root)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("无法解码 SQL 文件", result.stdout)
                self.assertNotIn("gmv.sql:1", result.stdout)
                if fmt == "sarif":
                    metric, scan = json.loads(result.stdout)["runs"][0]["results"]
                    self.assertNotIn("locations", metric)
                    self.assertEqual(
                        scan["locations"][0]["physicalLocation"],
                        {"artifactLocation": {"uri": "sql/gmv.sql"}},
                    )
        legacy = run_cli(["check", "--format", "json"], cwd=self.root)
        [issue] = json.loads(legacy.stdout)["scan_issues"]
        self.assertEqual(set(issue), {"source", "line", "severity", "message"})
        self.assertEqual(issue["line"], 1)

    def test_sarif_does_not_treat_a_scope_directory_as_a_sql_file(self) -> None:
        work = self.root / "项目.sql"
        write(work / "metriccontract.yaml", "version: 1\nmetrics: []\n")
        result = run_cli(["check", "--path", "absent.sql", "--format", "sarif"], cwd=work)
        self.assertEqual(result.returncode, 2, result.stderr)
        [issue] = json.loads(result.stdout)["runs"][0]["results"]
        self.assertEqual(issue["ruleId"], "metriccontract.scan")
        self.assertNotIn("locations", issue)

    def test_diff_ci_formats_do_not_invent_sql_sources(self) -> None:
        write(self.root / "before.yaml", "metric: old\nexpression: sum(amount)\n")
        write(self.root / "after.yaml", "metric: current\nexpression: sum(amount)\n")
        args = ["diff", "--base", "before.yaml", "--head", "after.yaml", "--format"]
        junit = run_cli([*args, "junit", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(junit.returncode, 0, junit.stderr)
        root = ET.fromstring(junit.stdout)
        self.assertEqual(root.get("failures"), "1")
        self.assertEqual(root.get("skipped"), "1")
        sarif = run_cli([*args, "sarif"], cwd=self.root)
        self.assertEqual(sarif.returncode, 1, sarif.stderr)
        results = json.loads(sarif.stdout)["runs"][0]["results"]
        self.assertEqual({item["properties"]["status"] for item in results}, {"new", "missing"})
        self.assertTrue(all("locations" not in item for item in results))

    def test_report_writes_markdown(self) -> None:
        self._init()
        result = run_cli(
            ["report", "--out", "reports", "--format", "md"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        target = self.root / "reports" / "metriccontract-report.md"
        self.assertTrue(target.exists())
        self.assertIn("metriccontract", target.read_text(encoding="utf-8"))

    def test_report_writes_html_on_drift(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("pay_status = 'PAID'", "pay_status = 'REFUNDED'"))
        result = run_cli(
            ["report", "--out", "reports", "--format", "html"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 1)
        target = self.root / "reports" / "metriccontract-report.html"
        self.assertTrue(target.exists())
        self.assertIn("<!doctype html>", target.read_text(encoding="utf-8"))

    def test_report_write_failure_returns_two_without_traceback(self) -> None:
        self._init()
        write(self.root / "occupied", "not a directory")
        blocked_out = run_cli(["report", "--out", "occupied"], cwd=self.root)
        self.assertEqual(blocked_out.returncode, 2, blocked_out.stderr + blocked_out.stdout)
        self.assertIn("无法写入报告", blocked_out.stderr)
        self.assertNotIn("Traceback", blocked_out.stderr + blocked_out.stdout)

        reports = self.root / "blocked-reports"
        (reports / "metriccontract-report.md").mkdir(parents=True)
        blocked_target = run_cli(["report", "--out", "blocked-reports"], cwd=self.root)
        self.assertEqual(
            blocked_target.returncode, 2, blocked_target.stderr + blocked_target.stdout
        )
        self.assertIn("无法写入报告", blocked_target.stderr)
        self.assertNotIn("Traceback", blocked_target.stderr + blocked_target.stdout)

    def test_check_path_override(self) -> None:
        write(
            self.root / "sql" / "refund.sql",
            "SELECT SUM(refund_amount) AS refund_daily FROM demo_refunds;",
        )
        self._init()
        result = run_cli(
            ["check", "--path", str(self.sql), "--format", "json"],
            cwd=self.root,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["summary"]["scanned_files"], 1)
        self.assertEqual(payload["summary"]["items"]["missing"], 0)
        self.assertEqual(payload["summary"]["items"]["unscanned"], 1)
        self.assertEqual(
            {item["metric"]: item["status"] for item in payload["items"]},
            {"refund_daily": "unscanned", "gmv_daily": "pass"},
        )

    def test_check_invalid_override_is_not_a_successful_partial_check(self) -> None:
        self._init()
        result = run_cli(["check", "--path", "typo.sql", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("检查不完整", result.stdout)
        self.assertNotIn("OK:", result.stdout)

    def test_changed_invalid_path_blocks_check_report_and_accept(self) -> None:
        self._init()
        init_git_repo(self.root)
        commit_all(self.root)
        config = self.root / "metriccontract.yaml"
        original = config.read_bytes()
        for invalid in ("typo.sql", "sql/missing*.sql", "metriccontract.yaml"):
            with self.subTest(path=invalid):
                args = ["--changed", "--path", invalid]
                result = run_cli(
                    ["check", *args, "--fail-on", "never", "--format", "json"], cwd=self.root
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["version"], 1)
                self.assertTrue(payload["summary"]["has_error"])
                self.assertEqual(payload["summary"]["scanned_files"], 0)
                self.assertEqual(payload["scan_issues"][0]["severity"], "error")
                self.assertIn(invalid.split("/")[-1], payload["scan_issues"][0]["message"])

        args = ["--changed", "--base-ref", "HEAD", "--path", "sql/typo*.sql"]
        result = run_cli(["report", *args, "--out", "reports"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        report = (self.root / "reports" / "metriccontract-report.md").read_text(encoding="utf-8")
        self.assertIn("检查不完整", report)
        self.assertIn("typo*.sql", report)
        self.assertNotIn("✅ 未发现口径漂移", report)

        write(self.sql, GMV_SQL.replace("paid_amount", "order_amount"))
        for options in (["--dry-run", "--format", "json"], ["--metric", "gmv_*"]):
            with self.subTest(options=options):
                result = run_cli(["accept", *args, *options], cwd=self.root)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("typo*.sql", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(config.read_bytes(), original)

    def test_changed_blank_filters_cannot_expand_write_scope(self) -> None:
        self._init()
        init_git_repo(self.root)
        commit_all(self.root)
        config = self.root / "metriccontract.yaml"
        original = config.read_bytes()
        write(self.sql, GMV_SQL.replace("paid_amount", "order_amount"))
        for option in ("--path", "--metric", "--base-ref"):
            with self.subTest(option=option):
                result = run_cli(["accept", "--changed", option, ""], cwd=self.root)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(option, result.stderr)
                self.assertEqual(config.read_bytes(), original)

    def test_ambiguous_match_is_not_a_successful_never_gate(self) -> None:
        write(self.sql, GMV_SQL + GMV_SQL.replace("paid_amount", "order_amount"))
        self._init()
        write(
            self.sql,
            GMV_SQL.replace("paid_amount", "net_amount")
            + GMV_SQL.replace("paid_amount", "fee_amount"),
        )
        result = run_cli(["check", "--format", "markdown", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("匹配有歧义", result.stdout)
        self.assertNotIn("未发现口径漂移", result.stdout)

    def test_exit_code_matrix_for_fail_on_warn_breaking_and_errors(self) -> None:
        self._init()
        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        warn_breaking = run_cli(["check", "--fail-on", "breaking"], cwd=self.root)
        self.assertEqual(warn_breaking.returncode, 0, warn_breaking.stdout + warn_breaking.stderr)
        self.assertIn("WARN", warn_breaking.stdout)
        warn_warn = run_cli(["check", "--fail-on", "warn"], cwd=self.root)
        self.assertEqual(warn_warn.returncode, 1, warn_warn.stdout + warn_warn.stderr)
        warn_never = run_cli(["check", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(warn_never.returncode, 0, warn_never.stdout + warn_never.stderr)

        write(
            self.sql,
            GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)").replace(
                "pay_status = 'PAID'", "pay_status = 'REFUNDED'"
            ),
        )
        breaking = run_cli(["check", "--fail-on", "breaking"], cwd=self.root)
        self.assertEqual(breaking.returncode, 1, breaking.stdout + breaking.stderr)
        self.assertIn("BREAKING", breaking.stdout)
        never = run_cli(["check", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(never.returncode, 0, never.stdout + never.stderr)

        write(self.sql, "SELECT COUNT( FROM ;")
        parse_error = run_cli(["check", "--format", "json", "--fail-on", "never"], cwd=self.root)
        self.assertEqual(parse_error.returncode, 2, parse_error.stdout + parse_error.stderr)
        payload = json.loads(parse_error.stdout)
        self.assertTrue(payload["summary"]["has_error"])
        self.assertEqual(payload["summary"]["items"]["error"], 1)

        report = run_cli(
            ["report", "--format", "html", "--out", "reports", "--fail-on", "never"],
            cwd=self.root,
        )
        self.assertEqual(report.returncode, 2, report.stdout + report.stderr)
        page = (self.root / "reports" / "metriccontract-report.html").read_text(encoding="utf-8")
        self.assertIn("检查不完整", page)
        self.assertNotIn("未发现口径漂移", page)

    def test_check_json_and_accept_preview_public_field_sets(self) -> None:
        self._init()
        checked = run_cli(["check", "--format", "json"], cwd=self.root)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        payload = json.loads(checked.stdout)
        self.assertEqual(
            set(payload),
            {"version", "summary", "config_path", "excluded_metrics", "items", "scan_issues"},
        )
        self.assertEqual(
            set(payload["summary"]),
            {
                "items",
                "changes",
                "scanned_files",
                "excluded",
                "has_error",
                "has_warn_or_breaking",
            },
        )
        self.assertNotIn("unscanned", payload["summary"]["items"])

        write(self.sql, GMV_SQL.replace("SUM(paid_amount)", "SUM(order_amount)"))
        original = (self.root / "metriccontract.yaml").read_bytes()
        preview = run_cli(
            [
                "accept",
                "--dry-run",
                "--format",
                "json",
                "--metric",
                "gmv_daily",
                "--reason",
                "接口快照验证",
            ],
            cwd=self.root,
        )
        self.assertEqual(preview.returncode, 0, preview.stderr + preview.stdout)
        data = json.loads(preview.stdout)
        self.assertEqual(
            set(data),
            {
                "version",
                "config_path",
                "written",
                "changes",
                "skipped_missing",
                "skipped_out_of_scope",
                "excluded",
            },
        )
        self.assertEqual(data["version"], 1)
        self.assertFalse(data["written"])
        (change,) = data["changes"]
        self.assertEqual(set(change), {"metric", "source", "line", "action", "fields"})
        self.assertTrue(change["fields"])
        for field in change["fields"]:
            self.assertEqual(set(field), {"field", "before", "after"})
        self.assertEqual((self.root / "metriccontract.yaml").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
