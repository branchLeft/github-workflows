"""Tests of .github/actions/ssh-check-hosts/host_task_tail.py, the script alone.

The apply job calls it for a failed host, on the host's own log, and prints what it writes inside a group.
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


def fixture(*blocks: tuple[str, list[str]]) -> str:
    """A host log: each block is a TASK header with the lines the task printed after it."""
    lines: list[str] = []
    for name, body in blocks:
        lines.append(f"TASK [{name}] {'*' * 20}")
        lines.extend(body)
    lines.append("PLAY RECAP *********************************************************")
    lines.append("host : ok=3 changed=0 failed=1")
    return "\n".join(lines) + "\n"


def run(log_text: str, task: str = NAMED, max_lines: int = 20) -> tuple[int, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "00003.fanout.log"
        path.write_text(log_text)
        out = io.StringIO()
        with redirect_stdout(out):
            code = MODULE.main(["--log", str(path), "--task", task, "--max-lines", str(max_lines)])
        return code, out.getvalue().splitlines()


class NamedTaskPrints(unittest.TestCase):
    def test_the_named_task_block_prints(self) -> None:
        log = fixture(
            (f"{ROLE} : Start the stack through the deploy wrapper", ["fatal: [h]: FAILED!"]),
            (f"{ROLE} : {NAMED}", ["ok: [h] => ", "    msg:", "    - wrapper line one", "    - wrapper line two"]),
        )
        code, out = run(log)
        self.assertEqual(code, 0)
        self.assertEqual(out, ["ok: [h] => ", "    msg:", "    - wrapper line one", "    - wrapper line two"])

    def test_a_header_with_no_role_prefix_matches(self) -> None:
        log = fixture((NAMED, ["ok: [h] => msg: wrapper only line"]))
        self.assertEqual(run(log)[1], ["ok: [h] => msg: wrapper only line"])


class OtherTasksNeverPrint(unittest.TestCase):
    def test_another_tasks_block_with_a_secret_shaped_line_never_prints(self) -> None:
        log = fixture(
            (f"{ROLE} : Read the environment file", ["ok: [h] => FAKE_SECRET=sk-live-0123456789abcdef"]),
            (f"{ROLE} : {NAMED}", ["ok: [h] => msg: the wrapper's own line"]),
            (f"{ROLE} : Write the secret file", ["changed: [h] => token=FAKE_SECRET_VALUE"]),
        )
        code, out = run(log)
        self.assertEqual(code, 0)
        self.assertEqual(out, ["ok: [h] => msg: the wrapper's own line"])
        self.assertFalse(any("FAKE_SECRET" in line for line in out))

    def test_a_task_whose_name_only_contains_the_named_one_does_not_match(self) -> None:
        log = fixture((f"{ROLE} : {NAMED} and more", ["ok: [h] => msg: not this one"]))
        self.assertEqual(run(log), (0, []))

    def test_a_block_is_not_joined_to_the_block_before_it(self) -> None:
        log = fixture(
            (f"{ROLE} : Another task", ["ok: [h] => msg: earlier"]),
            (f"{ROLE} : {NAMED}", []),
        )
        self.assertEqual(run(log), (0, []))

    def test_the_block_stops_at_the_play_recap(self) -> None:
        log = fixture((f"{ROLE} : {NAMED}", ["ok: [h] => msg: last"]))
        self.assertEqual(run(log)[1], ["ok: [h] => msg: last"])


class NoWorkflowCommands(unittest.TestCase):
    def test_a_line_starting_with_double_colons_is_not_printed_as_a_command(self) -> None:
        log = fixture((f"{ROLE} : {NAMED}", ["::set-output name=x::y", "    ::add-mask::abc"]))
        out = run(log)[1]
        self.assertEqual(out, [" ::set-output name=x::y", "     ::add-mask::abc"])


class Cap(unittest.TestCase):
    def test_at_most_twenty_lines_print(self) -> None:
        body = [f"    - wrapper line {n}" for n in range(1, 31)]
        code, out = run(fixture((f"{ROLE} : {NAMED}", body)))
        self.assertEqual(code, 0)
        self.assertEqual(len(out), 20)
        self.assertEqual(out[0], "    - wrapper line 1")
        self.assertEqual(out[-1], "    - wrapper line 20")

    def test_the_cap_is_the_default_and_is_a_limit_not_a_floor(self) -> None:
        body = [f"    - line {n}" for n in range(1, 6)]
        self.assertEqual(len(run(fixture((f"{ROLE} : {NAMED}", body)))[1]), 5)


class Missing(unittest.TestCase):
    def test_no_such_task_prints_nothing_and_succeeds(self) -> None:
        self.assertEqual(run(fixture((f"{ROLE} : Something else", ["ok: [h]"]))), (0, []))

    def test_a_missing_log_prints_nothing_and_succeeds(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = MODULE.main(["--log", "/nonexistent/00009.fanout.log", "--task", NAMED])
        self.assertEqual((code, out.getvalue()), (0, ""))


if __name__ == "__main__":
    unittest.main()
