#!/usr/bin/env python3
"""Unit tests for tools/ledger*.py. Run: python3 tools/test_ledger.py

No network: the reader and the rules run over JSON built here in the shapes the REST API
answers, through a fake `Api`. Each exception kind has a fixture that must be reported and a
neighbour that must not be, and the real-API client is exercised against a local server.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from collections.abc import Sequence
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar, cast
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ledger as led
import ledger_http as net
import ledger_model as model
import ledger_owners as own
import ledger_read as rd
import ledger_rules as lrules
from ledger_http import Api
from ledger_model import (
    ApiError,
    Config,
    ConfigError,
    Exc,
    Kind,
    NotFoundError,
    PlanHasNoRulesError,
    RateLimitError,
    RepoReport,
    maybe,
    unreadable,
)
from ledger_read import Reader
from ledger_rules import judge_repo

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
REPO = "example-org/example"
PRIVATE = "example-org/private"
MERGED_AT = "2026-12-07T09:00:00Z"
BEFORE_MERGE = "2026-12-07T08:00:00Z"
AFTER_MERGE = "2026-12-07T10:00:00Z"
START = "1" * 40
BASE_SHA = "2" * 40
MERGE = "3" * 40
HEAD = "4" * 40
OLD_HEAD = "5" * 40
CODEOWNERS_TEXT = "/.github/workflows/ @example-org/owners\n"

AGENT = {"login": "agent-app[bot]", "id": 111, "type": "Bot"}
REVIEWER = {"login": "reviewer-app[bot]", "id": 222, "type": "Bot"}
OWNER = {"login": "owner-one", "id": 5, "type": "User"}
STRANGER = {"login": "stranger", "id": 77, "type": "User"}
Json = dict[str, object]


def cfg(
    repos: str = REPO,
    mergers: str = "agent-app[bot]",
    merger_ids: str = "",
    owner_ids: str = "",
    deploy: str = "{}",
    gated: str = "{}",
    bot: str = "",
) -> Config:
    return led.parse_config(
        {
            "unreviewed_bot_merges": bot,
            "repos": repos,
            "window_hours": "26",
            "allowed_mergers": mergers,
            "allowed_merger_ids": merger_ids,
            "reviewer_login": "reviewer-app[bot]",
            "reviewer_id": "222",
            "owners": "owner-one",
            "owner_ids": owner_ids,
            "deploy_workflows": deploy,
            "gated_environments": gated,
            "run_lookback_hours": "240",
        }
    )


def audit_repo(api: Api, config: Config, repo: str) -> RepoReport:
    return judge_repo(Reader(api, config, NOW).read(repo), config)


class FakeApi:
    """Answers by path. A path with a query is looked up whole, then without its query. A
    value that is an ApiError is raised, and a path nobody set answers like a 404."""

    def __init__(self) -> None:
        self.answers: dict[str, object] = {}
        self.calls: list[tuple[str, str]] = []

    def _answer(self, path: str) -> object:
        self.calls.append(("GET", path))
        for key in (path, path.split("?", 1)[0]):
            if key in self.answers:
                found = self.answers[key]
                if isinstance(found, ApiError):
                    raise found
                return found
        missing = f"GET {path} answered HTTP 404"
        raise NotFoundError(missing)

    def get(self, path: str) -> object:
        return self._answer(path)

    def pages(self, path: str, key: str | None = None) -> list[object]:
        answer = self._answer(path)
        listed = answer if key is None else maybe(answer, key, list)
        if not isinstance(listed, list):
            unreadable("a shape this tool cannot read")
        return listed


class LandingApi(FakeApi):
    """A merge lands while the run is reading. The feed and the head are read before it, the
    commit list after, and the merge's pull request is not yet associated at the first look."""

    def __init__(
        self, answers: dict[str, object], early: dict[str, object], lagging_path: str
    ) -> None:
        super().__init__()
        self.answers = answers
        self.early = early
        self.lagging_path = lagging_path
        self.listed = False
        self.looks = 0

    def _answer(self, path: str) -> object:
        key = path.split("?", 1)[0]
        if not self.listed and key in self.early:
            self.calls.append(("GET", path))
            return self.early[key]
        if key == self.lagging_path:
            self.looks += 1
            if self.looks == 1:
                self.calls.append(("GET", path))
                return []
        found = super()._answer(path)
        if key.endswith("/commits"):
            self.listed = True
        return found


def commit_json(
    sha: str,
    author: Json | None = None,
    committer: Json | None = None,
    verified: bool = True,
    date: str = MERGED_AT,
) -> Json:
    return {
        "sha": sha,
        "html_url": f"https://github.com/{REPO}/commit/{sha}",
        "commit": {"committer": {"date": date}, "verification": {"verified": verified}},
        "author": author,
        "committer": committer,
    }


def review_json(
    user: Json, state: str, commit_id: str, submitted: str | None = BEFORE_MERGE
) -> Json:
    blob: Json = {"user": user, "state": state, "commit_id": commit_id}
    if submitted is not None:
        blob["submitted_at"] = submitted
    return blob


_ids = iter(range(1000, 100000))


def check_run(
    name: str = "ci",
    conclusion: str | None = "success",
    status: str = "completed",
    started: str | None = "2026-12-07T08:00:00Z",
    completed: str | None = "2026-12-07T08:30:00Z",
    app: int = 15,
) -> Json:
    return {
        "id": next(_ids),
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": started,
        "completed_at": completed,
        "app": {"id": app},
    }


def status_json(context: str, state: str, created: str = BEFORE_MERGE) -> Json:
    return {"id": next(_ids), "context": context, "state": state, "created_at": created}


def activity_json(
    ident: int,
    kind: str,
    before: str,
    after: str,
    actor: Json | None = AGENT,
    when: str = MERGED_AT,
) -> Json:
    return {
        "id": ident,
        "activity_type": kind,
        "before": before,
        "after": after,
        "timestamp": when,
        "actor": actor,
        "ref": "refs/heads/main",
    }


class World:
    """One repository whose default branch is built up by the tests, with a consistent
    activity chain, commit list and head."""

    def __init__(self, repo: str = REPO) -> None:
        self.repo = repo
        self.api = FakeApi()
        self.api.answers[f"/repos/{repo}"] = {"default_branch": "main", "private": True}
        self.entries: list[Json] = []
        self.commits: list[object] = []
        self.head = START
        self._next = 1
        self.api.answers[f"/repos/{repo}/commits"] = self.commits
        # No required-status-checks rule: every check is judged, under the fallback rule.
        self.api.answers[f"/repos/{repo}/rules/branches/main"] = []
        self.api.answers[f"/repos/{repo}/commits/{BASE_SHA}"] = commit_json(BASE_SHA)

    def require(self, contexts: Sequence[str], *, merge_queue: bool = False) -> None:
        """The branch's rules require these checks (and, optionally, use a merge queue)."""
        rules: list[Json] = [
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": c} for c in contexts]},
            }
        ]
        if merge_queue:
            rules.append({"type": "merge_queue", "parameters": {}})
        self.api.answers[f"/repos/{self.repo}/rules/branches/main"] = rules

    def _entry(
        self,
        kind: str,
        after: str,
        actor: Json | None,
        when: str = MERGED_AT,
        before: str | None = None,
    ) -> None:
        self.entries.append(
            activity_json(
                self._next, kind, self.head if before is None else before, after, actor, when
            )
        )
        self._next += 1
        self.head = after

    def add_direct_commit(
        self,
        sha: str,
        author: Json | None = OWNER,
        committer: Json | None = OWNER,
        actor: Json | None = OWNER,
        verified: bool = True,
    ) -> None:
        listed = commit_json(sha, author, committer, verified)
        self.api.answers[f"/repos/{self.repo}/compare/{self.head}...{sha}"] = {"commits": [listed]}
        self._entry("push", sha, actor)
        self.commits.append(listed)

    def add_activity(
        self,
        kind: str,
        after: str,
        actor: Json | None = OWNER,
        when: str = MERGED_AT,
        before: str | None = None,
    ) -> None:
        self._entry(kind, after, actor, when, before)

    def add_merged_pull(
        self,
        number: int,
        sha: str,
        head: str,
        merged_by: Json | None = AGENT,
        reviews: Sequence[object] | None = None,
        check_runs: Sequence[Json] | None = None,
        statuses: Sequence[Json] | None = None,
        base: str = "main",
        kind: str = "pr_merge",
        merge_commit: str | None = None,
        on_merge_commit: bool = False,
        title: str = "A change",
        author: str = "agent-app[bot]",
        touched: Sequence[Json] = (),
    ) -> None:
        """`on_merge_commit`: the checks ran on the merge commit (a merge queue), not the head.
        `touched`: the files the pull request changed, as the files endpoint lists them."""
        repo = self.repo
        self._entry(kind, sha, merged_by or AGENT)
        self.commits.append(commit_json(sha, AGENT, {"login": "web-flow"}))
        self.api.answers[f"/repos/{repo}/commits/{sha}/pulls"] = [
            {
                "number": number,
                "merged_at": MERGED_AT,
                "base": {"ref": base},
                "merge_commit_sha": merge_commit or sha,
            }
        ]
        self.api.answers[f"/repos/{repo}/pulls/{number}/files?per_page=100"] = list(touched)
        self.api.answers[f"/repos/{repo}/pulls/{number}"] = {
            "number": number,
            "title": title,
            "user": {"login": author},
            "html_url": f"https://github.com/{repo}/pull/{number}",
            "base": {"ref": base, "sha": BASE_SHA},
            "head": {"sha": head},
            "merge_commit_sha": merge_commit or sha,
            "merged_at": MERGED_AT,
            "merged_by": merged_by,
        }
        approved = [review_json(REVIEWER, "APPROVED", head)]
        self.api.answers[f"/repos/{repo}/pulls/{number}/reviews"] = (
            approved if reviews is None else list(reviews)
        )
        runs = [check_run()] if check_runs is None else list(check_runs)
        where = merge_commit or sha if on_merge_commit else head
        self.api.answers[f"/repos/{repo}/commits/{where}/check-runs"] = {
            "total_count": len(runs),
            "check_runs": runs,
        }
        self.api.answers[f"/repos/{repo}/commits/{where}/statuses"] = (
            [] if statuses is None else list(statuses)
        )

    def audit(self, config: Config | None = None) -> RepoReport:
        self.api.answers[f"/repos/{self.repo}/activity"] = list(reversed(self.entries))
        self.api.answers[f"/repos/{self.repo}/branches/main"] = {"commit": {"sha": self.head}}
        return audit_repo(self.api, config or cfg(self.repo), self.repo)


def kinds(report: RepoReport) -> list[str]:
    return [e.kind for e in report.exceptions]


class CleanFixture(unittest.TestCase):
    def test_an_approved_agent_merge_is_clean_and_counted(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = world.audit()
        self.assertEqual(report.exceptions, [])
        self.assertEqual(
            (report.activity_entries, report.commits, report.pull_requests, report.deployments),
            (1, 1, 1, 0),
        )
        self.assertEqual(report.default_branch, "main")

    def test_a_merge_queue_entry_is_judged_like_a_merge(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40, kind="merge_queue_merge")
        self.assertEqual(world.audit().exceptions, [])
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40, kind="merge_queue_merge", reviews=[])
        self.assertEqual(kinds(world.audit()), [Kind.UNAPPROVED])

    def test_two_commits_of_one_pull_request_judge_it_once(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        extra = "c" * 40
        world.commits.append(commit_json(extra, AGENT, OWNER))
        world.api.answers[f"/repos/{REPO}/commits/{extra}/pulls"] = world.api.answers[
            f"/repos/{REPO}/commits/{'a' * 40}/pulls"
        ]
        report = world.audit()
        self.assertEqual((report.commits, report.pull_requests, report.exceptions), (2, 1, []))

    def test_an_owner_merge_with_an_owner_approval_is_clean_without_listing_the_owner_as_a_merger(
        self,
    ) -> None:
        world = World()
        head = "b" * 40
        world.add_merged_pull(
            2, "a" * 40, head, merged_by=OWNER, reviews=[review_json(OWNER, "APPROVED", head)]
        )
        self.assertEqual(world.audit(cfg(mergers="agent-app[bot]")).exceptions, [])

    def test_neutral_skipped_and_stale_checks_are_clean(self) -> None:
        world = World()
        runs = [
            check_run(n, c)
            for n, c in (("a", "neutral"), ("b", "skipped"), ("c", "stale"), ("d", "success"))
        ]
        world.add_merged_pull(3, "a" * 40, "b" * 40, check_runs=runs)
        self.assertEqual(world.audit().exceptions, [])

    def test_the_window_asks_for_the_smallest_period_that_holds_it(self) -> None:
        world = World()
        world.audit()
        self.assertTrue(any("time_period=week" in path for _, path in world.api.calls))
        self.assertEqual(
            [rd.period_for(h) for h in (1, 24, 26, 168, 200, 720, 744, 3000)],
            ["day", "day", "week", "week", "month", "month", "quarter", "year"],
        )

    def test_the_commit_list_is_asked_for_the_window(self) -> None:
        world = World()
        world.audit()
        self.assertTrue(any("since=2026-12-06T10:00:00Z" in path for _, path in world.api.calls))


class DirectPush(unittest.TestCase):
    def test_a_push_is_reported_with_the_actor_and_its_commits(self) -> None:
        world = World()
        world.add_direct_commit(
            "e" * 40, author=OWNER, committer={"login": "web-flow"}, actor=OWNER
        )
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.NO_PR)
        self.assertEqual((found.sha, found.pr, found.who), ("e" * 40, None, "owner-one"))
        self.assertIn("Direct push to main by owner-one", found.description)
        self.assertIn("authors owner-one", found.description)
        self.assertIn("committers web-flow", found.description)
        self.assertIn("1 of 1 verified", found.description)
        self.assertEqual(found.url, f"https://github.com/{REPO}/commit/{'e' * 40}")

    def test_a_back_dated_commit_is_found_because_the_feed_does_not_read_commit_dates(self) -> None:
        world = World()
        sha = "e" * 40
        world.api.answers[f"/repos/{REPO}/compare/{START}...{sha}"] = {
            "commits": [commit_json(sha, OWNER, OWNER, date="2026-12-01T00:00:00Z")]
        }
        world.add_activity("push", sha)  # the commit list filters by date and never lists it
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.NO_PR])
        self.assertEqual(report.commits, 1)

    def test_four_commits_pushed_one_by_one_to_a_private_main_are_four_records(self) -> None:
        world = World(PRIVATE)
        shas = [c * 40 for c in "abcd"]
        for sha in shas:
            world.add_direct_commit(sha)
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.NO_PR] * 4)
        self.assertEqual([e.sha for e in report.exceptions], shas)
        self.assertEqual({e.who for e in report.exceptions}, {"owner-one"})
        self.assertEqual((report.commits, report.pull_requests, report.activity_entries), (4, 0, 4))

    def test_one_push_of_four_commits_is_one_record_that_names_them_all(self) -> None:
        world = World()
        shas = [c * 40 for c in "abcd"]
        world.api.answers[f"/repos/{REPO}/compare/{START}...{shas[-1]}"] = {
            "commits": [commit_json(s, OWNER, OWNER) for s in shas]
        }
        world.add_activity("push", shas[-1])
        report = world.audit()
        (found,) = report.exceptions
        self.assertIn("4 commit(s)", found.description)
        self.assertIn("aaaaaaa, bbbbbbb, ccccccc, ddddddd", found.description)
        self.assertEqual(report.commits, 4)

    def test_a_push_whose_comparison_cannot_be_read_is_still_a_record(self) -> None:
        world = World()
        world.add_activity("push", "e" * 40)
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.NO_PR)
        self.assertIn("could not be listed", found.description)

    def test_an_unverified_commit_is_counted_not_judged(self) -> None:
        world = World()
        sha = "e" * 40
        world.api.answers[f"/repos/{REPO}/compare/{START}...{sha}"] = {
            "commits": [commit_json(sha, None, None, verified=False)]
        }
        world.add_activity("push", sha)
        (found,) = world.audit().exceptions
        self.assertIn("authors no GitHub account", found.description)
        self.assertIn("0 of 1 verified", found.description)

    def test_a_merge_entry_with_no_merged_pull_request_is_a_record(self) -> None:
        world = World()
        world.add_merged_pull(9, "a" * 40, "b" * 40, base="release")
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.NO_PR)
        self.assertIn("no merged pull request is associated", found.description)

    def test_an_open_pull_request_that_holds_the_commit_is_not_a_route(self) -> None:
        world = World()
        world.add_merged_pull(9, "a" * 40, "b" * 40)
        world.api.answers[f"/repos/{REPO}/commits/{'a' * 40}/pulls"] = [
            {"number": 9, "merged_at": None, "base": {"ref": "main"}}
        ]
        self.assertEqual(kinds(world.audit()), [Kind.NO_PR])

    def test_a_merge_commit_that_is_not_the_pull_requests_merge_result_is_a_record(self) -> None:
        world = World()
        world.add_merged_pull(9, "a" * 40, "b" * 40, merge_commit="f" * 40)
        found = world.audit().exceptions
        self.assertEqual([e.kind for e in found], [Kind.NO_PR])
        self.assertIn("not the merge result of PR #9", found[0].description)

    def test_a_listed_commit_the_feed_does_not_account_for_is_found_by_the_cross_check(
        self,
    ) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        stray = "5" * 40
        world.commits.append(commit_json(stray, OWNER, OWNER))
        world.api.answers[f"/repos/{REPO}/commits/{stray}/pulls"] = []
        (found,) = world.audit().exceptions
        self.assertEqual((found.kind, found.sha), (Kind.NO_PR, stray))
        self.assertIn("no push in the activity feed", found.description)

    def test_a_listed_commit_of_a_rebase_merge_is_covered_by_its_pull_request(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        earlier = "5" * 40
        world.commits.append(commit_json(earlier, OWNER, OWNER))
        world.api.answers[f"/repos/{REPO}/commits/{earlier}/pulls"] = world.api.answers[
            f"/repos/{REPO}/commits/{'a' * 40}/pulls"
        ]
        self.assertEqual(world.audit().exceptions, [])


class HistoryRewritten(unittest.TestCase):
    def test_a_force_push_is_reported(self) -> None:
        world = World()
        world.add_activity("force_push", "e" * 40, actor=OWNER)
        (found,) = world.audit().exceptions
        self.assertEqual((found.kind, found.who), (Kind.REWRITTEN, "owner-one"))
        self.assertIn("Force push to main", found.description)

    def test_a_deleted_and_recreated_branch_is_two_records(self) -> None:
        world = World()
        zero = "0" * 40
        world.add_activity("branch_deletion", zero)
        world.add_activity("branch_creation", "e" * 40, before=zero)
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.REWRITTEN, Kind.REWRITTEN])
        self.assertIn("was deleted", report.exceptions[0].description)
        self.assertIn("was created", report.exceptions[1].description)

    def test_an_entry_before_the_window_is_not_reported(self) -> None:
        world = World()
        world.add_activity("force_push", "e" * 40, when="2026-12-01T00:00:00Z")
        report = world.audit()
        self.assertEqual((report.exceptions, report.activity_entries), ([], 0))


class Continuity(unittest.TestCase):
    def test_a_merge_that_lands_while_the_run_reads_is_found_by_a_second_read_of_the_feed(
        self,
    ) -> None:
        full = World()
        full.add_merged_pull(1, "a" * 40, "b" * 40)
        full.add_merged_pull(2, "c" * 40, "d" * 40)
        feed = f"/repos/{REPO}/activity"
        head = f"/repos/{REPO}/branches/main"
        full.api.answers[feed] = list(reversed(full.entries))
        full.api.answers[head] = {"commit": {"sha": full.head}}
        early: dict[str, object] = {
            feed: list(reversed(full.entries[:1])),
            head: {"commit": {"sha": "a" * 40}},
        }
        api = LandingApi(full.api.answers, early, f"/repos/{REPO}/commits/{'c' * 40}/pulls")
        report = audit_repo(api, cfg(), REPO)
        self.assertEqual(report.exceptions, [])
        self.assertEqual((report.activity_entries, report.pull_requests), (2, 2))

    def test_a_gap_in_the_chain_is_unreadable(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.add_merged_pull(2, "c" * 40, "d" * 40)
        world.entries[1]["before"] = "9" * 40
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("a gap in the activity", found.description)

    def test_a_gap_before_the_window_is_not_reported(self) -> None:
        world = World()
        world.add_activity("push", "a" * 40, when="2026-12-01T00:00:00Z")
        world.add_activity("push", "b" * 40, when="2026-12-01T01:00:00Z", before="9" * 40)
        self.assertEqual(world.audit().exceptions, [])

    def test_a_feed_that_stops_short_of_the_head_is_unreadable(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.audit()
        world.api.answers[f"/repos/{REPO}/branches/main"] = {"commit": {"sha": "9" * 40}}
        report = audit_repo(world.api, cfg(), REPO)
        (found,) = report.exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("does not reach the head", found.description)

    def test_an_unreadable_feed_is_unreadable_not_an_empty_window(self) -> None:
        world = World()
        world.api.answers[f"/repos/{REPO}/branches/main"] = {"commit": {"sha": START}}
        world.api.answers[f"/repos/{REPO}/activity"] = ApiError("GET activity answered HTTP 500")
        report = audit_repo(world.api, cfg(), REPO)
        self.assertEqual(kinds(report), [Kind.UNREADABLE])

    def test_an_entry_of_an_unknown_type_is_unreadable(self) -> None:
        world = World()
        world.add_activity("teleport", "e" * 40)
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("teleport", found.description)

    def test_an_entry_missing_its_fields_is_unreadable(self) -> None:
        world = World()
        world.add_activity("push", "e" * 40)
        world.entries[0]["after"] = "not a sha"
        self.assertEqual(kinds(world.audit()), [Kind.UNREADABLE])


class UnapprovedMerge(unittest.TestCase):
    def kinds_for(self, reviews: Sequence[object], head: str = "b" * 40) -> list[str]:
        world = World()
        world.add_merged_pull(4, "a" * 40, head, reviews=reviews)
        return kinds(world.audit())

    def test_no_review_at_all(self) -> None:
        self.assertEqual(self.kinds_for([]), [Kind.UNAPPROVED])

    def test_an_approval_of_an_earlier_head_does_not_count(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(REVIEWER, "APPROVED", "9" * 40)]), [Kind.UNAPPROVED]
        )

    def test_a_comment_does_not_approve(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(REVIEWER, "COMMENTED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_a_later_change_request_withdraws_the_approval(self) -> None:
        reviews = [
            review_json(REVIEWER, "APPROVED", "b" * 40),
            review_json(REVIEWER, "CHANGES_REQUESTED", "b" * 40),
        ]
        self.assertEqual(self.kinds_for(reviews), [Kind.UNAPPROVED])

    def test_a_dismissed_approval_does_not_count(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(REVIEWER, "DISMISSED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_a_later_comment_does_not_withdraw_the_approval(self) -> None:
        reviews = [
            review_json(REVIEWER, "APPROVED", "b" * 40),
            review_json(REVIEWER, "COMMENTED", "b" * 40),
        ]
        self.assertEqual(self.kinds_for(reviews), [])

    def test_an_approval_given_after_the_merge_does_not_count(self) -> None:
        late = review_json(REVIEWER, "APPROVED", "b" * 40, submitted=AFTER_MERGE)
        self.assertEqual(self.kinds_for([late]), [Kind.UNAPPROVED])

    def test_an_approval_given_at_the_instant_of_the_merge_counts(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(REVIEWER, "APPROVED", "b" * 40, submitted=MERGED_AT)]), []
        )

    def test_a_change_request_after_the_merge_does_not_withdraw_an_earlier_approval(self) -> None:
        reviews = [
            review_json(REVIEWER, "APPROVED", "b" * 40),
            review_json(REVIEWER, "CHANGES_REQUESTED", "b" * 40, submitted=AFTER_MERGE),
        ]
        self.assertEqual(self.kinds_for(reviews), [])

    def test_an_approval_with_no_submission_time_does_not_count(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(REVIEWER, "APPROVED", "b" * 40, submitted=None)]),
            [Kind.UNAPPROVED],
        )

    def test_an_approval_by_a_stranger_does_not_count(self) -> None:
        self.assertEqual(
            self.kinds_for([review_json(STRANGER, "APPROVED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_the_reviewer_login_with_the_wrong_id_does_not_count(self) -> None:
        impostor = {"login": "reviewer-app[bot]", "id": 999, "type": "Bot"}
        self.assertEqual(
            self.kinds_for([review_json(impostor, "APPROVED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_the_reviewer_id_under_another_login_does_not_count(self) -> None:
        renamed = {"login": "other-app[bot]", "id": 222, "type": "Bot"}
        self.assertEqual(
            self.kinds_for([review_json(renamed, "APPROVED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_a_user_account_cannot_stand_in_for_the_reviewer_bot(self) -> None:
        user = {"login": "reviewer-app[bot]", "id": 222, "type": "User"}
        self.assertEqual(
            self.kinds_for([review_json(user, "APPROVED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_a_bot_with_an_owner_login_is_not_an_owner(self) -> None:
        bot = {"login": "owner-one", "id": 5, "type": "Bot"}
        self.assertEqual(
            self.kinds_for([review_json(bot, "APPROVED", "b" * 40)]), [Kind.UNAPPROVED]
        )

    def test_an_owner_with_the_wrong_id_is_not_an_owner_when_ids_are_given(self) -> None:
        world = World()
        impostor = {"login": "owner-one", "id": 6, "type": "User"}
        world.add_merged_pull(
            4, "a" * 40, "b" * 40, reviews=[review_json(impostor, "APPROVED", "b" * 40)]
        )
        self.assertEqual(kinds(world.audit(cfg(owner_ids="5"))), [Kind.UNAPPROVED])

    def test_one_qualifying_approval_among_others_is_enough(self) -> None:
        reviews = [
            review_json(STRANGER, "CHANGES_REQUESTED", "b" * 40),
            review_json(REVIEWER, "APPROVED", "b" * 40),
        ]
        self.assertEqual(self.kinds_for(reviews), [])

    def test_the_record_names_the_pull_request_and_who_merged_it(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, reviews=[])
        (found,) = world.audit().exceptions
        self.assertEqual((found.pr, found.who, found.sha), (4, "agent-app[bot]", "b" * 40))
        self.assertEqual(found.url, f"https://github.com/{REPO}/pull/4")
        self.assertEqual(found.when, MERGED_AT)


NO_RULES_PLAN = "Upgrade to GitHub Pro or make this repository public to enable this feature."


class NoRulesOnThePlan(unittest.TestCase):
    """A private repository on the free plan answers 403 for its branch rules. That exact answer
    means the repository has no rules, and every other rule still runs. Any other 403 is
    unreadable."""

    def world(self, error: ApiError) -> World:
        world = World()
        world.api.answers[f"/repos/{REPO}/rules/branches/main"] = error
        return world

    def test_the_exact_answer_is_a_note_and_not_an_exception(self) -> None:
        world = self.world(PlanHasNoRulesError(f"GET rules answered HTTP 403: {NO_RULES_PLAN}"))
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = world.audit()
        self.assertEqual(report.exceptions, [])
        self.assertTrue(
            any("GitHub enforces no merge rules here: the plan has none" in n for n in report.notes)
        )

    def test_an_unapproved_merge_in_such_a_repository_is_still_reported(self) -> None:
        world = self.world(PlanHasNoRulesError(f"GET rules answered HTTP 403: {NO_RULES_PLAN}"))
        world.add_merged_pull(4, "a" * 40, "b" * 40, reviews=[])
        self.assertEqual(kinds(world.audit()), [Kind.UNAPPROVED])

    def test_another_403_is_unreadable_and_not_a_note(self) -> None:
        world = self.world(ApiError("GET rules answered HTTP 403"))
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.UNREADABLE])
        self.assertFalse(any("no merge rules" in n for n in report.notes))

    def test_the_exact_answer_on_a_public_repository_is_unreadable_and_not_a_note(self) -> None:
        # GitHub sends this message only for a private repository; a public one cannot have it.
        world = self.world(PlanHasNoRulesError(f"GET rules answered HTTP 403: {NO_RULES_PLAN}"))
        world.api.answers[f"/repos/{REPO}"] = {"default_branch": "main", "private": False}
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.UNREADABLE])
        self.assertFalse(any("no merge rules" in n for n in report.notes))

    def test_the_exact_answer_on_another_endpoint_is_unreadable_and_not_a_note(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.api.answers[f"/repos/{REPO}/pulls/1/reviews"] = PlanHasNoRulesError(
            f"GET reviews answered HTTP 403: {NO_RULES_PLAN}"
        )
        report = world.audit()
        self.assertEqual(kinds(report), [Kind.UNREADABLE])
        self.assertFalse(any("no merge rules" in n for n in report.notes))


class OwnerActs(unittest.TestCase):
    """An act of the owner, by login and numeric id, is the owner's own and is noted, not
    reported. Without owner ids a login alone is not proof, so it stays an exception. A rewrite
    of the branch stays an exception whoever made it."""

    def test_an_owner_merge_without_approval_is_a_note_when_the_owner_id_matches(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[])
        report = world.audit(cfg(owner_ids="5"))
        self.assertEqual(report.exceptions, [])
        self.assertTrue(
            any("merged by the owner without another approval" in n for n in report.notes)
        )

    def test_an_owner_merge_with_the_wrong_owner_id_stays_an_exception(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[])
        found = kinds(world.audit(cfg(owner_ids="6")))
        self.assertIn(Kind.UNAPPROVED, found)
        self.assertIn(Kind.MERGER, found)

    def test_an_owner_merge_with_no_owner_ids_stays_an_exception(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[])
        self.assertEqual(kinds(world.audit(cfg(owner_ids=""))), [Kind.UNAPPROVED])

    def test_an_owner_push_with_no_pull_request_is_a_note_when_the_owner_id_matches(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        report = world.audit(cfg(owner_ids="5"))
        self.assertEqual(report.exceptions, [])
        self.assertTrue(any("pushed by the owner with no pull request" in n for n in report.notes))

    def test_an_owner_push_with_the_wrong_owner_id_stays_a_record(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        self.assertEqual(kinds(world.audit(cfg(owner_ids="6"))), [Kind.NO_PR])

    def test_an_owner_force_push_is_still_an_exception(self) -> None:
        world = World()
        world.add_activity("force_push", "c" * 40, actor=OWNER)
        self.assertEqual(kinds(world.audit(cfg(owner_ids="5"))), [Kind.REWRITTEN])

    def prepare(self, world: World) -> None:
        world.api.answers[f"/repos/{REPO}/activity"] = list(reversed(world.entries))
        world.api.answers[f"/repos/{REPO}/branches/main"] = {"commit": {"sha": world.head}}

    def summary(self, world: World) -> led.Report:
        self.prepare(world)
        return led.audit_all(world.api, cfg(owner_ids="5"), NOW)

    def test_the_first_line_counts_the_owners_own_acts_and_says_check_they_were_yours(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[])
        report = self.summary(world)
        self.assertEqual(report.exceptions(), [])
        self.assertEqual(report.total("owner_acts"), 2)
        line = "2 changes by your own account: check they were yours."
        self.assertTrue(led.clean_line(report).endswith(line))
        self.assertIn(line, led.render_markdown(report))

    def test_a_single_owner_act_is_named_in_the_singular(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[])
        self.assertTrue(
            led.clean_line(self.summary(world)).endswith(
                "1 change by your own account: check it was yours."
            )
        )

    def test_the_stdout_line_carries_the_owners_own_acts(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        self.prepare(world)
        with tempfile.TemporaryDirectory() as directory:
            args = led.build_parser().parse_args(
                [
                    "audit",
                    "--repos",
                    REPO,
                    "--reviewer-login",
                    "reviewer-app[bot]",
                    "--reviewer-id",
                    "222",
                    "--owners",
                    "owner-one",
                    "--owner-ids",
                    "5",
                    "--allowed-mergers",
                    "agent-app[bot]",
                    "--json-out",
                    str(Path(directory) / "report.json"),
                ]
            )
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = led.run_audit(args, api=world.api, now=NOW)
        self.assertEqual(code, 0)
        self.assertIn("1 change by your own account: check it was yours.", out.getvalue())
        self.assertTrue(out.getvalue().startswith("No exceptions in"))

    def test_the_json_totals_count_the_owners_own_acts_under_their_own_key(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        blob = led.report_json(self.summary(world))
        self.assertEqual(
            blob["totals"],
            {
                "repos": 1,
                "commits": 1,
                "pull_requests": 0,
                "deployments": 0,
                "checks_not_required": 0,
                "owner_acts": 1,
                "exceptions": 0,
            },
        )

    def test_the_push_note_carries_the_commits_authors_committers_and_verified_count(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER)
        report = world.audit(cfg(owner_ids="5"))
        (note,) = [n for n in report.notes if "pushed by the owner" in n]
        self.assertIn("ccccccc", note)
        self.assertIn("authors owner-one", note)
        self.assertIn("committers owner-one", note)
        self.assertIn("1 of 1 verified", note)

    def test_an_owner_push_with_an_unverified_commit_stays_an_exception(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, actor=OWNER, verified=False)
        self.assertEqual(kinds(world.audit(cfg(owner_ids="5"))), [Kind.NO_PR])

    def test_an_owner_authored_commit_pushed_by_another_account_stays_an_exception(self) -> None:
        world = World()
        world.add_direct_commit("c" * 40, author=OWNER, committer=OWNER, actor=AGENT)
        self.assertEqual(kinds(world.audit(cfg(owner_ids="5"))), [Kind.NO_PR])

    def test_a_lookalike_login_with_the_owner_id_stays_an_exception(self) -> None:
        lookalike = {"login": "owner-one-2", "id": 5, "type": "User"}
        world = World()
        world.add_direct_commit("c" * 40, actor=lookalike)
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=lookalike, reviews=[])
        found = kinds(world.audit(cfg(owner_ids="5")))
        self.assertIn(Kind.NO_PR, found)
        self.assertIn(Kind.UNAPPROVED, found)
        self.assertIn(Kind.MERGER, found)

    def test_the_owner_login_typed_as_a_bot_stays_an_exception(self) -> None:
        typed_bot = {"login": "owner-one", "id": 5, "type": "Bot"}
        world = World()
        world.add_direct_commit("c" * 40, actor=typed_bot)
        self.assertEqual(kinds(world.audit(cfg(owner_ids="5"))), [Kind.NO_PR])
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=typed_bot, reviews=[])
        found = kinds(world.audit(cfg(owner_ids="5")))
        self.assertIn(Kind.UNAPPROVED, found)
        self.assertIn(Kind.MERGER, found)

    def test_the_merge_note_carries_the_title_author_and_merged_head(self) -> None:
        world = World()
        world.add_merged_pull(
            4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[], title="Fix the thing"
        )
        report = world.audit(cfg(owner_ids="5"))
        (note,) = [n for n in report.notes if "merged by the owner" in n]
        self.assertIn("/pull/4", note)
        self.assertIn("Fix the thing", note)
        self.assertIn("by agent-app[bot]", note)
        self.assertIn("merged head bbbbbbb", note)

    def test_an_owner_merge_note_shows_the_last_approval_at_an_earlier_head(self) -> None:
        # Auto-merge: a head pushed after the approval is merged on the owner's account. The data
        # cannot say who pushed that head, so it stays a note, and the note shows the gap.
        world = World()
        earlier = review_json(REVIEWER, "APPROVED", "c" * 40)
        world.add_merged_pull(4, "a" * 40, "b" * 40, merged_by=OWNER, reviews=[earlier])
        report = world.audit(cfg(owner_ids="5"))
        self.assertEqual(report.exceptions, [])
        (note,) = [n for n in report.notes if "merged by the owner" in n]
        self.assertIn("last approval given before the merge was at ccccccc", note)


class UnexpectedMerger(unittest.TestCase):
    def kinds_for(self, merged_by: Json | None, config: Config | None = None) -> list[str]:
        world = World()
        head = "b" * 40
        world.add_merged_pull(
            5,
            "a" * 40,
            head,
            merged_by=merged_by,
            reviews=[review_json(REVIEWER, "APPROVED", head)],
        )
        return kinds(world.audit(config))

    def test_a_stranger_who_merged(self) -> None:
        self.assertEqual(self.kinds_for(STRANGER), [Kind.MERGER])

    def test_a_pull_request_with_no_merger_recorded(self) -> None:
        world = World()
        world.add_merged_pull(5, "a" * 40, "b" * 40)
        world.api.answers[f"/repos/{REPO}/pulls/5"] = {
            "number": 5,
            "html_url": "u",
            "head": {"sha": "b" * 40},
            "merged_at": MERGED_AT,
            "merged_by": None,
        }
        self.assertEqual(kinds(world.audit()), [Kind.MERGER])

    def test_an_allowed_bot_login_as_a_user_type_is_refused(self) -> None:
        self.assertEqual(
            self.kinds_for({"login": "agent-app[bot]", "id": 111, "type": "User"}), [Kind.MERGER]
        )

    def test_an_owner_login_as_a_bot_type_is_refused(self) -> None:
        self.assertEqual(
            self.kinds_for({"login": "owner-one", "id": 5, "type": "Bot"}), [Kind.MERGER]
        )

    def test_a_merger_id_outside_the_allowed_ids_is_refused(self) -> None:
        self.assertEqual(self.kinds_for(AGENT, cfg(merger_ids="999")), [Kind.MERGER])

    def test_a_merger_id_inside_the_allowed_ids_is_accepted(self) -> None:
        self.assertEqual(self.kinds_for(AGENT, cfg(merger_ids="111")), [])

    def test_an_owner_is_accepted_by_owner_id_and_refused_with_another(self) -> None:
        self.assertEqual(self.kinds_for(OWNER, cfg(merger_ids="111", owner_ids="5")), [])
        self.assertEqual(
            self.kinds_for(
                {"login": "owner-one", "id": 6, "type": "User"},
                cfg(merger_ids="111", owner_ids="5"),
            ),
            [Kind.MERGER],
        )

    def test_an_owner_hand_merge_is_not_noise_when_the_owner_is_configured(self) -> None:
        self.assertEqual(self.kinds_for(OWNER, cfg(mergers="agent-app[bot]")), [])

    def test_logins_compare_without_regard_to_case(self) -> None:
        self.assertEqual(self.kinds_for({"login": "Owner-One", "id": 5, "type": "User"}), [])


class RedAtMerge(unittest.TestCase):
    def found(
        self, runs: Sequence[Json] | None = None, statuses: Sequence[Json] | None = None
    ) -> list[Exc]:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=runs, statuses=statuses)
        # Every check here is a required one, so each is judged.
        listed = [check_run()] if runs is None else runs
        world.require(
            [str(r["name"]) for r in listed if "name" in r]
            + [str(s["context"]) for s in statuses or []]
        )
        return world.audit().exceptions

    def test_each_red_conclusion_is_reported(self) -> None:
        for conclusion in ("failure", "cancelled", "timed_out"):
            with self.subTest(conclusion=conclusion):
                found = self.found([check_run("build", conclusion)])
                self.assertEqual([e.kind for e in found], [Kind.RED])
                self.assertIn("build", found[0].description)

    def test_a_check_still_queued_or_in_progress_at_the_merge_is_red(self) -> None:
        for status in ("queued", "in_progress"):
            with self.subTest(status=status):
                found = self.found([check_run("ci", None, status=status, completed=None)])
                self.assertEqual([e.kind for e in found], [Kind.RED])
                self.assertIn("pending at merge", found[0].description)

    def test_a_check_that_finished_green_after_the_merge_was_not_finished_at_the_merge(
        self,
    ) -> None:
        found = self.found([check_run("ci", "success", completed=AFTER_MERGE)])
        self.assertEqual([e.kind for e in found], [Kind.RED])

    def test_a_check_that_failed_after_the_merge_is_red(self) -> None:
        found = self.found([check_run("ci", "failure", completed=AFTER_MERGE)])
        self.assertEqual([e.kind for e in found], [Kind.RED])

    def test_a_green_rerun_after_the_merge_does_not_hide_a_red_run(self) -> None:
        runs = [
            check_run("ci", "failure"),
            check_run("ci", "success", started=AFTER_MERGE, completed="2026-12-07T10:30:00Z"),
        ]
        found = self.found(runs)
        self.assertEqual([e.kind for e in found], [Kind.RED])
        self.assertIn("ci (failure)", found[0].description)

    def test_a_green_rerun_before_the_merge_does_clear_an_earlier_red_run(self) -> None:
        runs = [
            check_run(
                "ci", "failure", started="2026-12-07T07:00:00Z", completed="2026-12-07T07:30:00Z"
            ),
            check_run(
                "ci", "success", started="2026-12-07T08:00:00Z", completed="2026-12-07T08:30:00Z"
            ),
        ]
        self.assertEqual(self.found(runs), [])

    def test_the_same_check_name_from_two_apps_is_two_checks(self) -> None:
        runs = [check_run("ci", "failure", app=1), check_run("ci", "success", app=2)]
        self.assertEqual([e.kind for e in self.found(runs)], [Kind.RED])

    def test_a_failing_status_is_red_by_context(self) -> None:
        found = self.found(statuses=[status_json("legacy/ci", "failure")])
        self.assertEqual([e.kind for e in found], [Kind.RED])
        self.assertIn("legacy/ci", found[0].description)

    def test_a_pending_status_at_the_merge_is_red(self) -> None:
        self.assertEqual(
            [e.kind for e in self.found(statuses=[status_json("legacy/ci", "pending")])],
            [Kind.RED],
        )

    def test_a_status_that_turned_green_after_the_merge_was_pending_at_it(self) -> None:
        statuses = [
            status_json("legacy/ci", "pending"),
            status_json("legacy/ci", "success", created=AFTER_MERGE),
        ]
        self.assertEqual([e.kind for e in self.found(statuses=statuses)], [Kind.RED])

    def test_a_status_that_failed_only_after_the_merge_is_red(self) -> None:
        self.assertEqual(
            [
                e.kind
                for e in self.found(statuses=[status_json("x", "failure", created=AFTER_MERGE)])
            ],
            [Kind.RED],
        )

    def test_a_later_green_status_before_the_merge_clears_an_earlier_failure(self) -> None:
        statuses = [
            status_json("x", "failure", created="2026-12-07T07:00:00Z"),
            status_json("x", "success"),
        ]
        self.assertEqual(self.found(statuses=statuses), [])

    def test_a_long_list_of_failures_is_shortened(self) -> None:
        runs = [check_run(f"job{i}", "failure") for i in range(8)]
        (found,) = self.found(runs)
        self.assertIn("and 3 more", found.description)

    def test_a_check_run_with_no_name_is_unreadable_not_clean(self) -> None:
        blob = check_run()
        del blob["name"]
        self.assertEqual([e.kind for e in self.found([blob])], [Kind.UNREADABLE])


class NoChecks(unittest.TestCase):
    def found(self, runs: Sequence[Json], statuses: Sequence[Json]) -> list[Exc]:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=runs, statuses=statuses)
        return world.audit().exceptions

    def test_no_check_run_and_no_status_is_an_exception(self) -> None:
        (found,) = self.found([], [])
        self.assertEqual(found.kind, Kind.NO_CHECKS)
        self.assertEqual(found.pr, 6)

    def test_a_check_run_alone_or_a_status_alone_is_enough(self) -> None:
        self.assertEqual(self.found([check_run()], []), [])
        self.assertEqual(self.found([], [status_json("x", "success")]), [])

    def test_checks_that_all_started_after_the_merge_were_no_checks_at_the_merge(self) -> None:
        late = check_run("ci", "success", started=AFTER_MERGE, completed="2026-12-07T10:30:00Z")
        self.assertEqual([e.kind for e in self.found([late], [])], [Kind.NO_CHECKS])

    def test_a_red_check_is_red_not_also_no_checks(self) -> None:
        self.assertEqual([e.kind for e in self.found([check_run("ci", "failure")], [])], [Kind.RED])


class RequiredChecks(unittest.TestCase):
    """red-at-merge judges the checks the branch's rules require, and only those."""

    GATE = "standards / Standards gates"
    PARTS = ("static", "checks", "slow", "units")

    def found(
        self,
        required: Sequence[str] | None,
        runs: Sequence[Json],
        statuses: Sequence[Json] | None = None,
        merge_queue: bool = False,
    ) -> RepoReport:
        world = World()
        world.add_merged_pull(
            6, "a" * 40, "b" * 40, check_runs=runs, statuses=statuses, on_merge_commit=merge_queue
        )
        if required is not None:
            world.require(required, merge_queue=merge_queue)
        return world.audit()

    def pr163(
        self, conclusion: str | None = "success", completed: str | None = AFTER_MERGE
    ) -> list[Json]:
        """A required check that ended green, and another check still running at the merge."""
        return [
            check_run(self.GATE),
            check_run(
                "opv-lint",
                conclusion,
                status="completed" if completed else "in_progress",
                started="2026-12-07T08:55:00Z",
                completed=completed,
            ),
        ]

    def stub(self) -> Json:
        return check_run(
            "Lint the Ansible inputs (${{ matrix.part }})",
            "cancelled",
            started="2026-12-07T07:00:00Z",
            completed="2026-12-07T07:00:00Z",
        )

    def pr1277(self) -> list[Json]:
        return [self.stub(), *[check_run(f"lint ({p})") for p in self.PARTS]]

    # -- the shape of github-workflows PR 163 -------------------------------------

    def test_a_non_required_check_still_running_at_the_merge_is_clean(self) -> None:
        report = self.found([self.GATE], self.pr163())
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.checks_not_required, 1)

    def test_a_non_required_check_that_is_still_running_when_read_is_clean(self) -> None:
        self.assertEqual(self.found([self.GATE], self.pr163(None, None)).exceptions, [])

    def test_a_non_required_check_that_failed_is_clean(self) -> None:
        self.assertEqual(
            self.found([self.GATE], self.pr163("failure", "2026-12-07T08:30:00Z")).exceptions, []
        )

    # -- the shape of shared-infra PR 1277 ----------------------------------------

    def test_a_cancelled_matrix_stub_that_is_not_required_is_clean(self) -> None:
        required = [f"lint ({p})" for p in self.PARTS]
        report = self.found(required, self.pr1277())
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.checks_not_required, 1)

    # -- a required check ---------------------------------------------------------

    def test_a_required_check_unfinished_at_the_merge_is_red(self) -> None:
        for runs in (self.pr163(None, None), self.pr163("success", AFTER_MERGE)):
            with self.subTest(runs=runs[1]["status"]):
                found = self.found(["opv-lint"], runs).exceptions
                self.assertEqual([e.kind for e in found], [Kind.RED])
                self.assertIn("opv-lint (pending at merge)", found[0].description)

    def test_a_required_check_that_failed_is_red_with_its_conclusion(self) -> None:
        found = self.found([self.GATE], [check_run(self.GATE, "timed_out")]).exceptions
        self.assertEqual([e.kind for e in found], [Kind.RED])
        self.assertIn("(timed_out)", found[0].description)

    def test_a_required_check_with_no_run_is_red_as_missing(self) -> None:
        found = self.found([self.GATE, "opv-lint"], [check_run(self.GATE)]).exceptions
        self.assertEqual([e.kind for e in found], [Kind.RED])
        self.assertIn("opv-lint (required check missing)", found[0].description)

    def test_a_required_check_that_began_only_after_the_merge_is_missing(self) -> None:
        late = check_run(self.GATE, started=AFTER_MERGE, completed="2026-12-07T10:30:00Z")
        found = self.found([self.GATE], [late, check_run("other")]).exceptions
        self.assertEqual([e.kind for e in found], [Kind.RED])
        self.assertIn("required check missing", found[0].description)

    # -- a merge queue: the checks run on the merge commit, as of the merge -------

    def test_under_a_merge_queue_the_required_checks_are_judged_on_the_merge_commit(self) -> None:
        both = [check_run(self.GATE), check_run("opv-lint")]
        self.assertEqual(self.found([self.GATE, "opv-lint"], both, merge_queue=True).exceptions, [])

    def test_under_a_merge_queue_a_required_check_with_no_run_on_the_merge_commit_is_red(
        self,
    ) -> None:
        report = self.found([self.GATE, "opv-lint"], [check_run(self.GATE)], merge_queue=True)
        (found,) = report.exceptions
        self.assertEqual(found.kind, Kind.RED)
        self.assertIn("opv-lint (required check missing)", found.description)

    def test_under_a_merge_queue_green_checks_on_the_head_are_not_the_merge_commits(self) -> None:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, on_merge_commit=True, check_runs=[])
        world.api.answers[f"/repos/{REPO}/commits/{'b' * 40}/check-runs"] = {
            "check_runs": [check_run(self.GATE)]
        }
        world.require([self.GATE], merge_queue=True)
        self.assertEqual(kinds(world.audit()), [Kind.RED])

    def test_under_a_merge_queue_a_required_check_that_failed_on_the_merge_commit_is_red(
        self,
    ) -> None:
        found = self.found([self.GATE], [check_run(self.GATE, "failure")], merge_queue=True)
        self.assertEqual(kinds(found), [Kind.RED])
        self.assertIn("standards / Standards gates (failure)", found.exceptions[0].description)

    def test_under_a_merge_queue_a_run_after_the_merge_does_not_count(self) -> None:
        late = check_run(
            self.GATE, "failure", started=AFTER_MERGE, completed="2026-12-07T10:30:00Z"
        )
        found = self.found([self.GATE], [check_run(self.GATE), late], merge_queue=True)
        self.assertEqual(found.exceptions, [])

    def test_a_queue_pull_request_with_no_merge_commit_is_unreadable_not_clean(self) -> None:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=[check_run(self.GATE)])
        world.require([self.GATE], merge_queue=True)
        world.api.answers[f"/repos/{REPO}/pulls/6"] = {
            "number": 6,
            "base": {"sha": BASE_SHA},
            "head": {"sha": "b" * 40},
            "merged_at": MERGED_AT,
            "merged_by": AGENT,
        }
        self.assertEqual(kinds(world.audit()), [Kind.UNREADABLE])

    def test_a_queue_with_no_required_list_is_judged_on_the_head_under_the_fallback(self) -> None:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=[check_run("ci", "failure")])
        world.api.answers[f"/repos/{REPO}/rules/branches/main"] = [{"type": "merge_queue"}]
        self.assertEqual(kinds(world.audit()), [Kind.RED])

    def test_a_required_status_context_is_judged_and_satisfies_the_requirement(self) -> None:
        self.assertEqual(
            self.found(
                ["legacy/ci"], [check_run("x")], [status_json("legacy/ci", "success")]
            ).exceptions,
            [],
        )
        found = self.found(["legacy/ci"], [check_run("x")], [status_json("legacy/ci", "pending")])
        self.assertEqual(kinds(found), [Kind.RED])

    def test_a_status_that_is_not_required_is_never_red(self) -> None:
        report = self.found([self.GATE], [check_run(self.GATE)], [status_json("other", "failure")])
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.checks_not_required, 1)

    def test_the_union_of_every_required_status_checks_rule_is_read(self) -> None:
        world = World()
        world.add_merged_pull(
            6, "a" * 40, "b" * 40, check_runs=[check_run("one", "failure"), check_run("two")]
        )

        def rule(name: str) -> Json:
            return {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": name}]},
            }

        world.api.answers[f"/repos/{REPO}/rules/branches/main"] = [
            rule("one"),
            {"type": "deletion"},
            rule("two"),
        ]
        self.assertEqual(kinds(world.audit()), [Kind.RED])

    def test_a_required_list_that_is_empty_requires_nothing(self) -> None:
        self.assertEqual(self.found([], [check_run("x", "failure")]).exceptions, [])

    def test_no_checks_at_all_is_still_reported_when_nothing_is_required_to_exist(self) -> None:
        self.assertEqual(kinds(self.found([], [])), [Kind.NO_CHECKS])

    # -- when the required list cannot be read -----------------------------------

    def fallback(self, runs: Sequence[Json], rules: object | None = None) -> RepoReport:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=runs)
        if rules is not None:
            world.api.answers[f"/repos/{REPO}/rules/branches/main"] = rules
        return world.audit()

    def test_with_no_required_rule_a_cancelled_matrix_stub_is_ignored(self) -> None:
        report = self.fallback(self.pr1277())
        self.assertEqual(report.exceptions, [])
        self.assertTrue(any("every check was judged" in n for n in report.notes))

    def test_with_no_required_rule_a_check_unfinished_at_merge_but_green_when_read_is_clean(
        self,
    ) -> None:
        self.assertEqual(self.fallback(self.pr163()).exceptions, [])

    def test_with_no_required_rule_a_check_still_unfinished_when_read_is_red(self) -> None:
        self.assertEqual(kinds(self.fallback(self.pr163(None, None))), [Kind.RED])

    def test_with_no_required_rule_a_check_unfinished_at_merge_that_failed_is_red(self) -> None:
        self.assertEqual(kinds(self.fallback(self.pr163("failure", AFTER_MERGE))), [Kind.RED])

    def test_with_no_required_rule_an_ordinary_cancelled_check_is_still_red(self) -> None:
        self.assertEqual(kinds(self.fallback([check_run("build", "cancelled")])), [Kind.RED])

    def test_a_rules_endpoint_that_errors_is_unreadable_and_falls_back_with_a_note(self) -> None:
        report = self.fallback(self.pr1277(), ApiError("GET rules answered HTTP 500"))
        self.assertEqual(kinds(report), [Kind.UNREADABLE])
        self.assertIn("required checks", report.exceptions[0].description)
        self.assertTrue(any("could not be read" in n for n in report.notes))

    def test_a_rule_with_no_type_or_a_malformed_list_is_unreadable(self) -> None:
        bad: list[list[Json]] = [
            [{"parameters": {}}],
            [{"type": "required_status_checks", "parameters": {}}],
        ]
        for rules in bad:
            with self.subTest(rules=rules):
                self.assertEqual(kinds(self.fallback([check_run()], rules)), [Kind.UNREADABLE])

    def test_the_note_reaches_the_summary_and_the_json(self) -> None:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40)
        world.audit()
        report = led.audit_all(world.api, cfg(), NOW)
        self.assertIn("Notes:", led.render_markdown(report))
        self.assertIn("Checks not required", led.render_markdown(report))
        blob = json.loads(json.dumps(led.report_json(report)))
        self.assertTrue(blob["repos"][0]["notes"])
        self.assertEqual(blob["totals"]["checks_not_required"], 0)


class Deployments(unittest.TestCase):
    FILE = "deploy.yml"
    SHA = "d" * 40

    def world(self, runs: Sequence[Json]) -> World:
        world = World()
        world.api.answers[f"/repos/{REPO}/actions/workflows/{self.FILE}/runs"] = {
            "workflow_runs": list(runs)
        }
        world.api.answers[f"/repos/{REPO}/compare/main...{self.SHA}"] = {"status": "behind"}
        return world

    def config(self, gated: str = "{}") -> Config:
        return cfg(deploy=json.dumps({REPO: [self.FILE]}), gated=gated)

    def run_of(self, run_id: int = 10) -> Json:
        return {
            "id": run_id,
            "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
            "head_sha": self.SHA,
            "created_at": "2026-12-07T08:00:00Z",
            "updated_at": "2026-12-07T08:00:00Z",
            "triggering_actor": AGENT,
        }

    def approval(self, user: Json, state: str = "approved", env: str = "production") -> Json:
        return {"user": user, "state": state, "environments": [{"name": env}]}

    def deployed(
        self,
        world: World,
        env: str = "production",
        rules: Sequence[Json] = (),
        customs: Sequence[Json] = (),
        state: str = "in_progress",
        run_id: int = 10,
    ) -> None:
        world.api.answers[f"/repos/{REPO}/deployments"] = [{"id": 70, "environment": env}]
        log = f"https://github.com/{REPO}/actions/runs/{run_id}/job/55"
        world.api.answers[f"/repos/{REPO}/deployments/70/statuses"] = [
            {"state": state, "log_url": log}
        ]
        world.api.answers[f"/repos/{REPO}/environments/{env}"] = {
            "name": env,
            "protection_rules": list(rules),
            "can_admins_bypass": True,
        }
        world.api.answers[f"/repos/{REPO}/environments/{env}/deployment_protection_rules"] = {
            "total_count": len(customs),
            "custom_deployment_protection_rules": list(customs),
        }

    CUSTOM: ClassVar[list[Json]] = [
        {"id": 1, "enabled": True, "app": {"id": 9, "slug": "reviewer"}}
    ]

    def approvals(self, world: World, entries: Sequence[Json], run_id: int = 10) -> None:
        world.api.answers[f"/repos/{REPO}/actions/runs/{run_id}/approvals"] = list(entries)

    def test_the_real_shape_a_custom_rule_approved_by_the_reviewer_bot_is_clean(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval(REVIEWER, env="ansible-hosts")])
        self.deployed(
            world, "ansible-hosts", rules=[{"type": "branch_policy"}], customs=self.CUSTOM
        )
        report = world.audit(self.config())
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.deployments, 1)

    def test_a_gated_environment_deployed_with_no_approval_is_reported_not_unreadable(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(
            world, "ansible-hosts", rules=[{"type": "branch_policy"}], customs=self.CUSTOM
        )
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual(found.kind, Kind.NO_APPROVAL)
        self.assertIn("a custom protection rule", found.description)
        self.assertIn("Administrators can bypass", found.description)
        self.assertEqual((found.sha, found.who), (self.SHA, "agent-app[bot]"))

    def test_required_reviewers_with_no_approval_is_reported(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.NO_APPROVAL])

    def test_a_disabled_custom_rule_does_not_gate(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(
            world, rules=[{"type": "branch_policy"}], customs=[{"id": 1, "enabled": False}]
        )
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_environment_that_needs_no_approval_is_clean_without_one(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, "plan", rules=[{"type": "branch_policy"}, {"type": "wait_timer"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_unknown_rule_type_is_read_as_a_gate(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, rules=[{"type": "something_new"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.NO_APPROVAL])

    def test_an_approval_by_a_stranger_is_reported(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval(STRANGER)])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual((found.kind, found.who), (Kind.DEPLOY, "stranger"))
        self.assertIn("Run 10 of deploy.yml", found.description)

    def test_the_reviewer_login_with_a_wrong_id_is_reported(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(
            world, [self.approval({"login": "reviewer-app[bot]", "id": 1, "type": "Bot"})]
        )
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.DEPLOY])

    def test_an_owner_approval_is_clean_and_by_id_when_ids_are_given(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval(OWNER)])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval({"login": "owner-one", "id": 6, "type": "User"})])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        config = cfg(owner_ids="5", deploy=json.dumps({REPO: [self.FILE]}))
        self.assertEqual(kinds(world.audit(config)), [Kind.DEPLOY])

    def test_a_rejection_is_not_an_approval_so_a_gated_deployment_is_still_unapproved(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval(STRANGER, state="rejected")])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.NO_APPROVAL])

    def test_an_approval_of_another_environment_does_not_cover_this_one(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [self.approval(REVIEWER, env="staging")])
        self.deployed(world, "production", rules=[{"type": "required_reviewers"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.NO_APPROVAL])

    def test_a_deployment_still_waiting_for_its_gate_has_nothing_to_judge(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, rules=[{"type": "required_reviewers"}], state="waiting")
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_a_deployment_that_belongs_to_another_run_is_not_this_runs(self) -> None:
        world = self.world([self.run_of(11)])
        self.approvals(world, [], run_id=11)
        self.deployed(world, rules=[{"type": "required_reviewers"}], run_id=10)
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_approved_deployment_of_a_commit_that_is_not_on_the_default_branch_is_reported(
        self,
    ) -> None:
        for status in ("ahead", "diverged"):
            with self.subTest(status=status):
                world = self.world([self.run_of()])
                world.api.answers[f"/repos/{REPO}/compare/main...{self.SHA}"] = {"status": status}
                self.approvals(world, [self.approval(REVIEWER)])
                self.deployed(world, rules=[{"type": "required_reviewers"}])
                (found,) = world.audit(self.config()).exceptions
                self.assertEqual(found.kind, Kind.OFF_BRANCH)

    def test_a_deployment_to_an_environment_that_needs_no_approval_is_still_checked_for_its_commit(
        self,
    ) -> None:
        world = self.world([self.run_of()])
        world.api.answers[f"/repos/{REPO}/compare/main...{self.SHA}"] = {"status": "diverged"}
        self.approvals(world, [])
        self.deployed(world, "plan", rules=[{"type": "branch_policy"}])
        self.assertEqual(kinds(world.audit(self.config())), [Kind.OFF_BRANCH])

    def test_an_identical_commit_is_on_the_default_branch(self) -> None:
        world = self.world([self.run_of()])
        world.api.answers[f"/repos/{REPO}/compare/main...{self.SHA}"] = {"status": "identical"}
        self.approvals(world, [self.approval(REVIEWER)])
        self.deployed(world, rules=[{"type": "required_reviewers"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_manual_dispatches_of_any_ref_are_read_as_well_as_the_default_branch(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, "plan", rules=[{"type": "branch_policy"}])
        world.audit(self.config())
        paths = [p for _, p in world.api.calls if "/runs?" in p]
        self.assertTrue(any("branch=main" in p for p in paths))
        self.assertTrue(any("event=workflow_dispatch" in p for p in paths))

    def test_a_run_listed_by_both_queries_is_counted_once(self) -> None:
        world = self.world([self.run_of()])
        self.approvals(world, [])
        self.deployed(world, "plan", rules=[{"type": "branch_policy"}])
        self.assertEqual(world.audit(self.config()).deployments, 1)

    def test_each_endpoint_that_errors_makes_the_run_unreadable(self) -> None:
        for suffix in (
            "/actions/runs/10/approvals",
            "/deployments",
            "/deployments/70/statuses",
            "/environments/production",
            "/environments/production/deployment_protection_rules",
            f"/compare/main...{self.SHA}",
        ):
            with self.subTest(endpoint=suffix):
                world = self.world([self.run_of()])
                self.approvals(world, [self.approval(REVIEWER)])
                self.deployed(world, rules=[{"type": "required_reviewers"}])
                if suffix.startswith("/environments"):
                    self.approvals(world, [])
                world.api.answers[f"/repos/{REPO}{suffix}"] = ApiError("GET answered HTTP 500")
                found = world.audit(self.config()).exceptions
                self.assertEqual([e.kind for e in found], [Kind.UNREADABLE])

    def test_a_workflow_whose_runs_cannot_be_listed_is_unreadable(self) -> None:
        world = World()
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("deploy.yml", found.description)

    def test_no_configured_workflow_means_no_deployment_reads(self) -> None:
        world = World()
        world.audit()
        self.assertFalse(any("actions" in path for _, path in world.api.calls))


class RunsCreatedBeforeTheWindow(unittest.TestCase):
    """A run held at its gate for days is read on the night it changes, not the night it was
    created. GitHub filters the listing by `created`, so the fake does too."""

    FILE = "deploy.yml"
    SHA = "d" * 40
    CREATED_FIVE_DAYS_BEFORE = "2026-12-01T10:00:00Z"

    def config(self) -> Config:
        return cfg(deploy=json.dumps({REPO: [self.FILE]}), gated=json.dumps({REPO: ["production"]}))

    def run_of(self, created: str, updated: str, run_id: int = 10) -> Json:
        return {
            "id": run_id,
            "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
            "head_sha": self.SHA,
            "created_at": created,
            "updated_at": updated,
            "triggering_actor": AGENT,
        }

    def world(self, runs: Sequence[Json]) -> World:
        world = World()
        listing = CreatedFilter(list(runs))
        listing.answers = world.api.answers
        world.api = listing
        listing.answers[f"/repos/{REPO}/compare/main...{self.SHA}"] = {"status": "behind"}
        listing.answers[f"/repos/{REPO}/deployments"] = [{"id": 70, "environment": "production"}]
        listing.answers[f"/repos/{REPO}/deployments/70/statuses"] = [
            {"state": "in_progress", "log_url": f"https://github.com/{REPO}/actions/runs/10/job/1"}
        ]
        listing.answers[f"/repos/{REPO}/environments/production"] = {
            "name": "production",
            "protection_rules": [{"type": "required_reviewers"}],
            "can_admins_bypass": True,
        }
        listing.answers[f"/repos/{REPO}/environments/production/deployment_protection_rules"] = {
            "total_count": 0,
            "custom_deployment_protection_rules": [],
        }
        return world

    def approve(self, world: World, user: Json) -> None:
        entry = {"user": user, "state": "approved", "environments": [{"name": "production"}]}
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [entry]

    def test_a_run_created_before_the_window_and_approved_inside_it_by_a_stranger_is_reported(
        self,
    ) -> None:
        world = self.world([self.run_of(self.CREATED_FIVE_DAYS_BEFORE, "2026-12-07T09:00:00Z")])
        self.approve(world, STRANGER)
        found = world.audit(self.config()).exceptions
        self.assertEqual([e.kind for e in found], [Kind.DEPLOY])
        self.assertEqual(found[0].who, "stranger")

    def test_a_run_created_before_the_window_and_untouched_since_is_not_read_further(self) -> None:
        world = self.world([self.run_of(self.CREATED_FIVE_DAYS_BEFORE, "2026-12-02T09:00:00Z")])
        self.approve(world, STRANGER)
        report = world.audit(self.config())
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.deployments, 0)
        self.assertFalse(any("/actions/runs/10" in path for _, path in world.api.calls))

    def test_a_run_created_inside_the_window_is_read_as_before(self) -> None:
        world = self.world([self.run_of("2026-12-07T08:00:00Z", "2026-12-07T09:00:00Z")])
        self.approve(world, STRANGER)
        found = world.audit(self.config()).exceptions
        self.assertEqual([e.kind for e in found], [Kind.DEPLOY])

    def test_a_run_with_no_updated_time_is_unreadable_and_not_read_as_clean(self) -> None:
        run = self.run_of(self.CREATED_FIVE_DAYS_BEFORE, "")
        del run["updated_at"]
        world = self.world([run])
        self.approve(world, STRANGER)
        found = world.audit(self.config()).exceptions
        self.assertEqual([e.kind for e in found], [Kind.UNREADABLE])

    def test_the_listing_asks_for_runs_created_the_lookback_before_the_window(self) -> None:
        world = self.world([])
        world.audit(self.config())
        listed = [unquote(path) for _, path in world.api.calls if "/runs?" in path]
        self.assertTrue(listed)
        self.assertTrue(all("created=>=2026-11-26T10:00:00Z" in path for path in listed))


class CreatedFilter(FakeApi):
    """Answers the runs listing as GitHub does: only the runs created at or after the bound in
    the `created` query. Every other path is answered as FakeApi answers it."""

    def __init__(self, runs: list[Json]) -> None:
        super().__init__()
        self.runs = runs

    def _answer(self, path: str) -> object:
        if "/actions/workflows/" in path and "/runs?" in path:
            self.calls.append(("GET", path))
            bound = unquote(path.split("created=", 1)[1].split("&", 1)[0])
            bound = bound.removeprefix(">=")
            listed = [r for r in self.runs if str(r["created_at"]) >= bound]
            return {"workflow_runs": listed}
        return super()._answer(path)


class GatedEnvironments(unittest.TestCase):
    def check(self, rules: Sequence[Json], customs: Sequence[Json]) -> list[Exc]:
        world = World()
        world.api.answers[f"/repos/{REPO}/environments/production"] = {
            "name": "production",
            "protection_rules": list(rules),
            "can_admins_bypass": False,
        }
        world.api.answers[f"/repos/{REPO}/environments/production/deployment_protection_rules"] = {
            "total_count": len(customs),
            "custom_deployment_protection_rules": list(customs),
        }
        return world.audit(cfg(gated=json.dumps({REPO: ["production"]}))).exceptions

    def test_an_environment_that_must_be_gated_and_is_not_is_reported(self) -> None:
        (found,) = self.check([{"type": "branch_policy"}], [])
        self.assertEqual(found.kind, Kind.UNGATED)
        self.assertIn("production", found.description)

    def test_required_reviewers_or_an_enabled_custom_rule_is_gated(self) -> None:
        self.assertEqual(self.check([{"type": "required_reviewers"}], []), [])
        self.assertEqual(self.check([{"type": "branch_policy"}], [{"enabled": True}]), [])

    def test_a_disabled_custom_rule_is_not_a_gate(self) -> None:
        self.assertEqual([e.kind for e in self.check([], [{"enabled": False}])], [Kind.UNGATED])

    def test_an_environment_that_cannot_be_read_is_unreadable_not_assumed_gated(self) -> None:
        world = World()
        world.api.answers[f"/repos/{REPO}/environments/production"] = ApiError(
            "GET environment answered HTTP 404"
        )
        found = world.audit(cfg(gated=json.dumps({REPO: ["production"]}))).exceptions
        self.assertEqual([e.kind for e in found], [Kind.UNREADABLE])

    def test_a_custom_rule_list_that_cannot_be_read_is_unreadable(self) -> None:
        world = World()
        world.api.answers[f"/repos/{REPO}/environments/production"] = {"protection_rules": []}
        found = world.audit(cfg(gated=json.dumps({REPO: ["production"]}))).exceptions
        self.assertEqual([e.kind for e in found], [Kind.UNREADABLE])


class PullShapes(unittest.TestCase):
    def test_a_pull_request_of_an_unexpected_shape_is_unreadable(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.api.answers[f"/repos/{REPO}/pulls/1"] = ["not", "an", "object"]
        self.assertEqual(kinds(world.audit()), [Kind.UNREADABLE])


class Unreadable(unittest.TestCase):
    def test_a_repository_that_cannot_be_read_is_one_unreadable_record(self) -> None:
        report = audit_repo(FakeApi(), cfg(), REPO)
        (found,) = report.exceptions
        self.assertEqual((found.kind, found.repo), (Kind.UNREADABLE, REPO))
        self.assertEqual((report.commits, report.pull_requests), (0, 0))

    def test_a_commit_list_that_fails_is_unreadable_not_an_empty_window(self) -> None:
        world = World()
        world.api.answers[f"/repos/{REPO}/commits"] = ApiError("GET commits answered HTTP 500")
        self.assertEqual(kinds(world.audit()), [Kind.UNREADABLE])

    def test_one_listed_commit_whose_pulls_fail_does_not_hide_the_others(self) -> None:
        world = World()
        world.commits.extend(
            [commit_json("1" * 39 + "a", OWNER, OWNER), commit_json("1" * 39 + "b", OWNER, OWNER)]
        )
        world.api.answers[f"/repos/{REPO}/commits/{'1' * 39}a/pulls"] = ApiError(
            "GET pulls answered HTTP 502"
        )
        world.api.answers[f"/repos/{REPO}/commits/{'1' * 39}b/pulls"] = []
        # The unreadable pulls, and the feed that is empty while the commit list is not.
        self.assertEqual(
            sorted(kinds(world.audit())), [Kind.NO_PR, Kind.UNREADABLE, Kind.UNREADABLE]
        )

    def test_an_empty_feed_with_commits_in_the_window_is_unreadable_not_clean(self) -> None:
        world = World()
        world.commits.append(commit_json("1" * 39 + "a", OWNER, OWNER))
        world.api.answers[f"/repos/{REPO}/commits/{'1' * 39}a/pulls"] = [
            {
                "number": 3,
                "merged_at": MERGED_AT,
                "base": {"ref": "main"},
                "merge_commit_sha": "1" * 39 + "a",
            }
        ]
        world.api.answers[f"/repos/{REPO}/pulls/3"] = {
            "number": 3,
            "html_url": "u",
            "base": {"sha": BASE_SHA},
            "head": {"sha": "b" * 40},
            "merged_at": MERGED_AT,
            "merged_by": AGENT,
        }
        world.api.answers[f"/repos/{REPO}/pulls/3/reviews"] = [
            review_json(REVIEWER, "APPROVED", "b" * 40)
        ]
        world.api.answers[f"/repos/{REPO}/commits/{'b' * 40}/check-runs"] = {
            "check_runs": [check_run()]
        }
        world.api.answers[f"/repos/{REPO}/commits/{'b' * 40}/statuses"] = []
        world.api.answers[f"/repos/{REPO}/pulls/3/files?per_page=100"] = []
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("feed", found.description)

    def test_a_quiet_repository_with_an_empty_feed_and_no_commits_is_clean(self) -> None:
        self.assertEqual(World().audit().exceptions, [])

    def test_each_read_of_a_pull_request_fails_closed(self) -> None:
        head = "b" * 40
        paths = (
            f"/repos/{REPO}/pulls/1",
            f"/repos/{REPO}/pulls/1/reviews",
            f"/repos/{REPO}/commits/{head}/check-runs",
            f"/repos/{REPO}/commits/{head}/statuses",
        )
        for key in paths:
            with self.subTest(path=key):
                world = World()
                world.add_merged_pull(1, "a" * 40, head)
                world.api.answers[key] = ApiError("GET answered HTTP 500")
                (found,) = world.audit().exceptions
                self.assertEqual((found.kind, found.pr), (Kind.UNREADABLE, 1))

    def test_a_commit_missing_its_date_is_unreadable(self) -> None:
        world = World()
        world.commits.append({"sha": "a" * 40, "html_url": "u", "commit": {"committer": {}}})
        self.assertEqual(kinds(world.audit()), [Kind.UNREADABLE])

    def test_the_second_repository_is_still_read_after_the_first_fails(self) -> None:
        good = World(PRIVATE)
        good.add_direct_commit("e" * 40)
        good.api.answers[f"/repos/{REPO}"] = ApiError("GET repository answered HTTP 404")
        good.api.answers[f"/repos/{PRIVATE}/activity"] = list(reversed(good.entries))
        good.api.answers[f"/repos/{PRIVATE}/branches/main"] = {"commit": {"sha": good.head}}
        report = led.audit_all(good.api, cfg(repos=f"{REPO} {PRIVATE}"), NOW)
        self.assertEqual([r.repo for r in report.repos], [REPO, PRIVATE])
        self.assertEqual(sorted(e.kind for e in report.exceptions()), [Kind.NO_PR, Kind.UNREADABLE])

    def test_a_rate_limit_that_outlasts_the_retries_ends_the_repository_with_one_record(
        self,
    ) -> None:
        world = World()
        world.add_direct_commit("e" * 40)  # judged on nothing once the repository is stopped
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.add_merged_pull(2, "c" * 40, "d" * 40)
        world.api.answers[f"/repos/{REPO}/pulls/1"] = RateLimitError(
            "GET pulls is still rate limited after 3 waits"
        )
        report = world.audit()
        (found,) = report.exceptions
        self.assertEqual(found.kind, Kind.UNREADABLE)
        self.assertIn("reading stopped for this repository", found.description)


class RunLookback(unittest.TestCase):
    """With no lookback named, it is the larger of 240 hours and the window, so a longer window
    works without one. A lookback the caller names must still reach back at least the window."""

    def raw(self, window: str, lookback: str) -> dict[str, str]:
        return {
            "repos": REPO,
            "window_hours": window,
            "allowed_mergers": "agent-app[bot]",
            "allowed_merger_ids": "",
            "reviewer_login": "reviewer-app[bot]",
            "reviewer_id": "222",
            "owners": "owner-one",
            "owner_ids": "",
            "deploy_workflows": "{}",
            "gated_environments": "{}",
            "run_lookback_hours": lookback,
        }

    def test_with_no_lookback_a_long_window_gets_a_lookback_as_long_as_itself(self) -> None:
        self.assertEqual(led.parse_config(self.raw("500", "")).run_lookback_hours, 500.0)

    def test_with_no_lookback_a_short_window_gets_the_default_of_240_hours(self) -> None:
        self.assertEqual(led.parse_config(self.raw("26", "")).run_lookback_hours, 240.0)

    def test_a_named_lookback_shorter_than_the_window_is_refused(self) -> None:
        with self.assertRaises(ConfigError):
            led.parse_config(self.raw("500", "240"))


class Output(unittest.TestCase):
    def report(self, world: World) -> led.Report:
        world.audit()
        return led.audit_all(world.api, cfg(repos=world.repo), NOW)

    def test_a_clean_report_prints_what_was_looked_at(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = self.report(world)
        self.assertEqual(
            led.clean_line(report),
            "No exceptions in 1 commits, 1 pull requests, 0 deployments across 1 repos.",
        )
        self.assertIn(
            "No exceptions in 1 commits, 1 pull requests, 0 deployments across 1 repos.",
            led.render_markdown(report),
        )

    def test_an_exception_report_has_a_table_row_and_no_clean_line(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        text = led.render_markdown(self.report(world))
        self.assertIn("| example-org/example | no-pull-request |", text)
        self.assertIn("1 exception(s), 0 of them unreadable, in 1 commits", text)
        self.assertNotIn("No exceptions in", text)

    def test_the_table_cannot_be_broken_by_a_pipe_or_a_backtick_or_a_newline(self) -> None:
        exc = Exc(
            REPO,
            Kind.UNREADABLE,
            "line one\nline `two` | three",
            "",
            None,
            "a|b",
            "now",
            "https://x",
        )
        report = led.Report("t", "s", 1.0, (RepoReport(REPO, exceptions=[exc]),))
        (row,) = [r for r in led.render_markdown(report).splitlines() if "line one" in r]
        self.assertEqual(row.count("\n"), 0)
        self.assertNotIn("`two`", row)
        self.assertIn("a\\|b", row)

    def test_the_json_carries_every_field_and_the_totals(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        blob = led.report_json(self.report(world))
        self.assertEqual(
            blob["totals"],
            {
                "repos": 1,
                "commits": 1,
                "pull_requests": 0,
                "deployments": 0,
                "checks_not_required": 0,
                "owner_acts": 0,
                "exceptions": 1,
            },
        )
        listed = blob["exceptions"]
        self.assertIsInstance(listed, list)
        entry = listed[0] if isinstance(listed, list) else {}
        self.assertEqual(
            sorted(entry), ["description", "kind", "pr", "repo", "sha", "url", "when", "who"]
        )


class Command(unittest.TestCase):
    def args(self, directory: str, repos: str = REPO) -> argparse.Namespace:
        return led.build_parser().parse_args(
            [
                "audit",
                "--repos",
                repos,
                "--window-hours",
                "26",
                "--allowed-mergers",
                "agent-app[bot]",
                "--reviewer-login",
                "reviewer-app[bot]",
                "--reviewer-id",
                "222",
                "--owners",
                "owner-one",
                "--json-out",
                os.path.join(directory, "ledger.json"),
                "--summary-out",
                os.path.join(directory, "summary.md"),
            ]
        )

    def run_audit(self, world: World) -> tuple[int, str, str]:
        world.api.answers[f"/repos/{world.repo}/activity"] = list(reversed(world.entries))
        world.api.answers[f"/repos/{world.repo}/branches/main"] = {"commit": {"sha": world.head}}
        with tempfile.TemporaryDirectory() as directory:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = led.run_audit(self.args(directory, world.repo), world.api, NOW)
            written = Path(directory, "ledger.json").read_text(encoding="utf-8")
            summary = Path(directory, "summary.md").read_text(encoding="utf-8")
        self.assertEqual(json.loads(written)["totals"]["repos"], 1)
        return code, out.getvalue(), summary

    def test_a_clean_run_exits_zero(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        code, out, summary = self.run_audit(world)
        self.assertEqual(code, 0)
        self.assertIn("No exceptions in 1 commits", out)
        self.assertIn("No exceptions in 1 commits", summary)

    def test_each_kind_of_exception_makes_the_run_exit_non_zero(self) -> None:
        cases: dict[str, World] = {}
        direct = World()
        direct.add_direct_commit("e" * 40)
        cases[Kind.NO_PR] = direct
        rewritten = World()
        rewritten.add_activity("force_push", "e" * 40)
        cases[Kind.REWRITTEN] = rewritten
        unapproved = World()
        unapproved.add_merged_pull(1, "a" * 40, "b" * 40, reviews=[])
        cases[Kind.UNAPPROVED] = unapproved
        merger = World()
        merger.add_merged_pull(1, "a" * 40, "b" * 40, merged_by=STRANGER)
        cases[Kind.MERGER] = merger
        red = World()
        red.add_merged_pull(1, "a" * 40, "b" * 40, check_runs=[check_run("x", "failure")])
        cases[Kind.RED] = red
        bare = World()
        bare.add_merged_pull(1, "a" * 40, "b" * 40, check_runs=[])
        cases[Kind.NO_CHECKS] = bare
        unread = World()
        unread.api.answers[f"/repos/{REPO}"] = ApiError("GET repository answered HTTP 403")
        cases[Kind.UNREADABLE] = unread
        for kind, world in cases.items():
            with self.subTest(kind=kind):
                code, out, summary = self.run_audit(world)
                self.assertEqual(code, 1)
                self.assertIn(kind, out)
                self.assertIn(kind, summary)

    def test_a_malformed_call_refuses_with_exit_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.dict(os.environ, {}, clear=True):
            code = led.main(
                [
                    "audit",
                    "--repos",
                    REPO,
                    "--reviewer-login",
                    "r[bot]",
                    "--reviewer-id",
                    "1",
                    "--json-out",
                    os.devnull,
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", stderr.getvalue())

    def test_the_config_refuses_each_malformed_input(self) -> None:
        good = {
            "repos": REPO,
            "window_hours": "26",
            "allowed_mergers": "a",
            "allowed_merger_ids": "",
            "reviewer_login": "r[bot]",
            "reviewer_id": "2",
            "owners": "o",
            "owner_ids": "",
            "deploy_workflows": "{}",
            "gated_environments": "{}",
            "run_lookback_hours": "240",
        }
        bad = [
            ("repos", "not a repo name!"),
            ("repos", ""),
            ("window_hours", "0"),
            ("window_hours", "abc"),
            ("window_hours", "100000"),
            ("run_lookback_hours", "abc"),
            ("run_lookback_hours", "10"),
            ("run_lookback_hours", "100000"),
            ("allowed_merger_ids", "x"),
            ("owner_ids", "1,x"),
            ("reviewer_id", "0"),
            ("reviewer_id", "x"),
            ("reviewer_login", ""),
            ("deploy_workflows", json.dumps({"other/repo": ["a.yml"]})),
            ("gated_environments", json.dumps({"other/repo": ["prod"]})),
            ("gated_environments", json.dumps({REPO: ["../prod"]})),
        ]
        for field_name, value in bad:
            with self.subTest(field=field_name, value=value), self.assertRaises(ConfigError):
                led.parse_config({**good, field_name: value})
        for text in (
            '["a.yml"]',
            "nonsense",
            json.dumps({REPO: ["../x.yml"]}),
            json.dumps({REPO: "a.yml"}),
        ):
            with self.subTest(deploy=text), self.assertRaises(ConfigError):
                led.parse_config({**good, "deploy_workflows": text})


def file_json(name: str, previous: str | None = None) -> Json:
    blob: Json = {"filename": name, "status": "modified"}
    if previous is not None:
        blob["previous_filename"] = previous
    return blob


def codeowners_blob(text: str) -> Json:
    """The contents endpoint's answer for a file: base64, with the line breaks GitHub adds."""
    encoded = base64.encodebytes(text.encode("utf-8")).decode("ascii")
    return {"type": "file", "encoding": "base64", "size": len(text), "content": encoded}


def owner_world(
    *,
    touched: Sequence[Json] = (file_json(".github/workflows/ci.yml"),),
    reviews: Sequence[object] | None = None,
    merged_by: Json | None = AGENT,
    codeowners: str | None = CODEOWNERS_TEXT,
    private: bool = True,
) -> World:
    """A private (or public) repository with one pull request merged to main, whose base carries
    `codeowners` (None: no CODEOWNERS file at all)."""
    world = World()
    if not private:
        world.api.answers[f"/repos/{REPO}"] = {"default_branch": "main", "private": False}
    world.add_merged_pull(7, MERGE, HEAD, merged_by=merged_by, reviews=reviews, touched=touched)
    if codeowners is not None:
        blob = codeowners_blob(codeowners)
        world.api.answers[f"/repos/{REPO}/contents/.github/CODEOWNERS?ref={BASE_SHA}"] = blob
    return world


class OwnerPaths(unittest.TestCase):
    """An agent merge of a path CODEOWNERS gives to the owner, in a private repository, needs an
    approval by an owner at the merged head, given before the merge. Public repositories are
    enforced by GitHub and are not read."""

    def judge(self, world: World) -> RepoReport:
        return world.audit(cfg(owner_ids="5"))

    def test_an_agent_merge_of_an_owned_path_without_an_owner_approval_is_reported(self) -> None:
        report = self.judge(owner_world())
        self.assertEqual(kinds(report), [Kind.OWNER_PATH])
        self.assertEqual(report.exceptions[0].pr, 7)
        self.assertIn("1 owned path", report.exceptions[0].description)

    def test_an_owner_approval_at_the_merged_head_before_the_merge_is_clean(self) -> None:
        reviews = [review_json(OWNER, "APPROVED", HEAD)]
        self.assertEqual(kinds(self.judge(owner_world(reviews=reviews))), [])

    def test_a_path_the_codeowners_file_does_not_give_to_the_owner_is_clean(self) -> None:
        report = self.judge(owner_world(touched=[file_json("docs/readme.md")]))
        self.assertEqual(kinds(report), [])

    def test_an_owner_merge_is_a_note_and_is_not_judged_as_an_agent_merge(self) -> None:
        report = self.judge(owner_world(merged_by=OWNER, reviews=[]))
        self.assertEqual(kinds(report), [])
        self.assertEqual(report.owner_acts, 1)

    def test_a_public_repository_is_not_read_for_owners(self) -> None:
        world = owner_world(private=False)
        self.assertEqual(kinds(self.judge(world)), [])
        self.assertFalse(any("/contents/" in path for _, path in world.api.calls))

    def test_no_codeowners_file_gives_no_finding(self) -> None:
        self.assertEqual(kinds(self.judge(owner_world(codeowners=None))), [])

    def test_a_file_renamed_out_of_an_owned_path_still_counts(self) -> None:
        touched = [file_json("docs/new.md", previous=".github/workflows/old.yml")]
        self.assertEqual(kinds(self.judge(owner_world(touched=touched))), [Kind.OWNER_PATH])

    def test_the_last_matching_line_wins_and_a_line_without_owners_clears(self) -> None:
        text = "/.github/workflows/ @example-org/owners\n/.github/workflows/docs/\n"
        cleared = self.judge(
            owner_world(codeowners=text, touched=[file_json(".github/workflows/docs/a.md")])
        )
        self.assertEqual(kinds(cleared), [])
        still = self.judge(
            owner_world(codeowners=text, touched=[file_json(".github/workflows/ci.yml")])
        )
        self.assertEqual(kinds(still), [Kind.OWNER_PATH])

    def test_each_owned_path_is_counted_in_the_description(self) -> None:
        touched = [file_json(".github/workflows/a.yml"), file_json(".github/workflows/b.yml")]
        report = self.judge(owner_world(touched=touched))
        self.assertIn("2 owned paths", report.exceptions[0].description)

    def test_a_codeowners_file_at_the_root_is_found_when_none_is_under_github(self) -> None:
        world = owner_world(codeowners=None)
        world.api.answers[f"/repos/{REPO}/contents/CODEOWNERS?ref={BASE_SHA}"] = codeowners_blob(
            CODEOWNERS_TEXT
        )
        self.assertEqual(kinds(self.judge(world)), [Kind.OWNER_PATH])

    def test_a_pull_request_at_the_files_cap_is_unreadable_not_partly_judged(self) -> None:
        world = owner_world(touched=[file_json(f"docs/{n}.md") for n in range(3000)])
        self.assertEqual(kinds(self.judge(world)), [Kind.UNREADABLE])

    def test_an_owner_approval_of_an_earlier_head_does_not_count(self) -> None:
        reviews = [review_json(OWNER, "APPROVED", OLD_HEAD)]
        self.assertIn(Kind.OWNER_PATH, kinds(self.judge(owner_world(reviews=reviews))))

    def test_an_owner_approval_given_after_the_merge_does_not_count(self) -> None:
        reviews = [review_json(OWNER, "APPROVED", HEAD, submitted=AFTER_MERGE)]
        self.assertIn(Kind.OWNER_PATH, kinds(self.judge(owner_world(reviews=reviews))))

    def test_a_later_change_request_withdraws_an_owner_approval(self) -> None:
        reviews = [
            review_json(OWNER, "APPROVED", HEAD),
            review_json(OWNER, "CHANGES_REQUESTED", HEAD, submitted="2026-12-07T08:30:00Z"),
        ]
        self.assertIn(Kind.OWNER_PATH, kinds(self.judge(owner_world(reviews=reviews))))

    def test_the_description_names_no_path_and_no_title(self) -> None:
        touched = [file_json(".github/workflows/payroll-secret.yml")]
        report = self.judge(owner_world(touched=touched))
        text = report.exceptions[0].description
        self.assertNotIn("payroll", text)
        self.assertNotIn(".github", text)
        self.assertNotIn("A change", text)

    def test_a_codeowners_line_that_cannot_be_read_is_unreadable_not_clean(self) -> None:
        report = self.judge(
            owner_world(codeowners="/.github/workflows/ [ci] @example-org/owners\n")
        )
        self.assertEqual(kinds(report), [Kind.UNREADABLE])
        self.assertIn("could not be judged", report.exceptions[0].description)
        self.assertNotIn("[ci]", report.exceptions[0].description)

    def test_a_base_commit_that_cannot_be_read_is_unreadable_not_no_file(self) -> None:
        world = owner_world()
        world.api.answers[f"/repos/{REPO}/commits/{BASE_SHA}"] = ApiError("base is gone")
        report = self.judge(world)
        self.assertIn(Kind.UNREADABLE, kinds(report))
        self.assertNotIn(Kind.OWNER_PATH, kinds(report))

    def test_a_codeowners_read_that_fails_is_unreadable_not_no_file(self) -> None:
        world = owner_world(codeowners=None)
        world.api.answers[f"/repos/{REPO}/contents/.github/CODEOWNERS?ref={BASE_SHA}"] = ApiError(
            "GET contents answered HTTP 500"
        )
        self.assertIn(Kind.UNREADABLE, kinds(self.judge(world)))

    def test_a_codeowners_file_too_large_to_inline_is_unreadable_not_empty(self) -> None:
        world = owner_world(codeowners=None)
        too_large = {"type": "file", "encoding": "none", "size": 2000000, "content": ""}
        world.api.answers[f"/repos/{REPO}/contents/.github/CODEOWNERS?ref={BASE_SHA}"] = too_large
        self.assertEqual(kinds(self.judge(world)), [Kind.UNREADABLE])

    def test_a_repository_whose_privacy_is_unknown_is_unreadable_for_an_agent_merge(self) -> None:
        world = owner_world()
        world.api.answers[f"/repos/{REPO}"] = {"default_branch": "main"}
        report = self.judge(world)
        self.assertIn(Kind.UNREADABLE, kinds(report))
        self.assertIn("private", report.exceptions[0].description)


class CodeOwnersRules(unittest.TestCase):
    """The reading of a CODEOWNERS file that the owner-path rule depends on."""

    def test_a_readable_file_is_judged_and_a_line_without_owners_is_fine(self) -> None:
        lines = ["# note", "", "/a/ @example-org/owners", "*.md"]
        self.assertIsNone(own.codeowners_problem(lines))

    def test_a_character_class_is_refused_without_echoing_the_pattern(self) -> None:
        problem = own.codeowners_problem(["/a/[x] @example-org/owners"])
        self.assertIsNotNone(problem)
        self.assertNotIn("[x]", problem or "")

    def test_a_negated_pattern_is_refused(self) -> None:
        self.assertIsNotNone(own.codeowners_problem(["!/a/ @example-org/owners"]))

    def test_an_owner_that_is_not_an_account_or_team_is_refused(self) -> None:
        self.assertIsNotNone(own.codeowners_problem(["/a/ owners"]))

    def test_a_comment_after_the_owners_is_refused(self) -> None:
        self.assertIsNotNone(own.codeowners_problem(["/a/ @example-org/owners #note"]))

    def test_owned_paths_are_counted_once_each(self) -> None:
        lines = ["/a/ @example-org/owners"]
        self.assertEqual(own.owned_count(lines, ["a/x.yml", "a/x.yml", "b/y.yml"]), 1)
        self.assertEqual(own.owned_count(lines, ["a/x.yml", "a/z.yml"]), 2)
        self.assertEqual(own.owned_count([], ["a/x.yml"]), 0)


DIGEST = {"login": "branchleft-digest[bot]", "id": 355134357, "type": "Bot"}
DIGEST_HEAD = "release-watcher/ghost-6"
DIGEST_PATHS = ("Dockerfile", "widgets/pins.json", "widgets/dist/")


def bot_text(**changes: object) -> str:
    """The unreviewed-merge input as the workflow passes it, with any key overridden."""
    blob: dict[str, object] = {
        "app": "branchleft-digest[bot]",
        "app-id": 355134357,
        "repo": REPO,
        "head-prefix": "release-watcher/ghost-",
        "paths": list(DIGEST_PATHS),
    }
    blob.update(changes)
    return json.dumps(blob)


def digest_world(
    touched: Sequence[Json],
    *,
    merged_by: Json | None = DIGEST,
    head_ref: str = DIGEST_HEAD,
    check_runs: Sequence[Json] | None = None,
) -> World:
    """One pull request, merged by the digest App with no approval, from `head_ref`."""
    world = World()
    world.add_merged_pull(
        7, MERGE, HEAD, merged_by=merged_by, reviews=[], touched=touched, check_runs=check_runs
    )
    pull = cast(Json, world.api.answers[f"/repos/{REPO}/pulls/7"])
    cast(Json, pull["head"])["ref"] = head_ref
    return world


class BotMergePassesRule(unittest.TestCase):
    """The rule itself, judged on its own: each condition is refused alone, with every other
    condition met, so each check in `bot_merge_passes` is the one that refuses."""

    def passes(
        self,
        repo: str = REPO,
        login: str = "branchleft-digest[bot]",
        app_id: int = 355134357,
        head_ref: str = DIGEST_HEAD,
        changes: list[model.FileChange] | None = None,
    ) -> bool:
        exemption = led.bot_merge_from(bot_text(), (REPO,))
        merger = model.Actor(login, app_id, "Bot")
        files = (
            tuple(changes)
            if changes is not None
            else (model.FileChange("Dockerfile", "modified", None),)
        )
        return lrules.bot_merge_passes(repo, {"head": {"ref": head_ref}}, merger, files, exemption)

    def test_every_condition_met_passes(self) -> None:
        self.assertTrue(self.passes())

    def test_another_repository_is_refused(self) -> None:
        self.assertFalse(self.passes(repo="example-org/elsewhere"))

    def test_another_app_login_is_refused(self) -> None:
        self.assertFalse(self.passes(login="other-app[bot]"))

    def test_another_app_id_is_refused(self) -> None:
        self.assertFalse(self.passes(app_id=999))

    def test_another_head_prefix_is_refused(self) -> None:
        self.assertFalse(self.passes(head_ref="feature/digest"))

    def test_a_file_off_the_list_is_refused(self) -> None:
        off = [model.FileChange("src/other.py", "modified", None)]
        self.assertFalse(self.passes(changes=off))

    def test_an_added_file_is_refused(self) -> None:
        added = [model.FileChange("widgets/dist/new.js", "added", None)]
        self.assertFalse(self.passes(changes=added))

    def test_a_modified_file_with_a_previous_name_is_refused(self) -> None:
        renamed = [model.FileChange("Dockerfile", "modified", "Dockerfile.old")]
        self.assertFalse(self.passes(changes=renamed))


class UnreviewedBotMerge(unittest.TestCase):
    """The one exemption a route report may name: an App's merge in one repository, from one head
    prefix, that changes only modifications of listed paths passes with no approval and no
    allowed-mergers entry. Every other merge, file or finding stays an exception."""

    GOOD: ClassVar[list[Json]] = [
        file_json("Dockerfile"),
        file_json("widgets/pins.json"),
        file_json("widgets/dist/app.js"),
    ]

    def judge(self, world: World, bot: str = bot_text()) -> RepoReport:
        return world.audit(cfg(bot=bot))

    def test_a_listed_modification_by_the_named_app_passes_unreviewed(self) -> None:
        self.assertEqual(kinds(self.judge(digest_world(self.GOOD))), [])

    def test_without_the_input_the_same_merge_is_still_two_exceptions(self) -> None:
        ks = kinds(self.judge(digest_world(self.GOOD), bot=""))
        self.assertIn(Kind.MERGER, ks)
        self.assertIn(Kind.UNAPPROVED, ks)

    def test_a_file_outside_the_list_keeps_the_merge_red(self) -> None:
        touched = [*self.GOOD, file_json("src/other.py")]
        ks = kinds(self.judge(digest_world(touched)))
        self.assertIn(Kind.MERGER, ks)
        self.assertIn(Kind.UNAPPROVED, ks)

    def test_an_added_file_keeps_the_merge_red(self) -> None:
        touched: list[Json] = [*self.GOOD, {"filename": "widgets/dist/new.js", "status": "added"}]
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(touched))))

    def test_a_removed_file_keeps_the_merge_red(self) -> None:
        touched: list[Json] = [*self.GOOD, {"filename": "widgets/dist/old.js", "status": "removed"}]
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(touched))))

    def test_a_renamed_file_keeps_the_merge_red(self) -> None:
        touched: list[Json] = [
            {"filename": "Dockerfile", "status": "renamed", "previous_filename": "Dockerfile.old"}
        ]
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(touched))))

    def test_a_modified_file_that_carries_a_previous_name_keeps_it_red(self) -> None:
        touched = [file_json("Dockerfile", previous="Dockerfile.old")]
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(touched))))

    def test_a_directory_name_that_only_starts_like_a_listed_directory_keeps_it_red(self) -> None:
        touched = [file_json("widgets/distribution.js")]
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(touched))))

    def test_a_merge_that_changes_no_file_keeps_it_red(self) -> None:
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world([]))))

    def test_a_merge_by_another_app_keeps_it_red(self) -> None:
        other = {"login": "branchleft-digest[bot]", "id": 999, "type": "Bot"}
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(digest_world(self.GOOD, merged_by=other))))

    def test_a_merge_from_another_head_prefix_keeps_it_red(self) -> None:
        world = digest_world(self.GOOD, head_ref="feature/digest")
        self.assertIn(Kind.UNAPPROVED, kinds(self.judge(world)))

    def test_a_merge_in_another_repository_keeps_it_red(self) -> None:
        other = cfg(
            repos=f"{REPO} example-org/elsewhere", bot=bot_text(repo="example-org/elsewhere")
        )
        ks = kinds(audit_repo(digest_world(self.GOOD).api, other, REPO))
        self.assertIn(Kind.UNAPPROVED, ks)

    def test_a_red_check_on_the_exempt_merge_is_still_reported(self) -> None:
        red = [check_run(conclusion="failure")]
        self.assertEqual(kinds(self.judge(digest_world(self.GOOD, check_runs=red))), [Kind.RED])

    def test_a_files_read_that_fails_is_never_an_exemption(self) -> None:
        world = digest_world(self.GOOD)
        world.api.answers[f"/repos/{REPO}/pulls/7/files?per_page=100"] = [
            file_json("Dockerfile")
        ] * 3000
        ks = kinds(self.judge(world))
        self.assertIn(Kind.UNAPPROVED, ks)

    def test_empty_input_is_no_exemption(self) -> None:
        self.assertIsNone(led.bot_merge_from("", (REPO,)))
        self.assertIsNone(led.bot_merge_from("  ", (REPO,)))

    def test_malformed_inputs_are_refused_not_defaulted(self) -> None:
        bad = [
            "not json",
            "[]",
            bot_text(extra=1),
            json.dumps({"app": "branchleft-digest[bot]"}),
            bot_text(app="branchleft-digest"),
            bot_text(**{"app-id": 0}),
            bot_text(**{"app-id": "355134357"}),
            bot_text(repo="example-org/elsewhere"),
            bot_text(**{"head-prefix": ""}),
            bot_text(**{"head-prefix": "../x"}),
            bot_text(paths=[]),
            bot_text(paths=["/etc/passwd"]),
            bot_text(paths=["widgets/../secret"]),
            bot_text(paths=["has space"]),
            bot_text(paths="Dockerfile"),
        ]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(ConfigError):
                led.bot_merge_from(text, (REPO,))

    def test_a_valid_input_names_the_exact_values(self) -> None:
        got = led.bot_merge_from(bot_text(), (REPO,))
        if got is None:
            self.fail("a valid input gave no exemption")
        self.assertEqual(got.app_login, "branchleft-digest[bot]")
        self.assertEqual(got.app_id, 355134357)
        self.assertEqual(got.head_prefix, "release-watcher/ghost-")
        self.assertEqual(got.paths, DIGEST_PATHS)


class _Handler(BaseHTTPRequestHandler):
    log: ClassVar[list[tuple[str, str, str]]] = []
    plan: ClassVar[dict[str, list[tuple[int, dict[str, str], str]]]] = {}

    def _respond(self) -> None:
        _Handler.log.append((self.command, self.path, self.headers.get("Authorization", "")))
        queue = _Handler.plan.get(self.path.split("?")[0], [(404, {}, "{}")])
        code, headers, body = queue.pop(0) if len(queue) > 1 else queue[0]
        self.send_response(code)
        port = str(cast(HTTPServer, self.server).server_port)
        for name, value in headers.items():
            self.send_header(
                name, value.replace("{base}", "http://127.0.0.1:" + port).replace("{port}", port)
            )
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    do_GET = _respond  # noqa: N815
    do_POST = _respond  # noqa: N815

    def log_message(self, format: str, *args: object) -> None:
        return


class HttpClient(unittest.TestCase):
    def setUp(self) -> None:
        _Handler.log = []
        _Handler.plan = {}
        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.sleeps: list[float] = []
        self.api = net.HttpApi("secret-token", base=self.base, sleep=self.sleeps.append)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def serve(self, path: str, code: int, body: str, headers: dict[str, str] | None = None) -> None:
        _Handler.plan.setdefault(path, []).append((code, headers or {}, body))

    def test_a_get_sends_the_token_and_parses_json(self) -> None:
        self.serve("/x", 200, '{"a": 1}')
        self.assertEqual(self.api.get("/x"), {"a": 1})

    def test_a_404_is_a_not_found_error_and_a_403_is_only_unreadable(self) -> None:
        self.serve("/missing", 404, '{"message": "Not Found"}')
        with self.assertRaises(NotFoundError):
            self.api.get("/missing")
        self.serve("/forbidden", 403, '{"message": "Forbidden"}')
        with self.assertRaises(ApiError) as caught:
            self.api.get("/forbidden")
        self.assertNotIsInstance(caught.exception, NotFoundError)
        self.assertEqual(_Handler.log[0][2], "Bearer secret-token")

    def test_pages_follows_the_next_link_and_joins_the_lists(self) -> None:
        self.serve(
            "/list",
            200,
            "[1, 2]",
            {"Link": '<{base}/list2?page=2>; rel="next", <{base}/last>; rel="last"'},
        )
        self.serve("/list2", 200, "[3]")
        self.assertEqual(self.api.pages("/list?per_page=2"), [1, 2, 3])

    def test_pages_reads_a_list_held_under_a_key(self) -> None:
        self.serve(
            "/runs",
            200,
            '{"total_count": 3, "check_runs": [1, 2]}',
            {"Link": '<{base}/runs2>; rel="next"'},
        )
        self.serve("/runs2", 200, '{"total_count": 3, "check_runs": [3]}')
        self.assertEqual(self.api.pages("/runs", "check_runs"), [1, 2, 3])

    def test_a_listing_longer_than_it_can_be_read_is_unreadable(self) -> None:
        # GitHub caps a filtered runs search at 1,000 results: it counts more than it lists.
        self.serve("/runs", 200, '{"total_count": 1500, "workflow_runs": [1, 2]}')
        with self.assertRaises(ApiError):
            self.api.pages("/runs", "workflow_runs")

    def test_a_wrong_shape_is_an_error(self) -> None:
        self.serve("/obj", 200, '{"a": 1}')
        with self.assertRaises(ApiError):
            self.api.pages("/obj")
        with self.assertRaises(ApiError):
            self.api.pages("/obj", "missing")

    def test_a_next_link_to_another_host_is_refused_and_the_token_is_not_sent(self) -> None:
        # Same server, another host name: a client that followed the link would reach it.
        self.serve("/list", 200, "[1]", {"Link": '<http://localhost:{port}/steal>; rel="next"'})
        self.serve("/steal", 200, "[2]")
        with self.assertRaises(ApiError):
            self.api.pages("/list")
        self.assertEqual(len(_Handler.log), 1)

    def test_a_redirect_is_refused_not_followed(self) -> None:
        self.serve("/moved", 301, "", {"Location": "{base}/elsewhere"})
        self.serve("/elsewhere", 200, "[]")
        with self.assertRaises(ApiError):
            self.api.get("/moved")
        self.assertEqual([p for _, p, _ in _Handler.log], ["/moved"])

    def test_a_404_and_a_permission_403_are_errors_and_the_403_is_not_retried(self) -> None:
        self.serve("/forbidden", 403, "{}")
        for path in ("/missing", "/forbidden"):
            with self.subTest(path=path), self.assertRaises(ApiError):
                self.api.get(path)
        self.assertEqual(self.sleeps, [])
        self.assertEqual(len(_Handler.log), 2)

    def test_the_plans_no_rules_403_is_its_own_error_and_is_not_retried(self) -> None:
        self.serve("/rules", 403, json.dumps({"message": NO_RULES_PLAN}))
        with self.assertRaises(PlanHasNoRulesError):
            self.api.get("/rules")
        self.assertEqual(self.sleeps, [])

    def test_a_403_with_another_message_is_an_ordinary_error(self) -> None:
        self.serve("/other", 403, json.dumps({"message": "Resource not accessible by integration"}))
        with self.assertRaises(ApiError) as caught:
            self.api.get("/other")
        self.assertNotIsInstance(caught.exception, PlanHasNoRulesError)

    def test_a_server_error_is_retried_then_an_error(self) -> None:
        self.serve("/flaky", 502, "{}")
        with self.assertRaises(ApiError):
            self.api.get("/flaky")
        self.assertEqual(len(_Handler.log), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_a_429_waits_as_retry_after_says_and_then_succeeds(self) -> None:
        self.serve("/limited", 429, "{}", {"Retry-After": "7"})
        self.serve("/limited", 200, '{"ok": true}')
        self.assertEqual(self.api.get("/limited"), {"ok": True})
        self.assertEqual(self.sleeps, [7.0])

    def test_a_403_with_retry_after_is_a_secondary_limit_and_is_waited_out(self) -> None:
        self.serve("/limited", 403, "{}", {"Retry-After": "3"})
        self.serve("/limited", 200, "[]")
        self.assertEqual(self.api.get("/limited"), [])
        self.assertEqual(self.sleeps, [3.0])

    def test_a_403_with_the_budget_spent_is_waited_out(self) -> None:
        self.serve("/limited", 403, "{}", {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1"})
        self.serve("/limited", 200, "[]")
        self.assertEqual(self.api.get("/limited"), [])
        self.assertEqual(self.sleeps, [0.0])

    def test_a_limit_that_never_lifts_is_a_bounded_number_of_waits_then_rate_limited(self) -> None:
        self.serve("/limited", 429, "{}", {"Retry-After": "1"})
        with self.assertRaises(RateLimitError):
            self.api.get("/limited")
        self.assertEqual(len(self.sleeps), net.RATE_RETRIES)
        self.assertEqual(len(_Handler.log), net.RATE_RETRIES + 1)

    def test_a_long_retry_after_is_capped(self) -> None:
        self.serve("/limited", 429, "{}", {"Retry-After": "99999"})
        self.serve("/limited", 200, "[]")
        self.api.get("/limited")
        self.assertEqual(self.sleeps, [net.MAX_BACKOFF_SECONDS])

    def test_a_body_that_is_not_json_is_an_error(self) -> None:
        self.serve("/text", 200, "not json")
        with self.assertRaises(ApiError):
            self.api.get("/text")

    def test_an_unreachable_server_is_an_error(self) -> None:
        dead = net.HttpApi("t", base="http://127.0.0.1:1", retries=0)
        with self.assertRaises(ApiError):
            dead.get("/x")

    def test_a_listing_with_endless_pages_is_an_error_not_a_truncation(self) -> None:
        self.serve("/loop", 200, "[1]", {"Link": '<{base}/loop>; rel="next"'})
        with self.assertRaises(ApiError):
            self.api.pages("/loop")


DIGEST = {"login": "branchleft-digest[bot]", "id": 355134357, "type": "Bot"}
# The Dockerfile patch of ghost-platform PR 1775 as GitHub lists it (the real bump, not a sketch).
REAL_DOCKERFILE_PATCH = '@@ -13,7 +13,7 @@\n # The Ghost base, the one line a version bump changes. Both stages below name it\n # as ${GHOST_BASE}, so a bump is one diff hunk. The release watcher rewrites this\n # ARG and nothing else (services/release-watcher).\n-ARG GHOST_BASE=ghost:6.85.0-alpine@sha256:da2b390ea846189117828a85531ce9720ae25823e179815c1e2dbe6241945ceb\n+ARG GHOST_BASE=ghost:6.85.1-alpine@sha256:835ae2abd78903126254746aa4ec47e9fb2572d347dd92c29958780f252785b8\n \n # The themes stage. Its one RUN runs Node, and under arm64 emulation Node dies\n # at random with "Illegal instruction" (exit 132). Everything it writes is a'
OLD_PIN = "ARG GHOST_BASE=ghost:6.85.0-alpine@sha256:da2b390ea846189117828a85531ce9720ae25823e179815c1e2dbe6241945ceb"
NEW_PIN = "ARG GHOST_BASE=ghost:6.85.1-alpine@sha256:835ae2abd78903126254746aa4ec47e9fb2572d347dd92c29958780f252785b8"


def pin_file(plus: str = NEW_PIN, hunks: int = 1) -> Json:
    patch = REAL_DOCKERFILE_PATCH.replace(NEW_PIN, plus)
    return {
        "filename": "Dockerfile",
        "status": "modified",
        "additions": hunks,
        "deletions": hunks,
        "patch": "\n".join([patch] * hunks),
    }


def digest_diff(*extra: Json, dockerfile: Json | None = None) -> list[Json]:
    pins = {"filename": "widgets/pins.json", "status": "modified", "additions": 1, "deletions": 1}
    dist = {"filename": "widgets/dist/portal.min.js", "status": "modified", "additions": 9, "deletions": 9}
    return [dockerfile or pin_file(), pins, dist, *extra]


class DigestMerge(unittest.TestCase):
    """The digest App's merge is expected only when the merged diff is the bump it makes."""

    def audit(
        self,
        files: list[Json],
        *,
        author: Json = DIGEST,
        merged_by: Json = DIGEST,
        checks: Sequence[Json] | None = None,
        draft: bool = False,
    ) -> list[str]:
        world = World()
        world.add_merged_pull(
            4,
            "a" * 40,
            "b" * 40,
            merged_by=merged_by,
            reviews=[],
            check_runs=checks if checks is not None else [check_run()],
            touched=files,
            author=str(author["login"]),
        )
        pull = world.api.answers[f"/repos/{REPO}/pulls/4"]
        if not isinstance(pull, dict):
            raise TypeError
        pull["user"] = dict(author)
        pull["draft"] = draft
        return kinds(world.audit())

    def test_a_conforming_digest_merge_is_expected(self) -> None:
        self.assertEqual(self.audit(digest_diff()), [])

    def test_a_conforming_digest_merge_with_no_widget_bundle_change_is_expected(self) -> None:
        files: list[Json] = [pin_file(), {"filename": "widgets/pins.json", "status": "modified"}]
        self.assertEqual(self.audit(files), [])

    def test_a_red_required_check_on_a_conforming_digest_merge_is_reported(self) -> None:
        red = [check_run(conclusion="failure")]
        seen = self.audit(digest_diff(), checks=red)
        self.assertIn(Kind.RED, seen)
        self.assertIn(Kind.UNAPPROVED, seen)

    def test_a_missing_required_check_on_a_conforming_digest_merge_is_reported(self) -> None:
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(), checks=[]))

    def test_any_other_file_in_the_diff_is_reported(self) -> None:
        extra = {"filename": "README.md", "status": "modified", "additions": 1, "deletions": 1}
        kinds_seen = self.audit(digest_diff(extra))
        self.assertIn(Kind.MERGER, kinds_seen)
        self.assertIn(Kind.UNAPPROVED, kinds_seen)

    def test_a_new_file_under_widgets_dist_is_reported(self) -> None:
        added: Json = {"filename": "widgets/dist/new.js", "status": "added"}
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(added)))

    def test_a_dockerfile_with_two_hunks_is_reported(self) -> None:
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(dockerfile=pin_file(hunks=2))))

    def test_a_new_major_is_reported(self) -> None:
        new_major = "FROM ghost:7.0.0-alpine@sha256:" + "2" * 64
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(dockerfile=pin_file(plus=new_major))))

    def test_a_line_that_is_not_a_digest_pin_is_reported(self) -> None:
        bad = "RUN apt-get install curl"
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(dockerfile=pin_file(plus=bad))))

    def test_a_digest_pull_request_that_is_a_draft_is_reported(self) -> None:
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(), draft=True))

    def test_a_pull_request_by_another_author_is_reported(self) -> None:
        other = {"login": "agent-app[bot]", "id": 111, "type": "Bot"}
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(), author=other))

    def test_a_merge_by_another_account_is_not_excused(self) -> None:
        self.assertIn(Kind.UNAPPROVED, self.audit(digest_diff(), merged_by=AGENT))


if __name__ == "__main__":
    unittest.main()
