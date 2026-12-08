#!/usr/bin/env python3
"""End-to-end test of pr-hygiene.yml. Run: python3 tools/test_pr_hygiene_workflow.py

A local `uses:` of the workflow cannot pass in CI: it takes its checker from the pin
its caller's base commit names, which a local call lacks. This reads each job's
check step from the YAML, resolves its `env:` as the runner does, and runs the
command it names against a local stand-in for the API.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Dict, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pr_hygiene as pr  # noqa: E402
import test_pr_hygiene_cli as cli  # noqa: E402

WORKFLOW = HERE.parent / ".github" / "workflows" / "pr-hygiene.yml"
JOBS = ("names-issue", "owner-decision-label", "reviewer-approval", "no-inline-markers")
EXPRESSION = re.compile(r"\$\{\{\s*([^}]*?)\s*\}\}")
RUN_LINE = re.compile(r"^\s+run: python3 \.pr-hygiene/tools/pr_hygiene\.py ([a-z-]+)$", re.M)
ENV_LINE = re.compile(r"^          ([A-Z_]+): (.*)$", re.M)
INPUT_BLOCK = re.compile(r"^      ([a-z-]+):\n(?:        .*\n)+?        default: \"([^\"]*)\"", re.M)


def inputs_of(text: str) -> Dict[str, str]:
    head = text[text.index("    inputs:"):text.index("    secrets:")]
    return dict(INPUT_BLOCK.findall(head))


def job_text(text: str, job: str) -> str:
    start = text.index("\n  %s:\n" % job)
    ends = [text.find("\n  %s:\n" % other, start + 1) for other in JOBS if other != job]
    after = [e for e in ends if e > start]
    return text[start:min(after)] if after else text[start:]


def check_step(job: str, text: str) -> Tuple[str, Dict[str, str], str]:
    """`(check, env, step text)` of the job's last step, the one that runs the tool."""
    block = job_text(text, job)
    step = block[block.rindex("\n      - name:"):]
    run = RUN_LINE.search(step)
    assert run is not None, "no tool call in the last step of %s" % job
    return run.group(1), dict(ENV_LINE.findall(step)), step


def resolve(env: Dict[str, str], inputs: Dict[str, str],
            overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The environment the runner gives the step: inputs at their defaults, then `overrides`."""
    values = dict(inputs, **(overrides or {}))

    def one(match: "re.Match[str]") -> str:
        expression = match.group(1)
        if expression == "github.token":
            return "tok"
        if expression == "secrets.issues_read_token":
            return (overrides or {}).get("issues_read_token", "")
        if expression.startswith("inputs."):
            return values[expression[len("inputs."):]]
        raise AssertionError("an expression this test cannot resolve: " + expression)

    return {name: EXPRESSION.sub(one, value) for name, value in env.items()}


class Shape(unittest.TestCase):
    text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_declared_inputs_and_their_defaults(self) -> None:
        self.assertEqual(inputs_of(self.text), {
            "owner-decision-labels": "needs-rob-judgment,owner:decision",
            "agent-bot-id": "326212494", "reviewer-bot-id": "334340710",
            "owner-account-ids": "311375434,20224212",
            "owner-accounts": "Rob-branchLeft,RobMurray98",
            "dependabot-requires-reviewer": "true"})

    def test_every_input_a_job_reads_is_declared(self) -> None:
        declared = set(inputs_of(self.text))
        read = set(re.findall(r"\$\{\{ inputs\.([a-z-]+) \}\}", self.text))
        self.assertEqual(read - declared, set())

    def test_each_job_runs_its_own_check(self) -> None:
        for job in JOBS:
            with self.subTest(job=job):
                self.assertEqual(check_step(job, self.text)[0], job)

    def test_every_step_but_the_first_skips_a_merge_group(self) -> None:
        for job in JOBS:
            steps = job_text(self.text, job).split("\n      - name:")[1:]
            self.assertEqual(len(steps), 5, job)
            self.assertIn("if: github.event_name == 'merge_group'", steps[0])
            for step in steps[1:]:
                self.assertIn("if: github.event_name != 'merge_group'", step)

    def test_the_default_defaults_match_the_tools(self) -> None:
        defaults = inputs_of(self.text)
        self.assertEqual(int(defaults["agent-bot-id"]), pr.DEFAULT_AGENT_BOT_ID)
        self.assertEqual(int(defaults["reviewer-bot-id"]), pr.DEFAULT_REVIEWER_BOT_ID)
        self.assertEqual(tuple(int(i) for i in defaults["owner-account-ids"].split(",")),
                         pr.DEFAULT_OWNER_ACCOUNT_IDS)
        self.assertEqual(frozenset(defaults["owner-decision-labels"].split(",")),
                         pr.OWNER_DECISION_LABELS)


class EndToEnd(cli.Cli):
    text = WORKFLOW.read_text(encoding="utf-8")

    def run_job(self, api: cli.Api, job: str, overrides: Optional[Dict[str, str]] = None
                ) -> Tuple[int, str]:
        check, env, _ = check_step(job, self.text)
        return self.run_cli(api, check, env=resolve(env, inputs_of(self.text), overrides))

    def test_names_issue_with_no_secret_passes_on_form_alone(self) -> None:
        with self.api() as api:
            code, out = self.run_job(api, "names-issue")
        self.assertEqual(code, 0, out)
        self.assertIn("form only: existence not checked (no token)", out)
        self.assertFalse([p for p, _ in api.requests if "/issues/" in p])

    def test_names_issue_with_the_secret_reads_the_issue(self) -> None:
        with self.api() as api:
            api.routes["/repos/branchLeft/workspace/issues/1"] = {"number": 1}
            code, out = self.run_job(api, "names-issue", {"issues_read_token": "issues-tok"})
        self.assertEqual(code, 0, out)
        self.assertNotIn("form only", out)
        self.assertIn(("/repos/branchLeft/workspace/issues/1", "Bearer issues-tok"), api.requests)

    def test_names_issue_with_the_secret_and_no_such_issue_is_refused(self) -> None:
        with self.api() as api:
            code, _ = self.run_job(api, "names-issue", {"issues_read_token": "issues-tok"})
        self.assertEqual(code, 2)

    def test_owner_decision_label_fails_on_a_default_label_and_passes_without(self) -> None:
        with self.api(view=cli.pull_object(labels=["owner:decision"])) as api:
            self.assertEqual(self.run_job(api, "owner-decision-label")[0], 1)
        with self.api() as api:
            self.assertEqual(self.run_job(api, "owner-decision-label")[0], 0)

    def test_the_label_input_reaches_the_tool(self) -> None:
        with self.api(view=cli.pull_object(labels=["hold"])) as api:
            code, _ = self.run_job(api, "owner-decision-label",
                                   {"owner-decision-labels": "hold"})
        self.assertEqual(code, 1)

    def test_reviewer_approval_at_the_default_ids(self) -> None:
        with self.api(reviews=[cli.approval(1, cli.BOT_REVIEW_USER)]) as api:
            code, out = self.run_job(api, "reviewer-approval")
        self.assertEqual(code, 0, out)
        with self.api() as api:
            self.assertEqual(self.run_job(api, "reviewer-approval")[0], 1)

    def test_the_bot_id_inputs_reach_the_tool(self) -> None:
        other = {"login": "branchleft-reviewer[bot]", "id": 5, "type": "Bot"}
        with self.api(reviews=[cli.approval(1, other)]) as api:
            self.assertEqual(self.run_job(api, "reviewer-approval")[0], 1)
            self.assertEqual(self.run_job(api, "reviewer-approval",
                                          {"reviewer-bot-id": "5"})[0], 0)

    def test_the_owner_id_input_reaches_the_tool_in_both_jobs(self) -> None:
        with self.api(view=cli.pull_object(author=cli.OWNER_USER)) as api:
            self.assertEqual(self.run_job(api, "reviewer-approval")[0], 0)
            self.assertEqual(self.run_job(api, "reviewer-approval",
                                          {"owner-account-ids": "12"})[0], 1)
        files = [{"filename": "a.py", "status": "modified", "additions": 1, "deletions": 0,
                  "patch": cli.MARKER_PATCH}]
        with self.api(files=files, reviews=[cli.approval(1, cli.OWNER_USER)]) as api:
            self.assertEqual(self.run_job(api, "no-inline-markers")[0], 0)
            self.assertEqual(self.run_job(api, "no-inline-markers",
                                          {"owner-account-ids": "12"})[0], 1)

    def test_no_inline_markers_fails_on_an_added_marker(self) -> None:
        files = [{"filename": "a.py", "status": "modified", "additions": 1, "deletions": 0,
                  "patch": cli.MARKER_PATCH}]
        with self.api(files=files) as api:
            code, out = self.run_job(api, "no-inline-markers")
        self.assertEqual(code, 1)
        self.assertIn("a.py:2 carries nosec", out)

    def test_a_job_that_runs_a_check_name_the_tool_does_not_know_is_a_usage_error(self) -> None:
        self.assertEqual(pr.main(["not-a-check"]), 2)


if __name__ == "__main__":
    unittest.main()
