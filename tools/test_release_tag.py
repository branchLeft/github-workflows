#!/usr/bin/env python3
"""Unit tests for tools/release_tag.py. Run: python3 tools/test_release_tag.py.

Stdlib only. The sabotage proof is tools/test_release_tag_sabotage.py.
"""

from __future__ import annotations

import unittest

from release_tag import cut, has_heading, plan, version_in_subject

CHANGELOG = "# Changelog\n\n## v2.1.0\n\n### Minor\n\n- Thing.\n"


class SubjectTests(unittest.TestCase):
    def test_release_subject(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0"), "v2.1.0")

    def test_squash_merge_suffix(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0 (#240)"), "v2.1.0")

    def test_other_subjects_refused(self) -> None:
        for subject in ("Release 2.1.0", "Release v2.1", "Fix v2.1.0", "Release v2.1.0 extra"):
            self.assertIsNone(version_in_subject(subject), subject)


class PlanTests(unittest.TestCase):
    def test_release_commit_is_tagged(self) -> None:
        self.assertEqual(plan("Release v2.1.0 (#240)", CHANGELOG, ["v2.0.0"]), "v2.1.0")

    def test_already_tagged_is_skipped(self) -> None:
        self.assertIsNone(plan("Release v2.1.0", CHANGELOG, ["v2.0.0", "v2.1.0"]))

    def test_missing_changelog_entry_is_skipped(self) -> None:
        self.assertIsNone(plan("Release v3.0.0", CHANGELOG, []))

    def test_non_release_commit_is_skipped(self) -> None:
        self.assertIsNone(plan("Add a check (#241)", CHANGELOG, []))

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
