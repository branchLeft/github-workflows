"""Unit tests for deploy-order, run against a fake GitHub API.

The failure that matters is a deploy that lets an older commit overwrite a newer one. The
SabotageTests break the ancestry decision in a copy of the script and require the tests
that name a newer begun run to go red.
"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from dataclasses import dataclass

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_testing"))
from script_import import load_script  # type: ignore[import-not-found]

SCRIPT_ENV = "DEPLOY_ORDER_SCRIPT"
deploy_order = load_script(HERE, "deploy-order.py", "deploy_order", SCRIPT_ENV, register=True)


@dataclass(frozen=True)
class Verdict:
    newer: tuple[object, ...]
    read: int


REPO = "branchLeft/website"
OURS = "a" * 40
OLD = "1" * 40
NEW = "b" * 40
RUN_ID = 900
THIS_CREATED = "2026-12-28T01:00:00Z"
WORKFLOW = "deploy.yml"
JOB = "Deploy site"
RUN_PATH = f"repos/{REPO}/actions/runs/{RUN_ID}"
WORKFLOW_PATH = f"repos/{REPO}/actions/workflows/{WORKFLOW}/runs"


def run_json(run_id: int, sha: str, created: str = "2026-12-28T00:30:00Z") -> dict[str, object]:
    return {
        "id": run_id,
        "head_sha": sha,
        "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
        "created_at": created,
    }


def job_json(
    name: str = JOB,
    status: str = "completed",
    conclusion: str | None = "success",
    runner: str | None = "runner-1",
) -> dict[str, object]:
    return {"name": name, "status": status, "conclusion": conclusion, "runner_name": runner}


class FakeGitHub:
    """Answers the endpoints deploy-order reads. Failures are scripted per path."""

    def __init__(self) -> None:
        self.runs: dict[str, list[dict[str, object]]] = {WORKFLOW: []}
        self.jobs: dict[int, list[dict[str, object]]] = {}
        # Status of a run's commit against this run's commit (rule 1, base is OURS).
        self.compare: dict[str, str] = {}
        # Status of a named older commit against this run's commit (rule 3, head is OURS).
        self.older: dict[str, str] = {}
        self.failures: dict[str, int] = {}
        self.calls: list[str] = []
        self.compare_calls: list[str] = []
        self.older_calls: list[str] = []
        self.sleeps: list[float] = []

    def __call__(self, path: str) -> object:
        self.calls.append(path)
        base, _, query = path.partition("?")
        params = dict(urllib.parse.parse_qsl(query))
        if self.failures.get(base, 0) > 0:
            self.failures[base] -= 1
            raise OSError("unreadable")
        if base == f"repos/{REPO}":
            return {"default_branch": "main"}
        if base == RUN_PATH:
            return {"id": RUN_ID, "created_at": THIS_CREATED}
        for workflow in self.runs:
            if base == f"repos/{REPO}/actions/workflows/{workflow}/runs":
                return self._runs_page(workflow, params)
        for run_id in self.jobs:
            if base == f"repos/{REPO}/actions/runs/{run_id}/jobs":
                if params.get("filter") != "all":
                    msg = "jobs must be listed with filter=all"
                    raise AssertionError(msg)
                return self._page(self.jobs[run_id], "jobs", params)
        compare = re.fullmatch(
            rf"repos/{REPO}/compare/([0-9a-f]{{40}})\.\.\.([0-9a-f]{{40}})", base
        )
        if compare:
            base_sha, head_sha = compare.group(1), compare.group(2)
            if base_sha == OURS:
                self.compare_calls.append(head_sha)
                return {"status": self.compare.get(head_sha, "unknown")}
            if head_sha == OURS:
                self.older_calls.append(base_sha)
                return {"status": self.older.get(base_sha, "unknown")}
        msg = f"unexpected read {path}"
        raise AssertionError(msg)

    def _runs_page(self, workflow: str, params: dict[str, str]) -> object:
        if params["branch"] != "main":
            msg = "runs must be listed on the default branch"
            raise AssertionError(msg)
        since = params["created"].removeprefix(">=")
        listed = [r for r in self.runs[workflow] if str(r["created_at"]) >= since]
        listed.sort(key=lambda r: -int(str(r["id"])))
        return self._page(listed, "workflow_runs", params)

    def _page(self, items: list[dict[str, object]], key: str, params: dict[str, str]) -> object:
        page = int(params["page"])
        per_page = int(params["per_page"])
        start = (page - 1) * per_page
        return {"total_count": len(items), key: items[start : start + per_page]}

    def fail(self, path: str, times: int) -> None:
        self.failures[path] = times


def main_env(**extra: str) -> dict[str, str]:
    base = {
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ID": str(RUN_ID),
        "GITHUB_SHA": OURS,
        "GITHUB_WORKFLOW_REF": f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/main",
        "DEPLOY_ORDER_JOB_NAME": JOB,
        "DEPLOY_ORDER_TOKEN": "test-token",
    }
    base.update(extra)
    return base


def run_main(fake: FakeGitHub, **extra: str) -> tuple[int, str]:
    """Run the whole step as the job runs it; returns the exit code and what it printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = deploy_order.main(main_env(**extra), api=fake, sleep=fake.sleeps.append)
    return code, out.getvalue()


def judge(fake: FakeGitHub, workflows: tuple[str, ...] = (WORKFLOW,)) -> Verdict:
    config = deploy_order.Config(
        repo=REPO, run_id=str(RUN_ID), sha=OURS, job_name=JOB, workflows=workflows
    )
    outcome = deploy_order.check(config, fake, sleep=fake.sleeps.append)
    return Verdict(newer=tuple(outcome.newer), read=outcome.read)


class _Base(unittest.TestCase):
    def assert_newer(self, verdict: Verdict, count: int = 1) -> None:
        self.assertEqual(len(verdict.newer), count, "a newer begun run must be named as newer")


class DecisionTests(_Base):
    def test_none_newer_passes(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(10, OLD)]
        fake.jobs[10] = [job_json()]
        fake.compare[OLD] = "behind"
        outcome = judge(fake)
        self.assertEqual(outcome.newer, ())
        self.assertEqual(outcome.read, 1)

    def test_newer_begun_and_succeeded_is_refused(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_newer_begun_and_failed_is_refused(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(conclusion="failure")]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_newer_skipped_passes_without_a_comparison(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(conclusion="skipped", runner=None)]
        fake.compare[NEW] = "ahead"
        self.assertEqual(judge(fake).newer, ())
        self.assertEqual(fake.compare_calls, [])

    def test_newer_cancelled_before_a_runner_passes(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(conclusion="cancelled", runner=None)]
        fake.compare[NEW] = "ahead"
        self.assertEqual(judge(fake).newer, ())

    def test_newer_cancelled_after_a_runner_is_refused(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(conclusion="cancelled", runner="runner-2")]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_newer_in_the_window_before_this_run_is_refused(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW, created="2026-12-28T00:20:00Z")]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_a_run_before_the_window_is_not_read(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW, created="2026-12-27T22:00:00Z")]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "ahead"
        outcome = judge(fake)
        self.assertEqual((outcome.newer, outcome.read), ((), 0))

    def test_older_begun_passes(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, OLD)]
        fake.jobs[11] = [job_json()]
        fake.compare[OLD] = "behind"
        self.assertEqual(judge(fake).newer, ())

    def test_diverged_history_refuses(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "diverged"
        with self.assertRaises(deploy_order.RefusalError):
            judge(fake)

    def test_an_unknown_comparison_refuses(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json()]
        with self.assertRaises(deploy_order.RefusalError):
            judge(fake)

    def test_the_same_commit_is_not_compared(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, OURS)]
        fake.jobs[11] = [job_json()]
        self.assertEqual(judge(fake).newer, ())
        self.assertEqual(fake.compare_calls, [])

    def test_this_run_is_not_read_as_another(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(RUN_ID, NEW)]
        fake.jobs[RUN_ID] = [job_json()]
        self.assertEqual(judge(fake).read, 0)

    def test_a_reusable_workflow_job_name_prefix_matches(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(name=f"deploy / {JOB}")]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_a_different_job_name_does_not_match(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(name=f"{JOB} preview")]
        fake.compare[NEW] = "ahead"
        self.assertEqual(judge(fake).newer, ())

    def test_several_workflows_are_all_read(self) -> None:
        fake = FakeGitHub()
        other = "deploy-eu.yml"
        fake.runs[other] = [run_json(12, NEW)]
        fake.jobs[12] = [job_json()]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake, (WORKFLOW, other)))


class ReadTests(_Base):
    def test_an_unreadable_list_then_good_passes(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "ahead"
        fake.fail(WORKFLOW_PATH, 2)
        self.assert_newer(judge(fake))
        self.assertEqual(len(fake.sleeps), 2)

    def test_an_unreadable_list_three_times_refuses(self) -> None:
        fake = FakeGitHub()
        fake.fail(WORKFLOW_PATH, 3)
        with self.assertRaises(deploy_order.RefusalError) as raised:
            judge(fake)
        self.assertIn("after 3 attempts", str(raised.exception))

    def test_two_pages_of_runs_and_jobs_are_read_whole(self) -> None:
        fake = FakeGitHub()
        fillers = [run_json(1000 - i, OLD) for i in range(129)]
        fake.runs[WORKFLOW] = [run_json(5, NEW)] + fillers
        fake.jobs[5] = [job_json(name="other") for _ in range(110)] + [job_json()]
        fake.compare[NEW] = "ahead"
        fake.jobs.update({int(str(r["id"])): [job_json(name="other")] for r in fillers})
        fake.compare[OLD] = "behind"
        self.assert_newer(judge(fake))

    def test_jobs_past_the_first_page_are_found(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json(name="other") for _ in range(100)] + [job_json()]
        fake.compare[NEW] = "ahead"
        self.assert_newer(judge(fake))

    def test_more_than_ten_pages_refuses(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(i, OLD) for i in range(1001)]
        with self.assertRaises(deploy_order.RefusalError) as raised:
            judge(fake)
        self.assertIn("more than 10 pages", str(raised.exception))


class ConfigTests(unittest.TestCase):
    def env(self, **extra: str) -> dict[str, str]:
        base = {
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_RUN_ID": str(RUN_ID),
            "GITHUB_SHA": OURS,
            "GITHUB_WORKFLOW_REF": f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/main",
            "DEPLOY_ORDER_JOB_NAME": JOB,
        }
        base.update(extra)
        return base

    def test_the_default_workflow_comes_from_the_run(self) -> None:
        self.assertEqual(deploy_order.config_from_env(self.env()).workflows, (WORKFLOW,))

    def test_listed_workflows_replace_the_default(self) -> None:
        config = deploy_order.config_from_env(self.env(DEPLOY_ORDER_WORKFLOWS="a.yml\n\n b.yml \n"))
        self.assertEqual(config.workflows, ("a.yml", "b.yml"))

    def test_a_path_in_a_workflow_name_is_refused(self) -> None:
        with self.assertRaises(deploy_order.RefusalError):
            deploy_order.config_from_env(self.env(DEPLOY_ORDER_WORKFLOWS="../x.yml"))

    def test_a_bad_sha_is_refused(self) -> None:
        with self.assertRaises(deploy_order.RefusalError):
            deploy_order.config_from_env(self.env(GITHUB_SHA="main"))

    def test_a_bad_repository_is_refused(self) -> None:
        with self.assertRaises(deploy_order.RefusalError):
            deploy_order.config_from_env(self.env(GITHUB_REPOSITORY="a/b/c"))

    def test_an_empty_job_name_is_refused(self) -> None:
        with self.assertRaises(deploy_order.RefusalError):
            deploy_order.config_from_env(self.env(DEPLOY_ORDER_JOB_NAME="  "))


class RollbackTests(_Base):
    """A named older commit is deployed only as rule 3 allows; rule 1 always runs first."""

    def with_no_newer_runs(self) -> FakeGitHub:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, OLD)]
        fake.jobs[11] = [job_json()]
        fake.compare[OLD] = "behind"
        return fake

    def test_no_inputs_behaves_as_today(self) -> None:
        fake = self.with_no_newer_runs()
        config = deploy_order.config_from_env(main_env())
        self.assertEqual((config.commit, config.allow_older), (None, False))
        code, out = run_main(fake)
        self.assertEqual(code, 0, out)
        self.assertIn(f"none is newer than {OURS[:7]}", out)
        self.assertNotIn("older", out)
        self.assertEqual(fake.older_calls, [])

    def test_the_run_own_commit_named_is_not_an_older_commit(self) -> None:
        fake = self.with_no_newer_runs()
        code, out = run_main(fake, DEPLOY_ORDER_COMMIT=OURS)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.older_calls, [])

    def test_an_older_commit_with_the_flag_passes_and_says_so(self) -> None:
        fake = self.with_no_newer_runs()
        fake.older[OLD] = "ahead"
        code, out = run_main(fake, DEPLOY_ORDER_COMMIT=OLD, DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true")
        self.assertEqual(code, 0, out)
        self.assertIn(f"deploying older commit {OLD} on purpose over {OURS}", out)
        self.assertEqual(fake.older_calls, [OLD])

    def test_an_older_commit_without_the_flag_refuses_and_names_it(self) -> None:
        for value in ("", "false"):
            with self.subTest(flag=value):
                fake = self.with_no_newer_runs()
                fake.older[OLD] = "ahead"
                extra = {"DEPLOY_ORDER_ALLOW_OLDER_COMMIT": value} if value else {}
                code, out = run_main(fake, DEPLOY_ORDER_COMMIT=OLD, **extra)
                self.assertEqual(code, 1)
                self.assertIn("allow-older-commit", out)

    def test_the_flag_must_be_exactly_true(self) -> None:
        for value in ("True", "yes", "TRUE", "1"):
            with self.subTest(flag=value):
                fake = self.with_no_newer_runs()
                fake.older[OLD] = "ahead"
                code, _ = run_main(
                    fake, DEPLOY_ORDER_COMMIT=OLD, DEPLOY_ORDER_ALLOW_OLDER_COMMIT=value
                )
                self.assertEqual(code, 1)
                self.assertEqual(fake.calls, [], "a refused flag makes no request")

    def test_a_commit_not_on_the_branch_refuses_even_with_the_flag(self) -> None:
        for status in ("diverged", "behind", "unknown"):
            with self.subTest(status=status):
                fake = self.with_no_newer_runs()
                fake.older[OLD] = status
                code, out = run_main(
                    fake, DEPLOY_ORDER_COMMIT=OLD, DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true"
                )
                self.assertEqual(code, 1)
                self.assertIn("allow-older-commit does not change that", out)

    def test_a_named_commit_from_another_branch_refuses_even_with_the_flag(self) -> None:
        for ref in ("refs/heads/feature", "refs/tags/main", "refs/heads/main2", ""):
            for commit in (OLD, OURS):
                with self.subTest(ref=ref, commit=commit):
                    fake = self.with_no_newer_runs()
                    fake.older[OLD] = "ahead"
                    code, out = run_main(
                        fake,
                        GITHUB_REF=ref,
                        DEPLOY_ORDER_COMMIT=commit,
                        DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true",
                    )
                    self.assertEqual(code, 1)
                    self.assertIn("only from a run on main", out)

    def test_another_branch_with_no_commit_named_behaves_as_today(self) -> None:
        code, out = run_main(self.with_no_newer_runs(), GITHUB_REF="refs/heads/feature")
        self.assertEqual(code, 0, out)

    def test_an_unreadable_comparison_refuses_even_with_the_flag(self) -> None:
        fake = self.with_no_newer_runs()
        fake.older[OLD] = "ahead"
        fake.fail(f"repos/{REPO}/compare/{OLD}...{OURS}", 3)
        code, out = run_main(fake, DEPLOY_ORDER_COMMIT=OLD, DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true")
        self.assertEqual(code, 1)
        self.assertIn("could not read", out)
        self.assertEqual(len(fake.sleeps), 2)

    def test_a_malformed_commit_refuses_and_makes_no_request(self) -> None:
        bad = [
            "ABC",
            "A" * 40,
            "main",
            "1" * 39,
            "1" * 41,
            OLD[:-1] + "g",
            OLD + "\n",
        ]
        for commit in bad:
            with self.subTest(commit=commit):
                fake = self.with_no_newer_runs()
                fake.older[OLD] = "ahead"
                code, _ = run_main(
                    fake, DEPLOY_ORDER_COMMIT=commit, DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true"
                )
                self.assertEqual(code, 1)
                self.assertEqual(fake.calls, [])

    def test_a_newer_begun_run_refuses_even_with_the_flag(self) -> None:
        fake = FakeGitHub()
        fake.runs[WORKFLOW] = [run_json(11, NEW)]
        fake.jobs[11] = [job_json()]
        fake.compare[NEW] = "ahead"
        fake.older[OLD] = "ahead"
        code, out = run_main(fake, DEPLOY_ORDER_COMMIT=OLD, DEPLOY_ORDER_ALLOW_OLDER_COMMIT="true")
        self.assertEqual(code, 1)
        self.assertIn("newer than this commit", out)
        self.assertEqual(fake.older_calls, [], "the newer-run refusal comes before rule 3")


class SabotageTests(unittest.TestCase):
    """The ancestry decision is broken in a copy; the newer-run tests must go red by assertion."""

    CONTROL = '        ahead = status == "ahead"\n'
    BROKEN = "        ahead = False\n"
    MUST_FAIL = frozenset(
        {
            "test_newer_begun_and_succeeded_is_refused",
            "test_newer_begun_and_failed_is_refused",
            "test_newer_in_the_window_before_this_run_is_refused",
            "test_newer_cancelled_after_a_runner_is_refused",
            "test_several_workflows_are_all_read",
        }
    )

    def _red_when(
        self, control: str, broken: str
    ) -> tuple[subprocess.CompletedProcess[str], set[str]]:
        """Run the suite on a copy whose `control` line reads `broken`; return what went red."""
        with tempfile.TemporaryDirectory(prefix="deploy-order-sabotage-") as tmp:
            actions = pathlib.Path(tmp, ".github", "actions")
            for each in ("deploy-order", "_testing"):
                shutil.copytree(
                    HERE.parent / each, actions / each, ignore=shutil.ignore_patterns("__pycache__")
                )
            script = actions / "deploy-order" / "deploy-order.py"
            text = script.read_text(encoding="utf-8")
            self.assertEqual(text.count(control), 1, "the control moved: update the sabotage")
            script.write_text(text.replace(control, broken), encoding="utf-8")
            red = subprocess.run(  # noqa: S603 - fixed argv, this interpreter
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    str(actions / "deploy-order"),
                    "-p",
                    "test_deploy_order.py",
                    "-v",
                ],
                capture_output=True,
                text=True,
                env={**os.environ, SCRIPT_ENV: str(script)},
                check=False,
            )
        failed = set(re.findall(r"^(?:FAIL|ERROR): (\w+) ", red.stderr, re.MULTILINE))
        return red, failed

    @unittest.skipIf(os.environ.get(SCRIPT_ENV), "running inside a sabotaged copy")
    def test_the_ancestry_decision_is_broken_and_the_newer_tests_go_red(self) -> None:
        red, failed = self._red_when(self.CONTROL, self.BROKEN)
        self.assertNotEqual(red.returncode, 0, red.stderr)
        self.assertTrue(self.MUST_FAIL <= failed, f"expected red, got {sorted(failed)}")
        self.assertIn("AssertionError", red.stderr)

    @unittest.skipIf(os.environ.get(SCRIPT_ENV), "running inside a sabotaged copy")
    def test_rule_one_broken_lets_a_newer_begun_run_through_and_goes_red(self) -> None:
        red, failed = self._red_when("    if outcome.newer:\n", "    if False:\n")
        self.assertNotEqual(red.returncode, 0, red.stderr)
        self.assertIn("test_a_newer_begun_run_refuses_even_with_the_flag", failed)

    @unittest.skipIf(os.environ.get(SCRIPT_ENV), "running inside a sabotaged copy")
    def test_rule_three_broken_lets_a_commit_off_the_branch_through_and_goes_red(self) -> None:
        red, failed = self._red_when('    if status != "ahead":\n', "    if False:\n")
        self.assertNotEqual(red.returncode, 0, red.stderr)
        self.assertIn("test_a_commit_not_on_the_branch_refuses_even_with_the_flag", failed)

    @unittest.skipIf(os.environ.get(SCRIPT_ENV), "running inside a sabotaged copy")
    def test_the_branch_rule_broken_lets_another_branch_through_and_goes_red(self) -> None:
        red, failed = self._red_when(
            '    if config.ref != f"refs/heads/{branch}":\n', "    if False:\n"
        )
        self.assertNotEqual(red.returncode, 0, red.stderr)
        self.assertIn("test_a_named_commit_from_another_branch_refuses_even_with_the_flag", failed)


if __name__ == "__main__":
    unittest.main()
