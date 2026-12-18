"""Create or update one metriccontract PR comment using only stdlib HTTP."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MARKER = "<!-- metriccontract-report -->"


def _request(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "metriccontract-action",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read().decode("utf-8")
        return json.loads(body) if body else None


def _pull_request_number(event: dict[str, Any]) -> int | None:
    pull_request = event.get("pull_request")
    if isinstance(pull_request, dict):
        number = pull_request.get("number")
        if isinstance(number, int):
            return number
    issue = event.get("issue")
    if isinstance(issue, dict):
        number = issue.get("number")
        if isinstance(number, int):
            return number
    return None


def _find_existing_comment(comments_url: str, token: str) -> dict[str, Any] | None:
    for page in range(1, 11):
        comments = _request("GET", f"{comments_url}?per_page=100&page={page}", token)
        if not isinstance(comments, list):
            return None
        for comment in comments:
            if isinstance(comment, dict) and MARKER in str(comment.get("body", "")):
                return comment
        if len(comments) < 100:
            return None
    return None


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    report_path = os.environ.get("METRICCONTRACT_REPORT", "metriccontract-report.md")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if not token or not repository or not event_path:
        print("metriccontract: 缺少 GITHUB_TOKEN / GITHUB_REPOSITORY / GITHUB_EVENT_PATH")
        return 0
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"metriccontract: 无法读取 GitHub event: {exc}")
        return 0
    number = _pull_request_number(event)
    if number is None:
        print("metriccontract: 当前事件不是 PR/Issue，跳过评论")
        return 0
    try:
        body = Path(report_path).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"metriccontract: 无法读取报告，跳过 PR 评论（不影响检查结果）: {exc}")
        return 0
    if not body.strip():
        print("metriccontract: 报告为空，跳过 PR 评论（不影响检查结果）")
        return 0
    if MARKER not in body:
        body = MARKER + "\n" + body
    comments_url = f"{api_url}/repos/{repository}/issues/{number}/comments"
    try:
        existing = _find_existing_comment(comments_url, token)
        if existing and existing.get("id"):
            _request(
                "PATCH",
                f"{api_url}/repos/{repository}/issues/comments/{existing['id']}",
                token,
                {"body": body},
            )
        else:
            _request("POST", comments_url, token, {"body": body})
        print("metriccontract: PR 评论已更新")
        return 0
    except urllib.error.HTTPError as exc:
        print(
            "metriccontract: PR 评论权限不足或请求失败"
            f"（HTTP {exc.code}，不影响检查结果）: {exc.reason}"
        )
        return 0
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print(f"metriccontract: PR 评论失败（不影响检查结果）: {exc}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
