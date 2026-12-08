#!/usr/bin/env python3
"""The inline allow and ignore markers a pull request's diff may not add.

Pure functions over diff text; nothing here reads GitHub. The rule, the list
and why each pattern is written with a character class around one letter are
in `tools/pr-hygiene.md`.
"""

from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple

_HASH = r"#[ \t]*"


class Marker(NamedTuple):
    name: str
    pattern: "re.Pattern[str]"


def _m(name: str, pattern: str) -> Marker:
    return Marker(name, re.compile(pattern, re.IGNORECASE))


# The name is what a refusal says. Each pattern must not match its own source
# line, so this file can itself be added by a pull request this check reads.
INLINE_MARKERS: Tuple[Marker, ...] = (
    _m("standards clause allow", r"standards[-]allow\b"),
    _m("docs-lint line disable", r"docs-lint[-]disable"),
    _m("opv-lint line disable", r"opv[-]disable"),
    _m("hadolint ignore", _HASH + r"hadolin[t][ \t]+(?:global[ \t]+)?igno[r]e[ \t]*="),
    _m("nosec", _HASH + r"nos[e]c\b"),
    _m("gitleaks allow", r"gitleak[s]:allow"),
    _m("kics ignore", r"kics-sca[n][ \t]+(?:igno[r]e-line|igno[r]e-block|disable[ \t]*=)"),
    _m("trivy ignore", r"triv[y]:igno[r]e"),
    _m("semgrep ignore", r"nosemgre[p]\b"),
)

MAX_NAMED = 10

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def marker_in(line: str) -> Optional[str]:
    """The name of the first marker `line` carries, or None."""
    for marker in INLINE_MARKERS:
        if marker.pattern.search(line):
            return marker.name
    return None


def added_marker_hits(path: str, patch: str) -> List[Tuple[str, int, str]]:
    """`(path, line, marker)` for each line a unified-diff `patch` of one file adds
    that carries a marker; `line` is the line's number in the new file. The patch is
    split on newlines only: a separator Python also honours must not hide a line."""
    hits: List[Tuple[str, int, str]] = []
    number = 0
    for raw in patch.split("\n"):
        head = _HUNK.match(raw)
        if head:
            number = int(head.group(1))
            continue
        if raw.startswith("+"):
            name = marker_in(raw[1:])
            if name:
                hits.append((path, number, name))
            number += 1
        elif raw.startswith(" ") or raw == "":
            number += 1
    return hits


def patch_line_counts(patch: str) -> Tuple[int, int]:
    """`(added, removed)` lines a unified-diff patch shows, to set against the
    file's `additions` and `deletions`: a patch that shows fewer is cut short."""
    lines = patch.split("\n")
    return (sum(1 for line in lines if line.startswith("+")),
            sum(1 for line in lines if line.startswith("-")))


def text_marker_lines(text: str) -> Dict[str, int]:
    """Each marker-bearing line of a whole file, stripped, with how many times it
    appears: what a file with no readable patch is compared by."""
    counts: Dict[str, int] = {}
    for line in text.split("\n"):
        if marker_in(line):
            key = line.strip()
            counts[key] = counts.get(key, 0) + 1
    return counts


def whole_file_hits(path: str, head: str, base: Optional[str]) -> List[Tuple[str, int, str]]:
    """A hit (line 0) for each marker-bearing line the head text holds more of than
    the base text; `base` None is a new file."""
    head_lines = text_marker_lines(head)
    base_lines = text_marker_lines(base) if base is not None else {}
    hits: List[Tuple[str, int, str]] = []
    for text, count in sorted(head_lines.items()):
        if count > base_lines.get(text, 0):
            name = marker_in(text)
            if name:
                hits.append((path, 0, name))
    return hits


def hits_text(hits: List[Tuple[str, int, str]]) -> str:
    """`file:line carries marker` for the first MAX_NAMED hits, then a count."""
    named = "; ".join("%s:%d carries %s" % hit for hit in hits[:MAX_NAMED])
    more = len(hits) - MAX_NAMED
    if more > 0:
        named += "; and %d more" % more
    return named
