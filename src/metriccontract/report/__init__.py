"""Terminal, document, and CI report renderers."""

from __future__ import annotations

from .console import render_text
from .html import render_html
from .junit import render_junit
from .markdown import render_markdown
from .sarif import render_sarif
from .serialization import render_json, report_to_dict

__all__ = [
    "render_html",
    "render_json",
    "render_junit",
    "render_markdown",
    "render_sarif",
    "render_text",
    "report_to_dict",
]
