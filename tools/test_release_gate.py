#!/usr/bin/env python3
"""Unit tests for the release fragment tools. Run: python3 tools/test_release_gate.py

Covers release_fragments.py, release_gate.py and release_next.py. The last class
runs the gate command against a throwaway git repository, red then green.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import release_fragments as frag  # noqa: E402
import release_gate as gate  # noqa: E402
import release_next as nxt  # noqa: E402

REUSABLE = frozenset({".github/workflows/docs-lint.yml"})
GOOD = "---\nbump: minor\n---\nAdd a thing.\n"


def fragment(bump: str, summary: str = "A change.") -> frag.Fragment:
    return frag.Fragment(f".release/{summary[:3]}-{bump}.md", bump, summary)


class ParseTest(unittest.TestCase):
    def test_a_well_formed_fragment_parses(self) -> None:
        parsed = frag.parse_fragment(".release/a.md", GOOD)
        self.assertEqual((parsed.bump, parsed.summary), ("minor", "Add a thing."))

    def test_each_bump_level_parses(self) -> None:
        for level in frag.BUMPS:
            text = f"---\nbump: {level}\n---\nx\n"
            self.assertEqual(frag.parse_fragment("p", text).bump, level)

    def test_malformed_fragments_are_refused(self) -> None:
        bad = {
            "no front matter": "bump: minor\nAdd.\n",
            "unclosed front matter": "---\nbump: minor\nAdd.\n",
            "unknown level": "---\nbump: huge\n---\nAdd.\n",
            "no bump line": "---\n---\nAdd.\n",
            "extra key": "---\nbump: minor\nx: y\n---\nAdd.\n",
            "no summary": "---\nbump: minor\n---\n\n",
            "empty file": "",
        }
        for label, text in bad.items():
            with self.subTest(label), self.assertRaises(frag.FragmentError):
                frag.parse_fragment(".release/a.md", text)

    def test_fragment_paths(self) -> None:
        self.assertTrue(frag.is_fragment_path(".release/brave-cats.md"))
        self.assertFalse(frag.is_fragment_path(".release/README.md"))
        self.assertFalse(frag.is_fragment_path(".release/sub/a.md"))
        self.assertFalse(frag.is_fragment_path("docs/a.md"))
        self.assertFalse(frag.is_fragment_path(".release/a.txt"))


class ReleasedPathTest(unittest.TestCase):
    def released(self, path: str) -> bool:
        return frag.is_released_path(path, REUSABLE)

    def test_reusable_workflow_is_released_and_self_test_is_not(self) -> None:
        self.assertTrue(self.released(".github/workflows/docs-lint.yml"))
        self.assertFalse(self.released(".github/workflows/docs-lint-self.yml"))
        self.assertFalse(self.released(".github/workflows/standards.yml"))

    def test_action_files_are_released_but_not_their_tests_fixtures_or_docs(self) -> None:
        base = ".github/actions/check-apply-gate/"
        self.assertTrue(self.released(base + "action.yml"))
        self.assertTrue(self.released(base + "check-apply-gate.py"))
        self.assertFalse(self.released(base + "test_check_apply_gate.py"))
        self.assertFalse(self.released(base + "fixtures/gate-pass.yml"))
        self.assertFalse(self.released(base + "check-apply-gate.md"))
        self.assertFalse(self.released(".github/actions/_testing/script_import.py"))
        self.assertFalse(
            self.released(".github/actions/attest-and-verify-image/action.test.js")
        )

    def test_tools_the_workflows_load_are_released_but_test_tooling_is_not(self) -> None:
        self.assertTrue(self.released("tools/docs-lint.sh"))
        self.assertTrue(self.released("tools/docs-lint-rules.md"))
        self.assertFalse(self.released("tools/docs-lint.test.sh"))
        self.assertFalse(self.released("tools/sabotage_proof/cli.py"))
        self.assertFalse(self.released("tools/docs-lint.comments.md"))
        self.assertFalse(self.released("tools/release_gate.py"))

    def test_other_paths_are_not_released(self) -> None:
        self.assertTrue(self.released(".pre-commit-hooks.yaml"))
        for path in ("README.md", "docs/RUNBOOK.md", ".github/CODEOWNERS", ".release/a.md"):
            self.assertFalse(self.released(path), path)


class GateTest(unittest.TestCase):
    def test_no_released_path_touched_passes(self) -> None:
        self.assertEqual(gate.problems(["README.md"], {}, REUSABLE), [])

    def test_released_path_without_fragment_fails(self) -> None:
        found = gate.problems(["tools/docs-lint.sh"], {}, REUSABLE)
        self.assertEqual(len(found), 1)
        self.assertIn("tools/docs-lint.sh", found[0])

    def test_released_path_with_added_fragment_passes(self) -> None:
        added = {".release/a.md": GOOD}
        self.assertEqual(gate.problems(["tools/docs-lint.sh"], added, REUSABLE), [])

    def test_bump_none_is_the_opt_out(self) -> None:
        added = {".release/a.md": "---\nbump: none\n---\nComment only.\n"}
        self.assertEqual(gate.problems(["tools/docs-lint.sh"], added, REUSABLE), [])

    def test_a_malformed_added_fragment_does_not_count_and_is_named(self) -> None:
        added = {".release/a.md": "no front matter"}
        found = gate.problems(["tools/docs-lint.sh"], added, REUSABLE)
        self.assertEqual(len(found), 2)
        self.assertIn(".release/a.md", found[0])

    def test_a_malformed_fragment_fails_even_with_no_released_change(self) -> None:
        added = {".release/a.md": "---\nbump: huge\n---\nx\n"}
        self.assertEqual(len(gate.problems(["README.md"], added, REUSABLE)), 1)

    def test_a_deleted_reusable_workflow_needs_a_fragment(self) -> None:
        path = ".github/workflows/docs-lint.yml"
        self.assertEqual(len(gate.problems([path], {}, REUSABLE)), 1)


class NextTest(unittest.TestCase):
    def test_latest_tag_is_numeric_not_lexical(self) -> None:
        tags = ["v1.9.0", "v1.10.0", "v1.2.0", "not-a-tag", "v2"]
        self.assertEqual(nxt.latest_tag(tags), "v1.10.0")

    def test_each_bump_moves_the_right_part(self) -> None:
        self.assertEqual(nxt.next_tag("v1.4.0", "patch"), "v1.4.1")
        self.assertEqual(nxt.next_tag("v1.4.1", "minor"), "v1.5.0")
        self.assertEqual(nxt.next_tag("v1.4.1", "major"), "v2.0.0")
        self.assertEqual(nxt.next_tag(None, "minor"), "v0.1.0")

    def test_the_highest_pending_bump_wins(self) -> None:
        pending = [fragment("patch", "p"), fragment("major", "m"), fragment("minor", "n")]
        release = nxt.plan(["v1.4.0"], pending)
        self.assertIsNotNone(release)
        assert release is not None
        self.assertEqual((release.version, release.bump), ("v2.0.0", "major"))

    def test_only_none_fragments_release_nothing(self) -> None:
        self.assertIsNone(nxt.plan(["v1.4.0"], [fragment("none")]))
        self.assertIsNone(nxt.plan(["v1.4.0"], []))

    def test_entry_groups_by_level_and_omits_none(self) -> None:
        pending = [fragment("patch", "fix a"), fragment("none", "quiet"), fragment("minor", "add b")]
        release = nxt.plan(["v1.4.0"], pending)
        assert release is not None
        entry = nxt.changelog_entry(release)
        self.assertTrue(entry.startswith("## v1.5.0\n"))
        self.assertIn("### Minor\n\n- add b\n", entry)
        self.assertIn("### Patch\n\n- fix a\n", entry)
        self.assertNotIn("quiet", entry)

    def test_entry_lists_the_highest_level_first(self) -> None:
        pending = [fragment("patch", "fix a"), fragment("major", "break b")]
        release = nxt.plan(["v1.4.0"], pending)
        assert release is not None
        entry = nxt.changelog_entry(release)
        self.assertLess(entry.index("### Major"), entry.index("### Patch"))

    def test_apply_writes_changelog_and_consumes_fragments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".release").mkdir()
            (root / ".release" / "a.md").write_text(GOOD, encoding="utf-8")
            (root / ".release" / "README.md").write_text("docs", encoding="utf-8")
            (root / "CHANGELOG.md").write_text("# Changelog\n\n## v1.4.0\n\n- old\n", encoding="utf-8")
            release = nxt.plan(["v1.4.0"], nxt.read_fragments(root))
            assert release is not None
            nxt.apply(root, release)
            text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# Changelog\n\n## v1.5.0\n"))
            self.assertLess(text.index("## v1.5.0"), text.index("## v1.4.0"))
            self.assertFalse((root / ".release" / "a.md").exists())
            self.assertTrue((root / ".release" / "README.md").exists())

    def test_apply_creates_the_changelog_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".release").mkdir()
            (root / ".release" / "a.md").write_text(GOOD, encoding="utf-8")
            release = nxt.plan(["v1.4.0"], nxt.read_fragments(root))
            assert release is not None
            nxt.apply(root, release)
            text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# Changelog\n\n## v1.5.0\n"))


def sh(root: Path, *args: str) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)


class GateCommandTest(unittest.TestCase):
    """The command itself, on a repository with a reusable workflow, red then green."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        wf = self.root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "lint.yml").write_text("on:\n  workflow_call:\n", encoding="utf-8")
        (wf / "lint-self.yml").write_text("on:\n  pull_request:\n", encoding="utf-8")
        sh(self.root, "init", "-q", "-b", "main")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "base")
        sh(self.root, "checkout", "-q", "-b", "pr")

    def run_gate(self) -> int:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            return gate.run_in(self.root, ["--base", "main"])

    def commit(self, message: str) -> None:
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", message)

    def test_reusable_workflow_change_is_red_then_green_with_a_fragment(self) -> None:
        (self.root / ".github/workflows/lint.yml").write_text(
            "on:\n  workflow_call:\n# edit\n", encoding="utf-8"
        )
        self.commit("edit")
        self.assertEqual(self.run_gate(), 1)
        (self.root / ".release").mkdir()
        (self.root / ".release" / "edit.md").write_text(GOOD, encoding="utf-8")
        self.commit("fragment")
        self.assertEqual(self.run_gate(), 0)

    def test_self_test_workflow_change_needs_no_fragment(self) -> None:
        (self.root / ".github/workflows/lint-self.yml").write_text(
            "on:\n  pull_request:\n# edit\n", encoding="utf-8"
        )
        self.commit("edit")
        self.assertEqual(self.run_gate(), 0)

    def test_deleting_a_reusable_workflow_is_red(self) -> None:
        (self.root / ".github/workflows/lint.yml").unlink()
        self.commit("delete")
        self.assertEqual(self.run_gate(), 1)

    def test_editing_a_fragment_that_already_exists_on_base_does_not_count(self) -> None:
        sh(self.root, "checkout", "-q", "main")
        (self.root / ".release").mkdir()
        (self.root / ".release" / "old.md").write_text(GOOD, encoding="utf-8")
        self.commit("old fragment")
        sh(self.root, "checkout", "-q", "-b", "pr2")
        (self.root / ".release" / "old.md").write_text(GOOD + "More.\n", encoding="utf-8")
        (self.root / ".github/workflows/lint.yml").write_text(
            "on:\n  workflow_call:\n# edit\n", encoding="utf-8"
        )
        self.commit("edit")
        self.assertEqual(self.run_gate(), 1)

    def test_renaming_a_released_file_out_of_the_released_set_is_red(self) -> None:
        (self.root / "tools").mkdir()
        (self.root / "tools/loaded.py").write_text("print('x')\n" * 20, encoding="utf-8")
        self.commit("tool")
        sh(self.root, "checkout", "-q", "main")
        sh(self.root, "merge", "-q", "pr")
        sh(self.root, "checkout", "-q", "-b", "pr-rename")
        sh(self.root, "mv", "tools/loaded.py", "tools/test_loaded.py")
        self.commit("rename")
        self.assertEqual(self.run_gate(), 1)

    def test_new_reusable_workflow_in_flow_style_or_yaml_extension_is_red(self) -> None:
        for name, body in (
            ("flow.yml", "on: [push, workflow_call]\n"),
            ("scalar.yml", "on: workflow_call\n"),
            ("braces.yml", "on: {workflow_call: {}}\n"),
            ("ext.yaml", "on:\n  workflow_call:\n"),
        ):
            with self.subTest(name):
                sh(self.root, "checkout", "-q", "-B", f"pr-{name}", "pr")
                (self.root / ".github/workflows" / name).write_text(body, encoding="utf-8")
                self.commit("add")
                self.assertEqual(self.run_gate(), 1)

    def test_a_comment_or_self_test_mentioning_workflow_call_is_not_reusable(self) -> None:
        self.assertFalse(gate.declares_workflow_call("# it has no workflow_call trigger\non:\n  push:\n"))
        self.assertFalse(gate.declares_workflow_call("on:\n  push:\n# `workflow_call:` is not used\n"))
        self.assertTrue(gate.declares_workflow_call("on:\n  workflow_call:  # callers\n"))


class NextCommandTest(unittest.TestCase):
    """release_next.py as the release workflow runs it, on a repository with tags and fragments."""

    CHANGELOG = "# Changelog\n\n## v1.10.0\n\n- old\n"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".release").mkdir()
        (self.root / ".release" / "README.md").write_text("docs", encoding="utf-8")
        (self.root / "CHANGELOG.md").write_text(self.CHANGELOG, encoding="utf-8")
        sh(self.root, "init", "-q", "-b", "main")
        sh(self.root, "add", "-A")
        sh(self.root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base")
        # v1.9.0 sorts after v1.10.0 as text, and the last two are not release tags.
        for tag in ("v1.9.0", "v1.10.0", "nightly", "release-v9.0.0"):
            sh(self.root, "-c", "tag.gpgsign=false", "tag", tag)

    def pend(self, name: str, bump: str, summary: str) -> None:
        (self.root / ".release" / name).write_text(f"---\nbump: {bump}\n---\n{summary}\n", encoding="utf-8")

    def run_next(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = nxt.main([*argv, "--root", str(self.root)])
        return status, out.getvalue(), err.getvalue()

    def files(self) -> dict[str, str]:
        """Every file the command may write, by path, with its text."""
        paths = [self.root / "CHANGELOG.md", *sorted((self.root / ".release").iterdir())]
        return {path.relative_to(self.root).as_posix(): path.read_text(encoding="utf-8") for path in paths}

    def test_tags_are_read_from_git_and_only_version_tags(self) -> None:
        self.assertEqual(sorted(nxt.git_tags(self.root)), ["v1.10.0", "v1.9.0"])

    def test_version_prints_only_the_next_tag_after_the_latest_git_tag(self) -> None:
        self.pend("a.md", "minor", "Add a thing.")
        self.assertEqual(self.run_next("--version"), (0, "v1.11.0\n", ""))

    def test_version_prints_nothing_on_stdout_when_no_release_is_pending(self) -> None:
        # The release workflow reads an empty --version as "open no release pull request".
        for label in ("no fragment", "only a none fragment"):
            with self.subTest(pending=label):
                status, out, err = self.run_next("--version")
                self.assertEqual((status, out), (0, ""))
                self.assertIn("no release pending", err)
            self.pend("quiet.md", "none", "A refactor.")

    def test_notes_prints_the_entry_and_writes_nothing(self) -> None:
        self.pend("a.md", "patch", "Fix a thing.")
        before = self.files()
        status, out, _ = self.run_next("--notes")
        self.assertEqual((status, out), (0, "## v1.10.1\n\n### Patch\n\n- Fix a thing.\n\n"))
        self.assertEqual(self.files(), before)

    def test_the_default_prints_a_summary_and_writes_nothing(self) -> None:
        self.pend("a.md", "patch", "Fix a thing.")
        self.pend("b.md", "major", "Rename an input.")
        self.pend("c.md", "none", "A refactor.")
        before = self.files()
        self.assertEqual(self.run_next(), (0, "next v2.0.0 (major, 3 fragment(s))\n", ""))
        self.assertEqual(self.files(), before)

    def test_apply_prints_the_version_writes_the_entry_and_consumes_every_fragment(self) -> None:
        self.pend("a.md", "minor", "Add a thing.")
        self.pend("c.md", "none", "A refactor.")
        self.assertEqual(self.run_next("--apply"), (0, "v1.11.0\n", ""))
        self.assertEqual(
            self.files(),
            {
                ".release/README.md": "docs",
                "CHANGELOG.md": "# Changelog\n\n## v1.11.0\n\n### Minor\n\n- Add a thing.\n\n## v1.10.0\n\n- old\n",
            },
        )

    def test_apply_with_nothing_pending_leaves_every_file_alone(self) -> None:
        self.pend("c.md", "none", "A refactor.")
        before = self.files()
        status, out, _ = self.run_next("--apply")
        self.assertEqual((status, out), (0, ""))
        self.assertEqual(self.files(), before)

    def test_a_malformed_pending_fragment_stops_the_command_before_it_writes(self) -> None:
        self.pend("a.md", "minor", "Add a thing.")
        (self.root / ".release" / "bad.md").write_text("---\nbump: huge\n---\nA thing.\n", encoding="utf-8")
        before = self.files()
        with self.assertRaises(frag.FragmentError):
            self.run_next("--apply")
        self.assertEqual(self.files(), before)

    def test_two_modes_together_are_refused(self) -> None:
        self.pend("a.md", "minor", "Add a thing.")
        before = self.files()
        with self.assertRaises(SystemExit) as stop:
            self.run_next("--version", "--apply")
        self.assertEqual(stop.exception.code, 2)
        self.assertEqual(self.files(), before)


if __name__ == "__main__":
    unittest.main()
