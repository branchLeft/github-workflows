#!/usr/bin/env python3
"""The trailer grammar of names-issue, against the workspace's own parser. Run:
python3 tools/test_pr_hygiene_ties.py

`pr_hygiene.parse_ties` is a port of the workspace parser `.claude/hooks/ties.py`, the
one parser the merge script uses. Two corpora hold the port to it:

- the unit cases of that parser's own test file, ported as written (`TrailerParser`,
  `TieGrammar`);
- a golden table, each row's answer printed by the workspace parser itself, not
  written by hand: the pull-request-body shapes its other tests found it disagreed
  with, the Markdown link and issue URL forms, and the edges around them.

The last class runs the form-only verdict of names-issue (no read token) over the same
table: a row passes exactly when the parser reads a workspace issue in it.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pr_hygiene as pr  # noqa: E402

HOME = "github-workflows"

# (body, home, refs, closes): the workspace parser's answer for a pull request titled "t".
GOLDEN: List[Tuple[str, str, List[str], List[str]]] = [
    ("Refs branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Closes branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    ("Refs workspace#12", HOME, ["workspace#12"], []),
    ("refs #12", HOME, ["github-workflows#12"], []),
    ("Refs #12", "workspace", ["workspace#12"], []),
    ("Refs #12, #13", "workspace", ["workspace#12", "workspace#13"], []),
    ("Fixes: #12", "workspace", [], ["workspace#12"]),
    ("Resolved #12", "workspace", [], ["workspace#12"]),
    ("Refs https://github.com/branchLeft/workspace/issues/12", HOME, ["workspace#12"], []),
    ("Refs [ISSUE branchLeft/workspace#12](https://example.invalid/x)", HOME,
     ["workspace#12"], []),
    ("Refs [branchLeft/workspace#12](https://github.com/branchLeft/workspace/issues/12)",
     HOME, ["workspace#12"], []),
    ("Refs [ISSUE branchLeft/workspace#12]", HOME, ["workspace#12"], []),
    ("- Refs #12", "workspace", ["workspace#12"], []),
    ("* Closes branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    ("**Refs** #12", "workspace", ["workspace#12"], []),
    ("Closes: branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    ("Plan\n\nMore text\n\nRefs #12\n", "workspace", ["workspace#12"], []),
    ("Refs   branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs\tbranchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs branchLeft/Workspace#12", HOME, ["workspace#12"], []),
    ("Refs BranchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs ISSUE branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs ISSUE #12", "workspace", ["workspace#12"], []),
    # A trailer after prose on the same line, where the first copy of the grammar differed.
    ("Adds the guard. Refs branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Adds the guard. Closes branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    ("Adds the guard. Fixes workspace#12", HOME, [], ["workspace#12"]),
    ("Adds the guard, Refs branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Adds the guard. Refs https://github.com/branchLeft/workspace/issues/12", HOME,
     ["workspace#12"], []),
    ("(Refs branchLeft/workspace#12)", HOME, ["workspace#12"], []),
    ("x Refs branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Plan.\n\nSee notes. Refs [ISSUE branchLeft/workspace#12](https://x/y)", HOME,
     ["workspace#12"], []),
    ("<!-- a --> Refs #12", "workspace", ["workspace#12"], []),
    ("Refs other/repo#1 · branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs other/repo#1. Refs branchLeft/workspace#12", HOME, ["workspace#12"], []),
    ("Refs other/repo#1. Closes branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    ("Refs A/b#1, Closes branchLeft/workspace#12", HOME, [], ["workspace#12"]),
    # What is not a tie: a bare number outside the workspace, another repo or org,
    # a pull request, and text the parser does not read.
    ("Refs #12", HOME, ["github-workflows#12"], []),
    ("Refs other-org/repo#12", HOME, [], []),
    ("Refs https://github.com/other/workspace/issues/12", HOME, [], []),
    ("Refs https://github.com/branchLeft/workspace/pull/12", HOME, [], []),
    ("Refs [PR branchLeft/workspace#12](https://x/y)", HOME, [], []),
    ("Refs branchLeft/workspace#12abc", HOME, [], []),
    ("Refs branchLeft/workspace#", HOME, [], []),
    ("Refs", HOME, [], []),
    ("Refs #", HOME, [], []),
    ("Refs nothing", HOME, [], []),
    ("", HOME, [], []),
    ("This is part of #12 and mentions it in prose", "workspace", [], []),
    ("See branchLeft/workspace#12", HOME, [], []),
    ("Not a Refs #12 line", "workspace", [], []),
    ("Not Closes branchLeft/workspace#12", HOME, [], []),
    ("Adds the guard. Refs #12", "workspace", [], []),
    ("> Refs #12", "workspace", [], []),
    ("```\nRefs #12\n```", "workspace", [], []),
    ("~~~\nRefs #12\n~~~\nbut no tie outside the fence", "workspace", [], []),
    ("<!--\nRefs #12\n-->", "workspace", [], []),
    ("    Refs #12", "workspace", [], []),
    ("\tRefs #12", "workspace", [], []),
    ("`Refs #12`", "workspace", [], []),
    ("``Refs #12``", "workspace", [], []),
    # Quoted, fenced, back-ticked and indented text, each naming a workspace issue in full.
    ("> Refs branchLeft/workspace#12", HOME, [], []),
    ("> Closes https://github.com/branchLeft/workspace/issues/12", HOME, [], []),
    ("```\nRefs branchLeft/workspace#12\n```", HOME, [], []),
    ("~~~\nCloses branchLeft/workspace#12\n~~~\nno tie outside the fence", HOME, [], []),
    ("Adds the `grep Refs branchLeft/workspace#9` rule", HOME, [], []),
    ("Adds the ``grep Closes branchLeft/workspace#9`` rule", HOME, [], []),
    ("Refs branchLeft/workspace#1\n\n```\nRefs branchLeft/workspace#2\n```", HOME,
     ["workspace#1"], []),
    ("    Closes branchLeft/workspace#12", HOME, [], []),
    ("Done. Closes https://github.com/branchLeft/workspace/issues/12", HOME,
     [], ["workspace#12"]),
]


class GoldenGrammar(unittest.TestCase):
    def test_every_row_matches_the_workspace_parser(self) -> None:
        for body, home, refs, closes in GOLDEN:
            with self.subTest(body=body, home=home):
                self.assertEqual(pr.parse_ties("t", body, home), (refs, closes))

    def test_the_table_holds_both_answers(self) -> None:
        reads = {bool(refs or closes) for _, _, refs, closes in GOLDEN}
        self.assertEqual(reads, {True, False})


class FormOnlyNamesIssue(unittest.TestCase):
    """With no read token names-issue checks the trailer's form alone: a row passes
    exactly when the parser reads a workspace issue in it, whatever the issue is."""

    def verdict(self, body: str, home: str) -> pr.Verdict:
        return pr.names_issue_verdict("some-human", "User", "t", body,
                                      "branchLeft/" + home, None)

    def test_a_row_passes_exactly_when_it_names_a_workspace_issue(self) -> None:
        for body, home, refs, closes in GOLDEN:
            named = [key for key in refs + closes if key.startswith(pr.WORKSPACE + "#")]
            with self.subTest(body=body, home=home):
                verdict = self.verdict(body, home)
                self.assertEqual(verdict.status, "pass" if named else "fail")
                if named:
                    self.assertIn(pr.FORM_ONLY, verdict.detail)
                else:
                    self.assertEqual(verdict.detail, pr.NAMES_NO_ISSUE)

    def test_the_passing_text_says_existence_was_not_checked(self) -> None:
        verdict = self.verdict("Refs branchLeft/workspace#12", HOME)
        self.assertEqual(verdict.detail, "names branchLeft/workspace#12; "
                         "form only: existence not checked (no token)")

    def test_a_revert_title_and_a_title_trailer(self) -> None:
        reverted = pr.names_issue_verdict("some-human", "User",
                                          'Revert "X (Refs branchLeft/workspace#5)"', "",
                                          "branchLeft/" + HOME, None)
        self.assertEqual(reverted.status, "fail")
        titled = pr.names_issue_verdict("some-human", "User",
                                        "Fix the parser (Refs branchLeft/workspace#3773)", "",
                                        "branchLeft/" + HOME, None)
        self.assertEqual(titled.status, "pass")

    def test_dependabot_is_exempt_only_as_a_bot(self) -> None:
        bot = pr.names_issue_verdict("dependabot[bot]", "Bot", "bump", "", "branchLeft/x", None)
        self.assertEqual(bot.status, "pass")
        user = pr.names_issue_verdict("dependabot[bot]", "User", "bump", "", "branchLeft/x", None)
        self.assertEqual(user.status, "fail")


# The unit cases of the workspace parser's own test file, ported as written.
class TrailerParser(unittest.TestCase):
    def test_qualified_bare_url_and_several_in_one_trailer(self) -> None:
        body = ("Text that mentions #99 is not a tie.\n\n"
                "Refs branchLeft/workspace#12, #13 and branchLeft/workspace#14\n"
                "Closes https://github.com/branchLeft/workspace/issues/15\n")
        refs, closes = pr.parse_ties("t", body, "workspace")
        self.assertEqual(refs, ["workspace#12", "workspace#13", "workspace#14"])
        self.assertEqual(closes, ["workspace#15"])

    def test_a_bare_reference_is_the_pull_requests_own_repo(self) -> None:
        refs, _ = pr.parse_ties("t", "Refs #4", "shared-infra")
        self.assertEqual(refs, ["shared-infra#4"])

    def test_title_only_tie_and_closing_word_forms(self) -> None:
        refs, closes = pr.parse_ties(
            "Fix the parser (Refs branchLeft/workspace#3773) (#3775)", "", "workspace")
        self.assertEqual((refs, closes), (["workspace#3773"], []))
        for word in ("Fixes", "fixed", "Resolves", "closed", "**Closes:**"):
            _, closes = pr.parse_ties("t", "%s #7" % word, "workspace")
            self.assertEqual(closes, ["workspace#7"], word)

    def test_quoted_fenced_other_org_and_mentions_are_not_ties(self) -> None:
        body = ("> Refs #1\n```\nRefs #2\n```\nRefs other/repo#3\n"
                "See Refs below #4\nrelates to #5\n")
        self.assertEqual(pr.parse_ties("t", body, "workspace"), ([], []))

    def test_the_orgs_three_common_forms_verbatim(self) -> None:
        body = ("Refs [ISSUE branchLeft/workspace#720]"
                "(https://github.com/branchLeft/workspace/issues/720)")
        self.assertEqual(pr.parse_ties("t", body, "x")[0], ["workspace#720"])
        body = "Refs branchLeft/workspace#2786, Refs branchLeft/workspace#2785."
        self.assertEqual(pr.parse_ties("t", body, "x")[0], ["workspace#2785", "workspace#2786"])
        title = "Pin the reusable (Refs workspace#2857, workspace#2695)"
        self.assertEqual(pr.parse_ties(title, "", "github-workflows")[0],
                         ["workspace#2695", "workspace#2857"])

    def test_a_link_list_stops_at_a_word_and_a_pr_link_is_no_tie(self) -> None:
        body = ("Refs [ISSUE branchLeft/workspace#1](u), parent "
                "[ISSUE branchLeft/workspace#2](u)\nRefs [PR branchLeft/x#3](u)")
        self.assertEqual(pr.parse_ties("t", body, "x"), (["workspace#1"], []))

    def test_mentions_in_prose_and_backticks_are_not_ties(self) -> None:
        body = ("Refs branchLeft/workspace#1814 (this is blocked-by "
                "branchLeft/workspace#1234 and more)\n"
                "It adds a check for `Refs branchLeft/workspace#9` lines.")
        self.assertEqual(pr.parse_ties("t", body, "x"), (["workspace#1814"], []))

    def test_a_later_verb_sets_the_kind_after_it(self) -> None:
        self.assertEqual(pr.parse_ties("t", "Closes #12 and fixes #13", "workspace"),
                         ([], ["workspace#12", "workspace#13"]))
        self.assertEqual(pr.parse_ties(
            "t", "Refs branchLeft/workspace#1, Closes branchLeft/workspace#2", "x"),
            (["workspace#1"], ["workspace#2"]))

    def test_a_revert_takes_no_tie_from_its_quoted_title(self) -> None:
        self.assertEqual(pr.parse_ties(
            'Revert "X (Refs branchLeft/workspace#5)"', "", "x"), ([], []))

    def test_quotes_denials_double_backticks_and_comments_are_no_ties(self) -> None:
        for body in ('He said "Closes branchLeft/workspace#7" once',
                     "This is not Closes branchLeft/workspace#7",
                     "It was Previously Fixed branchLeft/workspace#6",
                     "Adds ``Closes branchLeft/workspace#29`` lines",
                     "<!-- Closes branchLeft/workspace#8 -->",
                     "<!--\nCloses #9\n-->"):
            self.assertEqual(pr.parse_ties("t", body, "x"), ([], []), body)
        self.assertEqual(pr.parse_ties(
            "t", "Moves it (Refs branchLeft/workspace#5)", "x")[0], ["workspace#5"])


class TieGrammar(unittest.TestCase):
    """The forms the workspace parser's second review found, and what must not match."""

    def ties(self, body: str) -> Tuple[List[str], List[str]]:
        return pr.parse_ties("t", body, "x")

    def test_a_full_stop_or_a_dot_between_two_trailers(self) -> None:
        self.assertEqual(self.ties(
            "Refs branchLeft/workspace#2348. Refs branchLeft/workspace#243. "
            "Refs only, never Closes."), (["workspace#2348", "workspace#243"], []))
        self.assertEqual(self.ties(
            "Refs branchLeft/workspace#1014 · Refs branchLeft/workspace#1017"),
            (["workspace#1014", "workspace#1017"], []))
        self.assertEqual(self.ties("Refs branchLeft/workspace#5. Companion "
                                   "to PR ghost-platform#315."), (["workspace#5"], []))

    def test_the_kind_word_without_brackets_and_after_prose(self) -> None:
        self.assertEqual(self.ties("Refs ISSUE branchLeft/workspace#1936 (x)"),
                         (["workspace#1936"], []))
        self.assertEqual(self.ties("Moves the check. Refs branchLeft/workspace#1800"),
                         (["workspace#1800"], []))
        self.assertEqual(self.ties("Done here; Closes workspace#7"), ([], ["workspace#7"]))

    def test_what_must_not_match(self) -> None:
        for body in ("It is never Closes.", "see refs branchLeft/workspace#5",
                     "Moves it, Closes #12", "Adds `Closes branchLeft/workspace#5` lines",
                     "`Refs branchLeft/workspace#5`", "    Refs #5", "\tCloses #6"):
            self.assertEqual(self.ties(body), ([], []), body)


if __name__ == "__main__":
    unittest.main()
