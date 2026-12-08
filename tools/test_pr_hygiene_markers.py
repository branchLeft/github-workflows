#!/usr/bin/env python3
"""Unit tests for the no-inline-markers check. Run: python3 tools/test_pr_hygiene_markers.py

The marker cases are ported from the workspace's tests for its marker list. Each
marker is spelt in pieces below: this file is itself diffed by the rule it tests,
and SelfClean holds every new file to carrying none.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pr_hygiene as pr  # noqa: E402
import pr_hygiene_markers as im  # noqa: E402
import pr_hygiene_review as rev  # noqa: E402

HEAD = "a" * 40
OLD = "b" * 40
BASE = "c" * 40
OWNER_ID = 311375434
OTHER_OWNER_ID = 20224212
POLICY = pr.ReviewPolicy(326212494, 334340710, frozenset({OWNER_ID, OTHER_OWNER_ID}))

CLAUSE_ALLOW = "standards" + "-allow" + "-next-line"
DOCKERFILE = "services/broker/test/live/fixtures/systemd-boot/Dockerfile"
ALLOW_LINE = "# %s CON-4 systemd must be PID 1 as root" % CLAUSE_ALLOW


def dockerfile_patch(with_marker: bool = True) -> str:
    lines = ["@@ -11,7 +11,8 @@",
             " # repo root) so this Dockerfile can COPY the real wrapper",
             " # files, never a copy -- alongside the built bundle.",
             " #",
             "-FROM debian:bookworm-slim"]
    if with_marker:
        lines.append("+" + ALLOW_LINE)
    lines += ["+FROM debian:bookworm-slim@sha256:" + "e" * 64, " ", " RUN apt-get update -qq"]
    return "\n".join(lines)


# (marker name, a sample line carrying it), each spelt in pieces.
SAMPLES = (
    ("standards clause allow", "// " + CLAUSE_ALLOW + " TS-9 a reason"),
    ("standards clause allow", "<!-- " + CLAUSE_ALLOW + " SH-4 shape of the command -->"),
    ("docs-lint line disable", "<!-- docs-lint" + "-disable-next-line DL006 upstream date -->"),
    ("opv-lint line disable", "# opv" + "-disable-next-line OPV001 a fixture host"),
    ("nosec", "run(cmd)  # no" + "sec B602"),
    ("hadolint ignore", "# hado" + "lint ignore=DL3008"),
    ("hadolint ignore", "# hado" + "lint global ignore=DL3002,DL3008"),
    ("gitleaks allow", "key = 'abc'  # gitleaks" + ":allow"),
    ("kics ignore", "# kics-scan " + "ignore-line"),
    ("kics ignore", "# kics-scan " + "ignore-block"),
    ("kics ignore", "# kics-scan " + "disable=a1b2c3"),
    ("semgrep ignore", "x = f()  # no" + "semgrep: rule-id"),
    ("semgrep ignore", "// no" + "semgrep"),
    ("trivy ignore", "#trivy" + ":ignore:AVD-DS-0002"),
)


def row(path: str, patch: Optional[str], status: str = "modified",
        additions: Optional[int] = None, previous: Optional[str] = None,
        deletions: Optional[int] = None) -> pr.FileRow:
    """A file row; the counts of a given patch are its own unless a test says otherwise."""
    if patch is not None:
        added, removed = im.patch_line_counts(patch)
        additions = added if additions is None else additions
        deletions = removed if deletions is None else deletions
    return pr.FileRow(path, status, previous, patch, additions, deletions)


def view(changed: Optional[int] = 1, head: Optional[str] = HEAD,
         base: Optional[str] = BASE) -> pr.PullView:
    return pr.PullView("t", "", "branchleft-agent[bot]", "Bot", [], author_id=1,
                       head_sha=head, base_sha=base, changed_files=changed)


def owner_review(rid: int, state: str, commit: str = HEAD, uid: int = OWNER_ID,
                 login: str = "Rob-branchLeft") -> Dict[str, object]:
    return {"id": rid, "state": state, "commit_id": commit, "body": "",
            "submitted_at": "2026-12-08T10:%02d:00Z" % rid,
            "user": {"login": login, "id": uid, "type": "User"}}


def run(rows: List[pr.FileRow], reviews: Optional[List[Dict[str, object]]] = None,
        texts: Optional[Dict[Tuple[str, str], str]] = None,
        v: Optional[pr.PullView] = None) -> pr.Verdict:
    table = texts or {}

    def read_text(path: str, ref: str) -> Optional[str]:
        return table.get((path, ref))

    def read_reviews() -> Optional[rev.ParsedReviews]:
        if reviews is None:
            raise AssertionError("the reviews should not have been read")
        return rev.parse_reviews(reviews)

    return pr.no_inline_markers_verdict(v or view(len(rows)), rows, read_text, read_reviews,
                                        POLICY)


class EveryMarkerIsRead(unittest.TestCase):
    def test_each_sample_names_its_marker(self) -> None:
        for name, line in SAMPLES:
            with self.subTest(line=line):
                self.assertEqual(im.marker_in(line), name)

    def test_every_listed_marker_has_a_sample(self) -> None:
        sampled = {name for name, _ in SAMPLES}
        for marker in im.INLINE_MARKERS:
            with self.subTest(marker=marker.name):
                self.assertIn(marker.name, sampled)

    def test_the_names_are_distinct(self) -> None:
        names = [m.name for m in im.INLINE_MARKERS]
        self.assertEqual(len(names), len(set(names)))

    def test_the_match_ignores_case(self) -> None:
        for name, line in SAMPLES:
            for changed in (line.upper(), line.title()):
                with self.subTest(line=changed):
                    self.assertEqual(im.marker_in(changed), name)

    def test_the_hadolint_global_form_and_the_plain_form_are_both_read(self) -> None:
        for line in ("# hado" + "lint ignore=DL3002", "#hado" + "lint  global  ignore=DL3002",
                     "# HADO" + "LINT GLOBAL IGNORE=DL3002"):
            with self.subTest(line=line):
                self.assertEqual(im.marker_in(line), "hadolint ignore")
        self.assertIsNone(im.marker_in("# hado" + "lint shell=bash"))

    def test_code_quality_allows_are_not_markers(self) -> None:
        for line in ("import x  # no" + "qa: E402", "x = 1  # no" + "qa",
                     "# ruff: no" + "qa: F401", "y = f()  # type" + ": ignore[call-arg]",
                     "# mypy" + ": ignore-errors", "z = g()  # pyright" + ": ignore",
                     "# pylint" + ": disable=unused-import", "# pragma" + ": no cover",
                     "// eslint" + "-disable-next-line no-console", "/* eslint" + "-disable */",
                     "// @ts" + "-ignore", "# shell" + "check disable=SC2086",
                     "# yaml" + "lint disable-line rule:line-length"):
            with self.subTest(line=line):
                self.assertIsNone(im.marker_in(line))

    def test_a_line_that_only_talks_about_a_marker_is_not_one(self) -> None:
        for line in ("the word no" + "sec in a sentence", "see the no" + "sec docs",
                     "a type" + ": ignore mention without a comment leader",
                     "eslint" + "-disable named in prose",
                     "FROM debian:bookworm-slim@sha256:" + "a" * 64,
                     "x = 1  # a plain comment", "standards" + "-audit.sh reports exemptions",
                     "# shell" + "check is run in CI", ""):
            with self.subTest(line=line):
                self.assertIsNone(im.marker_in(line))


class AddedLinesOnly(unittest.TestCase):
    def test_the_line_number_is_the_new_files(self) -> None:
        hits = im.added_marker_hits(DOCKERFILE, dockerfile_patch())
        self.assertEqual(hits, [(DOCKERFILE, 14, "standards clause allow")])

    def test_a_second_hunk_restarts_the_count_at_its_header(self) -> None:
        patch = "\n".join(["@@ -1,2 +1,2 @@", " a", "+b", "@@ -40,2 +41,3 @@", " c", "-d",
                           "+e  # no" + "sec", " f"])
        self.assertEqual(im.added_marker_hits("m.py", patch), [("m.py", 42, "nosec")])

    def test_a_removed_or_unchanged_marker_is_not_an_addition(self) -> None:
        patch = "\n".join(["@@ -1,3 +1,2 @@", " keep  # no" + "sec", "-gone  # no" + "sec",
                           "+new = 1"])
        self.assertEqual(im.added_marker_hits("m.py", patch), [])

    def test_the_no_newline_note_is_not_a_line(self) -> None:
        patch = "\n".join(["@@ -1 +1,2 @@", " a", "+b  # no" + "sec",
                           "\\ No newline at end of file"])
        self.assertEqual(im.added_marker_hits("m.py", patch), [("m.py", 2, "nosec")])

    def test_a_separator_python_honours_does_not_hide_a_line(self) -> None:
        patch = "@@ -0,0 +1,2 @@\n+a\x0b+b  # no" + "sec\n+c"
        self.assertEqual(im.added_marker_hits("m.py", patch), [("m.py", 1, "nosec")])

    def test_the_text_comparison_counts_each_line(self) -> None:
        text = "a\nx  # no" + "sec\nx  # no" + "sec\ny\n"
        self.assertEqual(im.text_marker_lines(text), {"x  # no" + "sec": 2})

    def test_the_hit_list_names_file_line_and_marker_and_caps_at_ten(self) -> None:
        text = im.hits_text([("f%d.py" % n, n, "nosec") for n in range(1, 13)])
        self.assertIn("f1.py:1 carries nosec", text)
        self.assertIn("f10.py:10 carries nosec", text)
        self.assertNotIn("f11.py", text)
        self.assertIn("and 2 more", text)


class Verdicts(unittest.TestCase):
    def test_the_replayed_diff_with_a_clause_allow_fails(self) -> None:
        v = run([row(DOCKERFILE, dockerfile_patch())], reviews=[])
        self.assertEqual(v.status, "fail")
        self.assertIn(DOCKERFILE + ":14", v.detail)
        self.assertIn("standards clause allow", v.detail)

    def test_the_same_diff_without_the_marker_passes_and_reads_no_reviews(self) -> None:
        v = run([row(DOCKERFILE, dockerfile_patch(with_marker=False))])
        self.assertEqual(v.status, "pass")

    def test_with_the_marker_list_emptied_the_first_case_passes(self) -> None:
        rows = [row(DOCKERFILE, dockerfile_patch())]
        self.assertEqual(run(rows, reviews=[]).status, "fail")
        with mock.patch.object(im, "INLINE_MARKERS", ()):
            self.assertEqual(run(rows).status, "pass")

    def test_every_sample_fails_in_a_diff(self) -> None:
        for name, line in SAMPLES:
            with self.subTest(marker=name, line=line):
                v = run([row("a/b.txt", "@@ -1 +1,2 @@\n x\n+" + line)], reviews=[])
                self.assertEqual(v.status, "fail")
                self.assertIn("a/b.txt:2 carries " + name, v.detail)

    def test_a_diff_adding_a_noqa_or_a_type_ignore_passes(self) -> None:
        patch = "\n".join(["@@ -1,2 +1,4 @@", " import os", "+import sys  # no" + "qa: F401",
                           "+value = os.environ  # type" + ": ignore[attr-defined]", " print(os)"])
        self.assertEqual(run([row("a.py", patch, additions=2)]).status, "pass")

    def test_a_removed_file_adds_nothing(self) -> None:
        patch = "@@ -1 +0,0 @@\n-x  # no" + "sec"
        self.assertEqual(run([row("a.py", patch, "removed", 0)]).status, "pass")

    def test_a_file_with_no_additions_and_no_patch_adds_nothing(self) -> None:
        self.assertEqual(run([row("img.png", None, additions=0)]).status, "pass")

    def test_a_file_with_no_patch_is_compared_whole_against_its_base(self) -> None:
        old = "a\nb  # no" + "sec\n"
        clean = "a\nb  # no" + "sec\nc\n"
        dirty = clean + "d  # no" + "sec\n"
        patchless = row("big.py", None, additions=5)
        self.assertEqual(run([patchless], texts={("big.py", HEAD): clean,
                                                 ("big.py", BASE): old}).status, "pass")
        v = run([patchless], reviews=[], texts={("big.py", HEAD): dirty, ("big.py", BASE): old})
        self.assertEqual(v.status, "fail")
        self.assertIn("big.py:0 carries nosec", v.detail)

    def test_a_new_file_with_no_patch_is_read_at_the_head_alone(self) -> None:
        v = run([row("new.py", None, "added", 9)], reviews=[],
                texts={("new.py", HEAD): "x  # no" + "sec\n"})
        self.assertEqual(v.status, "fail")

    def test_a_file_with_no_patch_that_cannot_be_read_is_refused(self) -> None:
        v = run([row("big.py", None, additions=5)])
        self.assertEqual(v.status, "refused")
        self.assertIn("could not read big.py", v.detail)

    def test_a_base_that_cannot_be_read_is_refused(self) -> None:
        v = run([row("big.py", None, additions=5)],
                texts={("big.py", HEAD): "x  # no" + "sec\n"})
        self.assertEqual(v.status, "refused")

    def test_a_renamed_file_with_no_patch_is_compared_to_its_old_name(self) -> None:
        old = "x  # no" + "sec\n"
        v = run([row("new.py", None, "renamed", 4, previous="old.py")],
                texts={("new.py", HEAD): old, ("old.py", BASE): old})
        self.assertEqual(v.status, "pass")

    def test_a_file_list_shorter_than_the_count_is_refused(self) -> None:
        v = run([row("a.py", "@@ -1 +1 @@\n+x")], v=view(changed=2))
        self.assertEqual(v.status, "refused")
        self.assertIn("incomplete", v.detail)

    def test_an_unknown_file_count_or_head_is_refused(self) -> None:
        rows = [row("a.py", "@@ -1 +1 @@\n+x")]
        self.assertEqual(run(rows, v=view(changed=None)).status, "refused")
        self.assertEqual(run(rows, v=view(head=None)).status, "refused")


class CutShortPatch(unittest.TestCase):
    """GitHub may send a patch that shows fewer lines than the file changed."""

    SHORT = "@@ -1 +1 @@\n+x = 1"

    def test_a_patch_shorter_than_its_additions_needs_the_owners_approval(self) -> None:
        v = run([row("a.py", self.SHORT, additions=5000)], reviews=[])
        self.assertEqual(v.status, "fail")
        self.assertIn("too large to read in full", v.detail)
        self.assertIn("a.py", v.detail)
        self.assertIn("approve head", v.detail)

    def test_a_patch_shorter_than_its_deletions_needs_the_owners_approval(self) -> None:
        v = run([row("a.py", self.SHORT, deletions=40)], reviews=[])
        self.assertEqual(v.status, "fail")

    def test_a_patch_with_unknown_counts_is_unverified(self) -> None:
        unknown = pr.FileRow("a.py", "modified", None, self.SHORT, None, None)
        self.assertEqual(run([unknown], reviews=[]).status, "fail")

    def test_the_owners_approval_at_the_head_clears_it(self) -> None:
        v = run([row("a.py", self.SHORT, additions=5000)], reviews=[owner_review(1, "APPROVED")])
        self.assertEqual(v.status, "pass")

    def test_an_owner_approval_of_an_older_head_does_not_clear_it(self) -> None:
        v = run([row("a.py", self.SHORT, additions=5000)],
                reviews=[owner_review(1, "APPROVED", commit=OLD)])
        self.assertEqual(v.status, "fail")

    def test_a_patch_that_matches_its_counts_is_read_and_passes(self) -> None:
        self.assertEqual(run([row("a.py", self.SHORT)]).status, "pass")

    def test_the_counts_ignore_the_no_newline_note_and_context_lines(self) -> None:
        patch = "@@ -1,2 +1,2 @@\n a\n-b\n+c\n\\ No newline at end of file"
        self.assertEqual(im.patch_line_counts(patch), (1, 1))

    def test_a_cut_short_patch_and_a_marker_are_both_named(self) -> None:
        rows = [row("a.py", self.SHORT, additions=5000), row(DOCKERFILE, dockerfile_patch())]
        v = run(rows, reviews=[], v=view(changed=2))
        self.assertIn("too large", v.detail)
        self.assertIn(DOCKERFILE + ":14", v.detail)


class OwnerApproval(unittest.TestCase):
    ROWS = [row(DOCKERFILE, dockerfile_patch())]

    def test_an_owner_approval_at_the_head_passes(self) -> None:
        for uid, login in ((OWNER_ID, "Rob-branchLeft"), (OTHER_OWNER_ID, "RobMurray98")):
            with self.subTest(login=login):
                v = run(self.ROWS, reviews=[owner_review(1, "APPROVED", uid=uid, login=login)])
                self.assertEqual(v.status, "pass")
                self.assertIn(login, v.detail)

    def test_an_owner_is_recognised_by_id_whatever_the_login_now_is(self) -> None:
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED", login="renamed")])
        self.assertEqual(v.status, "pass")

    def test_an_approval_by_the_owners_login_with_another_id_does_not_count(self) -> None:
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED", uid=999)])
        self.assertEqual(v.status, "fail")

    def test_an_owner_approval_of_an_older_head_does_not_count(self) -> None:
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED", commit=OLD)])
        self.assertEqual(v.status, "fail")
        self.assertIn(HEAD[:8], v.detail)

    def test_an_approval_by_someone_else_does_not_count(self) -> None:
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED", uid=7, login="someone")])
        self.assertEqual(v.status, "fail")

    def test_a_bot_with_the_owners_id_is_not_the_owner(self) -> None:
        bot = owner_review(1, "APPROVED")
        bot["user"] = {"login": "Rob-branchLeft", "id": OWNER_ID, "type": "Bot"}
        self.assertEqual(run(self.ROWS, reviews=[bot]).status, "fail")

    def test_an_unreadable_owner_review_is_refused_not_ignored(self) -> None:
        broken = owner_review(2, "CHANGES_REQUESTED")
        broken["commit_id"] = None
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED"), broken])
        self.assertEqual(v.status, "refused")

    def test_an_unreadable_review_by_a_stranger_is_ignored(self) -> None:
        broken = owner_review(2, "CHANGES_REQUESTED", uid=7, login="stranger")
        broken["commit_id"] = None
        v = run(self.ROWS, reviews=[owner_review(1, "APPROVED"), broken])
        self.assertEqual(v.status, "pass")

    def test_a_later_change_request_or_dismissal_withdraws_the_approval(self) -> None:
        for state in ("CHANGES_REQUESTED", "DISMISSED"):
            with self.subTest(state=state):
                v = run(self.ROWS, reviews=[owner_review(1, "APPROVED"), owner_review(2, state)])
                self.assertEqual(v.status, "fail")

    def test_the_second_owner_account_can_approve_after_the_first_asked_for_changes(self) -> None:
        v = run(self.ROWS, reviews=[owner_review(1, "CHANGES_REQUESTED"),
                                    owner_review(2, "APPROVED", uid=OTHER_OWNER_ID,
                                                 login="RobMurray98")])
        self.assertEqual(v.status, "pass")

    def test_the_approval_is_the_latest_by_submission_time(self) -> None:
        late = owner_review(10, "CHANGES_REQUESTED")
        late["submitted_at"] = "2026-12-08T10:30:00Z"
        early = owner_review(11, "APPROVED")
        early["submitted_at"] = "2026-12-08T10:00:00Z"
        self.assertEqual(run(self.ROWS, reviews=[late, early]).status, "fail")

    def test_unreadable_reviews_are_refused_when_a_marker_is_added(self) -> None:
        v = pr.no_inline_markers_verdict(view(), self.ROWS, lambda p, r: None, lambda: None,
                                         POLICY)
        self.assertEqual(v.status, "refused")

    def test_the_failure_names_the_fix(self) -> None:
        v = run(self.ROWS, reviews=[])
        self.assertIn("Remove the marker", v.detail)
        self.assertIn("Rob-branchLeft".casefold(), v.detail.casefold())


class Pagination(unittest.TestCase):
    def pager(self, sizes: List[int]) -> Tuple[Callable[[str, str], Optional[object]], List[str]]:
        seen: List[str] = []

        def fetch(url: str, token: str) -> Optional[object]:
            seen.append(url)
            index = len(seen) - 1
            if index >= len(sizes):
                return None
            return [{"n": index}] * sizes[index]

        return fetch, seen

    def test_pages_are_read_until_a_short_one(self) -> None:
        fetch, seen = self.pager([100, 100, 7])
        got = pr.fetch_pages("https://x/files", "t", fetch)
        assert got is not None
        self.assertEqual(len(got), 207)
        self.assertIn("per_page=100&page=3", seen[2])

    def test_an_unreadable_page_is_none(self) -> None:
        fetch, _ = self.pager([100])
        self.assertIsNone(pr.fetch_pages("https://x/files", "t", fetch))

    def test_a_listing_longer_than_the_cap_is_none_not_truncated(self) -> None:
        fetch, _ = self.pager([100] * 5)
        self.assertIsNone(pr.fetch_pages("https://x/files", "t", fetch, max_pages=3))

    def test_a_non_list_page_is_none(self) -> None:
        self.assertIsNone(pr.fetch_pages("https://x/f", "t", lambda u, t: {"message": "no"}))

    def test_the_query_joiner_follows_the_url(self) -> None:
        fetch, seen = self.pager([1])
        pr.fetch_pages("https://x/f?state=all", "t", fetch)
        self.assertIn("state=all&per_page=100&page=1", seen[0])


class SelfClean(unittest.TestCase):
    """The files this change adds carry no marker, or the pull request that lands
    them would fail the check it adds."""

    def test_the_new_files_carry_none(self) -> None:
        root = HERE.parent
        names = [HERE / "pr_hygiene.py", HERE / "pr_hygiene_markers.py",
                 HERE / "pr_hygiene_review.py", HERE / "pr-hygiene.md",
                 root / ".github" / "workflows" / "pr-hygiene.yml"]
        names += sorted(HERE.glob("test_pr_hygiene*.py"))
        for path in names:
            for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
                with self.subTest(path=path.name, line=number):
                    self.assertIsNone(im.marker_in(line), line)


if __name__ == "__main__":
    unittest.main()
