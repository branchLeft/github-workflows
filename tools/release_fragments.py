#!/usr/bin/env python3
"""Release fragments: the `.release/` format, which paths are released, the bump order.

A fragment is `.release/<slug>.md`: a front matter holding one `bump:` line (major,
minor, patch or none), then a summary. `.release/README.md` states the rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

FRAGMENT_DIR = ".release"
# Ordered lowest to highest; the release takes the highest bump pending.
BUMPS = ("none", "patch", "minor", "major")
_BUMP_LINE = re.compile(r"^bump: (none|patch|minor|major)$")
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


class FragmentError(ValueError):
    """A fragment that does not follow the format."""


@dataclass(frozen=True)
class Fragment:
    path: str
    bump: str
    summary: str


def is_fragment_path(path: str) -> bool:
    """A `.release/*.md` file directly under the directory, other than its README."""
    pure = PurePosixPath(path)
    return (
        str(pure.parent) == FRAGMENT_DIR
        and pure.suffix == ".md"
        and pure.name != "README.md"
    )


def parse_fragment(path: str, text: str) -> Fragment:
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise FragmentError(f"{path}: must start with a `---` front matter block")
    end = lines.index("---", 1)
    header = lines[1:end]
    match = _BUMP_LINE.match(header[0]) if len(header) == 1 else None
    if match is None:
        raise FragmentError(
            f"{path}: the front matter must be exactly one line, `bump: major`, "
            "`bump: minor`, `bump: patch` or `bump: none`"
        )
    summary = "\n".join(line.strip() for line in lines[end + 1 :]).strip()
    if not summary:
        raise FragmentError(f"{path}: needs a summary after the front matter")
    return Fragment(path=path, bump=match.group(1), summary=summary)


def _released_action_file(parts: tuple[str, ...]) -> bool:
    """A composite action's own files; its tests, fixtures and docs are not released."""
    name = parts[-1]
    if len(parts) < 4 or parts[2].startswith("_") or "fixtures" in parts:
        return False
    return not (
        name.startswith("test")
        or name.startswith("prove-")
        or ".test." in name
        or name.endswith(".md")
    )


_TOOL_TEST_PREFIXES = (
    "test_",
    "sabotage",
    "release_",
    "look_results",
    "look-results",
    "ssh_jump_proof",
    "ansible_gated_harness",
)


def _released_tool_file(parts: tuple[str, ...]) -> bool:
    """A tool the reusable workflows load; test and proof tooling is not released."""
    name = parts[-1]
    if parts[1] in ("sabotage_proof", "tests"):
        return False
    if name.startswith(_TOOL_TEST_PREFIXES) or ".test." in name:
        return False
    return not (name.endswith(".md") and not name.endswith("-rules.md"))


def is_released_path(path: str, reusable_workflows: frozenset[str]) -> bool:
    """Whether a change to this path can change what a caller pinned to a tag runs."""
    if path in reusable_workflows or path == ".pre-commit-hooks.yaml":
        return True
    parts = PurePosixPath(path).parts
    if parts[:2] == (".github", "actions"):
        return _released_action_file(parts)
    if parts[:1] == ("tools",) and len(parts) > 1:
        return _released_tool_file(parts)
    return False


def parse_tag(tag: str) -> tuple[int, int, int] | None:
    match = _TAG.match(tag)
    if match is None:
        return None
    major, minor, patch = (int(group) for group in match.groups())
    return major, minor, patch
