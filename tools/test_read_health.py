"""Tests of the optional health field on the host trigger's reply line, at every place that reads it.

A reply line may end with ` health=green|red|known-red count=N`. Without the field every reader does what it did
before; with it, green and known-red are applied, red is "applied and unhealthy" with its own exit status, and any
other form is refused as a malformed reply is. The readers are the apply job (both routes), the plan and drift check
(the ssh-check-hosts action, both routes) and the step sender. tools/sabotage.py breaks each control and requires a
test here to go red (sabotage_proof/cases/read_health.py). Narrative: test_read_health.comments.md.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any

import test_ansible_gated_apply as gated
import test_ansible_gated_step as gstep

REPO = Path(__file__).resolve().parent.parent
FANOUT_SCRIPT = REPO / ".github/actions/ssh-check-hosts/host_fanout.py"
UNHEALTHY_EXIT = 12
# The text a malformed field carries must never reach a log: this marker is put in each one and looked for.
MARKER = "EVIL-HOST-TEXT-7731"


def load_fanout() -> ModuleType:
    spec = importlib.util.spec_from_file_location("host_fanout_for_health", FANOUT_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["host_fanout_for_health"] = module
    spec.loader.exec_module(module)
    return module


fanout = load_fanout()


def with_health(line: str, word: str, count: str = "0") -> str:
    """The reply line with the field added at its end."""
    return line.rstrip("\n") + f" health={word} count={count}\n"


def bash_matches(pattern: str, line: str) -> bool:
    """Whether bash's `[[ line =~ pattern ]]` accepts the line, as the readers' own tests do."""
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", '[[ $1 =~ $2 ]]', "_", line, pattern],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


APPLY_STEP = gated.find_step_named("apply", "Apply on each host")
SEND_STEP = gstep.step_named("send", "Send the step")
APPLY_TEXT: str = APPLY_STEP["run"]
ACTION_TEXT: str = gated.action_step("report")["run"]
STEP_TEXT: str = SEND_STEP["run"]
SHA = gated.SHA
PLAYBOOK = "ansible/playbooks/host.yml"


def line_for(prefix: str, mode: str, changed: str, tail: str = "") -> str:
    return f"{prefix} verdict=applied exit=10 reason=ok mode={mode} commit={SHA} playbook={PLAYBOOK} changed={changed}{tail}"


# Each reader's pattern, found in its own text, with a line that the pattern accepted before the field existed.
READERS: dict[str, tuple[str, str, bool]] = {
    "the apply job, pulled host": (gated.assignment(APPLY_TEXT, "re")[0], line_for("pull-trigger", "apply", "2"), True),
    "the apply job, pushed host": (gated.assignment(APPLY_TEXT, "push_re")[0], line_for("push-receiver", "apply", "2"), True),
    "the check action, pulled host": (gated.assignment(ACTION_TEXT, "re")[0], line_for("pull-trigger", "check", "2"), True),
    "the check action, pushed host": (gated.assignment(ACTION_TEXT, "push_re")[0], line_for("push-receiver", "check", "2"), True),
    "the step sender": (gated.assignment(STEP_TEXT, "re")[0], line_for("pull-trigger", "step", "2", " step=migrate"), False),
}
FLOOR = " floor=" + "c" * 40

GOOD_FIELDS = [
    " health=green count=0",
    " health=red count=3",
    " health=known-red count=12",
    " health=green count=999999",
    " health=red count=007",
]
BAD_FIELDS = [
    " health=healthy count=1",
    " health=GREEN count=1",
    " health=known_red count=1",
    " health=knownred count=1",
    " health= count=1",
    " health=green",
    " health=red",
    " count=1",
    " health=green count=",
    " health=green count=x",
    " health=green count=-1",
    " health=green count=1.5",
    " health=green count=1234567",
    " health=green count=1 health=green count=1",
    " health=green count=1 count=1",
    " health=green health=red count=1",
    " health=green count=1 extra",
    " health=green  count=1",
    " count=1 health=green",
    " health=green,count=1",
    " health=green count=1 ",
    "health=green count=1",
    f" health=green count=1 {MARKER}",
    f" health={MARKER} count=1",
]


class ReplyPatternTests(unittest.TestCase):
    """Fixture lines against each reader's own pattern: as before without the field, exact with it."""

    def test_a_line_without_the_field_matches_every_reader_as_it_did(self) -> None:
        for name, (pattern, line, _) in READERS.items():
            with self.subTest(reader=name):
                self.assertTrue(bash_matches(pattern, line), line)

    def test_a_line_with_each_good_field_matches_every_reader(self) -> None:
        for name, (pattern, line, _) in READERS.items():
            for field in GOOD_FIELDS:
                with self.subTest(reader=name, field=field):
                    self.assertTrue(bash_matches(pattern, line + field), line + field)

    def test_the_floor_and_the_field_may_both_end_a_line_in_that_order_where_a_floor_is_read(self) -> None:
        for name, (pattern, line, has_floor) in READERS.items():
            with self.subTest(reader=name):
                self.assertEqual(bash_matches(pattern, line + FLOOR + GOOD_FIELDS[0]), has_floor)
                self.assertFalse(bash_matches(pattern, line + GOOD_FIELDS[0] + FLOOR))

    def test_any_other_form_of_the_field_matches_no_reader(self) -> None:
        for name, (pattern, line, _) in READERS.items():
            for field in BAD_FIELDS:
                with self.subTest(reader=name, field=field):
                    self.assertFalse(bash_matches(pattern, line + field), line + field)

    def test_the_pushed_host_pattern_is_the_same_text_in_the_action_and_in_the_apply_job(self) -> None:
        self.assertEqual(READERS["the apply job, pushed host"][0], READERS["the check action, pushed host"][0])

    def test_the_four_patterns_read_the_field_with_one_spelling(self) -> None:
        spelling = "( health=(green|red|known-red) count=([0-9]{1,6}))?$"
        for name, (pattern, _, _) in READERS.items():
            with self.subTest(reader=name):
                self.assertTrue(pattern.endswith(spelling), pattern)

    def test_the_exit_status_of_an_unhealthy_host_is_the_same_everywhere_it_is_named(self) -> None:
        self.assertEqual(fanout.UNHEALTHY_EXIT, UNHEALTHY_EXIT)
        self.assertEqual(APPLY_TEXT.count(f"exit {UNHEALTHY_EXIT}\n"), 3, "the handler, and the step's own end in a serial and in a waved run")
        self.assertEqual(STEP_TEXT.count(f"exit {UNHEALTHY_EXIT}\n"), 1)
        self.assertEqual(len(re.findall(r"unhealthy\(\) \{\n\s+echo \"::error::\$1\"\n\s+exit 12\n", APPLY_TEXT)), 1)


def apply_env(**changes: str) -> dict[str, str]:
    return gated.apply_env(**changes)


class ApplyHealthTests(unittest.TestCase):
    """The apply job on a pulled host."""

    def apply(self, sandbox: gated.Sandbox, **changes: str) -> Any:
        return sandbox.run(APPLY_STEP, apply_env(**changes), gated.shared_actions_workspace(sandbox))

    def host(self, sandbox: gated.Sandbox, dest: str, name: str, first: str, second: str = "") -> None:
        sandbox.host(dest, 10, gated.with_playbook(first, name), second=(0, gated.with_playbook(second or gated.UNCHANGED, name), ""))

    def test_a_reply_without_the_field_gives_the_same_verdict_exit_outputs_and_summary_as_before(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", gated.APPLIED)
        self.host(sandbox, gated.HOST_TWO, "bravo", gated.APPLIED)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "alpha bravo")
        self.assertEqual(result.summary.count("Host 1: applied, then a second run that changed nothing.\n"), 1)
        self.assertIn("Host 2: applied, then a second run that changed nothing.\n", result.summary)
        self.assertIn("Applied commit", result.log)
        self.assertNotIn("health", (result.log + result.summary).lower())

    def test_green_and_known_red_are_applied_and_the_summary_shows_the_word_and_the_count_only(self) -> None:
        for word, count in (("green", "0"), ("known-red", "4")):
            with self.subTest(word=word):
                sandbox = gated.Sandbox(self)
                self.host(sandbox, gated.HOST_ONE, "alpha", with_health(gated.APPLIED, word, count))
                result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["applied_hosts"], "alpha")
                self.assertIn(f"Host 1: applied (health {word}, count {count}), then a second run that changed nothing.\n", result.summary)

    def test_the_field_on_the_second_run_is_read_too_and_green_there_is_applied(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", gated.APPLIED, with_health(gated.UNCHANGED, "green", "1"))
        result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 1: applied (health green, count 1), then a second run that changed nothing.\n", result.summary)

    def test_red_is_applied_and_unhealthy_with_its_own_exit_status_and_the_host_is_not_settled(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", with_health(gated.APPLIED, "red", "3"))
        self.host(sandbox, gated.HOST_TWO, "bravo", gated.APPLIED)
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertIn("Host 1, apply: applied and unhealthy (health red, count 3).", result.log)
        self.assertNotIn("Applied commit", result.log)
        self.assertEqual(result.outputs["applied_hosts"], "")
        self.assertEqual(sandbox.calls(gated.HOST_ONE), 1, "no second run is asked of a red host")
        self.assertEqual(sandbox.calls(gated.HOST_TWO), 0, "a red host stops the hosts after it, as a failed one does")
        self.assertIn("unhealthy", result.summary)
        self.assertNotIn("then a second run that changed nothing", result.summary)

    def test_red_on_the_second_run_is_just_as_unhealthy(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", with_health(gated.APPLIED, "green"), with_health(gated.UNCHANGED, "red", "2"))
        result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertIn("Host 1, the second run, which must change nothing: applied and unhealthy (health red, count 2).", result.log)
        self.assertEqual(result.outputs["applied_hosts"], "")

    def test_a_red_host_is_never_named_settled_by_the_gate_job(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", with_health(gated.APPLIED, "red", "1"))
        self.host(sandbox, gated.HOST_TWO, "bravo", with_health(gated.APPLIED, "green"))
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        settle = gated.Sandbox(self).run(
            gated.find_step("checks", "settle"),
            gated.settle_env(CLEAN_HOSTS="alpha bravo", APPLY_NAMES="alpha bravo", APPLIED_HOSTS=result.outputs["applied_hosts"], APPLY="failure"),
        )
        self.assertEqual(settle.outputs["settled_hosts"], "bravo", settle.log)

    def test_a_refused_verdict_with_the_field_is_the_same_failure_as_without_it(self) -> None:
        for field in ("", " health=green count=0", " health=red count=9"):
            with self.subTest(field=field):
                sandbox = gated.Sandbox(self)
                line = gated.summary_line("failed", 30, "apply", "@SHA@", "-", "playbook-failed").rstrip("\n") + field + "\n"
                sandbox.host(gated.HOST_ONE, 30, line)
                result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
                self.assertEqual(result.code, 1, result.log)
                self.assertIn("Host 1, apply: verdict failed, reason playbook-failed, exit 30", result.log)
                self.assertNotIn("unhealthy", result.log)

    def test_a_malformed_field_is_refused_as_a_malformed_reply_and_none_of_its_text_is_printed(self) -> None:
        for field in BAD_FIELDS:
            with self.subTest(field=field):
                sandbox = gated.Sandbox(self)
                sandbox.host(gated.HOST_ONE, 10, gated.APPLIED.rstrip("\n") + field + "\n", second=(0, gated.UNCHANGED, ""))
                result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
                self.assertEqual(result.code, 1, result.log)
                self.assertIn("Host 1, apply: the host did not answer with one summary line (exit 10).", result.log)
                self.assertNotIn(MARKER, result.log + result.summary + json.dumps(result.outputs))
                self.assertEqual(result.outputs["applied_hosts"], "")

    def test_a_second_line_after_a_good_field_is_still_refused(self) -> None:
        sandbox = gated.Sandbox(self)
        sandbox.host(gated.HOST_ONE, 10, with_health(gated.APPLIED, "green") + with_health(gated.APPLIED, "green"))
        result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
        self.assertEqual(result.code, 1, result.log)
        self.assertIn("did not answer with one summary line", result.log)

    def test_the_text_a_host_sends_is_never_printed_beyond_the_fixed_words_and_the_number(self) -> None:
        sandbox = gated.Sandbox(self)
        self.host(sandbox, gated.HOST_ONE, "alpha", with_health(gated.APPLIED, "red", "000042"))
        result = self.apply(sandbox, HOSTS=f"{gated.HOST_ONE}\n")
        self.assertIn("(health red, count 000042)", result.log)
        self.assertNotIn(gated.HOST_ONE, result.log + result.summary)


class WaveHealthTests(unittest.TestCase):
    """With the hosts in waves, a red host stops the waves after it. Host 1 is the first hop (wave 3), 2 the second hop
    (wave 2), 3 and 4 neither (wave 1)."""

    NAMES = {gated.HOP_HOSTS[0]: "charlie", gated.HOP_HOSTS[1]: "bravo", gated.HOP_HOSTS[2]: "alpha", gated.HOP_HOSTS[3]: "delta"}

    def sandbox(
        self,
        red: tuple[str, ...] = (),
        failing: tuple[str, ...] = (),
        word: str = "red",
        failing_field: str = "",
        second_field: str = "",
    ) -> gated.Sandbox:
        """`failing` hosts fail their first ask; `failing_field` is the field such a reply carries. A host in `red` answers
        its first ask applied with the word; a host in `second_field`'s place answers its second run with it."""
        sandbox = gated.Sandbox(self)
        for host, name in self.NAMES.items():
            if host in failing:
                failed = gated.summary_line("failed", 30, "apply", "@SHA@", "-", "playbook-failed").rstrip("\n") + failing_field + "\n"
                sandbox.host(host, 30, gated.with_playbook(failed, name))
                continue
            first = with_health(gated.APPLIED, word, "2") if host in red else with_health(gated.APPLIED, "green")
            sandbox.host(host, 10, gated.with_playbook(first, name), second=(0, gated.with_playbook(gated.UNCHANGED, name), ""))
        return sandbox

    def second_run_red(self, host: str, field: str = " health=red count=2") -> gated.Sandbox:
        """Every host settles but `host`, whose second run answers exit 10 applied, with the field."""
        sandbox = gated.Sandbox(self)
        for dest, name in self.NAMES.items():
            first = with_health(gated.APPLIED, "green")
            if dest == host:
                second = (10, gated.with_playbook(gated.APPLIED.rstrip("\n") + field + "\n", name), "")
            else:
                second = (0, gated.with_playbook(gated.UNCHANGED, name), "")
            sandbox.host(dest, 10, gated.with_playbook(first, name), second=second)
        return sandbox

    def wrapped(self, sandbox: gated.Sandbox, command: str, action: str) -> dict[str, str]:
        """A workspace whose copy of the fan-out script runs `action` (Python lines) in place of `command` and is the real
        script for every other command; every other file of the actions directory is the real file."""
        real = gated.REPO / ".github" / "actions" / "ssh-check-hosts"
        actions = sandbox.dir / "wrapped-workspace" / ".gw" / ".github" / "actions" / "ssh-check-hosts"
        actions.mkdir(parents=True)
        for item in real.iterdir():
            if item.name != "host_fanout.py":
                (actions / item.name).symlink_to(item)
        body = "".join(f"    {line}\n" for line in action.splitlines())
        source = f"import runpy\nimport sys\n\nif sys.argv[1:2] == [{command!r}]:\n{body}runpy.run_path({str(real / 'host_fanout.py')!r}, run_name=\"__main__\")\n"
        (actions / "host_fanout.py").write_text(source)
        return {"GITHUB_WORKSPACE": str(sandbox.dir / "wrapped-workspace")}

    def apply(self, sandbox: gated.Sandbox, **changes: str) -> Any:
        values = gated.hop_values(APPLY_NAMES="alpha bravo charlie delta", **changes)
        return sandbox.run(APPLY_STEP, apply_env(**values), gated.shared_actions_workspace(sandbox))

    def test_every_host_green_in_three_waves_is_green_as_before(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.log.count(" has ended."), 3)
        self.assertEqual(result.outputs["applied_hosts"], "alpha bravo charlie delta")

    def test_red_in_wave_one_starts_neither_later_wave_and_the_same_wave_still_ends(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[2],))
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 1, 2])
        self.assertEqual(result.outputs["applied_hosts"], "delta")
        self.assertEqual(result.log.count(" has ended."), 1)
        for number in (1, 2):
            self.assertIn("not started", gated.table_row(result.summary, number)[5])
        self.assertIn("unhealthy", gated.table_row(result.summary, 3)[4])
        self.assertIn("Host(s) 3 ended applied and unhealthy", result.log)
        self.assertNotIn(MARKER, result.log)

    def test_red_in_wave_two_starts_no_third_wave(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[1],))
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 1, 2, 2])
        self.assertEqual(result.outputs["applied_hosts"], "alpha delta")
        self.assertIn("not started", gated.table_row(result.summary, 1)[5])

    def test_red_in_the_last_wave_has_nothing_to_stop_and_is_still_red_and_not_settled(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[0],))
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [1, 2, 2, 2])
        self.assertEqual(result.outputs["applied_hosts"], "alpha bravo delta")

    def test_known_red_does_not_stop_a_wave(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[2],), word="known-red")
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [2, 2, 2, 2])

    def test_an_ordinary_failure_still_does_not_stop_a_later_wave_and_keeps_exit_one(self) -> None:
        sandbox = self.sandbox(failing=(gated.HOP_HOSTS[2],))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 1, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [2, 2, 1, 2])
        self.assertIn("host(s) failed their apply", result.log)

    def test_red_beside_a_failure_names_both_and_ends_with_the_unhealthy_status(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[2],), failing=(gated.HOP_HOSTS[3],))
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 1, 1])
        self.assertIn("Failed: host(s) 1, 2, 3, 4.", result.summary)

    def test_a_refused_first_ask_that_said_red_still_stops_every_later_wave(self) -> None:
        sandbox = self.sandbox(failing=(gated.HOP_HOSTS[2],), failing_field=" health=red count=2")
        result = self.apply(sandbox)
        self.assertEqual(result.code, 1, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 1, 2])
        self.assertEqual(result.outputs["applied_hosts"], "delta")
        self.assertEqual(result.log.count(" has ended."), 1)
        self.assertIn("A host answered health red, so no later wave was started", result.log)
        self.assertNotIn("other planned hosts were still applied", result.log)
        for number in (1, 2):
            self.assertIn("not started", gated.table_row(result.summary, number)[5])

    def test_a_second_run_that_said_red_is_refused_with_exit_one_and_still_stops_every_later_wave(self) -> None:
        sandbox = self.second_run_red(gated.HOP_HOSTS[2])
        result = self.apply(sandbox)
        self.assertEqual(result.code, 1, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 2, 2])
        self.assertEqual(result.outputs["applied_hosts"], "delta")
        self.assertNotIn("host-one", result.outputs["applied_hosts"])

    def test_a_second_run_that_said_red_in_the_second_wave_stops_the_third(self) -> None:
        sandbox = self.second_run_red(gated.HOP_HOSTS[1])
        result = self.apply(sandbox)
        self.assertEqual(result.code, 1, result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 2, 2, 2])
        self.assertEqual(result.outputs["applied_hosts"], "alpha delta")

    def test_a_field_that_is_not_well_formed_stops_nothing(self) -> None:
        for field in (" health=reddish count=2", " health=red", " health=red count=x", " health=red count=2 extra"):
            with self.subTest(field=field):
                sandbox = self.sandbox(failing=(gated.HOP_HOSTS[2],), failing_field=field)
                result = self.apply(sandbox)
                self.assertEqual(result.code, 1, result.log)
                self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [2, 2, 1, 2])
                self.assertNotIn("no later wave was started", result.log)

    def test_a_hold_that_fails_ends_the_step_and_no_later_wave_is_asked(self) -> None:
        sandbox = self.sandbox(red=(gated.HOP_HOSTS[2],))
        extra = self.wrapped(sandbox, "hold", "sys.exit(2)")
        values = gated.hop_values(APPLY_NAMES="alpha bravo charlie delta")
        result = sandbox.run(APPLY_STEP, apply_env(**values), extra)
        self.assertEqual(result.code, 1, result.log)
        self.assertIn("The hosts of wave 2 could not be held.", result.log)
        self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 1, 2])

    def test_a_result_check_that_does_not_answer_yes_or_no_ends_the_step_and_no_later_wave_is_asked(self) -> None:
        crashes = {
            "exit one with no word": "sys.exit(1)",
            "exit zero with no word": "sys.exit(0)",
            "exit two with no word": "sys.exit(2)",
            "a word of its own": 'print("unhealthy=maybe")\nsys.exit(0)',
            "no with a bad status": 'print("unhealthy=no")\nsys.exit(1)',
        }
        for name, action in crashes.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                extra = self.wrapped(sandbox, "unhealthy", action)
                values = gated.hop_values(APPLY_NAMES="alpha bravo charlie delta")
                result = sandbox.run(APPLY_STEP, apply_env(**values), extra)
                self.assertEqual(result.code, 1, result.log)
                self.assertIn("The results of the hosts of wave 1 could not be read.", result.log)
                self.assertEqual([sandbox.calls(h) for h in gated.HOP_HOSTS], [0, 0, 2, 2])


class PushApplyHealthTests(unittest.TestCase):
    """The apply job on a pushed host, which answers as the push receiver."""

    def setUp(self) -> None:
        self.ws = gated.Workspace(self)

    def apply(self, sandbox: gated.Sandbox) -> Any:
        values = {
            "SHA": self.ws.head,
            "PUSH_HOSTS": f"{gated.HOST_TWO}\n",
            "PUSH_PLAYBOOK": gated.PUSH_PLAYBOOK,
            "JUMP_HOST": gated.JUMP_HOST,
            "JUMP_KEY": gated.JUMP_KEY,
        }
        return sandbox.run(APPLY_STEP, apply_env(**values), self.ws.extra())

    def pushed(self, first: str, second: str = gated.PUSH_UNCHANGED) -> gated.Sandbox:
        sandbox = gated.push_sandbox(self)
        sandbox.host(gated.HOST_ONE, 10, gated.APPLIED, second=(0, gated.UNCHANGED, ""))
        sandbox.host(gated.HOST_TWO, 10, first, second=(0, second, ""))
        return sandbox

    def test_a_pushed_host_without_the_field_is_read_as_before(self) -> None:
        result = self.apply(self.pushed(gated.PUSH_APPLIED))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 2: applied, then a second run that changed nothing.\n", result.summary)

    def test_a_pushed_host_that_is_green_or_known_red_is_applied(self) -> None:
        for word in ("green", "known-red"):
            with self.subTest(word=word):
                result = self.apply(self.pushed(with_health(gated.PUSH_APPLIED, word, "5")))
                self.assertEqual(result.code, 0, result.log)
                self.assertIn(f"Host 2: applied (health {word}, count 5), then a second run that changed nothing.\n", result.summary)

    def test_a_pushed_host_that_is_red_is_unhealthy_and_gets_no_second_run(self) -> None:
        sandbox = self.pushed(with_health(gated.PUSH_APPLIED, "red", "5"))
        result = self.apply(sandbox)
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertIn("Host 2, apply: applied and unhealthy (health red, count 5).", result.log)
        self.assertEqual(sandbox.calls(gated.HOST_TWO), 1)

    def test_a_pushed_host_with_a_malformed_field_is_refused(self) -> None:
        for field in (" health=healthy count=1", " health=green", f" health=green count=1 {MARKER}"):
            with self.subTest(field=field):
                result = self.apply(self.pushed(gated.PUSH_APPLIED.rstrip("\n") + field + "\n"))
                self.assertEqual(result.code, 1, result.log)
                self.assertIn("did not answer with one summary line", result.log)
                self.assertNotIn(MARKER, result.log + result.summary)

    def test_a_check_mode_line_from_a_pushed_host_is_still_no_answer_to_an_apply(self) -> None:
        result = self.apply(self.pushed(with_health(gated.push_line("applied", 10, "check", "@SHA@", 2), "green")))
        self.assertEqual(result.code, 1, result.log)


class CheckHealthTests(unittest.TestCase):
    """The plan and the drift check, which read check-mode replies through the action: a reply that carries the field is refused."""

    NOTE = "the check answer carried a health field, which only an apply answer may carry"

    def plan(self, answers: dict[str, tuple[int, str, str]], **report: str) -> tuple[gated.Sandbox, Any]:
        sandbox = gated.Sandbox(self)
        for dest, (code, out, err) in answers.items():
            sandbox.host(dest, code, out, err)
        checked = sandbox.run(gated.action_step("check"), gated.check_env(HOSTS="".join(f"{d}\n" for d in answers)))
        self.assertEqual(checked.code, 0, checked.log)
        return sandbox, sandbox.run(gated.action_step("report"), gated.report_env(**report))

    def test_replies_without_the_field_are_judged_as_before(self) -> None:
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                _, result = self.plan({gated.HOST_ONE: (0, gated.CLEAN, ""), gated.HOST_TWO: (11, gated.WOULD_CHANGE, "--- a\n+++ b\n")}, FAIL_ON_CHANGES=fail_on_changes)
                self.assertEqual(result.code, 0 if fail_on_changes == "false" else 1, result.log)
                self.assertEqual(result.outputs["has_changes"], "true")
                self.assertNotIn(self.NOTE, result.log + result.summary)

    def test_a_clean_or_changing_check_reply_that_carries_the_field_is_refused_in_a_plan_and_in_a_drift_check(self) -> None:
        for fail_on_changes in ("false", "true"):
            for name, line, code in (("clean", gated.CLEAN, 0), ("changing", gated.WOULD_CHANGE, 11)):
                for word in ("green", "red", "known-red"):
                    with self.subTest(fail_on_changes=fail_on_changes, reply=name, word=word):
                        _, result = self.plan({gated.HOST_ONE: (0, gated.CLEAN, ""), gated.HOST_TWO: (code, with_health(line, word, "1"), "")}, FAIL_ON_CHANGES=fail_on_changes)
                        self.assertNotEqual(result.code, 0, result.log)
                        self.assertIn(self.NOTE, result.log + result.summary)
                        self.assertIn("kind=no-answer", result.log)
                        self.assertNotIn("health=", result.log + result.summary)

    def test_a_malformed_field_in_a_check_reply_is_refused_as_a_malformed_reply_with_none_of_its_text(self) -> None:
        for field in (" health=healthy count=1", " health=green", f" health={MARKER} count=1"):
            with self.subTest(field=field):
                _, result = self.plan({gated.HOST_ONE: (0, gated.CLEAN.rstrip("\n") + field + "\n", "")})
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("the host did not answer with one summary line (exit 0)", result.log + result.summary)
                self.assertNotIn(self.NOTE, result.log + result.summary)
                self.assertNotIn(MARKER, result.log + result.summary)

    def test_a_clean_host_beside_a_refused_one_still_counts_and_the_plan_fails(self) -> None:
        _, result = self.plan({gated.HOST_ONE: (0, gated.CLEAN, ""), gated.HOST_TWO: (0, with_health(gated.CLEAN, "green"), "")})
        self.assertNotEqual(result.code, 0, result.log)
        self.assertTrue(result.summary.splitlines()[0].startswith("Plan failed:"), result.summary)


class PushCheckHealthTests(unittest.TestCase):
    """The same refusal for a pushed host's check reply."""

    def setUp(self) -> None:
        self.ws = gated.Workspace(self)

    def run_plan(self, pushed: str) -> tuple[Any, Any]:
        sandbox = gated.push_sandbox(self)
        sandbox.host(gated.HOST_ONE, 0, gated.CLEAN, "")
        sandbox.host(gated.HOST_TWO, 0, pushed, "")
        values = {"SHA": self.ws.head, "PUSH_HOSTS": f"{gated.HOST_TWO}\n", "PUSH_PLAYBOOK": gated.PUSH_PLAYBOOK, "JUMP_HOST": gated.JUMP_HOST, "JUMP_KEY": gated.JUMP_KEY}
        checked = sandbox.run(gated.action_step("check"), gated.check_env(**values), self.ws.extra())
        self.assertEqual(checked.code, 0, checked.log)
        report = sandbox.run(gated.action_step("report"), gated.report_env(SHA=self.ws.head, JUMP_HOST=gated.JUMP_HOST), self.ws.extra())
        return checked, report

    def test_a_pushed_check_reply_without_the_field_is_clean_as_before(self) -> None:
        _, report = self.run_plan(gated.PUSH_CLEAN)
        self.assertEqual(report.code, 0, report.log)

    def test_a_pushed_check_reply_that_carries_the_field_is_refused(self) -> None:
        for word in ("green", "red", "known-red"):
            with self.subTest(word=word):
                _, report = self.run_plan(with_health(gated.PUSH_CLEAN, word, "2"))
                self.assertNotEqual(report.code, 0, report.log)
                self.assertIn(CheckHealthTests.NOTE, report.log + report.summary)


class StepHealthTests(unittest.TestCase):
    """The step sender: one host, an apply and a second run."""

    def send(self, *answers: tuple[int, str, str]) -> tuple[Any, gstep.Sandbox]:
        sandbox = gstep.Sandbox(self)
        sandbox.answers(*answers)
        return sandbox.run(SEND_STEP), sandbox

    def line(self, verdict: str, code: int, tail: str = "", changed: int | str = 3) -> str:
        return gstep.host_line(verdict, code, changed=changed).rstrip("\n") + tail + "\n"

    def test_a_reply_without_the_field_gives_the_summary_as_before(self) -> None:
        result, _ = self.send((10, gstep.APPLIED, ""), (0, gstep.UNCHANGED, ""))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn(f"Step {gstep.STEP} at commit {gstep.SHA}: applied with 3 change(s), then a second run that changed nothing.\n", result.summary)
        self.assertNotIn("Health", result.summary + result.log)

    def test_green_and_known_red_are_applied_and_the_summary_shows_the_word_and_the_count(self) -> None:
        for word in ("green", "known-red"):
            with self.subTest(word=word):
                result, _ = self.send((10, self.line("applied", 10, f" health={word} count=2"), ""), (0, gstep.UNCHANGED, ""))
                self.assertEqual(result.code, 0, result.log)
                self.assertIn("then a second run that changed nothing. Health: " + f"{word}, count 2.\n", result.summary)

    def test_red_is_applied_and_unhealthy_with_its_own_exit_status_and_no_second_run(self) -> None:
        result, sandbox = self.send((10, self.line("applied", 10, " health=red count=6"), ""), (0, gstep.UNCHANGED, ""))
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertIn("The step: applied and unhealthy (health red, count 6).", result.log)
        self.assertEqual(len(sandbox.ssh_calls()), 1)
        self.assertNotIn("then a second run", result.summary)

    def test_red_on_the_second_run_is_unhealthy_too(self) -> None:
        result, _ = self.send((10, gstep.APPLIED, ""), (0, self.line("unchanged", 0, " health=red count=1", changed=0), ""))
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertIn("The second run, which must change nothing: applied and unhealthy (health red, count 1).", result.log)

    def test_the_key_is_removed_when_the_step_ends_unhealthy(self) -> None:
        result, sandbox = self.send((10, self.line("applied", 10, " health=red count=1"), ""))
        self.assertEqual(result.code, UNHEALTHY_EXIT, result.log)
        self.assertFalse((sandbox.temp / "ansible-step" / "id").exists())

    def test_a_malformed_field_is_refused_as_a_malformed_reply_and_none_of_its_text_is_printed(self) -> None:
        fields = (" health=healthy count=1", " health=red", " count=1", " health=green count=", " health=red count=x", f" health=red count=1 {MARKER}", f" health={MARKER} count=1")
        for field in fields:
            with self.subTest(field=field):
                result, _ = self.send((10, self.line("applied", 10, field), ""), (0, gstep.UNCHANGED, ""))
                self.assertEqual(result.code, 1, result.log)
                self.assertIn("the host did not answer with one step summary line (exit 10)", result.log)
                self.assertNotIn(MARKER, result.log + result.summary)

    def test_a_refused_verdict_with_the_field_is_the_same_failure_as_without_it(self) -> None:
        for field in ("", " health=red count=3"):
            with self.subTest(field=field):
                result, _ = self.send((20, gstep.host_line("refused", 20, changed="-", reason="confirm-mismatch").rstrip("\n") + field + "\n", ""))
                self.assertEqual(result.code, 1, result.log)
                self.assertNotIn("unhealthy", result.log)


class FanoutHealthTests(unittest.TestCase):
    """host_fanout.py: how an unhealthy host is reported, how it is found, and how the waves after it are held."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="read-health-fanout-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def host(self, number: int, code: int, text: str = "") -> None:
        stem = f"{number:05d}"
        (self.dir / f"{stem}.fanout.log").write_text(text)
        (self.dir / f"{stem}.fanout.exit").write_text(f"{code}\n")

    def run_main(self, *args: str) -> int:
        code: int = fanout.main(list(args))
        return code

    def answer(self, *args: str) -> tuple[int, str]:
        """The status and the standard output of a command."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(*args)
        return code, out.getvalue()

    def test_an_unhealthy_exit_is_its_own_result_and_never_ok(self) -> None:
        self.host(1, 0)
        self.host(2, UNHEALTHY_EXIT, "::error::Host 2, apply: applied and unhealthy (health red, count 3).\n")
        results, _ = fanout.collect(self.dir, [1, 2], serial=False)
        self.assertEqual([r.status for r in results], ["ok", "unhealthy"])
        self.assertEqual(fanout.verdict([1, 2], results), [2])
        self.assertIn("applied and unhealthy (health red, count 3)", results[1].detail)

    def test_the_record_and_the_table_name_the_unhealthy_host(self) -> None:
        self.host(1, UNHEALTHY_EXIT, "::error::Host 1, apply: applied and unhealthy (health red, count 3).\n")
        code, _, summary, record = _report(self.dir, [1])
        self.assertEqual(code, 1)
        self.assertIn("| unhealthy |", summary)
        self.assertEqual(record["failed"], [1])
        self.assertEqual(record["hosts"][0]["status"], "unhealthy")  # type: ignore[index]

    def test_the_unhealthy_command_answers_yes_only_when_a_host_ended_with_that_status(self) -> None:
        self.host(1, 0)
        self.host(2, 1)
        self.host(3, 124)
        self.assertEqual(self.answer("unhealthy", "--dir", str(self.dir)), (0, "unhealthy=no\n"))
        self.host(4, UNHEALTHY_EXIT)
        self.assertEqual(self.answer("unhealthy", "--dir", str(self.dir)), (0, "unhealthy=yes\n"))

    def test_the_unhealthy_command_answers_yes_for_a_refused_reply_that_said_red(self) -> None:
        self.host(1, 1)
        (self.dir / "00001.fanout.red").write_text("")
        self.assertEqual(self.answer("unhealthy", "--dir", str(self.dir)), (0, "unhealthy=yes\n"))

    def test_the_unhealthy_command_with_no_result_says_no_in_words_a_crash_cannot_print(self) -> None:
        self.assertEqual(self.answer("unhealthy", "--dir", str(self.dir)), (0, "unhealthy=no\n"))

    def test_the_unhealthy_command_refuses_no_directory_and_a_missing_one_with_no_answer(self) -> None:
        with self.assertRaises(SystemExit):
            fanout.main(["unhealthy"])
        self.assertEqual(self.answer("unhealthy", "--dir", str(self.dir / "absent")), (fanout.USAGE_ERROR, ""))

    def test_the_hold_command_writes_a_failed_result_for_each_host_of_the_wave_and_no_other(self) -> None:
        waves = self.dir / "waves.txt"
        waves.write_text("1 3\n2 2\n3 1\n4 1\n")
        self.assertEqual(self.run_main("hold", "--dir", str(self.dir), "--waves", str(waves), "--wave", "3"), 0)
        self.assertEqual((self.dir / "00001.fanout.exit").read_text().strip(), "1")
        self.assertIn("::error::Host 1, not started:", (self.dir / "00001.fanout.log").read_text())
        for number in (2, 3, 4):
            self.assertFalse((self.dir / f"{number:05d}.fanout.exit").exists(), number)

    def test_a_held_host_is_reported_failed_with_its_reason_never_missing(self) -> None:
        waves = self.dir / "waves.txt"
        waves.write_text("1 2\n")
        self.run_main("hold", "--dir", str(self.dir), "--waves", str(waves), "--wave", "2")
        results, _ = fanout.collect(self.dir, [1], serial=False)
        self.assertEqual(results[0].status, "failed")
        self.assertTrue(results[0].detail.startswith("not started: a host of an earlier wave answered health red"), results[0].detail)

    def test_the_hold_command_refuses_a_wave_that_is_not_one_to_three_and_an_unreadable_file(self) -> None:
        waves = self.dir / "waves.txt"
        waves.write_text("1 2\n")
        self.assertEqual(self.run_main("hold", "--dir", str(self.dir), "--waves", str(waves), "--wave", "4"), fanout.USAGE_ERROR)
        self.assertEqual(self.run_main("hold", "--dir", str(self.dir), "--waves", str(self.dir / "absent"), "--wave", "2"), fanout.USAGE_ERROR)
        self.assertFalse((self.dir / "00001.fanout.exit").exists())


def _report(directory: Path, numbers: list[int]) -> tuple[int, str, str, dict[str, object]]:
    out, summary = io.StringIO(), io.StringIO()
    code: int = fanout.report(directory, numbers, title="Apply", summary=summary, out=out)
    return code, out.getvalue(), summary.getvalue(), json.loads((directory / "fanout.json").read_text())


if __name__ == "__main__":
    unittest.main()
