"""The CODEOWNERS matcher: GitHub's last-match-wins rule, and a line that names no owner clears
ownership. Shared by `test_codeowners.py` (the file's own check) and `ledger_owners.py` (the
owner-path rule). Pure: no I/O, standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    pattern: str
    owners: tuple[str, ...]


def parse(lines: Sequence[str]) -> list[Entry]:
    entries: list[Entry] = []
    for raw in lines:
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        tokens = text.split()
        entries.append(Entry(tokens[0], tuple(tokens[1:])))
    return entries


def _glob_to_regex(glob: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("/**", i) and i + 3 == len(glob):
            out.append("/.*")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return "".join(out)


def matches(pattern: str, path: str) -> bool:
    dir_only = pattern.endswith("/")
    body = pattern.rstrip("/")
    anchored = body.startswith("/") or "/" in body
    body = body.lstrip("/")
    last_segment = body.rsplit("/", 1)[-1]
    reaches_children = dir_only or not ("*" in last_segment or "?" in last_segment)
    prefix = "" if anchored else "(?:.*/)?"
    rx = re.compile(prefix + _glob_to_regex(body))
    parts = path.split("/")
    for k in range(1, len(parts) + 1):
        is_dir = k < len(parts)
        allowed = reaches_children if is_dir else not dir_only
        if allowed and rx.fullmatch("/".join(parts[:k])):
            return True
    return False


def owners_of(path: str, entries: Sequence[Entry]) -> tuple[str, ...]:
    result: tuple[str, ...] = ()
    for entry in entries:
        if matches(entry.pattern, path):
            result = entry.owners
    return result
