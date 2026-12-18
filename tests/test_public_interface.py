from __future__ import annotations

import html
import json
import re
import unittest
from pathlib import Path

from metriccontract.gui_dashboard import build_dashboard
from metriccontract.gui_model import build_metric_rows
from metriccontract.models import (
    CheckItem,
    CheckReport,
    FieldChange,
    MetricDiff,
    ScanIssue,
    Severity,
)
from metriccontract.report import (
    render_html,
    render_json,
    render_markdown,
    render_text,
    report_to_dict,
)
from metriccontract.report.common import (
    STATUS_LABELS,
    STATUS_ORDER,
    metric_status_rows,
)

ROOT = Path(__file__).resolve().parent

LONG_BEFORE = "pay_status = 'PAID' AND " + " AND ".join(
    f"channel_{index} = 'ONLINE'" for index in range(1, 13)
)
LONG_AFTER = "pay_status IN ('PAID', 'SHIPPED') AND " + " AND ".join(
    f"channel_{index} = 'ONLINE'" for index in range(1, 13)
)


def six_status_report() -> CheckReport:
    pass_diff = MetricDiff(
        metric="pass_metric",
        base_digest="sha256:base-pass",
        head_digest="sha256:head-pass",
        changes=[
            FieldChange(
                field="extras.query.group_by",
                severity=Severity.INFO,
                before='["orders".pay_date]',
                after='["orders".pay_date, "orders".region_id]',
                message="新增分组维度记录",
            )
        ],
    )
    drift_diff = MetricDiff(
        metric="drift_metric",
        base_digest="sha256:base-drift",
        head_digest="sha256:head-drift",
        changes=[
            FieldChange(
                field="filters",
                severity=Severity.BREAKING,
                before=LONG_BEFORE,
                after=LONG_AFTER,
                message="过滤条件变化",
            ),
            FieldChange(
                field="expression",
                severity=Severity.WARN,
                before="SUM(paid_amount)",
                after="SUM(order_amount)",
                message="聚合表达式变化",
            ),
            FieldChange(
                field="extras.query.group_by",
                severity=Severity.INFO,
                before='["orders".pay_date]',
                after='["orders".pay_date, "orders".region_id]',
                message="分组维度变化",
            ),
        ],
    )
    new_diff = MetricDiff(
        metric="new_metric",
        head_digest="sha256:head-new",
        new_metric=True,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.INFO,
                before=None,
                after="new_metric",
                message="契约中未登记 baseline",
            )
        ],
    )
    missing_diff = MetricDiff(
        metric="missing_metric",
        base_digest="sha256:base-missing",
        removed_metric=True,
        changes=[
            FieldChange(
                field="metric",
                severity=Severity.WARN,
                before="missing_metric",
                after=None,
                message="本次扫描未找到该指标的实现",
            )
        ],
    )
    return CheckReport(
        config_path="metriccontract.yaml",
        items=[
            CheckItem(
                metric="pass_metric",
                source="sql/pass.sql",
                status="pass",
                diff=pass_diff,
            ),
            CheckItem(
                metric="drift_metric",
                source="sql/drift.sql",
                status="drift",
                diff=drift_diff,
            ),
            CheckItem(
                metric="new_metric",
                source="sql/new.sql",
                status="new",
                diff=new_diff,
                message="契约中未登记 baseline",
            ),
            CheckItem(
                metric="missing_metric",
                source="sql/missing.sql",
                status="missing",
                diff=missing_diff,
                message="未找到当前 SQL 实现",
            ),
            CheckItem(
                metric="error_metric",
                source="sql/ambiguous.sql",
                status="error",
                message="同名指标匹配有歧义，请核对来源与 SQL 实现",
            ),
            CheckItem(
                metric="unscanned_metric",
                source="sql/outside.sql",
                status="unscanned",
                message="指标来源不在本次导入范围",
            ),
        ],
        scan_issues=[
            ScanIssue(
                source="sql/broken.sql",
                line=3,
                message="SQL 解析失败: synthetic parse error",
                severity="error",
            ),
            ScanIssue(
                source="sql/legacy.sql",
                line=1,
                message="合成警告",
                severity="warn",
            ),
        ],
        scanned_files=7,
        excluded_metrics=["legacy_metric"],
        fail_on="warn",
    )


def _html_cells(row: str) -> list[str]:
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)
    cleaned: list[str] = []
    for cell in cells:
        text = re.sub(r"<[^>]+>", "", cell)
        cleaned.append(html.unescape(text).strip())
    return cleaned


def _markdown_metric_rows(markdown: str) -> list[list[str]]:
    section = markdown.split("### 指标状态", 1)[1].split("### 字段级差异", 1)[0]
    rows: list[list[str]] = []
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
        if len(cells) == 6 and cells[0] != "指标" and not set(cells[0]) <= {"-"}:
            rows.append(cells)
    return rows


def _html_metric_rows(page: str) -> list[list[str]]:
    section = page.split("<h2>指标状态</h2>", 1)[1].split("</table>", 1)[0]
    rows: list[list[str]] = []
    for row in re.findall(r"<tr>(.*?)</tr>", section, flags=re.S):
        cells = _html_cells(row)
        if len(cells) == 6:
            rows.append(cells)
    return rows


class PublicInterfaceSnapshotTest(unittest.TestCase):
    def test_report_json_v1_snapshot(self) -> None:
        expected = json.loads(
            (ROOT / "fixtures" / "report_v1_snapshot.json").read_text(encoding="utf-8")
        )
        self.assertEqual(report_to_dict(six_status_report()), expected)
        self.assertEqual(json.loads(render_json(six_status_report())), expected)
        self.assertEqual(expected["version"], 1)
        self.assertEqual(
            set(expected),
            {
                "version",
                "summary",
                "config_path",
                "excluded_metrics",
                "items",
                "scan_issues",
            },
        )
        self.assertEqual(
            set(expected["summary"]),
            {
                "items",
                "changes",
                "scanned_files",
                "excluded",
                "has_error",
                "has_warn_or_breaking",
            },
        )

    def test_json_unscanned_count_is_optional_and_deterministic(self) -> None:
        report = CheckReport(items=[CheckItem(metric="ok", status="pass")])
        self.assertEqual(
            report.counts(), {"pass": 1, "drift": 0, "new": 0, "missing": 0, "error": 0}
        )
        self.assertNotIn("unscanned", report_to_dict(report)["summary"]["items"])
        report.items.append(CheckItem(metric="partial", status="unscanned"))
        self.assertEqual(
            list(report.counts()),
            ["pass", "drift", "new", "missing", "error", "unscanned"],
        )
        self.assertEqual(report_to_dict(report)["summary"]["items"]["unscanned"], 1)

    def test_report_json_v1_items_freeze_status_and_diff_fields(self) -> None:
        payload = report_to_dict(six_status_report())
        self.assertEqual(
            [item["status"] for item in payload["items"]],
            ["pass", "drift", "new", "missing", "error", "unscanned"],
        )
        self.assertEqual(
            set(payload["items"][0]), {"metric", "source", "status", "diff", "message"}
        )
        diff = payload["items"][1]["diff"]
        self.assertEqual(
            set(diff),
            {
                "metric",
                "base_digest",
                "head_digest",
                "changes",
                "new_metric",
                "removed_metric",
                "error",
            },
        )
        self.assertEqual(
            set(diff["changes"][0]),
            {"field", "severity", "before", "after", "message"},
        )
        self.assertEqual(set(payload["scan_issues"][0]), {"source", "line", "message", "severity"})
        self.assertEqual(payload["items"][1]["diff"]["changes"][0]["before"], LONG_BEFORE)

    def test_markdown_html_and_gui_metric_rows_match(self) -> None:
        report = six_status_report()
        expected = [
            (
                str(row["metric"]),
                str(row["status_label"]),
                str(row["severity"]),
                str(row["change_count"]),
                str(row["source"]),
                str(row["message"]),
            )
            for row in metric_status_rows(report)
        ]
        self.assertEqual(len(expected), 6)
        self.assertEqual(
            _markdown_metric_rows(render_markdown(report)), [list(row) for row in expected]
        )
        self.assertEqual(_html_metric_rows(render_html(report)), [list(row) for row in expected])
        gui_rows = [
            (
                row.metric,
                row.status_label,
                row.severity,
                str(row.change_count),
                row.source,
                row.message,
            )
            for row in build_metric_rows(report)
        ]
        self.assertEqual(gui_rows, expected)

        dashboard = build_dashboard(report)
        self.assertEqual(dashboard.status_counts, report.counts())
        self.assertEqual(dashboard.checked, 4)
        self.assertAlmostEqual(dashboard.pass_rate, 0.25)
        self.assertEqual(dashboard.error_issues, 2)

    def test_all_renderers_keep_full_values_and_consistent_diagnostics(self) -> None:
        report = six_status_report()
        markdown = render_markdown(report)
        page = render_html(report)
        text = render_text(report, ci=True)

        for name, output in (("markdown", markdown), ("html", page), ("text", text)):
            with self.subTest(renderer=name):
                self.assertIn("检查不完整", output)
                self.assertNotIn("未发现口径漂移", output)
                self.assertNotIn("…", output)
                self.assertIn("channel_12", output)
        self.assertIn(LONG_BEFORE, markdown)
        self.assertIn(html.escape(LONG_BEFORE), page)
        self.assertIn("指标状态", markdown)
        self.assertIn("**ERROR**", markdown)
        self.assertIn("**未检查**", markdown)
        self.assertIn("ERROR sql/broken.sql:3", text)
        self.assertIn("[错误]", text)
        self.assertIn("[未检查]", text)

        cards = re.findall(r"<div class='card ([a-z]+)'>", page)
        self.assertEqual(tuple(cards), STATUS_ORDER)
        self.assertIn("已判定项通过率 25% · 已判定 4 / 6 个指标", page)
        self.assertIn("最高等级", page)
        self.assertIn("ERROR", page)
        self.assertIn("WARN", page)
        self.assertIn("legacy_metric", text)
        self.assertIn("排除 1", text)

    def test_clean_report_uses_all_clear_only_when_no_issue(self) -> None:
        report = CheckReport(items=[CheckItem(metric="ok_metric", status="pass")])
        markdown = render_markdown(report)
        page = render_html(report)
        text = render_text(report, ci=True)
        self.assertIn("✅ 未发现口径漂移。", markdown)
        self.assertIn("✅ 未发现字段级口径漂移", page)
        self.assertIn("OK: 未发现口径漂移", text)
        self.assertNotIn("检查不完整", markdown + page + text)
        self.assertEqual(report_to_dict(report)["summary"]["items"]["pass"], 1)
        self.assertEqual(
            len(re.findall(r"<div class='card ([a-z]+)'>", page)),
            len(STATUS_ORDER),
        )
        self.assertIn(STATUS_LABELS["unscanned"], page)

    def test_console_preserves_bracketed_sql_values(self) -> None:
        report = CheckReport(
            items=[
                CheckItem(
                    metric="mssql_metric",
                    status="drift",
                    diff=MetricDiff(
                        metric="mssql_metric",
                        changes=[
                            FieldChange(
                                field="expression",
                                severity=Severity.WARN,
                                before="SELECT [dbo].[amount]",
                                after="SELECT [dbo].[total]",
                                message="方括号标识符变化",
                            )
                        ],
                    ),
                )
            ]
        )
        text = render_text(report, ci=True)
        self.assertIn("SELECT [dbo].[amount]", text)
        self.assertIn("SELECT [dbo].[total]", text)
        self.assertIn("方括号标识符变化", text)


if __name__ == "__main__":
    unittest.main()
