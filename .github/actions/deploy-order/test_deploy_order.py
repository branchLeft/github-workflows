"""Unit tests for deploy-order, run against a fake GitHub API.

The failure that matters is a deploy that lets an older commit overwrite a newer one. The
SabotageTests break the ancestry decision in a copy of the script and require the tests
that name a newer begun run to go red.
"""

from __future__ import annotations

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
        self.compare: dict[str, str] = {}
        self.failures: dict[str, int] = {}
        self.compare_calls: list[str] = []
        self.sleeps: list[float] = []

    def __call__(self, path: str) -> object:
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
            self.compare_calls.append(compare.group(2))
            return {"status": self.compare.get(compare.group(2), "unknown")}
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

    @unittest.skipIf(os.environ.get(SCRIPT_ENV), "running inside a sabotaged copy")
    def test_the_ancestry_decision_is_broken_and_the_newer_tests_go_red(self) -> None:
        with tempfile.TemporaryDirectory(prefix="deploy-order-sabotage-") as tmp:
            actions = pathlib.Path(tmp, ".github", "actions")
            for each in ("deploy-order", "_testing"):
                shutil.copytree(
                    HERE.parent / each, actions / each, ignore=shutil.ignore_patterns("__pycache__")
                )
            script = actions / "deploy-order" / "deploy-order.py"
            text = script.read_text(encoding="utf-8")
            self.assertEqual(text.count(self.CONTROL), 1, "the control moved: update the sabotage")
            script.write_text(text.replace(self.CONTROL, self.BROKEN), encoding="utf-8")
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
        self.assertNotEqual(red.returncode, 0, red.stderr)
        failed = set(re.findall(r"^(?:FAIL|ERROR): (\w+) ", red.stderr, re.MULTILINE))
        self.assertTrue(self.MUST_FAIL <= failed, f"expected red, got {sorted(failed)}")
        self.assertIn("AssertionError", red.stderr)


if __name__ == "__main__":
    unittest.main()
