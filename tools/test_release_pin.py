#!/usr/bin/env python3
"""Tests for the pin step of the reusable workflows that check a tag of this repository.

Run: python3 tools/test_release_pin.py

The step "Resolve the commit this workflow was called at" is read out of each workflow's
text, and run under bash with a stub `gh` that answers from a fixture table keyed by the
exact REST endpoint the step asks for. An unanswered endpoint is a 404, as gh reports it.

Only ledger.yml's pin step changes: ansible-drift-check.yml's pin text must stay the same
as ansible-gated-apply.yml's (tools/test_ansible_gated_apply.py), so it is not changed here.

Each refusal case asserts the message of the one guard it targets, not only that the step
failed. A guard removed then changes the message, or lets the step through, so its case goes
red. Every guard of the step has one case, and the mutation round in the pull request
removes each guard in turn and shows its case red.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKFLOWS = HERE.parent / ".github" / "workflows"
STEP_NAME = "      - name: Resolve the commit this workflow was called at"
CLEANUP_NAME = "      - name: Remove the ledger tool this job checked out"
CLEANUP_IF = "        if: ${{ always() && steps.pin.outcome == 'success' }}"
SHARED = "branchLeft/github-workflows"
REPO = "branchLeft/caller"
RUN_ID = "4242"
TAG_OBJECT = "b750c9230123456789abcdef0123456789abcde0"
COMMIT = "0269e94661d9ae682ae0808c8a43da7f4fd6a92f"
OTHER_COMMIT = "1111111111111111111111111111111111111111"
RELEASE_SUBJECT = "Release v2.3.0 (#228)"
CHANGELOG = "# Changelog\n\n## v2.3.0\n\n- A caller sees a change.\n"

APP_TAGGER = {
    "name": "branchleft-release[bot]",
    "email": "1234+branchleft-release[bot]@users.noreply.github.com",
    "date": "2026-12-18T22:00:00Z",
}


def step_script(workflow: Path, step: str = STEP_NAME) -> str:
    """The bash of a named step, dedented, read from the workflow's text (no YAML parser here)."""
    lines = workflow.read_text(encoding="utf-8").splitlines()
    start = lines.index(step)
    run_at = next(i for i in range(start, len(lines)) if lines[i] == "        run: |")
    body = []
    for line in lines[run_at + 1 :]:
        if line.strip() and not line.startswith("          "):
            break
        body.append(line[10:] if line.strip() else "")
    return "\n".join(body) + "\n"


def run_record(workflow: str, ref: str | None, sha: str) -> dict[str, object]:
    """The run record a caller's run answers: the called workflow, pinned at `sha`."""
    entry: dict[str, object] = {
        "path": f"{SHARED}/.github/workflows/{workflow}@{ref or sha}",
        "sha": sha,
    }
    if ref is not None:
        entry["ref"] = ref
    return {"referenced_workflows": [entry]}


def tag_object(
    verified: bool, commit: str = COMMIT, tagger: dict[str, str] | None = None
) -> dict[str, object]:
    """A tag object as GitHub answers it. Unsigned tags carry no signature, only the reason."""
    verification: dict[str, object] = (
        {"verified": True, "reason": "valid"}
        if verified
        else {"verified": False, "reason": "unsigned", "signature": None, "payload": None}
    )
    return {
        "sha": TAG_OBJECT,
        "tag": "v2.3.0",
        "object": {"type": "commit", "sha": commit},
        "tagger": tagger if tagger is not None else APP_TAGGER,
        "verification": verification,
    }


def commit_answer(message: str, verified: bool = True, sha: str = COMMIT) -> dict[str, object]:
    return {
        "sha": sha,
        "commit": {
            "message": message,
            "verification": {
                "verified": verified,
                "reason": "valid" if verified else "unsigned",
            },
        },
    }


def stderr_only(message: str) -> dict[str, object]:
    """A fixture answer gh gives on failure: the message on stderr, exit 1."""
    return {"__stderr__": message}


def real_v230() -> dict[str, object]:
    """The shape of tag v2.3.0 as cut by the release App: unsigned, on a release merge on main."""
    return {
        f"repos/{SHARED}/git/tags/{TAG_OBJECT}": tag_object(False),
        f"repos/{SHARED}/commits/{COMMIT}": commit_answer(RELEASE_SUBJECT),
        f"repos/{SHARED}/compare/main...{COMMIT}": "behind",
        f"repos/{SHARED}/contents/CHANGELOG.md?ref={COMMIT}": CHANGELOG,
    }


def ref_record(workflow: str, ref: str | None = "refs/tags/v2.3.0") -> dict[str, object]:
    return run_record(workflow, ref, TAG_OBJECT)


class PinStepTest(unittest.TestCase):
    """Runs one workflow's pin step against a fixture table and reports its outcome."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="pin-test-"))
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.workspace = self.work / "workspace"
        self.workspace.mkdir()
        gh = self.bin / "gh"
        gh.write_text(STUB_GH, encoding="utf-8")
        gh.chmod(0o755)
        self.assertIsNotNone(shutil.which("jq"), "jq must be on PATH to run the pin step")

    def tearDown(self) -> None:
        shutil.rmtree(self.work, ignore_errors=True)

    def run_pin(
        self,
        workflow: str,
        record: dict[str, object] | None,
        table: dict[str, object],
        run_id: str = RUN_ID,
    ) -> tuple[bool, str, str]:
        """Run the step; return (accepted, pinned commit or '', the step's output text).

        A `record` of None leaves the run record unanswered, as a 404."""
        script = step_script(WORKFLOWS / workflow)
        script_path = self.work / f"{workflow}.sh"
        script_path.write_text(script, encoding="utf-8")
        runs = {} if record is None else {f"repos/{REPO}/actions/runs/{RUN_ID}": record}
        fixtures = {"runs": runs, "table": table}
        output = self.work / "github_output"
        output.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GH_STUB_FIXTURES": json.dumps(fixtures),
            "GH_TOKEN": "x",
            "REPO": REPO,
            "RUN_ID": run_id,
            "CALLED_WORKFLOW": f"{SHARED}/.github/workflows/{workflow}",
            "GITHUB_WORKSPACE": str(self.workspace),
            "GITHUB_OUTPUT": str(output),
            "RUNNER_TEMP": str(self.work),
            "HOME": str(self.work),
        }
        done = subprocess.run(  # noqa: S603
            ["/bin/bash", str(script_path)], env=env, capture_output=True, text=True, check=False
        )
        text = done.stdout + done.stderr
        pinned = ""
        for line in output.read_text(encoding="utf-8").splitlines():
            if line.startswith("sha="):
                pinned = line[len("sha=") :]
        return done.returncode == 0, pinned, text

    def assert_accepted(
        self,
        workflow: str,
        record: dict[str, object] | None,
        table: dict[str, object],
        commit: str = COMMIT,
    ) -> None:
        accepted, pinned, text = self.run_pin(workflow, record, table)
        self.assertTrue(accepted, f"refused, output:\n{text}")
        self.assertEqual(pinned, commit)

    def assert_refused(
        self,
        workflow: str,
        record: dict[str, object] | None,
        table: dict[str, object],
        because: str,
        run_id: str = RUN_ID,
    ) -> None:
        """Refused, and refused by the guard whose message contains `because`."""
        accepted, _, text = self.run_pin(workflow, record, table, run_id)
        self.assertFalse(accepted, f"accepted, output:\n{text}")
        self.assertIn("::error::", text)
        self.assertIn(because, text)

    def cases(self, workflow: str) -> None:
        """One refusal case per guard of the step, then the accepted shapes."""
        record = ref_record(workflow)
        v = real_v230  # a fresh fixture table each call

        # The real v2.3.0 shape: an unsigned tag the App cut on a release merge on main.
        self.assert_accepted(workflow, record, v())

        # Guard: the run id is a number.
        self.assert_refused(workflow, record, v(), "The run id is not a number", run_id="abc")

        # Guard: the run record can be read.
        self.assert_refused(workflow, None, v(), "The run record could not be read")

        # Guard: the run record names exactly one commit for the called workflow.
        first: dict[str, object] = {
            "path": f"{SHARED}/.github/workflows/{workflow}@refs/tags/v2.3.0",
            "sha": TAG_OBJECT,
            "ref": "refs/tags/v2.3.0",
        }
        second: dict[str, object] = dict(first, sha=OTHER_COMMIT)
        self.assert_refused(
            workflow,
            {"referenced_workflows": [first, second]},
            v(),
            "not exactly one",
        )

        # Guard: the pinned id is 40 lowercase hex digits.
        bad_sha = run_record(workflow, "refs/tags/v2.3.0", "NOTHEX")
        self.assert_refused(workflow, bad_sha, v(), "is not 40 lowercase hex digits. Refusing")

        # Guard: the workspace holds no .gw before the checkout (the cleanup test covers the rest).
        (self.workspace / ".gw").mkdir()
        self.assert_refused(workflow, record, v(), "already exists in the workspace")
        shutil.rmtree(self.workspace / ".gw")

        # Guard: the tag object's answer is JSON (a plain answer is not read).
        table = v()
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = "not json"
        self.assert_refused(workflow, record, table, "The answer for the tag object")

        # Guard: the tag object is a non-tag read failure (gh itself errors).
        table = v()
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = stderr_only("gh: a server error")
        self.assert_refused(
            workflow, record, table, "The tag object " + TAG_OBJECT + " could not be read"
        )

        # Guard: the tag object points at a commit, not another object type.
        table = v()
        tree = tag_object(False)
        tree["object"] = {"type": "tree", "sha": COMMIT}
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = tree
        self.assert_refused(workflow, record, table, "points at an object of type tree")

        # Guard: the commit the tag object points at has a 40-hex id.
        table = v()
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = tag_object(False, "NOTHEX")
        self.assert_refused(workflow, record, table, "points at a commit whose id is not 40")

        # Guard: exactly one tag ref names the tag object, and it is a vX.Y.Z tag.
        entry: dict[str, object] = {
            "path": f"{SHARED}/.github/workflows/{workflow}@refs/tags/v2.3.0",
            "sha": TAG_OBJECT,
            "ref": "refs/tags/v2.3.0",
        }
        two_refs: dict[str, object] = {
            "referenced_workflows": [entry, dict(entry, ref="refs/tags/v2.3.1")]
        }
        self.assert_refused(workflow, two_refs, v(), "does not name exactly one release tag")
        branch: dict[str, object] = {"referenced_workflows": [dict(entry, ref="refs/heads/main")]}
        self.assert_refused(workflow, branch, v(), "does not name exactly one release tag")
        rc: dict[str, object] = {"referenced_workflows": [dict(entry, ref="refs/tags/v2.3.0-rc1")]}
        self.assert_refused(workflow, rc, v(), "does not name exactly one release tag")

        # Guard: the commit the tag points at can be read.
        table = v()
        del table[f"repos/{SHARED}/commits/{COMMIT}"]
        self.assert_refused(workflow, record, table, f"The commit {COMMIT} of the tag object")

        # Guard: the commit answer is JSON.
        table = v()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = "not json"
        self.assert_refused(workflow, record, table, "answered no commit")

        # Guard: the commit is verified by GitHub.
        table = v()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = commit_answer(RELEASE_SUBJECT, verified=False)
        self.assert_refused(workflow, record, table, "is not verified by GitHub")

        # Guard: the comparison with main can be read.
        table = v()
        del table[f"repos/{SHARED}/compare/main...{COMMIT}"]
        self.assert_refused(workflow, record, table, "The comparison of")

        # Guard: the commit is on main (behind or identical).
        table = v()
        table[f"repos/{SHARED}/compare/main...{COMMIT}"] = "diverged"
        self.assert_refused(workflow, record, table, "is not on main")

        # Guard: the commit subject is the release merge of that version.
        table = v()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = commit_answer("Fix the drift check (#230)")
        self.assert_refused(workflow, record, table, "is not the release merge")
        table = v()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = commit_answer("Release v2.2.0 (#220)")
        self.assert_refused(workflow, record, table, "is not the release merge")

        # Guard: the CHANGELOG.md at the commit can be read.
        table = v()
        del table[f"repos/{SHARED}/contents/CHANGELOG.md?ref={COMMIT}"]
        self.assert_refused(
            workflow, record, table, f"The CHANGELOG.md of {COMMIT} could not be read"
        )

        # Guard: the CHANGELOG.md at the commit has the heading for this version.
        table = v()
        table[f"repos/{SHARED}/contents/CHANGELOG.md?ref={COMMIT}"] = "# Changelog\n\n## v2.2.0\n"
        self.assert_refused(workflow, record, table, "has no v2.3.0 entry")

        # Guard: a tag object that is gone and a tag ref named: the tag is lightweight.
        table = v()
        del table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"]
        self.assert_refused(workflow, record, table, "is lightweight")

        # Guard: an id that is neither a tag object nor a commit is refused.
        table = v()
        del table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"]
        self.assert_refused(
            workflow,
            run_record(workflow, None, TAG_OBJECT),
            table,
            "is neither a tag object nor a commit",
        )
        table = v()
        del table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"]
        table[f"repos/{SHARED}/git/commits/{TAG_OBJECT}"] = {"sha": OTHER_COMMIT}
        self.assert_refused(
            workflow, run_record(workflow, None, TAG_OBJECT), table, "answered a different id"
        )

        # A signed tag is still accepted, as before: its signature is the check.
        table = v()
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = tag_object(True)
        self.assert_accepted(workflow, record, table)


class CleanupTest(unittest.TestCase):
    """The ledger job's cleanup: removes only the .gw its own pin step let it check out."""

    def setUp(self) -> None:
        self.pin = PinStepTest()
        self.pin.setUp()
        # One folder for every step, as on a self-hosted runner whose work folder persists.
        self.work = self.pin.work
        self.workspace = self.pin.workspace
        self.script = self.work / "cleanup.sh"
        self.script.write_text(
            step_script(WORKFLOWS / "ledger.yml", CLEANUP_NAME), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.pin.tearDown()

    def cleanup(self) -> None:
        env = {"PATH": os.environ["PATH"], "GITHUB_WORKSPACE": str(self.workspace)}
        done = subprocess.run(  # noqa: S603
            ["/bin/bash", str(self.script)], env=env, capture_output=True, text=True, check=False
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_if_guard_is_in_the_workflow(self) -> None:
        lines = (WORKFLOWS / "ledger.yml").read_text(encoding="utf-8").splitlines()
        at = lines.index(CLEANUP_NAME)
        self.assertEqual(lines[at + 1], CLEANUP_IF)

    def test_two_runs_in_one_folder_both_start(self) -> None:
        record = ref_record("ledger.yml")
        accepted, _, text = self.pin.run_pin("ledger.yml", record, real_v230())
        self.assertTrue(accepted, text)
        (self.workspace / ".gw" / "tools").mkdir(parents=True)  # the checkout step's work
        self.cleanup()
        self.assertFalse((self.workspace / ".gw").exists())
        accepted, _, text = self.pin.run_pin("ledger.yml", record, real_v230())
        self.assertTrue(accepted, "the second run in the same folder was refused:\n" + text)

    def test_a_preexisting_gw_is_refused_and_left_alone(self) -> None:
        (self.workspace / ".gw" / "tools").mkdir(parents=True)
        marker = self.workspace / ".gw" / "tools" / "keep.txt"
        marker.write_text("someone else's", encoding="utf-8")
        accepted, _, text = self.pin.run_pin("ledger.yml", ref_record("ledger.yml"), real_v230())
        self.assertFalse(accepted)
        self.assertIn("already exists", text)
        self.assertEqual(marker.read_text(encoding="utf-8"), "someone else's")


class LedgerPinTest(PinStepTest):
    def test_ledger_pin(self) -> None:
        self.cases("ledger.yml")


STUB_GH = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
if not args or args[0] != "api":
    print("stub gh: only 'gh api' is stubbed", file=sys.stderr)
    sys.exit(2)
rest = args[1:]
endpoint = None
jq = None
skip = False
for i, a in enumerate(rest):
    if skip:
        skip = False
        continue
    if a in ("-H", "-X", "--input"):
        skip = True
        continue
    if a == "--jq":
        jq = rest[i + 1]
        skip = True
        continue
    if a.startswith("-"):
        continue
    endpoint = a
    break
fixtures = json.loads(os.environ["GH_STUB_FIXTURES"])
if endpoint in fixtures["runs"]:
    body = fixtures["runs"][endpoint]
elif endpoint in fixtures["table"]:
    body = fixtures["table"][endpoint]
else:
    print("gh: Not Found (HTTP 404)", file=sys.stderr)
    sys.exit(1)
if isinstance(body, dict) and "__stderr__" in body:
    print(body["__stderr__"], file=sys.stderr)
    sys.exit(1)
if jq is not None:
    out = subprocess.run(["jq", "-r", jq], input=json.dumps(body), capture_output=True, text=True, check=True).stdout
    sys.stdout.write(out)
elif isinstance(body, str):
    sys.stdout.write(body if body.endswith("\n") else body + "\n")
else:
    sys.stdout.write(json.dumps(body))
"""

if __name__ == "__main__":
    unittest.main()
