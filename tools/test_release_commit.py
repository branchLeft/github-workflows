"""Unit tests for tools/release_commit.py. Run: python3 tools/test_release_commit.py.

Each test works in a scratch git repository. git runs for real; every gh call is
answered by a recorded stand-in, so nothing reaches GitHub. Stdlib only.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

import release_commit
from release_commit import Change

REPO = "example-org/example-repo"
BLOB_SHA = "b" * 40
TREE_SHA = "c" * 40
COMMIT_SHA = "d" * 40
REAL_RUN = subprocess.run


class UnexpectedCommandError(Exception):
    """The tool ran a command this stand-in has no answer for."""


@dataclass(frozen=True)
class Call:
    """One gh call: the method, the endpoint and the JSON body it sent, if any."""

    method: str
    endpoint: str
    body: dict[str, object] | None


@dataclass
class FakeGh:
    """Answers gh as GitHub would for one release commit, and records each call."""

    verified: object = True
    branch_exists: bool = False
    blob_reply: str = json.dumps({"sha": BLOB_SHA})
    calls: list[Call] = field(default_factory=list)

    def run(
        self,
        command: list[str],
        *,
        input: str | None = None,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Stand in for subprocess.run: git runs for real, gh is answered here.

        Raises:
            UnexpectedCommandError: the command is neither git nor a gh api call of a known shape.
        """
        if command[0] == "git":
            return REAL_RUN(command, check=check, capture_output=capture_output, text=True)
        if command[:2] != ["gh", "api"]:
            raise UnexpectedCommandError(command)
        if "-X" not in command:
            # The bare read that asks whether the branch exists.
            self.calls.append(Call("GET", command[2], None))
            return subprocess.CompletedProcess(command, 0 if self.branch_exists else 1, "", "")
        method, endpoint = command[3], command[4]
        sends_body = command[5:] == ["--input", "-"]
        if sends_body != (input is not None):
            raise UnexpectedCommandError(command)
        body: dict[str, object] | None = json.loads(input) if input is not None else None
        self.calls.append(Call(method, endpoint, body))
        return subprocess.CompletedProcess(command, 0, self.reply(endpoint), "")

    def reply(self, endpoint: str) -> str:
        if endpoint.endswith("/git/blobs"):
            return self.blob_reply
        if endpoint.endswith("/git/trees"):
            return json.dumps({"sha": TREE_SHA})
        if endpoint.endswith("/git/commits"):
            return json.dumps({"sha": COMMIT_SHA, "verification": {"verified": self.verified}})
        return json.dumps({"ref": "refs/heads/release"})

    def sent(self, method: str, suffix: str) -> list[dict[str, object]]:
        """The bodies of the calls with this method whose endpoint ends with `suffix`."""
        return [
            call.body
            for call in self.calls
            if call.method == method and call.endpoint.endswith(suffix) and call.body is not None
        ]


class ScratchRepoCase(unittest.TestCase):
    """A scratch repository with one commit, as the working directory, and gh replaced."""

    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.chdir(self.dir))
        # The repository's own identity and no signing: the host's git settings are not the subject.
        for args in (
            ["init", "--quiet", "--initial-branch=main"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "test@example.invalid"],
            ["config", "commit.gpgsign", "false"],
        ):
            REAL_RUN(["git", *args], check=True)
        (self.dir / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
        (self.dir / "fragment.md").write_text("pending\n", encoding="utf-8")
        self.commit("first")
        self.gh = FakeGh()
        self.enterContext(mock.patch.object(subprocess, "run", self.gh.run))

    def commit(self, message: str) -> None:
        REAL_RUN(["git", "add", "-A"], check=True)
        REAL_RUN(["git", "commit", "--quiet", "-m", message], check=True)

    def head(self, revision: str = "HEAD") -> str:
        return REAL_RUN(
            ["git", "rev-parse", revision], check=True, capture_output=True, text=True
        ).stdout.strip()

    def run_main(self, branch: str = "release") -> tuple[int, str, str]:
        """Run main(); return its status, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = release_commit.main(["--repo", REPO, "--branch", branch, "--message", "Release v9.9.9"])
        return status, out.getvalue(), err.getvalue()


class ChangesTests(ScratchRepoCase):
    def test_added_modified_and_deleted_files_are_listed(self) -> None:
        (self.dir / "CHANGELOG.md").write_text("# Changelog\n\n## v9.9.9\n", encoding="utf-8")
        (self.dir / "fragment.md").unlink()
        (self.dir / "new.txt").write_text("new\n", encoding="utf-8")
        self.assertEqual(
            sorted(release_commit.changes(), key=lambda change: change.path),
            [Change("M", "CHANGELOG.md"), Change("D", "fragment.md"), Change("A", "new.txt")],
        )

    def test_untracked_file_is_listed_without_being_staged_first(self) -> None:
        (self.dir / "untracked.txt").write_text("x\n", encoding="utf-8")
        self.assertEqual(release_commit.changes(), [Change("A", "untracked.txt")])

    def test_clean_tree_lists_nothing(self) -> None:
        self.assertEqual(release_commit.changes(), [])

    def test_path_with_spaces_and_a_newline_is_one_change(self) -> None:
        name = "a file\nwith a newline.txt"
        (self.dir / name).write_text("x\n", encoding="utf-8")
        self.assertEqual(release_commit.changes(), [Change("A", name)])

    def test_rename_is_refused(self) -> None:
        # A rename has two paths per record, which the status/path pairing cannot hold.
        (self.dir / "big.txt").write_text("line\n" * 50, encoding="utf-8")
        self.commit("big")
        (self.dir / "big.txt").rename(self.dir / "moved.txt")
        with self.assertRaises(SystemExit) as stop:
            release_commit.changes()
        self.assertIn("unexpected change 'R100'", str(stop.exception))

    def test_type_change_is_refused(self) -> None:
        (self.dir / "fragment.md").unlink()
        (self.dir / "fragment.md").symlink_to("CHANGELOG.md")
        with self.assertRaises(SystemExit) as stop:
            release_commit.changes()
        self.assertIn("unexpected change 'T' to fragment.md", str(stop.exception))


class TreeEntryTests(ScratchRepoCase):
    def test_deleted_file_has_a_null_sha_and_makes_no_blob(self) -> None:
        entry = release_commit.tree_entry(REPO, Change("D", "fragment.md"))
        self.assertEqual(entry, {"path": "fragment.md", "mode": "100644", "type": "blob", "sha": None})
        self.assertEqual(self.gh.calls, [])

    def test_file_content_is_sent_as_base64_and_the_blob_sha_is_used(self) -> None:
        content = b"\x00\xff binary \n"
        (self.dir / "data.bin").write_bytes(content)
        entry = release_commit.tree_entry(REPO, Change("A", "data.bin"))
        self.assertEqual(entry, {"path": "data.bin", "mode": "100644", "type": "blob", "sha": BLOB_SHA})
        self.assertEqual(
            self.gh.calls,
            [
                Call(
                    "POST",
                    f"repos/{REPO}/git/blobs",
                    {"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"},
                )
            ],
        )

    def test_executable_file_keeps_its_mode(self) -> None:
        script = self.dir / "run.sh"
        script.write_text("#!/bin/sh\n", encoding="utf-8")
        script.chmod(0o755)
        self.assertEqual(release_commit.tree_entry(REPO, Change("A", "run.sh"))["mode"], "100755")


class GhApiTests(ScratchRepoCase):
    def test_reply_that_is_not_an_object_is_refused(self) -> None:
        self.gh.blob_reply = json.dumps(["not", "an", "object"])
        with self.assertRaises(SystemExit) as stop:
            release_commit.gh_api("POST", f"repos/{REPO}/git/blobs", {"content": "", "encoding": "base64"})
        self.assertIn("expected a JSON object", str(stop.exception))

    def test_call_without_a_body_sends_no_input(self) -> None:
        release_commit.gh_api("GET", f"repos/{REPO}/git/refs/heads/main")
        self.assertEqual(self.gh.calls, [Call("GET", f"repos/{REPO}/git/refs/heads/main", None)])


class MainTests(ScratchRepoCase):
    def change_the_tree(self) -> None:
        (self.dir / "CHANGELOG.md").write_text("# Changelog\n\n## v9.9.9\n", encoding="utf-8")
        (self.dir / "fragment.md").unlink()

    def test_nothing_changed_makes_no_call_and_exits_zero(self) -> None:
        status, out, err = self.run_main()
        self.assertEqual((status, out), (0, ""))
        self.assertIn("nothing changed", err)
        self.assertEqual(self.gh.calls, [])

    def test_commit_is_built_on_head_and_a_new_branch_is_created(self) -> None:
        self.change_the_tree()
        status, out, _ = self.run_main()
        self.assertEqual((status, out), (0, COMMIT_SHA + "\n"))
        tree = self.gh.sent("POST", "/git/trees")
        self.assertEqual(len(tree), 1)
        self.assertEqual(tree[0]["base_tree"], self.head("HEAD^{tree}"))
        self.assertEqual(
            tree[0]["tree"],
            [
                {"path": "CHANGELOG.md", "mode": "100644", "type": "blob", "sha": BLOB_SHA},
                {"path": "fragment.md", "mode": "100644", "type": "blob", "sha": None},
            ],
        )
        self.assertEqual(
            self.gh.sent("POST", "/git/commits"),
            [{"message": "Release v9.9.9", "tree": TREE_SHA, "parents": [self.head()]}],
        )
        self.assertEqual(
            self.gh.sent("POST", "/git/refs"), [{"ref": "refs/heads/release", "sha": COMMIT_SHA}]
        )
        self.assertEqual(self.gh.sent("PATCH", "/git/refs/heads/release"), [])

    def test_existing_branch_is_moved_by_force_and_not_created(self) -> None:
        self.change_the_tree()
        self.gh.branch_exists = True
        status, out, _ = self.run_main()
        self.assertEqual((status, out), (0, COMMIT_SHA + "\n"))
        self.assertEqual(
            self.gh.sent("PATCH", "/git/refs/heads/release"), [{"sha": COMMIT_SHA, "force": True}]
        )
        self.assertEqual(self.gh.sent("POST", "/git/refs"), [])

    def test_unverified_commit_is_refused_and_no_ref_is_written(self) -> None:
        self.change_the_tree()
        for verified in (False, None, "true", 1):
            with self.subTest(verified=verified):
                self.gh.calls.clear()
                self.gh.verified = verified
                with self.assertRaises(SystemExit) as stop:
                    self.run_main()
                self.assertIn(f"did not verify {COMMIT_SHA}", str(stop.exception))
                written = [call for call in self.gh.calls if "/git/refs" in call.endpoint]
                self.assertEqual(written, [])

    def test_commit_reply_without_a_verification_is_refused(self) -> None:
        self.change_the_tree()
        with (
            mock.patch.object(FakeGh, "reply", return_value=json.dumps({"sha": COMMIT_SHA})),
            self.assertRaises(SystemExit) as stop,
        ):
            self.run_main()
        self.assertIn("did not verify", str(stop.exception))

    def test_local_head_and_branches_are_left_alone(self) -> None:
        self.change_the_tree()
        before = self.head()
        self.run_main()
        self.assertEqual(self.head(), before)
        self.assertNotIn("release", os.listdir(self.dir / ".git" / "refs" / "heads"))


if __name__ == "__main__":
    unittest.main()
