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

    def report(
        self, numbers: list[int], serial: bool = False, ok_label: str = "ok", order: list[int] | None = None
    ) -> tuple[int, str, str, dict[str, object]]:
        out, summary = io.StringIO(), io.StringIO()
        code: int = fanout.report(self.dir, numbers, title="Apply", summary=summary, out=out, serial=serial, ok_label=ok_label, order=order)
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

    def test_a_serial_run_in_apply_order_marks_the_hops_not_run_when_a_plain_host_fails(self) -> None:
        results = Results(self)
        # Host 1 is the first hop, host 2 an ordinary host that failed, host 3 an ordinary host never started.
        # In apply order (2, 3, then the hop 1) the hop was never touched, so it is not-run, never failed.
        results.host(2, code=1, text=FAILED_LINE)
        code, _, _, record = results.report([1, 2, 3], serial=True, order=[2, 3, 1])
        self.assertEqual(code, 1)
        hosts = record["hosts"]
        assert isinstance(hosts, list)
        self.assertEqual({h["number"]: h["status"] for h in hosts}, {1: "not-run", 2: "failed", 3: "not-run"})

    def test_the_report_command_reads_the_apply_order_file_and_refuses_one_that_is_not_the_hosts(self) -> None:
        results = Results(self)
        results.host(2, code=1, text=FAILED_LINE)
        order_file = results.dir / "order.txt"
        order_file.write_text("2\n3\n1\n")
        self.assertEqual(fanout.main(["report", "--dir", str(results.dir), "--numbers", "1 2 3", "--serial", "--order", str(order_file)]), 1)
        record = json.loads((results.dir / "fanout.json").read_text())
        self.assertEqual({h["number"]: h["status"] for h in record["hosts"]}, {1: "not-run", 2: "failed", 3: "not-run"})
        order_file.write_text("2\n3\n")
        self.assertEqual(fanout.main(["report", "--dir", str(results.dir), "--numbers", "1 2 3", "--serial", "--order", str(order_file)]), fanout.USAGE_ERROR)
        order_file.write_text("2\nx\n")
        self.assertEqual(fanout.main(["report", "--dir", str(results.dir), "--numbers", "1 2 3", "--serial", "--order", str(order_file)]), fanout.USAGE_ERROR)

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


FIRST = "hop@Gateway-One.example"
SECOND = "relay@gateway-two.example"
# Place 1 is the first hop, 2 the second hop, 3 and 4 are neither; the user and the case differ from the hops'.
LISTED = ["deploy@GATEWAY-ONE.example", "other@gateway-two.EXAMPLE", "deploy@host-three", "deploy@host-four"]


class WaveTests(unittest.TestCase):
    def test_the_hops_are_in_the_last_two_waves_and_every_other_host_is_in_the_first(self) -> None:
        self.assertEqual(fanout.assign_waves(LISTED, [1, 2, 3, 4], FIRST, SECOND), {1: 3, 2: 2, 3: 1, 4: 1})

    def test_with_the_second_hop_alone_selected_there_are_two_waves(self) -> None:
        self.assertEqual(fanout.assign_waves(LISTED, [2, 3, 4], FIRST, SECOND), {2: 2, 3: 1, 4: 1})

    def test_with_the_first_hop_alone_selected_it_is_in_the_last_wave_and_no_wave_two_is_made(self) -> None:
        waves = fanout.assign_waves(LISTED, [1, 3], FIRST, SECOND)
        self.assertEqual(waves, {1: 3, 3: 1})
        self.assertEqual(fanout.wave_counts(waves), ["wave 1: 1 host", "wave 3: 1 host"])

    def test_with_no_hop_selected_every_host_is_in_the_one_wave(self) -> None:
        waves = fanout.assign_waves(LISTED, [3, 4], FIRST, SECOND)
        self.assertEqual(waves, {3: 1, 4: 1})
        self.assertEqual(fanout.wave_counts(waves), ["wave 1: 2 hosts"])

    def test_a_hop_that_is_only_the_first_hop_configured_has_no_second_wave(self) -> None:
        self.assertEqual(fanout.assign_waves(LISTED, [1, 2, 3, 4], FIRST, ""), {1: 3, 2: 1, 3: 1, 4: 1})

    def test_the_comparison_is_on_the_host_part_after_any_user_and_in_lower_case(self) -> None:
        for destination in ("hop@gateway-one.example", "GATEWAY-ONE.EXAMPLE", "a_b@Gateway-One.Example"):
            with self.subTest(destination):
                self.assertEqual(fanout.assign_waves([destination, "deploy@host-three"], [1, 2], FIRST, ""), {1: 3, 2: 1})
        self.assertEqual(fanout.host_part("user@Host.Example"), "host.example")
        self.assertEqual(fanout.host_part("Host.Example"), "host.example")

    def test_a_host_whose_name_only_contains_a_hop_name_is_not_a_hop(self) -> None:
        listed = ["deploy@gateway-one.example.org", "deploy@my-gateway-one.example", "deploy@gateway-one.example"]
        self.assertEqual(fanout.assign_waves(listed, [1, 2, 3], FIRST, ""), {1: 1, 2: 1, 3: 3})

    def test_a_host_that_is_both_hops_is_in_the_last_wave(self) -> None:
        self.assertEqual(fanout.assign_waves(["deploy@same.example"], [1], "a@same.example", "b@same.example"), {1: 3})

    def test_with_both_hops_unset_nothing_is_read_and_every_host_is_in_the_first_wave(self) -> None:
        self.assertEqual(fanout.assign_waves(["not a destination", "deploy@host-four"], [1, 2], "", ""), {1: 1, 2: 1})

    def test_a_hop_that_is_set_but_cannot_be_read_is_refused_never_taken_for_no_hop(self) -> None:
        for value in (" ", "user@", "@host", "us er@host", "host\nother", " host", "host ", "a@@b", "user@-host", "user@host_x", "a@b@c"):
            with self.subTest(value):
                with self.assertRaises(fanout.WaveError):
                    fanout.assign_waves(LISTED, [3, 4], value, "")
                with self.assertRaises(fanout.WaveError):
                    fanout.assign_waves(LISTED, [3, 4], FIRST, value)

    def test_a_second_hop_with_no_first_hop_is_refused(self) -> None:
        with self.assertRaises(fanout.WaveError):
            fanout.assign_waves(LISTED, [1, 2], "", SECOND)

    def test_a_selected_host_that_cannot_be_read_is_refused_while_a_hop_is_set_and_ignored_when_not_selected(self) -> None:
        listed = ["deploy@host-one", "deploy@bad host", ""]
        with self.assertRaises(fanout.WaveError) as refusal:
            fanout.assign_waves(listed, [1, 2], FIRST, "")
        self.assertEqual(str(refusal.exception), "Host 2 is not of the form user@host, so it cannot be compared with the hops.")
        self.assertEqual(fanout.assign_waves(listed, [1], FIRST, ""), {1: 1})

    def test_a_selection_that_is_empty_or_not_in_the_list_is_refused(self) -> None:
        for selected in ([], [0], [5]):
            with self.subTest(selected):
                with self.assertRaises(fanout.WaveError):
                    fanout.assign_waves(LISTED, selected, FIRST, SECOND)

    def test_the_counts_are_by_number_only(self) -> None:
        waves = fanout.assign_waves(LISTED, [1, 2, 3, 4], FIRST, SECOND)
        self.assertEqual(fanout.wave_counts(waves), ["wave 1: 2 hosts", "wave 2: 1 host", "wave 3: 1 host"])

    def test_the_waves_file_round_trips_and_a_bad_one_is_refused(self) -> None:
        results = Results(self)
        path = results.dir / "waves.txt"
        path.write_text(fanout.waves_text({1: 3, 2: 2, 3: 1}))
        self.assertEqual(fanout.read_waves(path), {1: 3, 2: 2, 3: 1})
        for text in ("", "1 4\n", "1 0\n", "1\n", "1 2 3\n", "a 1\n", "1 one\n"):
            with self.subTest(text):
                path.write_text(text)
                with self.assertRaises(fanout.WaveError):
                    fanout.read_waves(path)
        with self.assertRaises(fanout.WaveError):
            fanout.read_waves(results.dir / "missing.txt")


class ApplyOrderTests(unittest.TestCase):
    def test_the_hosts_are_applied_wave_by_wave_and_in_list_order_within_a_wave(self) -> None:
        # Host 1 is the first hop (wave 3), host 2 the second hop (wave 2), hosts 3 and 4 are wave 1.
        self.assertEqual(fanout.apply_order({1: 3, 2: 2, 3: 1, 4: 1}), [3, 4, 2, 1])
        self.assertEqual(fanout.apply_order({1: 3, 2: 2, 3: 1}), [3, 2, 1])
        self.assertEqual(fanout.apply_order({2: 1, 3: 1, 4: 1}), [2, 3, 4])

    def test_the_order_command_writes_the_numbers_in_that_order_and_a_bad_file_writes_nothing(self) -> None:
        results = Results(self)
        waves_path = results.dir / "waves.txt"
        out = results.dir / "order.txt"
        waves_path.write_text(fanout.waves_text({1: 3, 2: 2, 3: 1, 4: 1}))
        self.assertEqual(fanout.main(["order", "--waves", str(waves_path), "--out", str(out)]), 0)
        self.assertEqual(out.read_text(), "3\n4\n2\n1\n")
        waves_path.write_text("1 4\n")
        out.unlink(missing_ok=True)
        self.assertEqual(fanout.main(["order", "--waves", str(waves_path), "--out", str(out)]), fanout.USAGE_ERROR)
        self.assertFalse(out.exists())


class WaveCommandTests(unittest.TestCase):
    def environment(self, **changes: str) -> dict[str, str]:
        values = {"HOSTS": "\n".join(LISTED) + "\n", "APPLY_HOSTS": "1 2 3 4", "JUMP_HOST": FIRST, "JUMP2_HOST": SECOND}
        values.update(changes)
        return values

    def run_cli(self, environment: dict[str, str], out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "waves", "--out", str(out), *extra],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, env={**os.environ, **environment},
        )

    def test_the_waves_are_written_beside_a_log_of_counts_that_holds_no_name(self) -> None:
        results = Results(self)
        out = results.dir / "waves.txt"
        proc = self.run_cli(self.environment(), out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["wave 1: 2 hosts", "wave 2: 1 host", "wave 3: 1 host"])
        self.assertEqual(out.read_text(), "1 3\n2 2\n3 1\n4 1\n")
        for name in ("gateway", "relay", "hop@", "deploy", "host-"):
            self.assertNotIn(name, (proc.stdout + proc.stderr).lower())

    def test_a_blank_line_of_the_hosts_is_not_a_place_as_the_step_counts_them(self) -> None:
        results = Results(self)
        out = results.dir / "waves.txt"
        hosts = "\ndeploy@host-three\n\ndeploy@GATEWAY-ONE.example\n\n"
        proc = self.run_cli(self.environment(HOSTS=hosts, APPLY_HOSTS="1 2", JUMP2_HOST=""), out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out.read_text(), "1 1\n2 3\n")

    def test_a_refusal_is_exit_two_writes_no_file_and_names_no_host(self) -> None:
        cases = {
            "a first hop that is set and unreadable": {"JUMP_HOST": "us er@gateway-secret.example"},
            "a second hop with no first": {"JUMP_HOST": ""},
            "a selected host that cannot be read": {"HOSTS": "deploy@gateway-secret one\n", "APPLY_HOSTS": "1"},
            "a place past the list": {"APPLY_HOSTS": "1 9"},
            "no selection": {"APPLY_HOSTS": ""},
            "places out of order": {"APPLY_HOSTS": "2 1"},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                results = Results(self)
                out = results.dir / "waves.txt"
                proc = self.run_cli(self.environment(**changes), out)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertFalse(out.exists())
                self.assertTrue(proc.stderr.startswith("::error::"), proc.stderr)
                self.assertNotIn("secret", proc.stdout + proc.stderr)
                self.assertNotIn("gateway", (proc.stdout + proc.stderr).lower())

    def test_the_report_with_waves_shows_every_host_with_its_wave_even_when_a_host_of_an_earlier_wave_failed(self) -> None:
        results = Results(self)
        results.host(1, seconds=5)
        results.host(2, seconds=5)
        results.host(3, code=1, text=FAILED_LINE, seconds=5)
        results.host(4, seconds=5)
        waves = {1: 3, 2: 2, 3: 1, 4: 1}
        out, summary = io.StringIO(), io.StringIO()
        code: int = fanout.report(results.dir, [1, 2, 3, 4], title="Apply", summary=summary, out=out, waves=waves)
        self.assertEqual(code, 1)
        rows = [line for line in summary.getvalue().splitlines() if line.startswith("| ") and not line.startswith(("| Host", "| ---"))]
        self.assertEqual([[cell.strip() for cell in row.strip("|").split("|")][4:] for row in rows], [
            ["ok", "", "3"], ["ok", "", "2"], ["failed", "apply: verdict failed, reason playbook-failed, exit 1.", "1"], ["ok", "", "1"],
        ])
        self.assertIn("| Host | Started (UTC) | Ended (UTC) | Seconds | Result | Detail | Wave |", summary.getvalue())
        record = json.loads((results.dir / "fanout.json").read_text())
        self.assertEqual({host["number"]: host["wave"] for host in record["hosts"]}, waves)
        self.assertEqual(record["failed"], [3])

    def test_without_waves_the_table_and_the_record_are_as_before(self) -> None:
        results = Results(self)
        results.host(1)
        _, _, summary, record = results.report([1])
        self.assertIn("| Host | Started (UTC) | Ended (UTC) | Seconds | Result | Detail |\n", summary)
        self.assertNotIn("Wave", summary)
        hosts = record["hosts"]
        assert isinstance(hosts, list)
        self.assertNotIn("wave", hosts[0])

    def test_the_command_reports_with_a_waves_file_and_refuses_one_it_cannot_read(self) -> None:
        results = Results(self)
        results.host(1)
        results.host(2)
        waves = results.dir / "waves.txt"
        waves.write_text("1 1\n2 3\n")
        proc = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "report", "--dir", str(results.dir), "--numbers", "1 2", "--waves", str(waves)],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("| Detail | Wave |", proc.stdout)
        (results.dir / "fanout.json").unlink()
        waves.write_text("1 1\nnonsense\n")
        proc = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "report", "--dir", str(results.dir), "--numbers", "1 2", "--waves", str(waves)],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(proc.returncode, 2)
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
            [sys.executable, str(Path(__file__)), "ReportTests", "CommandTests", "WaveTests", "WaveCommandTests"],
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


    def test_a_hop_put_in_the_first_wave_turns_the_tests_red_naming_the_ordering(self) -> None:
        log = self.red("            if address == first:\n                wave = 3", "            if address == first:\n                wave = 1")
        self.assertIn("test_the_hops_are_in_the_last_two_waves_and_every_other_host_is_in_the_first", log)
        self.assertIn("test_with_the_first_hop_alone_selected_it_is_in_the_last_wave_and_no_wave_two_is_made", log)

    def test_the_second_hop_put_in_the_first_wave_turns_the_tests_red_naming_the_ordering(self) -> None:
        log = self.red("if second is not None and address == second:\n                wave = 2", "if second is not None and address == second:\n                wave = 1")
        self.assertIn("test_with_the_second_hop_alone_selected_there_are_two_waves", log)

    def test_a_hop_that_cannot_be_read_taken_for_no_hop_turns_the_tests_red(self) -> None:
        log = self.red(
            '        raise WaveError("hop", name) from None',
            "        return None",
        )
        self.assertIn("test_a_hop_that_is_set_but_cannot_be_read_is_refused_never_taken_for_no_hop", log)

    def test_a_selected_host_that_cannot_be_read_left_in_the_first_wave_turns_the_tests_red(self) -> None:
        log = self.red(
            '                raise WaveError("host", number) from None',
            '                address = ""',
        )
        self.assertIn("test_a_selected_host_that_cannot_be_read_is_refused_while_a_hop_is_set_and_ignored_when_not_selected", log)

    def test_a_report_that_leaves_the_wave_out_turns_the_tests_red(self) -> None:
        log = self.red('            row += f" {waves.get(result.number, \'-\')} |"', "            pass")
        self.assertIn("test_the_report_with_waves_shows_every_host_with_its_wave_even_when_a_host_of_an_earlier_wave_failed", log)


if __name__ == "__main__":
    unittest.main()
