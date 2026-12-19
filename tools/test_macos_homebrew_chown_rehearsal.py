#!/usr/bin/env python3
"""Unit tests for tools/macos_homebrew_chown_rehearsal.py (the pure parts only). Run: python3 -m unittest discover -s tools -p 'test_macos_homebrew_chown_rehearsal.py' -v

Stdlib only. The rehearsal itself runs on the macOS runner and is not exercised here.
"""

from __future__ import annotations

import unittest

from macos_homebrew_chown_rehearsal import (
    BREW_PREFIX,
    FOLDERS,
    Outcome,
    RehearsalError,
    Snapshot,
    Stat,
    diff_stats,
    expected_after_chown,
    is_outside,
    parse_snapshot,
    parse_stat_line,
    render_snapshot,
    scrub,
)

RUNNER_DIR = Stat("runner", "admin", "drwxr-xr-x")
RUNNER_LINK = Stat("runner", "staff", "lrwxr-xr-x")
RUNNER_TARGET = Stat("runner", "staff", "-rw-r--r--")


def sample_snapshot() -> Snapshot:
    return Snapshot(
        folders={
            BREW_PREFIX: RUNNER_DIR,
            f"{BREW_PREFIX}/bin": Stat("runner", "admin", "drwxr-xr-x"),
            f"{BREW_PREFIX}/Cellar": Stat("runner", "admin", "drwxrwxr-x"),
        },
        brew_version="Homebrew 4.5.0",
        sentinel_link=f"{BREW_PREFIX}/bin/hb-chown-sentinel",
        sentinel_link_stat=RUNNER_LINK,
        sentinel_target="/Users/runner/work/_temp/outside-target.txt",
        sentinel_target_stat=RUNNER_TARGET,
    )


class ParseStatLineTests(unittest.TestCase):
    def test_owner_group_and_mode(self) -> None:
        self.assertEqual(
            parse_stat_line("runner:admin drwxr-xr-x"),
            Stat(owner="runner", group="admin", mode="drwxr-xr-x"),
        )

    def test_mode_with_acl_marker_is_kept_as_printed(self) -> None:
        self.assertEqual(parse_stat_line("runner:admin drwxr-xr-x@").mode, "drwxr-xr-x@")

    def test_trailing_newline_is_ignored(self) -> None:
        self.assertEqual(parse_stat_line("runner:admin drwxr-xr-x\n").owner, "runner")

    def test_missing_group_separator_is_refused(self) -> None:
        with self.assertRaises(RehearsalError):
            parse_stat_line("runner drwxr-xr-x")

    def test_extra_fields_are_refused(self) -> None:
        with self.assertRaises(RehearsalError):
            parse_stat_line("runner:admin drwxr-xr-x extra")

    def test_empty_line_is_refused(self) -> None:
        with self.assertRaises(RehearsalError):
            parse_stat_line("")


class SnapshotRoundTripTests(unittest.TestCase):
    def test_render_then_parse_gives_the_same_snapshot(self) -> None:
        snap = sample_snapshot()
        self.assertEqual(parse_snapshot(render_snapshot(snap)), snap)

    def test_missing_folder_row_is_refused(self) -> None:
        lines = [line for line in render_snapshot(sample_snapshot()).splitlines() if f"\t{FOLDERS[2]}\t" not in line]
        with self.assertRaisesRegex(RehearsalError, "missing folders"):
            parse_snapshot("\n".join(lines) + "\n")

    def test_unknown_row_is_refused(self) -> None:
        with self.assertRaisesRegex(RehearsalError, "unknown snapshot row"):
            parse_snapshot(render_snapshot(sample_snapshot()) + "surprise\tx\n")

    def test_missing_brew_version_is_refused(self) -> None:
        lines = [line for line in render_snapshot(sample_snapshot()).splitlines() if not line.startswith("brew\t")]
        with self.assertRaises(RehearsalError):
            parse_snapshot("\n".join(lines) + "\n")

    def test_original_owner_comes_from_the_prefix_folder(self) -> None:
        self.assertEqual(sample_snapshot().original_owner(), "runner")
        self.assertEqual(sample_snapshot().original_group(), "admin")


class ChownCheckTests(unittest.TestCase):
    def test_expected_after_chown_keeps_every_mode(self) -> None:
        snap = sample_snapshot()
        expected = expected_after_chown(snap)
        for path, before in snap.folders.items():
            self.assertEqual(expected[path], Stat("administrator", "admin", before.mode))

    def test_matching_result_has_no_problems(self) -> None:
        snap = sample_snapshot()
        actual = expected_after_chown(snap)
        self.assertEqual(diff_stats(expected_after_chown(snap), actual), [])

    def test_a_changed_mode_is_reported(self) -> None:
        snap = sample_snapshot()
        actual = expected_after_chown(snap)
        actual[FOLDERS[1]] = Stat("administrator", "admin", "drwxrwxr-x")
        problems = diff_stats(expected_after_chown(snap), actual)
        self.assertEqual(len(problems), 1)
        self.assertIn(FOLDERS[1], problems[0])

    def test_a_folder_still_owned_by_runner_is_reported(self) -> None:
        snap = sample_snapshot()
        actual = expected_after_chown(snap)
        actual[BREW_PREFIX] = RUNNER_DIR
        problems = diff_stats(expected_after_chown(snap), actual)
        self.assertEqual(len(problems), 1)
        self.assertIn("runner:admin", problems[0])

    def test_a_folder_that_was_not_read_is_reported(self) -> None:
        snap = sample_snapshot()
        actual = expected_after_chown(snap)
        del actual[FOLDERS[2]]
        problems = diff_stats(expected_after_chown(snap), actual)
        self.assertEqual(len(problems), 1)
        self.assertIn("not read", problems[0])


class UndoCheckTests(unittest.TestCase):
    def test_undo_matches_the_snapshot_exactly(self) -> None:
        snap = sample_snapshot()
        self.assertEqual(diff_stats(snap.folders, dict(snap.folders)), [])

    def test_undo_that_leaves_admin_owner_is_reported(self) -> None:
        snap = sample_snapshot()
        actual = dict(snap.folders)
        actual[BREW_PREFIX] = Stat("administrator", "admin", RUNNER_DIR.mode)
        self.assertEqual(len(diff_stats(snap.folders, actual)), 1)


class PathTests(unittest.TestCase):
    def test_the_prefix_itself_is_not_outside(self) -> None:
        self.assertFalse(is_outside(BREW_PREFIX, BREW_PREFIX))

    def test_a_path_under_the_prefix_is_not_outside(self) -> None:
        self.assertFalse(is_outside(f"{BREW_PREFIX}/Cellar/tree/2.2/bin/tree", BREW_PREFIX))

    def test_a_sibling_with_the_same_start_is_outside(self) -> None:
        self.assertTrue(is_outside(f"{BREW_PREFIX}-old/bin/tree", BREW_PREFIX))

    def test_a_path_elsewhere_is_outside(self) -> None:
        self.assertTrue(is_outside("/Users/runner/work/_temp/outside-target.txt", BREW_PREFIX))


class ScrubTests(unittest.TestCase):
    def test_secret_is_replaced(self) -> None:
        self.assertEqual(scrub("pw abc123 failed", "abc123"), "pw <redacted> failed")

    def test_empty_secret_changes_nothing(self) -> None:
        self.assertEqual(scrub("unchanged", ""), "unchanged")


class OutcomeLineTests(unittest.TestCase):
    def test_pass_line(self) -> None:
        self.assertEqual(Outcome("chown", [], "in 3.2s").line(), "RESULT chown: PASS in 3.2s")

    def test_fail_line_names_every_problem(self) -> None:
        line = Outcome("undo", ["a is wrong", "b is wrong"], "").line()
        self.assertEqual(line, "RESULT undo: FAIL a is wrong; b is wrong")


if __name__ == "__main__":
    unittest.main()
