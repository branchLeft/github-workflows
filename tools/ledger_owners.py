"""CODEOWNERS for the owner-path rule: which paths the file gives to an owner, and refusal of any
file this tool cannot read. Pure: no I/O.

The matcher is the one `test_codeowners.py` holds, which gives GitHub's last-match-wins rule and
clears ownership on a line that names no owner. A line this tool cannot read is refused by
`codeowners_problem`, and the rule then reports the file as unreadable, never as clean.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from test_codeowners import owners_of, parse

# The places GitHub reads a CODEOWNERS file from, in its own order: the first one found is used.
CODEOWNERS_PATHS: tuple[str, ...] = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
PATTERN_RE = re.compile(r"^[A-Za-z0-9._*?/+@~-]+$")
OWNER_RE = re.compile(
    r"^(@[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9._-]+)?|[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+)$"
)


def codeowners_problem(lines: Sequence[str]) -> str | None:
    """None when every line is a pattern and owners this tool reads. Otherwise the first line it
    cannot read, by number only: the text of a line may name a private path, so it is not echoed."""
    for number, raw in enumerate(lines, start=1):
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        tokens = text.split()
        if not PATTERN_RE.match(tokens[0]) or not all(OWNER_RE.match(o) for o in tokens[1:]):
            return f"line {number} is not a pattern and owners this tool can read"
    return None


def owned_count(lines: Sequence[str], files: Sequence[str]) -> int:
    """How many distinct paths in `files` CODEOWNERS gives to an owner."""
    entries = parse(lines)
    return sum(1 for path in dict.fromkeys(files) if owners_of(path, entries))
