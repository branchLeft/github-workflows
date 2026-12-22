"""Tests of .github/actions/ssh-check-hosts/changed_tasks.py, the script alone.

The plan step is tested through it in test_ansible_gated_apply.py (ChangedTaskLogTests).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ACTION_DIR = REPO / ".github/actions/ssh-check-hosts"
SCRIPT = ACTION_DIR / "changed_tasks.py"
SHA = "a" * 40
HOSTNAME = ".".join(("alpha-host", "example", "test"))
ADDRESS = ".".join(("10", "9", "8", "7"))
STALL = 6.0

sys.path.insert(0, str(ACTION_DIR))
import changed_tasks as module  # noqa: E402


def output(*tasks: tuple[str, Sequence[str]]) -> str:
    """The output of a check-mode run: each task is a header and the result lines under it."""
    text = "PLAY [all] ****\n"
    for header, lines in tasks:
        text += f"TASK [{header}] ****\n" + "".join(f"{line}\n" for line in lines)
    return text + "PLAY RECAP ****\nlocalhost : ok=9 changed=1\n"


CHANGED = "changed: [localhost]"
OK = "ok: [localhost]"

MAIN_YML = """---
- name: Install the unattended upgrades package
  ansible.builtin.apt:
    name: unattended-upgrades
    state: present

- name: Write the config for {{ host_address }} on {{ host_name }}
  ansible.builtin.template:
    src: conf.j2
    dest: /etc/example.conf

- name: "Reload the unit"
  ansible.builtin.systemd:
    name: example
    state: reloaded
"""


class FakeSource:
    """The roles of a repository as {role: {file name: text}}, read as the real source is."""

    def __init__(self, roles: dict[str, dict[str, str]], broken: bool = False) -> None:
        self.roles = roles
        self.broken = broken
        self.read: list[str] = []

    def role_names(self) -> frozenset[str]:
        if self.broken:
            raise module.SourceError("broken")
        return frozenset(self.roles)

    def role_tasks(self, role: str) -> list[module.SourceTask]:
        self.read.append(role)
        found: list[module.SourceTask] = []
        for name, text in self.roles[role].items():
            found += module.source_names(f"ansible/roles/{role}/tasks/{name}", text)
        return found


def source(**roles: str) -> FakeSource:
    return FakeSource({role: {"main.yml": text} for role, text in roles.items()})


def rows(lines: Sequence[str]) -> list[str]:
    return [line for line in lines if ": changed task: " in line]


class NameTests(unittest.TestCase):
    def test_a_normal_change_names_the_role_the_task_and_where_the_source_holds_it(self) -> None:
        text = output(("host_baseline : Install the unattended upgrades package", [CHANGED]), ("host_baseline : Reload the unit", [OK]))
        out = module.report(text, "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(
            out,
            [
                "host 3: changed tasks: 1 task(s) with 1 changed result(s)",
                "host 3: changed task: role=host_baseline; task=[Install the unattended upgrades package];"
                " source=ansible/roles/host_baseline/tasks/main.yml:2; results=1",
            ],
        )

    def test_a_quoted_source_name_is_read_without_its_quotes(self) -> None:
        out = module.report(output(("host_baseline : Reload the unit", [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertIn("task=[Reload the unit]; source=ansible/roles/host_baseline/tasks/main.yml:12;", out[1])

    def test_a_rendered_name_holding_an_address_or_a_hostname_is_never_printed(self) -> None:
        header = f"host_baseline : Write the config for {ADDRESS} on {HOSTNAME}"
        out = module.report(output((header, [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        text = "\n".join(out)
        self.assertNotIn(ADDRESS, text)
        self.assertNotIn(HOSTNAME, text)
        # What is printed is the source's own text, each template written as dots.
        self.assertIn("task=[Write the config for ... on ...]; source=ansible/roles/host_baseline/tasks/main.yml:7;", text)

    def test_a_rendered_name_that_no_source_name_matches_is_not_printed_either(self) -> None:
        header = f"host_baseline : Copy the file for {HOSTNAME} at {ADDRESS}"
        out = module.report(output((header, [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role host_baseline; results=1"])
        self.assertNotIn(HOSTNAME, "\n".join(out))
        self.assertNotIn(ADDRESS, "\n".join(out))

    def test_a_loop_item_and_a_diff_line_are_never_printed(self) -> None:
        results = [
            f"changed: [localhost] => (item={HOSTNAME})",
            f"changed: [localhost] => (item={ADDRESS})",
            f'--- before: /etc/{HOSTNAME}.conf',
            f"+host = {ADDRESS}",
        ]
        out = module.report(output(("host_baseline : Install the unattended upgrades package", results)), "host 3", source(host_baseline=MAIN_YML))
        self.assertIn("results=2", out[1])
        for secret in (HOSTNAME, ADDRESS, "item=", "/etc/", "--- before"):
            self.assertNotIn(secret, "\n".join(out))

    def test_a_role_the_source_does_not_hold_is_not_named(self) -> None:
        out = module.report(output((f"{HOSTNAME} : Anything", [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in a role not found in the source; results=1"])
        self.assertNotIn(HOSTNAME, "\n".join(out))

    def test_a_role_a_playbook_names_by_path_is_named_by_its_directory(self) -> None:
        # Ansible keeps the path as written for a role given as "../roles/x" (a playbook in a sibling directory
        # does this), so the TASK header reads "../roles/host_baseline : Reload the unit".
        header = "../roles/host_baseline : Reload the unit"
        out = module.report(output((header, [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(
            out,
            [
                "host 3: changed tasks: 1 task(s) with 1 changed result(s)",
                "host 3: changed task: role=host_baseline; task=[Reload the unit]; source=ansible/roles/host_baseline/tasks/main.yml:12; results=1",
            ],
        )

    def test_a_path_role_the_source_does_not_hold_is_still_not_named(self) -> None:
        out = module.report(output(("../roles/missing_role : Reload the unit", [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in a role not found in the source; results=1"])

    def test_a_task_that_belongs_to_no_role_is_unnamed_and_its_name_is_not_printed(self) -> None:
        out = module.report(output((f"Refuse a run for {HOSTNAME}", [CHANGED])), "host 3", source(host_baseline=MAIN_YML))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task outside any role; results=1"])
        self.assertNotIn(HOSTNAME, "\n".join(out))

    def test_a_name_option_of_a_module_is_not_read_as_the_name_of_a_task(self) -> None:
        names = [task.name for task in module.source_names("main.yml", MAIN_YML)]
        self.assertEqual(
            names,
            ["Install the unattended upgrades package", "Write the config for {{ host_address }} on {{ host_name }}", "Reload the unit"],
        )

    def test_a_name_that_is_not_the_first_key_of_its_task_is_still_found(self) -> None:
        text = "- when: x\n  name: Second key\n  ansible.builtin.debug:\n    name: not a task\n"
        self.assertEqual([task.name for task in module.source_names("main.yml", text)], ["Second key"])

    def test_a_name_written_as_a_block_or_an_alias_is_not_a_candidate(self) -> None:
        text = "- name: >-\n    folded\n  x: 1\n- name: *anchor\n  y: 2\n- name: ''\n  z: 3\n"
        self.assertEqual(module.source_names("main.yml", text), [])

    def test_a_fixed_name_and_a_templated_name_that_both_fit_are_both_pointed_at_and_neither_is_chosen(self) -> None:
        files = {"main.yml": "- name: Install {{ pkg }}\n  a: 1\n", "other.yml": "- name: Install nginx\n  b: 2\n"}
        src = FakeSource({"web": files})
        out = module.report(output(("web : Install nginx", [CHANGED])), "host 3", src)
        self.assertEqual(
            rows(out),
            [
                "host 3: changed task: role=web; task=[one of 2 source names];"
                " source=ansible/roles/web/tasks/main.yml:1,ansible/roles/web/tasks/other.yml:1; results=1"
            ],
        )
        self.assertNotIn("Install nginx]", "\n".join(out))

    def test_the_same_fixed_name_written_in_two_files_is_still_one_certain_name(self) -> None:
        files = {"main.yml": "- name: Install nginx\n  a: 1\n", "other.yml": "- name: Install nginx\n  b: 2\n"}
        out = module.report(output(("web : Install nginx", [CHANGED])), "host 3", FakeSource({"web": files}))
        self.assertIn("task=[Install nginx]; source=ansible/roles/web/tasks/main.yml:1,ansible/roles/web/tasks/other.yml:1;", out[1])

    def test_a_rendered_name_over_the_limit_is_never_matched_and_the_row_names_the_role_alone(self) -> None:
        name = "Install " + "n" * module.NAME_LIMIT
        out = module.report(output((f"r : {name}", [CHANGED])), "host 3", source(r=f"- name: {name}\n  a: 1\n"))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_a_long_forged_header_against_a_name_of_several_templates_costs_little_time(self) -> None:
        text = "- name: Install {{ a }} for {{ b }} ok\n  a: 1\n- name: A {{ a }} B {{ b }} C {{ c }} D {{ d }} E {{ e }} F {{ f }} G\n  b: 2\n"
        for header in ("Install " + "x for " * 20_000, "A " + "B " * 60_000, "A B C D E F " * 200):
            with self.subTest(length=len(header)):
                began = time.monotonic()
                out = module.report(output((f"r : {header}", [CHANGED])), "host 3", source(r=text))
                self.assertLess(time.monotonic() - began, 2.0)
                self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_a_name_of_eight_templates_is_matched_in_one_pass_whatever_the_header(self) -> None:
        text = "- name: " + "".join(f"A {{{{ {letter} }}}} " for letter in "abcdefgh") + "Z\n  a: 1\n"
        header = "A " * 57
        began = time.monotonic()
        out = module.report(output((f"r : {header}", [CHANGED])), "host 3", source(r=text))
        self.assertLess(time.monotonic() - began, 1.0)
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_a_name_of_templates_matches_with_at_least_one_character_in_each_gap(self) -> None:
        text = "- name: Write {{ a }} and {{ b }} config\n  a: 1\n"
        for header, named in (
            ("Write x and y config", True),
            ("Write xx and yy config", True),
            ("Write  and y config", False),
            ("Write x and  config", False),
            ("Write x and y config!", False),
            ("Please Write x and y config", False),
            ("Write x and y and z config", True),
        ):
            with self.subTest(header=header):
                out = module.report(output((f"r : {header}", [CHANGED])), "host 3", source(r=text))
                self.assertEqual("task=[Write ... and ... config]" in out[1], named, out)

    def test_two_templates_side_by_side_need_two_characters(self) -> None:
        text = "- name: Move {{ a }}{{ b }} now\n  a: 1\n"
        for header, named in (("Move xy now", True), ("Move x now", False)):
            with self.subTest(header=header):
                out = module.report(output((f"r : {header}", [CHANGED])), "host 3", source(r=text))
                self.assertEqual("task=[Move ...... now]" in out[1], named, out)

    def test_a_templated_name_with_too_little_fixed_text_matches_nothing(self) -> None:
        text = "- name: '{{ item }}'\n  a: 1\n- name: 'x {{ y }}'\n  b: 2\n"
        out = module.report(output((f"r : {HOSTNAME}", [CHANGED])), "host 3", source(r=text))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_two_source_names_that_fit_are_both_pointed_at_and_neither_is_chosen(self) -> None:
        text = "- name: Write {{ a }} config\n  x: 1\n- name: Write the {{ b }} config\n  y: 2\n"
        out = module.report(output(("r : Write the main config", [CHANGED])), "host 3", source(r=text))
        self.assertIn("task=[one of 2 source names]; source=ansible/roles/r/tasks/main.yml:1,ansible/roles/r/tasks/main.yml:3;", out[1])

    def test_more_candidates_than_the_cap_gives_the_fixed_unnamed_row(self) -> None:
        text = "".join(f"- name: Write {{{{ v{n} }}}} config\n  x: 1\n" for n in range(module.MAX_CANDIDATES + 1))
        out = module.report(output(("r : Write the main config", [CHANGED])), "host 3", source(r=text))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_a_source_name_that_reads_as_a_secret_is_not_shown_but_its_place_is(self) -> None:
        text = "- name: Write password=hunter2hunter2 to the file\n  x: 1\n"
        out = module.report(output(("r : Write password=hunter2hunter2 to the file", [CHANGED])), "host 3", source(r=text))
        self.assertEqual(rows(out), ["host 3: changed task: role=r; task=[not shown]; source=ansible/roles/r/tasks/main.yml:1; results=1"])
        self.assertNotIn("hunter2", "\n".join(out))

    def test_characters_outside_the_safe_set_in_a_source_name_become_question_marks(self) -> None:
        text = "- name: 'Mind the <gap> [here] \"now\"'\n  x: 1\n"
        out = module.report(output(("r : Mind the <gap> [here] \"now\"", [CHANGED])), "host 3", source(r=text))
        self.assertIn("task=[Mind the ?gap? ?here? ?now?];", out[1])

    def test_a_task_changed_in_two_places_is_one_row_with_both_results(self) -> None:
        text = output(("r : Same task", [CHANGED]), ("r : Other task", [OK]), ("r : Same task", [CHANGED, CHANGED]))
        out = module.report(text, "host 3", source(r="- name: Same task\n  a: 1\n"))
        self.assertEqual(len(rows(out)), 1)
        self.assertIn("results=3", out[1])

    def test_a_result_outside_any_task_header_is_counted_and_never_named(self) -> None:
        text = "RUNNING HANDLER [r : Restart " + HOSTNAME + "] ****\n" + CHANGED + "\n"
        text += output(("r : Same task", [CHANGED]))
        out = module.report(text, "host 3", source(r="- name: Same task\n  a: 1\n"))
        self.assertIn("host 3: changed outside any TASK header (a handler or the play itself); results=1", out)
        self.assertNotIn(HOSTNAME, "\n".join(out))


class CapTests(unittest.TestCase):
    def many(self, count: int) -> tuple[str, FakeSource]:
        names = [f"Task number {n}" for n in range(count)]
        text = output(*[(f"r : {name}", [CHANGED]) for name in names])
        return text, source(r="".join(f"- name: {name}\n  a: 1\n" for name in names))

    def test_the_list_is_cut_at_the_cap_and_says_how_many_rows_are_not_listed(self) -> None:
        text, src = self.many(module.MAX_ROWS + 3)
        out = module.report(text, "host 3", src)
        self.assertEqual(len(rows(out)), module.MAX_ROWS)
        self.assertEqual(out[-1], "host 3: 3 more changed task row(s) not listed")
        self.assertEqual(out[0], f"host 3: changed tasks: {module.MAX_ROWS + 3} task(s) with {module.MAX_ROWS + 3} changed result(s)")

    def test_a_list_within_the_cap_says_nothing_of_a_cut(self) -> None:
        text, src = self.many(module.MAX_ROWS)
        self.assertFalse(any("not listed" in line for line in module.report(text, "host 3", src)))

    def test_at_most_five_roles_are_read_and_the_others_are_named_by_role_alone(self) -> None:
        roles = {f"role_{n}": f"- name: Do {n}\n  a: 1\n" for n in range(7)}
        text = output(*[(f"role_{n} : Do {n}", [CHANGED]) for n in range(7)])
        src = source(**roles)
        out = module.report(text, "host 3", src, max_rows=20)
        self.assertEqual(len(src.read), module.MAX_ROLES_READ)
        self.assertIn("host 3: changed task: unnamed task in role role_6; results=1", out)
        self.assertIn("host 3: changed task: role=role_0; task=[Do 0]; source=ansible/roles/role_0/tasks/main.yml:1; results=1", out)


class FailClosedTests(unittest.TestCase):
    def only_count(self, out: Sequence[str], count: int) -> None:
        self.assertEqual(list(out), [f"host 3: changed tasks: not read ({count} changed result(s) counted)"])

    def test_an_output_with_no_task_header_prints_the_count_only(self) -> None:
        text = f"{CHANGED}\n{CHANGED} => (item={HOSTNAME})\n"
        self.only_count(module.report(text, "host 3", source(r=MAIN_YML)), 2)

    def test_an_output_that_is_not_ansible_output_prints_the_count_only(self) -> None:
        for text in ("", "\x00\x01\x02 binary \xff\xfe\n", "TASK [broken header\nchanged: [x]\n", "just words\n"):
            with self.subTest(text=text):
                out = module.report(text, "host 3", source(r=MAIN_YML))
                self.assertEqual(len(out), 1)
                self.assertTrue(out[0].startswith("host 3: changed tasks: not read ("), out)

    def test_a_source_that_cannot_be_read_prints_the_count_only(self) -> None:
        text = output(("r : Same task", [CHANGED]))
        self.only_count(module.report(text, "host 3", FakeSource({"r": {}}, broken=True)), 1)

    def test_no_source_at_all_prints_the_count_only(self) -> None:
        self.only_count(module.report(output(("r : Same task", [CHANGED])), "host 3", None), 1)

    def test_a_source_that_fails_for_one_role_leaves_the_rest_of_the_row_unnamed(self) -> None:
        class Failing(FakeSource):
            def role_tasks(self, role: str) -> list[module.SourceTask]:
                raise module.SourceError("gh failed")

        out = module.report(output(("r : Same task", [CHANGED])), "host 3", Failing({"r": {}}))
        self.assertEqual(rows(out), ["host 3: changed task: unnamed task in role r; results=1"])

    def test_coloured_output_is_read_as_plain_output(self) -> None:
        text = "\x1b[0;35mTASK [r : Same task] ****\x1b[0m\n\x1b[0;33mchanged: [localhost]\x1b[0m\n"
        out = module.report(text, "host 3", source(r="- name: Same task\n  a: 1\n"))
        self.assertIn("task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=1", out[1])

    def test_an_output_with_no_changed_result_does_not_say_that_none_were_counted(self) -> None:
        for text in ("", "just words\n", output(("r : Same task", [OK]))):
            with self.subTest(text=text):
                out = module.report(text, "host 3", source(r="- name: Same task\n  a: 1\n"))
                self.assertEqual(out, ["host 3: changed tasks: not read (no changed result found in the output)"])

    def test_the_headline_counts_the_results_the_rows_name_and_not_the_ones_listed_apart(self) -> None:
        text = "RUNNING HANDLER [r : Restart] ****\n" + CHANGED + "\n" + CHANGED + "\n"
        text += output(("r : Same task", [CHANGED]))
        out = module.report(text, "host 3", source(r="- name: Same task\n  a: 1\n"))
        self.assertEqual(out[0], "host 3: changed tasks: 1 task(s) with 1 changed result(s)")
        self.assertIn("host 3: changed outside any TASK header (a handler or the play itself); results=2", out)

    def test_every_printed_line_is_made_of_the_safe_characters_only(self) -> None:
        out = module.report(output(("r : Same task", [CHANGED])), "host 3", source(r="- name: Same task\n  a: 1\n"))
        for line in out:
            self.assertIsNone(module.UNSAFE_LINE.search(line), line)


class TimeBoundTests(unittest.TestCase):
    """The whole run is bounded in time, and a run that passes its bound prints the count and exits zero."""

    def run_main(self, src: FakeSource, *args: str) -> tuple[int, str, float]:
        directory = Path(tempfile.mkdtemp(prefix="changed-tasks-bound-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(directory)], check=False)
        target = directory / "cleaned"
        target.write_text(output(("r : Same task", [CHANGED, CHANGED])))
        printed = io.StringIO()
        began = time.monotonic()
        with contextlib.redirect_stdout(printed):
            code = module.main([str(target), "--label", "host 3", *args], source=src)
        return code, printed.getvalue(), time.monotonic() - began

    def test_the_bound_is_thirty_seconds_at_most_whatever_is_asked(self) -> None:
        self.assertEqual(module.RUN_SECONDS, 30.0)
        self.assertEqual(module.bound_seconds(99_999.0), module.RUN_SECONDS)
        self.assertEqual(module.bound_seconds(5.0), 5.0)
        self.assertGreater(module.bound_seconds(0.0), 0.0)
        self.assertGreater(module.bound_seconds(-4.0), 0.0)

    def test_a_reading_that_sleeps_past_the_bound_gives_the_count_line_and_exit_zero(self) -> None:
        # The stall ends by itself after STALL seconds, so that a missing bound fails this test and does not hang it.
        class Sleeping(FakeSource):
            def role_tasks(self, role: str) -> list[module.SourceTask]:
                end = time.monotonic() + STALL
                while time.monotonic() < end:
                    time.sleep(0.01)
                return []

        code, printed, took = self.run_main(Sleeping({"r": {}}), "--max-seconds", "0.3")
        self.assertEqual(code, 0)
        self.assertEqual(printed, "host 3: changed tasks: not read (2 changed result(s) counted)\n")
        self.assertLess(took, STALL - 1.0)

    def test_a_reading_that_computes_past_the_bound_gives_the_count_line_and_exit_zero(self) -> None:
        class Busy(FakeSource):
            def role_tasks(self, role: str) -> list[module.SourceTask]:
                end = time.monotonic() + STALL
                while time.monotonic() < end:
                    sum(range(10_000))
                return []

        code, printed, took = self.run_main(Busy({"r": {}}), "--max-seconds", "0.3")
        self.assertEqual(code, 0)
        self.assertEqual(printed, "host 3: changed tasks: not read (2 changed result(s) counted)\n")
        self.assertLess(took, STALL - 1.0)

    def test_the_timer_is_off_again_when_the_run_ends_in_time_and_when_it_does_not(self) -> None:
        self.run_main(source(r="- name: Same task\n  a: 1\n"), "--max-seconds", "5")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0.0)

        class Sleeping(FakeSource):
            def role_tasks(self, role: str) -> list[module.SourceTask]:
                end = time.monotonic() + 1.0
                while time.monotonic() < end:
                    time.sleep(0.01)
                return []

        self.run_main(Sleeping({"r": {}}), "--max-seconds", "0.2")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0.0)

    def test_a_run_inside_the_bound_is_not_cut(self) -> None:
        code, printed, _ = self.run_main(source(r="- name: Same task\n  a: 1\n"), "--max-seconds", "5")
        self.assertEqual(code, 0)
        self.assertIn("task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=2", printed)


class GhSourceTests(unittest.TestCase):
    """The source read through the contents API, with the API replaced by a function."""

    def make(self, files: dict[str, str], listings: dict[str, list[dict[str, str]]], fail: str = "") -> tuple[module.GhSource, list[list[str]]]:
        calls: list[list[str]] = []

        def gh(args: Sequence[str]) -> bytes:
            calls.append(list(args))
            path = next(a for a in args if a.startswith("repos/")).split("/contents/", 1)[1]
            if fail and fail in path:
                raise module.GhError("gh failed")
            if "-H" in args:
                return files[path].encode()
            return json.dumps(listings[path]).encode()

        return module.GhSource(gh, "org/repo", SHA, "ansible/roles"), calls

    def test_the_roles_and_their_task_names_are_read_at_the_commit_and_nothing_else_is_asked(self) -> None:
        files = {"ansible/roles/r/tasks/main.yml": "- name: Same task\n  a: 1\n", "ansible/roles/r/tasks/notes.txt": "x"}
        listings = {
            "ansible/roles": [{"name": "r", "type": "dir"}, {"name": "README.md", "type": "file"}],
            "ansible/roles/r/tasks": [{"name": "main.yml", "type": "file"}, {"name": "notes.txt", "type": "file"}],
        }
        src, calls = self.make(files, listings)
        out = module.report(output(("r : Same task", [CHANGED])), "host 3", src)
        self.assertIn("task=[Same task]; source=ansible/roles/r/tasks/main.yml:1;", out[1])
        for call in calls:
            self.assertEqual(call[:3], ["api", "-X", "GET"], call)
            self.assertIn(f"ref={SHA}", call)
        self.assertEqual(len(calls), 3)

    def test_a_failed_listing_of_the_roles_gives_the_count_only(self) -> None:
        src, _ = self.make({}, {}, fail="ansible/roles")
        out = module.report(output(("r : Same task", [CHANGED])), "host 3", src)
        self.assertEqual(out, ["host 3: changed tasks: not read (1 changed result(s) counted)"])

    def test_a_listing_that_is_not_a_list_of_entries_gives_the_count_only(self) -> None:
        def gh(args: Sequence[str]) -> bytes:
            return b'{"message": "Not Found"}'

        src = module.GhSource(gh, "org/repo", SHA, "ansible/roles")
        out = module.report(output(("r : Same task", [CHANGED])), "host 3", src)
        self.assertEqual(out, ["host 3: changed tasks: not read (1 changed result(s) counted)"])

    def test_the_time_given_to_the_reading_is_a_bound(self) -> None:
        clock = iter([0.0, module.BUDGET_SECONDS + 1.0, module.BUDGET_SECONDS + 2.0])
        src = module.GhSource(lambda args: b"[]", "org/repo", SHA, "ansible/roles", lambda: next(clock))
        with self.assertRaises(module.SourceError):
            src.role_names()

    def test_names_that_are_not_of_the_shapes_the_action_passes_make_no_source(self) -> None:
        for repo, sha, directory in (
            ("not a repo", SHA, "ansible/roles"),
            ("org/repo", "abc", "ansible/roles"),
            ("org/repo", SHA, "../roles"),
            ("org/repo", SHA, "/etc"),
            ("org/repo", SHA, "a/../b"),
            ("org/repo", SHA, ""),
            ("org/repo", SHA, "a b"),
        ):
            with self.subTest(repo=repo, sha=sha, directory=directory):
                self.assertIsNone(module.make_source(lambda args: b"[]", repo, sha, directory))
        self.assertIsNotNone(module.make_source(lambda args: b"[]", "org/repo", SHA, "ansible/roles"))


class CommandTests(unittest.TestCase):
    """The script as the action runs it: a file, arguments, a gh on PATH, and a standard output."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="changed-tasks-test-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.dir)], check=False)
        self.files = self.dir / "files"
        self.files.mkdir()
        self.bin = self.dir / "bin"
        self.bin.mkdir()

    def stub_gh(self, body: str) -> None:
        target = self.bin / "gh"
        target.write_text("#!/usr/bin/env bash\n" + body)
        target.chmod(target.stat().st_mode | stat.S_IEXEC)

    def serve(self) -> None:
        (self.files / "ansible").mkdir(parents=True)
        (self.files / "ansible/roles/r/tasks").mkdir(parents=True)
        (self.files / "ansible/roles.json").write_text('[{"name": "r", "type": "dir"}]')
        (self.files / "ansible/roles/r/tasks.json").write_text('[{"name": "main.yml", "type": "file"}]')
        (self.files / "ansible/roles/r/tasks/main.yml").write_text("- name: Same task\n  a: 1\n")
        self.stub_gh(
            'for a in "$@"; do case "$a" in repos/*) path="${a#*/contents/}";; esac; done\n'
            'case " $* " in *vnd.github.raw*) cat "$FILES/$path";; *) cat "$FILES/$path.json";; esac\n'
        )

    def run_script(self, text: str, *args: str) -> subprocess.CompletedProcess[str]:
        target = self.dir / "cleaned"
        target.write_bytes(text.encode("latin-1"))
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FILES": str(self.files), "HOME": str(self.dir)}
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(target), "--label", "host 3", *args],
            capture_output=True, text=True, check=False, env=env, cwd=self.dir,
        )

    def test_the_script_names_the_changed_task_through_gh_and_exits_zero(self) -> None:
        self.serve()
        done = self.run_script(output(("r : Same task", [CHANGED])), "--repo", "org/repo", "--sha", SHA, "--roles-dir", "ansible/roles")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            done.stdout.splitlines()[1],
            "host 3: changed task: role=r; task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=1",
        )

    def test_a_checkout_of_the_commit_names_the_task_and_no_gh_is_called(self) -> None:
        tasks = self.dir / "src/ansible/roles/r/tasks"
        tasks.mkdir(parents=True)
        (tasks / "main.yml").write_text("- name: Same task\n  a: 1\n")
        self.stub_gh("echo called >> \"$FILES/gh.called\"; exit 1\n")
        done = self.run_script(output(("r : Same task", [CHANGED])), "--source-root", str(self.dir / "src"), "--roles-dir", "ansible/roles")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            done.stdout.splitlines()[1],
            "host 3: changed task: role=r; task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=1",
        )
        self.assertFalse((self.files / "gh.called").exists())

    def test_a_checkout_with_a_roles_directory_that_escapes_it_names_nothing(self) -> None:
        done = self.run_script(output(("r : Same task", [CHANGED])), "--source-root", str(self.dir / "src"), "--roles-dir", "../roles")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("changed task:", done.stdout)

    def test_a_gh_that_fails_leaves_the_count_and_exit_zero(self) -> None:
        self.stub_gh("echo boom >&2\nexit 1\n")
        done = self.run_script(output(("r : Same task", [CHANGED])), "--repo", "org/repo", "--sha", SHA, "--roles-dir", "ansible/roles")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "host 3: changed tasks: not read (1 changed result(s) counted)\n")

    def test_a_gh_that_never_answers_is_cut_at_the_bound_and_leaves_the_count_and_exit_zero(self) -> None:
        self.stub_gh("exec sleep 60\n")
        began = time.monotonic()
        done = self.run_script(
            output(("r : Same task", [CHANGED])), "--repo", "org/repo", "--sha", SHA, "--roles-dir", "ansible/roles", "--max-seconds", "0.5"
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "host 3: changed tasks: not read (1 changed result(s) counted)\n")
        self.assertLess(time.monotonic() - began, 30.0)

    def test_a_missing_gh_leaves_the_count_and_exit_zero(self) -> None:
        env = {"PATH": str(self.dir / "nowhere")}
        target = self.dir / "cleaned"
        target.write_text(output(("r : Same task", [CHANGED])))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), str(target), "--label", "host 3", "--repo", "org/repo", "--sha", SHA, "--roles-dir", "ansible/roles"],
            capture_output=True, text=True, check=False, env=env, cwd=self.dir,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "host 3: changed tasks: not read (1 changed result(s) counted)\n")

    def test_arguments_of_the_wrong_shape_leave_the_count_and_ask_nothing(self) -> None:
        self.serve()
        self.stub_gh('echo called >> "$FILES/calls"\nexit 1\n')
        done = self.run_script(output(("r : Same task", [CHANGED])), "--repo", "org/repo", "--sha", "abc", "--roles-dir", "../x")
        self.assertEqual(done.stdout, "host 3: changed tasks: not read (1 changed result(s) counted)\n")
        self.assertFalse((self.files / "calls").exists())

    def test_a_label_that_is_not_a_host_label_is_replaced_by_a_fixed_word(self) -> None:
        self.serve()
        target = self.dir / "cleaned"
        target.write_text(output(("r : Same task", [CHANGED])))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), str(target), "--label", f"{HOSTNAME} 3"], capture_output=True, text=True, check=False, cwd=self.dir,
        )
        self.assertEqual(done.stdout, "host: changed tasks: not read (1 changed result(s) counted)\n")

    def test_a_file_that_cannot_be_read_prints_nothing(self) -> None:
        done = subprocess.run([sys.executable, str(SCRIPT), str(self.dir / "nowhere")], capture_output=True, text=True, check=False, cwd=self.dir)
        self.assertEqual(done.returncode, module.USAGE_ERROR)
        self.assertEqual(done.stdout, "")

    def test_a_failure_inside_the_report_still_prints_the_count_and_exits_zero(self) -> None:
        original = module.report

        def broken(text: str, label: str, source: object, max_rows: int = 10) -> list[str]:
            raise RuntimeError("boom")

        module.report = broken  # type: ignore[assignment]
        self.addCleanup(setattr, module, "report", original)
        target = self.dir / "cleaned"
        target.write_text(output(("r : Same task", [CHANGED, CHANGED])))
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = module.main([str(target), "--label", "host 3"])
        self.assertEqual(code, 0)
        self.assertEqual(printed.getvalue(), "host 3: changed tasks: not read (2 changed result(s) counted)\n")


if __name__ == "__main__":
    unittest.main()
