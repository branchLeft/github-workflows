#!/usr/bin/env python3
"""Check one pull request for two hygiene gates.

    names-issue           the body names an issue as Refs, Closes, Fixes or
                          Resolves followed by org/repo#N. A bare #N does not
                          count, and neither does a reference that sits inside
                          a fenced code block or an HTML comment.
    owner-decision-label  no label in OWNER_LABELS is on the pull request.

Inputs come from the environment, never from the command line:

    PR_BODY       the pull request body (github.event.pull_request.body)
    PR_LABELS     a JSON array of label names
    OWNER_LABELS  comma-separated label names that block the pull request

Exit status: 0 pass, 1 the check failed, 2 an input was missing or malformed.
Every malformed input is a refusal, never a pass.
"""

from __future__ import annotations

import json
import os
import re
import sys

CHECKS = ("names-issue", "owner-decision-label")

# The org and the repo must both be spelled out. A bare #N names an issue in
# whichever repository the pull request happens to be in, so it is not a link
# the hygiene gate can verify.
REFERENCE = r"[A-Za-z0-9](?:[A-Za-z0-9-]*)/[A-Za-z0-9_.-]+#[1-9][0-9]*(?![\w-])"
ISSUE_LINK = re.compile(
    r"(?<![\w-])(?:refs|closes|fixes|resolves):?\s+(" + REFERENCE + ")",
    re.IGNORECASE,
)
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
BOM = "﻿"


def _strip_comments(line: str, in_comment: bool) -> tuple[str, bool]:
    """Return the line without HTML comment text, and whether a comment is
    still open at its end. A comment that never closes hides the rest of the
    body, which fails closed: the reference then does not count."""
    kept: list[str] = []
    rest = line
    while True:
        if in_comment:
            end = rest.find("-->")
            if end < 0:
                return "".join(kept), True
            rest = rest[end + 3:]
            in_comment = False
        else:
            start = rest.find("<!--")
            if start < 0:
                kept.append(rest)
                return "".join(kept), False
            kept.append(rest[:start])
            rest = rest[start + 4:]
            in_comment = True


def visible_lines(body: str) -> list[str]:
    """The body's lines with fenced code blocks and HTML comments removed.

    A byte order mark is dropped first. A fence that never closes hides the
    rest of the body, which again fails closed."""
    text = body[1:] if body.startswith(BOM) else body
    lines: list[str] = []
    fence: str | None = None
    in_comment = False
    for line in text.splitlines():
        if fence is not None:
            stripped = line.strip()
            closes = (
                bool(stripped)
                and set(stripped) == {fence[0]}
                and len(stripped) >= len(fence)
            )
            if closes:
                fence = None
            continue
        opener = None if in_comment else FENCE_OPEN.match(line)
        if opener is not None:
            fence = opener.group(1)
            continue
        visible, in_comment = _strip_comments(line, in_comment)
        lines.append(visible)
    return lines


def names_issue(body: str) -> list[str]:
    """Every org/repo#N reference that a closing or linking keyword introduces
    in the visible text of the body. Empty means the gate fails."""
    found: list[str] = []
    for line in visible_lines(body):
        found.extend(match.group(1) for match in ISSUE_LINK.finditer(line))
    return found


def blocking_labels(labels: list[str], owner_labels: list[str]) -> list[str]:
    """The pull request's labels that name an owner decision. GitHub label
    names are case-insensitive, so the comparison folds case."""
    wanted = {name.casefold() for name in owner_labels}
    return [label for label in labels if label.casefold() in wanted]


def parse_labels(raw: str) -> list[str]:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PR_LABELS is not JSON") from exc
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("PR_LABELS is not a JSON array of label names")
    return value


def parse_owner_labels(raw: str) -> list[str]:
    names = [part.strip() for part in raw.split(",") if part.strip()]
    if not names:
        # An empty list would let every pull request through the gate.
        raise ValueError("OWNER_LABELS names no label")
    return names


def check_names_issue() -> int:
    refs = names_issue(os.environ.get("PR_BODY", ""))
    if refs:
        print(f"PASS names-issue: names {refs[0]}")
        return 0
    print(
        "FAIL names-issue: the body names no issue as org/repo#N after "
        "Refs, Closes, Fixes or Resolves. A bare #N does not count, and "
        "neither does text inside a code fence or an HTML comment."
    )
    return 1


def check_owner_decision_label() -> int:
    try:
        owner_labels = parse_owner_labels(os.environ.get("OWNER_LABELS", ""))
        labels = parse_labels(os.environ.get("PR_LABELS", ""))
    except ValueError as exc:
        print(f"REFUSED owner-decision-label: {exc}", file=sys.stderr)
        return 2
    blocking = blocking_labels(labels, owner_labels)
    if not blocking:
        print("PASS owner-decision-label: no owner-decision label is on the pull request")
        return 0
    names = ", ".join(blocking)
    print(
        f"FAIL owner-decision-label: the pull request carries {names}. The owner "
        "decides these; the check passes once the label is removed."
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in CHECKS:
        print("usage: pr-hygiene.py <" + " | ".join(CHECKS) + ">", file=sys.stderr)
        return 2
    if args[0] == "names-issue":
        return check_names_issue()
    return check_owner_decision_label()


if __name__ == "__main__":
    sys.exit(main())
