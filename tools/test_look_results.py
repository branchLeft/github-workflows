"""Unit tests for tools/look_results.py. Run: python3 tools/test_look_results.py.

The program read here is a small stand-in with the shapes look_results.py knows,
so the derivation is tested without a checkout of the repository it reads. Stdlib only.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import look_results

PROGRAM = '''
import enum
import hashlib


class LookWhy(enum.Enum):
    ABSENT = "absent"
    TIMEOUT = "timeout"
    UNUSED = "never-returned"


class OtherEnum(enum.Enum):
    ABSENT = "not-a-look-word"


UNIT_STATES = frozenset({"active", "inactive"})
REFUSALS: frozenset[str] = frozenset({"port-not-allowed"})


def _line(kind, result):
    skip = "skipped-time"
    return f"look kind={kind} result={result or skip}"


def _file_digest(path):
    if path is None:
        return
    if not path.exists():
        return LookWhy.ABSENT.value
    if path.is_dir():
        return LookWhy.NOT_A_MEMBER.value
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unit_state(unit):
    state = unit.state()
    return state if state in UNIT_STATES else "other"


def _http_status(url):
    if url.port not in (80, 443):
        return REFUSALS
    if url.slow:
        return LookWhy.TIMEOUT.value
    return f"{url.fetch()}"


def _ssh_public_key(path):
    return " ".join(path.read_text().split()[:2])


def _uptime_90d(checks):
    return f"{checks.figure:.4f}" if checks else "no-checks"


def _not_a_kind():
    return "ignored"
'''

EXPECTED = {
    "file_sha256": {"shapes": ["sha256"], "words": ["absent", "skipped-time"]},
    "unit_active": {"shapes": [], "words": ["active", "inactive", "other", "skipped-time"]},
    "http_status": {"shapes": ["status"], "words": ["port-not-allowed", "skipped-time", "timeout"]},
    "ssh_public_key": {"shapes": ["key"], "words": ["skipped-time"]},
    "uptime_90d": {"shapes": ["uptime"], "words": ["no-checks", "skipped-time"]},
}


def derive(source: str) -> dict[str, dict[str, list[str]]]:
    return look_results.derive(ast.parse(source))


class DeriveTests(unittest.TestCase):
    def test_each_kind_lists_its_words_and_shapes(self) -> None:
        self.assertEqual(derive(PROGRAM), EXPECTED)

    def test_every_kind_is_present_when_the_program_defines_none(self) -> None:
        empty: dict[str, list[str]] = {"shapes": [], "words": []}
        self.assertEqual(derive("x = 1\n"), dict.fromkeys(look_results.KINDS, empty))

    def test_the_shared_skip_word_reaches_every_kind(self) -> None:
        derived = derive(PROGRAM)
        for kind in look_results.KINDS:
            with self.subTest(kind=kind):
                self.assertIn("skipped-time", derived[kind]["words"])

    def test_a_word_added_to_one_kind_changes_only_that_kind(self) -> None:
        changed = derive(PROGRAM.replace('"other"', '"unknown"'))
        self.assertEqual(changed["unit_active"]["words"], ["active", "inactive", "skipped-time", "unknown"])
        for kind in look_results.KINDS:
            if kind != "unit_active":
                self.assertEqual(changed[kind], EXPECTED[kind], kind)

    def test_a_member_added_to_a_named_set_is_listed(self) -> None:
        changed = derive(PROGRAM.replace('{"active", "inactive"}', '{"active", "inactive", "failed"}'))
        self.assertIn("failed", changed["unit_active"]["words"])

    def test_an_enum_word_is_read_from_look_why_only(self) -> None:
        words = {word for kind in derive(PROGRAM).values() for word in kind["words"]}
        self.assertNotIn("not-a-look-word", words)
        self.assertNotIn("never-returned", words)

    def test_a_function_that_is_not_a_kind_adds_nothing(self) -> None:
        words = {word for kind in derive(PROGRAM).values() for word in kind["words"]}
        self.assertNotIn("ignored", words)


class WordsOfTests(unittest.TestCase):
    def words_of(self, expression: str) -> tuple[set[str], set[str]]:
        constants: dict[str, ast.expr] = {"KNOWN": ast.parse('frozenset({"a", "b"})', mode="eval").body}
        return look_results.words_of(
            ast.parse(expression, mode="eval").body, constants, {"ABSENT": "absent"}, "status"
        )

    def test_expressions_and_what_they_can_produce(self) -> None:
        cases: list[tuple[str, set[str], set[str]]] = [
            ('"word"', {"word"}, set()),
            ('f"{code}"', set(), {"status"}),
            ("digest.hexdigest()", set(), {"sha256"}),
            ('" ".join(parts)', set(), {"status"}),
            ("LookWhy.ABSENT.value", {"absent"}, set()),
            ("LookWhy.MISSING.value", set(), set()),
            ("KNOWN", {"a", "b"}, set()),
            ("UNKNOWN", set(), set()),
            ('word if word in KNOWN else "other"', {"a", "b", "other"}, set()),
            ('f"{code}" if ok else "refused"', {"refused"}, {"status"}),
            ("42", set(), set()),
            ("some_call()", set(), set()),
        ]
        for expression, words, shapes in cases:
            with self.subTest(expression=expression):
                self.assertEqual(self.words_of(expression), (words, shapes))


class MainTests(unittest.TestCase):
    def run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = look_results.main(argv)
        return status, out.getvalue(), err.getvalue()

    def test_wrong_argument_count_prints_the_usage_and_exits_2(self) -> None:
        for argv in (["look_results.py"], ["look_results.py", "program.py"], ["look_results.py", "a", "b", "c"]):
            with self.subTest(argv=argv):
                status, out, err = self.run_main(argv)
                self.assertEqual((status, out), (2, ""))
                self.assertIn("Derive, per kind", err)

    def test_document_names_the_source_and_holds_the_derived_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            program = Path(scratch) / "pull_trigger.py"
            program.write_text(PROGRAM, encoding="utf-8")
            status, out, _ = self.run_main(["look_results.py", str(program), "a" * 40])
        self.assertEqual(status, 0)
        self.assertTrue(out.endswith("}\n"))
        document = json.loads(out)
        self.assertEqual(document["kinds"], EXPECTED)
        self.assertEqual(document["source"]["sha"], "a" * 40)
        self.assertEqual(document["source"]["repo"], "branchLeft/shared-infra")
        self.assertEqual(out, json.dumps(document, indent=2, sort_keys=True) + "\n")

    def test_committed_list_has_every_kind_in_the_derived_form(self) -> None:
        committed = json.loads((Path(__file__).resolve().parent / "look-results.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(committed["kinds"]), sorted(look_results.KINDS))
        for kind, values in committed["kinds"].items():
            with self.subTest(kind=kind):
                self.assertEqual(sorted(values), ["shapes", "words"])
                self.assertEqual(values["words"], sorted(set(values["words"])))
                self.assertEqual(values["shapes"], sorted(set(values["shapes"])))


if __name__ == "__main__":
    unittest.main()
