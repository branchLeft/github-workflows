#!/usr/bin/env python3
"""Sabotage proof for the release gate: break each guard, require the tests red.

Run: python3 tools/test_release_gate_sabotage.py. Exit 0 only when the intact tree
is green and every broken copy goes red for the expected test. Stdlib only.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
SOURCES = (
    "release_fragments.py",
    "release_gate.py",
    "release_next.py",
    "test_release_gate.py",
)


@dataclass(frozen=True)
class Case:
    """One guard: `old` in `source` becomes `new`, and the test `expect` must go red."""

    name: str
    source: str
    old: str
    new: str
    expect: str


CASES = [
    Case(
        "gate passes every diff",
        "release_gate.py",
        "if touched and valid == 0:",
        "if False:",
        "test_released_path_without_fragment_fails",
    ),
    Case(
        "a malformed fragment still counts",
        "release_gate.py",
        "found.append(str(error))",
        "found.append(str(error))\n            valid += 1",
        "test_a_malformed_added_fragment_does_not_count_and_is_named",
    ),
    Case(
        "malformed fragment is not reported",
        "release_gate.py",
        "found.append(str(error))",
        "pass",
        "test_a_malformed_fragment_fails_even_with_no_released_change",
    ),
    Case(
        "an edited fragment counts as added",
        "release_gate.py",
        '["diff", "--name-only", "--no-renames", "--diff-filter=A", span]',
        '["diff", "--name-only", f"{args.base}"]',
        "test_editing_a_fragment_that_already_exists_on_base_does_not_count",
    ),
    Case(
        "a rename hides the old path",
        "release_gate.py",
        'changed = _git(["diff", "--name-only", "--no-renames", span], root)',
        'changed = _git(["diff", "--name-only", span], root)',
        "test_renaming_a_released_file_out_of_the_released_set_is_red",
    ),
    Case(
        "only block-style workflow_call is seen",
        "release_gate.py",
        "(?<![\\w-])workflow_call(?![\\w-])\\s*(?::|,|\\]|\\}|$)",
        "(?<![\\w-])workflow_call(?![\\w-])\\s*:",
        "test_new_reusable_workflow_in_flow_style_or_yaml_extension_is_red",
    ),
    Case(
        "self-test workflows counted as released",
        "release_fragments.py",
        "    if path in reusable_workflows or path ==",
        '    if path.startswith(".github/workflows/") or path ==',
        "test_reusable_workflow_is_released_and_self_test_is_not",
    ),
    Case(
        "deleted workflows ignored",
        "release_gate.py",
        'reusable = reusable_workflows_at(args.base, root) | reusable_workflows_at(\n        "HEAD", root\n    )',
        'reusable = reusable_workflows_at("HEAD", root)',
        "test_deleting_a_reusable_workflow_is_red",
    ),
    Case(
        "action fixtures counted as released",
        "release_fragments.py",
        'or "fixtures" in parts:',
        "or False:",
        "test_action_files_are_released_but_not_their_tests_fixtures_or_docs",
    ),
    Case(
        "release takes the lowest bump",
        "release_next.py",
        "highest = max(",
        "highest = min(",
        "test_the_highest_pending_bump_wins",
    ),
    Case(
        "changelog lists the lowest level first",
        "release_next.py",
        "for section in _SECTIONS:",
        "for section in reversed(_SECTIONS):",
        "test_entry_lists_the_highest_level_first",
    ),
    Case(
        "version compared as text",
        "release_next.py",
        "return max(found)[1] if found else None",
        "return max(tags)[:] if tags else None",
        "test_latest_tag_is_numeric_not_lexical",
    ),
    Case(
        "none fragments still cut a release",
        "release_next.py",
        "if highest == 0:",
        "if False:",
        "test_only_none_fragments_release_nothing",
    ),
    Case(
        "the command ignores the tags git has",
        "release_next.py",
        "release = plan(git_tags(args.root), read_fragments(args.root))",
        "release = plan([], read_fragments(args.root))",
        "test_version_prints_only_the_next_tag_after_the_latest_git_tag",
    ),
    Case(
        "a tag of any name is read as a version",
        "release_next.py",
        '["git", "tag", "--list", "v*"]',
        '["git", "tag", "--list"]',
        "test_tags_are_read_from_git_and_only_version_tags",
    ),
    Case(
        "no pending release still prints a version",
        "release_next.py",
        'print("release_next: no release pending", file=sys.stderr)',
        'print("v0.0.0")',
        "test_version_prints_nothing_on_stdout_when_no_release_is_pending",
    ),
    Case(
        "printing the notes also applies them",
        "release_next.py",
        "        print(changelog_entry(release))",
        "        print(changelog_entry(release))\n        apply(args.root, release)",
        "test_notes_prints_the_entry_and_writes_nothing",
    ),
    Case(
        "the summary also applies the release",
        "release_next.py",
        "        count = len(release.fragments)",
        "        apply(args.root, release)\n        count = len(release.fragments)",
        "test_the_default_prints_a_summary_and_writes_nothing",
    ),
]


def unit_run(tools: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "test_release_gate.py"],
        cwd=tools,
        capture_output=True,
        text=True,
        check=False,
    )


def mutate(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise AssertionError(f"mutation did not apply exactly once: {old!r}")
    return source.replace(old, new)


def main() -> int:
    sources = {name: (TOOLS / name).read_text(encoding="utf-8") for name in SOURCES}
    failures: list[str] = []
    intact = unit_run(TOOLS)
    if intact.returncode != 0:
        failures.append("intact tree: unit tests are not green")
    else:
        print("GREEN intact: unit tests pass")
    with tempfile.TemporaryDirectory() as directory:
        for index, case in enumerate(CASES):
            tools = Path(directory) / f"case{index}" / "tools"
            tools.mkdir(parents=True)
            for name, body in sources.items():
                if name == case.source:
                    body = mutate(body, case.old, case.new)
                (tools / name).write_text(body, encoding="utf-8")
            report = unit_run(tools)
            text = report.stdout + report.stderr
            if report.returncode != 0 and f"FAIL: {case.expect} (" in text:
                print(f"RED   {case.name}: {case.expect}")
            else:
                failures.append(f"{case.name}: {case.expect} did not go red")
    for failure in failures:
        print(f"FAIL  {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
