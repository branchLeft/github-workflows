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
OWNER_ID = 311375434
OTHER_OWNER_ID = 20224212
HEAD = "a" * 40
OLD = "b" * 40
POLICY = pr.ReviewPolicy(AGENT, REVIEWER, frozenset({OWNER_ID, OTHER_OWNER_ID}))
BOT = {"login": "branchleft-reviewer[bot]", "id": REVIEWER, "type": "Bot"}


def stamp(rid: int) -> str:
    """A submission time that rises with the id, unless a test says otherwise."""
    return "2026-12-08T10:%02d:00Z" % rid


def review(rid: int, state: str, commit: str = HEAD, user: Optional[Dict[str, object]] = None,
           body: Optional[str] = "", at: Optional[str] = None) -> Dict[str, object]:
    return {"id": rid, "state": state, "commit_id": commit, "user": user or BOT,
            "body": ("Reviewed-head: " + commit) if body == "" else body,
            "submitted_at": at or stamp(rid)}


def reviews_of(*entries: Dict[str, object]) -> Optional[rev.ParsedReviews]:
    return rev.parse_reviews(list(entries))


def pull(login: str = "branchleft-agent[bot]", uid: Optional[int] = AGENT, utype: str = "Bot",
         head: Optional[str] = HEAD) -> pr.PullView:
    return pr.PullView("t", "", login, utype, [], author_id=uid, head_sha=head)


def verdict(view: pr.PullView, *entries: Dict[str, object],
            policy: pr.ReviewPolicy = POLICY) -> pr.Verdict:
    return pr.reviewer_approval_verdict(view, lambda: reviews_of(*entries), policy)


def no_read() -> Optional[rev.ParsedReviews]:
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

    def test_an_older_commit_id_fails_even_when_the_body_names_the_head(self) -> None:
        entry = review(1, "APPROVED", commit=OLD, body="Reviewed-head: " + HEAD)
        v = verdict(pull(), entry)
        self.assertEqual(v.status, "fail")
        self.assertIn("approved %s, not the current head" % OLD[:8], v.detail)

    def test_a_commit_id_moved_to_the_head_does_not_bind_an_older_reviewed_head(self) -> None:
        entry = review(1, "APPROVED", commit=HEAD, body="Reviewed-head: " + OLD)
        v = verdict(pull(), entry)
        self.assertEqual(v.status, "fail")
        self.assertIn(OLD[:8], v.detail)

    def test_an_approval_with_no_reviewed_head_line_fails(self) -> None:
        for body in (None, "looks good", "Reviewed-head: " + HEAD[:12]):
            with self.subTest(body=body):
                v = verdict(pull(), review(1, "APPROVED", body=body))
                self.assertEqual(v.status, "fail")
                self.assertIn("0 `Reviewed-head:` lines", v.detail)

    def test_two_reviewed_head_lines_fail_even_when_both_are_the_head(self) -> None:
        body = "Reviewed-head: %s\nReviewed-head: %s" % (HEAD, HEAD)
        v = verdict(pull(), review(1, "APPROVED", body=body))
        self.assertEqual(v.status, "fail")
        self.assertIn("2 `Reviewed-head:` lines", v.detail)

    def test_the_line_grammar_matches_the_merge_gates(self) -> None:
        accepted = ("Reviewed-head: " + HEAD, "x\nReviewed-head: " + HEAD + "  \ny",
                    "Reviewed-head: " + HEAD + "\r\nReviewed by: a model")
        for body in accepted:
            with self.subTest(body=body):
                self.assertEqual(verdict(pull(), review(1, "APPROVED", body=body)).status,
                                 "pass")
        refused = ("reviewed-head: " + HEAD, "Reviewed-head: " + HEAD.upper(),
                   "see Reviewed-head: " + HEAD, "Reviewed-head:" + HEAD,
                   "Reviewed-head: " + HEAD + "0")
        for body in refused:
            with self.subTest(body=body):
                self.assertEqual(verdict(pull(), review(1, "APPROVED", body=body)).status,
                                 "fail")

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

    def test_a_change_request_submitted_later_wins_over_a_higher_id_approval(self) -> None:
        late = review(10, "CHANGES_REQUESTED", at="2026-12-08T10:05:00Z")
        early = review(11, "APPROVED", at="2026-12-08T10:00:00Z")
        self.assertEqual(verdict(pull(), late, early).status, "fail")
        self.assertEqual(verdict(pull(), early, late).status, "fail")

    def test_the_order_is_the_submission_time_not_the_listing_order(self) -> None:
        v = verdict(pull(), review(2, "CHANGES_REQUESTED"), review(1, "APPROVED"))
        self.assertEqual(v.status, "fail")

    def test_an_approval_by_another_bot_does_not_count(self) -> None:
        other = {"login": "other[bot]", "id": 1, "type": "Bot"}
        self.assertEqual(verdict(pull(), review(1, "APPROVED", user=other)).status, "fail")

    def test_a_user_with_the_reviewers_id_is_not_the_reviewer(self) -> None:
        user = {"login": "branchleft-reviewer[bot]", "id": REVIEWER, "type": "User"}
        self.assertEqual(verdict(pull(), review(1, "APPROVED", user=user)).status, "fail")

    def test_a_user_named_like_the_reviewer_is_not_the_reviewer(self) -> None:
        user = {"login": "branchleft-reviewer[bot]", "id": 42, "type": "User"}
        self.assertEqual(verdict(pull(), review(1, "APPROVED", user=user)).status, "fail")

    def test_a_user_with_the_agents_id_is_not_the_agent(self) -> None:
        self.assertEqual(verdict(pull(utype="User"), review(1, "APPROVED")).status, "fail")

    def test_an_author_bot_with_another_id_is_not_the_agent(self) -> None:
        self.assertEqual(verdict(pull(uid=999), review(1, "APPROVED")).status, "fail")


class OtherAuthors(unittest.TestCase):
    OWNER = {"login": "someone-renamed", "id": OWNER_ID, "type": "User"}

    def test_an_owner_account_passes_by_id_without_reading_reviews(self) -> None:
        for uid in (OWNER_ID, OTHER_OWNER_ID):
            with self.subTest(uid=uid):
                v = pr.reviewer_approval_verdict(pull("any-login", uid, "User"), no_read, POLICY)
                self.assertEqual(v.status, "pass")

    def test_a_user_with_the_owners_login_but_another_id_is_not_the_owner(self) -> None:
        for login in ("Rob-branchLeft", "RobMurray98"):
            with self.subTest(login=login):
                v = pr.reviewer_approval_verdict(pull(login, 999, "User"), no_read, POLICY)
                self.assertEqual(v.status, "fail")

    def test_a_bot_with_the_owners_id_is_not_the_owner(self) -> None:
        v = pr.reviewer_approval_verdict(pull("Rob-branchLeft", OWNER_ID, "Bot"), no_read, POLICY)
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
        policy = pr.ReviewPolicy(AGENT, REVIEWER, POLICY.owner_ids, dependabot_needs_reviewer=False)
        self.assertEqual(pr.reviewer_approval_verdict(dep, no_read, policy).status, "pass")

    def test_a_user_named_dependabot_is_not_dependabot(self) -> None:
        exempt = pr.ReviewPolicy(AGENT, REVIEWER, POLICY.owner_ids, dependabot_needs_reviewer=False)
        for fake in (pull("dependabot[bot]", pr.DEPENDABOT_BOT_ID, "User"),
                     pull("dependabot[bot]", 5, "Bot"),
                     pull("dependabot-fan[bot]", pr.DEPENDABOT_BOT_ID, "Bot")):
            with self.subTest(author=fake.author_login):
                self.assertEqual(pr.reviewer_approval_verdict(fake, no_read, exempt).status,
                                 "fail")


class Refusals(unittest.TestCase):
    def test_unreadable_reviews_are_refused(self) -> None:
        v = pr.reviewer_approval_verdict(pull(), lambda: None, POLICY)
        self.assertEqual(v.status, "refused")

    def test_a_missing_head_is_refused(self) -> None:
        self.assertEqual(verdict(pull(head=None), review(1, "APPROVED")).status, "refused")

    def test_a_missing_author_id_is_refused(self) -> None:
        self.assertEqual(verdict(pull(uid=None), review(1, "APPROVED")).status, "refused")

    def test_a_broken_review_by_the_reviewer_app_is_refused(self) -> None:
        broken = review(2, "CHANGES_REQUESTED")
        broken["commit_id"] = None
        v = verdict(pull(), review(1, "APPROVED"), broken)
        self.assertEqual(v.status, "refused")

    def test_a_reviewer_review_with_no_submission_time_is_refused(self) -> None:
        broken = review(1, "APPROVED")
        del broken["submitted_at"]
        self.assertEqual(verdict(pull(), broken).status, "refused")


class ParseReviews(unittest.TestCase):
    def test_a_pending_review_is_dropped(self) -> None:
        got = reviews_of(review(1, "PENDING"), review(2, "APPROVED"))
        assert got is not None
        self.assertEqual([r.review_id for r in got.reviews], [2])

    def test_a_review_with_a_null_user_is_ignored_not_fatal(self) -> None:
        ghost = review(1, "COMMENTED")
        ghost["user"] = None
        v = verdict(pull(), ghost, review(2, "APPROVED"))
        self.assertEqual(v.status, "pass")

    def test_an_unrelated_review_with_a_null_commit_is_ignored_not_fatal(self) -> None:
        other = {"login": "x", "id": 1, "type": "User"}
        for state in ("COMMENTED", "APPROVED"):
            with self.subTest(state=state):
                odd = review(1, state, user=other)
                odd["commit_id"] = None
                self.assertEqual(verdict(pull(), odd, review(2, "APPROVED")).status, "pass")

    def test_an_ignored_review_is_never_an_approval(self) -> None:
        ghost = review(2, "APPROVED")
        ghost["user"] = None
        self.assertEqual(verdict(pull(), ghost).status, "fail")

    def test_an_unexpected_shape_is_none_or_ignored(self) -> None:
        self.assertIsNone(rev.parse_reviews({"not": "a list"}))
        got = rev.parse_reviews(["x", 3, None])
        assert got is not None
        self.assertEqual(got.reviews, [])

    def test_an_unknown_state_from_a_readable_author_is_unreadable(self) -> None:
        got = reviews_of(review(1, "SURPRISE"))
        assert got is not None
        self.assertEqual(got.unreadable, [rev.Actor(REVIEWER, "Bot")])

    def test_a_boolean_id_is_unreadable(self) -> None:
        entry = review(1, "APPROVED")
        entry["id"] = True
        got = reviews_of(entry)
        assert got is not None
        self.assertEqual((got.reviews, len(got.unreadable)), ([], 1))

    def test_a_timestamp_without_an_offset_is_unreadable(self) -> None:
        self.assertIsNone(rev.parse_time("2026-12-08T10:00:00"))
        self.assertIsNone(rev.parse_time("yesterday"))
        self.assertIsNotNone(rev.parse_time("2026-12-08T10:00:00+01:00"))


class PolicyFromEnv(unittest.TestCase):
    def test_a_blank_environment_is_the_defaults(self) -> None:
        policy = pr.policy_from_env({})
        assert policy is not None
        self.assertEqual((policy.agent_bot_id, policy.reviewer_bot_id), (AGENT, REVIEWER))
        self.assertEqual(policy.owner_ids, frozenset({OWNER_ID, OTHER_OWNER_ID}))
        self.assertEqual(policy.owner_logins, ("Rob-branchLeft", "RobMurray98"))
        self.assertTrue(policy.dependabot_needs_reviewer)

    def test_the_inputs_override_the_defaults(self) -> None:
        policy = pr.policy_from_env({"PR_HYGIENE_AGENT_BOT_ID": "11",
                                     "PR_HYGIENE_REVIEWER_BOT_ID": "22",
                                     "PR_HYGIENE_OWNER_ACCOUNT_IDS": "5, 6",
                                     "PR_HYGIENE_OWNER_ACCOUNTS": "Alice, Bob",
                                     "PR_HYGIENE_DEPENDABOT_NEEDS_REVIEWER": "false"})
        assert policy is not None
        self.assertEqual((policy.agent_bot_id, policy.reviewer_bot_id), (11, 22))
        self.assertEqual(policy.owner_ids, frozenset({5, 6}))
        self.assertEqual(policy.owner_logins, ("Alice", "Bob"))
        self.assertFalse(policy.dependabot_needs_reviewer)

    def test_the_logins_alone_never_name_an_owner(self) -> None:
        policy = pr.policy_from_env({"PR_HYGIENE_OWNER_ACCOUNTS": "Alice"})
        assert policy is not None
        self.assertEqual(policy.owner_ids, frozenset({OWNER_ID, OTHER_OWNER_ID}))

    def test_a_malformed_input_is_none_never_a_default(self) -> None:
        for env in ({"PR_HYGIENE_AGENT_BOT_ID": "abc"}, {"PR_HYGIENE_REVIEWER_BOT_ID": "-1"},
                    {"PR_HYGIENE_AGENT_BOT_ID": "0"}, {"PR_HYGIENE_OWNER_ACCOUNT_IDS": "5,abc"},
                    {"PR_HYGIENE_OWNER_ACCOUNT_IDS": "5,0"},
                    {"PR_HYGIENE_DEPENDABOT_NEEDS_REVIEWER": "maybe"}):
            with self.subTest(env=env):
                self.assertIsNone(pr.policy_from_env(env))

    def test_the_default_ids_are_the_bot_and_owner_user_ids(self) -> None:
        self.assertEqual(pr.DEFAULT_AGENT_BOT_ID, AGENT)
        self.assertEqual(pr.DEFAULT_REVIEWER_BOT_ID, REVIEWER)
        self.assertEqual(pr.DEFAULT_OWNER_ACCOUNT_IDS, (OWNER_ID, OTHER_OWNER_ID))


if __name__ == "__main__":
    unittest.main()
