#!/usr/bin/env python3
"""Unit tests for tools/pr-hygiene.py. Run: python3 tools/test_pr_hygiene.py"""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest import mock

HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("pr_hygiene", HERE / "pr-hygiene.py")
assert _SPEC is not None and _SPEC.loader is not None
pr: ModuleType = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pr)

BOM = "﻿"


class NamesIssuePositive(unittest.TestCase):
    def test_refs_with_org_and_repo_passes(self) -> None:
        self.assertEqual(pr.names_issue("Refs branchLeft/workspace#4560"), ["branchLeft/workspace#4560"])

    def test_each_closing_keyword_passes(self) -> None:
        for keyword in ("Closes", "Fixes", "Resolves"):
            with self.subTest(keyword=keyword):
                self.assertTrue(pr.names_issue("%s branchLeft/workspace#1" % keyword))

    def test_keyword_is_case_insensitive(self) -> None:
        for keyword in ("REFS", "refs", "cLoSeS"):
            with self.subTest(keyword=keyword):
                self.assertTrue(pr.names_issue("%s branchLeft/workspace#7" % keyword))

    def test_colon_after_keyword_passes(self) -> None:
        self.assertTrue(pr.names_issue("Refs: branchLeft/workspace#7"))

    def test_reference_on_a_later_line_passes(self) -> None:
        body = "Summary of the change.\n\nIt does two things.\n\nRefs branchLeft/workspace#4560\n"
        self.assertTrue(pr.names_issue(body))

    def test_crlf_line_endings_pass(self) -> None:
        self.assertTrue(pr.names_issue("Summary\r\n\r\nRefs branchLeft/workspace#4560\r\n"))

    def test_reference_after_a_comment_on_the_same_line_passes(self) -> None:
        self.assertTrue(pr.names_issue("<!-- note --> Refs branchLeft/workspace#4560"))

    def test_reference_before_a_comment_on_the_same_line_passes(self) -> None:
        self.assertTrue(pr.names_issue("Refs branchLeft/workspace#4560 <!-- note -->"))


class NamesIssueNegative(unittest.TestCase):
    def test_empty_and_missing_bodies_fail(self) -> None:
        self.assertEqual(pr.names_issue(""), [])
        self.assertEqual(pr.names_issue(BOM), [])

    def test_bare_hash_number_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("Refs #4560"), [])
        self.assertEqual(pr.names_issue("Closes #4560"), [])

    def test_keyword_without_a_number_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("Refs branchLeft/workspace"), [])

    def test_number_without_a_keyword_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("See branchLeft/workspace#4560"), [])
        self.assertEqual(pr.names_issue("Mentions branchLeft/workspace#4560"), [])

    def test_zero_or_leading_zero_number_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("Refs branchLeft/workspace#0"), [])
        self.assertEqual(pr.names_issue("Refs branchLeft/workspace#04560x"), [])

    def test_keyword_glued_to_a_word_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("prerefs branchLeft/workspace#4560"), [])

    def test_number_with_trailing_word_characters_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("Refs branchLeft/workspace#4560a"), [])

    def test_reference_inside_a_backtick_fence_does_not_count(self) -> None:
        body = "Example:\n```\nRefs branchLeft/workspace#4560\n```\n"
        self.assertEqual(pr.names_issue(body), [])

    def test_reference_inside_a_tilde_fence_does_not_count(self) -> None:
        body = "~~~yaml\nRefs branchLeft/workspace#4560\n~~~\n"
        self.assertEqual(pr.names_issue(body), [])

    def test_reference_inside_a_longer_fence_does_not_count(self) -> None:
        body = "````\n```\nRefs branchLeft/workspace#4560\n```\n````\n"
        self.assertEqual(pr.names_issue(body), [])

    def test_fence_closed_by_a_shorter_run_does_not_end_it(self) -> None:
        body = "````\nRefs branchLeft/workspace#4560\n```\nRefs branchLeft/workspace#4561\n````\n"
        self.assertEqual(pr.names_issue(body), [])

    def test_unclosed_fence_hides_the_rest_of_the_body(self) -> None:
        body = "```\nRefs branchLeft/workspace#4560\n"
        self.assertEqual(pr.names_issue(body), [])

    def test_reference_inside_an_html_comment_does_not_count(self) -> None:
        self.assertEqual(pr.names_issue("<!-- Refs branchLeft/workspace#4560 -->"), [])

    def test_reference_inside_a_multi_line_html_comment_does_not_count(self) -> None:
        body = "<!--\nRefs branchLeft/workspace#4560\n-->\nno link here"
        self.assertEqual(pr.names_issue(body), [])

    def test_unclosed_html_comment_hides_the_rest_of_the_body(self) -> None:
        self.assertEqual(pr.names_issue("<!--\nRefs branchLeft/workspace#4560\n"), [])

    def test_fence_text_inside_a_comment_does_not_hide_a_later_reference(self) -> None:
        # The fence marker is comment text, not a fence, so the reference
        # after the comment closes must still count.
        body = "<!-- ```\n--> Refs branchLeft/workspace#4560\n"
        self.assertTrue(pr.names_issue(body))


class BypassFixtures(unittest.TestCase):
    def test_byte_order_mark_before_the_keyword_still_passes(self) -> None:
        self.assertTrue(pr.names_issue(BOM + "Refs branchLeft/workspace#4560\n"))

    def test_byte_order_mark_then_other_case_still_passes(self) -> None:
        self.assertTrue(pr.names_issue(BOM + "REFS branchLeft/workspace#4560\n"))

    def test_byte_order_mark_does_not_hide_a_fenced_reference(self) -> None:
        self.assertEqual(pr.names_issue(BOM + "```\nRefs branchLeft/workspace#4560\n```\n"), [])

    def test_non_breaking_space_between_keyword_and_reference_passes(self) -> None:
        self.assertTrue(pr.names_issue("Refs branchLeft/workspace#4560"))

    def test_bare_number_next_to_a_real_one_does_not_bypass(self) -> None:
        self.assertEqual(pr.names_issue("Refs #4560\nRefs"), [])


class OwnerDecisionLabels(unittest.TestCase):
    def test_no_owner_label_passes(self) -> None:
        self.assertEqual(pr.blocking_labels(["bug", "docs"], ["needs-rob-judgment"]), [])

    def test_default_label_blocks(self) -> None:
        self.assertEqual(
            pr.blocking_labels(["bug", "needs-rob-judgment"], ["needs-rob-judgment", "owner:decision"]),
            ["needs-rob-judgment"],
        )

    def test_second_default_label_blocks(self) -> None:
        self.assertEqual(
            pr.blocking_labels(["owner:decision"], ["needs-rob-judgment", "owner:decision"]),
            ["owner:decision"],
        )

    def test_label_match_ignores_case(self) -> None:
        self.assertEqual(pr.blocking_labels(["Needs-Rob-Judgment"], ["needs-rob-judgment"]), ["Needs-Rob-Judgment"])

    def test_label_must_match_exactly(self) -> None:
        self.assertEqual(pr.blocking_labels(["needs-rob-judgment-later"], ["needs-rob-judgment"]), [])

    def test_parse_labels_accepts_an_empty_array(self) -> None:
        self.assertEqual(pr.parse_labels("[]"), [])

    def test_parse_labels_refuses_non_json(self) -> None:
        with self.assertRaises(ValueError):
            pr.parse_labels("not json")

    def test_parse_labels_refuses_a_non_array(self) -> None:
        with self.assertRaises(ValueError):
            pr.parse_labels('{"name": "x"}')

    def test_parse_labels_refuses_a_non_string_item(self) -> None:
        with self.assertRaises(ValueError):
            pr.parse_labels('[{"name": "x"}]')

    def test_parse_owner_labels_splits_and_trims(self) -> None:
        self.assertEqual(pr.parse_owner_labels(" a , b ,,c "), ["a", "b", "c"])

    def test_empty_owner_list_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            pr.parse_owner_labels(" , ")


class MainEntryPoint(unittest.TestCase):
    def run_main(self, argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            code = pr.main(argv)
        return code, out.getvalue()

    def test_names_issue_passes_from_env(self) -> None:
        code, out = self.run_main(["names-issue"], {"PR_BODY": "Refs branchLeft/workspace#4560"})
        self.assertEqual(code, 0)
        self.assertIn("PASS names-issue", out)

    def test_names_issue_fails_from_env(self) -> None:
        code, out = self.run_main(["names-issue"], {"PR_BODY": "Refs #4560"})
        self.assertEqual(code, 1)
        self.assertIn("FAIL names-issue", out)

    def test_names_issue_with_no_body_variable_fails(self) -> None:
        code, _ = self.run_main(["names-issue"], {})
        self.assertEqual(code, 1)

    def test_owner_label_check_passes_without_label(self) -> None:
        env = {"PR_LABELS": '["bug"]', "OWNER_LABELS": "needs-rob-judgment,owner:decision"}
        code, out = self.run_main(["owner-decision-label"], env)
        self.assertEqual(code, 0)
        self.assertIn("PASS owner-decision-label", out)

    def test_owner_label_check_fails_on_label(self) -> None:
        env = {"PR_LABELS": '["owner:decision"]', "OWNER_LABELS": "needs-rob-judgment,owner:decision"}
        code, out = self.run_main(["owner-decision-label"], env)
        self.assertEqual(code, 1)
        self.assertIn("owner:decision", out)

    def test_missing_owner_list_is_refused_not_passed(self) -> None:
        code, _ = self.run_main(["owner-decision-label"], {"PR_LABELS": "[]"})
        self.assertEqual(code, 2)

    def test_malformed_labels_are_refused_not_passed(self) -> None:
        code, _ = self.run_main(
            ["owner-decision-label"], {"PR_LABELS": "oops", "OWNER_LABELS": "needs-rob-judgment"}
        )
        self.assertEqual(code, 2)

    def test_unknown_check_name_is_refused(self) -> None:
        code, _ = self.run_main(["nonsense"], {})
        self.assertEqual(code, 2)

    def test_no_check_name_is_refused(self) -> None:
        code, _ = self.run_main([], {})
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
