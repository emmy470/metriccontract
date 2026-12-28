"""JUnit XML for metric verdicts and independent scan errors."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..models import CheckReport
from .common import STATUS_LABELS, metric_details

_OUTCOMES = {
    "drift": "failure",
    "missing": "failure",
    "error": "error",
    "new": "skipped",
    "unscanned": "skipped",
}
_INVALID_XML = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def render_junit(report: CheckReport) -> str:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite", name="metriccontract")
    for item in report.items:
        case = ET.SubElement(suite, "testcase", classname="metriccontract.metric", name=item.metric)
        if item.status == "pass":
            if item.diff and item.diff.changes:
                ET.SubElement(case, "system-out").text = metric_details(item)
            continue
        outcome = ET.SubElement(
            case,
            _OUTCOMES[item.status],
            type=item.status,
            message=item.message or STATUS_LABELS[item.status],
        )
        outcome.text = metric_details(item)

    notes: list[str] = []
    for index, issue in enumerate(report.scan_issues, start=1):
        if issue.severity == "error":
            case = ET.SubElement(
                suite,
                "testcase",
                classname="metriccontract.scan",
                name=f"{index}: {issue.location or 'scan'}",
            )
            ET.SubElement(case, "error", type="scan", message=issue.message).text = issue.message
        else:
            notes.append(f"[{issue.severity.upper()}] {issue.location} {issue.message}")
    if report.excluded_metrics:
        notes.append("排除指标: " + ", ".join(report.excluded_metrics))
    if notes:
        ET.SubElement(suite, "system-out").text = "\n".join(notes)

    counts = {
        "tests": str(len(suite.findall("testcase"))),
        "failures": str(len(suite.findall("testcase/failure"))),
        "errors": str(len(suite.findall("testcase/error"))),
        "skipped": str(len(suite.findall("testcase/skipped"))),
    }
    root.attrib.update(counts)
    suite.attrib.update(counts)
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
    return _INVALID_XML.sub("\ufffd", xml) + "\n"
