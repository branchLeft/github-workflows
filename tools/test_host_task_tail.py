"""Tests of .github/actions/ssh-check-hosts/host_task_tail.py, the script alone.

The apply job runs it inside ask() on a failed host's standard error. The job's own path is tested
through it in test_ansible_gated_apply.py (ApplyTests), and the sabotage cases in tools/sabotage_proof.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / ".github/actions/ssh-check-hosts/host_task_tail.py"
NAMED = "Show the last lines the deploy wrapper printed, with anything secret-shaped withheld"
ROLE = "../roles/control_plane"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("host_task_tail", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["host_task_tail"] = module
    spec.loader.exec_module(module)
    return module


MODULE = load()


def header(name: str) -> str:
    """A TASK header as Ansible writes it: column 0, the name in brackets, then `*` padding."""
    return f"TASK [{name}] {'*' * 20}"


def fixture(*blocks: tuple[str, list[str]]) -> str:
    """A standard error: each block is a TASK header with the lines the task printed after it."""
    lines: list[str] = []
    for name, body in blocks:
        lines.append(header(name))
        lines.extend(body)
    lines.append("PLAY RECAP *********************************************************")
    lines.append("host : ok=3 changed=0 failed=1")
    return "\n".join(lines) + "\n"


def run(log_text: str, task: str = NAMED, max_lines: int = 20) -> tuple[int, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "host.err.00003"
        path.write_text(log_text)
        out = io.StringIO()
        with redirect_stdout(out):
            code = MODULE.main(["--log", str(path), "--task", task, "--max-lines", str(max_lines)])
        return code, out.getvalue().splitlines()


class NamedTaskPrints(unittest.TestCase):
    def test_the_named_task_block_prints(self) -> None:
        log = fixture(
            (f"{ROLE} : Start the stack through the deploy wrapper", ["fatal: [h]: FAILED!"]),
            (f"{ROLE} : {NAMED}", ["ok: [h] =>", "    msg:", "    - wrapper line one", "    - wrapper line two"]),
        )
        code, out = run(log)
        self.assertEqual(code, 0)
        self.assertEqual(out, ["ok: [h] =>", "msg:", "- wrapper line one", "- wrapper line two"])

    def test_a_header_with_no_role_prefix_matches(self) -> None:
        log = fixture((NAMED, ["ok: [h] => msg: wrapper only line"]))
        self.assertEqual(run(log)[1], ["ok: [h] => msg: wrapper only line"])

    def test_the_block_stops_at_the_play_recap(self) -> None:
        log = fixture((f"{ROLE} : {NAMED}", ["ok: [h] => msg: last"]))
        self.assertEqual(run(log)[1], ["ok: [h] => msg: last"])


class OtherTasksNeverPrint(unittest.TestCase):
    def test_another_tasks_block_with_a_marker_line_never_prints(self) -> None:
        log = fixture(
            (f"{ROLE} : Read the environment file", ["ok: [h] => msg: NOPRINT-MARKER-7731"]),
            (f"{ROLE} : {NAMED}", ["ok: [h] => msg: the wrapper's own line"]),
            (f"{ROLE} : Write the file", ["changed: [h] => msg: NOPRINT-MARKER-7732"]),
        )
        code, out = run(log)
        self.assertEqual(code, 0)
        self.assertEqual(out, ["ok: [h] => msg: the wrapper's own line"])
        self.assertFalse(any("NOPRINT" in line for line in out))

    def test_a_task_whose_name_only_contains_the_named_one_does_not_match(self) -> None:
        log = fixture((f"{ROLE} : {NAMED} and more", ["ok: [h] => msg: not this one"]))
        self.assertEqual(run(log), (0, []))

    def test_a_block_is_not_joined_to_the_block_before_it(self) -> None:
        log = fixture((f"{ROLE} : Another task", ["ok: [h] => msg: earlier"]), (f"{ROLE} : {NAMED}", []))
        self.assertEqual(run(log), (0, []))

    def test_an_indented_copy_of_the_named_header_opens_no_block(self) -> None:
        log = fixture(
            (f"{ROLE} : Read the file", ["ok: [h] => msg: a", f"    {header(f'{ROLE} : {NAMED}')}", "ok: [h] => msg: b"]),
        )
        self.assertEqual(run(log), (0, []))

    def test_a_named_header_without_the_star_padding_opens_no_block(self) -> None:
        log = fixture((f"{ROLE} : Read the file", [f"TASK [{ROLE} : {NAMED}]", "ok: [h] => msg: spoof"]))
        self.assertEqual(run(log), (0, []))

    def test_a_named_header_inside_another_block_is_read_as_a_header(self) -> None:
        # Ansible writes a header at column 0 only between tasks. A copy written by a task's own output
        # is indistinguishable here, so the job's secret scan of the whole file is what gates the call.
        log = fixture((f"{ROLE} : Read the file", [header(f"{ROLE} : {NAMED}"), "ok: [h] => msg: after"]))
        self.assertEqual(run(log)[1], ["ok: [h] => msg: after"])


class CleanLines(unittest.TestCase):
    def test_a_line_with_leading_space_then_add_mask_cannot_be_a_command(self) -> None:
        log = fixture((f"{ROLE} : {NAMED}", [" ::add-mask::abc", "    ::set-env name=x::y"]))
        self.assertEqual(run(log)[1], ["?::add-mask::abc", "?::set-env name=x::y"])

    def test_every_printed_line_is_free_of_a_leading_double_colon_or_runner_marker(self) -> None:
        body = ["::error::x", "::stop-commands::t", "##[group]fake", "\t::notice::y", "  ok"]
        for line in run(fixture((f"{ROLE} : {NAMED}", body)))[1]:
            stripped = line.lstrip()
            self.assertFalse(stripped.startswith("::"), line)
            self.assertFalse(stripped.startswith("##["), line)

    def test_ansi_sequences_are_removed(self) -> None:
        body = ["\x1b[31mred text\x1b[0m", "\x1b]0;title\x07plain", "\x1b[1;32mbold\x1b[0m end"]
        self.assertEqual(run(fixture((f"{ROLE} : {NAMED}", body)))[1], ["red text", "plain", "bold end"])

    def test_a_control_character_is_removed(self) -> None:
        self.assertEqual(run(fixture((f"{ROLE} : {NAMED}", ["ok\x07\x08 here"])))[1], ["ok here"])

    def test_a_very_long_line_is_cut(self) -> None:
        out = run(fixture((f"{ROLE} : {NAMED}", ["x" * 5000])))[1]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0], "x" * MODULE.MAX_LINE + MODULE.CUT)


class Cap(unittest.TestCase):
    def test_at_most_twenty_lines_print(self) -> None:
        body = [f"    - wrapper line {n}" for n in range(1, 31)]
        code, out = run(fixture((f"{ROLE} : {NAMED}", body)))
        self.assertEqual(code, 0)
        self.assertEqual(len(out), 20)
        self.assertEqual(out[0], "- wrapper line 1")
        self.assertEqual(out[-1], "- wrapper line 20")

    def test_the_cap_is_a_limit_not_a_floor(self) -> None:
        body = [f"    - line {n}" for n in range(1, 6)]
        self.assertEqual(len(run(fixture((f"{ROLE} : {NAMED}", body)))[1]), 5)


class Missing(unittest.TestCase):
    def test_no_such_task_prints_nothing_and_succeeds(self) -> None:
        self.assertEqual(run(fixture((f"{ROLE} : Something else", ["ok: [h]"]))), (0, []))

    def test_a_missing_file_prints_nothing_and_succeeds(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = MODULE.main(["--log", "/nonexistent/host.err.00009", "--task", NAMED])
        self.assertEqual((code, out.getvalue()), (0, ""))


if __name__ == "__main__":
    unittest.main()
