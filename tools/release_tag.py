#!/usr/bin/env python3
"""Cut the `vX.Y.Z` tag on the commit that merged a release pull request.

Usage: release_tag.py --plan --repo ORG/REPO --sha SHA [--root DIR]
       release_tag.py --cut --repo ORG/REPO --sha SHA [--root DIR]

--plan prints the version the commit releases, or nothing. A commit releases a
version when its subject is `Release vX.Y.Z` (the release pull request's title,
with or without a squash merge's `(#N)`), CHANGELOG.md at that commit has the
`## vX.Y.Z` heading, and no such tag exists yet.

--cut does the same check, then writes an annotated tag object and the ref
through the GitHub API, with the token in GH_TOKEN (the branchleft-release App).
The API tag is unsigned; the org tag ruleset requires a signature, so the App
must be a bypass actor on that ruleset, or the write is refused and the run fails.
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

Api = Callable[[str, str, dict[str, object]], dict[str, object]]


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


def plan(subject: str, changelog: str, tags: list[str]) -> str | None:
    """The version this commit releases, or None: not a release, no entry, or already tagged."""
    version = version_in_subject(subject)
    if version is None or not has_heading(changelog, version):
        return None
    if version in tags:
        return None
    return version


def cut(repo: str, sha: str, version: str, api: Api) -> None:
    """Write the annotated tag object for `sha`, then the ref that points at it."""
    tag = api("POST", f"repos/{repo}/git/tags", {"tag": version, "message": version, "object": sha, "type": "commit"})
    tag_sha = tag.get("sha")
    if not isinstance(tag_sha, str):
        raise SystemExit(f"release_tag: the API gave no tag object for {version}")
    api("POST", f"repos/{repo}/git/refs", {"ref": f"refs/tags/{version}", "sha": tag_sha})


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def read_commit(root: Path, sha: str) -> tuple[str, str]:
    """The subject of `sha` and its CHANGELOG.md; the changelog is empty when the commit has none."""
    subject = git(root, "log", "-1", "--format=%s", sha).strip()
    try:
        changelog = git(root, "show", f"{sha}:CHANGELOG.md")
    except subprocess.CalledProcessError:
        changelog = ""
    return subject, changelog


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
    parser.add_argument("--sha", required=True, help="the full commit id of the merge commit")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    if REPO.fullmatch(args.repo) is None:
        parser.error("--repo must be ORG/REPO")
    if SHA.fullmatch(args.sha) is None:
        parser.error("--sha must be a full commit id")
    subject, changelog = read_commit(args.root, args.sha)
    version = plan(subject, changelog, local_tags(args.root))
    if version is None:
        print("release_tag: no release to tag at this commit", file=sys.stderr)
        return 0
    if args.plan:
        print(version)
        return 0
    cut(args.repo, args.sha, version, gh_api)
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
