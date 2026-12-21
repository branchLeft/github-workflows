#!/usr/bin/env python3
"""Unit tests for tools/release_tag.py. Run: python3 tools/test_release_tag.py.

Stdlib only. The sabotage proof is tools/test_release_tag_sabotage.py.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import release_tag
from release_tag import cut, has_heading, pending_releases, version_in_subject

Commits = list[tuple[str, str]]


def changelog_for(commits: Commits) -> Callable[[str], str]:
    """A changelog lookup where each commit's CHANGELOG has the heading for its own release subject."""
    versions = {sha: version_in_subject(subject) for sha, subject in commits}
    return lambda sha: f"# Changelog\n\n## {versions[sha]}\n" if versions[sha] else ""


class SubjectTests(unittest.TestCase):
    def test_release_subject(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0"), "v2.1.0")

    def test_squash_merge_suffix(self) -> None:
        self.assertEqual(version_in_subject("Release v2.1.0 (#240)"), "v2.1.0")

    def test_other_subjects_refused(self) -> None:
        for subject in ("Release 2.1.0", "Release v2.1", "Fix v2.1.0", "Release v2.1.0 extra"):
            self.assertIsNone(version_in_subject(subject), subject)


class PendingTests(unittest.TestCase):
    def test_untagged_release_is_pending(self) -> None:
        commits: Commits = [("c3", "Release v2.2.0 (#250)"), ("c2", "Add a check (#249)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0"]), [("v2.2.0", "c3")])

    def test_tagged_release_is_not_pending(self) -> None:
        commits: Commits = [("c3", "Release v2.2.0 (#250)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0", "v2.2.0"]), [])

    def test_missed_tag_is_cut_by_a_later_run(self) -> None:
        # Two release merges with no tag: the run for c3 was superseded, a later run still finds c2.
        commits: Commits = [("c3", "Release v2.3.0 (#260)"), ("c2", "Release v2.2.0 (#250)"), ("c1", "Release v2.0.0 (#200)")]
        self.assertEqual(
            pending_releases(commits, changelog_for(commits), ["v2.0.0", "v2.1.0"]),
            [("v2.2.0", "c2"), ("v2.3.0", "c3")],
        )

    def test_walk_stops_at_newest_tagged_release(self) -> None:
        # v2.0.0 is untagged in history, but it is older than the tagged v2.1.0, so it is never cut.
        commits: Commits = [("c3", "Release v2.2.0 (#250)"), ("c2", "Release v2.1.0 (#240)"), ("c1", "Release v2.0.0 (#200)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), ["v2.1.0"]), [("v2.2.0", "c3")])

    def test_missing_changelog_entry_is_skipped(self) -> None:
        commits: Commits = [("c0", "Release v3.0.0")]
        self.assertEqual(pending_releases(commits, lambda sha: "", []), [])

    def test_no_release_commits(self) -> None:
        commits: Commits = [("c2", "Add a check (#241)")]
        self.assertEqual(pending_releases(commits, changelog_for(commits), []), [])

    def test_heading_must_match_exactly(self) -> None:
        self.assertFalse(has_heading("## v2.1.00\n", "v2.1.0"))
        self.assertTrue(has_heading("## v2.1.0\n", "v2.1.0"))


class CutTests(unittest.TestCase):
    def test_tag_object_then_ref(self) -> None:
        calls: list[tuple[str, str, dict[str, object]]] = []

        def api(method: str, endpoint: str, body: dict[str, object]) -> dict[str, object]:
            calls.append((method, endpoint, body))
            return {"sha": "tagobj"} if endpoint.endswith("/git/tags") else {}

        cut("branchLeft/github-workflows", "a" * 40, "v2.1.0", api)
        self.assertEqual(calls[0][1], "repos/branchLeft/github-workflows/git/tags")
        self.assertEqual(calls[0][2]["object"], "a" * 40)
        self.assertEqual(calls[0][2]["type"], "commit")
        self.assertEqual(calls[1][1], "repos/branchLeft/github-workflows/git/refs")
        self.assertEqual(calls[1][2], {"ref": "refs/tags/v2.1.0", "sha": "tagobj"})

    def test_reply_without_a_tag_object_is_refused_before_the_ref(self) -> None:
        calls: list[str] = []

        def api(method: str, endpoint: str, body: dict[str, object]) -> dict[str, object]:
            calls.append(endpoint)
            return {"message": "refused"}

        with self.assertRaises(SystemExit) as stop:
            cut(REPO, "a" * 40, "v2.1.0", api)
        self.assertIn("no tag object for v2.1.0", str(stop.exception))
        self.assertEqual(calls, [f"repos/{REPO}/git/tags"])


REPO = "example-org/example-repo"


class ScratchHistoryCase(unittest.TestCase):
    """A scratch repository whose history the tool reads with git, as the workflow's checkout."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # The repository's own identity and no signing: the host's git settings are not the subject.
        for args in (
            ["init", "--quiet", "--initial-branch=main"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "test@example.invalid"],
            ["config", "commit.gpgsign", "false"],
            ["config", "tag.gpgsign", "false"],
        ):
            self.git(*args)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def commit(self, subject: str, changelog: str | None = None) -> str:
        """One commit with this subject; `changelog` replaces CHANGELOG.md when given. Returns its sha."""
        if changelog is not None:
            (self.root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
            self.git("add", "CHANGELOG.md")
        self.git("commit", "--quiet", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD").strip()

    def release(self, version: str, number: int) -> str:
        return self.commit(f"Release {version} (#{number})", f"# Changelog\n\n## {version}\n")

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        """Run main() on the scratch repository; return its status, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = release_tag.main([*argv, "--root", str(self.root)])
        return status, out.getvalue(), err.getvalue()


class HistoryTests(ScratchHistoryCase):
    def test_history_is_newest_first_with_each_subject_whole(self) -> None:
        first = self.commit("Add a check (#1)")
        second = self.commit("Release v1.0.0 (#2): with a colon, a tab\tand a | bar")
        self.assertEqual(
            release_tag.first_parent_history(self.root),
            [(second, "Release v1.0.0 (#2): with a colon, a tab\tand a | bar"), (first, "Add a check (#1)")],
        )

    def test_history_follows_the_first_parent_only(self) -> None:
        # A release subject on a merged side branch is not a release merge on main.
        base = self.commit("Add a check (#1)")
        self.git("checkout", "--quiet", "-b", "side")
        self.release("v9.0.0", 2)
        self.git("checkout", "--quiet", "main")
        on_main = self.commit("Fix a check (#3)")
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge the side branch (#4)", "side")
        merge = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(
            release_tag.first_parent_history(self.root),
            [(merge, "Merge the side branch (#4)"), (on_main, "Fix a check (#3)"), (base, "Add a check (#1)")],
        )
        self.assertEqual(self.run_main("--plan", "--repo", REPO), (0, "", "release_tag: no release tag is pending\n"))

    def test_history_is_bounded(self) -> None:
        for number in range(4):
            self.commit(f"Change {number}")
        with mock.patch.object(release_tag, "HISTORY_LIMIT", 3):
            subjects = [subject for _, subject in release_tag.first_parent_history(self.root)]
        self.assertEqual(subjects, ["Change 3", "Change 2", "Change 1"])

    def test_changelog_is_read_as_of_the_commit(self) -> None:
        without = self.commit("Add a check (#1)")
        older = self.release("v1.0.0", 2)
        newer = self.release("v1.1.0", 3)
        self.assertEqual(release_tag.changelog_at(self.root, without), "")
        self.assertEqual(release_tag.changelog_at(self.root, older), "# Changelog\n\n## v1.0.0\n")
        self.assertEqual(release_tag.changelog_at(self.root, newer), "# Changelog\n\n## v1.1.0\n")

    def test_only_version_tags_are_listed(self) -> None:
        self.commit("Add a check (#1)")
        for tag in ("v1.0.0", "v1.1.0", "nightly", "release-v2.0.0"):
            self.git("tag", tag)
        self.assertEqual(sorted(release_tag.local_tags(self.root)), ["v1.0.0", "v1.1.0"])


class MainTests(ScratchHistoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.calls: list[tuple[str, str, dict[str, object]]] = []
        self.enterContext(mock.patch.object(release_tag, "gh_api", self.api))

    def api(self, method: str, endpoint: str, body: dict[str, object]) -> dict[str, object]:
        self.calls.append((method, endpoint, body))
        return {"sha": f"tag-object-for-{body['tag']}"} if endpoint.endswith("/git/tags") else {}

    def test_plan_prints_each_pending_release_oldest_first_and_cuts_nothing(self) -> None:
        self.release("v1.0.0", 1)
        self.git("tag", "v1.0.0")
        older = self.release("v1.1.0", 2)
        self.commit("Add a check (#3)")
        newer = self.release("v1.2.0", 4)
        self.commit("Fix a check (#5)")
        status, out, _ = self.run_main("--plan", "--repo", REPO)
        self.assertEqual((status, out), (0, f"v1.1.0 {older}\nv1.2.0 {newer}\n"))
        self.assertEqual(self.calls, [])

    def test_cut_tags_the_release_commit_and_not_the_tip(self) -> None:
        merged = self.release("v1.0.0", 1)
        tip = self.commit("Fix a check (#2)")
        status, out, _ = self.run_main("--cut", "--repo", REPO)
        self.assertEqual((status, out), (0, "v1.0.0\n"))
        self.assertNotEqual(merged, tip)
        self.assertEqual(
            self.calls,
            [
                (
                    "POST",
                    f"repos/{REPO}/git/tags",
                    {"tag": "v1.0.0", "message": "v1.0.0", "object": merged, "type": "commit"},
                ),
                ("POST", f"repos/{REPO}/git/refs", {"ref": "refs/tags/v1.0.0", "sha": "tag-object-for-v1.0.0"}),
            ],
        )

    def test_cut_makes_no_local_tag(self) -> None:
        self.release("v1.0.0", 1)
        self.run_main("--cut", "--repo", REPO)
        self.assertEqual(release_tag.local_tags(self.root), [])

    def test_nothing_pending_makes_no_call_and_exits_zero(self) -> None:
        self.release("v1.0.0", 1)
        self.git("tag", "v1.0.0")
        self.commit("Fix a check (#2)")
        for mode in ("--plan", "--cut"):
            with self.subTest(mode=mode):
                status, out, err = self.run_main(mode, "--repo", REPO)
                self.assertEqual((status, out), (0, ""))
                self.assertIn("no release tag is pending", err)
        self.assertEqual(self.calls, [])

    def test_release_subject_without_its_changelog_heading_is_not_cut(self) -> None:
        self.commit("Release v1.0.0 (#1)", "# Changelog\n\n## v0.9.0\n")
        status, out, _ = self.run_main("--cut", "--repo", REPO)
        self.assertEqual((status, out), (0, ""))
        self.assertEqual(self.calls, [])

    def test_a_repo_that_is_not_org_slash_name_is_refused_before_any_call(self) -> None:
        self.release("v1.0.0", 1)
        for repo in ("example-repo", "example-org/example-repo/git/refs", "example-org/example repo", ""):
            with self.subTest(repo=repo), self.assertRaises(SystemExit) as stop:
                self.run_main("--cut", "--repo", repo)
            self.assertEqual(stop.exception.code, 2)
        self.assertEqual(self.calls, [])

    def test_a_mode_is_required(self) -> None:
        with self.assertRaises(SystemExit) as stop:
            self.run_main("--repo", REPO)
        self.assertEqual(stop.exception.code, 2)


class GhApiTests(unittest.TestCase):
    def reply(self, stdout: str) -> mock.Mock:
        return mock.Mock(return_value=subprocess.CompletedProcess(["gh"], 0, stdout, ""))

    def test_body_is_sent_as_json_on_stdin(self) -> None:
        run = self.reply(json.dumps({"sha": "tagobj"}))
        with mock.patch.object(subprocess, "run", run):
            loaded = release_tag.gh_api("POST", f"repos/{REPO}/git/tags", {"tag": "v1.0.0"})
        self.assertEqual(loaded, {"sha": "tagobj"})
        self.assertEqual(run.call_args.args, (["gh", "api", "-X", "POST", f"repos/{REPO}/git/tags", "--input", "-"],))
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), {"tag": "v1.0.0"})
        self.assertIs(run.call_args.kwargs["check"], True)

    def test_reply_that_is_not_an_object_is_refused(self) -> None:
        with mock.patch.object(subprocess, "run", self.reply("[]")), self.assertRaises(SystemExit) as stop:
            release_tag.gh_api("POST", f"repos/{REPO}/git/refs", {})
        self.assertIn("gave no JSON object", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
