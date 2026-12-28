"""SARIF 2.1.0 output for static metric checks."""

from __future__ import annotations

import json
import ntpath
import posixpath
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import quote

from .. import __version__
from ..models import CheckItem, CheckReport, Severity
from .common import metric_details
from .serialization import report_summary

_RULES = {
    "drift": "指标口径漂移",
    "missing": "缺失已登记的指标实现",
    "new": "新增指标或尚未登记基线",
    "error": "无法判定指标口径",
    "unscanned": "指标不在本次检查范围",
    "scan": "输入或 SQL 扫描错误",
}
_LEVELS = {Severity.BREAKING: "error", Severity.WARN: "warning", Severity.INFO: "note"}


def _artifact_uri(source: str, config_path: str | None) -> str:
    """Resolve contract-relative sources without touching the filesystem or UNC shares."""
    value = source.replace("\\", "/")
    if config_path and not PureWindowsPath(value).drive:
        base = posixpath.dirname(config_path.replace("\\", "/"))
        value = posixpath.join(base, value)
    path: PurePath
    if PureWindowsPath(value).is_absolute():
        path = PureWindowsPath(ntpath.normpath(value))
    else:
        path = PurePosixPath(posixpath.normpath(value))
    if path.is_absolute():
        cwd = Path.cwd()
        if not path.is_relative_to(cwd):
            return path.as_uri()
        path = path.relative_to(cwd)
    return quote(path.as_posix(), safe="/")


def _locate(entry: dict[str, Any], config_path: str | None, source: str, line: int | None) -> None:
    if not source.lower().endswith(".sql"):
        return
    physical: dict[str, Any] = {"artifactLocation": {"uri": _artifact_uri(source, config_path)}}
    if line is not None and line > 0:
        physical["region"] = {"startLine": line}
    entry["locations"] = [{"physicalLocation": physical}]


def _level(item: CheckItem) -> str:
    if item.status == "error":
        return "error"
    if item.status in {"new", "unscanned"}:
        return "note"
    if item.diff and item.diff.changes:
        return _LEVELS[item.diff.max_severity]
    return "warning"


def render_sarif(report: CheckReport) -> str:
    driver = {
        "name": "metriccontract",
        "version": __version__,
        "informationUri": "https://github.com/emmy470/metriccontract",
        "rules": [
            {"id": f"metriccontract.{key}", "shortDescription": {"text": title}}
            for key, title in _RULES.items()
        ],
    }
    results: list[dict[str, Any]] = []
    for item in report.items:
        if item.status == "pass":
            continue
        result: dict[str, Any] = {
            "ruleId": f"metriccontract.{item.status}",
            "level": _level(item),
            "message": {"text": metric_details(item)},
            "properties": {"metric": item.metric, "status": item.status},
        }
        if item.diff:
            result["properties"]["changes"] = [
                change.model_dump(mode="json") for change in item.diff.changes
            ]
        if item.sql_location:
            _locate(result, report.config_path, *item.sql_location)
        elif item.status == "drift" and item.source:
            _locate(result, report.config_path, item.source, None)
        results.append(result)

    notifications: list[dict[str, Any]] = []
    for issue in report.scan_issues:
        entry: dict[str, Any] = {
            "level": {"error": "error", "warn": "warning", "info": "note"}[issue.severity],
            "message": {"text": issue.message},
        }
        if not issue.is_scope_issue:
            _locate(entry, report.config_path, issue.source, issue.reported_line)
        if issue.severity == "error":
            entry["ruleId"] = "metriccontract.scan"
            results.append(entry)
        else:
            notifications.append(entry)

    run = {
        "tool": {"driver": driver},
        "results": results,
        "invocations": [
            {
                "executionSuccessful": not report.has_error,
                "toolExecutionNotifications": notifications,
            }
        ],
        "properties": {
            "summary": report_summary(report),
            "excludedMetrics": report.excluded_metrics,
        },
    }
    payload = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [run],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
