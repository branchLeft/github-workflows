#!/usr/bin/env python3
"""Fail a PR that changes a released path with no `.release/*.md` fragment added.

Usage: release_gate.py [--base REF]   (REF defaults to origin/main)
Exit 0 passes, 1 fails. A fragment with `bump: none` is the opt-out.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from release_fragments import (
    FragmentError,
    is_fragment_path,
    is_released_path,
    parse_fragment,
)

_REUSABLE = "^[[:space:]]*workflow_call:"


def problems(
    changed: list[str],
    added_fragments: dict[str, str],
    reusable_workflows: frozenset[str],
) -> list[str]:
    """Every reason the diff is not acceptable; empty when it is."""
    found: list[str] = []
    valid = 0
    for path, text in sorted(added_fragments.items()):
        try:
            parse_fragment(path, text)
            valid += 1
        except FragmentError as error:
            found.append(str(error))
    touched = sorted(p for p in changed if is_released_path(p, reusable_workflows))
    if touched and valid == 0:
        shown = ", ".join(touched[:5]) + (" ..." if len(touched) > 5 else "")
        found.append(
            f"Changed released path(s) {shown} with no release fragment added. "
            "Add .release/<slug>.md with `bump: major|minor|patch|none` and a "
            "summary (see .release/README.md); `bump: none` releases nothing."
        )
    return found


def _git(args: list[str], root: Path, ok_codes: tuple[int, ...] = (0,)) -> list[str]:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=False
    )
    if result.returncode not in ok_codes:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line]


def reusable_workflows_at(rev: str, root: Path) -> frozenset[str]:
    """Workflow files at `rev` that declare `workflow_call`, so callers can use them."""
    lines = _git(
        ["grep", "-l", "-E", _REUSABLE, rev, "--", ".github/workflows/*.yml"],
        root,
        ok_codes=(0, 1),
    )
    return frozenset(line.removeprefix(f"{rev}:") for line in lines)


def run_in(root: Path, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args(argv)
    span = f"{args.base}...HEAD"
    changed = _git(["diff", "--name-only", span], root)
    added = _git(["diff", "--name-only", "--diff-filter=A", span], root)
    fragments = {
        path: (root / path).read_text(encoding="utf-8")
        for path in added
        if is_fragment_path(path)
    }
    reusable = reusable_workflows_at(args.base, root) | reusable_workflows_at(
        "HEAD", root
    )
    found = problems(changed, fragments, reusable)
    if not found:
        print("release gate: ok")
        return 0
    for message in found:
        print(f"::error::{message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent
    return run_in(root, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
