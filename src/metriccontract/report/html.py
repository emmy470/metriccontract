"""Dependency-free single-file HTML report."""

from __future__ import annotations

import html

from ..models import CheckReport
from .common import change_rows, summary_line


def render_html(report: CheckReport, *, title: str = "metriccontract report") -> str:
    rows = change_rows(report)
    table_rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(row['metric'])}</td>"
        f"<td>{html.escape(row['field'])}</td>"
        f"<td><span class='sev {row['severity'].lower()}'>{html.escape(row['severity'])}</span></td>"
        f"<td><pre>{html.escape(row['before'])}</pre></td>"
        f"<td><pre>{html.escape(row['after'])}</pre></td>"
        f"<td>{html.escape(row['message'])}</td>"
        "</tr>"
        for row in rows
    )
    if not table_rows:
        table_rows = "<tr><td colspan='6' class='ok'>✅ 未发现口径漂移</td></tr>"
    issues = ""
    if report.scan_issues:
        issues = (
            "<h2>扫描问题</h2><ul>"
            + "".join(
                f"<li><code>{html.escape(issue.source)}:{issue.line}</code> "
                f"<b>{html.escape(issue.severity)}</b> {html.escape(issue.message)}</li>"
                for issue in report.scan_issues
            )
            + "</ul>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{ color-scheme: light dark; --line:#d0d7de; --muted:#57606a; --bg:#ffffff; --fg:#24292f; }}
    @media (prefers-color-scheme: dark) {{
      :root {{ --line:#30363d; --muted:#8b949e; --bg:#0d1117; --fg:#c9d1d9; }}
    }}
    body {{ font: 14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
            color:var(--fg); background:var(--bg); max-width: 1180px; margin: 40px auto; padding: 0 20px; }}
    h1 {{ margin-bottom: 4px; }}
    .summary {{ color: var(--muted); margin-bottom: 24px; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid var(--line); padding: 8px 10px; text-align: left; vertical-align: top; }}
    th {{ background: color-mix(in srgb, var(--bg) 85%, var(--fg)); }}
    pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 12px; }}
    .sev {{ display:inline-block; padding:1px 7px; border-radius:10px; font-size:12px; font-weight:600; }}
    .breaking {{ background:#ffebe9; color:#cf222e; }}
    .warn {{ background:#fff8c5; color:#9a6700; }}
    .info {{ background:#ddf4ff; color:#0969da; }}
    .ok {{ color:#1a7f37; text-align:center; }}
    code {{ background: color-mix(in srgb, var(--bg) 88%, var(--fg)); padding:1px 4px; border-radius:4px; }}
  </style>
</head>
<body>
  <h1>metriccontract — 指标口径检查</h1>
  <div class="summary">{html.escape(summary_line(report))}</div>
  <table>
    <thead><tr><th>指标</th><th>字段</th><th>等级</th><th>变更前</th><th>变更后</th><th>说明</th></tr></thead>
    <tbody>{table_rows}</tbody>
  </table>
  {issues}
</body>
</html>
"""
