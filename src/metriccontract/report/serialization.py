"""Machine-readable report serialization."""

from __future__ import annotations

import json
from typing import Any

from ..models import CheckReport


def report_to_dict(report: CheckReport) -> dict[str, Any]:
    return {
        "version": 1,
        "summary": {
            "items": report.counts(),
            "changes": report.change_counts,
            "scanned_files": report.scanned_files,
            "excluded": len(report.excluded_metrics),
            "has_error": report.has_error,
            "has_warn_or_breaking": report.has_warn_or_breaking,
        },
        "config_path": report.config_path,
        "excluded_metrics": report.excluded_metrics,
        "items": [item.model_dump(mode="json") for item in report.items],
        "scan_issues": [issue.model_dump(mode="json") for issue in report.scan_issues],
    }


def render_json(report: CheckReport) -> str:
    return json.dumps(report_to_dict(report), ensure_ascii=False, indent=2)
