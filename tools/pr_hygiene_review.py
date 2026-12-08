#!/usr/bin/env python3
"""Reviews of a pull request, read from the REST reviews list.

Pure functions; nothing here reads GitHub. A person is matched by numeric user
id and type User, a bot by numeric user id and type Bot, never by login. The
rules that use these are in `tools/pr-hygiene.md`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, FrozenSet, List, Optional

# The states that decide where a reviewer stands. COMMENTED never moves it, and
# PENDING reviews are not shown to anyone but their author.
STANDING = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
KNOWN_STATES = STANDING + ("COMMENTED", "PENDING")

# The line the reviewer App writes into an approval's body: the head it reviewed.
# `commit_id` alone is not that binding, because GitHub moves it onto a later head
# after a merge of the base branch into the branch.
REVIEWED_HEAD_LABEL = "Reviewed-head"
_REVIEWED_HEAD = re.compile(r"^" + REVIEWED_HEAD_LABEL + r": ([0-9a-f]{40})[ \t]*\r?$", re.M)


@dataclass(frozen=True)
class Review:
    review_id: int
    login: str
    user_id: int
    user_type: str
    state: str
    commit_id: str
    submitted_at: float
    body: str = ""


@dataclass(frozen=True)
class Actor:
    user_id: int
    user_type: str


@dataclass(frozen=True)
class ParsedReviews:
    """The reviews that could be read, and the authors of those that could not."""

    reviews: List[Review]
    unreadable: List[Actor] = field(default_factory=list)


def as_int(value: object) -> Optional[int]:
    """`value` when it is an integer and not a boolean, else None."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def is_bot(user_id: Optional[int], user_type: str, expected_id: int) -> bool:
    """Both halves are required: a user squatting a bot's name has the wrong type,
    and a different bot has the wrong id."""
    return user_type == "Bot" and user_id is not None and user_id == expected_id


def is_person(user_id: Optional[int], user_type: str, ids: FrozenSet[int]) -> bool:
    """A person is an id in `ids` of type User; a login is never read."""
    return user_type == "User" and user_id is not None and user_id in ids


def reviewed_heads(body: str) -> List[str]:
    """Every head sha an approval body names on a `Reviewed-head:` line."""
    return _REVIEWED_HEAD.findall(body)


def parse_time(value: object) -> Optional[float]:
    """Epoch seconds of a timestamp that carries its offset, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when.timestamp() if when.tzinfo is not None else None


def parse_reviews(blob: object) -> Optional[ParsedReviews]:
    """The reviews a REST listing holds, or None when it is not a list. An entry with
    no readable author (a deleted account) cannot be an approval and is ignored. An
    entry whose author is readable but whose state, id, commit or time is not goes to
    `unreadable`, so a caller can refuse when that author is one it relies on."""
    if not isinstance(blob, list):
        return None
    out = ParsedReviews([])
    for entry in blob:
        if not isinstance(entry, dict):
            continue
        user = entry.get("user")
        if not isinstance(user, dict):
            continue
        login, user_id, user_type = user.get("login"), as_int(user.get("id")), user.get("type")
        if not isinstance(login, str) or user_id is None or not isinstance(user_type, str):
            continue
        state = entry.get("state")
        if state in ("PENDING", "COMMENTED"):
            continue
        review_id, commit = as_int(entry.get("id")), entry.get("commit_id")
        when, body = parse_time(entry.get("submitted_at")), entry.get("body")
        if (not isinstance(state, str) or state not in STANDING or review_id is None
                or not isinstance(commit, str)
                or not commit or when is None or not (body is None or isinstance(body, str))):
            out.unreadable.append(Actor(user_id, user_type))
            continue
        out.reviews.append(Review(review_id, login, user_id, user_type, state, commit, when,
                                  body or ""))
    return out


def latest_standing(reviews: List[Review], by: Callable[[Review], bool]) -> Optional[Review]:
    """The most recent APPROVED, CHANGES_REQUESTED or DISMISSED review by anyone `by`
    accepts, by the time it was submitted; the id breaks a tie. A review created
    pending and submitted later has a lower id, so the id alone is not the order."""
    mine = [r for r in reviews if by(r) and r.state in STANDING]
    return max(mine, key=lambda r: (r.submitted_at, r.review_id)) if mine else None
