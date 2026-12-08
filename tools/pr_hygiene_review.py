#!/usr/bin/env python3
"""Reviews of a pull request, read from the REST reviews list.

Pure functions; nothing here reads GitHub. A person is matched by login and
type User, a bot by numeric user id and type Bot, never by login alone. The
rules that use these are in `tools/pr-hygiene.md`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

# The states that decide where a reviewer stands. COMMENTED never moves it, and
# PENDING reviews are not shown to anyone but their author.
STANDING = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
KNOWN_STATES = STANDING + ("COMMENTED", "PENDING")


@dataclass(frozen=True)
class Review:
    review_id: int
    login: str
    user_id: int
    user_type: str
    state: str
    commit_id: str


def as_int(value: object) -> Optional[int]:
    """`value` when it is an integer and not a boolean, else None."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def is_bot(user_id: Optional[int], user_type: str, expected_id: int) -> bool:
    """Both halves are required: a user squatting a bot's name has the wrong type,
    and a different bot has the wrong id."""
    return user_type == "Bot" and user_id is not None and user_id == expected_id


def parse_reviews(blob: object) -> Optional[List[Review]]:
    """The reviews a REST listing holds, or None when any entry has an unexpected
    shape. PENDING entries are dropped; an unknown state is None, never a guess."""
    if not isinstance(blob, list):
        return None
    out: List[Review] = []
    for entry in blob:
        if not isinstance(entry, dict):
            return None
        user = entry.get("user")
        state = entry.get("state")
        review_id = as_int(entry.get("id"))
        commit = entry.get("commit_id")
        if not isinstance(user, dict) or not isinstance(state, str) or review_id is None:
            return None
        login = user.get("login")
        user_id = as_int(user.get("id"))
        user_type = user.get("type")
        if not isinstance(login, str) or not isinstance(user_type, str) or user_id is None:
            return None
        if state not in KNOWN_STATES:
            return None
        if state == "PENDING":
            continue
        if not isinstance(commit, str) or not commit:
            return None
        out.append(Review(review_id, login, user_id, user_type, state, commit))
    return out


def latest_standing(reviews: List[Review], by: Callable[[Review], bool]) -> Optional[Review]:
    """The most recent APPROVED, CHANGES_REQUESTED or DISMISSED review by anyone
    `by` accepts. Review ids rise with time, so the highest id is the latest."""
    mine = [r for r in reviews if by(r) and r.state in STANDING]
    return max(mine, key=lambda r: r.review_id) if mine else None
