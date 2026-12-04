"""Tests of .github/actions/ssh-check-hosts/ssh_task_record.py, the script alone.

The plan step and the apply job are tested through it in test_ansible_gated_apply.py.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".github/actions/ssh-check-hosts/ssh_task_record.py"
NAME = "ansible-plan-task-record"
HIDDEN = ("deploy@host-two", "host-two")
ADDRESS = ".".join(("10", "1", "2", "3"))


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ssh_task_record", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ssh_task_record"] = module
    spec.loader.exec_module(module)
    return module


MODULE = load()


def record_text(hosts: dict[str, str]) -> str:
    return json.dumps({"version": 1, "hosts": hosts})


def zipped(text: str, member: str = "record.json") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(member, text)
    return buffer.getvalue()


class FakeGh:
    """Answers the `gh api` calls of find_previous from tables, and keeps the calls."""

    def __init__(self, run: dict[str, object] | None = None, runs: Sequence[int] = (), artifacts: dict[int, list[dict[str, object]]] | None = None,
                 archives: dict[int, bytes] | None = None, fail: str = "") -> None:
        self.run = {"workflow_id": 77, "event": "push", "head_branch": "main"} if run is None else run
        self.runs = runs
        self.artifacts = artifacts or {}
        self.archives = archives or {}
        self.fail = fail
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> bytes:
        self.calls.append(list(args))
        path = next(a for a in args if a.startswith("repos/"))
        if self.fail and self.fail in path:
            raise MODULE.GhError("gh failed")
        parts = path.split("/")
        if len(parts) == 6 and parts[4] == "runs":
            return json.dumps(self.run).encode()
        if path.endswith("/runs"):
            return json.dumps({"workflow_runs": [{"id": r} for r in self.runs]}).encode()
        if path.endswith("/artifacts"):
            return json.dumps({"artifacts": self.artifacts.get(int(parts[5]), [])}).encode()
        if path.endswith("/zip"):
            return self.archives[int(parts[5])]
        raise AssertionError(path)


def artifact(number: int, expired: bool = False, name: str = NAME) -> dict[str, object]:
    return {"id": number, "name": name, "expired": expired}


class PureTests(unittest.TestCase):
    def test_clean_replaces_each_hidden_name_and_any_address_and_keeps_only_safe_characters(self) -> None:
        text = f"Copy to deploy@host-two and HOST-TWO and {ADDRESS} and web1@example.com [role : x] $(cat y)"
        cleaned = MODULE.clean(text, HIDDEN, 200)
        for leaked in ("host-two", "HOST-TWO", ADDRESS, "example.com", "deploy@", "[", "$"):
            self.assertNotIn(leaked, cleaned)
        self.assertIn("a host name", cleaned)

    def test_clean_cuts_the_text_to_the_limit(self) -> None:
        self.assertEqual(len(MODULE.clean("a" * 500, (), 120)), 120)

    def test_a_record_that_is_exactly_what_the_script_writes_is_read(self) -> None:
        self.assertEqual(MODULE.parse_record(record_text({"host 2": "Install the package"}).encode()), {"host 2": "Install the package"})
        self.assertEqual(MODULE.parse_record(record_text({}).encode()), {})

    def test_anything_else_is_not_a_record(self) -> None:
        bad = [
            b"",
            b"not json",
            b"\xff\xfe",
            b"[]",
            json.dumps({"version": 2, "hosts": {}}).encode(),
            json.dumps({"version": 1, "hosts": {}, "extra": 1}).encode(),
            json.dumps({"version": 1, "hosts": []}).encode(),
            record_text({"deploy@host-two": "Install"}).encode(),
            record_text({"host 0": "Install"}).encode(),
            record_text({"host 2": ""}).encode(),
            record_text({"host 2": 5}).encode(),  # type: ignore[dict-item]
            record_text({"host 2": "x" * 121}).encode(),
            record_text({"host 2": "Install $(x)"}).encode(),
        ]
        for data in bad:
            with self.subTest(data=data[:30]):
                self.assertIsNone(MODULE.parse_record(data))

    def test_a_task_is_a_repeat_only_for_the_same_host_and_the_same_task(self) -> None:
        previous = {"host 2": "Install the package"}
        self.assertTrue(MODULE.is_repeat(previous, "host 2", "Install the package"))
        self.assertFalse(MODULE.is_repeat(previous, "host 2", "Start the service"))
        self.assertFalse(MODULE.is_repeat(previous, "host 1", "Install the package"))
        self.assertFalse(MODULE.is_repeat({}, "host 2", "Install the package"))

    def test_the_note_names_the_task_and_says_repeat_only_for_a_repeat(self) -> None:
        self.assertEqual(MODULE.render("Install", False), "task Install")
        self.assertEqual(MODULE.render("Install", True), "task Install (repeat: the previous run failed on this task too)")


class FindPreviousTests(unittest.TestCase):
    def find(self, gh: FakeGh, run_id: str = "100", name: str = NAME) -> tuple[str, dict[str, str]]:
        found: tuple[str, dict[str, str]] = MODULE.find_previous(gh, "org/repo", run_id, name)
        return found

    def test_the_latest_earlier_run_with_a_record_is_read_and_later_runs_are_ignored(self) -> None:
        gh = FakeGh(
            runs=[105, 100, 99, 98],
            artifacts={99: [artifact(9)], 98: [artifact(8)]},
            archives={9: zipped(record_text({"host 2": "Install"})), 8: zipped(record_text({"host 1": "Old"}))},
        )
        self.assertEqual(self.find(gh), ("99", {"host 2": "Install"}))

    def test_the_run_record_names_the_workflow_and_the_push_branch(self) -> None:
        gh = FakeGh(runs=[99], artifacts={99: [artifact(9)]}, archives={9: zipped(record_text({}))})
        self.find(gh)
        listing = next(call for call in gh.calls if "per_page=30" in call)
        self.assertIn("repos/org/repo/actions/workflows/77/runs", listing)
        self.assertIn("event=push", listing)
        self.assertIn("branch=main", listing)

    def test_a_run_with_no_record_is_passed_over_for_an_older_one(self) -> None:
        gh = FakeGh(runs=[99, 98], artifacts={98: [artifact(8)]}, archives={8: zipped(record_text({"host 1": "Old"}))})
        self.assertEqual(self.find(gh), ("98", {"host 1": "Old"}))

    def test_an_expired_record_is_not_read(self) -> None:
        gh = FakeGh(runs=[99], artifacts={99: [artifact(9, expired=True)]}, archives={9: zipped(record_text({"host 1": "Old"}))})
        self.assertEqual(self.find(gh), ("", {}))

    def test_a_record_of_a_clean_run_ends_the_search_with_nothing_to_repeat(self) -> None:
        gh = FakeGh(runs=[99, 98], artifacts={99: [artifact(9)], 98: [artifact(8)]}, archives={9: zipped(record_text({})), 8: zipped(record_text({"host 1": "Old"}))})
        self.assertEqual(self.find(gh), ("99", {}))

    def test_an_unreadable_record_ends_the_search_without_a_flag_and_without_an_error(self) -> None:
        for label, archive in (
            ("not json", zipped("nonsense")),
            ("wrong member", zipped(record_text({}), member="other.json")),
            ("not a zip", b"not a zip"),
            ("too big", zipped(record_text({}) + " " * 70000)),
        ):
            with self.subTest(label):
                gh = FakeGh(runs=[99, 98], artifacts={99: [artifact(9)], 98: [artifact(8)]}, archives={9: archive, 8: zipped(record_text({"host 1": "Old"}))})
                self.assertEqual(self.find(gh), ("", {}))

    def test_a_failed_gh_call_gives_no_record_at_each_step(self) -> None:
        for fail in ("/runs/100", "/workflows/", "/artifacts", "/zip"):
            with self.subTest(fail=fail):
                gh = FakeGh(runs=[99], artifacts={99: [artifact(9)]}, archives={9: zipped(record_text({"host 1": "Old"}))}, fail=fail)
                self.assertEqual(self.find(gh), ("", {}))

    def test_an_answer_of_the_wrong_shape_gives_no_record(self) -> None:
        gh = FakeGh(run={"workflow_id": 77}, runs=[99])
        self.assertEqual(self.find(gh), ("", {}))

    def test_only_a_push_run_has_a_plan_to_compare(self) -> None:
        gh = FakeGh(run={"workflow_id": 77, "event": "pull_request", "head_branch": "main"}, runs=[99], artifacts={99: [artifact(9)]}, archives={9: zipped(record_text({}))})
        self.assertEqual(self.find(gh), ("", {}))
        self.assertEqual(len(gh.calls), 1)

    def test_only_the_latest_candidates_are_looked_at(self) -> None:
        gh = FakeGh(runs=list(range(99, 49, -1)))
        self.assertEqual(self.find(gh), ("", {}))
        self.assertEqual(len([call for call in gh.calls if f"name={NAME}" in call]), MODULE.CANDIDATE_RUNS)

    def test_an_argument_that_is_not_the_expected_shape_is_refused_before_any_call(self) -> None:
        for repo, run_id, name in (("org", "100", NAME), ("org/repo", "1; rm", NAME), ("org/repo", "100", "bad name"), ("org/repo", "", NAME)):
            with self.subTest(repo=repo, run_id=run_id, name=name):
                gh = FakeGh(runs=[99])
                self.assertEqual(MODULE.find_previous(gh, repo, run_id, name), ("", {}))
                self.assertEqual(gh.calls, [])


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ssh-task-record-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.record = self.dir / "out" / "record.json"
        self.previous = self.dir / "previous.json"

    def script(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, check=False, env={**os.environ, **(env or {})})

    def host(self, number: str, task: str, previous: str | None = None, hide: Sequence[str] = ()) -> subprocess.CompletedProcess[str]:
        args = ["host", "--record", str(self.record), "--host", number, "--task", task, "--previous", previous if previous is not None else str(self.previous)]
        for name in hide:
            args += ["--hide", name]
        return self.script(*args)

    def test_a_first_failure_is_named_with_no_repeat_flag_and_recorded_by_label_and_task_only(self) -> None:
        result = self.host("2", "Install the package", hide=HIDDEN)
        self.assertEqual((result.returncode, result.stdout), (0, "task Install the package\n"))
        self.assertEqual(json.loads(self.record.read_text()), {"version": 1, "hosts": {"host 2": "Install the package"}})

    def test_the_same_task_on_the_same_host_as_the_previous_run_is_flagged_as_a_repeat(self) -> None:
        self.previous.write_text(record_text({"host 2": "Install the package"}))
        result = self.host("2", "Install the package")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "task Install the package (repeat: the previous run failed on this task too)\n")

    def test_another_task_or_another_host_is_not_a_repeat(self) -> None:
        self.previous.write_text(record_text({"host 2": "Install the package"}))
        self.assertEqual(self.host("2", "Start the service").stdout, "task Start the service\n")
        self.assertEqual(self.host("3", "Install the package").stdout, "task Install the package\n")

    def test_a_missing_or_unreadable_previous_record_means_no_flag_and_never_a_failure(self) -> None:
        self.previous.write_text("garbage")
        for label, previous in (("garbage", str(self.previous)), ("missing", str(self.dir / "nowhere.json")), ("empty path", ""), ("a directory", str(self.dir))):
            with self.subTest(label):
                result = self.host("2", "Install the package", previous=previous)
                self.assertEqual((result.returncode, result.stdout), (0, "task Install the package\n"))

    def test_the_hidden_names_never_reach_the_note_or_the_record(self) -> None:
        result = self.host("2", f"Configure deploy@host-two at {ADDRESS} for host-two", hide=HIDDEN)
        self.assertEqual(result.returncode, 0, result.stderr)
        for leaked in ("host-two", "deploy@", ADDRESS):
            self.assertNotIn(leaked, result.stdout + self.record.read_text())

    def test_each_failed_host_adds_to_the_one_record(self) -> None:
        self.host("2", "Install the package")
        self.host("5", "Start the service")
        self.assertEqual(json.loads(self.record.read_text())["hosts"], {"host 2": "Install the package", "host 5": "Start the service"})

    def test_a_host_that_is_not_a_place_in_the_list_or_a_task_with_no_text_records_nothing(self) -> None:
        for number, task in (("0", "x"), ("a", "x"), ("2 3", "x"), ("2", ""), ("2", "   ")):
            with self.subTest(number=number, task=task):
                result = self.host(number, task)
                self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse(self.record.exists())

    def test_the_summary_is_one_json_object_in_host_order_with_the_repeats_flagged(self) -> None:
        self.previous.write_text(record_text({"host 10": "Same"}))
        for number, task in (("10", "Same"), ("2", "Other")):
            self.host(number, task)
        result = self.script("summary", "--record", str(self.record), "--previous", str(self.previous))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(json.loads(result.stdout)), ["2", "10"])
        self.assertEqual(json.loads(result.stdout), {"2": "task Other", "10": "task Same (repeat: the previous run failed on this task too)"})

    def test_a_summary_with_no_record_is_an_empty_object(self) -> None:
        result = self.script("summary", "--record", str(self.record), "--previous", "")
        self.assertEqual((result.returncode, result.stdout), (0, "{}\n"))

    def test_skipped_prints_the_note_of_the_host_cleaned_again(self) -> None:
        tasks = json.dumps({"2": "task Install deploy@host-two (repeat: the previous run failed on this task too)"})
        result = self.script("skipped", "--tasks", tasks, "--host", "2", "--hide", "deploy@host-two", "--hide", "host-two")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "task Install a host name (repeat: the previous run failed on this task too)\n")

    def test_skipped_prints_nothing_for_a_host_with_no_note_or_for_input_that_is_not_the_plans_object(self) -> None:
        for tasks, number in (('{"2":"task X"}', "3"), ("{}", "2"), ("", "2"), ("not json", "2"), ("[1]", "2"), ('{"2":5}', "2"), ('{"2":"task X"}', "x")):
            with self.subTest(tasks=tasks, number=number):
                result = self.script("skipped", "--tasks", tasks, "--host", number)
                self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_previous_writes_the_record_it_found_and_says_so(self) -> None:
        gh = FakeGh(runs=[99], artifacts={99: [artifact(9)]}, archives={9: zipped(record_text({"host 2": "Install"}))})
        args = MODULE.build_parser().parse_args(["previous", "--repo", "org/repo", "--run-id", "100", "--name", NAME, "--out", str(self.previous)])
        self.assertEqual(MODULE.command_previous(args, gh), 0)
        self.assertEqual(MODULE.read_record(str(self.previous)), {"host 2": "Install"})

    def test_previous_with_nothing_found_exits_zero_and_writes_nothing(self) -> None:
        gh = FakeGh(runs=[], fail="/actions/runs/100")
        args = MODULE.build_parser().parse_args(["previous", "--repo", "org/repo", "--run-id", "100", "--name", NAME, "--out", str(self.previous)])
        self.assertEqual(MODULE.command_previous(args, gh), 0)
        self.assertFalse(self.previous.exists())

    def test_previous_through_the_real_gh_command_exits_zero_when_gh_is_missing(self) -> None:
        result = self.script("previous", "--repo", "org/repo", "--run-id", "100", "--name", NAME, "--out", str(self.previous), env={"PATH": str(self.dir)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.previous.exists())
        self.assertIn("no host is flagged as a repeat", result.stdout)


if __name__ == "__main__":
    unittest.main()
