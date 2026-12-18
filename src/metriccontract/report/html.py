"""Dependency-free single-file HTML report."""

from __future__ import annotations

import html

from ..models import CheckReport
from .common import (
    SEVERITY_ORDER,
    STATUS_LABELS,
    STATUS_ORDER,
    change_rows,
    incomplete_notice,
    metric_status_rows,
    scan_issue_rows,
    summary_line,
)


def render_html(report: CheckReport, *, title: str = "metriccontract report") -> str:
    rows = change_rows(report)
    counts = report.counts()
    total = sum(counts.values())
    checked = report.checked_count
    pass_rate = f"{counts['pass'] / checked:.0%}" if checked else "—"
    counts.setdefault("unscanned", 0)
    notice = incomplete_notice(report)
    changes = report.change_counts
    max_changes = max(changes.values(), default=0)
    status_rows = metric_status_rows(report)
    issues_rows = scan_issue_rows(report)

    cards = "".join(
        (
            f"<div class='card {status}'>"
            f"<div class='card-label'>{html.escape(STATUS_LABELS[status])}</div>"
            f"<div class='card-value'>{counts[status]}</div>"
            "</div>"
        )
        for status in STATUS_ORDER
    )
    status_segments = "".join(
        f"<i class='seg {status}' style='width:{(counts[status] / total * 100) if total else 0:.2f}%'></i>"
        for status in STATUS_ORDER
        if counts[status]
    )
    severity_rows = "".join(
        (
            f"<div class='severity-row'>"
            f"<span class='sev {severity}'>{severity.upper()}</span>"
            f"<span class='bar-line'><i class='sev-bar {severity}' "
            f"style='width:{(changes[severity] / max_changes * 100) if max_changes else 0:.2f}%'></i></span>"
            f"<b>{changes[severity]}</b>"
            "</div>"
        )
        for severity in SEVERITY_ORDER
    )
    metric_rows = "\n".join(
        (
            "<tr>"
            f"<td>{html.escape(str(row['metric']))}</td>"
            f"<td><span class='status {row['status']}'>{html.escape(str(row['status_label']))}</span></td>"
            + (
                f"<td><span class='sev {row['severity_key']}'>{html.escape(str(row['severity']))}</span></td>"
                if row["severity_key"]
                else "<td>—</td>"
            )
            + f"<td>{row['change_count']}</td>"
            f"<td>{html.escape(str(row['source']))}</td>"
            f"<td>{html.escape(str(row['message']))}</td>"
            "</tr>"
        )
        for row in status_rows
    )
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
        message = "已判定项无字段变更" if notice else "✅ 未发现字段级口径漂移"
        table_rows = f"<tr><td colspan='6'>{message}</td></tr>"
    if not metric_rows:
        metric_rows = "<tr><td colspan='6' class='ok'>未发现已登记指标</td></tr>"
    issues = ""
    if issues_rows:
        issues = (
            "<h2>扫描问题</h2><ul>"
            + "".join(
                f"<li><code>{html.escape(str(issue['source']))}:{issue['line']}</code> "
                f"<b>{html.escape(str(issue['severity']))}</b> "
                f"{html.escape(str(issue['message']))}</li>"
                for issue in issues_rows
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
    .summary {{ color: var(--muted); margin-bottom: 18px; }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(90px, 1fr)); gap:10px; margin:18px 0; }}
    .card {{ border-radius:10px; padding:12px 14px; color:#fff; }}
    .card-label {{ font-size:12px; opacity:.9; }}
    .card-value {{ font-size:28px; font-weight:700; line-height:1.15; }}
    .card.pass {{ background:#1a7f37; }} .card.drift {{ background:#cf222e; }}
    .card.new {{ background:#0969da; }} .card.missing {{ background:#9a6700; }}
    .card.error {{ background:#6e7781; }}
    .card.unscanned {{ background:#57606a; }}
    .bar {{ display:flex; height:18px; overflow:hidden; border-radius:9px; margin:8px 0 18px; background:var(--line); }}
    .seg {{ display:block; height:100%; }} .seg.pass {{ background:#1a7f37; }}
    .seg.drift {{ background:#cf222e; }} .seg.new {{ background:#0969da; }}
    .seg.missing {{ background:#9a6700; }} .seg.error {{ background:#6e7781; }}
    .seg.unscanned {{ background:#57606a; }}
    .severity-row {{ display:grid; grid-template-columns:90px 1fr 34px; align-items:center; gap:10px; margin:7px 0; }}
    .severity-row b {{ text-align:right; }}
    .bar-line {{ display:block; height:10px; background:var(--line); border-radius:5px; overflow:hidden; }}
    .bar-line i {{ display:block; height:100%; }} .sev-bar.breaking {{ background:#cf222e; }}
    .sev-bar.warn {{ background:#9a6700; }} .sev-bar.info {{ background:#0969da; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid var(--line); padding: 8px 10px; text-align: left; vertical-align: top; }}
    th {{ background: color-mix(in srgb, var(--bg) 85%, var(--fg)); }}
    pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 12px; }}
    .sev {{ display:inline-block; padding:1px 7px; border-radius:10px; font-size:12px; font-weight:600; }}
    .breaking {{ background:#ffebe9; color:#cf222e; }}
    .warn {{ background:#fff8c5; color:#9a6700; }}
    .info {{ background:#ddf4ff; color:#0969da; }}
    .ok {{ color:#1a7f37; text-align:center; }}
    .status {{ display:inline-block; padding:1px 7px; border-radius:10px; font-size:12px; font-weight:600; }}
    .status.pass {{ background:#dafbe1; color:#1a7f37; }} .status.drift {{ background:#ffebe9; color:#cf222e; }}
    .status.new {{ background:#ddf4ff; color:#0969da; }} .status.missing {{ background:#fff8c5; color:#9a6700; }}
    .status.error {{ background:#eaeef2; color:#57606a; }}
    .status.unscanned {{ background:#f0f2f4; color:#57606a; }}
    code {{ background: color-mix(in srgb, var(--bg) 88%, var(--fg)); padding:1px 4px; border-radius:4px; }}
  </style>
</head>
<body>
  <h1>metriccontract — 指标口径检查</h1>
  <div class="summary">{html.escape(summary_line(report))}</div>
  <h2>口径健康概览</h2>
  <div class="cards">{cards}</div>
  <h2>指标状态分布</h2>
  <div class="summary">已判定项通过率 {pass_rate} · 已判定 {checked} / {total} 个指标</div>
  {f"<p>{html.escape(notice)}</p>" if notice else ""}
  <div class="bar">{status_segments}</div>
  <h2>字段变更等级</h2>
  {severity_rows}
  <h2>指标状态</h2>
  <table>
    <thead><tr><th>指标</th><th>状态</th><th>最高等级</th><th>差异数</th><th>SQL 来源</th><th>说明</th></tr></thead>
    <tbody>{metric_rows}</tbody>
  </table>
  <h2>字段级差异</h2>
  <table>
    <thead><tr><th>指标</th><th>字段</th><th>等级</th><th>变更前</th><th>变更后</th><th>说明</th></tr></thead>
    <tbody>{table_rows}</tbody>
  </table>
  {issues}
</body>
</html>
"""
