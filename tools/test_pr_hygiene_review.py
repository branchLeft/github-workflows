#!/usr/bin/env python3
"""Unit tests for the reviewer-approval check. Run: python3 tools/test_pr_hygiene_review.py

The rules mirror the workspace merge script's review gate. Each case is a pure
call over a pull request object and a reviews list; no network.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pr_hygiene as pr  # noqa: E402
import pr_hygiene_review as rev  # noqa: E402

AGENT = 326212494
REVIEWER = 334340710
HEAD = "a" * 40
OLD = "b" * 40
OWNERS = frozenset({"rob-branchleft", "robmurray98"})
POLICY = pr.ReviewPolicy(AGENT, REVIEWER, OWNERS)


def review(rid: int, state: str, commit: str = HEAD, login: str = "branchleft-reviewer[bot]",
           uid: int = REVIEWER, utype: str = "Bot") -> Dict[str, object]:
    return {"id": rid, "state": state, "commit_id": commit,
            "user": {"login": login, "id": uid, "type": utype}}


def reviews_of(*entries: Dict[str, object]) -> Optional[List[rev.Review]]:
    return rev.parse_reviews(list(entries))


def pull(login: str = "branchleft-agent[bot]", uid: Optional[int] = AGENT, utype: str = "Bot",
         head: Optional[str] = HEAD) -> pr.PullView:
    return pr.PullView("t", "", login, utype, [], author_id=uid, head_sha=head)


def verdict(view: pr.PullView, *entries: Dict[str, object],
            policy: pr.ReviewPolicy = POLICY) -> pr.Verdict:
    return pr.reviewer_approval_verdict(view, lambda: reviews_of(*entries), policy)


def no_read() -> Optional[List[rev.Review]]:
    raise AssertionError("the reviews should not have been read")


class AgentAuthored(unittest.TestCase):
    def test_an_approval_at_the_current_head_passes(self) -> None:
        self.assertEqual(verdict(pull(), review(1, "APPROVED")).status, "pass")

    def test_no_review_at_all_fails_and_names_the_fix(self) -> None:
        v = verdict(pull())
        self.assertEqual(v.status, "fail")
        self.assertIn("ask for a review", v.detail)

    def test_an_approval_of_an_older_head_fails(self) -> None:
        v = verdict(pull(), review(1, "APPROVED", commit=OLD))
        self.assertEqual(v.status, "fail")
        self.assertIn(OLD[:8], v.detail)
        self.assertIn(HEAD[:8], v.detail)

    def test_a_later_change_request_fails(self) -> None:
        v = verdict(pull(), review(1, "APPROVED"), review(2, "CHANGES_REQUESTED"))
        self.assertEqual(v.status, "fail")
        self.assertIn("CHANGES_REQUESTED", v.detail)

    def test_an_approval_after_a_change_request_passes(self) -> None:
        v = verdict(pull(), review(1, "CHANGES_REQUESTED", commit=OLD), review(2, "APPROVED"))
        self.assertEqual(v.status, "pass")

    def test_a_later_comment_does_not_undo_an_approval(self) -> None:
        v = verdict(pull(), review(1, "APPROVED"), review(2, "COMMENTED"))
        self.assertEqual(v.status, "pass")

    def test_a_dismissed_approval_is_not_an_approval(self) -> None:
        self.assertEqual(verdict(pull(), review(1, "DISMISSED")).status, "fail")

    def test_the_order_is_the_review_id_not_the_listing_order(self) -> None:
        v = verdict(pull(), review(2, "CHANGES_REQUESTED"), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")

    def test_an_approval_by_another_bot_does_not_count(self) -> None:
        v = verdict(pull(), review(1, "APPROVED", login="other[bot]", uid=1))
        self.assertEqual(v.status, "fail")

    def test_a_user_with_the_reviewers_id_is_not_the_reviewer(self) -> None:
        v = verdict(pull(), review(1, "APPROVED", utype="User"))
        self.assertEqual(v.status, "fail")

    def test_a_user_named_like_the_reviewer_is_not_the_reviewer(self) -> None:
        v = verdict(pull(), review(1, "APPROVED", uid=42, utype="User"))
        self.assertEqual(v.status, "fail")

    def test_a_user_with_the_agents_id_is_not_the_agent(self) -> None:
        v = verdict(pull(utype="User"), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")

    def test_the_reviewer_cannot_review_for_the_author_app_only_by_login(self) -> None:
        v = verdict(pull(uid=999), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")


class OtherAuthors(unittest.TestCase):
    def test_an_owner_account_passes_without_reading_reviews(self) -> None:
        for login in ("Rob-branchLeft", "RobMurray98", "robmurray98"):
            with self.subTest(login=login):
                v = pr.reviewer_approval_verdict(pull(login, 1, "User"), no_read, POLICY)
                self.assertEqual(v.status, "pass")

    def test_a_bot_named_like_an_owner_is_not_the_owner(self) -> None:
        v = pr.reviewer_approval_verdict(pull("Rob-branchLeft", 1, "Bot"), no_read, POLICY)
        self.assertEqual(v.status, "fail")

    def test_another_person_fails(self) -> None:
        v = verdict(pull("someone", 7, "User"), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")
        self.assertIn("someone", v.detail)

    def test_the_reviewer_app_cannot_author_a_pull_request_it_approves(self) -> None:
        v = verdict(pull("branchleft-reviewer[bot]", REVIEWER), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")

    def test_dependabot_needs_the_reviewer_by_default(self) -> None:
        dep = pull("dependabot[bot]", pr.DEPENDABOT_BOT_ID)
        self.assertEqual(verdict(dep, review(1, "APPROVED")).status, "pass")
        self.assertEqual(verdict(dep).status, "fail")

    def test_dependabot_can_be_exempted_by_the_caller(self) -> None:
        dep = pull("dependabot[bot]", pr.DEPENDABOT_BOT_ID)
        policy = pr.ReviewPolicy(AGENT, REVIEWER, OWNERS, dependabot_needs_reviewer=False)
        v = pr.reviewer_approval_verdict(dep, no_read, policy)
        self.assertEqual(v.status, "pass")

    def test_a_user_named_dependabot_is_not_dependabot(self) -> None:
        for fake in (pull("dependabot[bot]", pr.DEPENDABOT_BOT_ID, "User"),
                     pull("dependabot[bot]", 5, "Bot"),
                     pull("dependabot-fan[bot]", pr.DEPENDABOT_BOT_ID, "Bot")):
            with self.subTest(author=fake.author_login):
                exempt = pr.ReviewPolicy(AGENT, REVIEWER, OWNERS, dependabot_needs_reviewer=False)
                v = pr.reviewer_approval_verdict(fake, no_read, exempt)
                self.assertEqual(v.status, "fail")


class Refusals(unittest.TestCase):
    def test_unreadable_reviews_are_refused(self) -> None:
        v = pr.reviewer_approval_verdict(pull(), lambda: None, POLICY)
        self.assertEqual(v.status, "refused")

    def test_a_missing_head_is_refused(self) -> None:
        self.assertEqual(verdict(pull(head=None), review(1, "APPROVED")).status, "refused")

    def test_a_missing_author_id_is_refused(self) -> None:
        self.assertEqual(verdict(pull(uid=None), review(1, "APPROVED")).status, "refused")


class ParseReviews(unittest.TestCase):
    def test_a_pending_review_is_dropped(self) -> None:
        got = reviews_of(review(1, "PENDING"), review(2, "APPROVED"))
        assert got is not None
        self.assertEqual([r.review_id for r in got], [2])

    def test_an_unexpected_shape_is_none(self) -> None:
        self.assertIsNone(rev.parse_reviews({"not": "a list"}))
        self.assertIsNone(rev.parse_reviews(["x"]))
        self.assertIsNone(reviews_of(review(1, "SURPRISE")))
        self.assertIsNone(reviews_of(review(1, "APPROVED", commit="")))
        self.assertIsNone(rev.parse_reviews([{"id": True, "state": "APPROVED", "commit_id": HEAD,
                                              "user": {"login": "a", "id": 1, "type": "User"}}]))
        self.assertIsNone(rev.parse_reviews([{"id": 1, "state": "APPROVED", "commit_id": HEAD,
                                              "user": None}]))


class PolicyFromEnv(unittest.TestCase):
    def test_a_blank_environment_is_the_defaults(self) -> None:
        policy = pr.policy_from_env({})
        assert policy is not None
        self.assertEqual((policy.agent_bot_id, policy.reviewer_bot_id), (AGENT, REVIEWER))
        self.assertEqual(policy.owner_accounts, OWNERS)
        self.assertTrue(policy.dependabot_needs_reviewer)

    def test_the_inputs_override_the_defaults(self) -> None:
        policy = pr.policy_from_env({"PR_HYGIENE_AGENT_BOT_ID": "11",
                                     "PR_HYGIENE_REVIEWER_BOT_ID": "22",
                                     "PR_HYGIENE_OWNER_ACCOUNTS": "Alice, Bob",
                                     "PR_HYGIENE_DEPENDABOT_NEEDS_REVIEWER": "false"})
        assert policy is not None
        self.assertEqual((policy.agent_bot_id, policy.reviewer_bot_id), (11, 22))
        self.assertEqual(policy.owner_accounts, frozenset({"alice", "bob"}))
        self.assertFalse(policy.dependabot_needs_reviewer)

    def test_a_malformed_input_is_none_never_a_default(self) -> None:
        for env in ({"PR_HYGIENE_AGENT_BOT_ID": "abc"}, {"PR_HYGIENE_REVIEWER_BOT_ID": "-1"},
                    {"PR_HYGIENE_AGENT_BOT_ID": "0"},
                    {"PR_HYGIENE_DEPENDABOT_NEEDS_REVIEWER": "maybe"}):
            with self.subTest(env=env):
                self.assertIsNone(pr.policy_from_env(env))

    def test_the_default_ids_are_the_bot_user_ids_of_the_two_apps(self) -> None:
        self.assertEqual(pr.DEFAULT_AGENT_BOT_ID, AGENT)
        self.assertEqual(pr.DEFAULT_REVIEWER_BOT_ID, REVIEWER)


if __name__ == "__main__":
    unittest.main()
