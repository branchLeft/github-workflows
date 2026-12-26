"""Tests of .github/actions/ssh-check-hosts/host_select.py, the script alone.

The plan step and the apply job are tested through it in test_ansible_gated_apply.py.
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
SCRIPT = REPO / ".github/actions/ssh-check-hosts/host_select.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("host_select", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["host_select"] = module
    spec.loader.exec_module(module)
    return module


MODULE = load()

ROWS = "1 clean ansible/playbooks/alpha.yml\n2 clean ansible/playbooks/bravo.yml\n3 changes ansible/playbooks/charlie.yml\n4 failed ansible/playbooks/delta.yml\n5 clean ansible/playbooks/echo.yaml\n"


def rows() -> list[object]:
    parsed = MODULE.parse_rows(ROWS)
    assert parsed is not None
    return list(parsed)


class NameTests(unittest.TestCase):
    def test_a_playbook_path_stands_for_the_host_named_by_its_last_part(self) -> None:
        for playbook, name in (
            ("ansible/playbooks/alpha.yml", "alpha"),
            ("ansible/playbooks/db_1-x.yaml", "db_1-x"),
            ("alpha.yml", "alpha"),
            ("alpha", "alpha"),
            ("a/b/c/delta.yml", "delta"),
        ):
            with self.subTest(playbook=playbook):
                self.assertEqual(MODULE.name_of_playbook(playbook), name)

    def test_a_playbook_that_is_no_host_name_stands_for_no_host(self) -> None:
        for playbook in ("-", "", "ansible/playbooks/Edge1.yml", "ansible/playbooks/.yml", "ansible/playbooks/-edge.yml", "x" * 33 + ".yml", "ansible/playbooks/a.b.yml", "ansible/playbooks/"):
            with self.subTest(playbook=playbook):
                self.assertIsNone(MODULE.name_of_playbook(playbook))

    def test_a_list_of_names_is_one_line_of_valid_names_sorted_and_without_repeats(self) -> None:
        self.assertEqual(MODULE.parse_names(""), ())
        self.assertEqual(MODULE.parse_names("  "), ())
        self.assertEqual(MODULE.parse_names("bravo alpha  bravo"), ("alpha", "bravo"))
        self.assertEqual(len(MODULE.parse_names(" ".join(f"h{n}" for n in range(64)))), 64)

    def test_a_list_that_is_not_names_is_refused(self) -> None:
        for text in ("Alpha", "a/b", "a@b", "*", "a" * 33, "alpha\nbravo", "alpha\rbravo", "-a", " ".join(f"h{n}" for n in range(65)), "alpha;id"):
            with self.subTest(text=text[:20]):
                self.assertIsNone(MODULE.parse_names(text))


class RowTests(unittest.TestCase):
    def test_the_rows_of_the_plan_are_read_with_their_names(self) -> None:
        parsed = MODULE.parse_rows(ROWS)
        assert parsed is not None
        self.assertEqual([(r.number, r.verdict, r.name) for r in parsed],
                         [(1, "clean", "alpha"), (2, "clean", "bravo"), (3, "changes", "charlie"), (4, "failed", "delta"), (5, "clean", "echo")])

    def test_a_file_with_a_line_that_is_not_a_row_is_no_file_of_rows(self) -> None:
        for text in ("1 clean\n", "0 clean a.yml\n", "1 CLEAN a.yml\n", "1 clean a.yml extra\n", "x clean a.yml\n", "1 clean a.yml\n\n", "1 unknown a.yml\n", "1  clean a.yml\n"):
            with self.subTest(text=text):
                self.assertIsNone(MODULE.parse_rows(text))

    def test_an_empty_file_has_no_rows(self) -> None:
        self.assertEqual(MODULE.parse_rows(""), [])


class SelectTests(unittest.TestCase):
    def test_with_no_names_every_clean_or_changing_host_is_applied_and_a_failed_host_never(self) -> None:
        chosen = MODULE.select(rows(), ())
        self.assertEqual(chosen.apply, (1, 2, 3, 5))
        self.assertEqual((chosen.held, chosen.held_count), ((), 0))

    def test_a_named_clean_host_is_applied_and_a_clean_host_not_named_is_not(self) -> None:
        self.assertEqual(MODULE.select(rows(), ("alpha",)).apply, (1,))
        self.assertEqual(MODULE.select(rows(), ("echo", "bravo")).apply, (2, 5))

    def test_a_host_that_would_change_and_is_not_named_is_never_applied_and_is_listed(self) -> None:
        for only in (("alpha",), ("bravo", "echo"), ("zulu",)):
            with self.subTest(only=only):
                chosen = MODULE.select(rows(), only)
                self.assertNotIn(3, chosen.apply)
                self.assertEqual((chosen.held, chosen.held_count), (("charlie",), 1))

    def test_a_host_that_would_change_and_is_named_is_applied_and_is_not_held(self) -> None:
        chosen = MODULE.select(rows(), ("charlie",))
        self.assertEqual(chosen.apply, (3,))
        self.assertEqual((chosen.held, chosen.held_count, chosen.changing_applied), ((), 0, 1))

    def test_the_count_of_hosts_that_would_change_and_are_applied(self) -> None:
        self.assertEqual(MODULE.select(rows(), ("alpha",)).changing_applied, 0)
        self.assertEqual(MODULE.select(rows(), ("alpha", "charlie")).changing_applied, 1)

    def test_a_failed_host_is_never_applied_even_when_it_is_named(self) -> None:
        self.assertNotIn(4, MODULE.select(rows(), ("delta", "alpha")).apply)
        self.assertEqual(MODULE.select(rows(), ("delta",)).apply, ())

    def test_a_name_that_no_host_answers_with_selects_nothing(self) -> None:
        # The list of names is a list of the hosts to apply, so a name that matches nothing leaves every
        # host alone; it must not turn the list into "no list".
        chosen = MODULE.select(rows(), ("zulu",))
        self.assertEqual(chosen.apply, ())
        self.assertEqual(chosen.unmatched, 1)
        both = MODULE.select(rows(), ("zulu", "alpha"))
        self.assertEqual(both.apply, (1,))
        self.assertEqual(both.unmatched, 1)

    def test_a_name_is_matched_whole(self) -> None:
        for name in ("alph", "alpha1", "lpha", "al"):
            with self.subTest(name=name):
                self.assertEqual(MODULE.select(rows(), (name,)).apply, ())

    def test_the_clean_names_are_every_clean_host_sorted_whatever_is_named(self) -> None:
        self.assertEqual(MODULE.select(rows(), ()).clean, ("alpha", "bravo", "echo"))
        self.assertEqual(MODULE.select(rows(), ("alpha",)).clean, ("alpha", "bravo", "echo"))

    def test_the_names_of_the_applied_hosts_are_listed_sorted(self) -> None:
        self.assertEqual(MODULE.select(rows(), ()).apply_names, ("alpha", "bravo", "charlie", "echo"))
        self.assertEqual(MODULE.select(rows(), ("echo", "charlie")).apply_names, ("charlie", "echo"))

    def test_no_row_gives_no_host(self) -> None:
        chosen = MODULE.select([], ("alpha",))
        self.assertEqual((chosen.apply, chosen.clean, chosen.held, chosen.unmatched), ((), (), (), 1))

    def test_no_number_that_is_not_a_row_is_ever_chosen(self) -> None:
        numbers = {row.number for row in rows()}
        for only in ((), ("alpha",), ("zulu",), ("alpha", "bravo", "charlie", "delta", "echo", "zulu")):
            with self.subTest(only=only):
                self.assertTrue(set(MODULE.select(rows(), only).apply) <= numbers)

    def test_two_hosts_with_one_name_refuse_a_selection_by_name(self) -> None:
        twin = MODULE.parse_rows("1 clean ansible/playbooks/alpha.yml\n2 changes ansible/playbooks/alpha.yml\n3 clean ansible/playbooks/bravo.yml\n")
        assert twin is not None
        for only in (("bravo",), ("alpha",), ("zulu",)):
            with self.subTest(only=only):
                with self.assertRaises(MODULE.AmbiguousNamesError):
                    MODULE.select(twin, only)

    def test_two_hosts_with_one_name_with_no_names_given_are_applied_and_named_neither(self) -> None:
        twin = MODULE.parse_rows("1 clean ansible/playbooks/alpha.yml\n2 clean ansible/playbooks/alpha.yml\n3 clean ansible/playbooks/bravo.yml\n")
        assert twin is not None
        chosen = MODULE.select(twin, ())
        self.assertEqual(chosen.apply, (1, 2, 3))
        self.assertEqual((chosen.clean, chosen.apply_names), (("bravo",), ("bravo",)))

    def test_a_host_answering_with_no_name_does_not_make_two_hosts_of_one_name(self) -> None:
        unnamed = MODULE.parse_rows("1 failed -\n2 failed -\n3 clean ansible/playbooks/bravo.yml\n")
        assert unnamed is not None
        self.assertEqual(MODULE.select(unnamed, ("bravo",)).apply, (3,))


class SettleTests(unittest.TestCase):
    def test_every_name_once_sorted_and_a_malformed_name_left_out(self) -> None:
        self.assertEqual(MODULE.settle(["bravo", "alpha"], ["alpha", "Charlie", "a b", ""]), ("alpha", "bravo"))
        self.assertEqual(MODULE.settle([], []), ())


class CommandTests(unittest.TestCase):
    def run_main(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = int(MODULE.main(list(argv)))
        return code, buffer.getvalue()

    def test_check_passes_names_and_refuses_anything_else(self) -> None:
        self.assertEqual(self.run_main("check", "--only=alpha bravo")[0], 0)
        self.assertEqual(self.run_main("check", "--only=")[0], 0)
        self.assertEqual(self.run_main("check", "--only=Alpha")[0], 2)
        self.assertEqual(self.run_main("check", "--only=-a")[0], 2)

    def test_select_prints_the_lines_the_plan_step_reads(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "rows.txt"
            path.write_text(ROWS)
            code, out = self.run_main("select", "--only=alpha zulu", "--rows", str(path))
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "apply_hosts=1",
                "apply_names=alpha",
                "clean_hosts=alpha bravo echo",
                "held_hosts=charlie",
                "held_count=1",
                "changing_applied=0",
                "unmatched=1",
            ],
        )

    def test_select_refuses_a_file_that_is_missing_or_not_rows_and_a_list_that_is_not_names(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            bad = Path(scratch) / "bad.txt"
            bad.write_text("not a row\n")
            good = Path(scratch) / "good.txt"
            good.write_text(ROWS)
            self.assertEqual(self.run_main("select", "--only=", "--rows", str(bad))[0], 2)
            self.assertEqual(self.run_main("select", "--only=", "--rows", str(Path(scratch) / "missing.txt"))[0], 2)
            self.assertEqual(self.run_main("select", "--only=Alpha", "--rows", str(good))[0], 2)

    def test_names_reads_the_playbook_of_each_applied_host_and_prints_the_host_names(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            (directory / "00002.fanout.playbook").write_text("ansible/playbooks/bravo.yml\n")
            (directory / "00001.fanout.playbook").write_text("ansible/playbooks/alpha.yml\n")
            (directory / "00003.fanout.playbook").write_text("ansible/playbooks/Not_A_Name.yml\n")
            (directory / "00004.fanout.log").write_text("ansible/playbooks/zulu.yml\n")
            code, out = self.run_main("names", "--dir", scratch)
        self.assertEqual(code, 0)
        self.assertEqual(out, "alpha bravo\n")

    def test_names_leaves_out_a_name_that_two_applied_hosts_share(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for number, playbook in ((1, "alpha"), (2, "alpha"), (3, "bravo")):
                (directory / f"0000{number}.fanout.playbook").write_text(f"ansible/playbooks/{playbook}.yml\n")
            self.assertEqual(self.run_main("names", "--dir", scratch), (0, "bravo\n"))

    def test_names_keeps_only_the_names_the_plan_chose_so_a_shared_name_is_out_when_one_host_passed(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            (directory / "00001.fanout.playbook").write_text("ansible/playbooks/alpha.yml\n")
            (directory / "00002.fanout.playbook").write_text("ansible/playbooks/bravo.yml\n")
            self.assertEqual(self.run_main("names", "--dir", scratch), (0, "alpha bravo\n"))
            self.assertEqual(self.run_main("names", "--dir", scratch, "--allowed", ""), (0, "\n"))
            self.assertEqual(self.run_main("names", "--dir", scratch, "--allowed", "bravo charlie"), (0, "bravo\n"))

    def test_select_refuses_two_hosts_with_one_name_when_names_are_given_and_says_no_name(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "rows.txt"
            path.write_text("1 clean ansible/playbooks/alpha.yml\n2 clean ansible/playbooks/alpha.yml\n")
            code, out = self.run_main("select", "--only=alpha", "--rows", str(path))
            self.assertEqual((code, out), (2, ""))
            self.assertEqual(self.run_main("select", "--only=", "--rows", str(path))[0], 0)

    def test_check_refuses_a_value_of_spaces_alone(self) -> None:
        self.assertEqual(self.run_main("check", "--only=  ")[0], 2)

    def test_names_of_an_empty_directory_is_an_empty_line(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            self.assertEqual(self.run_main("names", "--dir", scratch), (0, "\n"))


if __name__ == "__main__":
    unittest.main()
