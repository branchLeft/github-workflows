#!/usr/bin/env python3
"""Checks and sabotage proof for .github/workflows/release.yml.

The release workflow opens the release pull request with a token from the
branchleft-release App. This checks the wiring that holds that: the job runs in
the main-only `release-pr` environment, the App id and key come from that
environment under the names RELEASE_APP_ID and RELEASE_APP_PRIVATE_KEY, the
checkout stores no credential, and the commit and pull request carry the
branchleft-release[bot] login, never the agents' App.

Run: python3 tools/test_release_workflow.py. Exit 0 only when the intact file
has no problem and every broken copy is reported for the expected reason.
Stdlib only.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"

ENVIRONMENT = "    environment: release-pr\n"
APP_ID = "app-id: ${{ vars.RELEASE_APP_ID }}"
APP_KEY = "private-key: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}"
AUTHOR = "RELEASE_AUTHOR: branchleft-release[bot]"
CHECKOUT_FLAG = "persist-credentials: false"
COMMIT = "python3 tools/release_commit.py"
TAG_CUT = "python3 tools/release_tag.py --cut"


def problems(text: str) -> list[str]:
    """Every way `text` departs from the release App wiring, one line each."""
    found: list[str] = []
    # Both jobs that mint the App token (release-pr and tag-release) run in the environment.
    if text.count(ENVIRONMENT) < 2:
        found.append("the job does not run in the release-pr environment")
    if TAG_CUT not in text:
        found.append("the tag is not cut through the API by tools/release_tag.py --cut")
    if text.count(APP_ID) < 2:
        found.append("the App id is not the release-pr variable RELEASE_APP_ID")
    if text.count(APP_KEY) < 2:
        found.append("the App key is not the release-pr secret RELEASE_APP_PRIVATE_KEY")
    if AUTHOR not in text:
        found.append("RELEASE_AUTHOR is not branchleft-release[bot]")
    if COMMIT not in text:
        found.append("the release commit is not made through the API by tools/release_commit.py")
    if "git push --force" in text:
        found.append("the release branch is pushed with git, so its commit is unsigned")
    if text.count(CHECKOUT_FLAG) < 2:
        found.append("the checkout stores a credential")
    if "AGENT_APP" in text or "branchleft-agent" in text:
        found.append("the agents' App is still named")
    return found


@dataclass(frozen=True)
class Case:
    """One guard: `old` becomes `new` in a copy, and `expect` must be reported."""

    name: str
    old: str
    new: str
    expect: str


CASES = [
    Case("another environment", ENVIRONMENT, "    environment: release\n", "release-pr environment"),
    Case("no environment", ENVIRONMENT, "", "release-pr environment"),
    Case("agents' App id", APP_ID, "app-id: ${{ vars.AGENT_APP_ID }}", "RELEASE_APP_ID"),
    Case("agents' App key", APP_KEY, "private-key: ${{ secrets.AGENT_APP_PRIVATE_KEY }}", "RELEASE_APP_PRIVATE_KEY"),
    Case("agents' App author", AUTHOR, "RELEASE_AUTHOR: branchleft-agent[bot]", "RELEASE_AUTHOR is not"),
    Case("commit made locally", COMMIT, "git commit -m", "through the API"),
    Case("tag cut outside the tool", TAG_CUT, "git push origin HEAD", "release_tag.py --cut"),
    Case("branch pushed with git", "            --branch \"$RELEASE_BRANCH\"", "            --branch \"$RELEASE_BRANCH\"\n          git push --force origin HEAD", "pushed with git"),
    Case("checkout keeps its credential", CHECKOUT_FLAG, "persist-credentials: true", "stores a credential"),
    Case("a stray agent App name", "name: release\n", "name: release\n# branchleft-agent\n", "still named"),
]


def main() -> int:
    text = WORKFLOW.read_text()
    status = 0
    for line in problems(text):
        print(f"FAIL release.yml: {line}")
        status = 1
    for case in CASES:
        if case.old not in text:
            print(f"FAIL sabotage {case.name}: the text it breaks is gone")
            status = 1
            continue
        reported = problems(text.replace(case.old, case.new, 1))
        if not any(case.expect in line for line in reported):
            print(f"FAIL sabotage {case.name}: not reported ({case.expect!r}); got {reported}")
            status = 1
    if status == 0:
        print(f"release workflow wiring: ok, {len(CASES)} broken copies reported")
    return status


if __name__ == "__main__":
    sys.exit(main())
