#!/usr/bin/env python3
"""Unit tests for tools/release_tag.py. Run: python3 tools/test_release_tag.py.

Stdlib only. The sabotage proof is tools/test_release_tag_sabotage.py.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable

from release_tag import cut, has_heading, pending_releases, version_in_subject

Commits = list[tuple[str, str]]


def changelog_for(commits: Commits) -> Callable[[str], str]:
    """A changelog lookup where each commit's CHANGELOG has the heading for its own release subject."""
    versions = {sha: version_in_subject(subject) for sha, subject in commits}
    return lambda sha: f"# Changelog\n\n## {versions[sha]}\n" if versions[sha] else ""


class SubjectTests(unittest.TestCase):
    def test_release_subject(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0"), "v2.1.0")

    def test_squash_merge_suffix(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0 (#240)"), "v2.1.0")

    def test_other_subjects_refused(self) -> None:
        for subject in ("Release 2.1.0", "Release v2.1", "Fix v2.1.0", "Release v2.1.0 extra"):
            self.assertIsNone(version_in_subject(subject), subject)


class PendingTests(unittest.TestCase):
    def test_untagged_release_is_pending(self) -> None:
        commits: Commits = [("c3", "Release v2.2.0 (#250)"), ("c2", "Add a check (#249)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0"]), [("v2.2.0", "c3")])

    def test_tagged_release_is_not_pending(self) -> None:
        commits: Commits = [("c3", "Release v2.2.0 (#250)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0", "v2.2.0"]), [])

    def test_missed_tag_is_cut_by_a_later_run(self) -> None:
        # Two release merges with no tag: the run for c3 was superseded, a later run still finds c2.
        commits: Commits = [("c3", "Release v2.3.0 (#260)"), ("c2", "Release v2.2.0 (#250)"), ("c1", "Release v2.0.0 (#200)")]
        self.assertEqual(
            pending_releases(commits, changelog_for(commits), ["v2.0.0", "v2.1.0"]),
            [("v2.2.0", "c2"), ("v2.3.0", "c3")],
        )

    def test_walk_stops_at_newest_tagged_release(self) -> None:
        # v2.0.0 is untagged in history, but it is older than the tagged v2.1.0, so it is never cut.
        commits: Commits = [("c3", "Release v2.2.0 (#250)"), ("c2", "Release v2.1.0 (#240)"), ("c1", "Release v2.0.0 (#200)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0"]), [("v2.2.0", "c3")])

    def test_missing_changelog_entry_is_skipped(self) -> None:
        commits: Commits = [("c0", "Release v3.0.0")]
        self.assertEqual(pending_releases(commits, lambda sha: "", []), [])

    def test_no_release_commits(self) -> None:
        commits: Commits = [("c2", "Add a check (#241)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), []), [])

    def test_heading_must_match_exactly(self) -> None:
        self.assertFalse(has_heading("## v2.1.00\n", "v2.1.0"))
        self.assertTrue(has_heading("## v2.1.0\n", "v2.1.0"))


class CutTests(unittest.TestCase):
    def test_tag_object_then_ref(self) -> None:
        calls: list[tuple[str, str, dict[str, object]]] = []

        def api(method: str, endpoint: str, body: dict[str, object]) -> dict[str, object]:
            calls.append((method, endpoint, body))
            return {"sha": "tagobj"} if endpoint.endswith("/git/tags") else {}

        cut("branchLeft/github-workflows", "a" * 40, "v2.1.0", api)
        self.assertEqual(calls[0][1], "repos/branchLeft/github-workflows/git/tags")
        self.assertEqual(calls[0][2]["object"], "a" * 40)
        self.assertEqual(calls[0][2]["type"], "commit")
        self.assertEqual(calls[1][1], "repos/branchLeft/github-workflows/git/refs")
        self.assertEqual(calls[1][2], {"ref": "refs/tags/v2.1.0", "sha": "tagobj"})


if __name__ == "__main__":
    unittest.main()
