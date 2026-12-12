#!/usr/bin/env python3
"""Unit tests for the review reader and the owner policy the hygiene checks share.
Run: python3 tools/test_pr_hygiene_review.py

The reviewer-approval check is gone; what remains is how a reviews list is read
(no-inline-markers clears a marker on an owner's approval) and how the owner
inputs are parsed. Each case is a pure call; no network.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pr_hygiene as pr  # noqa: E402
import pr_hygiene_review as rev  # noqa: E402

OWNER_ID = 311375434
OTHER_OWNER_ID = 20224212
HEAD = "a" * 40
OLD = "b" * 40
OWNER = {"login": "Rob-branchLeft", "id": OWNER_ID, "type": "User"}


def stamp(rid: int) -> str:
    """A submission time that rises with the id, unless a test says otherwise."""
    return "2026-12-08T10:%02d:00Z" % rid


def review(rid: int, state: str, commit: str = HEAD, user: Optional[Dict[str, object]] = None,
           at: Optional[str] = None) -> Dict[str, object]:
    return {"id": rid, "state": state, "commit_id": commit, "user": user or OWNER,
            "body": "", "submitted_at": at or stamp(rid)}


def parsed(*entries: object) -> rev.ParsedReviews:
    got = rev.parse_reviews(list(entries))
    assert got is not None
    return got


class LatestStanding(unittest.TestCase):
    def test_a_later_change_request_is_the_latest_standing_review(self) -> None:
        got = parsed(review(1, "APPROVED"), review(2, "CHANGES_REQUESTED"))
        latest = rev.latest_standing(got.reviews, lambda r: True)
        assert latest is not None
        self.assertEqual(latest.state, "CHANGES_REQUESTED")

    def test_an_approval_after_a_change_request_is_the_latest(self) -> None:
        got = parsed(review(1, "CHANGES_REQUESTED", commit=OLD), review(2, "APPROVED"))
        latest = rev.latest_standing(got.reviews, lambda r: True)
        assert latest is not None
        self.assertEqual(latest.state, "APPROVED")

    def test_a_later_comment_does_not_move_the_latest_standing_review(self) -> None:
        got = parsed(review(1, "APPROVED"), review(2, "COMMENTED"))
        latest = rev.latest_standing(got.reviews, lambda r: True)
        assert latest is not None
        self.assertEqual(latest.state, "APPROVED")

    def test_a_change_request_submitted_later_wins_over_a_higher_id_approval(self) -> None:
        late = review(10, "CHANGES_REQUESTED", at="2026-12-08T10:05:00Z")
        early = review(11, "APPROVED", at="2026-12-08T10:00:00Z")
        for order in ((late, early), (early, late)):
            with self.subTest(order=[e["id"] for e in order]):
                latest = rev.latest_standing(parsed(*order).reviews, lambda r: True)
                assert latest is not None
                self.assertEqual(latest.review_id, 10)

    def test_the_order_is_the_submission_time_not_the_listing_order(self) -> None:
        got = parsed(review(2, "CHANGES_REQUESTED"), review(1, "APPROVED"))
        latest = rev.latest_standing(got.reviews, lambda r: True)
        assert latest is not None
        self.assertEqual(latest.state, "CHANGES_REQUESTED")

    def test_a_dismissed_review_is_the_latest_standing_review(self) -> None:
        got = parsed(review(1, "DISMISSED"))
        latest = rev.latest_standing(got.reviews, lambda r: True)
        assert latest is not None
        self.assertEqual(latest.state, "DISMISSED")


class ParseReviews(unittest.TestCase):
    def test_a_pending_review_is_dropped(self) -> None:
        got = parsed(review(1, "PENDING"), review(2, "APPROVED"))
        self.assertEqual([r.review_id for r in got.reviews], [2])

    def test_a_review_with_a_null_user_is_ignored_not_fatal(self) -> None:
        ghost = review(1, "COMMENTED")
        ghost["user"] = None
        got = rev.parse_reviews([ghost, review(2, "APPROVED")])
        assert got is not None
        self.assertEqual([r.review_id for r in got.reviews], [2])

    def test_an_unrelated_review_with_a_null_commit_is_ignored_not_fatal(self) -> None:
        other = {"login": "x", "id": 1, "type": "User"}
        for state in ("COMMENTED", "APPROVED"):
            with self.subTest(state=state):
                odd = review(1, state, user=other)
                odd["commit_id"] = None
                got = parsed(odd, review(2, "APPROVED"))
                self.assertEqual([r.review_id for r in got.reviews], [2])

    def test_an_unexpected_shape_is_none_or_ignored(self) -> None:
        self.assertIsNone(rev.parse_reviews({"not": "a list"}))
        self.assertEqual(parsed("x", 3, None).reviews, [])

    def test_an_unknown_state_from_a_readable_author_is_unreadable(self) -> None:
        got = parsed(review(1, "SURPRISE"))
        self.assertEqual(got.unreadable, [rev.Actor(OWNER_ID, "User")])

    def test_a_boolean_id_is_unreadable(self) -> None:
        entry = review(1, "APPROVED")
        entry["id"] = True
        got = parsed(entry)
        self.assertEqual((got.reviews, len(got.unreadable)), ([], 1))

    def test_a_timestamp_without_an_offset_is_unreadable(self) -> None:
        self.assertIsNone(rev.parse_time("2026-12-08T10:00:00"))
        self.assertIsNone(rev.parse_time("yesterday"))
        self.assertIsNotNone(rev.parse_time("2026-12-08T10:00:00+01:00"))


class PolicyFromEnv(unittest.TestCase):
    def test_a_blank_environment_is_the_defaults(self) -> None:
        policy = pr.policy_from_env({})
        assert policy is not None
        self.assertEqual(policy.owner_ids, frozenset({OWNER_ID, OTHER_OWNER_ID}))
        self.assertEqual(policy.owner_logins, ("Rob-branchLeft", "RobMurray98"))

    def test_the_inputs_override_the_defaults(self) -> None:
        policy = pr.policy_from_env({"PR_HYGIENE_OWNER_ACCOUNT_IDS": "5, 6",
                                     "PR_HYGIENE_OWNER_ACCOUNTS": "Alice, Bob"})
        assert policy is not None
        self.assertEqual(policy.owner_ids, frozenset({5, 6}))
        self.assertEqual(policy.owner_logins, ("Alice", "Bob"))

    def test_the_logins_alone_never_name_an_owner(self) -> None:
        policy = pr.policy_from_env({"PR_HYGIENE_OWNER_ACCOUNTS": "Alice"})
        assert policy is not None
        self.assertEqual(policy.owner_ids, frozenset({OWNER_ID, OTHER_OWNER_ID}))

    def test_a_malformed_owner_input_is_none_never_a_default(self) -> None:
        for env in ({"PR_HYGIENE_OWNER_ACCOUNT_IDS": "5,abc"},
                    {"PR_HYGIENE_OWNER_ACCOUNT_IDS": "5,0"}):
            with self.subTest(env=env):
                self.assertIsNone(pr.policy_from_env(env))

    def test_the_default_owner_ids_are_the_owner_user_ids(self) -> None:
        self.assertEqual(pr.DEFAULT_OWNER_ACCOUNT_IDS, (OWNER_ID, OTHER_OWNER_ID))


if __name__ == "__main__":
    unittest.main()
