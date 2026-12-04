#!/usr/bin/env python3
"""Unit tests for tools/pr_hygiene.py. Run: python3 tools/test_pr_hygiene.py

The gate rules here mirror the workspace's programme_merge.py gates 7 and 9
and its parser, `.claude/hooks/ties.py`. The parse_ties cases are golden: each
expectation was printed by the workspace parser itself, not written by hand.
"""

from __future__ import annotations

import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pr_hygiene as pr  # noqa: E402

# (title, body, home, refs, closes), from the workspace parser.
GOLDEN_TIES = [
    ("t", "Refs branchLeft/workspace#4560", "github-workflows", ["workspace#4560"], []),
    ("t", "Closes branchLeft/workspace#12", "github-workflows", [], ["workspace#12"]),
    ("t", "Fixes branchLeft/workspace#3", "github-workflows", [], ["workspace#3"]),
    ("t", "Resolves branchLeft/workspace#4", "github-workflows", [], ["workspace#4"]),
    ("t", "Refs #5", "github-workflows", ["github-workflows#5"], []),
    ("t", "Refs #5", "workspace", ["workspace#5"], []),
    ("t", "Refs github-workflows#6", "workspace", ["github-workflows#6"], []),
    ("t", "```\nRefs branchLeft/workspace#1\n```", "github-workflows", [], []),
    ("t", "<!-- Refs branchLeft/workspace#1 -->", "github-workflows", [], []),
    ("t", "> Refs branchLeft/workspace#1", "github-workflows", [], []),
    ("t", "This relates to branchLeft/workspace#3", "github-workflows", [], []),
    ("t", "Not Refs branchLeft/workspace#1", "github-workflows", [], []),
    ("t", "- Refs branchLeft/workspace#21", "github-workflows", ["workspace#21"], []),
    ("t", "Refs branchLeft/workspace#4560 and branchLeft/workspace#4561",
     "github-workflows", ["workspace#4560", "workspace#4561"], []),
    ("t", "Refs branchLeft/workspace#4560\nCloses branchLeft/workspace#4560",
     "github-workflows", [], ["workspace#4560"]),
    ("t", "Refs branchLeft/other#3", "github-workflows", ["other#3"], []),
    ("t", "Refs [ISSUE branchLeft/workspace#7](https://github.com/branchLeft/workspace/issues/7)",
     "github-workflows", ["workspace#7"], []),
    ("t", "Closes https://github.com/branchLeft/workspace/issues/8",
     "github-workflows", [], ["workspace#8"]),
    ("Closes branchLeft/workspace#9: fix", "", "github-workflows", [], ["workspace#9"]),
    ('Revert "Refs branchLeft/workspace#3"', "", "github-workflows", [], []),
    ("t", "**Refs** branchLeft/workspace#10", "github-workflows", ["workspace#10"], []),
    ("t", "", "github-workflows", [], []),
    ("t", "Refs branchLeft/workspace#1, Closes branchLeft/workspace#2",
     "github-workflows", ["workspace#1"], ["workspace#2"]),
    ("t", "Refs branchLeft/Workspace#11", "github-workflows", ["workspace#11"], []),
    ("t", "Refs branchLeft/workspace#4560.", "github-workflows", ["workspace#4560"], []),
]


class ParseTiesGolden(unittest.TestCase):
    def test_matches_the_workspace_parser_on_every_case(self) -> None:
        for title, body, home, refs, closes in GOLDEN_TIES:
            with self.subTest(body=body, title=title, home=home):
                got_refs, got_closes = pr.parse_ties(title, body, home)
                self.assertEqual(got_refs, refs)
                self.assertEqual(got_closes, closes)


def _never(number: int) -> Optional[bool]:
    raise AssertionError("no workspace issue should have been read, asked for %d" % number)


class NamesIssue(unittest.TestCase):
    def verdict(self, title: str, body: str, repo: str = "branchLeft/github-workflows",
                exists: Optional[Dict[int, Optional[bool]]] = None,
                login: str = "some-human", kind: str = "User") -> pr.Verdict:
        table = exists or {}
        return pr.names_issue_verdict(login, kind, title, body, repo,
                                      lambda n: table.get(n))

    def test_a_named_workspace_issue_that_exists_passes(self) -> None:
        v = self.verdict("t", "Refs branchLeft/workspace#4560", exists={4560: True})
        self.assertEqual(v.status, "pass")
        self.assertIn("workspace#4560", v.detail)

    def test_a_closing_word_in_the_title_passes(self) -> None:
        v = self.verdict("Closes branchLeft/workspace#9: fix", "", exists={9: True})
        self.assertEqual(v.status, "pass")

    def test_a_named_pull_request_fails_with_the_no_issue_message(self) -> None:
        v = self.verdict("t", "Refs branchLeft/workspace#4560", exists={4560: False})
        self.assertEqual(v.status, "fail")
        self.assertEqual(v.detail, pr.NAMES_NO_ISSUE)

    def test_an_unreadable_named_issue_is_refused_not_passed(self) -> None:
        v = self.verdict("t", "Refs branchLeft/workspace#4560", exists={4560: None})
        self.assertEqual(v.status, "refused")

    def test_a_later_issue_that_exists_passes_despite_an_unreadable_one(self) -> None:
        v = self.verdict("t", "Refs branchLeft/workspace#1\nRefs branchLeft/workspace#2",
                         exists={1: None, 2: True})
        self.assertEqual(v.status, "pass")

    def test_unreadable_with_nothing_found_is_refused(self) -> None:
        v = self.verdict("t", "Refs branchLeft/workspace#1 and branchLeft/workspace#2",
                         exists={1: False, 2: None})
        self.assertEqual(v.status, "refused")

    def test_another_repo_is_not_a_workspace_issue(self) -> None:
        v = pr.names_issue_verdict("some-human", "User", "t", "Refs branchLeft/other#3",
                                   "branchLeft/github-workflows", _never)
        self.assertEqual(v.status, "fail")

    def test_a_bare_number_names_this_repo_not_the_workspace(self) -> None:
        v = pr.names_issue_verdict("some-human", "User", "t", "Refs #5",
                                   "branchLeft/github-workflows", _never)
        self.assertEqual(v.status, "fail")

    def test_a_bare_number_in_the_workspace_names_the_workspace(self) -> None:
        seen: List[int] = []

        def exists(n: int) -> Optional[bool]:
            seen.append(n)
            return True

        v = pr.names_issue_verdict("some-human", "User", "t", "Refs #5",
                                   "branchLeft/workspace", exists)
        self.assertEqual(v.status, "pass")
        self.assertEqual(seen, [5])

    def test_a_mention_outside_a_trailer_does_not_count(self) -> None:
        v = self.verdict("t", "This relates to branchLeft/workspace#3")
        self.assertEqual(v.status, "fail")

    def test_fenced_quoted_and_commented_text_does_not_count(self) -> None:
        for body in ("```\nRefs branchLeft/workspace#1\n```",
                     "<!-- Refs branchLeft/workspace#1 -->",
                     "> Refs branchLeft/workspace#1"):
            with self.subTest(body=body):
                self.assertEqual(self.verdict("t", body).status, "fail")

    def test_a_revert_title_names_no_issue(self) -> None:
        v = self.verdict('Revert "Refs branchLeft/workspace#3"', "")
        self.assertEqual(v.status, "fail")

    def test_an_empty_body_fails_rather_than_refusing(self) -> None:
        v = self.verdict("t", "")
        self.assertEqual(v.status, "fail")

    def test_dependabot_is_exempt_only_as_a_bot(self) -> None:
        v = pr.names_issue_verdict("dependabot[bot]", "Bot", "bump", "", "branchLeft/x", _never)
        self.assertEqual(v.status, "pass")
        v = pr.names_issue_verdict("dependabot[bot]", "User", "bump", "", "branchLeft/x", _never)
        self.assertEqual(v.status, "fail")


class OwnerDecisionLabel(unittest.TestCase):
    def test_no_labels_passes(self) -> None:
        self.assertEqual(pr.owner_decision_verdict([]).status, "pass")

    def test_each_owner_decision_label_fails(self) -> None:
        for label in ("needs-rob-judgment", "owner:decision"):
            with self.subTest(label=label):
                v = pr.owner_decision_verdict(["ready", label])
                self.assertEqual(v.status, "fail")
                self.assertIn(label, v.detail)

    def test_the_match_folds_case(self) -> None:
        self.assertEqual(pr.owner_decision_verdict(["Owner:Decision"]).status, "fail")
        self.assertEqual(pr.owner_decision_verdict(["NEEDS-ROB-JUDGMENT"]).status, "fail")

    def test_a_similar_but_different_label_passes(self) -> None:
        self.assertEqual(pr.owner_decision_verdict(["owner:decisions"]).status, "pass")
        self.assertEqual(pr.owner_decision_verdict(["needs-rob-judgement"]).status, "pass")


class WorkspaceIssueRead(unittest.TestCase):
    def fake(self, blob: object) -> pr.FetchJSON:
        def fetch(url: str, token: str) -> Optional[object]:
            self.assertIn("/repos/branchLeft/workspace/issues/4560", url)
            return blob
        return fetch

    def test_an_issue_reads_true(self) -> None:
        got = pr.workspace_issue_exists(4560, "t", self.fake({"number": 4560}))
        self.assertIs(got, True)

    def test_a_pull_request_reads_false(self) -> None:
        got = pr.workspace_issue_exists(
            4560, "t", self.fake({"number": 4560, "pull_request": {"url": "x"}}))
        self.assertIs(got, False)

    def test_a_number_mismatch_reads_false(self) -> None:
        got = pr.workspace_issue_exists(4560, "t", self.fake({"number": 4561}))
        self.assertIs(got, False)

    def test_a_failed_read_reads_none(self) -> None:
        self.assertIsNone(pr.workspace_issue_exists(4560, "t", self.fake(None)))
        self.assertIsNone(pr.workspace_issue_exists(4560, "t", self.fake(["not", "a", "dict"])))


class FetchRedirect(unittest.TestCase):
    """A redirect must not carry the token to another host."""

    def test_a_redirect_is_not_followed_and_the_token_is_not_resent(self) -> None:
        seen: List[Optional[str]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                seen.append(self.headers.get("Authorization"))
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "/target")
                    self.end_headers()
                else:
                    body = b'{"number": 1}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = "http://127.0.0.1:%d/start" % server.server_address[1]
            self.assertIsNone(pr.fetch_json(url, "secret-token"))
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen, ["Bearer secret-token"])


class Event(unittest.TestCase):
    def test_the_pull_request_number_is_read_from_the_event(self) -> None:
        self.assertEqual(pr.event_number('{"number": 42}'), 42)

    def test_a_missing_or_non_integer_number_is_none(self) -> None:
        self.assertIsNone(pr.event_number("{}"))
        self.assertIsNone(pr.event_number('{"number": true}'))
        self.assertIsNone(pr.event_number("not json"))

    def test_a_null_body_is_an_empty_body(self) -> None:
        view = pr.read_view({"title": "t", "body": None, "user": {"login": "a", "type": "User"},
                             "labels": []})
        self.assertIsNotNone(view)
        assert view is not None
        self.assertEqual(view.body, "")

    def test_an_unreadable_view_is_none(self) -> None:
        self.assertIsNone(pr.read_view({"title": 1, "body": "", "user": {}, "labels": []}))


class Refusals(unittest.TestCase):
    def test_no_token_is_refused_before_any_read(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pr.main(["owner-decision-label"]), 2)

    def test_an_unknown_check_is_a_usage_error(self) -> None:
        self.assertEqual(pr.main(["nonsense"]), 2)


if __name__ == "__main__":
    unittest.main()
