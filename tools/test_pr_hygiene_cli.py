#!/usr/bin/env python3
"""End-to-end tests for the pr-hygiene CLI. Run: python3 tools/test_pr_hygiene_cli.py

`main()` runs against a local stand-in for the REST API, with a real event file
and the environment the workflow sets, so pagination, the event shapes, the
header and the exit codes are exercised without the network.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pr_hygiene as pr  # noqa: E402

HEAD = "a" * 40
BASE = "c" * 40
REPO = "branchLeft/some-repo"
NUMBER = 7
PULL = "/repos/%s/pulls/%d" % (REPO, NUMBER)
BOT_REVIEW_USER = {"login": "branchleft-reviewer[bot]", "id": 334340710, "type": "Bot"}
OWNER_USER = {"login": "Rob-branchLeft", "id": 311375434, "type": "User"}
SQUATTER = {"login": "Rob-branchLeft", "id": 999, "type": "User"}
MARKER_PATCH = "@@ -1 +1,2 @@\n x\n+y  # no" + "sec B602"


def pull_object(changed: int = 1, author: Optional[Dict[str, object]] = None,
                labels: Optional[List[str]] = None) -> Dict[str, object]:
    return {"title": "t", "body": "Refs branchLeft/workspace#1",
            "user": author or {"login": "branchleft-agent[bot]", "id": 326212494, "type": "Bot"},
            "labels": [{"name": n} for n in labels or []], "changed_files": changed,
            "head": {"sha": HEAD}, "base": {"sha": BASE}}


def approval(rid: int, user: Dict[str, object], state: str = "APPROVED",
             commit: str = HEAD) -> Dict[str, object]:
    return {"id": rid, "state": state, "commit_id": commit, "user": user,
            "body": "Reviewed-head: " + commit,
            "submitted_at": "2026-12-08T%02d:%02d:00Z" % (rid // 60, rid % 60)}


class Api:
    """A GitHub stand-in: `routes` maps `path?query` (or a bare path) to a JSON body or a
    (status, body) pair; anything else is a 404."""

    def __init__(self) -> None:
        self.routes: Dict[str, object] = {}
        self.raw: Dict[str, str] = {}
        self.requests: List[Tuple[str, Optional[str]]] = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                api.requests.append((self.path, self.headers.get("Authorization")))
                path = self.path.split("?")[0]
                if path in api.raw and "raw" in (self.headers.get("Accept") or ""):
                    self.reply(200, api.raw[path].encode("utf-8"), "text/plain")
                    return
                found = api.routes.get(self.path, api.routes.get(path))
                if found is None:
                    self.reply(404, b'{"message": "Not Found"}', "application/json")
                    return
                status, body = found if isinstance(found, tuple) else (200, found)
                self.reply(status, json.dumps(body).encode("utf-8"), "application/json")

            def reply(self, status: int, body: bytes, kind: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)

    def __enter__(self) -> "Api":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d" % self.server.server_address[1]


class Cli(unittest.TestCase):
    def run_cli(self, api: Api, check: str, event: Optional[Dict[str, object]] = None,
                env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            event_file = Path(directory) / "event.json"
            event_file.write_text(json.dumps(event or {"number": NUMBER}), encoding="utf-8")
            environment = {"GH_TOKEN": "tok", "GITHUB_REPOSITORY": REPO,
                           "GITHUB_EVENT_PATH": str(event_file)}
            environment.update(env or {})
            out = io.StringIO()
            with mock.patch.object(pr, "API", api.url), \
                    mock.patch.dict(os.environ, environment, clear=True), \
                    contextlib.redirect_stdout(out):
                code = pr.main([check])
        return code, out.getvalue()

    def api(self, view: Optional[Dict[str, object]] = None,
            reviews: Optional[List[Dict[str, object]]] = None,
            files: Optional[List[Dict[str, object]]] = None) -> Api:
        api = Api()
        api.routes[PULL] = view or pull_object()
        api.routes[PULL + "/reviews?per_page=100&page=1"] = reviews or []
        api.routes[PULL + "/files?per_page=100&page=1"] = files or []
        return api


class ReviewerApproval(Cli):
    def test_an_approval_at_the_head_passes_with_the_token_sent(self) -> None:
        with self.api(reviews=[approval(1, BOT_REVIEW_USER)]) as api:
            code, out = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS reviewer-approval", out)
        self.assertEqual({auth for _, auth in api.requests}, {"Bearer tok"})

    def test_a_pull_request_review_event_is_read_by_its_nested_number(self) -> None:
        with self.api(reviews=[approval(1, BOT_REVIEW_USER)]) as api:
            code, out = self.run_cli(api, "reviewer-approval",
                                     event={"action": "submitted", "pull_request": {"number": NUMBER}})
        self.assertEqual(code, 0, out)

    def test_no_review_fails_with_exit_one(self) -> None:
        with self.api() as api:
            code, out = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 1)
        self.assertIn("FAIL reviewer-approval", out)

    def test_an_approval_of_an_older_head_fails(self) -> None:
        with self.api(reviews=[approval(1, BOT_REVIEW_USER, commit="d" * 40)]) as api:
            code, _ = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 1)

    def test_a_second_page_of_reviews_is_read(self) -> None:
        filler = [approval(n, {"login": "x%d" % n, "id": 1000 + n, "type": "User"}, "COMMENTED")
                  for n in range(1, 101)]
        with self.api(reviews=filler) as api:
            api.routes[PULL + "/reviews?per_page=100&page=2"] = [approval(500, BOT_REVIEW_USER)]
            code, out = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 0, out)

    def test_an_unreadable_review_list_is_refused_with_exit_two(self) -> None:
        with self.api() as api:
            api.routes[PULL + "/reviews?per_page=100&page=1"] = (500, {"message": "boom"})
            code, out = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", out)

    def test_an_owner_authored_pull_request_passes_without_a_review_read(self) -> None:
        with self.api(view=pull_object(author=OWNER_USER)) as api:
            code, _ = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 0)
        self.assertFalse([p for p, _ in api.requests if "/reviews" in p])

    def test_a_squatted_owner_login_authoring_the_pull_request_fails(self) -> None:
        with self.api(view=pull_object(author=SQUATTER)) as api:
            code, _ = self.run_cli(api, "reviewer-approval")
        self.assertEqual(code, 1)

    def test_a_malformed_owner_id_input_is_refused(self) -> None:
        with self.api(view=pull_object(author=OWNER_USER)) as api:
            code, _ = self.run_cli(api, "reviewer-approval",
                                   env={"PR_HYGIENE_OWNER_ACCOUNT_IDS": "12,x"})
        self.assertEqual(code, 2)

    def test_a_malformed_bot_id_input_is_refused(self) -> None:
        with self.api(reviews=[approval(1, BOT_REVIEW_USER)]) as api:
            code, _ = self.run_cli(api, "reviewer-approval",
                                   env={"PR_HYGIENE_REVIEWER_BOT_ID": "not-a-number"})
        self.assertEqual(code, 2)

    def test_the_inputs_move_the_bot_ids(self) -> None:
        other = {"login": "branchleft-reviewer[bot]", "id": 5, "type": "Bot"}
        with self.api(reviews=[approval(1, other)]) as api:
            code, _ = self.run_cli(api, "reviewer-approval",
                                   env={"PR_HYGIENE_REVIEWER_BOT_ID": "5"})
        self.assertEqual(code, 0)


class NoInlineMarkers(Cli):
    def files(self, patch: Optional[str] = MARKER_PATCH, additions: Optional[int] = None,
              status: str = "modified") -> List[Dict[str, object]]:
        """One file row; a given patch adds one line and removes none unless told otherwise."""
        entry: Dict[str, object] = {"filename": "a.py", "status": status,
                                    "additions": 1 if additions is None else additions,
                                    "deletions": 0}
        if patch is not None:
            entry["patch"] = patch
        return [entry]

    def test_a_clean_diff_passes(self) -> None:
        with self.api(files=self.files("@@ -1 +1,2 @@\n x\n+y")) as api:
            code, out = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 0, out)

    def test_an_added_marker_fails_and_names_the_line(self) -> None:
        with self.api(files=self.files()) as api:
            code, out = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 1)
        self.assertIn("a.py:2 carries nosec", out)

    def test_an_owner_approval_at_the_head_lets_it_pass(self) -> None:
        with self.api(files=self.files(), reviews=[approval(1, OWNER_USER)]) as api:
            code, out = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 0, out)

    def test_a_squatted_owner_login_does_not_clear_it(self) -> None:
        with self.api(files=self.files(), reviews=[approval(1, SQUATTER)]) as api:
            code, _ = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 1)

    def test_a_cut_short_patch_fails_until_the_owner_approves(self) -> None:
        with self.api(files=self.files("@@ -1 +1 @@\n+x", additions=900)) as api:
            code, out = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 1)
        self.assertIn("too large to read in full", out)
        with self.api(files=self.files("@@ -1 +1 @@\n+x", additions=900),
                      reviews=[approval(1, OWNER_USER)]) as api:
            code, _ = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 0)

    def test_a_file_list_shorter_than_the_count_is_refused(self) -> None:
        with self.api(view=pull_object(changed=3), files=self.files()) as api:
            code, _ = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 2)

    def test_more_files_than_the_api_lists_is_refused(self) -> None:
        with self.api(view=pull_object(changed=3001)) as api:
            code, _ = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 2)

    def test_a_patchless_file_is_read_through_the_contents_api(self) -> None:
        with self.api(files=self.files(patch=None, additions=40, status="added")) as api:
            api.raw["/repos/%s/contents/a.py" % REPO] = "x = 1  # no" + "sec\n"
            code, out = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 1, out)
        self.assertIn("a.py:0 carries nosec", out)

    def test_an_unreadable_patchless_file_is_refused(self) -> None:
        with self.api(files=self.files(patch=None, additions=40)) as api:
            code, _ = self.run_cli(api, "no-inline-markers")
        self.assertEqual(code, 2)


class StableBehaviour(Cli):
    def test_the_label_check_still_reads_the_default_labels(self) -> None:
        with self.api(view=pull_object(labels=["owner:decision"])) as api:
            code, _ = self.run_cli(api, "owner-decision-label")
        self.assertEqual(code, 1)

    def test_the_label_input_replaces_the_list(self) -> None:
        with self.api(view=pull_object(labels=["owner:decision", "hold"])) as api:
            code, out = self.run_cli(api, "owner-decision-label",
                                     env={"PR_HYGIENE_OWNER_DECISION_LABELS": "hold"})
        self.assertEqual(code, 1)
        self.assertIn("hold", out)
        with self.api(view=pull_object(labels=["owner:decision"])) as api:
            code, _ = self.run_cli(api, "owner-decision-label",
                                   env={"PR_HYGIENE_OWNER_DECISION_LABELS": "hold"})
        self.assertEqual(code, 0)

    def test_a_blank_label_input_is_the_default_not_an_empty_list(self) -> None:
        with self.api(view=pull_object(labels=["owner:decision"])) as api:
            code, _ = self.run_cli(api, "owner-decision-label",
                                   env={"PR_HYGIENE_OWNER_DECISION_LABELS": " "})
        self.assertEqual(code, 1)

    def test_names_issue_reads_the_issue_with_the_issues_token(self) -> None:
        with self.api() as api:
            api.routes["/repos/branchLeft/workspace/issues/1"] = {"number": 1}
            code, _ = self.run_cli(api, "names-issue", env={"ISSUES_READ_TOKEN": "issues-tok"})
        self.assertEqual(code, 0)
        self.assertIn(("/repos/branchLeft/workspace/issues/1", "Bearer issues-tok"), api.requests)

    def test_names_issue_with_a_token_still_fails_on_a_pull_request(self) -> None:
        with self.api() as api:
            api.routes["/repos/branchLeft/workspace/issues/1"] = {"number": 1, "pull_request": {}}
            code, _ = self.run_cli(api, "names-issue", env={"ISSUES_READ_TOKEN": "issues-tok"})
        self.assertEqual(code, 1)

    def test_names_issue_with_a_token_that_cannot_read_is_refused(self) -> None:
        with self.api() as api:
            code, out = self.run_cli(api, "names-issue", env={"ISSUES_READ_TOKEN": "issues-tok"})
        self.assertEqual(code, 2)
        self.assertIn("could not read branchLeft/workspace#1", out)

    def test_names_issue_without_a_token_passes_on_form_and_reads_no_issue(self) -> None:
        with self.api() as api:
            code, out = self.run_cli(api, "names-issue")
        self.assertEqual(code, 0, out)
        self.assertIn("form only: existence not checked (no token)", out)
        self.assertFalse([p for p, _ in api.requests if "/issues/" in p])

    def test_a_blank_issues_token_is_no_token(self) -> None:
        with self.api() as api:
            code, out = self.run_cli(api, "names-issue", env={"ISSUES_READ_TOKEN": "  "})
        self.assertEqual(code, 0, out)
        self.assertIn("form only", out)
        self.assertFalse([p for p, _ in api.requests if "/issues/" in p])

    def test_names_issue_without_a_token_fails_when_no_issue_is_named(self) -> None:
        view = pull_object()
        view["body"] = "This relates to branchLeft/workspace#1"
        with self.api(view=view) as api:
            code, out = self.run_cli(api, "names-issue")
        self.assertEqual(code, 1)
        self.assertIn("names no issue", out)


if __name__ == "__main__":
    unittest.main()
