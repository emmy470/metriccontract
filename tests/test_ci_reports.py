from __future__ import annotations

import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

from metriccontract import __version__
from metriccontract.models import CheckItem, CheckReport, ScanIssue
from metriccontract.report import render_json, render_junit, render_sarif

from .test_public_interface import LONG_AFTER, LONG_BEFORE, six_status_report


class CIReportTest(unittest.TestCase):
    def test_junit_classifies_all_six_states_and_counts_scan_errors(self) -> None:
        report = six_status_report()
        document = render_junit(report)
        self.assertEqual(document, render_junit(report))
        root = ET.fromstring(document)
        self.assertEqual(root.tag, "testsuites")
        suite = root.find("testsuite")
        assert suite is not None
        for node in (root, suite):
            self.assertEqual(node.get("tests"), "7")
            self.assertEqual(node.get("failures"), "2")
            self.assertEqual(node.get("errors"), "2")
            self.assertEqual(node.get("skipped"), "2")
        cases = {case.get("name"): case for case in suite.findall("testcase")}
        self.assertEqual(len(cases), 7)
        self.assertIn("新增分组维度记录", cases["pass_metric"].findtext("system-out") or "")
        for status, outcome in (
            ("drift", "failure"),
            ("missing", "failure"),
            ("error", "error"),
            ("new", "skipped"),
            ("unscanned", "skipped"),
        ):
            with self.subTest(status=status):
                node = cases[f"{status}_metric"].find(outcome)
                self.assertIsNotNone(node)
                assert node is not None
                self.assertEqual(node.get("type"), status)
        drift = cases["drift_metric"].findtext("failure") or ""
        for detail in (LONG_BEFORE, LONG_AFTER, "filters", "BREAKING", "sql/drift.sql"):
            self.assertIn(detail, drift)
        self.assertIn("synthetic parse error", document)
        self.assertIn("合成警告", suite.findtext("system-out") or "")
        self.assertNotIn("legacy_metric", cases)

    def test_sarif_preserves_verdicts_rules_and_complete_diagnostics(self) -> None:
        report = six_status_report()
        before = render_json(report)
        document = render_sarif(report)
        self.assertEqual(document, render_sarif(report))
        self.assertEqual(render_json(report), before)
        payload = json.loads(document)
        self.assertEqual(payload["version"], "2.1.0")
        self.assertIn("sarif-2.1.0", payload["$schema"])
        [run] = payload["runs"]
        driver = run["tool"]["driver"]
        self.assertEqual(driver["name"], "metriccontract")
        self.assertEqual(driver["version"], __version__)
        rules = {rule["id"] for rule in driver["rules"]}
        self.assertEqual(len(rules), len(driver["rules"]))
        self.assertTrue(all(result["ruleId"] in rules for result in run["results"]))
        self.assertEqual(run["properties"]["summary"], json.loads(before)["summary"])
        self.assertEqual(len(run["results"]), 6)
        by_rule = {result["ruleId"]: result for result in run["results"]}
        for status, level in (
            ("drift", "error"),
            ("missing", "warning"),
            ("error", "error"),
            ("new", "note"),
            ("unscanned", "note"),
        ):
            with self.subTest(status=status):
                result = by_rule[f"metriccontract.{status}"]
                self.assertEqual(result["properties"]["status"], status)
                self.assertEqual(result["properties"]["metric"], f"{status}_metric")
                self.assertEqual(result["level"], level)
                self.assertIn(f"{status}_metric", result["message"]["text"])
                if status in {"unscanned", "missing", "error"}:
                    self.assertNotIn("locations", result)
        drift = by_rule["metriccontract.drift"]
        self.assertEqual(
            drift["properties"]["changes"], json.loads(before)["items"][1]["diff"]["changes"]
        )
        self.assertNotIn("region", drift["locations"][0]["physicalLocation"])
        issue = by_rule["metriccontract.scan"]
        self.assertEqual(issue["level"], "error")
        self.assertEqual(
            issue["locations"][0]["physicalLocation"],
            {"artifactLocation": {"uri": "sql/broken.sql"}, "region": {"startLine": 3}},
        )
        [invocation] = run["invocations"]
        self.assertFalse(invocation["executionSuccessful"])
        [notice] = invocation["toolExecutionNotifications"]
        self.assertEqual(notice["level"], "warning")
        self.assertIn("合成警告", notice["message"]["text"])

    def test_empty_scope_has_no_fake_pass_or_alert(self) -> None:
        issue = ScanIssue(source="sql", line=0, severity="info", message="没有变更的 SQL 文件")
        report = CheckReport(scan_issues=[issue])
        root = ET.fromstring(render_junit(report))
        self.assertEqual(root.get("tests"), "0")
        self.assertFalse(root.findall(".//testcase"))
        self.assertIn(issue.message, root.findtext("testsuite/system-out") or "")
        [run] = json.loads(render_sarif(report))["runs"]
        self.assertEqual(run["results"], [])
        [invocation] = run["invocations"]
        self.assertTrue(invocation["executionSuccessful"])
        [notice] = invocation["toolExecutionNotifications"]
        self.assertEqual(notice["level"], "note")
        self.assertNotIn("locations", notice)

    def test_special_characters_and_unlocated_errors(self) -> None:
        name = '中文 <指标> & "例" 💡'
        message = "语法错误 <select> & ]]>\x00\x1b[1m"
        report = CheckReport(
            items=[CheckItem(metric=name, status="error", message=message)],
            scan_issues=[ScanIssue(source="sql/坏 文件.sql", message=message)],
        )
        root = ET.fromstring(render_junit(report).encode("utf-8"))
        self.assertEqual(root.find(".//testcase").get("name"), name)
        self.assertIn("<select> & ]]>", root.findtext(".//error") or "")
        [run] = json.loads(render_sarif(report))["runs"]
        metric, scan = run["results"]
        self.assertNotIn("locations", metric)
        position = scan["locations"][0]["physicalLocation"]
        self.assertNotIn("region", position)
        self.assertEqual(
            position["artifactLocation"]["uri"], "sql/%E5%9D%8F%20%E6%96%87%E4%BB%B6.sql"
        )

    def test_sarif_paths_use_config_directory_and_uri_encoding(self) -> None:
        for config, source, expected in (
            ("demo/conf.yaml", r"sql\第一 组#1%.sql", "demo/sql/第一 组#1%.sql"),
            ("demo/configs/conf.yaml", "../sql/one.sql", "demo/sql/one.sql"),
            (str(Path.cwd() / "demo" / "conf.yaml"), "sql/one.sql", "demo/sql/one.sql"),
            (r"Z:\外部 库\conf.yaml", r"sql\one.sql", "file:///Z:/外部 库/sql/one.sql"),
            ("conf.yaml", r"\\server\shared\表.sql", "file://server/shared/表.sql"),
            ("demo/conf.yaml", "/opt/jobs/sales.sql", "file:///opt/jobs/sales.sql"),
        ):
            with self.subTest(source=source):
                report = CheckReport(
                    config_path=config,
                    scan_issues=[ScanIssue(source=source, line=1, message="解析失败")],
                )
                [result] = json.loads(render_sarif(report))["runs"][0]["results"]
                position = result["locations"][0]["physicalLocation"]
                self.assertEqual(position["region"], {"startLine": 1})
                uri = position["artifactLocation"]["uri"]
                self.assertNotRegex(uri, r"[\\ #]")
                self.assertEqual(unquote(uri), expected)
