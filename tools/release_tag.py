#!/usr/bin/env python3
"""Cut the `vX.Y.Z` tags of merged release pull requests that have none yet.

Usage: release_tag.py --plan --repo ORG/REPO [--root DIR]
       release_tag.py --cut --repo ORG/REPO [--root DIR]

The decision is read from history, not from the run that fired it. Walking
first-parent history from HEAD (main, as checked out), a release commit is one
whose subject is `Release vX.Y.Z` (the release pull request's title, with or
without a squash merge's `(#N)`) and whose CHANGELOG.md has the `## vX.Y.Z`
heading. The walk stops at the newest release whose tag exists. Every release
commit newer than that, with no tag, is pending. So a run whose own merge was
superseded, or whose push was cancelled, still cuts the missed tag when a later
run walks past it.

--plan prints one pending `vX.Y.Z SHA` line per pending release, oldest first,
and nothing when none is pending.

--cut cuts each pending tag: an annotated tag object and then the ref, through
the GitHub API with the token in GH_TOKEN (the branchleft-release App). The API
tag is unsigned. The org tag ruleset accepts the App's write (v2.3.0 was cut this way);
the pins that check the tag accept it only as that version's release merge on main.
Stdlib only, plus git and gh on PATH.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from release_fragments import parse_tag

SUBJECT = re.compile(r"Release (v\d+\.\d+\.\d+)(?: \(#\d+\))?")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA = re.compile(r"[0-9a-f]{40}")
HISTORY_LIMIT = 200

Api = Callable[[str, str, dict[str, object]], dict[str, object]]
Commit = tuple[str, str]
Pending = tuple[str, str]


def version_in_subject(subject: str) -> str | None:
    """The version a commit subject names, or None when it is not a release subject."""
    match = SUBJECT.fullmatch(subject.strip())
    if match is None:
        return None
    version = match.group(1)
    return version if parse_tag(version) is not None else None


def has_heading(changelog: str, version: str) -> bool:
    """True when CHANGELOG.md has the entry heading for `version`."""
    return any(line.strip() == f"## {version}" for line in changelog.splitlines())


def pending_releases(commits: list[Commit], changelog_at: Callable[[str], str], tags: list[str]) -> list[Pending]:
    """Untagged release commits newer than the newest tagged release, as (version, sha), oldest first.

    `commits` is first-parent history, newest first, as (sha, subject). The walk
    stops at the first release whose tag exists, so older untagged history is
    never cut.
    """
    found: list[Pending] = []
    for sha, subject in commits:
        version = version_in_subject(subject)
        if version is None:
            continue
        if version in tags:
            break
        if has_heading(changelog_at(sha), version):
            found.append((version, sha))
    return list(reversed(found))


def cut(repo: str, sha: str, version: str, api: Api) -> None:
    """Write the annotated tag object for `sha`, then the ref that points at it."""
    tag = api("POST", f"repos/{repo}/git/tags", {"tag": version, "message": version, "object": sha, "type": "commit"})
    tag_sha = tag.get("sha")
    if not isinstance(tag_sha, str):
        raise SystemExit(f"release_tag: the API gave no tag object for {version}")
    api("POST", f"repos/{repo}/git/refs", {"ref": f"refs/tags/{version}", "sha": tag_sha})


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def first_parent_history(root: Path) -> list[Commit]:
    """Up to HISTORY_LIMIT first-parent commits of HEAD as (sha, subject), newest first."""
    out = git(root, "log", "--first-parent", f"-n{HISTORY_LIMIT}", "--format=%H%x1f%s", "HEAD")
    commits: list[Commit] = []
    for line in out.splitlines():
        sha, _, subject = line.partition("\x1f")
        commits.append((sha, subject))
    return commits


def changelog_at(root: Path, sha: str) -> str:
    """CHANGELOG.md as of `sha`; empty when the commit has none."""
    try:
        return git(root, "show", f"{sha}:CHANGELOG.md")
    except subprocess.CalledProcessError:
        return ""


def local_tags(root: Path) -> list[str]:
    return git(root, "tag", "--list", "v*").split()


def gh_api(method: str, endpoint: str, body: dict[str, object]) -> dict[str, object]:
    """Call the GitHub REST API through gh with `body` as JSON; the token comes from GH_TOKEN."""
    result = subprocess.run(
        ["gh", "api", "-X", method, endpoint, "--input", "-"],
        input=json.dumps(body),
        check=True,
        capture_output=True,
        text=True,
    )
    loaded = json.loads(result.stdout)
    if not isinstance(loaded, dict):
        raise SystemExit(f"release_tag: gh api {method} {endpoint} gave no JSON object")
    return loaded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--cut", action="store_true")
    parser.add_argument("--repo", required=True, help="ORG/REPO")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    if REPO.fullmatch(args.repo) is None:
        parser.error("--repo must be ORG/REPO")
    pending = pending_releases(
        first_parent_history(args.root),
        lambda sha: changelog_at(args.root, sha),
        local_tags(args.root),
    )
    if not pending:
        print("release_tag: no release tag is pending", file=sys.stderr)
        return 0
    for version, sha in pending:
        if args.plan:
            print(f"{version} {sha}")
        else:
            cut(args.repo, sha, version, gh_api)
            print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
