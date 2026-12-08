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
    # --- the activity feed is the primary source -------------------------------------------
    Sabotage(
        "a direct push is a record",
        "report.exceptions.append(push_exception(repo, branch, entry, commits))",
        "pass",
    ),
    Sabotage(
        "a force push, a deletion and a re-creation are records",
        "report.exceptions.append(rewrite_exception(repo, branch, entry))",
        "pass",
    ),
    Sabotage(
        "a gap in the chain is reported",
        "if entry.before != before.after and entry.moment >= self._since_dt:",
        "if False:",
    ),
    Sabotage(
        "a feed that does not reach the head is reported",
        "if entries and entries[-1].after != head:",
        "if False:",
    ),
    Sabotage(
        "an entry type this tool does not know is unreadable, not a merge",
        "elif entry.kind in MERGE_ACTIVITY:",
        "elif True:",
    ),
    Sabotage(
        "a feed that cannot be read is a record, not an empty window",
        'self._note(report, f"the activity feed of {branch}: {error}")',
        "pass",
    ),
    Sabotage(
        "a merge commit that is not the pull request's merge result is a record",
        "if known and entry.after not in known:",
        "if False:",
    ),
    Sabotage(
        "only a merged pull request into the default branch is a route",
        'if text_of(entry, "merged_at") is None or text_of(base, "ref") != branch:',
        "if False:",
    ),
    Sabotage(
        "the commit list cross-checks the feed",
        "if commit.sha in covered:",
        "if True:",
    ),
    Sabotage(
        "a merge that lands while the run reads is found by a second read of the feed",
        "        if unmatched:\n            self._catch_up(repo, branch, report, judged, covered)\n",
        "",
    ),
    Sabotage(
        "a commit list that cannot be read is a record",
        'self._note(report, f"the commit list of {branch}: {error}")',
        "pass",
    ),
    Sabotage(
        "a repository that cannot be read is a record, not a skip",
        "self._note(report, str(error))",
        "pass",
    ),
    Sabotage(
        "the window reaches the feed and the commit list",
        "self._since_dt = now - timedelta(hours=cfg.window_hours)",
        "self._since_dt = now - timedelta(hours=0)",
    ),
    # --- approvals ---------------------------------------------------------------------------
    Sabotage(
        "an approval must be of the final head",
        "and review.commit_id == head_sha",
        "and True",
    ),
    Sabotage(
        "an approval given after the merge approves nothing",
        "or review.submitted > merged",
        "or False",
    ),
    Sabotage(
        "an approval with no time is not counted",
        "or review.submitted is None",
        "or False",
    ),
    Sabotage(
        "a later change request or dismissal withdraws an approval",
        'DECISIVE_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})',
        'DECISIVE_REVIEW_STATES = frozenset({"APPROVED"})',
    ),
    Sabotage(
        "the reviewer bot is identified by its numeric id",
        'return actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id',
        'return actor.type == "Bot" and actor.login == cfg.reviewer_login',
    ),
    Sabotage(
        "the reviewer bot is identified by type Bot",
        'return actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id',
        "return actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id",
    ),
    # --- who merged --------------------------------------------------------------------------
    Sabotage(
        "a merger must be on the allowed list",
        "if actor is None or actor.login.casefold() not in logins:",
        "if actor is None:",
    ),
    Sabotage(
        "a merger's numeric id must match when ids are listed",
        "return actor.type == wanted and (not ids or actor.id in ids)",
        "return actor.type == wanted",
    ),
    Sabotage(
        "a merger's account type must match its login",
        "return actor.type == wanted and (not ids or actor.id in ids)",
        "return not ids or actor.id in ids",
    ),
    # --- checks as of the merge --------------------------------------------------------------
    Sabotage(
        "cancelled and timed-out checks are red",
        'RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})',
        'RED_CONCLUSIONS = frozenset({"failure"})',
    ),
    Sabotage(
        "a check not finished at the merge is red",
        'unfinished = run.status != "completed" or run.completed is None or run.completed > merged',
        "unfinished = False",
    ),
    Sabotage(
        "a re-run after the merge cannot hide a red run",
        "if run.started is not None and run.started > merged:",
        "if False:",
    ),
    Sabotage(
        "a status that was not success at the merge is red",
        'and e.state != "success"]',
        "and False]",
    ),
    Sabotage(
        "a merge with no check and no status is an exception",
        "if checks.considered + statuses.considered == 0 and not red:",
        "if False:",
    ),
    # --- the required checks -----------------------------------------------------------------
    Sabotage(
        "the required checks are read from the branch's rules",
        "required = read_required(rules)",
        "required = NO_REQUIRED",
    ),
    Sabotage(
        "a check that is not required never raises red-at-merge",
        "if required is not None and run.name not in required:",
        "if False:",
    ),
    Sabotage(
        "a status that is not required never raises red-at-merge",
        "judged = contexts if required is None else contexts & required",
        "judged = contexts",
    ),
    Sabotage(
        "a required check with no run is red",
        "for name in missing_required(required.contexts, runs, statuses, pull.merged):",
        "for name in ():",
    ),
    Sabotage(
        "under a merge queue a required check with no run is not flagged",
        "if required.contexts is not None and not required.merge_queue:",
        "if required.contexts is not None:",
    ),
    Sabotage(
        "every required-status-checks rule counts, not only the last",
        "contexts.add(context)",
        "contexts = {context}",
    ),
    Sabotage(
        "without a required list a cancelled matrix stub is ignored",
        "if required is None and stub:",
        "if False:",
    ),
    Sabotage(
        "without a required list a check that ended green by the time of reading is clean",
        "if required is None and ended_green:",
        "if False:",
    ),
    Sabotage(
        "an empty feed with commits in the window is not clean",
        "if feed_read and report.activity == 0 and report.commits > 0:",
        "if False:",
    ),
    # --- deployments -------------------------------------------------------------------------
    Sabotage(
        "a deployment to an ungated environment is checked for its commit",
        "        if gating.gated and not approved:",
        "        if not gating.gated:\n            return\n        if not approved:",
    ),
    Sabotage(
        "an approval by an account outside the allowed list is reported",
        "if approver_allowed(actor, cfg):",
        "if True:",
    ),
    Sabotage(
        "both environment endpoints are read, so a custom rule is seen",
        '            custom = self._api.get(\n                f"/repos/{repo}/environments/{quoted}/deployment_protection_rules"\n            )',
        '            custom = {"custom_deployment_protection_rules": []}',
    ),
    Sabotage(
        "an enabled custom rule is a gate",
        "if enabled:",
        "if False:",
    ),
    Sabotage(
        "a protection rule of a type this tool does not know is read as a gate",
        "elif kind not in UNGATED_RULES:",
        "elif False:",
    ),
    Sabotage(
        "a branch policy alone is not a gate",
        'UNGATED_RULES = frozenset({"branch_policy", "wait_timer"})',
        'UNGATED_RULES = frozenset({"wait_timer"})',
    ),
    Sabotage(
        "a gated environment with no approval is reported",
        "if gating.gated and not approved:",
        "if False:",
    ),
    Sabotage(
        "a deployment of a commit that is not on the default branch is reported",
        "if not self._sha_on_branch(repo, branch, run.head_sha):",
        "if False:",
    ),
    Sabotage(
        "a commit is on the branch only when the comparison says identical or behind",
        'self._on_default[key] = status in {"identical", "behind"}',
        "self._on_default[key] = True",
    ),
    Sabotage(
        "an environment that must be gated is checked",
        "for env in self._cfg.gated_environments.get(repo, ()):",
        "for env in ():",
    ),
    Sabotage(
        "only a deployment the gate let start counts",
        "if state in STARTED_STATES:",
        "if True:",
    ),
    Sabotage(
        "a deployment belongs to the run its status log names",
        "if match is not None and int(match.group(1)) == run_id:",
        "if True:",
    ),
    Sabotage(
        "a manual dispatch of any ref is read",
        'for query in (f"branch={quoted}", "event=workflow_dispatch"):',
        'for query in (f"branch={quoted}",):',
    ),
    Sabotage(
        "a workflow whose runs cannot be listed is a record",
        'self._note(report, f"the runs of {workflow}: {error}")',
        "pass",
    ),
    Sabotage(
        "deployments are counted",
        "report.deployments += len(runs)",
        "report.deployments += 0",
    ),
    # --- the network -------------------------------------------------------------------------
    Sabotage(
        "a 429 is waited out, not failed",
        "if code == 429:",
        "if False:",
    ),
    Sabotage(
        "a rate limit ends the repository",
        "if isinstance(error, RateLimitError):",
        "if False:",
    ),
    Sabotage(
        "Retry-After is honoured",
        "return min(float(after.strip()), MAX_BACKOFF_SECONDS)",
        "return 0.0",
    ),
    Sabotage(
        "a wait is bounded",
        "MAX_BACKOFF_SECONDS = 120.0",
        "MAX_BACKOFF_SECONDS = 1e9",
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
    # --- the output and the issue ------------------------------------------------------------
    Sabotage(
        "any exception makes the run exit non-zero",
        "    return 1\n\n\ndef run_issue",
        "    return 0\n\n\ndef run_issue",
    ),
    Sabotage(
        "an issue is opened only in the workspace repository",
        'ISSUE_REPO = "branchLeft/workspace"',
        'ISSUE_REPO = "branchLeft/other"',
    ),
    Sabotage(
        "an issue is found by its marker line, not by title alone",
        "and marker in body.splitlines()",
        "and True",
    ),
    Sabotage(
        "the caller's issue is found among the ledger label's issues only",
        "state=open&labels={ISSUE_LABEL}&per_page=100",
        "state=open&per_page=100",
    ),
    Sabotage(
        "an issue that did not take the label is an error, not a duplicate tomorrow",
        'if not any(text_of(as_obj(item), "name") == ISSUE_LABEL for item in labels or []):',
        "if False:",
    ),
    Sabotage(
        "the issue body and the comment stay under the size GitHub accepts",
        "if used + len(row) + 1 > budget:",
        "if False:",
    ),
    Sabotage(
        "a clean night writes no issue and no comment",
        '    if not exceptions:\n        print("No exceptions, so no issue and no comment.")',
        '    if False:\n        print("No exceptions, so no issue and no comment.")',
    ),
    Sabotage(
        "a second run on one night edits that night's comment",
        'night_marker(day) in (text_of(blob, "body") or "").splitlines()',
        "False",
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
                failures.append(
                    f"STALE   {sabotage.guard}: the edit matches {source.count(sabotage.old)} places, not 1"
                )
                continue
            (directory / TOOL).write_text(
                source.replace(sabotage.old, sabotage.new), encoding="utf-8"
            )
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
