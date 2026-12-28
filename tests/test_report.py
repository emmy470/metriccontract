from __future__ import annotations

import json
import unittest

from metriccontract.diff.engine import compare_fingerprints
from metriccontract.models import CheckItem, CheckReport, MetricFingerprint, ScanIssue
from metriccontract.report import (
    render_html,
    render_json,
    render_markdown,
    render_text,
    report_to_dict,
)


def sample_report() -> CheckReport:
    base = MetricFingerprint(
        metric="gmv_daily",
        aggregate="sum",
        expression="SUM(amount)",
        filters=("status = 'PAID'",),
        time_grain="day",
    )
    head = base.model_copy(update={"filters": ("status = 'REFUNDED'",), "time_grain": "week"})
    diff = compare_fingerprints(base, head)
    return CheckReport(
        items=[
            CheckItem(
                metric="gmv_daily",
                source="sql/gmv.sql",
                status="drift",
                diff=diff,
            )
        ],
        scanned_files=1,
    )


class ReportTest(unittest.TestCase):
    def test_empty_incremental_scope_shows_reason_without_claiming_a_check(self) -> None:
        message = "本次检查范围内没有变更的 SQL 文件"
        report = CheckReport(
            scan_issues=[ScanIssue(source="sql", line=0, severity="info", message=message)]
        )
        for renderer in (render_text, render_markdown, render_html):
            with self.subTest(renderer=renderer.__name__):
                output = renderer(report)
                self.assertIn(message, output)
                self.assertNotIn("sql:0", output)
                self.assertNotIn("未发现已登记指标", output)
                self.assertNotIn("未发现口径漂移", output)
                self.assertNotIn("未发现字段级口径漂移", output)
                self.assertNotIn("检查不完整", output)

    def test_incomplete_reports_do_not_show_all_clear(self) -> None:
        report = CheckReport(
            items=[
                CheckItem(metric="checked", status="pass"),
                CheckItem(metric="outside", status="unscanned", message="不在本次导入范围"),
                CheckItem(metric="ambiguous", status="error", message="同名指标匹配有歧义"),
            ]
        )
        for renderer in (render_text, render_markdown, render_html):
            with self.subTest(renderer=renderer.__name__):
                output = renderer(report)
                self.assertIn("检查不完整", output)
                self.assertIn("同名指标匹配有歧义", output)
                self.assertNotIn("未发现口径漂移", output)
        self.assertIn("已判定项通过率 100% · 已判定 1 / 3 个指标", render_html(report))
        payload = report_to_dict(report)
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["summary"]["items"]["unscanned"], 1)

    def test_text_report_contains_summary(self) -> None:
        output = render_text(sample_report(), ci=True)
        self.assertIn("metriccontract", output)
        self.assertIn("time_grain", output)

    def test_markdown_report_has_marker_and_table(self) -> None:
        output = render_markdown(sample_report())
        self.assertIn("<!-- metriccontract-report -->", output)
        self.assertIn("| 指标 | 字段 |", output)
        self.assertIn("BREAKING", output)

    def test_markdown_report_escapes_pipes(self) -> None:
        report = sample_report()
        assert report.items[0].diff is not None
        report.items[0].diff.changes[0].message = "a|b"
        output = render_markdown(report)
        self.assertIn("a\\|b", output)

    def test_json_report_is_parseable(self) -> None:
        payload = json.loads(render_json(sample_report()))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["summary"]["items"]["drift"], 1)

    def test_excluded_metrics_are_visible_in_summary(self) -> None:
        report = sample_report()
        report.excluded_metrics = ["legacy_metric"]
        payload = json.loads(render_json(report))
        self.assertEqual(payload["summary"]["excluded"], 1)
        self.assertEqual(payload["excluded_metrics"], ["legacy_metric"])
        self.assertIn("排除 1", render_markdown(report))

    def test_report_to_dict_has_scan_issues(self) -> None:
        report = sample_report()
        self.assertEqual(report_to_dict(report)["scan_issues"], [])

    def test_html_report_is_standalone(self) -> None:
        output = render_html(sample_report())
        self.assertIn("<!doctype html>", output)
        self.assertIn("<style>", output)
        self.assertIn("口径健康概览", output)
        self.assertIn("指标状态分布", output)
        self.assertIn("通过率 0%", output)
        self.assertNotIn("http://", output)
        self.assertNotIn("https://", output)

    def test_html_escapes_script(self) -> None:
        report = sample_report()
        assert report.items[0].diff is not None
        report.items[0].diff.changes[0].message = "<script>alert(1)</script>"
        output = render_html(report)
        self.assertNotIn("<script>alert(1)</script>", output)
        self.assertIn("&lt;script&gt;", output)


if __name__ == "__main__":
    unittest.main()
