#!/usr/bin/env python3
"""Unit tests for tools/ledger.py. Run: python3 tools/test_ledger.py

No network: the rules run over JSON built here in the shapes the REST API answers, through a
fake `Api`. Each exception kind has a fixture that must be reported and a neighbour that must
not be, and the real-API client is exercised against a local server.
"""

from __future__ import annotations

import argparse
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

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ledger as lg

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
REPO = "example-org/example"
PRIVATE = "example-org/private"
OTHER_BRANCH = "release"

AGENT = {"login": "agent-app[bot]", "id": 111, "type": "Bot"}
REVIEWER = {"login": "reviewer-app[bot]", "id": 222, "type": "Bot"}
OWNER = {"login": "owner-one", "id": 5, "type": "User"}
STRANGER = {"login": "stranger", "id": 77, "type": "User"}
Json = dict[str, object]


def cfg(
    repos: str = REPO,
    mergers: str = "agent-app[bot],owner-one",
    bot_ids: str = "",
    deploy: str = "{}",
) -> lg.Config:
    return lg.parse_config(repos, "26", mergers, bot_ids, "reviewer-app[bot]", "222", "owner-one", deploy)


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
                if isinstance(found, lg.ApiError):
                    raise found
                return found
        lg.unreadable(f"GET {path} answered HTTP 404")

    def get(self, path: str) -> object:
        return self._answer(path)

    def pages(self, path: str, key: str | None = None) -> list[object]:
        answer = self._answer(path)
        if key is None:
            listed = lg.as_list(answer)
        else:
            holder = lg.as_obj(answer)
            listed = lg.as_list(holder.get(key)) if holder is not None else None
        if listed is None:
            lg.unreadable("a shape this tool cannot read")
        return listed

    def send(self, method: str, path: str, body: dict[str, object]) -> object:
        self.calls.append((method, path))
        result = self.answers.get(method + " " + path, {"number": 900})
        return result


def commit_json(sha: str, author: Json | None = None, committer: Json | None = None, verified: bool = True) -> Json:
    return {
        "sha": sha,
        "html_url": f"https://github.com/{REPO}/commit/{sha}",
        "commit": {
            "committer": {"date": "2026-12-07T09:00:00Z"},
            "verification": {"verified": verified},
        },
        "author": author,
        "committer": committer,
    }


def review_json(user: Json, state: str, commit_id: str) -> Json:
    return {"user": user, "state": state, "commit_id": commit_id}


def run_json(run_id: int, sha: str = "d" * 40) -> Json:
    return {
        "id": run_id,
        "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
        "head_sha": sha,
        "created_at": "2026-12-07T08:00:00Z",
        "triggering_actor": AGENT,
    }


class World:
    """One repository whose default branch holds `commits`, built up by the tests."""

    def __init__(self, repo: str = REPO) -> None:
        self.repo = repo
        self.api = FakeApi()
        self.api.answers[f"/repos/{repo}"] = {"default_branch": "main"}
        self.commits: list[object] = []
        self.api.answers[f"/repos/{repo}/commits"] = self.commits

    def add_direct_commit(self, sha: str, author: Json | None = OWNER, committer: Json | None = OWNER) -> None:
        self.commits.append(commit_json(sha, author, committer))
        self.api.answers[f"/repos/{self.repo}/commits/{sha}/pulls"] = []

    def add_merged_pull(
        self,
        number: int,
        sha: str,
        head: str,
        merged_by: Json | None = AGENT,
        reviews: Sequence[object] | None = None,
        check_runs: list[Json] | None = None,
        status: Json | None = None,
        base: str = "main",
    ) -> None:
        repo = self.repo
        self.commits.append(commit_json(sha, AGENT, {"login": "web-flow"}))
        self.api.answers[f"/repos/{repo}/commits/{sha}/pulls"] = [
            {"number": number, "merged_at": "2026-12-07T09:00:00Z", "base": {"ref": base}}
        ]
        self.api.answers[f"/repos/{repo}/pulls/{number}"] = {
            "number": number,
            "html_url": f"https://github.com/{repo}/pull/{number}",
            "head": {"sha": head},
            "merged_at": "2026-12-07T09:00:00Z",
            "merged_by": merged_by,
        }
        approved = [review_json(REVIEWER, "APPROVED", head)]
        self.api.answers[f"/repos/{repo}/pulls/{number}/reviews"] = approved if reviews is None else list(reviews)
        runs = [{"name": "ci", "conclusion": "success", "status": "completed"}] if check_runs is None else check_runs
        self.api.answers[f"/repos/{repo}/commits/{head}/check-runs"] = {"total_count": len(runs), "check_runs": runs}
        self.api.answers[f"/repos/{repo}/commits/{head}/status"] = status or {"state": "success", "statuses": []}

    def audit(self, config: lg.Config | None = None) -> lg.RepoReport:
        return lg.Auditor(self.api, config or cfg(self.repo), NOW).audit(self.repo)


def kinds(report: lg.RepoReport) -> list[str]:
    return [e.kind for e in report.exceptions]


class CleanFixture(unittest.TestCase):
    def test_a_commit_from_an_approved_agent_merge_is_clean_and_counted(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = world.audit()
        self.assertEqual(report.exceptions, [])
        self.assertEqual((report.commits, report.pulls, report.deployments), (1, 1, 0))
        self.assertEqual(report.default_branch, "main")

    def test_two_commits_of_one_pull_request_judge_it_once(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.commits.append(commit_json("c" * 40, AGENT, OWNER))
        world.api.answers[f"/repos/{REPO}/commits/{'c' * 40}/pulls"] = world.api.answers[f"/repos/{REPO}/commits/{'a' * 40}/pulls"]
        report = world.audit()
        self.assertEqual((report.commits, report.pulls, report.exceptions), (2, 1, []))

    def test_an_owner_merge_with_an_owner_approval_is_clean(self) -> None:
        world = World()
        head = "b" * 40
        world.add_merged_pull(2, "a" * 40, head, merged_by=OWNER, reviews=[review_json(OWNER, "APPROVED", head)])
        self.assertEqual(world.audit().exceptions, [])

    def test_neutral_skipped_and_stale_checks_and_a_pending_status_are_clean(self) -> None:
        world = World()
        runs: list[Json] = [
            {"name": n, "conclusion": c, "status": "completed"} for n, c in (("a", "neutral"), ("b", "skipped"), ("c", "stale"), ("d", "success"))
        ]
        runs.append({"name": "e", "conclusion": None, "status": "in_progress"})
        world.add_merged_pull(3, "a" * 40, "b" * 40, check_runs=runs, status={"state": "pending", "statuses": []})
        self.assertEqual(world.audit().exceptions, [])

    def test_the_window_is_sent_as_since(self) -> None:
        world = World()
        world.audit()
        self.assertTrue(any("since=2026-12-06T10:00:00Z" in path for _, path in world.api.calls))


class NoPullRequest(unittest.TestCase):
    def test_a_direct_commit_is_reported_with_author_committer_and_verification(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40, author=OWNER, committer={"login": "web-flow"})
        (found,) = world.audit().exceptions
        self.assertEqual(found.kind, lg.KIND_NO_PR)
        self.assertEqual((found.sha, found.pr, found.who), ("e" * 40, None, "web-flow"))
        self.assertIn("author owner-one, committer web-flow, verified yes", found.description)
        self.assertEqual(found.url, f"https://github.com/{REPO}/commit/{'e' * 40}")

    def test_an_unverified_commit_and_a_commit_with_no_account_are_reported_without_judgement(self) -> None:
        world = World()
        world.commits.append(commit_json("f" * 40, None, None, verified=False))
        world.api.answers[f"/repos/{REPO}/commits/{'f' * 40}/pulls"] = []
        (found,) = world.audit().exceptions
        self.assertEqual(found.who, "unknown")
        self.assertIn("author no GitHub account, committer no GitHub account, verified no", found.description)

    def test_four_commits_pushed_straight_to_a_private_main_by_an_owner_are_four_records(self) -> None:
        world = World(PRIVATE)
        shas = [c * 40 for c in "1234"]
        for sha in shas:
            world.add_direct_commit(sha, author=OWNER, committer=OWNER)
        report = world.audit()
        self.assertEqual(kinds(report), [lg.KIND_NO_PR] * 4)
        self.assertEqual([e.sha for e in report.exceptions], shas)
        self.assertEqual({e.who for e in report.exceptions}, {"owner-one"})
        self.assertEqual((report.commits, report.pulls), (4, 0))

    def test_an_open_pull_request_that_holds_the_commit_is_not_a_route(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        world.api.answers[f"/repos/{REPO}/commits/{'e' * 40}/pulls"] = [
            {"number": 8, "merged_at": None, "base": {"ref": "main"}}
        ]
        self.assertEqual(kinds(world.audit()), [lg.KIND_NO_PR])

    def test_a_merged_pull_request_into_another_branch_is_not_a_route(self) -> None:
        world = World()
        world.add_merged_pull(9, "a" * 40, "b" * 40, base=OTHER_BRANCH)
        self.assertEqual(kinds(world.audit()), [lg.KIND_NO_PR])


class UnapprovedMerge(unittest.TestCase):
    def kinds_for(self, reviews: Sequence[object], head: str = "b" * 40) -> list[str]:
        world = World()
        world.add_merged_pull(4, "a" * 40, head, reviews=reviews)
        return kinds(world.audit())

    def test_no_review_at_all(self) -> None:
        self.assertEqual(self.kinds_for([]), [lg.KIND_UNAPPROVED])

    def test_an_approval_of_an_earlier_head_does_not_count(self) -> None:
        self.assertEqual(self.kinds_for([review_json(REVIEWER, "APPROVED", "9" * 40)]), [lg.KIND_UNAPPROVED])

    def test_a_comment_does_not_approve(self) -> None:
        self.assertEqual(self.kinds_for([review_json(REVIEWER, "COMMENTED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_a_later_change_request_withdraws_the_approval(self) -> None:
        reviews = [review_json(REVIEWER, "APPROVED", "b" * 40), review_json(REVIEWER, "CHANGES_REQUESTED", "b" * 40)]
        self.assertEqual(self.kinds_for(reviews), [lg.KIND_UNAPPROVED])

    def test_a_dismissed_approval_does_not_count(self) -> None:
        self.assertEqual(self.kinds_for([review_json(REVIEWER, "DISMISSED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_a_later_comment_does_not_withdraw_the_approval(self) -> None:
        reviews = [review_json(REVIEWER, "APPROVED", "b" * 40), review_json(REVIEWER, "COMMENTED", "b" * 40)]
        self.assertEqual(self.kinds_for(reviews), [])

    def test_an_approval_by_a_stranger_does_not_count(self) -> None:
        self.assertEqual(self.kinds_for([review_json(STRANGER, "APPROVED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_the_reviewer_login_with_the_wrong_id_does_not_count(self) -> None:
        impostor = {"login": "reviewer-app[bot]", "id": 999, "type": "Bot"}
        self.assertEqual(self.kinds_for([review_json(impostor, "APPROVED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_the_reviewer_id_under_another_login_does_not_count(self) -> None:
        renamed = {"login": "other-app[bot]", "id": 222, "type": "Bot"}
        self.assertEqual(self.kinds_for([review_json(renamed, "APPROVED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_a_user_account_cannot_stand_in_for_the_reviewer_bot(self) -> None:
        user = {"login": "reviewer-app[bot]", "id": 222, "type": "User"}
        self.assertEqual(self.kinds_for([review_json(user, "APPROVED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_a_bot_with_an_owner_login_is_not_an_owner(self) -> None:
        bot = {"login": "owner-one", "id": 5, "type": "Bot"}
        self.assertEqual(self.kinds_for([review_json(bot, "APPROVED", "b" * 40)]), [lg.KIND_UNAPPROVED])

    def test_one_qualifying_approval_among_others_is_enough(self) -> None:
        reviews = [review_json(STRANGER, "CHANGES_REQUESTED", "b" * 40), review_json(REVIEWER, "APPROVED", "b" * 40)]
        self.assertEqual(self.kinds_for(reviews), [])

    def test_the_record_names_the_pull_request_and_who_merged_it(self) -> None:
        world = World()
        world.add_merged_pull(4, "a" * 40, "b" * 40, reviews=[])
        (found,) = world.audit().exceptions
        self.assertEqual((found.pr, found.who, found.sha), (4, "agent-app[bot]", "b" * 40))
        self.assertEqual(found.url, f"https://github.com/{REPO}/pull/4")
        self.assertEqual(found.when, "2026-12-07T09:00:00Z")


class UnexpectedMerger(unittest.TestCase):
    def kinds_for(self, merged_by: Json | None, config: lg.Config | None = None) -> list[str]:
        world = World()
        world.add_merged_pull(5, "a" * 40, "b" * 40, merged_by=merged_by)
        return kinds(world.audit(config))

    def test_a_stranger_who_merged(self) -> None:
        self.assertEqual(self.kinds_for(STRANGER), [lg.KIND_MERGER])

    def test_a_pull_request_with_no_merger_recorded(self) -> None:
        self.assertEqual(self.kinds_for(None), [lg.KIND_MERGER])

    def test_an_allowed_bot_login_as_a_user_type_is_refused(self) -> None:
        self.assertEqual(self.kinds_for({"login": "agent-app[bot]", "id": 111, "type": "User"}), [lg.KIND_MERGER])

    def test_an_allowed_owner_login_as_a_bot_type_is_refused(self) -> None:
        self.assertEqual(self.kinds_for({"login": "owner-one", "id": 5, "type": "Bot"}), [lg.KIND_MERGER])

    def test_a_bot_id_outside_the_configured_ids_is_refused(self) -> None:
        self.assertEqual(self.kinds_for(AGENT, cfg(bot_ids="999")), [lg.KIND_MERGER])

    def test_a_bot_id_inside_the_configured_ids_is_accepted(self) -> None:
        self.assertEqual(self.kinds_for(AGENT, cfg(bot_ids="111")), [])

    def test_logins_compare_without_regard_to_case(self) -> None:
        self.assertEqual(self.kinds_for({"login": "Owner-One", "id": 5, "type": "User"}), [])

    def test_the_merge_queue_bot_is_unexpected_until_the_caller_allows_it(self) -> None:
        queue = {"login": "github-merge-queue[bot]", "id": 118344674, "type": "Bot"}
        self.assertEqual(self.kinds_for(queue), [lg.KIND_MERGER])
        self.assertEqual(self.kinds_for(queue, cfg(mergers="agent-app[bot],github-merge-queue[bot]")), [])


class RedAtMerge(unittest.TestCase):
    def kinds_for(self, runs: list[Json] | None = None, status: Json | None = None) -> list[lg.Exc]:
        world = World()
        world.add_merged_pull(6, "a" * 40, "b" * 40, check_runs=runs, status=status)
        return world.audit().exceptions

    def test_each_red_conclusion_is_reported(self) -> None:
        for conclusion in ("failure", "cancelled", "timed_out"):
            with self.subTest(conclusion=conclusion):
                found = self.kinds_for([{"name": "build", "conclusion": conclusion, "status": "completed"}])
                self.assertEqual([e.kind for e in found], [lg.KIND_RED])
                self.assertIn("build", found[0].description)

    def test_a_failing_commit_status_is_reported_by_context(self) -> None:
        status: Json = {"state": "failure", "statuses": [{"context": "legacy/ci", "state": "failure"}]}
        found = self.kinds_for(status=status)
        self.assertEqual([e.kind for e in found], [lg.KIND_RED])
        self.assertIn("legacy/ci", found[0].description)

    def test_an_error_status_is_red(self) -> None:
        self.assertEqual([e.kind for e in self.kinds_for(status={"state": "error", "statuses": []})], [lg.KIND_RED])

    def test_one_red_among_many_green_is_reported_once(self) -> None:
        runs: list[Json] = [{"name": f"ok{i}", "conclusion": "success", "status": "completed"} for i in range(5)]
        runs.append({"name": "bad", "conclusion": "failure", "status": "completed"})
        self.assertEqual(len(self.kinds_for(runs)), 1)

    def test_a_long_list_of_failures_is_shortened(self) -> None:
        runs: list[Json] = [{"name": f"job{i}", "conclusion": "failure", "status": "completed"} for i in range(8)]
        (found,) = self.kinds_for(runs)
        self.assertIn("and 3 more", found.description)

    def test_a_check_run_with_no_name_is_unreadable_not_clean(self) -> None:
        found = self.kinds_for([{"conclusion": "success"}])
        self.assertEqual([e.kind for e in found], [lg.KIND_UNREADABLE])


class Deployments(unittest.TestCase):
    FILE = "deploy.yml"

    def world(self, runs: list[Json], deploy_repo: str = REPO) -> World:
        world = World(deploy_repo)
        world.api.answers[f"/repos/{deploy_repo}/actions/workflows/{self.FILE}/runs"] = {"workflow_runs": runs}
        return world

    def config(self, repo: str = REPO) -> lg.Config:
        return cfg(repos=repo, deploy=json.dumps({repo: [self.FILE]}))

    def approval(self, user: Json, state: str = "approved", env: str = "production") -> Json:
        return {"user": user, "state": state, "environments": [{"name": env}]}

    def test_an_approval_by_an_allowed_account_is_clean_and_the_run_is_counted(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(OWNER)]
        world.api.answers[f"/repos/{REPO}/deployments"] = []
        report = world.audit(self.config())
        self.assertEqual(report.exceptions, [])
        self.assertEqual(report.deployments, 1)

    def test_an_approval_by_the_reviewer_bot_is_clean(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(REVIEWER)]
        world.api.answers[f"/repos/{REPO}/deployments"] = []
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_approval_by_a_stranger_is_reported(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(STRANGER)]
        world.api.answers[f"/repos/{REPO}/deployments"] = []
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual((found.kind, found.who, found.sha), (lg.KIND_DEPLOY, "stranger", "d" * 40))
        self.assertIn("Run 10 of deploy.yml", found.description)

    def test_the_reviewer_login_with_a_wrong_id_is_reported(self) -> None:
        world = self.world([run_json(10)])
        impostor = {"login": "reviewer-app[bot]", "id": 1, "type": "Bot"}
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(impostor)]
        world.api.answers[f"/repos/{REPO}/deployments"] = []
        self.assertEqual(kinds(world.audit(self.config())), [lg.KIND_DEPLOY])

    def test_a_rejection_by_a_stranger_is_not_an_approval(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(STRANGER, state="rejected")]
        world.api.answers[f"/repos/{REPO}/deployments"] = []
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def deployed(self, world: World, env: str, rules: list[Json], state: str = "in_progress") -> None:
        world.api.answers[f"/repos/{REPO}/deployments"] = [{"id": 70, "environment": env}]
        log = f"https://github.com/{REPO}/actions/runs/10/job/55"
        world.api.answers[f"/repos/{REPO}/deployments/70/statuses"] = [{"state": state, "log_url": log}]
        world.api.answers[f"/repos/{REPO}/environments/{env}"] = {"name": env, "protection_rules": rules}

    def test_an_empty_approvals_list_behind_a_custom_rule_is_unreadable_not_clean(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "production", [{"type": "branch_policy"}, {"type": "custom_deployment_protection_rule"}])
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual(found.kind, lg.KIND_UNREADABLE)
        self.assertIn("custom deployment protection rule", found.description)
        self.assertIn("production", found.description)

    def test_an_empty_list_behind_required_reviewers_is_unreadable(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "production", [{"type": "required_reviewers"}])
        self.assertEqual(kinds(world.audit(self.config())), [lg.KIND_UNREADABLE])

    def test_an_empty_list_for_an_environment_that_needs_no_approval_is_clean(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "plan", [{"type": "branch_policy"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_a_deployment_still_waiting_for_its_gate_has_nothing_to_read(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "production", [{"type": "required_reviewers"}], state="waiting")
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_environment_the_listed_approval_names_is_judged_by_that_approval(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = [self.approval(OWNER)]
        self.deployed(world, "production", [{"type": "required_reviewers"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_a_rule_with_no_type_is_read_as_hidden(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "production", [{"id": 1}])
        self.assertEqual(kinds(world.audit(self.config())), [lg.KIND_UNREADABLE])

    def test_a_deployment_that_belongs_to_another_run_is_not_this_runs(self) -> None:
        world = self.world([run_json(11)])
        world.api.answers[f"/repos/{REPO}/actions/runs/11/approvals"] = []
        self.deployed(world, "production", [{"type": "required_reviewers"}])
        self.assertEqual(world.audit(self.config()).exceptions, [])

    def test_an_unreadable_approvals_endpoint_is_unreadable(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = lg.ApiError("GET approvals answered HTTP 403")
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual(found.kind, lg.KIND_UNREADABLE)
        self.assertIn("HTTP 403", found.description)

    def test_an_unreadable_deployments_endpoint_is_unreadable(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        world.api.answers[f"/repos/{REPO}/deployments"] = lg.ApiError("GET deployments answered HTTP 500")
        self.assertEqual(kinds(world.audit(self.config())), [lg.KIND_UNREADABLE])

    def test_an_unreadable_environment_is_unreadable(self) -> None:
        world = self.world([run_json(10)])
        world.api.answers[f"/repos/{REPO}/actions/runs/10/approvals"] = []
        self.deployed(world, "production", [])
        world.api.answers[f"/repos/{REPO}/environments/production"] = lg.ApiError("GET environment answered HTTP 404")
        self.assertEqual(kinds(world.audit(self.config())), [lg.KIND_UNREADABLE])

    def test_a_workflow_whose_runs_cannot_be_listed_is_unreadable(self) -> None:
        world = World()
        (found,) = world.audit(self.config()).exceptions
        self.assertEqual(found.kind, lg.KIND_UNREADABLE)
        self.assertIn("deploy.yml", found.description)

    def test_no_configured_workflow_means_no_deployment_reads(self) -> None:
        world = World()
        world.audit()
        self.assertFalse(any("actions" in path for _, path in world.api.calls))

    def test_the_run_query_asks_for_the_default_branch_and_the_window(self) -> None:
        world = self.world([])
        world.audit(self.config())
        query = next(p for _, p in world.api.calls if "/runs?" in p)
        self.assertIn("branch=main", query)
        self.assertIn("created=%3E%3D2026-12-06T10%3A00%3A00Z", query)


class Unreadable(unittest.TestCase):
    def test_a_repository_that_cannot_be_read_is_one_unreadable_record(self) -> None:
        api = FakeApi()
        report = lg.Auditor(api, cfg(), NOW).audit(REPO)
        (found,) = report.exceptions
        self.assertEqual((found.kind, found.repo), (lg.KIND_UNREADABLE, REPO))
        self.assertEqual((report.commits, report.pulls), (0, 0))

    def test_a_commit_list_that_fails_is_unreadable_not_an_empty_window(self) -> None:
        world = World()
        world.api.answers[f"/repos/{REPO}/commits"] = lg.ApiError("GET commits answered HTTP 500")
        self.assertEqual(kinds(world.audit()), [lg.KIND_UNREADABLE])

    def test_one_commit_whose_pulls_fail_does_not_hide_the_others(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.add_direct_commit("e" * 40)
        world.api.answers[f"/repos/{REPO}/commits/{'a' * 40}/pulls"] = lg.ApiError("GET pulls answered HTTP 502")
        self.assertEqual(sorted(kinds(world.audit())), [lg.KIND_NO_PR, lg.KIND_UNREADABLE])

    def test_each_read_of_a_pull_request_fails_closed(self) -> None:
        paths = ("", "/reviews", f"/commits/{'b' * 40}/check-runs", f"/commits/{'b' * 40}/status")
        for tail in paths:
            with self.subTest(tail=tail):
                world = World()
                world.add_merged_pull(1, "a" * 40, "b" * 40)
                key = f"/repos/{REPO}/pulls/1{tail}" if not tail.startswith("/commits") else f"/repos/{REPO}{tail}"
                world.api.answers[key] = lg.ApiError("GET answered HTTP 500")
                (found,) = world.audit().exceptions
                self.assertEqual((found.kind, found.pr), (lg.KIND_UNREADABLE, 1))

    def test_a_pull_request_of_an_unexpected_shape_is_unreadable(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        world.api.answers[f"/repos/{REPO}/pulls/1"] = ["not", "an", "object"]
        self.assertEqual(kinds(world.audit()), [lg.KIND_UNREADABLE])

    def test_a_commit_missing_its_date_is_unreadable(self) -> None:
        world = World()
        world.commits.append({"sha": "a" * 40, "html_url": "u", "commit": {"committer": {}}})
        self.assertEqual(kinds(world.audit()), [lg.KIND_UNREADABLE])

    def test_the_second_repository_is_still_read_after_the_first_fails(self) -> None:
        good = World(PRIVATE)
        good.add_direct_commit("e" * 40)
        good.api.answers[f"/repos/{REPO}"] = lg.ApiError("GET repository answered HTTP 404")
        report = lg.audit_all(good.api, cfg(repos=f"{REPO} {PRIVATE}"), NOW)
        self.assertEqual([r.repo for r in report.repos], [REPO, PRIVATE])
        self.assertEqual(sorted(e.kind for e in report.exceptions()), [lg.KIND_NO_PR, lg.KIND_UNREADABLE])


class Output(unittest.TestCase):
    def report(self, world: World) -> lg.Report:
        return lg.audit_all(world.api, cfg(repos=world.repo), NOW)

    def test_a_clean_report_prints_what_was_looked_at(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = self.report(world)
        self.assertEqual(lg.clean_line(report), "No exceptions in 1 commits, 1 pull requests, 0 deployments across 1 repos")
        self.assertIn("No exceptions in 1 commits, 1 pull requests, 0 deployments across 1 repos.", lg.render_markdown(report))

    def test_an_exception_report_has_a_table_row_and_no_clean_line(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        text = lg.render_markdown(self.report(world))
        self.assertIn("| example-org/example | no-pull-request |", text)
        self.assertIn("1 exception(s), 0 of them unreadable, in 1 commits", text)
        self.assertNotIn("No exceptions in", text)

    def test_the_table_cannot_be_broken_by_a_pipe_or_a_backtick_or_a_newline(self) -> None:
        exc = lg.Exc(REPO, lg.KIND_UNREADABLE, "", None, "a|b", "now", "https://x", "line one\nline `two` | three")
        row = lg.render_table([exc])[2]
        self.assertEqual(row.count("\n"), 0)
        self.assertNotIn("`two`", row)
        self.assertIn("a\\|b", row)

    def test_the_json_carries_every_field_and_the_totals(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        blob = lg.report_json(self.report(world))
        self.assertEqual(blob["totals"], {"repos": 1, "commits": 1, "pull_requests": 0, "deployments": 0, "exceptions": 1})
        listed = lg.as_list(blob["exceptions"])
        self.assertIsNotNone(listed)
        entry = lg.as_obj((listed or [None])[0])
        self.assertIsNotNone(entry)
        self.assertEqual(sorted(entry or {}),["description", "kind", "pr", "repo", "sha", "url", "when", "who"])


class Command(unittest.TestCase):
    def args(self, directory: str, repos: str = REPO, summary: bool = True) -> argparse.Namespace:
        return lg.build_parser().parse_args(
            [
                "audit", "--repos", repos, "--window-hours", "26",
                "--allowed-mergers", "agent-app[bot],owner-one", "--reviewer-login", "reviewer-app[bot]",
                "--reviewer-id", "222", "--owners", "owner-one",
                "--json-out", os.path.join(directory, "ledger.json"),
                *(["--summary-out", os.path.join(directory, "summary.md")] if summary else []),
            ]
        )

    def run_audit(self, world: World) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as directory:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = lg.run_audit(self.args(directory, world.repo), world.api, NOW)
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
        cases[lg.KIND_NO_PR] = direct
        unapproved = World()
        unapproved.add_merged_pull(1, "a" * 40, "b" * 40, reviews=[])
        cases[lg.KIND_UNAPPROVED] = unapproved
        merger = World()
        merger.add_merged_pull(1, "a" * 40, "b" * 40, merged_by=STRANGER)
        cases[lg.KIND_MERGER] = merger
        red = World()
        red.add_merged_pull(1, "a" * 40, "b" * 40, check_runs=[{"name": "x", "conclusion": "failure"}])
        cases[lg.KIND_RED] = red
        unread = World()
        unread.api.answers[f"/repos/{REPO}"] = lg.ApiError("GET repository answered HTTP 403")
        cases[lg.KIND_UNREADABLE] = unread
        for kind, world in cases.items():
            with self.subTest(kind=kind):
                code, out, summary = self.run_audit(world)
                self.assertEqual(code, 1)
                self.assertIn(kind, out)
                self.assertIn(kind, summary)

    def test_a_malformed_call_refuses_with_exit_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.dict(os.environ, {}, clear=True):
            code = lg.main(
                ["audit", "--repos", REPO, "--reviewer-login", "r[bot]", "--reviewer-id", "1", "--json-out", os.devnull]
            )
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", stderr.getvalue())

    def test_the_config_refuses_each_malformed_input(self) -> None:
        good = {
            "repos": REPO, "window_hours": "26", "allowed_mergers": "a", "merger_bot_ids": "",
            "reviewer_login": "r[bot]", "reviewer_id": "2", "owners": "o", "deploy_workflows": "{}",
        }
        bad = [
            ("repos", "not a repo name!"), ("repos", ""), ("window_hours", "0"), ("window_hours", "abc"),
            ("window_hours", "100000"), ("merger_bot_ids", "x"), ("reviewer_id", "0"),
            ("reviewer_id", "x"), ("reviewer_login", ""),
            ("deploy_workflows", json.dumps({"other/repo": ["a.yml"]})),
        ]
        for field_name, value in bad:
            with self.subTest(field=field_name, value=value), self.assertRaises(lg.ConfigError):
                lg.parse_config(**{**good, field_name: value})
        for text in ('["a.yml"]', "nonsense", json.dumps({REPO: ["../x.yml"]}), json.dumps({REPO: "a.yml"})):
            with self.subTest(deploy=text), self.assertRaises(lg.ConfigError):
                lg.parse_config(**{**good, "deploy_workflows": text})


class Issue(unittest.TestCase):
    def exceptions(self) -> list[lg.Exc]:
        return [lg.Exc(REPO, lg.KIND_NO_PR, "e" * 40, None, "owner-one", "t", "https://x/c", "d")]

    def test_the_title_and_the_marker(self) -> None:
        self.assertEqual(lg.issue_title(3, "2026-12-07"), "Ledger: 3 exception(s) on 2026-12-07")
        self.assertEqual(lg.issue_marker("o/r", "2026-12-07"), "<!-- ledger-run: o/r 2026-12-07 -->")

    def test_with_none_open_it_opens_one_in_the_workspace_repo_only(self) -> None:
        api = FakeApi()
        api.answers["/search/issues"] = {"items": []}
        result = lg.upsert_issue(api, "o/r", "2026-12-07", "https://run", self.exceptions(), "No exceptions in 1 commits, 0 pull requests, 0 deployments across 1 repos")
        self.assertEqual(result, "opened branchLeft/workspace#900")
        self.assertIn(("POST", "/repos/branchLeft/workspace/issues"), api.calls)

    def test_with_one_open_for_this_caller_and_day_it_updates_that_one(self) -> None:
        api = FakeApi()
        marker = lg.issue_marker("o/r", "2026-12-07")
        api.answers["/search/issues"] = {
            "items": [
                {"number": 40, "title": "Ledger: 1 exception(s) on 2026-12-07", "body": "other " + lg.issue_marker("x/y", "2026-12-07")},
                {"number": 41, "title": "Ledger: 1 exception(s) on 2026-12-07", "body": marker},
            ]
        }
        result = lg.upsert_issue(api, "o/r", "2026-12-07", "https://run", self.exceptions(), "No exceptions in 1 commits, 0 pull requests, 0 deployments across 1 repos")
        self.assertEqual(result, "updated branchLeft/workspace#41")
        self.assertIn(("PATCH", "/repos/branchLeft/workspace/issues/41"), api.calls)
        self.assertFalse(any(m == "POST" for m, _ in api.calls))

    def test_no_write_ever_names_another_repository(self) -> None:
        api = FakeApi()
        api.answers["/search/issues"] = {"items": []}
        lg.upsert_issue(api, "o/r", "2026-12-07", "https://run", self.exceptions(), "x")
        writes = [p for m, p in api.calls if m != "GET"]
        self.assertEqual(writes, ["/repos/branchLeft/workspace/issues"])
        self.assertEqual(lg.ISSUE_REPO, "branchLeft/workspace")

    def test_an_unreadable_search_is_an_error_not_a_second_issue(self) -> None:
        api = FakeApi()
        api.answers["/search/issues"] = ["unexpected"]
        with self.assertRaises(lg.ApiError):
            lg.upsert_issue(api, "o/r", "2026-12-07", "https://run", self.exceptions(), "x")

    def test_a_clean_report_opens_no_issue(self) -> None:
        world = World()
        world.add_merged_pull(1, "a" * 40, "b" * 40)
        report = lg.audit_all(world.api, cfg(), NOW)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "ledger.json")
            path.write_text(json.dumps(lg.report_json(report)), encoding="utf-8")
            api = FakeApi()
            args = lg.build_parser().parse_args(
                ["issue", "--report", str(path), "--caller-repo", "o/r", "--run-url", "https://run", "--day", "2026-12-07"]
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lg.run_issue(args, api), 0)
        self.assertEqual(api.calls, [])

    def test_a_report_with_exceptions_round_trips_into_the_issue(self) -> None:
        world = World()
        world.add_direct_commit("e" * 40)
        report = lg.audit_all(world.api, cfg(), NOW)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "ledger.json")
            path.write_text(json.dumps(lg.report_json(report)), encoding="utf-8")
            api = FakeApi()
            api.answers["/search/issues"] = {"items": []}
            args = lg.build_parser().parse_args(
                ["issue", "--report", str(path), "--caller-repo", "o/r", "--run-url", "https://run", "--day", "2026-12-07"]
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lg.run_issue(args, api), 0)
        self.assertIn(("POST", "/repos/branchLeft/workspace/issues"), api.calls)

    def test_a_missing_issues_token_refuses(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(lg.ConfigError):
            lg.issues_token_from_env()


class _Handler(BaseHTTPRequestHandler):
    log: ClassVar[list[tuple[str, str, str]]] = []
    plan: ClassVar[dict[str, tuple[int, dict[str, str], str]]] = {}

    def _respond(self) -> None:
        _Handler.log.append((self.command, self.path, self.headers.get("Authorization", "")))
        code, headers, body = _Handler.plan.get(self.path.split("?")[0], (404, {}, "{}"))
        self.send_response(code)
        for name, value in headers.items():
            port = str(cast(HTTPServer, self.server).server_port)
            self.send_header(name, value.replace("{base}", "http://127.0.0.1:" + port).replace("{port}", port))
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
        self.api = lg.HttpApi("secret-token", base=self.base, sleep=self.sleeps.append)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_a_get_sends_the_token_and_parses_json(self) -> None:
        _Handler.plan["/x"] = (200, {}, '{"a": 1}')
        self.assertEqual(self.api.get("/x"), {"a": 1})
        self.assertEqual(_Handler.log[0][2], "Bearer secret-token")

    def test_pages_follows_the_next_link_and_joins_the_lists(self) -> None:
        _Handler.plan["/list"] = (200, {"Link": '<{base}/list2?page=2>; rel="next", <{base}/last>; rel="last"'}, "[1, 2]")
        _Handler.plan["/list2"] = (200, {}, "[3]")
        self.assertEqual(self.api.pages("/list?per_page=2"), [1, 2, 3])

    def test_pages_reads_a_list_held_under_a_key(self) -> None:
        _Handler.plan["/runs"] = (200, {"Link": '<{base}/runs2>; rel="next"'}, '{"total_count": 3, "check_runs": [1, 2]}')
        _Handler.plan["/runs2"] = (200, {}, '{"total_count": 3, "check_runs": [3]}')
        self.assertEqual(self.api.pages("/runs", "check_runs"), [1, 2, 3])

    def test_a_wrong_shape_is_an_error(self) -> None:
        _Handler.plan["/obj"] = (200, {}, '{"a": 1}')
        with self.assertRaises(lg.ApiError):
            self.api.pages("/obj")
        with self.assertRaises(lg.ApiError):
            self.api.pages("/obj", "missing")

    def test_a_next_link_to_another_host_is_refused_and_the_token_is_not_sent(self) -> None:
        # Same server, another host name: a client that followed the link would reach it.
        _Handler.plan["/list"] = (200, {"Link": '<http://localhost:{port}/steal>; rel="next"'}, "[1]")
        _Handler.plan["/steal"] = (200, {}, "[2]")
        with self.assertRaises(lg.ApiError):
            self.api.pages("/list")
        self.assertEqual(len(_Handler.log), 1)

    def test_a_redirect_is_refused_not_followed(self) -> None:
        _Handler.plan["/moved"] = (301, {"Location": "{base}/elsewhere"}, "")
        _Handler.plan["/elsewhere"] = (200, {}, "[]")
        with self.assertRaises(lg.ApiError):
            self.api.get("/moved")
        self.assertEqual([p for _, p, _ in _Handler.log], ["/moved"])

    def test_a_404_and_a_403_are_errors(self) -> None:
        _Handler.plan["/forbidden"] = (403, {}, "{}")
        for path in ("/missing", "/forbidden"):
            with self.subTest(path=path), self.assertRaises(lg.ApiError):
                self.api.get(path)

    def test_a_server_error_is_retried_then_an_error(self) -> None:
        _Handler.plan["/flaky"] = (502, {}, "{}")
        with self.assertRaises(lg.ApiError):
            self.api.get("/flaky")
        self.assertEqual(len(_Handler.log), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_a_body_that_is_not_json_is_an_error(self) -> None:
        _Handler.plan["/text"] = (200, {}, "not json")
        with self.assertRaises(lg.ApiError):
            self.api.get("/text")

    def test_an_unreachable_server_is_an_error(self) -> None:
        dead = lg.HttpApi("t", base="http://127.0.0.1:1", retries=0)
        with self.assertRaises(lg.ApiError):
            dead.get("/x")

    def test_a_listing_with_endless_pages_is_an_error_not_a_truncation(self) -> None:
        _Handler.plan["/loop"] = (200, {"Link": '<{base}/loop>; rel="next"'}, "[1]")
        with self.assertRaises(lg.ApiError):
            self.api.pages("/loop")

    def test_send_posts_a_json_body(self) -> None:
        _Handler.plan["/issues"] = (201, {}, '{"number": 5}')
        self.assertEqual(self.api.send("POST", "/issues", {"title": "t"}), {"number": 5})
        self.assertEqual(_Handler.log[0][0], "POST")


if __name__ == "__main__":
    unittest.main()
