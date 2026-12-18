from __future__ import annotations

import json
import os
import unittest
import urllib.error
from unittest import mock

from metriccontract.integrations import github_comment
from metriccontract.integrations.github_comment import _pull_request_number

from .helpers import remove_scratch, scratch_dir, write


class IntegrationsTest(unittest.TestCase):
    def test_pull_request_event_number(self) -> None:
        self.assertEqual(
            _pull_request_number({"pull_request": {"number": 12}}),
            12,
        )

    def test_issue_event_number(self) -> None:
        self.assertEqual(_pull_request_number({"issue": {"number": 7}}), 7)

    def test_non_pull_request_event(self) -> None:
        self.assertIsNone(_pull_request_number({"ref": "refs/heads/main"}))

    def test_request_serializes_payload(self) -> None:
        response = mock.MagicMock()
        response.read.return_value = b'{"ok": true}'
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with mock.patch(
            "metriccontract.integrations.github_comment.urllib.request.urlopen",
            return_value=response,
        ) as urlopen:
            result = github_comment._request(
                "POST",
                "https://api.github.com/repos/o/r/issues/1/comments",
                "token",
                {"body": "hello"},
            )
        self.assertEqual(result, {"ok": True})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertIn(b'"body": "hello"', request.data or b"")


class GithubCommentMainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = scratch_dir("comment")
        self.addCleanup(remove_scratch, self.root)
        self.event = write(
            self.root / "event.json",
            json.dumps({"pull_request": {"number": 3}}),
        )
        self.report = write(self.root / "report.md", "## report\n")
        self.env = {
            "GITHUB_TOKEN": "token",
            "GITHUB_REPOSITORY": "emmy470/metriccontract",
            "GITHUB_EVENT_PATH": str(self.event),
            "METRICCONTRACT_REPORT": str(self.report),
            "GITHUB_API_URL": "https://api.github.com",
        }

    def test_missing_environment_is_noop(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(github_comment.main(), 0)

    def test_invalid_event_file_is_noop(self) -> None:
        self.event.write_text("{", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(github_comment.main(), 0)

    def test_non_pull_request_event_is_noop(self) -> None:
        self.event.write_text(json.dumps({"ref": "refs/heads/main"}), encoding="utf-8")
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(github_comment.main(), 0)

    def test_creates_comment_and_adds_marker(self) -> None:
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch(
                "metriccontract.integrations.github_comment._request",
                return_value=[],
            ) as request,
        ):
            self.assertEqual(github_comment.main(), 0)
        post = request.call_args_list[-1]
        self.assertEqual(post.args[0], "POST")
        self.assertIn(github_comment.MARKER, post.args[3]["body"])

    def test_updates_existing_comment(self) -> None:
        existing = [{"id": 99, "body": f"{github_comment.MARKER}\nold"}]
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch(
                "metriccontract.integrations.github_comment._request",
                side_effect=[existing, {"id": 99}],
            ) as request,
        ):
            self.assertEqual(github_comment.main(), 0)
        patch_call = request.call_args_list[-1]
        self.assertEqual(patch_call.args[0], "PATCH")
        self.assertIn("/issues/comments/99", patch_call.args[1])

    def test_network_failure_is_non_fatal(self) -> None:
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch(
                "metriccontract.integrations.github_comment._request",
                side_effect=OSError("offline"),
            ),
        ):
            self.assertEqual(github_comment.main(), 0)

    def test_http_permission_failure_is_non_fatal(self) -> None:
        error = urllib.error.HTTPError(
            "https://api.github.com",
            403,
            "Resource not accessible by integration",
            {},
            None,
        )
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch(
                "metriccontract.integrations.github_comment._request",
                side_effect=error,
            ),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(github_comment.main(), 0)
        self.assertIn("HTTP 403", printed.call_args.args[0])

    def test_missing_report_is_non_fatal_and_skips_api(self) -> None:
        env = {**self.env, "METRICCONTRACT_REPORT": str(self.root / "missing.md")}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("metriccontract.integrations.github_comment._request") as request,
        ):
            self.assertEqual(github_comment.main(), 0)
        request.assert_not_called()

    def test_empty_report_skips_api(self) -> None:
        self.report.write_text("  \n", encoding="utf-8")
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch("metriccontract.integrations.github_comment._request") as request,
        ):
            self.assertEqual(github_comment.main(), 0)
        request.assert_not_called()

    def test_existing_comment_on_later_page_is_updated(self) -> None:
        first_page = [{"id": index, "body": "unrelated"} for index in range(1, 101)]
        second_page = [{"id": 101, "body": f"{github_comment.MARKER}\nold"}]
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch(
                "metriccontract.integrations.github_comment._request",
                side_effect=[first_page, second_page, {"id": 101}],
            ) as request,
        ):
            self.assertEqual(github_comment.main(), 0)
        get_urls = [call.args[1] for call in request.call_args_list[:2]]
        self.assertIn("page=1", get_urls[0])
        self.assertIn("page=2", get_urls[1])
        patch_call = request.call_args_list[-1]
        self.assertEqual(patch_call.args[0], "PATCH")
        self.assertIn("/issues/comments/101", patch_call.args[1])


if __name__ == "__main__":
    unittest.main()
