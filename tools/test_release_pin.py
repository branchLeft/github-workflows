#!/usr/bin/env python3
"""Tests for the pin step of the reusable workflows that check a tag of this repository.

Run: python3 tools/test_release_pin.py

The step "Resolve the commit this workflow was called at" is read out of each workflow's
text, and run under bash with a stub `gh` that answers from a fixture table keyed by the
exact REST endpoint the step asks for. An unanswered endpoint is a 404, as gh reports it.
Each case asserts the step's exit status and, when accepted, the commit it pinned.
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


CLEANUP_NAME = "      - name: Remove the ledger tool this job checked out"
CLEANUP_IF = "        if: ${{ always() && steps.pin.outcome == 'success' }}"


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


def commit_answer(message: str, verified: bool = True) -> dict[str, object]:
    return {
        "sha": COMMIT,
        "commit": {
            "message": message,
            "verification": {"verified": verified, "reason": "valid" if verified else "unsigned"},
        },
    }


class Scenario:
    """One fixture table: endpoint -> the body gh prints, or None for a 404."""

    def __init__(self, table: dict[str, object]) -> None:
        self.table = table


def real_v230() -> dict[str, object]:
    """The shape of tag v2.3.0 as cut by the release App: unsigned, on a release merge on main."""
    return {
        f"repos/{SHARED}/git/tags/{TAG_OBJECT}": tag_object(False),
        f"repos/{SHARED}/commits/{COMMIT}": commit_answer(RELEASE_SUBJECT),
        f"repos/{SHARED}/compare/main...{COMMIT}": "behind",
        f"repos/{SHARED}/contents/CHANGELOG.md?ref={COMMIT}": CHANGELOG,
    }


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
        self.jq = shutil.which("jq")
        self.assertIsNotNone(self.jq, "jq must be on PATH to run the pin step")

    def tearDown(self) -> None:
        shutil.rmtree(self.work, ignore_errors=True)

    def run_pin(
        self, workflow: str, record: dict[str, object], table: dict[str, object]
    ) -> tuple[bool, str, str]:
        """Run the step; return (accepted, pinned commit or '', the step's output text)."""
        script = step_script(WORKFLOWS / workflow)
        script_path = self.work / f"{workflow}.sh"
        script_path.write_text(script, encoding="utf-8")
        fixtures = {"runs": {f"repos/{REPO}/actions/runs/{RUN_ID}": record}, "table": table}
        output = self.work / "github_output"
        output.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GH_STUB_FIXTURES": json.dumps(fixtures),
            "GH_TOKEN": "x",
            "REPO": REPO,
            "RUN_ID": RUN_ID,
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
        record: dict[str, object],
        table: dict[str, object],
        commit: str = COMMIT,
    ) -> None:
        accepted, pinned, text = self.run_pin(workflow, record, table)
        self.assertTrue(accepted, f"refused, output:\n{text}")
        self.assertEqual(pinned, commit)

    def assert_refused(
        self, workflow: str, record: dict[str, object], table: dict[str, object]
    ) -> None:
        accepted, _, text = self.run_pin(workflow, record, table)
        self.assertFalse(accepted, f"accepted, output:\n{text}")
        self.assertIn("::error::", text)

    def cases(self, workflow: str) -> None:
        """The five cases, run against one workflow's pin step."""
        record = run_record(workflow, "refs/tags/v2.3.0", TAG_OBJECT)

        # The real v2.3.0 shape: an unsigned tag the App cut on a release merge on main.
        self.assert_accepted(workflow, record, real_v230())

        # An unsigned tag on a commit that is not on main (the compare reports it diverged).
        table = real_v230()
        table[f"repos/{SHARED}/compare/main...{COMMIT}"] = "diverged"
        self.assert_refused(workflow, record, table)

        # An unsigned tag on a main commit that is not that version's release merge.
        table = real_v230()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = commit_answer("Fix the drift check (#230)")
        self.assert_refused(workflow, record, table)

        # A release merge for another version: the tag v2.3.0 is not that commit's release.
        table = real_v230()
        table[f"repos/{SHARED}/commits/{COMMIT}"] = commit_answer("Release v2.2.0 (#220)")
        self.assert_refused(workflow, record, table)

        # A forged tagger name alone: the name is typed by whoever made the tag, so the
        # commit facts decide. Here the commit is not on main and not a release merge.
        table = real_v230()
        table[f"repos/{SHARED}/git/tags/{TAG_OBJECT}"] = tag_object(False, OTHER_COMMIT, APP_TAGGER)
        table[f"repos/{SHARED}/commits/{OTHER_COMMIT}"] = commit_answer("Fix a thing (#999)")
        table[f"repos/{SHARED}/compare/main...{OTHER_COMMIT}"] = "diverged"
        table[f"repos/{SHARED}/contents/CHANGELOG.md?ref={OTHER_COMMIT}"] = CHANGELOG
        self.assert_refused(workflow, record, table)

        # A signed tag is still accepted, as before: its signature is the check.
        table = real_v230()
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
        record = run_record("ledger.yml", "refs/tags/v2.3.0", TAG_OBJECT)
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
        record = run_record("ledger.yml", "refs/tags/v2.3.0", TAG_OBJECT)
        accepted, _, text = self.pin.run_pin("ledger.yml", record, real_v230())
        self.assertFalse(accepted)
        self.assertIn("already exists", text)
        self.assertEqual(marker.read_text(encoding="utf-8"), "someone else's")


class LedgerPinTest(PinStepTest):
    def test_ledger_pin(self) -> None:
        self.cases("ledger.yml")


class DriftPinTest(PinStepTest):
    def test_drift_check_pin(self) -> None:
        self.cases("ansible-drift-check.yml")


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
