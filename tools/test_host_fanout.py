"""Tests of .github/actions/ssh-check-hosts/host_fanout.py, the script alone, over fake host results.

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
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parent.parent
SCRIPT = Path(os.environ.get("HOST_FANOUT_SCRIPT", REPO / ".github/actions/ssh-check-hosts/host_fanout.py"))
START = 1_700_000_000


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("host_fanout_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["host_fanout_under_test"] = module
    spec.loader.exec_module(module)
    return module


fanout = load()


class Results:
    """A directory of fake host jobs: what each host's job left behind, written as the steps write it."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="host-fanout-test-"))
        test.addCleanup(shutil.rmtree, self.dir, True)

    def host(self, number: int, code: int = 0, text: str = "", seconds: int = 10, note: str = "") -> None:
        stem = f"{number:05d}"
        (self.dir / f"{stem}.fanout.log").write_text(text)
        start, end = self.dir / f"{stem}.fanout.start", self.dir / f"{stem}.fanout.exit"
        start.write_text("")
        end.write_text(f"{code}\n")
        os.utime(start, (START, START))
        os.utime(end, (START + seconds, START + seconds))
        if note:
            (self.dir / f"{stem}.note").write_text(note)

    def report(self, numbers: list[int], serial: bool = False, ok_label: str = "ok") -> tuple[int, str, str, dict[str, object]]:
        out, summary = io.StringIO(), io.StringIO()
        code: int = fanout.report(self.dir, numbers, title="Apply", summary=summary, out=out, serial=serial, ok_label=ok_label)
        return code, out.getvalue(), summary.getvalue(), json.loads((self.dir / "fanout.json").read_text())


FAILED_LINE = "::error::Host 2, apply: verdict failed, reason playbook-failed, exit 1.\n"
STOPPED_LINE = "::error::Host 3, apply: the host did not answer with one summary line (exit 124).\n"


class ReportTests(unittest.TestCase):
    def test_every_host_succeeding_is_exit_zero_with_a_row_and_a_group_each(self) -> None:
        results = Results(self)
        for number in (1, 2, 3):
            results.host(number, text=f"line of host {number}\n")
        code, out, summary, record = results.report([1, 2, 3])
        self.assertEqual(code, 0)
        self.assertEqual(record["failed"], [])
        for number in (1, 2, 3):
            self.assertIn(f"| {number} | ", summary)
            self.assertIn(f"::group::Host {number}: ok in 10 s", out)
        self.assertIn("Every host succeeded.", summary)

    def test_one_host_failing_and_one_timing_out_fail_the_step_and_every_host_is_still_reported(self) -> None:
        results = Results(self)
        results.host(1)
        results.host(2, code=1, text=FAILED_LINE, seconds=42)
        results.host(3, code=1, text=STOPPED_LINE, seconds=3900)
        results.host(4, seconds=7)
        code, out, summary, record = results.report([1, 2, 3, 4])
        self.assertEqual(code, 1)
        self.assertEqual(record["failed"], [2, 3])
        hosts = record["hosts"]
        assert isinstance(hosts, list)
        self.assertEqual({h["number"]: h["status"] for h in hosts}, {1: "ok", 2: "failed", 3: "timeout", 4: "ok"})
        self.assertEqual({h["number"]: h["seconds"] for h in hosts}, {1: 10, 2: 42, 3: 3900, 4: 7})
        self.assertIn("Not every host succeeded: 2, 3.", summary)
        self.assertIn("verdict failed, reason playbook-failed, exit 1.", summary)
        for number in (1, 2, 3, 4):
            self.assertIn(f"::group::Host {number}: ", out)

    def test_a_job_that_was_stopped_at_its_limit_by_exit_status_is_a_timeout(self) -> None:
        results = Results(self)
        results.host(1, code=124)
        code, _, summary, _ = results.report([1])
        self.assertEqual(code, 1)
        self.assertIn("| timeout |", summary)

    def test_a_requested_host_that_left_no_result_is_failed_not_missing(self) -> None:
        results = Results(self)
        results.host(1)
        code, _, summary, record = results.report([1, 2])
        self.assertEqual(code, 1)
        self.assertEqual(record["failed"], [2])
        self.assertIn("left no result", summary)

    def test_a_result_that_cannot_be_read_is_failed(self) -> None:
        results = Results(self)
        results.host(1)
        (results.dir / "00001.fanout.exit").write_text("not numbers\n")
        code, _, _, record = results.report([1])
        self.assertEqual(code, 1)
        self.assertEqual(record["failed"], [1])

    def test_a_requested_host_with_no_result_counts_as_failed(self) -> None:
        only_one = [fanout.HostResult(1, "ok", 0, 0, 1, "")]
        self.assertEqual(fanout.verdict([1, 2], only_one), [2])
        self.assertEqual(fanout.verdict([1], only_one), [])

    def test_each_hosts_block_is_whole_and_in_the_hosts_list_order(self) -> None:
        results = Results(self)
        for number in range(1, 6):
            results.host(number, text="".join(f"host {number} line {n}\n" for n in range(200)))
        _, out, _, _ = results.report([1, 2, 3, 4, 5])
        owner = ""
        order: list[str] = []
        for line in out.split("\n"):
            if line.startswith("::group::Host "):
                self.assertEqual(owner, "")
                owner = line.removeprefix("::group::Host ").split(":")[0]
                order.append(owner)
            elif line.startswith("::group::"):
                owner = "-"
            elif line == "::endgroup::":
                self.assertNotEqual(owner, "")
                owner = ""
            elif owner not in ("", "-"):
                self.assertTrue(line.startswith(f"host {owner} line "), line)
        self.assertEqual(order, ["1", "2", "3", "4", "5"])

    def test_a_workflow_command_in_a_hosts_lines_is_made_inert_but_an_error_line_is_kept(self) -> None:
        results = Results(self)
        results.host(1, code=1, text="::stop-commands::x\n::add-mask::y\n::error::Host 1, kept.\n::endgroup::\nplain\n")
        _, out, _, _ = results.report([1])
        self.assertIn("?::stop-commands::x", out)
        self.assertIn("?::add-mask::y", out)
        self.assertIn("?::endgroup::", out)
        self.assertIn("::error::Host 1, kept.", out)

    def test_a_pipe_or_control_character_in_a_reason_cannot_break_the_table(self) -> None:
        results = Results(self)
        results.host(1, code=1, text="::error::Host 1, a | b \x1b[31m red\n")
        _, _, summary, _ = results.report([1])
        row = next(line for line in summary.split("\n") if line.startswith("| 1 |"))
        self.assertEqual(row.count("|"), 7)
        self.assertNotIn("\x1b", row)

    def test_a_note_a_job_left_is_the_detail_of_an_ok_host_and_only_its_first_line(self) -> None:
        results = Results(self)
        results.host(1, note="exit 11 | would change\nsecond line\n")
        _, _, summary, _ = results.report([1])
        self.assertIn("exit 11 ? would change", summary)
        self.assertNotIn("second line", summary)

    def test_a_serial_run_reports_the_hosts_after_the_first_failure_as_not_run_and_still_fails(self) -> None:
        results = Results(self)
        results.host(1)
        results.host(2, code=1, text=FAILED_LINE)
        code, _, summary, record = results.report([1, 2, 3, 4], serial=True)
        self.assertEqual(code, 1)
        hosts = record["hosts"]
        assert isinstance(hosts, list)
        self.assertEqual({h["number"]: h["status"] for h in hosts}, {1: "ok", 2: "failed", 3: "not-run", 4: "not-run"})
        self.assertIn("not run: an earlier host failed", summary)

    def test_without_serial_a_host_after_a_failure_that_left_nothing_is_failed(self) -> None:
        results = Results(self)
        results.host(1, code=1, text=FAILED_LINE)
        _, _, _, record = results.report([1, 2])
        self.assertEqual(record["failed"], [1, 2])

    def test_the_label_of_an_ok_host_can_be_changed_and_a_failed_host_never_takes_it(self) -> None:
        results = Results(self)
        results.host(1)
        results.host(2, code=1, text=FAILED_LINE)
        code, out, summary, _ = results.report([1, 2], ok_label="done")
        self.assertEqual(code, 1)
        self.assertIn("::group::Host 1: done in 10 s", out)
        self.assertIn("| done |", summary)
        self.assertIn("::group::Host 2: failed in 10 s", out)

    def test_a_job_with_a_start_but_no_exit_file_is_failed(self) -> None:
        results = Results(self)
        results.host(1)
        (results.dir / "00001.fanout.exit").unlink()
        code, _, _, record = results.report([1])
        self.assertEqual(code, 1)
        self.assertEqual(record["failed"], [1])

    def test_a_very_long_host_log_is_cut_and_says_so(self) -> None:
        results = Results(self)
        results.host(1, text="x" * 100 + "\n" + ("y" * 99 + "\n") * 1000)
        _, out, _, _ = results.report([1])
        self.assertIn("the rest of this host's lines is not shown", out)
        self.assertLess(len(out), 60000)


class CommandTests(unittest.TestCase):
    def run_cli(self, numbers: str, directory: Path, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "report", "--dir", str(directory), "--numbers", numbers, *extra],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
        )

    def test_a_failed_host_is_exit_one_the_summary_file_is_appended_and_the_record_is_written(self) -> None:
        results = Results(self)
        results.host(1)
        results.host(2, code=1, text=FAILED_LINE)
        summary = results.dir / "summary.md"
        summary.write_text("earlier line\n")
        proc = self.run_cli("1 2", results.dir, "--summary", str(summary), "--title", "Apply, host by host")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        text = summary.read_text()
        self.assertTrue(text.startswith("earlier line\n### Apply, host by host"))
        self.assertIn("| 2 |", text)
        self.assertEqual(json.loads((results.dir / "fanout.json").read_text())["failed"], [2])

    def test_all_hosts_succeeding_is_exit_zero(self) -> None:
        results = Results(self)
        results.host(1)
        self.assertEqual(self.run_cli("1", results.dir).returncode, 0)

    def test_a_bad_list_of_numbers_is_a_usage_error_and_reports_nothing(self) -> None:
        results = Results(self)
        results.host(1)
        for numbers in ("", "0", "2 1", "1 1", "a"):
            proc = self.run_cli(numbers, results.dir)
            self.assertEqual(proc.returncode, 2, numbers)
        self.assertFalse((results.dir / "fanout.json").exists())


class SabotageTests(unittest.TestCase):
    """Break the script in a copy and require the tests above to go red, naming the host."""

    def red(self, old: str, new: str) -> str:
        text = SCRIPT.read_text()
        self.assertEqual(text.count(old), 1, "the text to break is not found exactly once")
        directory = Path(tempfile.mkdtemp(prefix="host-fanout-sabotage-"))
        self.addCleanup(shutil.rmtree, directory, True)
        broken = directory / "host_fanout.py"
        broken.write_text(text.replace(old, new))
        proc = subprocess.run(
            [sys.executable, str(Path(__file__)), "ReportTests", "CommandTests"],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
            env={**os.environ, "HOST_FANOUT_SCRIPT": str(broken)},
        )
        self.assertNotEqual(proc.returncode, 0, "the tests stayed green with the script broken")
        return proc.stdout + proc.stderr

    def test_ignoring_a_failed_host_in_the_exit_status_turns_the_tests_red_naming_it(self) -> None:
        log = self.red("    return FAILED_EXIT if bad else 0", "    return 0")
        self.assertIn("test_one_host_failing_and_one_timing_out_fail_the_step_and_every_host_is_still_reported", log)
        self.assertIn("test_a_failed_host_is_exit_one_the_summary_file_is_appended_and_the_record_is_written", log)

    def test_a_verdict_that_lists_no_failed_host_turns_the_tests_red(self) -> None:
        log = self.red(
            "    return [number for number in requested if number not in reported or reported[number].status != OK]",
            "    return []",
        )
        self.assertIn("test_a_requested_host_with_no_result_counts_as_failed", log)

    def test_a_failed_exit_status_read_as_ok_turns_the_tests_red(self) -> None:
        log = self.red("    if code == 0:\n        return HostResult(number, OK", "    if True:\n        return HostResult(number, OK")
        self.assertIn("test_one_host_failing_and_one_timing_out_fail_the_step_and_every_host_is_still_reported", log)

    def test_a_host_with_no_result_read_as_ok_turns_the_tests_red(self) -> None:
        log = self.red('HostResult(number, FAILED, 1, 0, 0, "the host\'s job left no result")', 'HostResult(number, OK, 0, 0, 0, "")')
        self.assertIn("test_a_requested_host_that_left_no_result_is_failed_not_missing", log)


if __name__ == "__main__":
    unittest.main()
