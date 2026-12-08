#!/usr/bin/env python3
"""Proves each guard of tools/ledger.py by breaking it. Run: python3 tools/test_ledger_sabotage.py

For every guard, a copy of the tool is edited so the guard no longer holds and the unit tests
must go red; the unedited copy must then go green. A guard whose edit leaves the tests green is
a guard nothing tests, and an edit that no longer matches the source is a stale proof: both fail
this run. Nothing in the working tree is changed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = "ledger.py"
TESTS = "test_ledger.py"
TIMEOUT_SECONDS = 300


@dataclass(frozen=True)
class Sabotage:
    guard: str
    old: str
    new: str


SABOTAGES = (
    Sabotage(
        "an approval must be of the final head",
        "and review.commit_id == head_sha",
        "and True",
    ),
    Sabotage(
        "a later change request or dismissal withdraws an approval",
        'DECISIVE_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})',
        'DECISIVE_REVIEW_STATES = frozenset({"APPROVED"})',
    ),
    Sabotage(
        "the reviewer bot is identified by its numeric id",
        'actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id',
        'actor.type == "Bot" and actor.login == cfg.reviewer_login',
    ),
    Sabotage(
        "the reviewer bot is identified by type Bot",
        'actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id',
        "actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id",
    ),
    Sabotage(
        "an owner account is a User, not a bot of that name",
        'return actor.type == "User" and actor.login.casefold() in cfg.owners',
        "return actor.login.casefold() in cfg.owners",
    ),
    Sabotage(
        "a merger must be on the allowed list",
        "if actor is None or actor.login.casefold() not in cfg.allowed_mergers:",
        "if actor is None:",
    ),
    Sabotage(
        "cancelled and timed-out checks are red",
        'RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})',
        'RED_CONCLUSIONS = frozenset({"failure"})',
    ),
    Sabotage(
        "only a merged pull request into the default branch is a route",
        'if text_of(entry, "merged_at") is None or text_of(base, "ref") != branch:',
        "if False:",
    ),
    Sabotage(
        "an approval by an account outside the allowed list is reported",
        "if approver_allowed(actor, cfg):",
        "if True:",
    ),
    Sabotage(
        "an approval the API hides is unreadable, never clean",
        "if types - LISTED_RULES:",
        "if False:",
    ),
    Sabotage(
        "a repository that cannot be read is a record, not a skip",
        'report.exceptions.append(\n                self._unreadable(repo, "", None, base_url, stamp(self._now), "unknown", str(error))\n            )\n            return report',
        "return report",
    ),
    Sabotage(
        "a commit list that cannot be read is a record, not an empty window",
        'what = f"the commit list of {branch}: {error}"\n',
        "return\n",
    ),
    Sabotage(
        "a commit whose pull requests cannot be read is a record, not a skip",
        'what = f"the pull requests of commit {short(commit.sha)}: {error}"\n',
        "continue\n",
    ),
    Sabotage(
        "a deploy run that cannot be read is a record, not a skip",
        'what = f"run {run.id} of {run.workflow}: {error}"\n',
        "return\n",
    ),
    Sabotage(
        "any exception makes the run exit non-zero",
        "    return 1\n\n\ndef run_issue",
        "    return 0\n\n\ndef run_issue",
    ),
    Sabotage(
        "the window reaches the commit query",
        "stamp(now - timedelta(hours=cfg.window_hours))",
        "stamp(now - timedelta(hours=0))",
    ),
    Sabotage(
        "deployments are counted",
        "report.deployments += len(runs)",
        "report.deployments += 0",
    ),
    Sabotage(
        "an issue is opened only in the workspace repository",
        'ISSUE_REPO = "branchLeft/workspace"',
        'ISSUE_REPO = "branchLeft/other"',
    ),
    Sabotage(
        "a redirect is refused, not followed with the token",
        "_OPENER = urllib.request.build_opener(_NoRedirect())",
        "_OPENER = urllib.request.build_opener()",
    ),
    Sabotage(
        "the token goes only to the API base",
        'if not url.startswith(self._base + "/"):',
        "if False:",
    ),
    Sabotage(
        "every page of a list is read",
        "            url = match.group(1)",
        "            return items",
    ),
)


def run_tests(directory: Path) -> int:
    done = subprocess.run(  # noqa: S603
        [sys.executable, TESTS, "-f"],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    return done.returncode


def main() -> int:
    source = (HERE / TOOL).read_text(encoding="utf-8")
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        shutil.copy(HERE / TESTS, directory / TESTS)
        for sabotage in SABOTAGES:
            if source.count(sabotage.old) != 1:
                failures.append(f"STALE   {sabotage.guard}: the edit matches {source.count(sabotage.old)} places, not 1")
                continue
            (directory / TOOL).write_text(source.replace(sabotage.old, sabotage.new), encoding="utf-8")
            if run_tests(directory) == 0:
                failures.append(f"GREEN   {sabotage.guard}: the tests passed with the guard broken")
            else:
                print(f"RED     {sabotage.guard}")
        (directory / TOOL).write_text(source, encoding="utf-8")
        if run_tests(directory) != 0:
            failures.append("RED     the unedited tool: the tests fail")
        else:
            print("GREEN   the unedited tool")
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
