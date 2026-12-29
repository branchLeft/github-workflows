"""Tests of ansible-gated-apply.yml, ansible-drift-check.yml and ssh-check-hosts, per step.

Snapshot regeneration, env overrides and sabotage: test_ansible_gated_apply.md beside this file.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import yaml

import run_workflow_steps
import ssh_jump_proof
from ansible_gated_harness import Result, SandboxBase

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = Path(os.environ.get("ANSIBLE_GATED_APPLY_WORKFLOW", REPO / ".github/workflows/ansible-gated-apply.yml"))
SHA = "a" * 40
OTHER_SHA = "b" * 40
HOST_ONE = "deploy@host-one"
HOST_TWO = "deploy@host-two"
# The test hosts in the order the tests list them, which is how the calls of the hosts are put in order.
LISTED_HOSTS = [HOST_ONE, HOST_TWO, "deploy@host-three", "deploy@host-four"]

DRIFT_WORKFLOW = Path(os.environ.get("ANSIBLE_DRIFT_CHECK_WORKFLOW", REPO / ".github/workflows/ansible-drift-check.yml"))
ACTION = Path(os.environ.get("SSH_CHECK_HOSTS_ACTION", REPO / ".github/actions/ssh-check-hosts/action.yml"))
ACTION_USES = "./.gw/.github/actions/ssh-check-hosts"
JUMP_SELF_WORKFLOW = REPO / ".github/workflows/ssh-jump-self.yml"

DOC: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
JOBS: dict[str, dict[str, Any]] = DOC["jobs"]
DRIFT_DOC: dict[Any, Any] = yaml.safe_load(DRIFT_WORKFLOW.read_text())
DRIFT_JOBS: dict[str, dict[str, Any]] = DRIFT_DOC["jobs"]
ACTION_DOC: dict[Any, Any] = yaml.safe_load(ACTION.read_text())
ACTION_STEPS: list[dict[str, Any]] = ACTION_DOC["runs"]["steps"]

# Every file that holds step text the hygiene tests cover: label, path, and its steps by job.
WORKFLOW_FILES = (("gated", WORKFLOW, DOC), ("drift", DRIFT_WORKFLOW, DRIFT_DOC))
TEXT_FILES = (("gated", WORKFLOW), ("drift", DRIFT_WORKFLOW), ("action", ACTION))


def all_steps() -> list[tuple[str, str, dict[str, Any]]]:
    """Every step of the three files as (file label, job or "action", step)."""
    found: list[tuple[str, str, dict[str, Any]]] = []
    for label, _, doc in WORKFLOW_FILES:
        for name, job in doc["jobs"].items():
            found.extend((label, name, step) for step in job["steps"])
    found.extend(("action", "action", step) for step in ACTION_STEPS)
    return found


def find_step(job: str, step_id: str) -> dict[str, Any]:
    for step in JOBS[job]["steps"]:
        if step.get("id") == step_id:
            return step
    raise KeyError(f"{job}/{step_id}")


def find_step_named(job: str, fragment: str) -> dict[str, Any]:
    for step in JOBS[job]["steps"]:
        if fragment in step.get("name", ""):
            return step
    raise KeyError(f"{job}/{fragment}")


def action_step(step_id: str) -> dict[str, Any]:
    for step in ACTION_STEPS:
        if step.get("id") == step_id:
            return step
    raise KeyError(f"action/{step_id}")


def drift_step(job: str, step_id: str) -> dict[str, Any]:
    for step in DRIFT_JOBS[job]["steps"]:
        if step.get("id") == step_id:
            return step
    raise KeyError(f"drift/{job}/{step_id}")


def drift_step_named(job: str, fragment: str) -> dict[str, Any]:
    for step in DRIFT_JOBS[job]["steps"]:
        if fragment in step.get("name", ""):
            return step
    raise KeyError(f"drift/{job}/{fragment}")


# The stand-in agent. A key loaded with `ssh-add -` is kept under $STUB_DIR/agent, one file
# per key, named by the key's hex. Its first line is the public line the stand-in
# prints, which is derived from the key text alone, so the same key always gives the same
# line; the rest of the file is the private key text, which only the ssh stand-in reads.
AGENT_LOOKUP = """agent_key_for_pub() {
  local pub file
  pub=$(cat "$1")
  for file in "$STUB_DIR"/agent/*; do
    [ -f "$file" ] || continue
    if [ "$(head -n 1 "$file")" = "$pub" ]; then
      tail -n +2 "$file"
      return 0
    fi
  done
  return 1
}
"""

SSH_ADD_STUB = """#!/usr/bin/env bash
set -eu
if [ -z "${SSH_AUTH_SOCK:-}" ]; then
  echo "Could not open a connection to your authentication agent." >&2
  exit 2
fi
mkdir -p "$STUB_DIR/agent"
case "${1:-}" in
  -L)
    files=("$STUB_DIR"/agent/*)
    if [ ! -f "${files[0]}" ]; then
      echo "The agent has no identities." >&2
      exit 1
    fi
    for file in "${files[@]}"; do
      head -n 1 "$file"
    done
    ;;
  -)
    cat > "$STUB_DIR/ssh-add.input"
    key=$(cat "$STUB_DIR/ssh-add.input")
    [ -n "$key" ] || exit 1
    hex=$(printf '%s' "$key" | od -An -tx1 | tr -d ' \\n')
    # Each distinct key has a number, its line in the index; the agent file and the input copy carry it.
    touch "$STUB_DIR/ssh-add.index"
    number=$(grep -nxF -- "$hex" "$STUB_DIR/ssh-add.index" | head -n 1 | cut -d: -f1)
    if [ -z "$number" ]; then
      echo "$hex" >> "$STUB_DIR/ssh-add.index"
      number=$(wc -l < "$STUB_DIR/ssh-add.index" | tr -d ' ')
    fi
    printf 'ssh-stub-ed25519 %s\\n%s\\n' "$hex" "$key" > "$STUB_DIR/agent/$number"
    echo "$hex" >> "$STUB_DIR/ssh-add.log"
    # The bytes the key arrived as, kept after the agent is stopped.
    mv "$STUB_DIR/ssh-add.input" "$STUB_DIR/ssh-add.input.$number"
    ;;
  *)
    echo "ssh-add stand-in: unsupported arguments" >&2
    exit 2
    ;;
esac
"""

SSH_AGENT_STUB = """#!/usr/bin/env bash
set -eu
case "${1:-}" in
  -s)
    mkdir -p "$STUB_DIR/agent"
    printf 'SSH_AUTH_SOCK=%s; export SSH_AUTH_SOCK;\\n' "$STUB_DIR/agent.sock"
    printf 'SSH_AGENT_PID=4242; export SSH_AGENT_PID;\\n'
    ;;
  -k)
    /bin/rm -rf "$STUB_DIR/agent"
    printf 'unset SSH_AUTH_SOCK;\\n'
    ;;
  *)
    exit 2
    ;;
esac
"""

# The stand-in for ssh reads its standard input to the end, as the real ssh does
# when it is given none: a call inside a `while read` loop that does not take its
# input from /dev/null swallows the rest of the host list.
# An identity named as a .pub file, with SSH_AUTH_SOCK set, is answered from the
# stand-in agent: the offered key is the one loaded under that public line, and a
# public line the agent does not hold is an authentication failure.
SSH_STUB = """#!/usr/bin/env bash
set -eu
cat > /dev/null
@AGENT_LOOKUP@
dest="${@: -2:1}"
sha="${@: -1}"
echo "$*" >> "$STUB_DIR/ssh.log"
identity=""
arguments=("$@")
for index in "${!arguments[@]}"; do
  if [ "${arguments[$index]}" = -i ]; then
    identity="${arguments[$((index + 1))]}"
  fi
done
count_file="$STUB_DIR/$dest.count"
n=$(( $(cat "$count_file" 2> /dev/null || echo 0) + 1 ))
echo "$n" > "$count_file"
if [ -n "$identity" ] && [ "${identity%.pub}" != "$identity" ] && [ -n "${SSH_AUTH_SOCK:-}" ]; then
  offered=$(agent_key_for_pub "$identity") || { echo "ssh: Permission denied (publickey)." >&2; exit 255; }
  printf '%s\\n' "$offered" > "$STUB_DIR/$dest.offered"
fi
base="$STUB_DIR/$dest"
if [ -f "$base.$n.rc" ]; then
  base="$base.$n"
fi
sed "s/@SHA@/$sha/g" "$base.out"
sed "s/@SHA@/$sha/g" "$base.err" >&2
exit "$(cat "$base.rc")"
"""
SSH_STUB = SSH_STUB.replace("@AGENT_LOOKUP@", AGENT_LOOKUP)

TIMEOUT_STUB = """#!/usr/bin/env bash
echo "$1" >> "$STUB_DIR/timeout.log"
echo "$1 ${@: -2:1}" >> "$STUB_DIR/timeout-hosts.log"
shift
exec "$@"
"""

# Answers `date +%s` from a list of times, one per call, so a test controls the clock.
DATE_STUB = """#!/usr/bin/env bash
first=$(head -n 1 "$STUB_DIR/date.times")
tail -n +2 "$STUB_DIR/date.times" > "$STUB_DIR/date.rest"
mv "$STUB_DIR/date.rest" "$STUB_DIR/date.times"
printf '%s\\n' "$first"
"""

# Records the mode of each file it is asked to remove, then removes it.
RM_STUB = """#!/usr/bin/env bash
for arg in "$@"; do
  if [ -e "$arg" ]; then
    echo "$(ls -ld "$arg" | cut -c1-10) $arg" >> "$STUB_DIR/rm.log"
  fi
done
exec /bin/rm "$@"
"""

GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/gh.log"
printf '%s\\n' "$GH_HEAD"
"""


# Answers by the API path, as `gh api PATH [--jq EXPR]` does: the run record from
# run.json (exit code in gh.exit), and a tag or a commit of the shared repository
# See test_ansible_gated_apply.comments.md, block 9.
RECORD_GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/gh.log"
[ "$1" = api ] || exit 98
case "$2" in
  repos/*/actions/runs/*)
    code=$(cat "$STUB_DIR/gh.exit" 2> /dev/null || echo 0)
    if [ "$code" != 0 ]; then
      echo "gh: HTTP 403" >&2
      exit "$code"
    fi
    cat "$STUB_DIR/run.json"
    exit 0
    ;;
  repos/*/git/tags/*) kind=tag ;;
  repos/*/git/commits/*) kind=commit ;;
  *) exit 98 ;;
esac
if [ "$kind" = commit ] && [ ! -f "$STUB_DIR/commit.exit" ]; then
  if [ "$3" = --jq ]; then
    printf '%s\\n' "${2##*/}"
  else
    printf '{"sha":"%s"}\\n' "${2##*/}"
  fi
  exit 0
fi
[ -f "$STUB_DIR/$kind.exit" ] || exit 98
code=$(cat "$STUB_DIR/$kind.exit")
if [ "$code" = 0 ] && [ "$3" = --jq ]; then
  jq -r "$4" "$STUB_DIR/$kind.out"
else
  cat "$STUB_DIR/$kind.out"
fi
cat "$STUB_DIR/$kind.err" >&2
exit "$code"
"""


# A stand-in for yq v4 that answers only the one call the workflow makes,
# `yq -o=json . FILE`, by reading the file with PyYAML. Any other call, a missing
# file or a file that is not YAML exits non-zero, as yq does. It is not yq: the
# real yq runs in the self-test's own run of the discover job.
YQ_STUB = f"""#!{sys.executable}
import json
import sys

import yaml

if sys.argv[1:3] != ["-o=json", "."] or len(sys.argv) != 4:
    sys.exit(64)
try:
    with open(sys.argv[3], encoding="utf-8") as handle:
        print(json.dumps(yaml.safe_load(handle)))
except (OSError, yaml.YAMLError):
    sys.exit(1)
"""


def summary_line(verdict: str, code: int, mode: str, commit: str, changed: int | str, reason: str = "ok", floor: str = "") -> str:
    return (
        f"pull-trigger verdict={verdict} exit={code} reason={reason} mode={mode} "
        f"commit={commit} playbook=ansible/playbooks/host.yml changed={changed}{floor}\n"
    )


def real_refusal(verdict: str, code: int, mode: str, reason: str, floor: str = "") -> str:
    """The line pull_trigger.py prints for a verdict that carries no count: changed=-, as every refusal, busy and failure does."""
    return summary_line(verdict, code, mode, "@SHA@", "-", reason, floor)


PER_HOST_ERROR_FILE = re.compile(r"/host\.err\.[0-9]{5}$")


class Sandbox(SandboxBase):
    """A scratch directory with stubs on PATH and the files the runner provides."""

    def __init__(self, test: unittest.TestCase, gh_stub: str = GH_STUB) -> None:
        super().__init__(
            test,
            "gated-apply-test-",
            (
                ("ssh", SSH_STUB),
                ("ssh-agent", SSH_AGENT_STUB),
                ("ssh-add", SSH_ADD_STUB),
                ("timeout", TIMEOUT_STUB),
                ("gh", gh_stub),
                ("yq", YQ_STUB),
            ),
        )
        # The file a step appends to for the steps after it, as the runner provides one.
        self.github_env = self.dir / "github-env"
        self.github_env.write_text("")

    def host(self, dest: str, code: int, out: str, err: str = "", second: tuple[int, str, str] | None = None) -> None:
        self.stubs.joinpath(f"{dest}.rc").write_text(f"{code}\n")
        self.stubs.joinpath(f"{dest}.out").write_text(out)
        self.stubs.joinpath(f"{dest}.err").write_text(err)
        if second is not None:
            self.stubs.joinpath(f"{dest}.2.rc").write_text(f"{second[0]}\n")
            self.stubs.joinpath(f"{dest}.2.out").write_text(second[1])
            self.stubs.joinpath(f"{dest}.2.err").write_text(second[2])

    def ssh_log(self) -> list[str]:
        """The calls, grouped by destination (in the order the tests list the hosts), each host's own calls in order.

        The hosts are asked at once, so the order of their first calls is not fixed.
        """
        path = self.stubs / "ssh.log"
        lines = path.read_text().splitlines() if path.exists() else []

        def rank(line: str) -> tuple[int, str]:
            found = re.search(r" -- (\S+)", line)
            dest = found.group(1) if found else ""
            return (LISTED_HOSTS.index(dest) if dest in LISTED_HOSTS else len(LISTED_HOSTS), dest)

        return sorted(lines, key=rank)

    def calls(self, dest: str) -> int:
        path = self.stubs / f"{dest}.count"
        return int(path.read_text()) if path.exists() else 0

    def removals(self) -> list[str]:
        """The mode and path of each existing file `rm` was asked to remove, when the rm stand-in is on PATH."""
        return [line for line in self.all_removals() if not PER_HOST_ERROR_FILE.search(line)]

    def all_removals(self) -> list[str]:
        """Every removal, including the error file of each host's job (host.err.NNNNN), which the apply makes."""
        path = self.stubs / "rm.log"
        return path.read_text().splitlines() if path.exists() else []

    def timeouts(self) -> list[str]:
        """The limit given to each call of `timeout`, in order."""
        path = self.stubs / "timeout.log"
        return path.read_text().splitlines() if path.exists() else []

    def timeouts_by_host(self) -> list[tuple[str, str]]:
        """The (destination, limit) of each call of `timeout`, in the order the calls were made.

        The hosts are asked at once, so compare these as a set, not as a sequence.
        """
        path = self.stubs / "timeout-hosts.log"
        pairs = []
        for line in path.read_text().splitlines() if path.exists() else []:
            limit, dest = line.split(" ", 1)
            pairs.append((dest, limit))
        return pairs

    def clock(self, *times: int) -> None:
        """Make `date +%s` answer these times, one per call."""
        self.stub("date", DATE_STUB)
        self.stubs.joinpath("date.times").write_text("".join(f"{t}\n" for t in times))

    def run(self, step: dict[str, Any], values: dict[str, str], extra: dict[str, str] | None = None) -> Result:
        extra = dict(extra or {})
        if "ssh-check-hosts/host_fanout.py" in step.get("run", "") and "GITHUB_WORKSPACE" not in extra:
            # The apply job's checkout of the shared actions, which holds the script that reports the hosts.
            extra.update(shared_actions_workspace(self))
        if "ssh-check-hosts/host_fanout.py" in step.get("run", ""):
            # A workspace the test made (a clone of a source tree) gets the same checkout of the actions.
            link = Path(extra["GITHUB_WORKSPACE"]) / ".gw"
            if not link.exists():
                link.symlink_to(REPO)
        declared = set(step.get("env", {}))
        given = set(values)
        if declared != given:
            raise AssertionError(f"step env mismatch: missing {declared - given}, unexpected {given - declared}")
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "RUNNER_TEMP": str(self.temp),
            "GITHUB_OUTPUT": str(self.output),
            "GITHUB_STEP_SUMMARY": str(self.summary),
            "GITHUB_ENV": str(self.github_env),
            "GITHUB_WORKSPACE": str(REPO),
            # Where the runner puts the action's own files, the scan script among them.
            "GITHUB_ACTION_PATH": str(ACTION.parent),
            "STUB_DIR": str(self.stubs),
            **extra,
            **values,
        }
        return self.run_script(step["run"], env, self.dir)


def plan_guard_env(**changes: str) -> dict[str, str]:
    values = {
        "EVENT_NAME": "push",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "IS_FORK": "false",
        "SHA": SHA,
        "ENVIRONMENT": "production",
        "PLAN_ENVIRONMENT": "ansible-plan",
        "DRY_RUN": "false",
        "DRY_RUN_STUB": "",
    }
    values.update(changes)
    return values


def composite_validate_env(**changes: str) -> dict[str, str]:
    values = {
        "HOSTS": f"{HOST_ONE}\n{HOST_TWO}\n",
        "SHA": SHA,
        "SSH_KEY": "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789",
        "HOST_KEYS": "",
        "DRY_RUN": "false",
        "DRY_RUN_STUB": "",
        "FAIL_ON_CHANGES": "false",
        "SKIP_FAILED_HOSTS": "false",
        "ONLY_HOSTS": "",
        "HOST_TIMEOUT_MINUTES": "65",
        "TOTAL_TIMEOUT_MINUTES": "",
        "JUMP_HOST": "",
        "JUMP_KEY": "",
        "JUMP2_HOST": "",
        "JUMP2_KEY": "",
        "JUMP2_HOSTS": "",
        "PUSH_HOSTS": "",
        "PUSH_PLAYBOOK": "",
        "PUSH_DRY_RUN_STUB": "",
        "PUSH_REPO_PRIVATE": "",
    }
    values.update(changes)
    return values


def digest(hosts: list[str]) -> str:
    return hashlib.sha256(" ".join(hosts).encode()).hexdigest()


def expected_ssh_call(dest: str, sha: str) -> list[str]:
    """The exact arguments the plan and apply steps pass to ssh, key and known-hosts paths named."""
    return [
        "-T", "-i", "KEY", "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=KNOWN",
        "-o", "GlobalKnownHostsFile=/dev/null", "-o", "ConnectTimeout=30",
        "-o", "ServerAliveInterval=30", "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
        "--", dest, sha,
    ]


def ssh_call_with_paths_named(line: str) -> list[str]:
    tokens = line.split(" ")
    if "-i" in tokens:
        tokens[tokens.index("-i") + 1] = "KEY"
    return ["UserKnownHostsFile=KNOWN" if token.startswith("UserKnownHostsFile=") else token for token in tokens]


SELF_WORKFLOW = REPO / ".github/workflows/ansible-gated-apply-self.yml"
ACTION_SELF_WORKFLOW = REPO / ".github/workflows/ssh-check-hosts-self.yml"
SNAPSHOT = REPO / "tools/ansible-gated-apply.structure.json"
# A bare constant false: `${{ false }}`, or `false` as a whole operand of && or ||.
# The comparison `inputs.dry-run == false` is not a bare constant and is allowed.
BARE_FALSE = re.compile(r"\$\{\{\s*false\s*\}\}|(^|[&|(]\s*)false(\s*$|\s*[&|)])")


def key_name(key: Any) -> str:
    return "on" if key is True else str(key)


def step_structure(step: dict[str, Any]) -> dict[str, Any]:
    """A step as data, with its `run:` body replaced by the SHA-256 of its text."""
    entry: dict[str, Any] = {}
    for key, value in step.items():
        if key == "run":
            entry["run-sha256"] = hashlib.sha256(str(value).encode()).hexdigest()
        else:
            entry[key_name(key)] = value
    return entry


def structure(doc: dict[Any, Any]) -> dict[str, Any]:
    """Every key of a workflow at every level, with the text of each `run:` body reduced to its hash."""
    result: dict[str, Any] = {}
    for key, value in doc.items():
        if key != "jobs":
            result[key_name(key)] = value
    jobs: dict[str, Any] = {}
    for name, job in doc["jobs"].items():
        entry: dict[str, Any] = {key_name(k): v for k, v in job.items() if k != "steps"}
        if "steps" in job:
            entry["steps"] = [step_structure(step) for step in job["steps"]]
        jobs[name] = entry
    result["jobs"] = jobs
    return result


def action_structure(doc: dict[Any, Any]) -> dict[str, Any]:
    """A composite action as data: every key, with each step's `run:` body reduced to its hash."""
    result: dict[str, Any] = {}
    for key, value in doc.items():
        if key != "runs":
            result[key_name(key)] = value
    runs = {key_name(k): v for k, v in doc["runs"].items() if k != "steps"}
    runs["steps"] = [step_structure(step) for step in doc["runs"]["steps"]]
    result["runs"] = runs
    return result


def snapshot_text() -> str:
    """The structure of every workflow and action of this module, as the committed snapshot must hold it."""
    every = {
        "gated": structure(DOC),
        "self": structure(yaml.safe_load(SELF_WORKFLOW.read_text())),
        "drift": structure(DRIFT_DOC),
        "action": action_structure(ACTION_DOC),
        "action-self": structure(yaml.safe_load(ACTION_SELF_WORKFLOW.read_text())),
        "jump-self": structure(yaml.safe_load(JUMP_SELF_WORKFLOW.read_text())),
    }
    return json.dumps(every, indent=2, sort_keys=True) + "\n"


class StructureTests(unittest.TestCase):
    def test_every_workflow_and_the_action_match_the_committed_structure_snapshot(self) -> None:
        self.assertEqual(
            SNAPSHOT.read_text(),
            snapshot_text(),
            "a workflow or the action changed: regenerate with `python3 tools/test_ansible_gated_apply.py --write-snapshot`",
        )

    def test_no_job_or_step_condition_is_a_bare_constant_false(self) -> None:
        self_doc: dict[Any, Any] = yaml.safe_load(SELF_WORKFLOW.read_text())
        action_self_doc: dict[Any, Any] = yaml.safe_load(ACTION_SELF_WORKFLOW.read_text())
        for label, doc in (("gated", DOC), ("self", self_doc), ("drift", DRIFT_DOC), ("action-self", action_self_doc)):
            for name, job in doc["jobs"].items():
                texts = [job.get("if")] + [step.get("if") for step in job.get("steps", [])]
                for text in texts:
                    if text is not None:
                        with self.subTest(workflow=label, job=name, condition=str(text)):
                            self.assertNotRegex(str(text), BARE_FALSE)

    def test_the_only_trigger_is_workflow_call(self) -> None:
        self.assertEqual(set(DOC[True]), {"workflow_call"})
        self.assertEqual(set(DRIFT_DOC[True]), {"workflow_call"})

    def test_no_pull_request_target_and_no_continue_on_error(self) -> None:
        for label, path in TEXT_FILES:
            with self.subTest(file=label):
                text = path.read_text()
                self.assertNotIn("pull_request_target", text)
                self.assertNotIn("continue-on-error", text)

    def test_permissions_are_read_only_everywhere_in_the_gated_workflow(self) -> None:
        self.assertEqual(DOC["permissions"], {"contents": "read"})
        for name, job in JOBS.items():
            # discover reads the run history through the API for prepare-command, as plan reads the run record.
            if name in ("plan", "discover"):
                self.assertEqual(job["permissions"], {"actions": "read", "contents": "read"})
            else:
                self.assertNotIn("permissions", job, name)
        self.assertNotRegex(WORKFLOW.read_text(), r"(?m)^\s*[a-z-]+:\s*write\s*$")

    def test_every_action_is_pinned_to_a_commit_with_a_version_comment_or_is_the_one_checked_out_action(self) -> None:
        found: dict[str, list[str]] = {}
        for label, path in TEXT_FILES:
            uses = re.findall(r"(?m)^\s*(?:- )?uses:\s*(\S+)(.*)$", path.read_text())
            found[label] = [target for target, _ in uses]
            for target, rest in uses:
                with self.subTest(file=label, uses=target):
                    if target == ACTION_USES:
                        self.assertIn(label, ("gated", "drift"))
                        continue
                    self.assertRegex(target, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
                    self.assertRegex(rest, r"^\s+# v\d")
        self.assertTrue(found["gated"])
        # The action's uses are the uploads of the failed hosts' shown output and of the task record, pinned like any other.
        self.assertEqual(found["action"], ["actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"] * 2)
        self.assertEqual(found["drift"].count(ACTION_USES), 1)
        self.assertEqual(found["gated"].count(ACTION_USES), 1)

    def test_every_job_sets_a_timeout(self) -> None:
        for label, _, doc in WORKFLOW_FILES:
            for name, job in doc["jobs"].items():
                self.assertIn("timeout-minutes", job, f"{label}/{name}")

    def test_no_expression_inside_a_run_body(self) -> None:
        for label, name, step in all_steps():
            self.assertNotIn("${{", step.get("run", ""), f"{label}/{name}/{step.get('name')}")

    def test_every_run_step_of_the_action_names_bash_and_stops_on_error(self) -> None:
        for step in ACTION_STEPS:
            if "run" not in step:
                continue
            with self.subTest(step=step.get("name")):
                self.assertEqual(step.get("shell"), "bash")
                self.assertTrue(step["run"].startswith("set -euo pipefail\n"))

    def test_the_plan_job_calls_the_action_from_the_checkout_and_passes_the_plan_inputs(self) -> None:
        step = find_step("plan", "ssh")
        self.assertEqual(step["uses"], ACTION_USES)
        self.assertEqual(
            step["with"],
            {
                "hosts": "${{ secrets.ssh_hosts }}",
                "known-hosts": "${{ secrets.ssh_known_hosts }}",
                "check-key": "${{ secrets.ssh_check_key }}",
                "host-check-keys": "${{ secrets.ssh_host_check_keys }}",
                "jump-host": "${{ secrets.ssh_jump_host }}",
                "jump-key": "${{ secrets.ssh_jump_key }}",
                "jump2-host": "${{ secrets.ssh_jump2_host }}",
                "jump2-key": "${{ secrets.ssh_jump2_key }}",
                "jump2-hosts": "${{ secrets.ssh_jump2_hosts }}",
                "push-hosts": "${{ secrets.ssh_push_hosts }}",
                "push-playbook": "${{ inputs.push-playbook }}",
                "push-dry-run-stub": "${{ inputs.push-dry-run-stub }}",
                "push-repo-private": "${{ github.event.repository.private }}",
                "sha": "${{ steps.guard.outputs.sha }}",
                "dry-run": "${{ inputs.dry-run }}",
                "dry-run-stub": "${{ inputs.dry-run-stub }}",
                "working-directory": "${{ inputs.working-directory }}",
                "host-timeout": "${{ inputs.host-timeout-minutes }}",
                "environment": "${{ inputs.environment }}",
                "skip-failed-hosts": "${{ inputs.skip-failed-hosts }}",
                "only-hosts": "${{ inputs.only-hosts }}",
                "previous-task-record": "${{ steps.previous.outputs.path }}",
                "task-record-name": "ansible-plan-task-record",
            },
        )
        self.assertNotIn("fail-on-changes", step["with"])
        self.assertNotIn("total-timeout", step["with"])

    def test_the_drift_job_is_bounded_by_the_caller_input_and_gives_the_hosts_less_than_that(self) -> None:
        self.assertEqual(DRIFT_JOBS["drift"]["timeout-minutes"], "${{ inputs.check-timeout-minutes }}")
        guard = drift_step("drift", "guard")
        self.assertEqual(guard["env"]["CHECK_TIMEOUT"], "${{ inputs.check-timeout-minutes }}")
        self.assertEqual(drift_step_named("drift", "Check every host")["with"]["total-timeout"], "${{ steps.guard.outputs.budget }}")

    def test_the_plan_job_outputs_come_from_the_steps_that_make_them(self) -> None:
        self.assertEqual(
            JOBS["plan"]["outputs"],
            {
                "has_changes": "${{ steps.ssh.outputs.has-changes }}",
                "sha": "${{ steps.guard.outputs.sha }}",
                "shared_sha": "${{ steps.pin.outputs.sha }}",
                "hosts_digest": "${{ steps.ssh.outputs.hosts-digest }}",
                "push_hosts_digest": "${{ steps.ssh.outputs.push-hosts-digest }}",
                "jump2_hosts_digest": "${{ steps.ssh.outputs.jump2-hosts-digest }}",
                "apply_hosts": "${{ steps.ssh.outputs.apply-hosts }}",
                "clean_hosts": "${{ steps.ssh.outputs.clean-hosts }}",
                "apply_names": "${{ steps.ssh.outputs.apply-names }}",
                "unnamed_changing_hosts": "${{ steps.ssh.outputs.unnamed-changing-hosts }}",
                "failed_hosts": "${{ steps.ssh.outputs.failed-hosts }}",
                "failed_tasks": "${{ steps.ssh.outputs.failed-tasks }}",
            },
        )
        self.assertEqual(ACTION_DOC["outputs"]["failed-tasks"]["value"], "${{ steps.report.outputs.failed_tasks }}")
        self.assertEqual(ACTION_DOC["outputs"]["apply-hosts"]["value"], "${{ steps.report.outputs.apply_hosts }}")
        self.assertEqual(ACTION_DOC["outputs"]["failed-hosts"]["value"], "${{ steps.report.outputs.failed_hosts }}")
        self.assertEqual(
            ACTION_DOC["outputs"]["has-changes"]["value"], "${{ steps.report.outputs.has_changes }}"
        )
        self.assertEqual(
            ACTION_DOC["outputs"]["hosts-digest"]["value"], "${{ steps.validate.outputs.hosts_digest }}"
        )
        self.assertEqual(
            ACTION_DOC["outputs"]["push-hosts-digest"]["value"], "${{ steps.validate.outputs.push_hosts_digest }}"
        )

    def test_the_host_list_is_validated_in_the_action_and_nowhere_else(self) -> None:
        pattern = "[a-z_][a-z0-9_-]{0,31}@"
        bound = '"$count" -le 50'
        counts = {label: (path.read_text().count(pattern), path.read_text().count(bound)) for label, path in TEXT_FILES}
        # The apply step holds one copy of the pattern, to hold the jump host to the
        # form of a hosts line; the parity test proves it equals the action's. It
        # validates no host list and applies no bound on the count.
        self.assertEqual(counts, {"gated": (1, 0), "drift": (0, 0), "action": (1, 1)})
        self.assertEqual(find_step_named("apply", "Apply on each host")["run"].count(pattern), 1)

    def test_the_apply_job_is_gated(self) -> None:
        job = JOBS["apply"]
        self.assertEqual(job["environment"], "${{ inputs.environment }}")
        # The plan no longer waits for lint and the shards, so the apply does: it needs all four.
        self.assertEqual(job["needs"], ["discover", "lint", "shard", "plan"])
        # The whole condition, every term joined by &&. A term joined by || would
        # pass a per-term assertIn, so the test compares the entire string.
        condition = " ".join(str(job["if"]).split())
        self.assertEqual(
            condition,
            "!cancelled() && !failure() "
            "&& needs.discover.outputs.delivery == 'true' "
            "&& (needs.lint.result == 'success' || (needs.lint.result == 'skipped' && needs.discover.outputs.lint_runs == 'false')) "
            "&& (needs.shard.result == 'success' || (needs.shard.result == 'skipped' && needs.discover.outputs.shards_run == 'false')) "
            "&& needs.plan.result == 'success' "
            "&& needs.plan.outputs.has_changes != 'false' "
            "&& inputs.dry-run == false "
            "&& inputs.environment != ''",
        )
        self.assertFalse(job["concurrency"]["cancel-in-progress"])

    def test_the_apply_job_leads_with_a_status_function_so_a_skipped_lint_does_not_skip_it(self) -> None:
        # The merge queue skips lint and shard, and plan still succeeds. Without a
        # status function in the condition, GitHub's implicit success() reads the
        # skipped jobs as failed and skips apply. The status function must come
        # first, and the five clauses that gate apply must all remain.
        condition = " ".join(str(JOBS["apply"]["if"]).split())
        first = condition.split("&&")[0].strip()
        self.assertIn(
            first,
            ("!cancelled()", "always()"),
            f"the apply job's condition has no leading status function (!cancelled() or always()); it starts with {first!r}",
        )
        for named in (
            "needs.discover.outputs.delivery",
            "needs.lint.result",
            "needs.shard.result",
            "needs.plan.result == 'success'",
            "has_changes",
            "inputs.dry-run",
            "inputs.environment",
        ):
            self.assertIn(named, condition)

    def test_the_plan_job_runs_only_for_delivery_and_starts_beside_lint_and_the_shards(self) -> None:
        # The plan needs discover and nothing else, so a delivery waits for a runner once for the
        # checks and the plan together. A discover that a newer run cancelled is not success, so
        # the plan of a superseded run never starts. !failure() alone would not catch it.
        self.assertEqual(JOBS["plan"]["needs"], ["discover"])
        self.assertEqual(
            " ".join(str(JOBS["plan"]["if"]).split()),
            "${{ !cancelled() "
            "&& needs.discover.result == 'success' "
            "&& needs.discover.outputs.delivery == 'true' }}",
        )
        # The plan runs in the environment the caller names, which holds the check key and the host
        # list. It is never the apply's `inputs.environment`, whose approval would then hold the plan.
        self.assertEqual(JOBS["plan"]["environment"], "${{ inputs.plan-environment }}")
        self.assertNotEqual(JOBS["plan"]["environment"], JOBS["apply"]["environment"])

    def test_the_apply_waits_for_lint_the_shards_and_the_plan_all_passed_or_skipped(self) -> None:
        # With the plan beside the shards, nothing but the apply keeps a failed shard from a host.
        # A skipped job passes only where discover said it would not run, so a job that was to run
        # and was skipped (or cancelled) never lets an apply through.
        apply = " ".join(str(JOBS["apply"]["if"]).split())
        for need, output in (("lint", "lint_runs"), ("shard", "shards_run")):
            with self.subTest(need=need):
                self.assertIn(
                    f"&& (needs.{need}.result == 'success' || (needs.{need}.result == 'skipped' && needs.discover.outputs.{output} == 'false'))",
                    apply,
                )
        self.assertEqual(set(JOBS["apply"]["needs"]), {"discover", "lint", "shard", "plan"})

    def test_each_key_is_read_by_one_job_only(self) -> None:
        for name, job in JOBS.items():
            text = json.dumps(job)
            self.assertEqual("secrets.ssh_apply_key" in text, name == "apply", name)
            self.assertEqual("secrets.ssh_check_key" in text, name == "plan", name)

    def test_the_jump_secrets_are_read_by_the_plan_jobs_action_step_and_the_apply_step_only(self) -> None:
        for secret in ("secrets.ssh_jump_host", "secrets.ssh_jump_key"):
            for name, job in JOBS.items():
                with self.subTest(secret=secret, job=name):
                    self.assertEqual(secret in json.dumps(job), name in ("plan", "apply"))
            readers = [
                (name, step.get("name"))
                for name, job in JOBS.items()
                for step in job["steps"]
                if secret in json.dumps(step)
            ]
            self.assertEqual(
                readers,
                [
                    ("plan", "Check every host in check mode and write the plan"),
                    ("apply", "Apply on each host, then run it again to prove nothing is left to change"),
                ],
            )

    def test_the_apply_guard_step_and_the_steps_before_the_action_hold_no_jump_secret(self) -> None:
        guard = find_step_named("apply", "Refuse unless this is the approved")
        # The guard holds the second-hop list alone, to prove it is the planned one:
        # never a jump host or a jump key.
        for name in ("secrets.ssh_jump_host", "secrets.ssh_jump_key", "secrets.ssh_jump2_host }}", "secrets.ssh_jump2_key", "JUMP_HOST", "JUMP_KEY", '"JUMP2_HOST"', '"JUMP2_KEY"'):
            self.assertNotIn(name, json.dumps(guard), name)
        self.assertEqual(sorted(k for k in guard["env"] if "JUMP" in k), ["JUMP2_HOSTS", "PLANNED_JUMP2_DIGEST"])
        for step in JOBS["plan"]["steps"]:
            if step.get("uses") != ACTION_USES:
                self.assertNotIn("jump", json.dumps(step).lower(), step.get("name"))

    def test_the_second_hop_host_and_key_are_read_by_the_plan_jobs_action_step_and_the_apply_step_only(self) -> None:
        for secret in ("secrets.ssh_jump2_host }}", "secrets.ssh_jump2_key }}"):
            readers = [
                (name, step.get("name"))
                for name, job in JOBS.items()
                for step in job["steps"]
                if secret in json.dumps(step)
            ]
            self.assertEqual(
                readers,
                [
                    ("plan", "Check every host in check mode and write the plan"),
                    ("apply", "Apply on each host, then run it again to prove nothing is left to change"),
                ],
                secret,
            )
        # The list is also read by the apply guard, which holds it to the plan.
        readers = [
            (name, step.get("name"))
            for name, job in JOBS.items()
            for step in job["steps"]
            if "secrets.ssh_jump2_hosts" in json.dumps(step)
        ]
        self.assertEqual(
            readers,
            [
                ("plan", "Check every host in check mode and write the plan"),
                ("apply", "Refuse unless this is the approved, planned push"),
                ("apply", "Apply on each host, then run it again to prove nothing is left to change"),
            ],
        )

    def test_the_second_hop_secrets_are_optional_in_both_workflows_and_say_all_three_or_none(self) -> None:
        for label, _, doc in WORKFLOW_FILES:
            secrets = doc[True]["workflow_call"]["secrets"]
            for name in ("ssh_jump2_host", "ssh_jump2_key", "ssh_jump2_hosts"):
                with self.subTest(workflow=label, secret=name):
                    self.assertIn(name, secrets)
                    self.assertIs(secrets[name]["required"], False)
                    description = " ".join(secrets[name]["description"].split())
                    self.assertIn("pass from a secret; all three of ssh_jump2_host, ssh_jump2_key and ssh_jump2_hosts, or none", description)
            self.assertIn("never the check key", secrets["ssh_jump2_key"]["description"])
            self.assertIn("ssh_jump_key", secrets["ssh_jump2_key"]["description"])
        self.assertIn("never the check key, the apply key or ssh_jump_key", " ".join(DOC[True]["workflow_call"]["secrets"]["ssh_jump2_key"]["description"].split()))

    def test_both_workflows_declare_the_two_jump_secrets_as_optional_and_say_both_or_neither(self) -> None:
        for label, _, doc in WORKFLOW_FILES:
            secrets = doc[True]["workflow_call"]["secrets"]
            for name in ("ssh_jump_host", "ssh_jump_key"):
                with self.subTest(workflow=label, secret=name):
                    self.assertIn(name, secrets)
                    self.assertIs(secrets[name]["required"], False)
                    self.assertIn("pass from a secret; both or neither", secrets[name]["description"])
            self.assertIn("ssh_jump_key", secrets["ssh_jump_host"]["description"])
            self.assertIn("ssh_jump_host", secrets["ssh_jump_key"]["description"])
            self.assertIn("never the check key", secrets["ssh_jump_key"]["description"])
        self.assertIn("never the check key or the apply key", DOC[True]["workflow_call"]["secrets"]["ssh_jump_key"]["description"])

    def test_the_gate_job_is_named_for_callers_and_needs_every_job(self) -> None:
        job = JOBS["checks"]
        self.assertEqual(job["name"], "Ansible checks passed")
        self.assertEqual(job["if"], GATE_IF)
        self.assertEqual(set(job["needs"]), set(JOBS) - {"checks"})

    def test_each_expression_that_feeds_a_gate_or_apply_step_comes_from_its_expected_source(self) -> None:
        cases = [
            ("checks", "Require every job", {
                "DISCOVER": "${{ needs.discover.result }}",
                "DELIVERY": "${{ needs.discover.outputs.delivery }}",
                "LINT": "${{ needs.lint.result }}",
                "SHARD": "${{ needs.shard.result }}",
                "PLAN": "${{ needs.plan.result }}",
                "APPLY": "${{ needs.apply.result }}",
                "HAS_CHANGES": "${{ needs.plan.outputs.has_changes }}",
                "FAILED_HOSTS": "${{ needs.plan.outputs.failed_hosts }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "LINT_RUNS": "${{ needs.discover.outputs.lint_runs }}",
                "SHARDS_RUN": "${{ needs.discover.outputs.shards_run }}",
                "RUN_SHARDS_ON_DELIVERY": "${{ inputs.run-shards-on-delivery }}",
            }),
            ("discover", "Decide whether this run may reach a host", {
                "EVENT_NAME": "${{ github.event_name }}",
                "REF": "${{ github.ref }}",
                "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
                "IS_FORK": "${{ github.event.repository.fork }}",
                "ENVIRONMENT": "${{ inputs.environment }}",
                "PLAN_ENVIRONMENT": "${{ inputs.plan-environment }}",
                "WORKING_DIRECTORY": "${{ inputs.working-directory }}",
                "ANSIBLE_DIRECTORY": "${{ inputs.ansible-directory }}",
                "ONLY_HOSTS": "${{ inputs.only-hosts }}",
            }),
            ("discover", "Prepare the delivery", {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "BEFORE": "${{ github.event.before }}",
                "SHA": "${{ github.sha }}",
                "WORKING_DIRECTORY": "${{ inputs.working-directory }}",
                "PREPARE_COMMAND": "${{ inputs.prepare-command }}",
            }),
            ("discover", "Decide whether lint and Molecule run", {
                "DELIVERY": "${{ steps.context.outputs.delivery }}",
                "SKIP_RERUN": "${{ inputs.skip-rerun-after-merge-group }}",
                "PREPARE_COMMAND": "${{ inputs.prepare-command }}",
                "SHARDS": "${{ steps.prepare.outputs.shards }}",
                "TESTED": "${{ steps.prepare.outputs.tested }}",
                "RUN_SHARDS_ON_DELIVERY": "${{ inputs.run-shards-on-delivery }}",
            }),
            ("discover", "Confirm the merge queue", {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "SHA": "${{ github.sha }}",
                "CHECK_NAME": "${{ inputs.merge-group-check-name }}",
            }),
            ("plan", "Refuse outside a push", {
                "EVENT_NAME": "${{ github.event_name }}",
                "REF": "${{ github.ref }}",
                "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
                "IS_FORK": "${{ github.event.repository.fork }}",
                "SHA": "${{ github.sha }}",
                "ENVIRONMENT": "${{ inputs.environment }}",
                "PLAN_ENVIRONMENT": "${{ inputs.plan-environment }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "DRY_RUN_STUB": "${{ inputs.dry-run-stub }}",
            }),
            ("plan", "Resolve the commit this workflow was called at", {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "RUN_ID": "${{ github.run_id }}",
                "CALLED_WORKFLOW": "branchLeft/github-workflows/.github/workflows/ansible-gated-apply.yml",
            }),
            ("plan", "Verify the checkout", {
                "PINNED_SHA": "${{ steps.pin.outputs.sha }}",
            }),
            ("apply", "Refuse unless this is the approved", {
                "EVENT_NAME": "${{ github.event_name }}",
                "REF": "${{ github.ref }}",
                "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
                "IS_FORK": "${{ github.event.repository.fork }}",
                "SHA": "${{ github.sha }}",
                "PLANNED_SHA": "${{ needs.plan.outputs.sha }}",
                "HAS_CHANGES": "${{ needs.plan.outputs.has_changes }}",
                "PLANNED_DIGEST": "${{ needs.plan.outputs.hosts_digest }}",
                "PLANNED_APPLY_HOSTS": "${{ needs.plan.outputs.apply_hosts }}",
                "SKIP_FAILED_HOSTS": "${{ inputs.skip-failed-hosts }}",
                "ONLY_HOSTS": "${{ inputs.only-hosts }}",
                "HOSTS": "${{ secrets.ssh_hosts }}",
                "PLANNED_PUSH_DIGEST": "${{ needs.plan.outputs.push_hosts_digest }}",
                "PUSH_HOSTS": "${{ secrets.ssh_push_hosts }}",
                "PUSH_PLAYBOOK": "${{ inputs.push-playbook }}",
                "PUSH_REPO_PRIVATE": "${{ github.event.repository.private }}",
                "PLANNED_JUMP2_DIGEST": "${{ needs.plan.outputs.jump2_hosts_digest }}",
                "JUMP2_HOSTS": "${{ secrets.ssh_jump2_hosts }}",
                "ENVIRONMENT": "${{ inputs.environment }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
            }),
            ("apply", "Apply on each host", {
                "HOSTS": "${{ secrets.ssh_hosts }}",
                "APPLY_HOSTS": "${{ steps.guard.outputs.apply_hosts }}",
                "SHA": "${{ needs.plan.outputs.sha }}",
                "HOST_TIMEOUT_MINUTES": "${{ inputs.host-timeout-minutes }}",
                "SSH_KEY": "${{ secrets.ssh_apply_key }}",
                "HOST_KEYS": "${{ secrets.ssh_host_apply_keys }}",
                "KNOWN_HOSTS": "${{ secrets.ssh_known_hosts }}",
                "JUMP_HOST": "${{ secrets.ssh_jump_host }}",
                "JUMP_KEY": "${{ secrets.ssh_jump_key }}",
                "JUMP2_HOST": "${{ secrets.ssh_jump2_host }}",
                "JUMP2_KEY": "${{ secrets.ssh_jump2_key }}",
                "JUMP2_HOSTS": "${{ secrets.ssh_jump2_hosts }}",
                "PUSH_HOSTS": "${{ secrets.ssh_push_hosts }}",
                "PUSH_PLAYBOOK": "${{ inputs.push-playbook }}",
                "PUSH_DELIVERY": "${{ secrets.ssh_push_delivery }}",
                "PUSH_DELIVERY_NAME": "${{ inputs.push-delivery-name }}",
                "CONTINUE_PAST_FAILED_APPLY": "${{ inputs.continue-past-failed-apply }}",
                "FAILED_TASKS": "${{ needs.plan.outputs.failed_tasks }}",
                "ONLY_HOSTS": "${{ inputs.only-hosts }}",
                "APPLY_NAMES": "${{ needs.plan.outputs.apply_names }}",
                "ROLES_DIR": "${{ inputs.roles-dir }}",
            }),
            ("plan", "Read the task record of the caller's previous run", {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "RUN_ID": "${{ github.run_id }}",
                "TASK_RECORD_NAME": "ansible-plan-task-record",
                "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
            }),
            ("plan", "Decide whether any host is pushed to", {
                "PUSH_HOSTS": "${{ secrets.ssh_push_hosts }}",
            }),
            ("checks", "Name the hosts this run settled", {
                "DELIVERY": "${{ needs.discover.outputs.delivery }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "PLAN": "${{ needs.plan.result }}",
                "APPLY": "${{ needs.apply.result }}",
                "CLEAN_HOSTS": "${{ needs.plan.outputs.clean_hosts }}",
                "APPLY_NAMES": "${{ needs.plan.outputs.apply_names }}",
                "APPLIED_HOSTS": "${{ needs.apply.outputs.applied_hosts }}",
                "UNNAMED_CHANGING_HOSTS": "${{ needs.plan.outputs.unnamed_changing_hosts }}",
            }),
        ]
        for job, fragment, expected in cases:
            with self.subTest(job=job, step=fragment):
                self.assertEqual(find_step_named(job, fragment).get("env"), expected)

    def test_the_apply_job_steps_are_the_guard_then_the_apply_with_no_if_but_the_push_checkout(self) -> None:
        steps = JOBS["apply"]["steps"]
        self.assertEqual(
            [step.get("name") for step in steps],
            [
                "Refuse unless this is the approved, planned push",
                "Check out the repository with its whole history, to push it",
                "Take the commit of the shared actions the plan resolved",
                "Check out the shared actions at that commit",
                "Verify the checkout is that commit",
                "Check out the repository at the planned commit, to name a changed task",
                "Apply on each host, then run it again to prove nothing is left to change",
                "Stop the SSH agent",
                GATE_SETTLE_NAME,
                GATE_REQUIRE_NAME,
            ],
        )
        # The one conditional step is the checkout for a push, and it is conditional
        # on the guard's decision alone, so a job with no push list runs the guard
        # and the apply exactly as before. The checkout of the shared actions, for the one script
        # that names a failed task, is unconditional and is the only other `uses` step.
        for step in steps:
            if step.get("uses") and step["with"].get("path") == ".gw":
                self.assertNotIn("if", step)
            elif step.get("uses") and step["with"].get("path") == ".src":
                # Skipped with an empty roles-dir. No continue-on-error: the repository forbids it in this workflow.
                self.assertEqual(step["if"], "inputs.roles-dir != ''")
                self.assertNotIn("continue-on-error", step)
            elif step.get("uses"):
                self.assertEqual(step["if"], "steps.guard.outputs.push == 'true'")
            elif step.get("name") in ("Stop the SSH agent", GATE_SETTLE_NAME, GATE_REQUIRE_NAME):
                # The two gate steps conclude the run on every way out, as the stop does.
                self.assertEqual(step["if"], "always()")
            else:
                self.assertNotIn("if", step, step.get("name"))
        # The planned commit's roles are read from that checkout, not from the API: the step holds no token.
        source = [step for step in steps if step.get("name", "").startswith("Check out the repository at the planned commit")][0]
        self.assertEqual(source["with"], {"path": ".src", "persist-credentials": False})
        self.assertTrue(source["uses"].startswith("actions/checkout@"), source["uses"])
        # The host is the authority on order. A head check here would stop an approved
        # apply that the host is willing to run, so no step asks GitHub for the head.
        for step in steps:
            self.assertNotIn("gh api", step.get("run", ""), step.get("name"))
            self.assertNotIn("GH_TOKEN", step.get("env", {}), step.get("name"))

    def test_each_expression_that_feeds_an_action_step_comes_from_its_expected_source(self) -> None:
        cases = {
            "validate": {
                "HOSTS": "${{ inputs.hosts }}",
                "SHA": "${{ inputs.sha }}",
                "SSH_KEY": "${{ inputs.check-key }}",
                "HOST_KEYS": "${{ inputs.host-check-keys }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "DRY_RUN_STUB": "${{ inputs.dry-run-stub }}",
                "FAIL_ON_CHANGES": "${{ inputs.fail-on-changes }}",
                "SKIP_FAILED_HOSTS": "${{ inputs.skip-failed-hosts }}",
                "ONLY_HOSTS": "${{ inputs.only-hosts }}",
                "HOST_TIMEOUT_MINUTES": "${{ inputs.host-timeout }}",
                "TOTAL_TIMEOUT_MINUTES": "${{ inputs.total-timeout }}",
                "JUMP_HOST": "${{ inputs.jump-host }}",
                "JUMP_KEY": "${{ inputs.jump-key }}",
                "JUMP2_HOST": "${{ inputs.jump2-host }}",
                "JUMP2_KEY": "${{ inputs.jump2-key }}",
                "JUMP2_HOSTS": "${{ inputs.jump2-hosts }}",
                "PUSH_HOSTS": "${{ inputs.push-hosts }}",
                "PUSH_PLAYBOOK": "${{ inputs.push-playbook }}",
                "PUSH_DRY_RUN_STUB": "${{ inputs.push-dry-run-stub }}",
                "PUSH_REPO_PRIVATE": "${{ inputs.push-repo-private }}",
            },
            "check": {
                "HOSTS": "${{ inputs.hosts }}",
                "SHA": "${{ inputs.sha }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "DRY_RUN_STUB": "${{ inputs.dry-run-stub }}",
                "WORKING_DIRECTORY": "${{ inputs.working-directory }}",
                "HOST_TIMEOUT_MINUTES": "${{ inputs.host-timeout }}",
                "TOTAL_TIMEOUT_MINUTES": "${{ inputs.total-timeout }}",
                "SSH_KEY": "${{ inputs.check-key }}",
                "HOST_KEYS": "${{ inputs.host-check-keys }}",
                "KNOWN_HOSTS": "${{ inputs.known-hosts }}",
                "JUMP_HOST": "${{ inputs.jump-host }}",
                "JUMP_KEY": "${{ inputs.jump-key }}",
                "JUMP2_HOST": "${{ inputs.jump2-host }}",
                "JUMP2_KEY": "${{ inputs.jump2-key }}",
                "JUMP2_HOSTS": "${{ inputs.jump2-hosts }}",
                "PUSH_HOSTS": "${{ inputs.push-hosts }}",
                "PUSH_PLAYBOOK": "${{ inputs.push-playbook }}",
                "PUSH_DRY_RUN_STUB": "${{ inputs.push-dry-run-stub }}",
            },
            "report": {
                "SHA": "${{ inputs.sha }}",
                "ENVIRONMENT": "${{ inputs.environment }}",
                "DRY_RUN": "${{ inputs.dry-run }}",
                "FAIL_ON_CHANGES": "${{ inputs.fail-on-changes }}",
                "SKIP_FAILED_HOSTS": "${{ inputs.skip-failed-hosts }}",
                "ONLY_HOSTS": "${{ inputs.only-hosts }}",
                "SSH_KEY": "${{ inputs.check-key }}",
                "HOST_KEYS": "${{ inputs.host-check-keys }}",
                "JUMP_HOST": "${{ inputs.jump-host }}",
                "JUMP_KEY": "${{ inputs.jump-key }}",
                "JUMP2_HOST": "${{ inputs.jump2-host }}",
                "JUMP2_KEY": "${{ inputs.jump2-key }}",
                "PREVIOUS_TASK_RECORD": "${{ inputs.previous-task-record }}",
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "ROLES_DIR": "${{ inputs.roles-dir }}",
            },
        }
        for step_id, expected in cases.items():
            with self.subTest(step=step_id):
                self.assertEqual(action_step(step_id).get("env"), expected)

    def test_each_expression_that_feeds_a_drift_step_comes_from_its_expected_source(self) -> None:
        cases = [
            ("drift", "Refuse outside a schedule", {
                "EVENT_NAME": "${{ github.event_name }}",
                "REF": "${{ github.ref }}",
                "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}",
                "IS_FORK": "${{ github.event.repository.fork }}",
                "SHA": "${{ github.sha }}",
                "ENVIRONMENT": "${{ inputs.environment }}",
                "HOST_LABEL": "${{ inputs.host-label }}",
                "HOST_TIMEOUT": "${{ inputs.host-timeout-minutes }}",
                "CHECK_TIMEOUT": "${{ inputs.check-timeout-minutes }}",
                "CHECK_REF": "${{ inputs.ref }}",
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
            }),
            ("drift", "Resolve the commit", {
                "GH_TOKEN": "${{ github.token }}",
                "REPO": "${{ github.repository }}",
                "RUN_ID": "${{ github.run_id }}",
                "CALLED_WORKFLOW": "branchLeft/github-workflows/.github/workflows/ansible-drift-check.yml",
            }),
            ("drift", "Verify the checkout", {"PINNED_SHA": "${{ steps.pin.outputs.sha }}"}),
        ]
        for job, fragment, expected in cases:
            with self.subTest(job=job, step=fragment):
                self.assertEqual(drift_step_named(job, fragment).get("env"), expected)

    def test_the_shared_actions_are_checked_out_after_a_pin_that_cannot_be_empty_and_before_they_run(self) -> None:
        sources = (("gated", JOBS["plan"]["steps"]), ("drift", DRIFT_JOBS["drift"]["steps"]))
        for label, steps in sources:
            with self.subTest(file=label):
                checkouts = [i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/checkout@")]
                shared = [i for i in checkouts if steps[i].get("with", {}).get("path") == ".gw"]
                self.assertEqual(len(shared), 1)
                pin = next(i for i, s in enumerate(steps) if s.get("id") == "pin")
                verify = next(i for i, s in enumerate(steps) if "Verify the checkout" in s.get("name", ""))
                action = next(i for i, s in enumerate(steps) if s.get("uses") == ACTION_USES)
                self.assertLess(pin, shared[0])
                self.assertLess(shared[0], verify)
                self.assertLess(verify, action)
                self.assertEqual(
                    steps[shared[0]]["with"],
                    {
                        "repository": "branchLeft/github-workflows",
                        "ref": "${{ steps.pin.outputs.sha }}",
                        "path": ".gw",
                        "persist-credentials": False,
                    },
                )
                for other in checkouts:
                    if other != shared[0]:
                        self.assertLess(other, pin)
                        # A checkout of the caller: a dry run reads a stand-in, a push
                        # reads the whole repository. Both come before the pin step.
                        self.assertIn(steps[other].get("if"), ("inputs.dry-run == true", "steps.push.outputs.push == 'true'"))
                self.assertNotIn("job_workflow_sha", json.dumps(steps))

    def test_the_drift_job_checks_out_the_caller_only_for_a_push_and_the_plan_job_only_in_a_dry_run_or_for_a_push(self) -> None:
        other = [s for s in DRIFT_JOBS["drift"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@") and s["with"].get("path") != ".gw"]
        self.assertEqual([s.get("if") for s in other], ["steps.push.outputs.push == 'true'"])
        caller = [s for s in JOBS["plan"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@") and s["with"].get("path") != ".gw"]
        self.assertEqual([s.get("if") for s in caller], ["inputs.dry-run == true", "steps.push.outputs.push == 'true'"])
        # The push checkout takes the whole history (a shallow one cannot be bundled
        # for the host's order and main rules) and keeps no credential.
        for step in (caller[1], find_step_named("apply", "Check out the repository with its whole history")):
            self.assertEqual(step["with"], {"fetch-depth": 0, "persist-credentials": False})
        # The drift check's checkout is of the commit its guard chose, which is the run's own unless a ref was given.
        self.assertEqual(other[0]["with"], {"ref": "${{ steps.guard.outputs.sha }}", "fetch-depth": 0, "persist-credentials": False})

    def test_the_pin_and_verify_steps_are_the_same_text_in_both_workflows(self) -> None:
        self.assertEqual(find_step("plan", "pin")["run"], drift_step("drift", "pin")["run"])
        self.assertEqual(
            find_step_named("plan", "Verify the checkout")["run"],
            drift_step_named("drift", "Verify the checkout")["run"],
        )

    def test_the_apply_job_checks_out_the_shared_actions_at_the_plans_commit_after_the_callers_own_checkout(self) -> None:
        steps = JOBS["apply"]["steps"]
        names = [step.get("name") for step in steps]
        push = names.index("Check out the repository with its whole history, to push it")
        take = names.index("Take the commit of the shared actions the plan resolved")
        shared = names.index("Check out the shared actions at that commit")
        verify = names.index("Verify the checkout is that commit")
        apply = names.index("Apply on each host, then run it again to prove nothing is left to change")
        self.assertLess(push, take)
        self.assertLess(take, shared)
        self.assertLess(shared, verify)
        self.assertLess(verify, apply)
        self.assertEqual(steps[take]["env"], {"PLANNED_SHARED_SHA": "${{ needs.plan.outputs.shared_sha }}"})
        self.assertEqual(
            steps[shared]["with"],
            {"repository": "branchLeft/github-workflows", "ref": "${{ steps.shared.outputs.sha }}", "path": ".gw", "persist-credentials": False},
        )
        self.assertEqual(steps[verify]["env"], {"PINNED_SHA": "${{ steps.shared.outputs.sha }}"})
        self.assertEqual(steps[verify]["run"], find_step_named("plan", "Verify the checkout")["run"])
        # The job reads no run record and holds no token for it: the commit is the plan's.
        self.assertNotIn("permissions", JOBS["apply"])
        self.assertNotIn("github.token", json.dumps(JOBS["apply"]))

    def test_the_failed_task_is_read_by_one_script_and_no_step_text_carries_a_copy_of_its_reader(self) -> None:
        for label, path in TEXT_FILES:
            with self.subTest(file=label):
                self.assertNotRegex(path.read_text(), r"TASK \\?\[")
        self.assertIn("host_output_scan.py", ACTION.read_text())
        self.assertIn("host_output_scan.py", find_step_named("apply", "Apply on each host")["run"])
        self.assertTrue((ACTION.parent / "host_output_scan.py").is_file())

    def test_the_action_inputs_outputs_and_defaults_are_the_declared_ones(self) -> None:
        inputs = ACTION_DOC["inputs"]
        self.assertEqual(
            set(inputs),
            {"hosts", "known-hosts", "check-key", "host-check-keys", "jump-host", "jump-key", "jump2-host", "jump2-key", "jump2-hosts", "push-hosts", "push-playbook", "push-dry-run-stub", "push-repo-private", "sha", "dry-run", "dry-run-stub", "working-directory", "host-timeout", "total-timeout", "environment", "fail-on-changes", "skip-failed-hosts", "only-hosts", "previous-task-record", "task-record-name", "roles-dir"},
        )
        self.assertEqual(inputs["roles-dir"]["default"], "ansible/roles")
        self.assertIs(inputs["roles-dir"]["required"], False)
        self.assertEqual(inputs["fail-on-changes"]["default"], "false")
        self.assertEqual(inputs["skip-failed-hosts"]["default"], "false")
        self.assertIs(inputs["skip-failed-hosts"]["required"], False)
        self.assertEqual(inputs["total-timeout"]["default"], "")
        self.assertEqual(inputs["dry-run"]["default"], "false")
        self.assertEqual(set(ACTION_DOC["outputs"]), {"has-changes", "hosts-digest", "push-hosts-digest", "jump2-hosts-digest", "outcome", "detail", "apply-hosts", "clean-hosts", "apply-names", "unnamed-changing-hosts", "failed-hosts", "failed-tasks", "failed-output-artifact-id", "failed-output-name"})
        for name in ("push-hosts", "push-playbook", "push-dry-run-stub", "push-repo-private", "jump2-host", "jump2-key", "jump2-hosts", "host-check-keys"):
            self.assertEqual(inputs[name]["default"], "", name)
            self.assertIs(inputs[name]["required"], False, name)

    def test_the_drift_workflow_takes_the_declared_inputs_and_three_required_secrets_and_no_apply_key(self) -> None:
        call = DRIFT_DOC[True]["workflow_call"]
        self.assertEqual(set(call["inputs"]), {"environment", "host-label", "host-timeout-minutes", "check-timeout-minutes", "push-playbook", "ref"})
        self.assertTrue(call["inputs"]["host-label"]["required"])
        self.assertTrue(call["inputs"]["environment"]["required"])
        self.assertEqual(set(call["secrets"]), {"ssh_hosts", "ssh_check_key", "ssh_host_check_keys", "ssh_known_hosts", "ssh_jump_host", "ssh_jump_key", "ssh_jump2_host", "ssh_jump2_key", "ssh_jump2_hosts", "ssh_push_hosts"})
        # None is required: the host list, the known hosts and the check key are secrets of the
        # environment, which a caller that passes nothing cannot satisfy a `required: true` with.
        # An empty one is refused by the action (see the ssh-check-hosts tests).
        for name, secret in call["secrets"].items():
            self.assertFalse(secret["required"], name)
        self.assertNotIn("ssh_apply_key", DRIFT_WORKFLOW.read_text())

    def test_the_drift_workflow_is_one_job_and_it_never_applies_and_opens_no_issue(self) -> None:
        # CI-15: the only job is the check job, in the environment the caller names. There is
        # no second job to open an issue; a red scheduled run is the signal.
        self.assertEqual(set(DRIFT_JOBS), {"drift"})
        self.assertEqual(DRIFT_JOBS["drift"]["environment"], "${{ inputs.environment }}")
        self.assertEqual(DRIFT_WORKFLOW.read_text().count("    environment: "), 1)
        step = next(s for s in DRIFT_JOBS["drift"]["steps"] if s.get("uses") == ACTION_USES)
        self.assertEqual(
            step["with"],
            {
                "hosts": "${{ secrets.ssh_hosts }}",
                "known-hosts": "${{ secrets.ssh_known_hosts }}",
                "check-key": "${{ secrets.ssh_check_key }}",
                "host-check-keys": "${{ secrets.ssh_host_check_keys }}",
                "jump-host": "${{ secrets.ssh_jump_host }}",
                "jump-key": "${{ secrets.ssh_jump_key }}",
                "jump2-host": "${{ secrets.ssh_jump2_host }}",
                "jump2-key": "${{ secrets.ssh_jump2_key }}",
                "jump2-hosts": "${{ secrets.ssh_jump2_hosts }}",
                "push-hosts": "${{ secrets.ssh_push_hosts }}",
                "push-playbook": "${{ inputs.push-playbook }}",
                "push-repo-private": "${{ github.event.repository.private }}",
                "sha": "${{ steps.guard.outputs.sha }}",
                "host-timeout": "${{ inputs.host-timeout-minutes }}",
                "total-timeout": "${{ steps.guard.outputs.budget }}",
                "fail-on-changes": "true",
            },
        )
        # No job needs the check job, and it passes nothing on: nothing reads its outcome.
        self.assertNotIn("outputs", DRIFT_JOBS["drift"])
        self.assertEqual([name for name, job in DRIFT_JOBS.items() if "needs" in job], [])

    def test_the_check_key_is_read_by_the_drift_job_only_and_the_job_token_is_read_once(self) -> None:
        self.assertIn("secrets.ssh_check_key", json.dumps(DRIFT_JOBS["drift"]))
        drift_text = json.dumps(DRIFT_JOBS["drift"])
        pin_text = json.dumps(drift_step("drift", "pin"))
        self.assertEqual(pin_text.count("github.token"), 1)
        # The guard reads it once more, to ask GitHub whether the ref input is an ancestor of the head, and
        # no other step reads it.
        self.assertEqual(json.dumps(drift_step("drift", "guard")).count("github.token"), 1)
        self.assertEqual(drift_text.count("github.token"), 2)

    def test_no_permission_to_write_is_granted_and_no_step_opens_an_issue(self) -> None:
        # CI-15: a workflow never holds `issues: write` and never runs a step that opens an issue.
        self.assertEqual(DRIFT_DOC["permissions"], {"contents": "read"})
        self.assertEqual(DRIFT_JOBS["drift"]["permissions"], {"actions": "read", "contents": "read"})
        text = DRIFT_WORKFLOW.read_text()
        self.assertEqual(re.findall(r"(?m)^\s*([a-z-]+):\s*write\s*$", text), [])
        self.assertNotIn("issues:", text)
        self.assertEqual(re.findall(r"gh\s+(?:issue|label)\b", text), [])


def discover_env(**changes: str) -> dict[str, str]:
    values = {
        "EVENT_NAME": "push",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "IS_FORK": "false",
        "ENVIRONMENT": "production",
        "PLAN_ENVIRONMENT": "ansible-plan",
        "WORKING_DIRECTORY": ".",
        "ANSIBLE_DIRECTORY": "ansible",
        "ONLY_HOSTS": "",
    }
    values.update(changes)
    return values


class DiscoverTests(unittest.TestCase):
    def decide(self, **changes: str) -> str:
        result = Sandbox(self).run(find_step("discover", "context"), discover_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs.get("delivery", "<missing>")

    def test_a_push_to_the_default_branch_of_the_repository_itself_delivers(self) -> None:
        self.assertEqual(self.decide(), "true")

    def test_every_other_event_branch_or_fork_does_not_deliver(self) -> None:
        cases = {
            "pull request": {"EVENT_NAME": "pull_request", "REF": "refs/pull/40/merge"},
            "merge queue": {"EVENT_NAME": "merge_group", "REF": "refs/heads/gh-readonly-queue/main/pr-1-abc"},
            "workflow run": {"EVENT_NAME": "workflow_run"},
            "push to another branch": {"REF": "refs/heads/feature"},
            "push to a tag": {"REF": "refs/tags/v1.0.0"},
            "push to a default branch that is not main": {"DEFAULT_BRANCH": "trunk", "REF": "refs/heads/trunk-x"},
            "push from a fork": {"IS_FORK": "true"},
        }
        for label, changes in cases.items():
            with self.subTest(case=label):
                self.assertEqual(self.decide(**changes), "false")


class TriggerEventTests(unittest.TestCase):
    """A schedule and a manual run reach a host only on the default branch of the repository itself."""

    EVENTS = ("schedule", "workflow_dispatch")

    def decide(self, **changes: str) -> str:
        result = Sandbox(self).run(find_step("discover", "context"), discover_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs.get("delivery", "<missing>")

    def test_a_schedule_and_a_manual_run_on_the_default_branch_of_the_repository_itself_deliver(self) -> None:
        for event in self.EVENTS:
            for branch in ("main", "trunk"):
                with self.subTest(event=event, branch=branch):
                    self.assertEqual(self.decide(EVENT_NAME=event, DEFAULT_BRANCH=branch, REF=f"refs/heads/{branch}"), "true")

    def test_a_schedule_or_a_manual_run_of_any_other_ref_does_not_deliver(self) -> None:
        refs = {
            "a branch": "refs/heads/feature",
            "a branch that starts with the default branch name": "refs/heads/main-x",
            "a tag": "refs/tags/v1.0.0",
            "a tag named for the default branch": "refs/tags/main",
            "a pull request": "refs/pull/40/merge",
            "no ref": "",
        }
        for event in self.EVENTS:
            for label, ref in refs.items():
                with self.subTest(event=event, ref=label):
                    self.assertEqual(self.decide(EVENT_NAME=event, REF=ref), "false")

    def test_a_schedule_or_a_manual_run_must_say_the_repository_is_no_fork(self) -> None:
        for event in self.EVENTS:
            for label, fork in {"a fork": "true", "an event that says nothing": "", "an odd value": "False"}.items():
                with self.subTest(event=event, fork=label):
                    self.assertEqual(self.decide(EVENT_NAME=event, IS_FORK=fork), "false")

    def test_a_payload_that_names_no_default_branch_delivers_nothing(self) -> None:
        for event in self.EVENTS:
            with self.subTest(event=event):
                self.assertEqual(self.decide(EVENT_NAME=event, DEFAULT_BRANCH="", REF="refs/heads/"), "false")

    def test_an_event_that_is_not_one_of_the_three_never_delivers_on_the_default_branch(self) -> None:
        for event in ("pull_request", "pull_request_target", "repository_dispatch", "workflow_run", "release", ""):
            with self.subTest(event=event):
                self.assertEqual(self.decide(EVENT_NAME=event), "false")


class OnlyHostsInputTests(unittest.TestCase):
    """The only-hosts input, judged by the discover job before any other job starts."""

    def decide(self, only_hosts: str) -> Result:
        return Sandbox(self).run(find_step("discover", "context"), discover_env(ONLY_HOSTS=only_hosts))

    def test_no_list_and_a_list_of_names_pass(self) -> None:
        for value in ("", "alpha", "alpha bravo  charlie", "a" + "b" * 31, " ".join(f"h{n}" for n in range(64)), "my_host-2"):
            with self.subTest(value=value[:30]):
                result = self.decide(value)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["delivery"], "true")

    def test_a_list_that_is_not_names_stops_the_run_and_the_log_does_not_repeat_it(self) -> None:
        bad = {
            "upper case": "Edge1",
            "an address": "deploy@host-one",
            "a path": "ansible/playbooks/alpha.yml",
            "a glob": "edge*",
            "a name of 33 characters": "a" * 33,
            "a leading dash": "-alpha",
            "a second line": "alpha\ndb1",
            "a carriage return": "alpha\rdb1",
            "a quote": 'alpha"',
            "a dollar": "$(id)",
            "65 names": " ".join(f"h{n}" for n in range(65)),
            "spaces alone": "   ",
        }
        for label, value in bad.items():
            with self.subTest(case=label):
                result = self.decide(value)
                self.assertNotEqual(result.code, 0)
                self.assertNotIn("delivery", result.outputs)
                self.assertIn("only-hosts", result.log)
                if "\n" not in value and "\r" not in value:
                    self.assertNotIn(value, result.log)


class ScheduledRunShardsTests(unittest.TestCase):
    """A schedule or a manual run has no preparation, so its cost is held down by run-shards-on-delivery."""

    def delivers(self, event: str) -> str:
        result = Sandbox(self).run(find_step("discover", "context"), discover_env(EVENT_NAME=event))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs["delivery"]

    def runs(self, **changes: str) -> tuple[str, str]:
        result = Sandbox(self).run(find_step("discover", "rerun"), rerun_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs["lint"], result.outputs["shards"]

    def test_a_schedule_and_a_manual_run_are_deliveries_so_the_input_that_skips_the_shards_holds_for_them(self) -> None:
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                self.assertEqual(self.delivers(event), "true")
        self.assertEqual(self.runs(DELIVERY="true", RUN_SHARDS_ON_DELIVERY="false"), ("true", "false"))
        self.assertEqual(self.runs(DELIVERY="true", RUN_SHARDS_ON_DELIVERY="true"), ("true", "true"))

    def test_the_rerun_decision_reads_the_delivery_and_never_the_event_so_one_input_serves_every_delivery(self) -> None:
        env = find_step("discover", "rerun")["env"]
        self.assertNotIn("EVENT_NAME", env)
        self.assertIn("DELIVERY", env)

    def test_a_run_that_reaches_no_host_runs_the_shards_whatever_the_input_says(self) -> None:
        self.assertEqual(self.runs(DELIVERY="false", RUN_SHARDS_ON_DELIVERY="false"), ("true", "true"))


class PlanEnvironmentInputTests(unittest.TestCase):
    """The plan-environment input, judged by the discover job before any other job starts."""

    def decide(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("discover", "context"), discover_env(**changes))

    def test_the_input_is_required_and_a_string(self) -> None:
        declared = DOC[True]["workflow_call"]["inputs"]["plan-environment"]
        self.assertEqual((declared["type"], declared["required"]), ("string", True))

    def test_a_plan_environment_of_a_plain_name_passes(self) -> None:
        for name in ("ansible-plan", "a", "plan.1", "a" * 64):
            with self.subTest(name=name):
                self.assertEqual(self.decide(PLAN_ENVIRONMENT=name).code, 0)

    def test_an_empty_or_malformed_plan_environment_is_refused(self) -> None:
        for name in ("", "-plan", "ansible plan", "ansible-plan\nx", "a" * 65, "plan/one", "$(id)"):
            with self.subTest(name=name):
                result = self.decide(PLAN_ENVIRONMENT=name)
                self.assertNotEqual(result.code, 0)
                self.assertIn("plan-environment", result.log)

    def test_a_plan_environment_equal_to_the_apply_environment_is_refused(self) -> None:
        result = self.decide(PLAN_ENVIRONMENT="production")
        self.assertNotEqual(result.code, 0)
        self.assertIn("must not be the environment input", result.log)

    def test_a_plan_environment_that_differs_from_the_apply_environment_only_in_case_is_refused(self) -> None:
        # GitHub reads an environment name without regard to case, so these are one environment.
        for name in ("Production", "PRODUCTION", "pRoDuCtIoN"):
            with self.subTest(name=name):
                result = self.decide(PLAN_ENVIRONMENT=name)
                self.assertNotEqual(result.code, 0)
                self.assertIn("must not be the environment input", result.log)


class SkipRerunDeclarationTests(unittest.TestCase):
    def test_the_inputs_default_to_todays_behaviour(self) -> None:
        inputs = DOC[True]["workflow_call"]["inputs"]
        self.assertEqual(inputs["skip-rerun-after-merge-group"]["type"], "boolean")
        self.assertIs(inputs["skip-rerun-after-merge-group"]["default"], False)
        self.assertEqual(inputs["merge-group-check-name"]["default"], "")

    def test_run_shards_on_delivery_defaults_to_running_them(self) -> None:
        declared = DOC[True]["workflow_call"]["inputs"]["run-shards-on-delivery"]
        self.assertEqual(declared["type"], "boolean")
        self.assertIs(declared["default"], True)
        self.assertIs(declared["required"], False)

    def test_lint_and_the_shards_run_unless_discover_says_the_merge_queue_already_did(self) -> None:
        self.assertEqual(JOBS["lint"]["if"], "needs.discover.outputs.lint_runs == 'true'")
        self.assertEqual(JOBS["shard"]["if"], "needs.discover.outputs.shards_run == 'true'")

    def test_the_confirmation_is_a_discover_step_that_runs_only_when_the_rerun_is_skipped(self) -> None:
        step = find_step("discover", "confirm")
        self.assertEqual(step["if"], "steps.rerun.outputs.rerun == 'false'")
        self.assertIn("confirm", [s.get("id") for s in JOBS["discover"]["steps"]])
        self.assertEqual(JOBS["discover"]["outputs"]["lint_runs"], "${{ steps.rerun.outputs.lint }}")
        self.assertEqual(JOBS["discover"]["outputs"]["shards_run"], "${{ steps.rerun.outputs.shards }}")


def rerun_env(**changes: str) -> dict[str, str]:
    values = {
        "DELIVERY": "true",
        "SKIP_RERUN": "false",
        "PREPARE_COMMAND": "",
        "SHARDS": "",
        "TESTED": "",
        "RUN_SHARDS_ON_DELIVERY": "true",
    }
    values.update(changes)
    return values


class RerunDecisionTests(unittest.TestCase):
    def rerun(self, **changes: str) -> str:
        result = Sandbox(self).run(find_step("discover", "rerun"), rerun_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs.get("rerun", "<missing>")

    def runs(self, **changes: str) -> tuple[str, str]:
        """What discover says about (lint, the shards)."""
        result = Sandbox(self).run(find_step("discover", "rerun"), rerun_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return result.outputs.get("lint", "<missing>"), result.outputs.get("shards", "<missing>")

    def test_the_default_runs_lint_and_the_shards_together_as_the_rerun_decision_says(self) -> None:
        self.assertEqual(self.runs(), ("true", "true"))
        self.assertEqual(self.runs(SKIP_RERUN="true"), ("false", "false"))
        self.assertEqual(self.runs(DELIVERY="false", SKIP_RERUN="true"), ("true", "true"))

    def test_a_delivery_without_shards_runs_lint_and_no_shard_whatever_the_merge_queue_proved(self) -> None:
        off = {"RUN_SHARDS_ON_DELIVERY": "false"}
        self.assertEqual(self.runs(**off), ("true", "false"))
        self.assertEqual(self.runs(**off, SKIP_RERUN="true"), ("true", "false"))
        asked = {"SKIP_RERUN": "true", "PREPARE_COMMAND": "ansible/checks/prepare.py"}
        self.assertEqual(self.runs(**off, **asked, SHARDS="false", TESTED="true"), ("true", "false"))
        self.assertEqual(self.runs(**off, **asked, SHARDS="true", TESTED="false"), ("true", "false"))

    def test_a_run_that_reaches_no_host_runs_the_shards_whatever_the_input_says(self) -> None:
        for delivery in ("false", ""):
            for skip in ("false", "true"):
                with self.subTest(delivery=delivery, skip=skip):
                    self.assertEqual(self.runs(DELIVERY=delivery, SKIP_RERUN=skip, RUN_SHARDS_ON_DELIVERY="false"), ("true", "true"))

    def test_an_input_that_is_neither_true_nor_false_fails_the_step(self) -> None:
        for value in ("", "yes", "False", "0"):
            with self.subTest(value=value):
                result = Sandbox(self).run(find_step("discover", "rerun"), rerun_env(RUN_SHARDS_ON_DELIVERY=value))
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("run-shards-on-delivery must be true or false", result.log)

    def test_a_delivery_run_that_asks_to_skip_does_not_rerun(self) -> None:
        self.assertEqual(self.rerun(SKIP_RERUN="true"), "false")

    def test_a_delivery_run_that_does_not_ask_reruns(self) -> None:
        self.assertEqual(self.rerun(), "true")

    def test_a_run_that_does_not_deliver_always_reruns_whatever_it_asks(self) -> None:
        for changes in (
            {"DELIVERY": "false"},
            {"DELIVERY": ""},
            {"DELIVERY": "false", "PREPARE_COMMAND": "p.py", "SHARDS": "false", "TESTED": "true"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.rerun(SKIP_RERUN="true", **changes), "true")

    def test_with_a_preparation_the_skip_needs_no_shard_called_for_and_a_queue_run_that_passed(self) -> None:
        asked = {"SKIP_RERUN": "true", "PREPARE_COMMAND": "ansible/checks/prepare.py"}
        self.assertEqual(self.rerun(**asked, SHARDS="false", TESTED="true"), "false")
        for shards, tested in (("true", "true"), ("false", "false"), ("true", "false"), ("", ""), ("false", ""), ("", "true"), ("maybe", "true"), ("false", "maybe")):
            with self.subTest(shards=shards, tested=tested):
                self.assertEqual(self.rerun(**asked, SHARDS=shards, TESTED=tested), "true")

    def test_a_preparation_that_does_not_ask_to_skip_never_skips(self) -> None:
        asked = {"SKIP_RERUN": "false", "PREPARE_COMMAND": "ansible/checks/prepare.py"}
        self.assertEqual(self.rerun(**asked, SHARDS="false", TESTED="true"), "true")


PREPARE_ANSWER_GOOD = "tested=true\nshards=false\ndirectories<<END\nroles/*\npatterns/*\nEND\n"


def prepare_env(**changes: str) -> dict[str, str]:
    values = {
        "GH_TOKEN": "token",
        "REPO": "org/repo",
        "BEFORE": "b" * 40,
        "SHA": SHA,
        "WORKING_DIRECTORY": ".",
        "PREPARE_COMMAND": "prepare.py",
    }
    values.update(changes)
    return values


class PrepareTests(unittest.TestCase):
    """The caller's preparation, run in discover: its answer passes, and anything else runs more."""

    def prepare(self, program: str | None, **changes: str) -> Result:
        sandbox = Sandbox(self)
        if program is not None:
            (sandbox.dir / "prepare.py").write_text(program)
        return sandbox.run(find_step("discover", "prepare"), prepare_env(**changes))

    def written(self, program: str | None, **changes: str) -> str:
        sandbox = Sandbox(self)
        if program is not None:
            (sandbox.dir / "prepare.py").write_text(program)
        result = sandbox.run(find_step("discover", "prepare"), prepare_env(**changes))
        self.assertEqual(result.code, 0, result.log)
        return sandbox.output.read_text()

    def program_printing(self, text: str) -> str:
        return f"import sys\nsys.stdout.write({text!r})\n"

    def test_a_good_answer_passes_through_unchanged(self) -> None:
        self.assertEqual(self.written(self.program_printing(PREPARE_ANSWER_GOOD)), PREPARE_ANSWER_GOOD)

    def test_the_program_gets_the_commit_before_and_the_pushed_commit(self) -> None:
        program = "import sys\nsys.stdout.write('tested=true\\nshards=false\\n')\nsys.stderr.write(' '.join(sys.argv[1:]))\n"
        result = self.prepare(program)
        self.assertEqual(result.code, 0, result.log)
        self.assertIn(f"--before {'b' * 40} --sha {SHA}", result.log)

    def test_the_program_runs_from_the_working_directory(self) -> None:
        sandbox = Sandbox(self)
        (sandbox.dir / "sub").mkdir()
        (sandbox.dir / "sub" / "prepare.py").write_text(
            self.program_printing("tested=false\nshards=true\n")
        )
        result = sandbox.run(find_step("discover", "prepare"), prepare_env(WORKING_DIRECTORY="sub"))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.output.read_text(), "tested=false\nshards=true\n")

    def test_a_program_that_fails_runs_every_shard_and_proves_nothing(self) -> None:
        fallback = "shards=true\ntested=false\n"
        for name, program in {
            "exits with an error": "import sys\nsys.exit(3)\n",
            "crashes": "raise RuntimeError('boom')\n",
            "cannot be parsed": "def (:\n",
            "prints nothing": "pass\n",
            "is missing": None,
        }.items():
            with self.subTest(program=name):
                self.assertEqual(self.written(program), fallback)

    def test_a_program_that_fails_after_printing_a_good_answer_is_not_believed(self) -> None:
        program = self.program_printing(PREPARE_ANSWER_GOOD) + "import sys\nsys.exit(1)\n"
        self.assertEqual(self.written(program), "shards=true\ntested=false\n")

    def test_an_answer_that_lacks_a_line_or_is_garbled_runs_every_shard(self) -> None:
        fallback = "shards=true\ntested=false\n"
        for name, text in {
            "no tested line": "shards=false\n",
            "no shards line": "tested=true\n",
            "a garbled verdict": "shards=maybe\ntested=true\n",
            "a garbled proof": "shards=false\ntested=yes\n",
            "a block that never ends": "shards=false\ntested=true\ndirectories<<END\nroles/*\n",
        }.items():
            with self.subTest(answer=name):
                self.assertEqual(self.written(self.program_printing(text)), fallback)

    def test_a_command_that_is_not_a_python_path_fails_the_job(self) -> None:
        for command in ("../prepare.py", "/tmp/prepare.py", "prepare.sh", "a b.py", "prepare.py; true", "-x.py", "a/../b.py"):
            with self.subTest(command=command):
                result = self.prepare(self.program_printing(PREPARE_ANSWER_GOOD), PREPARE_COMMAND=command)
                self.assertNotEqual(result.code, 0)
                self.assertIn("prepare-command must be a relative path", result.log)

    def test_the_step_runs_only_on_a_delivery_with_a_command(self) -> None:
        step = find_step("discover", "prepare")
        self.assertEqual(step["if"], "steps.context.outputs.delivery == 'true' && github.event_name == 'push' && inputs.prepare-command != ''")

    def test_the_step_writes_no_answer_of_its_own_except_the_failing_one(self) -> None:
        text = find_step("discover", "prepare")["run"]
        self.assertNotIn("shards=false", text)
        self.assertNotIn("tested=true", text)

    def test_the_input_defaults_to_none_and_the_checkout_keeps_one_commit_without_it(self) -> None:
        declared = DOC[True]["workflow_call"]["inputs"]["prepare-command"]
        self.assertEqual((declared["type"], declared["default"], declared["required"]), ("string", "", False))
        checkout = JOBS["discover"]["steps"][0]
        self.assertEqual(checkout["with"]["fetch-depth"], "${{ inputs.prepare-command != '' && '0' || '1' }}")

    def test_the_shard_list_comes_from_the_preparation_when_it_gave_one_and_from_the_input_when_not(self) -> None:
        env = find_step("discover", "shards")["env"]
        self.assertEqual(
            env["ROLE_DIRECTORIES"],
            "${{ steps.prepare.outputs.directories != '' && steps.prepare.outputs.directories || inputs.role-directories }}",
        )


MERGE_GROUP_NAME = "ansible / Ansible checks passed"
QUEUE_BRANCH = "gh-readonly-queue/main/pr-7-" + "c" * 40

# Answers the two reads the confirmation makes from files in the stub directory:
# the check runs of the commit, and the check suite of each run. A read with no
# file fails, as an API error does.
CONFIRM_GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/gh.log"
case "$*" in
  *"/check-runs"*) file="$STUB_DIR/runs.json" ;;
  *"/check-suites/"*) file="$STUB_DIR/suite-$(basename "${@: -1}").json" ;;
  *) exit 2 ;;
esac
if [ ! -f "$file" ]; then
  echo "gh: HTTP 403" >&2
  exit 1
fi
cat "$file"
"""


def check_run(**changes: object) -> dict[str, object]:
    run: dict[str, object] = {
        "name": MERGE_GROUP_NAME,
        "status": "completed",
        "conclusion": "success",
        "head_sha": SHA,
        "app": {"slug": "github-actions"},
        "check_suite": {"id": 501},
    }
    run.update(changes)
    return run


class ConfirmMergeGroupTests(unittest.TestCase):
    """The refusal: delivery without lint and Molecule needs proof that the merge queue passed this commit."""

    def confirm(
        self,
        runs: list[dict[str, object]] | None = None,
        suites: dict[int, dict[str, object]] | None = None,
        raw_runs: str | None = None,
        **changes: str,
    ) -> Result:
        sandbox = Sandbox(self, gh_stub=CONFIRM_GH_STUB)
        if raw_runs is not None:
            sandbox.stubs.joinpath("runs.json").write_text(raw_runs)
        elif runs is not None:
            sandbox.stubs.joinpath("runs.json").write_text(json.dumps({"total_count": len(runs), "check_runs": runs}))
        for suite_id, suite in (suites if suites is not None else {501: {"head_branch": QUEUE_BRANCH, "head_sha": SHA}}).items():
            sandbox.stubs.joinpath(f"suite-{suite_id}.json").write_text(json.dumps(suite))
        values = {
            "GH_TOKEN": "TOKEN_FOR_TEST",
            "REPO": "org/repo",
            "SHA": SHA,
            "CHECK_NAME": MERGE_GROUP_NAME,
        }
        values.update(changes)
        return sandbox.run(find_step("discover", "confirm"), values)

    def refused(self, result: Result, fragment: str) -> None:
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(fragment, result.log)

    def test_a_passing_merge_queue_check_for_the_commit_lets_the_delivery_continue(self) -> None:
        result = self.confirm([check_run()])
        self.assertEqual(result.code, 0, result.log)

    def test_the_read_names_the_commit_and_the_check_and_the_token_stays_out_of_the_log(self) -> None:
        sandbox = Sandbox(self, gh_stub=CONFIRM_GH_STUB)
        sandbox.stubs.joinpath("runs.json").write_text(json.dumps({"check_runs": [check_run()]}))
        sandbox.stubs.joinpath("suite-501.json").write_text(json.dumps({"head_branch": QUEUE_BRANCH, "head_sha": SHA}))
        values = {"GH_TOKEN": "TOKEN_FOR_TEST", "REPO": "org/repo", "SHA": SHA, "CHECK_NAME": MERGE_GROUP_NAME}
        result = sandbox.run(find_step("discover", "confirm"), values)
        self.assertEqual(result.code, 0, result.log)
        calls = (sandbox.stubs / "gh.log").read_text()
        self.assertIn(f"repos/org/repo/commits/{SHA}/check-runs", calls)
        self.assertIn(f"check_name={MERGE_GROUP_NAME}", calls)
        self.assertNotIn("TOKEN_FOR_TEST", result.log)

    def test_a_commit_with_no_check_runs_is_refused(self) -> None:
        self.refused(self.confirm([]), "No passing")

    def test_a_check_that_failed_or_is_unfinished_or_was_skipped_is_refused(self) -> None:
        cases = (
            {"conclusion": "failure"},
            {"conclusion": "cancelled"},
            {"conclusion": "skipped"},
            {"conclusion": None, "status": "in_progress"},
            {"status": "queued", "conclusion": None},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                self.refused(self.confirm([check_run(**changes)]), "No passing")

    def test_a_check_of_another_name_is_refused(self) -> None:
        self.refused(self.confirm([check_run(name="ansible / Lint the Ansible inputs")]), "No passing")

    def test_a_check_run_made_by_another_app_is_refused(self) -> None:
        self.refused(self.confirm([check_run(app={"slug": "some-other-app"})]), "No passing")
        self.refused(self.confirm([check_run(app=None)]), "No passing")

    def test_a_check_run_for_another_commit_is_refused(self) -> None:
        self.refused(self.confirm([check_run(head_sha=OTHER_SHA)]), "No passing")

    def test_a_passing_check_that_is_not_from_a_merge_queue_run_is_refused(self) -> None:
        for suite in (
            {"head_branch": "main", "head_sha": SHA},
            {"head_branch": "feature", "head_sha": SHA},
            {"head_branch": None, "head_sha": SHA},
            {"head_branch": QUEUE_BRANCH, "head_sha": OTHER_SHA},
        ):
            with self.subTest(suite=suite):
                self.refused(self.confirm([check_run()], suites={501: suite}), "merge queue")

    def test_a_passing_merge_queue_run_is_found_among_other_checks(self) -> None:
        runs = [check_run(conclusion="failure", check_suite={"id": 502}), check_run(check_suite={"id": 503}), check_run(check_suite={"id": 501})]
        suites = {
            502: {"head_branch": QUEUE_BRANCH, "head_sha": SHA},
            503: {"head_branch": "main", "head_sha": SHA},
            501: {"head_branch": QUEUE_BRANCH, "head_sha": SHA},
        }
        self.assertEqual(self.confirm(runs, suites=suites).code, 0)

    def test_when_the_checks_cannot_be_read_it_cannot_tell_and_refuses(self) -> None:
        self.refused(self.confirm(None), "could not be read")

    def test_an_answer_that_is_not_json_or_has_no_check_runs_is_refused(self) -> None:
        for raw in ("", "not json", "{}", '{"check_runs": null}', "[]"):
            with self.subTest(raw=raw):
                self.assertNotEqual(self.confirm(raw_runs=raw).code, 0)

    def test_when_the_suite_cannot_be_read_it_refuses(self) -> None:
        self.refused(self.confirm([check_run()], suites={}), "could not be read")

    def test_an_empty_check_name_or_a_commit_that_is_not_forty_hex_digits_is_refused(self) -> None:
        self.refused(self.confirm([check_run()], CHECK_NAME=""), "check-name")
        for sha in ("main", "A" * 40, "a" * 39, ""):
            with self.subTest(sha=sha):
                self.assertNotEqual(self.confirm([check_run()], SHA=sha).code, 0)


class PlanGuardTests(unittest.TestCase):
    def guard(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("plan", "guard"), plan_guard_env(**changes))

    def test_a_push_to_the_default_branch_passes_and_publishes_the_commit(self) -> None:
        result = self.guard()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["sha"], SHA)

    def test_a_pull_request_is_refused(self) -> None:
        result = self.guard(EVENT_NAME="pull_request")
        self.assertNotEqual(result.code, 0)
        self.assertIn("only for a push", result.log)

    def test_a_schedule_and_a_manual_run_on_the_default_branch_pass_and_publish_the_commit(self) -> None:
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                result = self.guard(EVENT_NAME=event)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["sha"], SHA)

    def test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused(self) -> None:
        cases = {
            "a branch": {"REF": "refs/heads/feature"},
            "a tag": {"REF": "refs/tags/v1.0.0"},
            "a tag named for the default branch": {"REF": "refs/tags/main"},
            "a fork": {"IS_FORK": "true"},
            "an event that says nothing of forks": {"IS_FORK": ""},
            "a payload with no default branch": {"DEFAULT_BRANCH": "", "REF": "refs/heads/"},
        }
        for event in ("schedule", "workflow_dispatch"):
            for label, changes in cases.items():
                with self.subTest(event=event, case=label):
                    result = self.guard(EVENT_NAME=event, **changes)
                    self.assertNotEqual(result.code, 0)
                    self.assertNotIn("sha", result.outputs)

    def test_every_event_but_the_three_is_refused_even_on_the_default_branch(self) -> None:
        for event in ("pull_request", "pull_request_target", "merge_group", "repository_dispatch", "workflow_run", ""):
            with self.subTest(event=event):
                result = self.guard(EVENT_NAME=event)
                self.assertNotEqual(result.code, 0)
                self.assertIn("only for a push", result.log)

    def test_another_branch_is_refused(self) -> None:
        result = self.guard(REF="refs/heads/feature")
        self.assertNotEqual(result.code, 0)
        self.assertIn("default branch", result.log)

    def test_a_fork_is_refused(self) -> None:
        result = self.guard(IS_FORK="true")
        self.assertNotEqual(result.code, 0)
        self.assertIn("fork", result.log)

    def test_a_commit_that_is_not_forty_lowercase_hex_digits_is_refused(self) -> None:
        for sha in ("main", "A" * 40, "a" * 39, ""):
            self.assertNotEqual(self.guard(SHA=sha).code, 0, sha)

    def test_an_empty_environment_is_refused_because_it_would_have_no_approval(self) -> None:
        result = self.guard(ENVIRONMENT="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("no approval", result.log)

    def test_an_empty_plan_environment_is_refused_because_the_plan_would_hold_no_secrets(self) -> None:
        result = self.guard(PLAN_ENVIRONMENT="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("plan-environment", result.log)

    def test_a_plan_environment_that_is_the_apply_environment_is_refused(self) -> None:
        result = self.guard(PLAN_ENVIRONMENT="production")
        self.assertNotEqual(result.code, 0)
        self.assertIn("apply's environment", result.log)

    def test_a_plan_environment_that_differs_from_the_apply_environment_only_in_case_is_refused_by_the_guard(self) -> None:
        for name in ("Production", "PRODUCTION"):
            with self.subTest(name=name):
                result = self.guard(PLAN_ENVIRONMENT=name)
                self.assertNotEqual(result.code, 0)
                self.assertIn("apply's environment", result.log)

    def test_a_dry_run_needs_its_stand_in(self) -> None:
        self.assertNotEqual(self.guard(DRY_RUN="true").code, 0)
        self.assertEqual(self.guard(DRY_RUN="true", DRY_RUN_STUB="stub/host.sh").code, 0)


class ValidateHostsTests(unittest.TestCase):
    """The host list and the inputs the action refuses before any key is read."""

    def validate(self, **changes: str) -> Result:
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**changes))

    def test_a_valid_list_passes_and_publishes_the_digest_of_the_list_and_never_logs_a_host(self) -> None:
        result = self.validate()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["hosts_digest"], digest([HOST_ONE, HOST_TWO]))
        self.assertNotIn(HOST_ONE, result.log)
        other = self.validate(HOSTS=f"{HOST_TWO}\n{HOST_ONE}\n")
        self.assertEqual(other.outputs["hosts_digest"], digest([HOST_TWO, HOST_ONE]))
        self.assertNotEqual(other.outputs["hosts_digest"], result.outputs["hosts_digest"])

    def test_hosts_must_be_listed_valid_and_unique(self) -> None:
        for hosts in ("", "\n\n", "root@host-one;id", "host-one", "Deploy@host-one", f"{HOST_ONE}\n{HOST_ONE}", "a@b c"):
            self.assertNotEqual(self.validate(HOSTS=hosts).code, 0, repr(hosts))

    def test_the_list_is_one_to_fifty_hosts(self) -> None:
        fifty = "".join(f"deploy@host-{n}\n" for n in range(50))
        self.assertEqual(self.validate(HOSTS=fifty).code, 0)
        self.assertNotEqual(self.validate(HOSTS=fifty + "deploy@host-50\n").code, 0)

    def test_a_commit_that_is_not_forty_lowercase_hex_digits_is_refused(self) -> None:
        for sha in ("main", "A" * 40, "a" * 39, ""):
            self.assertNotEqual(self.validate(SHA=sha).code, 0, sha)

    def test_a_dry_run_needs_its_stand_in_and_the_flags_must_be_true_or_false(self) -> None:
        self.assertNotEqual(self.validate(DRY_RUN="true").code, 0)
        self.assertEqual(self.validate(DRY_RUN="true", DRY_RUN_STUB="stub/host.sh").code, 0)
        self.assertNotEqual(self.validate(DRY_RUN="yes").code, 0)
        self.assertNotEqual(self.validate(FAIL_ON_CHANGES="1").code, 0)
        self.assertNotEqual(self.validate(FAIL_ON_CHANGES="").code, 0)

    def test_skip_failed_hosts_must_be_true_or_false(self) -> None:
        for value in ("true", "false"):
            self.assertEqual(self.validate(SKIP_FAILED_HOSTS=value).code, 0, value)
        for value in ("yes", "1", "", "True"):
            self.assertNotEqual(self.validate(SKIP_FAILED_HOSTS=value).code, 0, repr(value))

    def test_the_timeouts_are_whole_numbers_of_minutes_and_the_total_may_be_empty(self) -> None:
        for name in ("HOST_TIMEOUT_MINUTES", "TOTAL_TIMEOUT_MINUTES"):
            for value in ("0", "-1", "1.5", "abc", "05", "10000", "1\n2", " 5"):
                with self.subTest(name=name, value=repr(value)):
                    self.assertNotEqual(self.validate(**{name: value}).code, 0)
            self.assertEqual(self.validate(**{name: "9999"}).code, 0)
            self.assertEqual(self.validate(**{name: "1"}).code, 0)
        self.assertNotEqual(self.validate(HOST_TIMEOUT_MINUTES="").code, 0)
        self.assertEqual(self.validate(TOTAL_TIMEOUT_MINUTES="").code, 0)

    def test_the_digest_the_action_publishes_is_the_one_the_apply_guard_recomputes(self) -> None:
        for hosts in ([HOST_ONE], [HOST_ONE, HOST_TWO], [HOST_TWO, HOST_ONE, "ci@third"]):
            with self.subTest(hosts=hosts):
                listed = "".join(f"{host}\n" for host in hosts)
                published = self.validate(HOSTS=listed).outputs["hosts_digest"]
                accepted = Sandbox(self).run(
                    find_step("apply", "guard"), apply_guard_env(HOSTS=listed, PLANNED_DIGEST=published)
                )
                self.assertEqual(accepted.code, 0, accepted.log)


def check_env(**changes: str) -> dict[str, str]:
    values = {
        "HOSTS": f"{HOST_ONE}\n{HOST_TWO}\n",
        "SHA": SHA,
        "DRY_RUN": "false",
        "DRY_RUN_STUB": "",
        "WORKING_DIRECTORY": ".",
        "HOST_TIMEOUT_MINUTES": "65",
        "TOTAL_TIMEOUT_MINUTES": "",
        "SSH_KEY": "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789",
        "HOST_KEYS": "",
        "KNOWN_HOSTS": "host-one ssh-ed25519 PUBLIC",
        "JUMP_HOST": "",
        "JUMP_KEY": "",
        "JUMP2_HOST": "",
        "JUMP2_KEY": "",
        "JUMP2_HOSTS": "",
        "PUSH_HOSTS": "",
        "PUSH_PLAYBOOK": "",
        "PUSH_DRY_RUN_STUB": "",
    }
    values.update(changes)
    return values


def report_env(**changes: str) -> dict[str, str]:
    values = {
        "SHA": SHA,
        "ENVIRONMENT": "production",
        "DRY_RUN": "false",
        "FAIL_ON_CHANGES": "false",
        "SKIP_FAILED_HOSTS": "false",
        "ONLY_HOSTS": "",
        "SSH_KEY": "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789",
        "HOST_KEYS": "",
        "JUMP_HOST": "",
        "JUMP_KEY": "",
        "JUMP2_HOST": "",
        "JUMP2_KEY": "",
        "PREVIOUS_TASK_RECORD": "",
        "GH_TOKEN": "fake-" "token-for-the-stub",
        "REPO": "org/repo",
        "ROLES_DIR": "",
    }
    values.update(changes)
    return values


CLEAN =summary_line("unchanged", 0, "check", "@SHA@", 0)
WOULD_CHANGE = summary_line("would-change", 11, "check", "@SHA@", 2)


class PlanTests(unittest.TestCase):
    def plan(self, sandbox: Sandbox, **report_changes: str) -> tuple[Result, Result]:
        checked = sandbox.run(action_step("check"), check_env())
        self.assertEqual(checked.code, 0, checked.log)
        return checked, sandbox.run(action_step("report"), report_env(**report_changes))

    def test_every_host_clean_gives_no_changes_and_a_first_line_that_says_the_apply_is_skipped(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "false")
        first = result.summary.splitlines()[0]
        self.assertTrue(first.startswith("No changes:"), first)
        self.assertIn("apply is skipped", first)

    def test_one_host_with_changes_gives_has_changes_and_shows_its_diff(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, "--- before\n+++ after\n-greeting = OLD\n+greeting = NEW\n")
        _, result = self.plan(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertTrue(result.summary.splitlines()[0].startswith("Changes: 1 of 2"))
        self.assertIn("+greeting = NEW", result.summary)
        self.assertNotIn("+greeting = NEW", result.log)

    def test_the_ssh_call_is_the_restricted_route_and_nothing_else(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        self.plan(sandbox)
        first = sandbox.ssh_log()[0]
        for option in ("-T", "BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes", "ForwardAgent=no", "ClearAllForwardings=yes"):
            self.assertIn(option, first)
        self.assertTrue(first.endswith(f"-- {HOST_ONE} {SHA}"), first)
        self.assertEqual(len(sandbox.ssh_log()), 2)
        self.assertFalse((sandbox.temp / "ansible-plan" / "id.pub").exists())
        self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_a_host_that_fails_fails_the_job_and_asks_for_no_approval(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), "fatal: a task failed\n")
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertTrue(result.summary.splitlines()[0].startswith("Plan failed:"))
        # Not opted in: the verdict is all-or-nothing, and the outputs say so.
        self.assertEqual(result.outputs["failed_hosts"], "1")

    FAILED = summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed")

    def test_skip_failed_hosts_leaves_the_failed_host_out_and_a_partial_plan_with_nothing_to_change_asks_for_no_approval(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 30, self.FAILED, "fatal: a task failed\n")
        _, result = self.plan(sandbox, SKIP_FAILED_HOSTS="true")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "false")
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertEqual(result.outputs["failed_hosts"], "1")
        first = result.summary.splitlines()[0]
        self.assertTrue(first.startswith("Partial plan: 1 of 2 hosts failed their plan and are skipped"), first)
        self.assertIn("no approval is requested", first)
        self.assertNotIn("host-two", result.summary + result.log)
        self.assertNotIn(HOST_TWO, result.summary + result.log)
        # The failed host is still named in the log, as a numbered label with its kind.
        self.assertIn("::error::host 2: kind=failed", result.log)

    def test_a_failed_host_log_line_names_the_task_that_failed_and_none_of_its_output(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        stderr = (
            "PLAY [all]\n"
            "TASK [Gather the facts] ****\n"
            "ok: [host-two]\n"
            "TASK [Install the package] ****\n"
            'fatal: [host-two]: FAILED! => {"msg": "output-that-must-not-reach-the-log"}\n'
        )
        sandbox.host(HOST_TWO, 30, self.FAILED, stderr)
        _, result = self.plan(sandbox)
        self.assertIn("::error::host 2: kind=failed", result.log)
        self.assertRegex(result.log, r"exit 30, task Install the package; scan-hits=none; diff-bytes=[0-9]+; running-total=[0-9]+; limit=none; playbook=")
        self.assertNotIn("Gather the facts", result.log)
        self.assertNotIn("output-that-must-not-reach-the-log", result.log)

    def test_a_task_name_that_matches_a_secret_pattern_withholds_the_host_and_names_no_task(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        stderr = "TASK [Write password=hunter2hunter2 to the file] ****\nfatal: [host-two]: FAILED!\n"
        sandbox.host(HOST_TWO, 30, self.FAILED, stderr)
        _, result = self.plan(sandbox)
        self.assertIn("kind=withheld", result.log)
        self.assertNotIn("task=", result.log)
        self.assertNotIn("hunter2", result.log)

    def test_skip_failed_hosts_with_a_passing_host_that_would_change_asks_for_the_approval_of_the_hosts_that_passed(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n-greeting = OLD\n+greeting = NEW\n")
        sandbox.host(HOST_TWO, 30, self.FAILED)
        _, result = self.plan(sandbox, SKIP_FAILED_HOSTS="true")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertEqual(result.outputs["failed_hosts"], "1")
        first = result.summary.splitlines()[0]
        self.assertTrue(first.startswith("Partial plan: 1 of 2 hosts failed their plan and are skipped"), first)
        self.assertIn("1 host(s) would change", first)
        self.assertIn("waits for the approval of environment production and covers only the hosts that passed", first)
        self.assertIn("+greeting = NEW", result.summary)

    def test_skip_failed_hosts_numbers_the_passing_hosts_by_their_place_in_the_list(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "check", "rollback"))
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, "--- before\n+++ after\n")
        sandbox.host("deploy@host-three", 0, CLEAN)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{h}\n" for h in hosts)))
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(SKIP_FAILED_HOSTS="true"))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "2 3")
        self.assertEqual(result.outputs["failed_hosts"], "1")
        self.assertIn("refused: rollback (1)", result.summary.splitlines()[0])

    def test_the_apply_hosts_stay_ascending_past_99_hosts(self) -> None:
        # The control case for workspace#3111: the plan's per-host files must sort in
        # the hosts list's own order with 100 or more hosts, or the apply guard's
        # strictly-ascending check refuses every apply past 99 hosts.
        hosts = [f"deploy@host-{i:03d}" for i in range(1, 102)]
        sandbox = Sandbox(self)
        for index, dest in enumerate(hosts, start=1):
            if index == 100:
                sandbox.host(dest, 30, self.FAILED)
            else:
                sandbox.host(dest, 0, CLEAN)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{h}\n" for h in hosts)))
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(SKIP_FAILED_HOSTS="true"))
        self.assertEqual(result.code, 0, result.log)
        numbers = [int(n) for n in result.outputs["apply_hosts"].split()]
        self.assertEqual(numbers, [n for n in range(1, 102) if n != 100])
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertEqual(result.outputs["failed_hosts"], "1")

    def test_skip_failed_hosts_never_passes_a_withheld_or_oversize_diff_or_any_other_failure_kind(self) -> None:
        oversize = ("+" + "a" * 99 + "\n") * 3500  # 353500 bytes: over the 350000-byte per-host cap
        cases = {
            "a diff withheld for a secret pattern": (11, WOULD_CHANGE, "--- before\n+api_token = 01234567" "89abcdef\n"),
            "a diff too large to show": (11, WOULD_CHANGE, oversize),
            "an unreachable host": (255, "", "ssh: connect to host: refused\n"),
            "a busy host": (21, summary_line("busy", 21, "check", "@SHA@", "-", "locked"), ""),
            "an answer for another commit": (0, summary_line("unchanged", 0, "check", OTHER_SHA, 0), ""),
            "no answer": (0, "", ""),
        }
        for name, (code, out, err) in cases.items():
            with self.subTest(name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 0, CLEAN)
                sandbox.host(HOST_TWO, code, out, err)
                _, result = self.plan(sandbox, SKIP_FAILED_HOSTS="true")
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["apply_hosts"], "1", name)
                self.assertEqual(result.outputs["failed_hosts"], "1", name)
                self.assertNotIn("api_token = 01234567" "89abcdef", result.summary + result.log)

    def test_skip_failed_hosts_still_fails_when_no_host_passed(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, self.FAILED)
        sandbox.host(HOST_TWO, 20, real_refusal("refused", 20, "check", "rollback"))
        _, result = self.plan(sandbox, SKIP_FAILED_HOSTS="true")
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertEqual(result.outputs["apply_hosts"], "")
        self.assertEqual(result.outputs["failed_hosts"], "2")
        self.assertTrue(result.summary.splitlines()[0].startswith("Plan failed:"), result.summary)

    def test_skip_failed_hosts_with_every_host_passing_is_the_ordinary_plan(self) -> None:
        for skip in ("true", "false"):
            with self.subTest(skip=skip):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 0, CLEAN)
                sandbox.host(HOST_TWO, 11, WOULD_CHANGE, "--- before\n+++ after\n")
                _, result = self.plan(sandbox, SKIP_FAILED_HOSTS=skip)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["has_changes"], "true")
                self.assertEqual(result.outputs["apply_hosts"], "1 2")
                self.assertEqual(result.outputs["failed_hosts"], "0")
                self.assertTrue(result.summary.splitlines()[0].startswith("Changes: 1 of 2"), result.summary)

    def test_the_drift_check_ignores_skip_failed_hosts(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 30, self.FAILED)
        _, result = self.plan(sandbox, SKIP_FAILED_HOSTS="true", FAIL_ON_CHANGES="true")
        self.assertNotEqual(result.code, 0)
        self.assertTrue(result.summary.splitlines()[0].startswith("Not clean at commit"), result.summary)

    def test_a_refused_request_and_a_busy_host_are_failures(self) -> None:
        for code, verdict in ((20, "refused"), (21, "busy"), (40, "error")):
            sandbox = Sandbox(self)
            sandbox.host(HOST_ONE, code, summary_line(verdict, code, "check", "@SHA@", 0, "not-on-main"))
            sandbox.host(HOST_TWO, 0, CLEAN)
            _, result = self.plan(sandbox)
            self.assertNotEqual(result.code, 0, verdict)

    def test_a_real_refusal_line_makes_the_plan_red_and_names_the_reason(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "check", "rollback"))
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertTrue(result.summary.splitlines()[0].startswith("Plan failed:"), result.summary)
        self.assertIn("verdict refused, reason rollback, exit 20", result.summary)

    def test_a_dropped_connection_is_a_failure_and_its_text_is_not_shown(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 255, "", "ssh: connect to host host-one port 22: refused\n")
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertNotIn("host-one", result.summary)
        self.assertNotIn("refused", result.summary)

    def test_an_answer_that_is_not_one_summary_line_for_this_commit_is_a_failure(self) -> None:
        bad_answers = [
            "",
            CLEAN + CLEAN,
            "hello\n",
            summary_line("unchanged", 0, "check", OTHER_SHA, 0),
            summary_line("unchanged", 0, "apply", "@SHA@", 0),
            summary_line("unchanged", 0, "check", "@SHA@", 3),
            summary_line("unchanged", 11, "check", "@SHA@", 0),
        ]
        for answer in bad_answers:
            sandbox = Sandbox(self)
            sandbox.host(HOST_ONE, 0, answer)
            sandbox.host(HOST_TWO, 0, CLEAN)
            _, result = self.plan(sandbox)
            self.assertNotEqual(result.code, 0, repr(answer))
            self.assertEqual(result.outputs["has_changes"], "true", repr(answer))

    def test_a_clean_exit_with_changes_counted_is_never_no_changes(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, summary_line("unchanged", 0, "check", "@SHA@", 1))
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.outputs["has_changes"], "false")

    def test_host_names_are_replaced_by_a_label_even_when_the_name_is_inside_the_label(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host("deploy@host", 11, WOULD_CHANGE, "connecting to deploy@host as deploy: host is changing\n")
        checked = sandbox.run(action_step("check"), check_env(HOSTS="deploy@host\n"))
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env())
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("connecting to host 1 as deploy: host 1 is changing", result.summary)

    def test_a_secret_looking_string_in_the_diff_is_withheld_and_fails_the_job(self) -> None:
        samples = {
            "credential-assignment": "+api_token = 01234567" "89abcdef\n",
            "private-key": "+-----BEGIN OPENSSH PRIVATE KEY-----\n",
            "aws-access-key": "+id: " + "AKIA" + "ABCDEFGHIJKLMNOP\n",
            "github-token": "+x: ghp_abcdefghijklmnopqrstuvwxyz0123456789\n",
            "jwt": "+x: eyJhbGciOiJIUzI1NiJ9.eyJ" "zdWIiOiIxMjM0NTY3ODkwIn0.\n",
            "ci-key-material": "+x: FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789\n",
        }
        for name, line in samples.items():
            sandbox = Sandbox(self)
            sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n" + line)
            sandbox.host(HOST_TWO, 0, CLEAN)
            _, result = self.plan(sandbox)
            self.assertNotEqual(result.code, 0, name)
            self.assertIn(name, result.summary, name)
            self.assertNotIn(line.strip().lstrip("+"), result.summary + result.log, name)
            self.assertNotIn("--- before", result.summary, name)

    def test_a_line_that_only_looks_like_a_credential_assignment_is_shown_and_does_not_fail_the_job(self) -> None:
        # Synthetic look-alikes of the shapes a rendered plan has shown, each with no value in it:
        # the sudoers tag, a ${...} or $(...) reference, a key that names a file or a path, a flag.
        shapes = {
            "the sudoers tag": "+deploy ALL=(root) NOPASSWD: /usr/local/sbin/example-program --mode apply, /usr/local/sbin/example-program --mode check",
            "a compose reference": "+      EXAMPLE_PASSWORD: ${EXAMPLE_PASSWORD:?set EXAMPLE_PASSWORD in /etc/example/app.env}",
            "a quoted compose reference": "+      EXAMPLE_TOKEN: '${EXAMPLE_TOKEN:?set it in /etc/example/app.env}'",
            "a command reference": "+password = $(cat /etc/example/value)",
            "a key that names a file": "+password_file: /etc/example/db-password",
            "a variable that names a file": "+ -e EXAMPLE_TOKEN_FILE=/state/example.pat",
            "a constant that names a path": '+PASSWD_PATH = "/etc/passwd"',
            "a flag": '+            "example_password": true,',
        }
        for name, line in shapes.items():
            with self.subTest(shape=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n" + line + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["has_changes"], "true")
                self.assertNotIn("matched a secret pattern", result.summary)
                self.assertIn(line, result.summary)

    def test_the_named_placeholder_in_its_own_file_is_shown_and_does_not_fail_the_job(self) -> None:
        # The one allowance: this exact line, under the diff header of this file. Added, kept as
        # context or removed, and under any indentation, it is let through and the diff is shown whole.
        header = "--- before: /usr/local/sbin/branchleft-verify-image\n+++ after: /work/repo/hetzner/provision/branchleft-verify-image\n"
        line = "export GH_TOKEN=placeholder-not-a-credential"
        for name, shown in {
            "added": "+    " + line,
            "context": "     " + line,
            "removed": "-    " + line,
            "not indented": "+" + line,
            "carriage return": "+    " + line + "\r",
        }.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, header + "@@ -1,2 +1,2 @@\n" + shown + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertEqual(result.code, 0, result.log)
                self.assertNotIn("matched a secret pattern", result.summary)
                self.assertIn(line, result.summary)

    def test_the_named_placeholder_is_withheld_in_any_other_place_or_with_anything_added(self) -> None:
        # Each diff keeps the allowed line's name or value but changes the file, the line or what
        # follows it, so each is read as the credential assignment it is and is withheld.
        allowed_header = "--- before\n+++ after: /work/repo/hetzner/provision/branchleft-verify-image\n"
        other_header = "--- before\n+++ after: /work/repo/hetzner/provision/other-program\n"
        line = "+export GH_TOKEN=placeholder-not-a-credential"
        cases = {
            "another file": other_header + line,
            "a file whose name only ends alike": "--- before\n+++ after: /work/repo/hetzner/provision/xbranchleft-verify-image\n" + line,
            "a file with a suffix": "--- before\n+++ after: /work/repo/hetzner/provision/branchleft-verify-image.bak\n" + line,
            "a path shorter than the entry's": "--- before\n+++ after: /branchleft-verify-image\n" + line,
            "a directory that only ends alike": "--- before\n+++ after: /work/repo/xhetzner/provision/branchleft-verify-image\n" + line,
            "a section with no after header": allowed_header + line + "\n--- before: /work/repo/other\n" + line,
            "no file header": "--- before\n" + line,
            "no file named": "--- before\n+++ after\n" + line,
            "the next file in the same diff": allowed_header + line + "\n--- before\n+++ after: /work/repo/hetzner/provision/other-program\n" + line,
            "a header that is not at the start of the section": line + "\n" + allowed_header.replace("--- before\n", ""),
            "another value": allowed_header + "+export GH_TOKEN=another-placeholder-value",
            "the same value under another name": allowed_header + "+export GITHUB_TOKEN=placeholder-not-a-credential",
            "another name under the same value": allowed_header + "+export GH_TOKENS=placeholder-not-a-credential",
            "a value after it": allowed_header + line + " realvalue123",
            "a second assignment after it": allowed_header + line + "; db_password=Zx9Qm2Lp" "Vt7Rw4Ks",
            "a command before it": allowed_header + "+true && export GH_TOKEN=placeholder-not-a-credential",
            "a comment after it": allowed_header + line + " # fixed",
            # opv-disable-next-line OPV004 synthetic placeholder fixture, not a credential; the test asserts it is withheld
            "quoted": allowed_header + '+export GH_TOKEN="placeholder-not-a-credential"',
            "lower case": allowed_header + "+export gh_token=placeholder-not-a-credential",
            "the case changed in the value": allowed_header + "+export GH_TOKEN=Placeholder-not-a-credential",
        }
        for name, diff in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, diff + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("matched a secret pattern (credential-assignment)", result.summary)
                self.assertNotIn("placeholder", result.summary + result.log)

    def test_the_named_placeholder_does_not_let_a_credential_elsewhere_in_the_same_diff_through(self) -> None:
        # The allowance blanks one line, not a diff: a credential in the same host's diff still withholds it all.
        sandbox = Sandbox(self)
        sandbox.host(
            HOST_ONE,
            11,
            WOULD_CHANGE,
            "--- before\n+++ after: /work/repo/hetzner/provision/branchleft-verify-image\n"
            "+export GH_TOKEN=placeholder-not-a-credential\n"
            "--- before\n+++ after: /work/repo/hetzner/provision/other-program\n"
            "+db_password: Zx9Qm2Lp" "Vt7Rw4Ks\n",
        )
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("matched a secret pattern (credential-assignment)", result.summary)
        self.assertNotIn("Zx9Qm2LpVt7Rw4Ks", result.summary + result.log)
        self.assertNotIn("branchleft-verify-image", result.summary)

    def test_a_credential_assignment_is_withheld_whatever_else_is_on_its_line(self) -> None:
        # Each line must still be withheld. The first four are plain shapes. The rest put a credential
        # beside one of the shapes the scan lets through, to show that only the shape is let through.
        shapes = [
            ("a password", "+db_password: Zx9Qm2Lp" "Vt7Rw4Ks", "Zx9Qm2LpVt7Rw4Ks"),
            ("an api token", "+api_token = 01234567" "89abcdef", "0123456789abcdef"),
            ("a quoted secret", '+  "client_secret": "aB3dE5fG' '7hJ9kL1m",', "aB3dE5fG7hJ9kL1m"),
            ("a camel-case key", "+bulkEmail__mailgun__apiKey: 'Zx9Qm2Lp" "Vt7Rw4Ks'", "Zx9Qm2LpVt7Rw4Ks"),
            ("beside the sudoers tag", "+deploy ALL=(root) NOPASSWD: /bin/example password=Zx9Qm2" "LpVt7R", "Zx9Qm2LpVt7R"),
            ("after a key that names a file", "+example_file: /etc/example/a, token: 01234567" "89abcdef", "0123456789abcdef"),
            ("after a reference", "+PASSWORD=${EXAMPLE} api_key=01234567" "89abcdef", "0123456789abcdef"),
            ("a key that only ends like a file", "+token_profile = 01234567" "89abcdef", "0123456789abcdef"),
            ("a value that only starts like a flag", "+password: truefalsehunter", "truefalsehunter"),
        ]
        for name, line, value in shapes:
            with self.subTest(shape=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n" + line + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("matched a secret pattern (credential-assignment)", result.summary)
                self.assertNotIn(value, result.summary + result.log)

    def test_a_block_scalar_secret_in_the_diff_is_withheld_and_never_shown(self) -> None:
        # The secret sits on the indented line under a block scalar indicator, in an added, a removed
        # and a context line. The scan reads the diff's own lines, so each is withheld.
        for name, body in {
            "added": "+password: >-\n+  Zx9Qm2LpVt7Rw4Ks\n",
            "removed": "-password: >-\n-  Zx9Qm2LpVt7Rw4Ks\n",
            "context": " password: >-\n   Zx9Qm2LpVt7Rw4Ks\n",
        }.items():
            with self.subTest(line=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n" + body)
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("matched a secret pattern (credential-assignment)", result.summary)
                self.assertNotIn("Zx9Qm2LpVt7Rw4Ks", result.summary + result.log)

    def test_the_other_patterns_read_the_diff_whole_even_beside_a_shape_the_assignment_pattern_lets_through(self) -> None:
        # The key sits inside a ${...} reference, which the assignment pattern's copy drops whole.
        line = "+EXAMPLE=${EXAMPLE:?" + "AKIA" + "ABCDEFGHIJKLMNOP}"
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n" + line + "\n")
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("matched a secret pattern (aws-access-key)", result.summary)

    def test_a_secret_in_a_default_or_a_command_is_withheld_and_never_printed(self) -> None:
        # Each line holds a secret inside a ${...} default, a $(...) command or an unbalanced ${. The
        # shape rules take out only a ${NAME} reference and $(cat PATH), so each line stays withheld.
        # opv-disable-next-line OPV004 synthetic leak fixture, not a real secret; the test asserts it is withheld
        secret = "Zx9Qm2Lp" "Vt7Rw4Ks"
        lines = [
            "+      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-" + secret + "}",
            '+: "${DB_PASSWORD:=' + secret + '}"',
            # opv-disable-next-line OPV004 synthetic leak fixture, not a real secret; the test asserts it is withheld
            "+count=$(mysql -u root --password=" + secret + " -N -e 'select 1')",
            '+ok=$(curl -s -H "X-Api-Key: ' + secret + '" https://example.invalid/health)',
            "+admin_password_hash=$(htpasswd -nbB admin " + secret + ")",
            "+PASSWORD=$(cat /run/x 2>/dev/null || echo " + secret + ")",
            # opv-disable-next-line OPV004 synthetic leak fixture, not a real secret; the test asserts it is withheld
            '+echo "${"; password=' + secret + '; echo "}"',
        ]
        for index, line in enumerate(lines):
            with self.subTest(line=index):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n" + line + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("credential-assignment", result.summary)
                self.assertNotIn(secret, result.summary + result.log)

    def test_a_secret_beside_a_flag_word_a_file_key_or_a_sudoers_tag_is_withheld_and_never_printed(self) -> None:
        # Each line holds a secret that the flag, file-key or sudoers shapes sit beside. None of these
        # shapes covers a value that is not a bare flag, a location or a permission, so each stays withheld.
        # opv-disable-next-line OPV004 synthetic leak fixture, not a real secret; the test asserts it is withheld
        secret = "Zx9Qm2Lp" "Vt7Rw4Ks"
        lines = [
            "+ -e EXAMPLE_TOKEN_FILE=" + secret,
            "+db_password: True!" + secret,
            "+password: none-" + secret,
            '+  "password": "null.' + secret + '",',
            "+password: false " + secret,
            "+ROOT_NOPASSWD: " + secret,
            # opv-disable-next-line OPV004 synthetic leak fixture, not a real secret; the test asserts it is withheld
            "+password=" + secret + "_path=x",
        ]
        for index, line in enumerate(lines):
            with self.subTest(line=index):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "--- before\n+++ after\n" + line + "\n")
                sandbox.host(HOST_TWO, 0, CLEAN)
                _, result = self.plan(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("credential-assignment", result.summary)
                self.assertNotIn(secret, result.summary + result.log)

    def test_a_diff_too_large_to_show_whole_fails_the_job(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "+line of changed text\n" * 20000)
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("too large", result.summary)
        self.assertNotIn("+line of changed text", result.summary)

    def test_a_withheld_host_publishes_its_task_sizes_and_the_task_of_each_hit_and_no_content(self) -> None:
        # The diff of one host has two tasks. The first holds a secret-looking line, a path and prose that are
        # marked: none of the marked text may reach the summary or the log, only sizes, a pattern name and task names.
        first = "TASK [demo : Write the env file] ****\n--- before\n+++ after: /etc/leakpath/app.env\n+api_token = leakvalue0123456789\n"
        second = "TASK [demo : Install the unit] ****\n+leakbody " + "z" * 200 + "\n"
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, first + second)
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        for where, text in (("summary", result.summary), ("log", result.log)):
            with self.subTest(where=where):
                self.assertIn(f"{len(second)} TASK [demo : Install the unit]", text)
                self.assertIn(f"{len(first)} TASK [demo : Write the env file]", text)
                self.assertIn("credential-assignment in TASK [demo : Write the env file]", text)
                for marker in ("leakvalue", "leakpath", "leakbody", "api_token", "--- before"):
                    self.assertNotIn(marker, text)

    def test_a_host_withheld_for_size_publishes_its_task_sizes_and_no_hits(self) -> None:
        body = "TASK [demo : Copy the big file] ****\n" + "+line of changed text\n" * 20000
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, body)
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        for text in (result.summary, result.log):
            self.assertIn(f"{len(body)} TASK [demo : Copy the big file]", text)
            self.assertIn("scan hits by task: none", text)
            self.assertNotIn("line of changed text", text)

    def test_control_characters_are_removed_and_a_backtick_fence_cannot_be_closed_early(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, "+red \x1b[31mtext\x1b[0m\n+````\n+```` injected\n")
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertNotIn("\x1b", result.summary)
        self.assertIn("`````text", result.summary)

    def test_a_dry_run_calls_the_stand_in_and_never_ssh(self) -> None:
        sandbox = Sandbox(self)
        stub = "stub/host.sh"
        values = check_env(
            DRY_RUN="true",
            DRY_RUN_STUB=stub,
            WORKING_DIRECTORY=".github/fixtures/ansible-gated-apply",
            HOSTS="ci@first-stub-host\nci@second-stub-host\n",
            SSH_KEY="",
            KNOWN_HOSTS="",
        )
        checked = sandbox.run(action_step("check"), values)
        self.assertEqual(checked.code, 0, checked.log)
        self.assertEqual(sandbox.ssh_log(), [])
        result = sandbox.run(action_step("report"), report_env(DRY_RUN="true", SSH_KEY=""))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertTrue(result.summary.startswith("DRY RUN"), result.summary)

    def test_a_real_run_needs_both_secrets(self) -> None:
        for name in ("SSH_KEY", "KNOWN_HOSTS"):
            sandbox = Sandbox(self)
            result = sandbox.run(action_step("check"), check_env(**{name: ""}))
            self.assertNotEqual(result.code, 0, name)
            self.assertEqual(sandbox.ssh_log(), [])

    def test_every_host_is_asked_when_the_call_reads_its_standard_input(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 0, CLEAN)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{h}\n" for h in hosts)))
        self.assertEqual(checked.code, 0, checked.log)
        self.assertEqual([call.split(" ")[-2] for call in sandbox.ssh_log()], hosts)
        result = sandbox.run(action_step("report"), report_env())
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "false")
        self.assertIn("host 3", result.summary)
        self.assertIn("Asked 3 host(s)", checked.log)

    def test_every_host_is_asked_when_the_dry_run_stand_in_reads_its_standard_input(self) -> None:
        hosts = ["ci@first-stub-host", "ci@second-stub-host", "ci@third-stub-host"]
        sandbox = Sandbox(self)
        stand_in = sandbox.dir / "workspace" / "stub" / "host.sh"
        stand_in.parent.mkdir(parents=True)
        stand_in.write_text(
            "#!/usr/bin/env bash\ncat > /dev/null\n"
            f"printf 'pull-trigger verdict=unchanged exit=0 reason=ok mode=check commit=%s playbook=ansible/playbooks/host.yml changed=0\\n' \"$2\"\n"
        )
        stand_in.chmod(0o755)
        values = check_env(DRY_RUN="true", DRY_RUN_STUB="stub/host.sh", HOSTS="".join(f"{h}\n" for h in hosts), SSH_KEY="", KNOWN_HOSTS="")
        checked = sandbox.run(action_step("check"), values, {"GITHUB_WORKSPACE": str(sandbox.dir / "workspace")})
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(DRY_RUN="true", SSH_KEY=""))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("host 3", result.summary)
        self.assertEqual(result.outputs["has_changes"], "false")

    def test_without_a_total_time_each_call_gets_the_host_limit_in_seconds(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        self.assertEqual(sandbox.run(action_step("check"), check_env(HOST_TIMEOUT_MINUTES="65")).code, 0)
        self.assertEqual(sandbox.timeouts(), ["3900s", "3900s"])

    def test_with_a_total_time_each_call_is_cut_to_what_is_left_and_a_host_reached_after_it_is_not_asked(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 0, CLEAN)
        # The clock: the start, then one reading per host. Two minutes in all.
        sandbox.clock(1000, 1000, 1060, 1130)
        values = check_env(HOSTS="".join(f"{h}\n" for h in hosts), TOTAL_TIMEOUT_MINUTES="2")
        checked = sandbox.run(action_step("check"), values)
        self.assertEqual(checked.code, 0, checked.log)
        # The hosts are asked at once, so the calls are compared per host, not in the order they were made.
        self.assertEqual(
            sorted(sandbox.timeouts_by_host()),
            sorted([(HOST_ONE, "120s"), (HOST_TWO, "60s")]),
        )
        self.assertEqual([call.split(" ")[-2] for call in sandbox.ssh_log()], hosts[:2])
        self.assertEqual(sandbox.calls("deploy@host-three"), 0)
        result = sandbox.run(action_step("report"), report_env(FAIL_ON_CHANGES="true"))
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["outcome"], "no-answer")
        self.assertEqual(result.outputs["detail"], "no usable answer (1)")
        self.assertIn("| host 3 | no-answer | not asked: the time given to the check was spent before this host |", result.summary)

    def test_a_total_time_longer_than_the_host_limit_leaves_the_host_limit_alone(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        sandbox.clock(1000, 1000, 1010)
        values = check_env(HOST_TIMEOUT_MINUTES="1", TOTAL_TIMEOUT_MINUTES="85")
        self.assertEqual(sandbox.run(action_step("check"), values).code, 0)
        self.assertEqual(sandbox.timeouts(), ["60s", "60s"])

    def test_key_lines_are_never_written_to_a_file_on_any_way_out(self) -> None:
        would_change = (11, WOULD_CHANGE, "+greeting = NEW\n")
        cases = {
            "every host clean, green": ({HOST_ONE: (0, CLEAN, ""), HOST_TWO: (0, CLEAN, "")}, "false", True),
            "a host would change in a plan, green": ({HOST_ONE: (0, CLEAN, ""), HOST_TWO: would_change}, "false", True),
            "a host would change in a drift check, red": ({HOST_ONE: (0, CLEAN, ""), HOST_TWO: would_change}, "true", False),
            "a host failed, red": ({HOST_ONE: (0, CLEAN, ""), HOST_TWO: (255, "", "")}, "false", False),
            "a diff is withheld, red": ({HOST_ONE: (11, WOULD_CHANGE, "+api_token = 01234567" "89abcdef\n"), HOST_TWO: (0, CLEAN, "")}, "false", False),
        }
        for name, (answers, fail_on_changes, green) in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.stub("rm", RM_STUB)
                for dest, (code, out, err) in answers.items():
                    sandbox.host(dest, code, out, err)
                self.assertEqual(sandbox.run(action_step("check"), check_env()).code, 0)
                before = (sandbox.stubs / "rm.log").read_text().splitlines()
                result = sandbox.run(action_step("report"), report_env(FAIL_ON_CHANGES=fail_on_changes))
                self.assertEqual(result.code == 0, green, result.log)
                self.assertFalse((sandbox.temp / "ansible-plan" / "keylines").exists(), name)
                removed = [line for line in (sandbox.stubs / "rm.log").read_text().splitlines() if line not in before]
                self.assertEqual(removed, [], removed)

    def test_the_check_key_and_known_hosts_are_removed_on_every_way_out_a_failure_included(self) -> None:
        def broken_date(sandbox: Sandbox) -> None:
            # A failure after the keys are written and before the loop ends: `set -e` leaves the step.
            sandbox.stub("date", "#!/usr/bin/env bash\nexit 1\n")

        cases = {
            "every host answered": (None, 0),
            "a host dropped the connection": (None, 0),
            "the step stopped on a failing command after the keys were written": (broken_date, 1),
        }
        for name, (prepare, code) in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.stub("rm", RM_STUB)
                sandbox.host(HOST_ONE, 0, CLEAN)
                sandbox.host(HOST_TWO, 255 if "dropped" in name else 0, "" if "dropped" in name else CLEAN)
                if prepare:
                    prepare(sandbox)
                result = sandbox.run(action_step("check"), check_env())
                self.assertEqual(result.code, code, result.log)
                log = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in log), ["id.pub", "known_hosts"], log)
                self.assertTrue(all(line.startswith("-rw-------") for line in log), log)
                for leftover in ("id.pub", "known_hosts"):
                    self.assertFalse((sandbox.temp / "ansible-plan" / leftover).exists(), name)


def with_playbook(line: str, name: str) -> str:
    """An answer line of a host whose playbook is ansible/playbooks/<name>.yml."""
    return line.replace("playbook=ansible/playbooks/host.yml", f"playbook=ansible/playbooks/{name}.yml")


def mixed_answers() -> dict[str, tuple[int, str, str]]:
    """Four hosts, each answering with a playbook of its own: three clean and one that would change."""
    return {
        HOST_ONE: (0, with_playbook(CLEAN, "alpha"), ""),
        HOST_TWO: (0, with_playbook(CLEAN, "bravo"), ""),
        "deploy@host-three": (11, with_playbook(WOULD_CHANGE, "charlie"), "--- before\n+++ after\n-a = 1\n+a = 2\n"),
        "deploy@host-four": (0, with_playbook(CLEAN, "delta"), ""),
    }


class OnlyHostsPlanTests(unittest.TestCase):
    """The plan step with only-hosts: which hosts the apply covers, and which hosts it names as clean."""

    def plan(self, answers: dict[str, tuple[int, str, str]], only: str = "", **report_changes: str) -> tuple[Sandbox, Result]:
        sandbox = Sandbox(self)
        for dest, (code, out, err) in answers.items():
            sandbox.host(dest, code, out, err)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{dest}\n" for dest in answers)))
        self.assertEqual(checked.code, 0, checked.log)
        return sandbox, sandbox.run(action_step("report"), report_env(ONLY_HOSTS=only, **report_changes))

    def test_without_only_hosts_every_clean_or_changing_host_is_applied_and_the_clean_ones_are_named(self) -> None:
        _, result = self.plan(mixed_answers())
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "1 2 3 4")
        self.assertEqual(result.outputs["clean_hosts"], "alpha bravo delta")
        self.assertEqual(result.outputs["apply_names"], "alpha bravo charlie delta")
        self.assertEqual(result.outputs["unnamed_changing_hosts"], "")

    def test_only_the_named_hosts_that_are_clean_or_would_change_are_applied(self) -> None:
        for only, expected in (("alpha", "1"), ("bravo", "2"), ("delta alpha", "1 4"), ("alpha bravo delta", "1 2 4"), ("charlie alpha", "1 3")):
            with self.subTest(only=only):
                _, result = self.plan(mixed_answers(), only)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["apply_hosts"], expected)

    def test_a_host_that_would_change_and_is_not_named_is_not_applied_and_is_listed(self) -> None:
        for only in ("alpha", "bravo delta", "zulu"):
            with self.subTest(only=only):
                _, result = self.plan(mixed_answers(), only)
                self.assertNotIn("3", result.outputs["apply_hosts"].split())
                self.assertEqual(result.outputs["unnamed_changing_hosts"], "charlie")
                self.assertIn("1 host(s) that would change are held back", result.log)
                self.assertIn("holds all of them back", result.summary)

    def test_a_host_that_would_change_and_is_named_is_applied_and_is_not_listed_as_held(self) -> None:
        _, result = self.plan(mixed_answers(), "charlie")
        self.assertEqual(result.outputs["apply_hosts"], "3")
        self.assertEqual(result.outputs["unnamed_changing_hosts"], "")
        self.assertNotEqual(result.outputs.get("has_changes"), "false")

    def test_when_every_host_that_would_change_is_held_back_the_plan_reports_nothing_to_apply(self) -> None:
        _, result = self.plan(mixed_answers(), "alpha")
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertEqual(result.outputs["has_changes"], "false")

    def test_a_clean_host_that_is_not_named_is_not_applied_but_is_still_named_clean(self) -> None:
        _, result = self.plan(mixed_answers(), "alpha")
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertEqual(result.outputs["clean_hosts"], "alpha bravo delta")

    def test_two_hosts_that_answer_with_one_name_refuse_the_plan_before_anything_is_named(self) -> None:
        answers = {HOST_ONE: (0, with_playbook(CLEAN, "alpha"), ""), HOST_TWO: (0, with_playbook(CLEAN, "alpha"), "")}
        _, result = self.plan(answers, "alpha")
        self.assertNotEqual(result.code, 0)
        self.assertIn("could not be chosen", result.log)
        self.assertEqual(result.outputs.get("clean_hosts", ""), "")
        self.assertNotIn("alpha", result.log.replace("alpha.yml", ""))

    def test_two_hosts_that_answer_with_one_name_are_named_neither_when_no_names_were_given(self) -> None:
        answers = {
            HOST_ONE: (0, with_playbook(CLEAN, "alpha"), ""),
            HOST_TWO: (0, with_playbook(CLEAN, "alpha"), ""),
            "deploy@host-three": (0, with_playbook(CLEAN, "charlie"), ""),
        }
        _, result = self.plan(answers)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["clean_hosts"], "charlie")
        self.assertEqual(result.outputs["apply_names"], "charlie")

    def test_a_name_that_no_host_answers_with_selects_nothing_and_is_counted_but_never_printed(self) -> None:
        _, result = self.plan(mixed_answers(), "zulu")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "")
        self.assertIn("1 name(s) matched no host", result.log)
        self.assertNotIn("zulu", result.log)
        self.assertNotIn("zulu", result.summary)

    def test_a_name_is_matched_whole_never_as_a_part_of_a_playbook_name(self) -> None:
        for only in ("alph", "lpha", "alpha-x", "alpha1", "al", "a"):
            with self.subTest(only=only):
                _, result = self.plan(mixed_answers(), only)
                self.assertEqual(result.outputs["apply_hosts"], "")

    def test_only_a_host_of_the_callers_list_can_be_selected_whatever_is_named(self) -> None:
        # Two hosts are listed. Names of hosts that are not in the list, and the names of the listed
        # hosts, can select no number past the end of the list and no host that did not answer.
        answers = {HOST_ONE: (0, with_playbook(CLEAN, "alpha"), ""), HOST_TWO: (0, with_playbook(CLEAN, "bravo"), "")}
        _, result = self.plan(answers, "alpha mxone edgeone dbone opsone")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertIn("4 name(s) matched no host", result.log)
        _, result = self.plan(answers, "mxone edgeone")
        self.assertEqual(result.outputs["apply_hosts"], "")
        _, result = self.plan(answers, "alpha bravo mxone")
        self.assertEqual(result.outputs["apply_hosts"], "1 2")
        self.assertTrue(all(1 <= int(number) <= len(answers) for number in result.outputs["apply_hosts"].split()))

    def test_a_host_is_named_by_what_its_own_answer_says_and_not_by_its_place_in_the_list(self) -> None:
        swapped = {HOST_ONE: (0, with_playbook(CLEAN, "bravo"), ""), HOST_TWO: (0, with_playbook(CLEAN, "alpha"), "")}
        _, result = self.plan(swapped, "alpha")
        self.assertEqual(result.outputs["apply_hosts"], "2")
        self.assertEqual(result.outputs["clean_hosts"], "alpha bravo")

    def test_a_failed_host_is_never_applied_even_when_it_is_named(self) -> None:
        answers = mixed_answers()
        answers[HOST_TWO] = (20, with_playbook(real_refusal("refused", 20, "check", "not-on-main"), "bravo"), "")
        _, result = self.plan(answers, "alpha bravo", SKIP_FAILED_HOSTS="true")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "1")
        self.assertEqual(result.outputs["clean_hosts"], "alpha delta")
        self.assertEqual(result.outputs["unnamed_changing_hosts"], "charlie")

    def test_the_names_and_the_hosts_never_reach_the_log_or_the_summary_as_addresses(self) -> None:
        _, result = self.plan(mixed_answers(), "alpha")
        for text in (result.log, result.summary):
            self.assertNotIn("deploy@", text)
            self.assertNotIn("host-one", text)
        self.assertNotIn("deploy@", result.outputs["clean_hosts"])

    def test_every_host_clean_still_gives_no_changes_whatever_is_named(self) -> None:
        answers = {HOST_ONE: (0, with_playbook(CLEAN, "alpha"), ""), HOST_TWO: (0, with_playbook(CLEAN, "bravo"), "")}
        _, result = self.plan(answers, "alpha")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "false")
        self.assertEqual(result.outputs["clean_hosts"], "alpha bravo")

    def test_a_playbook_that_is_no_host_name_names_no_host(self) -> None:
        answers = {
            HOST_ONE: (0, CLEAN.replace("host.yml", "Not_A_Name.yml"), ""),
            HOST_TWO: (0, CLEAN.replace("ansible/playbooks/host.yml", "x" * 40), ""),
        }
        _, result = self.plan(answers, "alpha")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["clean_hosts"], "")
        self.assertEqual(result.outputs["apply_hosts"], "")

    def test_the_file_of_rows_holds_no_address(self) -> None:
        sandbox, _ = self.plan(mixed_answers(), "alpha")
        rows = (sandbox.temp / "ansible-plan" / "selection.txt").read_text()
        self.assertEqual(rows.splitlines(), ["1 clean ansible/playbooks/alpha.yml", "2 clean ansible/playbooks/bravo.yml",
                                             "3 changes ansible/playbooks/charlie.yml", "4 clean ansible/playbooks/delta.yml"])


class OnlyHostsValidateTests(unittest.TestCase):
    def validate(self, **changes: str) -> Result:
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**changes))

    def test_no_list_and_a_list_of_names_pass(self) -> None:
        for only in ("", "alpha", "alpha bravo", "a" * 32, " ".join(f"h{n}" for n in range(64))):
            with self.subTest(only=only[:20]):
                self.assertEqual(self.validate(ONLY_HOSTS=only).code, 0)

    def test_a_list_that_is_not_names_is_refused_before_any_host_is_asked(self) -> None:
        for only in ("Alpha", "deploy@host-one", "a/b", "*", "a" * 33, "alpha\nbravo", " ".join(f"h{n}" for n in range(65)), "$(id)", "-a"):
            with self.subTest(only=only[:20]):
                result = self.validate(ONLY_HOSTS=only)
                self.assertNotEqual(result.code, 0)
                self.assertIn("only-hosts must be", result.log)

    def test_a_list_is_refused_for_the_drift_check(self) -> None:
        result = self.validate(ONLY_HOSTS="alpha", FAIL_ON_CHANGES="true")
        self.assertNotEqual(result.code, 0)
        self.assertIn("fail-on-changes", result.log)
        self.assertEqual(self.validate(ONLY_HOSTS="", FAIL_ON_CHANGES="true").code, 0)

    def test_the_rule_of_a_name_is_one_in_the_discover_job_and_in_the_script(self) -> None:
        discover = find_step("discover", "context")["run"]
        found = re.search(r"only_host_re='([^']+)'", discover)
        assert found is not None
        script = (ACTION.parent / "host_select.py").read_text()
        self.assertIn(f'NAME = re.compile(r"{found.group(1)}")', script)


def apply_guard_env(**changes: str) -> dict[str, str]:
    values = {
        "EVENT_NAME": "push",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "IS_FORK": "false",
        "SHA": SHA,
        "PLANNED_SHA": SHA,
        "HAS_CHANGES": "true",
        "PLANNED_DIGEST": digest([HOST_ONE, HOST_TWO]),
        "PLANNED_APPLY_HOSTS": "1 2",
        "SKIP_FAILED_HOSTS": "false",
        "ONLY_HOSTS": "",
        "HOSTS": f"{HOST_ONE}\n{HOST_TWO}\n",
        "ENVIRONMENT": "production",
        "DRY_RUN": "false",
        "PLANNED_PUSH_DIGEST": "",
        "PUSH_HOSTS": "",
        "PUSH_PLAYBOOK": "",
        "PUSH_REPO_PRIVATE": "false",
        "PLANNED_JUMP2_DIGEST": "",
        "JUMP2_HOSTS": "",
    }
    values.update(changes)
    if "PLANNED_APPLY_HOSTS" not in changes:
        # Unless a test names the planned hosts, the plan covered every host of the list.
        count = len([line for line in values["HOSTS"].splitlines() if line])
        values["PLANNED_APPLY_HOSTS"] = " ".join(str(number) for number in range(1, count + 1))
    return values


class ApplyGuardTests(unittest.TestCase):
    def guard(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("apply", "guard"), apply_guard_env(**changes))

    def test_the_planned_push_passes(self) -> None:
        result = self.guard()
        self.assertEqual(result.code, 0, result.log)

    def test_the_apply_refuses_in_a_pull_request_in_a_fork_and_in_a_dry_run(self) -> None:
        self.assertNotEqual(self.guard(EVENT_NAME="pull_request").code, 0)
        self.assertNotEqual(self.guard(REF="refs/pull/1/merge").code, 0)
        self.assertNotEqual(self.guard(IS_FORK="true").code, 0)
        self.assertNotEqual(self.guard(DRY_RUN="true").code, 0)

    def test_the_apply_refuses_without_an_environment(self) -> None:
        result = self.guard(ENVIRONMENT="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("no approval", result.log)

    def test_the_apply_refuses_a_plan_with_nothing_to_change(self) -> None:
        self.assertNotEqual(self.guard(HAS_CHANGES="false").code, 0)

    def test_the_apply_guard_refuses_only_the_literal_false_and_lets_every_other_value_through(self) -> None:
        # The contract of the merged workflow: `!= false`, so a missing or unreadable
        # output still reaches the approval and is never a silent skip. Several values,
        # so that a guard written as `= true` or `= 1` cannot pass for one of them.
        for value in ("true", "", "garbage", "True", "FALSE", "0", "no", "false "):
            with self.subTest(has_changes=value):
                result = self.guard(HAS_CHANGES=value)
                self.assertEqual(result.code, 0, result.log)

    def test_the_apply_refuses_a_commit_other_than_the_planned_one(self) -> None:
        result = self.guard(PLANNED_SHA=OTHER_SHA)
        self.assertNotEqual(result.code, 0)
        self.assertIn("differs", result.log)
        self.assertNotEqual(self.guard(PLANNED_SHA="").code, 0)

    def test_the_apply_refuses_hosts_that_were_not_planned(self) -> None:
        self.assertNotEqual(self.guard(HOSTS=f"{HOST_ONE}\ndeploy@host-three\n").code, 0)
        self.assertNotEqual(self.guard(PLANNED_DIGEST="").code, 0)

    def test_the_planned_commit_must_be_40_lowercase_hex_digits(self) -> None:
        # Uppercase of the right commit: the equality check also refuses it, so
        # the format check is the one that must name the refusal.
        result = self.guard(PLANNED_SHA=SHA.upper())
        self.assertNotEqual(result.code, 0)
        self.assertIn("lowercase hex", result.log)

    def test_the_planned_host_digest_must_be_64_lowercase_hex_digits(self) -> None:
        # Uppercase of the right digest: the equality check also refuses it, so
        # the format check is the one that must name the refusal.
        result = self.guard(PLANNED_DIGEST=digest([HOST_ONE, HOST_TWO]).upper())
        self.assertNotEqual(result.code, 0)
        self.assertIn("digest is missing", result.log)

    def test_the_guard_publishes_the_validated_host_numbers_for_the_apply_step(self) -> None:
        result = self.guard()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["apply_hosts"], "1 2")

    def test_a_partial_list_is_accepted_only_when_skip_failed_hosts_is_true(self) -> None:
        accepted = self.guard(PLANNED_APPLY_HOSTS="2", SKIP_FAILED_HOSTS="true")
        self.assertEqual(accepted.code, 0, accepted.log)
        self.assertEqual(accepted.outputs["apply_hosts"], "2")
        self.assertEqual(self.guard(PLANNED_APPLY_HOSTS="1", SKIP_FAILED_HOSTS="true").outputs["apply_hosts"], "1")

    def test_partial_list_refused_when_skip_failed_hosts_is_false(self) -> None:
        # The safety-class control: a plan that was not opted in can never produce a partial apply.
        for listed in ("1", "2"):
            with self.subTest(listed=listed):
                result = self.guard(PLANNED_APPLY_HOSTS=listed, SKIP_FAILED_HOSTS="false")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("skip-failed-hosts is not true", result.log)
                self.assertNotIn("apply_hosts", result.outputs)

    def test_the_full_list_passes_with_skip_failed_hosts_either_way(self) -> None:
        for skip in ("true", "false"):
            with self.subTest(skip=skip):
                result = self.guard(PLANNED_APPLY_HOSTS="1 2", SKIP_FAILED_HOSTS=skip)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["apply_hosts"], "1 2")

    def test_a_list_that_is_empty_not_numbers_not_ascending_repeated_or_out_of_range_is_refused(self) -> None:
        bad = {
            "empty": "",
            "a name": "deploy@host-one",
            "a word": "all",
            "a glob": "*",
            "descending": "2 1",
            "a repeat": "1 1",
            "a repeat after another": "1 2 2",
            "beyond the end": "1 3",
            "only beyond the end": "3",
            "zero": "0 1",
            "a leading zero": "01",
            "two spaces": "1  2",
            "a leading space": " 1",
            "a trailing space": "1 ",
            "a newline": "1\n2",
            "a comma": "1,2",
            "a sign": "+1",
            "a huge number": "1 99999999999999999999",
        }
        for name, listed in bad.items():
            with self.subTest(name):
                result = self.guard(PLANNED_APPLY_HOSTS=listed, SKIP_FAILED_HOSTS="true")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertNotIn("apply_hosts", result.outputs)

    def test_skip_failed_hosts_must_be_true_or_false(self) -> None:
        for value in ("", "yes", "True"):
            with self.subTest(value=value):
                self.assertNotEqual(self.guard(SKIP_FAILED_HOSTS=value).code, 0)

    def test_the_host_digest_still_binds_the_host_list_when_a_partial_list_is_given(self) -> None:
        # The numbers mean the hosts of the planned list. A list of other hosts, or the
        # same hosts in another order, has another digest and is refused before any number is read.
        for hosts in (f"{HOST_ONE}\ndeploy@host-three\n", f"{HOST_TWO}\n{HOST_ONE}\n", f"{HOST_ONE}\n"):
            with self.subTest(hosts=hosts):
                result = self.guard(HOSTS=hosts, PLANNED_APPLY_HOSTS="1", SKIP_FAILED_HOSTS="true")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("not the hosts that were planned", result.log)

    def test_a_number_beyond_the_end_is_judged_against_the_hosts_of_this_run(self) -> None:
        three = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        listed = "".join(f"{h}\n" for h in three)
        accepted = self.guard(HOSTS=listed, PLANNED_DIGEST=digest(three), PLANNED_APPLY_HOSTS="1 3", SKIP_FAILED_HOSTS="true")
        self.assertEqual(accepted.code, 0, accepted.log)
        self.assertEqual(accepted.outputs["apply_hosts"], "1 3")
        refused = self.guard(HOSTS=listed, PLANNED_DIGEST=digest(three), PLANNED_APPLY_HOSTS="1 4", SKIP_FAILED_HOSTS="true")
        self.assertNotEqual(refused.code, 0, refused.log)


class ApplyTriggerEventTests(unittest.TestCase):
    """The apply job, like the plan job, takes a schedule or a manual run only on the default branch."""

    def guard(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("apply", "guard"), apply_guard_env(**changes))

    def test_a_schedule_and_a_manual_run_on_the_default_branch_pass(self) -> None:
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                result = self.guard(EVENT_NAME=event)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["apply_hosts"], "1 2")

    def test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused(self) -> None:
        cases = {
            "a branch": {"REF": "refs/heads/feature"},
            "a tag": {"REF": "refs/tags/v1.0.0"},
            "a tag named for the default branch": {"REF": "refs/tags/main"},
            "a fork": {"IS_FORK": "true"},
            "an event that says nothing of forks": {"IS_FORK": ""},
            "a payload with no default branch": {"DEFAULT_BRANCH": "", "REF": "refs/heads/"},
        }
        for event in ("schedule", "workflow_dispatch"):
            for label, changes in cases.items():
                with self.subTest(event=event, case=label):
                    result = self.guard(EVENT_NAME=event, **changes)
                    self.assertNotEqual(result.code, 0)
                    self.assertNotIn("apply_hosts", result.outputs)

    def test_every_event_but_the_three_is_refused_even_on_the_default_branch(self) -> None:
        for event in ("pull_request", "pull_request_target", "merge_group", "repository_dispatch", "workflow_run", ""):
            with self.subTest(event=event):
                result = self.guard(EVENT_NAME=event)
                self.assertNotEqual(result.code, 0)
                self.assertIn("only for a push", result.log)


class OnlyHostsApplyGuardTests(unittest.TestCase):
    """With only-hosts the plan may name fewer hosts than the list holds; every other rule of the list stands."""

    def guard(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("apply", "guard"), apply_guard_env(**changes))

    def test_a_partial_list_passes_when_only_hosts_is_set_and_is_refused_when_it_is_not(self) -> None:
        accepted = self.guard(PLANNED_APPLY_HOSTS="2", ONLY_HOSTS="bravo")
        self.assertEqual(accepted.code, 0, accepted.log)
        self.assertEqual(accepted.outputs["apply_hosts"], "2")
        refused = self.guard(PLANNED_APPLY_HOSTS="2", ONLY_HOSTS="")
        self.assertNotEqual(refused.code, 0, refused.log)
        self.assertIn("skip-failed-hosts is not true", refused.log)

    def test_a_list_that_names_a_place_outside_the_host_list_is_refused_with_only_hosts_set(self) -> None:
        # The names pick among the planned hosts only: a number past the end of the list of this run is
        # no host, however the plan came by it.
        bad = {
            "beyond the end": "1 3",
            "only beyond the end": "3",
            "a huge number": "1 99999999999999999999",
            "descending": "2 1",
            "a repeat": "1 1",
            "empty": "",
            "a name": "alpha",
            "a glob": "*",
            "a newline": "1\n2",
        }
        for label, listed in bad.items():
            with self.subTest(case=label):
                result = self.guard(PLANNED_APPLY_HOSTS=listed, ONLY_HOSTS="alpha")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertNotIn("apply_hosts", result.outputs)

    def test_the_host_digest_still_binds_the_host_list_with_only_hosts_set(self) -> None:
        for hosts in (f"{HOST_ONE}\ndeploy@host-three\n", f"{HOST_TWO}\n{HOST_ONE}\n", f"{HOST_ONE}\n"):
            with self.subTest(hosts=hosts):
                result = self.guard(HOSTS=hosts, PLANNED_APPLY_HOSTS="1", ONLY_HOSTS="alpha")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("not the hosts that were planned", result.log)


def apply_env(**changes: str) -> dict[str, str]:
    values = {
        "HOSTS": f"{HOST_ONE}\n{HOST_TWO}\n",
        "SHA": SHA,
        "HOST_TIMEOUT_MINUTES": "65",
        "SSH_KEY": "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789",
        "HOST_KEYS": "",
        "KNOWN_HOSTS": "host-one ssh-ed25519 PUBLIC",
        "JUMP_HOST": "",
        "JUMP_KEY": "",
        "JUMP2_HOST": "",
        "JUMP2_KEY": "",
        "JUMP2_HOSTS": "",
        "PUSH_HOSTS": "",
        "PUSH_PLAYBOOK": "",
        "PUSH_DELIVERY": "",
        "PUSH_DELIVERY_NAME": "",
        "CONTINUE_PAST_FAILED_APPLY": "false",
        "FAILED_TASKS": "",
        "ONLY_HOSTS": "",
        "APPLY_NAMES": "alpha bravo charlie",
        "ROLES_DIR": "ansible/roles",
    }
    values.update(changes)
    if "APPLY_HOSTS" not in changes:
        # Unless a test names the hosts to apply, every host of the list is applied, as the guard publishes it.
        count = len([line for line in values["HOSTS"].splitlines() if line])
        values["APPLY_HOSTS"] = " ".join(str(number) for number in range(1, count + 1))
    return values


APPLIED = summary_line("applied", 10, "apply", "@SHA@", 2)
UNCHANGED = summary_line("unchanged", 0, "apply", "@SHA@", 0)


def shared_actions_workspace(sandbox: Sandbox) -> dict[str, str]:
    """A workspace whose `.gw` is this repository, as the apply job's checkout of the shared actions makes it."""
    workspace = sandbox.dir / "apply-workspace"
    workspace.mkdir(exist_ok=True)
    if not (workspace / ".gw").exists():
        (workspace / ".gw").symlink_to(REPO)
    return {"GITHUB_WORKSPACE": str(workspace)}


FAILED_TASK_ERROR = (
    "PLAY [all]\n"
    "TASK [Gather the facts] ****\n"
    "ok: [host-one]\n"
    "TASK [Install the package] ****\n"
    'fatal: [host-one]: FAILED! => {"msg": "output-that-must-not-reach-the-log"}\n'
)
PLAYBOOK_FAILED = summary_line("failed", 30, "apply", "@SHA@", "-", "playbook-failed")
WRAPPER_TASK = "../roles/control_plane : Show the last lines the deploy wrapper printed, with anything secret-shaped withheld"
WRAPPER_ERROR = (
    "PLAY [all]\n"
    "TASK [Gather the facts] ****\n"
    "ok: [host-one]\n"
    f"TASK [{WRAPPER_TASK}] ****\n"
    "ok: [host-one] => \n"
    "    msg:\n"
    "    - wrapper line one\n"
    "    - \x1b[31mwrapper line two\x1b[0m\n"
    " ::add-mask::abc\n"
    "TASK [Install the package] ****\n"
    'fatal: [host-one]: FAILED! => {"msg": "output-that-must-not-reach-the-log"}\n'
)


class AppliedHostsOutputTests(unittest.TestCase):
    """The apply step names, for the workflow's caller, the hosts whose apply and second run both passed."""

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**changes), shared_actions_workspace(sandbox))

    def settled(self, sandbox: Sandbox, name: str, apply_rc: int = 10, first: str = APPLIED) -> None:
        sandbox.host(name, apply_rc, with_playbook(first, self.names[name]), second=(0, with_playbook(UNCHANGED, self.names[name]), ""))

    names = {HOST_ONE: "alpha", HOST_TWO: "bravo", "deploy@host-three": "charlie"}

    def test_every_host_that_passed_both_runs_is_named_by_its_playbook(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        self.settled(sandbox, HOST_TWO, 0, UNCHANGED)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "alpha bravo")

    def test_a_host_the_guard_did_not_list_is_not_asked_and_not_named(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox, APPLY_HOSTS="2")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "bravo")
        self.assertEqual(sandbox.calls(HOST_ONE), 0)

    def test_a_host_whose_apply_failed_is_not_named_and_the_others_still_are_when_the_step_goes_on(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, with_playbook(PLAYBOOK_FAILED, "alpha"), FAILED_TASK_ERROR)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "bravo")

    def test_a_host_whose_second_run_changed_something_is_not_named(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, with_playbook(APPLIED, "alpha"), second=(10, with_playbook(APPLIED, "alpha"), ""))
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "bravo")

    def test_a_host_after_the_first_failure_is_not_asked_and_not_named_when_the_step_stops(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, with_playbook(PLAYBOOK_FAILED, "alpha"), FAILED_TASK_ERROR)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "")
        self.assertEqual(sandbox.calls(HOST_TWO), 0)

    def test_the_names_are_written_before_the_step_can_end_red(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        sandbox.host(HOST_TWO, 30, with_playbook(PLAYBOOK_FAILED, "bravo"), FAILED_TASK_ERROR)
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "alpha")

    def test_no_address_reaches_the_output_the_log_or_the_summary_as_a_name(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox)
        self.assertNotIn("deploy@", result.outputs["applied_hosts"])
        self.assertNotIn("host-one", result.outputs["applied_hosts"])

    def test_a_playbook_that_is_no_host_name_names_no_host(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED.replace("host.yml", "Not_A_Name.yml"), second=(0, UNCHANGED.replace("host.yml", "Not_A_Name.yml"), ""))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "")

    def test_a_name_that_two_applied_hosts_share_is_named_for_neither(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, with_playbook(APPLIED, "alpha"), second=(0, with_playbook(UNCHANGED, "alpha"), ""))
        sandbox.host(HOST_TWO, 10, with_playbook(APPLIED, "alpha"), second=(0, with_playbook(UNCHANGED, "alpha"), ""))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["applied_hosts"], "")

    def test_a_name_the_plan_did_not_choose_is_named_for_no_host_whichever_of_two_sharing_it_passed(self) -> None:
        # Host 1 plans clean and host 3 would change, both answer alpha: the plan drops the shared name from
        # the names it applies, so no mix of passes and failures may bring it back.
        mixes = {
            "the clean one passes and the changing one fails": (0, 30),
            "both pass": (0, 0),
            "both fail": (30, 30),
            "the clean one fails and the changing one passes": (30, 0),
        }
        for label, (clean_rc, changing_rc) in mixes.items():
            with self.subTest(mix=label):
                sandbox = Sandbox(self)
                for host, rc in ((HOST_ONE, clean_rc), (HOST_TWO, changing_rc)):
                    if rc == 30:
                        sandbox.host(host, 30, with_playbook(PLAYBOOK_FAILED, "alpha"), FAILED_TASK_ERROR)
                    else:
                        sandbox.host(host, 10, with_playbook(APPLIED, "alpha"), second=(0, with_playbook(UNCHANGED, "alpha"), ""))
                result = self.apply(sandbox, APPLY_NAMES="", CONTINUE_PAST_FAILED_APPLY="true")
                self.assertEqual(result.outputs["applied_hosts"], "")

    def test_a_host_that_passed_is_named_only_when_the_plan_chose_its_name(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox, APPLY_NAMES="bravo")
        self.assertEqual(result.outputs["applied_hosts"], "bravo")

    def test_a_host_the_apply_set_left_out_says_so_in_the_summary_when_only_hosts_is_set(self) -> None:
        sandbox = Sandbox(self)
        self.settled(sandbox, HOST_ONE)
        self.settled(sandbox, HOST_TWO)
        result = self.apply(sandbox, APPLY_HOSTS="2", ONLY_HOSTS="bravo")
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 1: skipped, it is not in the apply set (its plan failed, or only-hosts left it out).", result.summary)
        self.assertIn("1 host(s) were not applied: their plan failed, or only-hosts left them out.", result.log)

    def test_the_apply_step_has_the_id_the_job_output_reads(self) -> None:
        self.assertEqual(find_step_named("apply", "Apply on each host")["id"], "apply")
        self.assertEqual(JOBS["apply"]["outputs"]["applied_hosts"], "${{ steps.apply.outputs.applied_hosts }}")


class ApplyTests(unittest.TestCase):
    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**changes), shared_actions_workspace(sandbox))

    def test_a_playbook_failed_apply_names_the_playbook_and_the_failed_task(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED.replace("host.yml", "stub.yml"), FAILED_TASK_ERROR)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("Host 1, apply: verdict failed, reason playbook-failed, exit 30, task Install the package; playbook=ansible/playbooks/stub.yml.", result.log)
        self.assertNotIn("Gather the facts", result.log + result.summary)
        self.assertNotIn("output-that-must-not-reach-the-log", result.log + result.summary)
        self.assertNotIn("fatal", result.log + result.summary)

    def test_a_failed_host_prints_the_named_wrapper_block_from_its_standard_error(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED.replace("host.yml", "stub.yml"), WRAPPER_ERROR)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::group::The deploy wrapper's last lines, host 1\n", result.log)
        self.assertIn("- wrapper line one\n", result.log)
        self.assertIn("- wrapper line two\n", result.log)
        self.assertIn("?::add-mask::abc\n", result.log)
        self.assertNotIn("\x1b", result.log)
        self.assertNotIn("output-that-must-not-reach-the-log", result.log + result.summary)
        self.assertNotIn("Gather the facts", result.log + result.summary)

    def test_a_secret_hit_anywhere_in_the_file_prints_no_wrapper_block(self) -> None:
        sandbox = Sandbox(self)
        banner = "TASK [" + WRAPPER_TASK + "] " + "*" * 20 + "\n"
        spoof = "TASK [Read the file] ****\n" + banner + "password=hunter2hunter2\n"
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, WRAPPER_ERROR + spoof)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertIn("scan-hits=credential-assignment", result.log)
        self.assertNotIn("::group::The deploy wrapper's last lines", result.log)
        self.assertNotIn("wrapper line one", result.log)
        self.assertNotIn("hunter2", result.log + result.summary)

    def test_the_second_run_that_fails_names_its_task_too(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(30, PLAYBOOK_FAILED, FAILED_TASK_ERROR))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("Host 1, the second run, which must change nothing: verdict failed, reason playbook-failed, exit 30, task Install the package; playbook=ansible/playbooks/host.yml.", result.log)

    def test_a_credential_looking_line_in_the_output_withholds_the_task_and_prints_no_text(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR + "password=hunter2hunter2\n")
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("exit 30; scan-hits=credential-assignment; playbook=ansible/playbooks/host.yml.", result.log)
        self.assertNotIn("task", result.log.replace("Host 1, apply", ""))
        self.assertNotIn("hunter2", result.log + result.summary)
        self.assertNotIn("Install the package", result.log + result.summary)

    def test_a_line_that_quotes_the_apply_key_withholds_the_task(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR + "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789\n")
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertIn("scan-hits=ci-key-material; playbook=ansible/playbooks/host.yml.", result.log)
        self.assertNotIn("Install the package", result.log)

    def test_the_raw_output_is_never_printed_uploaded_or_kept(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        work = sandbox.temp / "ansible-apply"
        self.assertFalse((work / "host.err").exists())
        self.assertEqual(list(work.iterdir()), [])
        self.assertEqual(list(sandbox.temp.rglob("*.err")), [])
        for text in ("Gather the facts", "ok: [host-one]", "PLAY [all]", "output-that-must-not-reach-the-log"):
            self.assertNotIn(text, result.log + result.summary + sandbox.output.read_text())

    def test_a_summary_line_that_is_not_playbook_failed_adds_no_task(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "rollback"), FAILED_TASK_ERROR)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("reason rollback, exit 20.", result.log)
        self.assertNotIn("task", result.log)
        self.assertNotIn("playbook=", result.log)

    def test_the_host_and_jump_names_are_replaced_in_the_task_and_the_line_is_held_to_plain_characters(self) -> None:
        sandbox = Sandbox(self)
        error = "TASK [Copy to host-one via gateway.example $(id) \x1b[31m] ****\nfatal: [host-one]: FAILED!\n"
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, error)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n", JUMP_HOST="hop@gateway.example", JUMP_KEY="FAKE_JUMP_KEY_BODY_LINE_ONE_0123456789")
        self.assertNotIn("host-one", result.log)
        self.assertNotIn("gateway.example", result.log)
        self.assertIn("task Copy to a host name via a host name ?(id) ?", result.log)
        self.assertNotIn("$(id)", result.log)
        self.assertNotIn("\x1b", result.log)

    def test_a_missing_script_leaves_the_failure_as_it_was_with_only_the_playbook_added(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR)
        workspace = sandbox.dir / "report-only-workspace"
        (workspace / ".gw/.github/actions/ssh-check-hosts").mkdir(parents=True)
        shutil.copy(ACTION.parent / "host_fanout.py", workspace / ".gw/.github/actions/ssh-check-hosts/host_fanout.py")
        result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(HOSTS=f"{HOST_ONE}\n"), {"GITHUB_WORKSPACE": str(workspace)})
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("exit 30; playbook=ansible/playbooks/host.yml.", result.log)
        self.assertNotIn("Install the package", result.log)

    def test_the_shared_actions_are_taken_at_the_commit_the_plan_resolved_and_only_when_it_is_one(self) -> None:
        step = find_step_named("apply", "Take the commit of the shared actions")
        cases = {"a full commit": (SHA, True), "empty": ("", False), "short": ("abc1234", False), "upper case": (SHA.upper(), False), "a branch": ("main", False)}
        for name, (value, accepted) in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                result = sandbox.run(step, {"PLANNED_SHARED_SHA": value}, {"GITHUB_WORKSPACE": str(sandbox.dir / "empty-workspace")})
                self.assertEqual(result.code == 0, accepted, result.log)
                self.assertEqual(result.outputs.get("sha"), value if accepted else None)
        sandbox = Sandbox(self)
        taken = sandbox.dir / "taken"
        (taken / ".gw").mkdir(parents=True)
        result = sandbox.run(step, {"PLANNED_SHARED_SHA": SHA}, {"GITHUB_WORKSPACE": str(taken)})
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(".gw already exists", result.log)

    def test_apply_then_a_clean_second_run_succeeds_on_every_host(self) -> None:
        sandbox = Sandbox(self)
        for dest in (HOST_ONE, HOST_TWO):
            sandbox.host(dest, 10, APPLIED, "playbook output\n", second=(0, UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 2)
        self.assertEqual(sandbox.calls(HOST_TWO), 2)
        self.assertNotIn("playbook output", result.log + result.summary)
        self.assertNotIn(HOST_ONE, result.log + result.summary)
        self.assertFalse((sandbox.temp / "ansible-apply" / "id.pub").exists())
        self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_every_planned_host_is_applied_and_checked_again_when_the_call_reads_its_standard_input(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, HOSTS="".join(f"{h}\n" for h in hosts))
        self.assertEqual(result.code, 0, result.log)
        for dest in hosts:
            self.assertEqual(sandbox.calls(dest), 2, dest)
        self.assertIn("Applied commit", result.log)
        self.assertIn("on 3 host(s)", result.log)

    def test_a_host_the_guard_did_not_list_is_not_asked_at_all_and_the_summary_says_why(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        result = self.apply(sandbox, APPLY_HOSTS="1")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 2)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(all(call.endswith(f"-- {HOST_ONE} {SHA}") for call in calls), calls)
        self.assertIn("Host 2: skipped, its plan failed.", result.summary)
        self.assertIn("Host 1: applied, then a second run that changed nothing.", result.summary)
        self.assertIn("Applied commit", result.log)
        self.assertIn("on 1 host(s)", result.log)
        self.assertIn("1 host(s) were skipped because their plan failed", result.log)
        self.assertNotIn(HOST_TWO, result.log + result.summary)

    def test_the_first_host_may_be_the_one_skipped(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, APPLY_HOSTS="2")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 0)
        self.assertEqual(sandbox.calls(HOST_TWO), 2)
        self.assertIn("Host 1: skipped, its plan failed.", result.summary)

    def test_the_middle_host_of_three_may_be_skipped_and_the_ones_around_it_are_applied_in_order(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, HOSTS="".join(f"{h}\n" for h in hosts), APPLY_HOSTS="1 3")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(h) for h in hosts], [2, 0, 2])
        order = [call.split(" ")[-2] for call in sandbox.ssh_log()]
        self.assertEqual(order, [HOST_ONE, HOST_ONE, "deploy@host-three", "deploy@host-three"])

    def test_the_apply_refuses_when_the_guard_listed_no_host(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, APPLY_HOSTS="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("no host to apply", result.log)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_a_host_that_needs_a_second_change_fails_the_job(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(10, APPLIED, ""))
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("second run", result.log)

    def test_a_first_or_second_run_that_counts_a_change_while_saying_unchanged_fails_the_job(self) -> None:
        cases = {
            "the first run says unchanged and counts one change": (0, summary_line("unchanged", 0, "apply", "@SHA@", 1), None),
            "the second run says unchanged and counts one change": (10, APPLIED, (0, summary_line("unchanged", 0, "apply", "@SHA@", 1), "")),
            "the second run exits 11": (10, APPLIED, (11, summary_line("would-change", 11, "apply", "@SHA@", 2), "")),
            "the second run exits 10": (10, APPLIED, (10, APPLIED, "")),
        }
        for name, (code, out, second) in cases.items():
            with self.subTest(name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, code, out, second=second)
                result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertNotIn("Applied commit", result.log)

    def test_the_first_failure_stops_the_run_before_the_next_host(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)

    def test_the_continue_input_is_declared_boolean_and_off_by_default(self) -> None:
        declared = DOC[True]["workflow_call"]["inputs"]["continue-past-failed-apply"]
        self.assertEqual(declared["type"], "boolean")
        self.assertIs(declared["required"], False)
        self.assertIs(declared["default"], False)

    def test_the_continue_input_must_be_true_or_false(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="yes")
        self.assertNotEqual(result.code, 0)
        self.assertIn("continue-past-failed-apply must be true or false", result.log)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_with_the_input_on_every_host_that_passes_is_applied_as_before(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, HOSTS="".join(f"{h}\n" for h in hosts), CONTINUE_PAST_FAILED_APPLY="true")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(h) for h in hosts], [2, 2, 2])
        self.assertIn("Applied commit", result.log)
        self.assertIn("on 3 host(s)", result.log)
        self.assertNotIn("FAILED", result.summary)

    def test_with_the_input_on_a_failed_apply_goes_on_to_the_remaining_hosts_names_the_failed_host_and_ends_red(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        for dest in hosts[1:]:
            sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, HOSTS="".join(f"{h}\n" for h in hosts), CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(h) for h in hosts], [1, 2, 2])
        self.assertIn("::error::Host 1, apply: verdict failed, reason playbook-failed, exit 30", result.log)
        self.assertIn("1 host(s) failed their apply: 1.", result.log)
        self.assertIn("Host 1: FAILED, apply: verdict failed, reason playbook-failed, exit 30", result.summary)
        self.assertIn("Host 2: applied, then a second run that changed nothing.", result.summary)
        self.assertIn("Host 3: applied, then a second run that changed nothing.", result.summary)
        self.assertIn("Commit " + SHA + " applied on 2 of 3 host(s).", result.log)
        self.assertNotIn("Applied commit", result.log)
        self.assertNotIn(HOST_ONE, result.log + result.summary)

    def test_with_the_input_off_a_failed_apply_still_stops_before_the_next_host(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="false")
        self.assertNotEqual(result.code, 0)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)
        self.assertNotIn("FAILED", result.summary)

    def test_with_the_input_on_every_kind_of_host_failure_is_recorded_and_the_next_host_is_asked(self) -> None:
        cases = {
            "a lost connection": (255, "", None),
            "an answer that is not the summary line": (0, "nothing\n", None),
            "an answer for another commit": (10, summary_line("applied", 10, "apply", OTHER_SHA, 2), None),
            "a refusal": (20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"), None),
            "a second run that changed something": (10, APPLIED, (10, APPLIED, "")),
        }
        for name, (code, out, second) in cases.items():
            with self.subTest(name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, code, out, second=second)
                sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
                result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertEqual(sandbox.calls(HOST_TWO), 2, result.log)
                self.assertIn("Host 1: FAILED, ", result.summary)
                self.assertIn("Host 2: applied, then a second run that changed nothing.", result.summary)
                self.assertIn("1 host(s) failed their apply: 1.", result.log)

    def test_with_the_input_on_two_failed_hosts_are_both_named(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        sandbox.host("deploy@host-three", 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, HOSTS="".join(f"{h}\n" for h in hosts), CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("2 host(s) failed their apply: 1, 2.", result.log)
        self.assertIn("Host 1: FAILED, ", result.summary)
        self.assertIn("Host 2: FAILED, ", result.summary)
        self.assertEqual(sandbox.calls("deploy@host-three"), 2)

    def test_with_the_input_on_a_host_whose_plan_failed_is_still_never_asked(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host("deploy@host-three", 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        result = self.apply(
            sandbox, HOSTS="".join(f"{h}\n" for h in hosts), APPLY_HOSTS="1 3", CONTINUE_PAST_FAILED_APPLY="true"
        )
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(h) for h in hosts], [2, 0, 1])
        self.assertIn("Host 2: skipped, its plan failed.", result.summary)
        self.assertIn("Host 3: FAILED, ", result.summary)

    def test_with_the_input_on_the_host_output_and_the_key_stay_out_of_the_log(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"), err="TASK [boom]\nfatal: leak\n")
        sandbox.host(HOST_TWO, 10, APPLIED, "playbook output\n", second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="true")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertNotIn("leak", result.log + result.summary)
        self.assertNotIn("playbook output", result.log + result.summary)
        self.assertNotIn("FAKE_PRIVATE_KEY_BODY_LINE_ONE", result.log + result.summary)
        self.assertFalse((sandbox.temp / "ansible-apply" / "id.pub").exists())
        self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_an_answer_for_another_mode_or_commit_is_refused(self) -> None:
        for answer in (summary_line("applied", 10, "check", "@SHA@", 2), summary_line("applied", 10, "apply", OTHER_SHA, 2), "nothing\n"):
            sandbox = Sandbox(self)
            sandbox.host(HOST_ONE, 10, answer, second=(0, UNCHANGED, ""))
            self.assertNotEqual(self.apply(sandbox).code, 0, repr(answer))

    def test_a_host_that_already_ran_a_newer_commit_refuses_and_the_apply_fails_with_the_reason(self) -> None:
        # The host refuses a commit older than the one it last applied: the apply fails
        # at once, names the reason in the log, and asks no second run.
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("reason rollback", result.log)
        self.assertNotIn("Applied commit", result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 1)

    def test_a_rollback_refusal_names_the_planned_commit_and_the_hosts_last_applied_commit(self) -> None:
        # The line carries the host's floor: the failure names both commits, so the owner need not
        # read the host's journal to learn which newer commit the host already ran.
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "rollback", floor=f" floor={OTHER_SHA}"))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("reason rollback, exit 20.", result.log)
        self.assertIn(f"The planned commit is {SHA}.", result.log)
        self.assertIn(f"The host's last applied commit is {OTHER_SHA}.", result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 1)

    def test_a_rollback_refusal_with_no_floor_names_the_planned_commit_and_says_where_the_floor_is(self) -> None:
        # A host that has not been updated to send the floor behaves as before, and the
        # message still names the planned commit and where to read the other.
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "rollback"))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(f"The planned commit is {SHA}.", result.log)
        self.assertIn("The host's last applied commit is in the host's journal.", result.log)

    def test_a_malformed_floor_fails_closed_and_is_never_echoed(self) -> None:
        cases = {
            "too short": f" floor={OTHER_SHA[:39]}",
            "too long": f" floor={OTHER_SHA}b",
            "upper case": f" floor={OTHER_SHA.upper()}",
            "doubled": f" floor={OTHER_SHA} floor={OTHER_SHA}",
            "empty": " floor=",
            "text": " floor=$(id)",
        }
        for name, floor in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "rollback", floor=floor))
                result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("did not answer with one summary line", result.log)
                self.assertNotIn("The host's last applied commit is", result.log)
                self.assertEqual(sandbox.calls(HOST_ONE), 1)

    def test_a_floor_on_a_refusal_of_another_reason_is_accepted_and_not_named(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "not-on-main", floor=f" floor={OTHER_SHA}"))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("reason not-on-main, exit 20.", result.log)
        self.assertNotIn("The planned commit is", result.log)
        self.assertNotIn(OTHER_SHA, result.log)

    def test_a_real_refusal_line_with_no_count_fails_the_apply_with_its_reason_and_asks_no_second_run(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, real_refusal("refused", 20, "apply", "rollback"))
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("reason rollback", result.log)
        self.assertNotIn("Applied commit", result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 1)

    def test_an_applied_or_unchanged_line_that_counts_no_change_as_a_dash_fails_the_job(self) -> None:
        cases = {
            "the first run says applied with a dash count": (10, summary_line("applied", 10, "apply", "@SHA@", "-"), (0, UNCHANGED, "")),
            "the first run says unchanged with a dash count": (0, summary_line("unchanged", 0, "apply", "@SHA@", "-"), None),
            "the second run says unchanged with a dash count": (10, APPLIED, (0, summary_line("unchanged", 0, "apply", "@SHA@", "-"), "")),
        }
        for name, (code, out, second) in cases.items():
            with self.subTest(name):
                sandbox = Sandbox(self)
                sandbox.host(HOST_ONE, code, out, second=second)
                result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertNotIn("Applied commit", result.log)

    def test_a_dropped_connection_fails_the_job(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 255, "", "ssh: host-one unreachable\n")
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertNotIn("unreachable", result.log)

    def test_the_apply_key_secret_must_be_present(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        self.assertNotEqual(self.apply(sandbox, SSH_KEY="").code, 0)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_the_known_hosts_secret_must_be_present(self) -> None:
        # Same shape as test_the_apply_key_secret_must_be_present: a host that would
        # apply, a non-zero exit, no ssh call, and the refusal's own message. The
        # message is what proves the refusal ran, not only that the step failed.
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, KNOWN_HOSTS="")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("The ssh_known_hosts secret is empty.", result.log)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_the_apply_key_and_known_hosts_are_removed_on_every_way_out_a_refusal_included(self) -> None:
        cases = {
            "every host applied and clean": (0, (10, APPLIED, ""), (0, UNCHANGED, "")),
            "the first host refused": (1, (20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"), ""), None),
            "the first host was busy": (1, (21, summary_line("busy", 21, "apply", "@SHA@", 0), ""), None),
            "the connection was dropped": (1, (255, "", ""), None),
            "the answer was not a summary line": (1, (10, "nothing\n", ""), None),
            "the second run changed something": (1, (10, APPLIED, ""), (10, APPLIED, "")),
        }
        for name, (code, first, second) in cases.items():
            with self.subTest(case=name):
                sandbox = Sandbox(self)
                sandbox.stub("rm", RM_STUB)
                sandbox.host(HOST_ONE, first[0], first[1], first[2], second=second)
                sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
                result = self.apply(sandbox)
                self.assertEqual(result.code, code, result.log)
                log = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in log), ["host.err", "id.pub", "known_hosts"], log)
                self.assertTrue(all(line.startswith("-rw-------") for line in log), log)
                for leftover in ("id.pub", "known_hosts", "host.err"):
                    self.assertFalse((sandbox.temp / "ansible-apply" / leftover).exists(), name)


def gate_env(**changes: str) -> dict[str, str]:
    values = {
        "DISCOVER": "success",
        "DELIVERY": "false",
        "LINT": "success",
        "SHARD": "success",
        "PLAN": "skipped",
        "APPLY": "skipped",
        "HAS_CHANGES": "",
        "FAILED_HOSTS": "",
        "DRY_RUN": "false",
        "LINT_RUNS": "true",
        "SHARDS_RUN": "true",
        "RUN_SHARDS_ON_DELIVERY": "true",
    }
    values.update(changes)
    return values


PLAN_FAILED_TASK = (
    "PLAY [all]\n"
    "TASK [Gather the facts] ****\n"
    "ok: [host-two]\n"
    "TASK [Install the package] ****\n"
    'fatal: [host-two]: FAILED! => {"msg": "output-that-must-not-reach-the-log"}\n'
)
ADDRESS = ".".join(("10", "0", "0", "9"))
REPEAT_NOTE = "(repeat: the previous run failed on this task too)"


def task_record(hosts: dict[str, str]) -> str:
    return json.dumps({"version": 1, "hosts": hosts})


class RepeatFlagPlanTests(unittest.TestCase):
    """The plan step names the failed task, keeps the record and flags a host that fails on the same task again."""

    def plan(self, sandbox: Sandbox, previous: str | None, **changes: str) -> tuple[Result, Result]:
        values: dict[str, str] = {}
        if previous is not None:
            path = sandbox.dir / "previous.json"
            path.write_text(previous)
            values["PREVIOUS_TASK_RECORD"] = str(path)
        checked = sandbox.run(action_step("check"), check_env())
        self.assertEqual(checked.code, 0, checked.log)
        return checked, sandbox.run(action_step("report"), report_env(**{**values, **changes}))

    def failing(self, stderr: str = PLAN_FAILED_TASK) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), stderr)
        return sandbox

    def record(self, sandbox: Sandbox) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((sandbox.temp / "ssh-task-record" / "record.json").read_text())
        return loaded

    def test_the_same_task_as_the_previous_run_is_flagged_in_the_note_the_log_and_the_output(self) -> None:
        sandbox = self.failing()
        _, result = self.plan(sandbox, task_record({"host 2": "Install the package"}), SKIP_FAILED_HOSTS="true")
        self.assertEqual(result.code, 0, result.log)
        row = next(line for line in result.summary.splitlines() if line.startswith("| host 2 "))
        self.assertIn(f"task Install the package {REPEAT_NOTE}", row)
        self.assertIn(f"task Install the package {REPEAT_NOTE}; scan-hits=none", result.log)
        self.assertEqual(json.loads(result.outputs["failed_tasks"]), {"2": f"task Install the package {REPEAT_NOTE}"})

    def test_a_first_failure_is_named_and_not_flagged(self) -> None:
        for label, previous in (("no input", None), ("empty record", task_record({})), ("another task", task_record({"host 2": "Start the service"})), ("another host", task_record({"host 1": "Install the package"}))):
            with self.subTest(label):
                sandbox = self.failing()
                _, result = self.plan(sandbox, previous, SKIP_FAILED_HOSTS="true")
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(json.loads(result.outputs["failed_tasks"]), {"2": "task Install the package"})
                self.assertNotIn("repeat", result.summary + result.log)

    def test_a_previous_record_that_is_missing_or_unreadable_gives_no_flag_and_the_same_verdict(self) -> None:
        for label, previous in (("garbage", "not json"), ("wrong version", json.dumps({"version": 9, "hosts": {"host 2": "Install the package"}})), ("a secret-looking task", task_record({"host 2": "Install $(x)"}))):
            with self.subTest(label):
                sandbox = self.failing()
                _, result = self.plan(sandbox, previous, SKIP_FAILED_HOSTS="true")
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["failed_hosts"], "1")
                self.assertNotIn("repeat", result.summary + result.log)
        sandbox = self.failing()
        _, result = self.plan(sandbox, None, SKIP_FAILED_HOSTS="true", PREVIOUS_TASK_RECORD=str(sandbox.dir / "nowhere.json"))
        self.assertEqual(result.code, 0, result.log)
        self.assertNotIn("repeat", result.summary + result.log)

    def test_a_plan_that_fails_outright_still_flags_the_repeat_and_keeps_the_record(self) -> None:
        sandbox = self.failing()
        _, result = self.plan(sandbox, task_record({"host 2": "Install the package"}))
        self.assertNotEqual(result.code, 0)
        self.assertIn(f"task Install the package {REPEAT_NOTE}", result.summary)
        self.assertEqual(self.record(sandbox)["hosts"], {"host 2": "Install the package"})
        self.assertEqual(json.loads(result.outputs["failed_tasks"]), {"2": f"task Install the package {REPEAT_NOTE}"})

    def test_the_record_holds_the_host_label_and_the_task_name_and_nothing_else(self) -> None:
        sandbox = self.failing(PLAN_FAILED_TASK.replace("Install the package", "Install the package on deploy@host-two at " + ADDRESS + " for host-two"))
        _, result = self.plan(sandbox, None, SKIP_FAILED_HOSTS="true")
        text = (sandbox.temp / "ssh-task-record" / "record.json").read_text()
        self.assertEqual(list(self.record(sandbox)), ["hosts", "version"])
        self.assertEqual(list(self.record(sandbox)["hosts"]), ["host 2"])
        # The summary's shown diff is the existing, scanned view of the host's output; the record, the
        # output, the log and the note column are what the task record adds.
        row = next(line for line in result.summary.splitlines() if line.startswith("| host 2 "))
        for leaked in (HOST_TWO, "host-two", ADDRESS, "output-that-must-not-reach-the-log", "Gather the facts"):
            self.assertNotIn(leaked, text + result.outputs["failed_tasks"] + row + result.log)
        self.assertEqual([path.name for path in (sandbox.temp / "ssh-task-record").iterdir()], ["record.json"])

    def test_a_run_with_no_failed_host_leaves_an_empty_record_so_the_next_run_has_nothing_to_repeat(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        _, result = self.plan(sandbox, task_record({"host 2": "Install the package"}))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.record(sandbox), {"version": 1, "hosts": {}})
        self.assertEqual(result.outputs["failed_tasks"], "{}")

    def test_a_failed_host_with_no_task_in_its_output_is_not_recorded(self) -> None:
        sandbox = self.failing("fatal: a task failed\n")
        _, result = self.plan(sandbox, task_record({"host 2": "Install the package"}), SKIP_FAILED_HOSTS="true")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.record(sandbox)["hosts"], {})
        self.assertEqual(result.outputs["failed_tasks"], "{}")

    def test_a_withheld_host_names_no_task_and_is_not_recorded(self) -> None:
        sandbox = self.failing("TASK [Write password=hunter2hunter2 to the file] ****\nfatal: [host-two]: FAILED!\n")
        _, result = self.plan(sandbox, task_record({"host 2": "Write password=hunter2hunter2 to the file"}), SKIP_FAILED_HOSTS="true")
        self.assertEqual(self.record(sandbox)["hosts"], {})
        self.assertNotIn("hunter2", result.log + result.summary + result.outputs["failed_tasks"])

    def test_the_drift_check_without_the_inputs_is_unchanged_and_names_the_task_without_a_flag(self) -> None:
        sandbox = self.failing()
        _, result = self.plan(sandbox, None, FAIL_ON_CHANGES="true")
        self.assertNotEqual(result.code, 0)
        self.assertIn("task Install the package", result.summary)
        self.assertNotIn("repeat", result.summary)


class SkippedHostNoteTests(unittest.TestCase):
    """The apply summary's line for a host whose plan failed names the task the plan found."""

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**changes), shared_actions_workspace(sandbox))

    def one_applied(self) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
        return sandbox

    def test_the_skipped_line_names_the_task_the_plan_failed_on(self) -> None:
        sandbox = self.one_applied()
        result = self.apply(sandbox, APPLY_HOSTS="1", FAILED_TASKS=json.dumps({"2": "task Install the package"}))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 2: skipped, its plan failed, task Install the package.\n", result.summary)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)

    def test_the_skipped_line_carries_the_repeat_flag(self) -> None:
        result = self.apply(self.one_applied(), APPLY_HOSTS="1", FAILED_TASKS=json.dumps({"2": f"task Install the package {REPEAT_NOTE}"}))
        self.assertIn(f"Host 2: skipped, its plan failed, task Install the package {REPEAT_NOTE}.\n", result.summary)

    def test_a_host_the_plan_named_no_task_for_keeps_the_plain_line(self) -> None:
        for tasks in ("", "{}", '{"1": "task Other"}', "not json", "[1]", '{"2": 5}'):
            with self.subTest(tasks=tasks):
                result = self.apply(self.one_applied(), APPLY_HOSTS="1", FAILED_TASKS=tasks)
                self.assertEqual(result.code, 0, result.log)
                self.assertIn("Host 2: skipped, its plan failed.\n", result.summary)

    def test_a_host_name_in_the_plan_note_is_replaced_before_it_is_written(self) -> None:
        result = self.apply(self.one_applied(), APPLY_HOSTS="1", FAILED_TASKS=json.dumps({"2": "task Install on deploy@host-two and host-two"}))
        self.assertIn("task Install on a host name and a host name.", result.summary)
        self.assertNotIn("host-two", result.log + result.summary)

    def test_a_missing_script_leaves_the_plain_line_and_the_apply_goes_on(self) -> None:
        sandbox = self.one_applied()
        workspace = sandbox.dir / "bare-workspace"
        (workspace / ".gw/.github/actions/ssh-check-hosts").mkdir(parents=True)
        shutil.copy(ACTION.parent / "host_output_scan.py", workspace / ".gw/.github/actions/ssh-check-hosts/host_output_scan.py")
        shutil.copy(ACTION.parent / "host_fanout.py", workspace / ".gw/.github/actions/ssh-check-hosts/host_fanout.py")
        result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(APPLY_HOSTS="1", FAILED_TASKS=json.dumps({"2": "task X"})), {"GITHUB_WORKSPACE": str(workspace)})
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 2: skipped, its plan failed.\n", result.summary)


class RepeatFlagWiringTests(unittest.TestCase):
    def test_the_plan_job_reads_the_previous_record_before_the_check_and_cannot_fail_on_it(self) -> None:
        steps = JOBS["plan"]["steps"]
        names = [step.get("name", "") for step in steps]
        read = steps[names.index("Read the task record of the caller's previous run")]
        self.assertLess(names.index("Check out the shared actions at that commit"), names.index(read["name"]))
        self.assertLess(names.index(read["name"]), names.index("Check every host in check mode and write the plan"))
        self.assertEqual(read["id"], "previous")
        self.assertEqual(set(read["env"]), {"GH_TOKEN", "REPO", "RUN_ID", "TASK_RECORD_NAME", "DEFAULT_BRANCH"})
        self.assertIn("ssh_task_record.py", read["run"])
        # It must end in a status of 0 whatever the script does: no `set -e`, and the call is followed by `||`.
        self.assertNotRegex(read["run"], r"set -[a-z]*e")
        self.assertRegex(read["run"], r"ssh_task_record\.py\" previous[^|]*\|\| echo")
        self.assertEqual(JOBS["plan"]["permissions"]["actions"], "read")

    def test_the_name_the_record_is_read_by_is_the_name_it_is_kept_under(self) -> None:
        read = find_step_named("plan", "Read the task record")
        ssh = find_step("plan", "ssh")
        self.assertEqual(read["env"]["TASK_RECORD_NAME"], ssh["with"]["task-record-name"])

    def test_only_a_caller_that_names_the_record_keeps_one_and_the_upload_runs_when_the_plan_fails(self) -> None:
        step = next(s for s in ACTION_STEPS if s.get("name") == "Keep the task record for the next run")
        self.assertEqual(step["if"], "always() && inputs.task-record-name != ''")
        self.assertEqual(step["with"]["name"], "${{ inputs.task-record-name }}")
        self.assertEqual(step["with"]["path"], "${{ runner.temp }}/ssh-task-record")
        self.assertIs(step["with"]["overwrite"], True)
        self.assertEqual(ACTION_DOC["inputs"]["task-record-name"]["default"], "")
        self.assertEqual(ACTION_DOC["inputs"]["previous-task-record"]["default"], "")

    def test_the_drift_workflow_keeps_no_record_and_reads_none(self) -> None:
        step = drift_step_named("drift", "Check every host")
        self.assertNotIn("task-record-name", step["with"])
        self.assertNotIn("previous-task-record", step["with"])

    def test_the_apply_step_takes_the_plans_notes_and_the_action_holds_the_script(self) -> None:
        self.assertEqual(find_step_named("apply", "Apply on each host")["env"]["FAILED_TASKS"], "${{ needs.plan.outputs.failed_tasks }}")
        self.assertTrue((ACTION.parent / "ssh_task_record.py").is_file())
        self.assertIn("ssh_task_record.py", ACTION.read_text())
        self.assertIn("ssh_task_record.py", find_step_named("apply", "Apply on each host")["run"])


# A delivery of a caller that runs no shard there: lint passed, the shard job was skipped, the plan and the apply passed.
NO_SHARDS = {
    "DELIVERY": "true",
    "RUN_SHARDS_ON_DELIVERY": "false",
    "LINT_RUNS": "true",
    "SHARDS_RUN": "false",
    "LINT": "success",
    "SHARD": "skipped",
    "PLAN": "success",
    "HAS_CHANGES": "true",
    "APPLY": "success",
}


def settle_env(**changes: str) -> dict[str, str]:
    values = {
        "DELIVERY": "true",
        "DRY_RUN": "false",
        "PLAN": "success",
        "APPLY": "skipped",
        "CLEAN_HOSTS": "",
        "APPLY_NAMES": "",
        "APPLIED_HOSTS": "",
        "UNNAMED_CHANGING_HOSTS": "",
    }
    values.update(changes)
    return values


# Answers the contents API of the source the roles are read from: a directory as FILES/PATH.json, a file as FILES/PATH.
CONTENTS_GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/gh.log"
[ ! -f "$STUB_DIR/gh.fail" ] || exit 1
for a in "$@"; do case "$a" in repos/*) path="${a#*/contents/}";; esac; done
case " $* " in
  *vnd.github.raw*) cat "$STUB_DIR/contents/$path" ;;
  *) cat "$STUB_DIR/contents/$path.json" ;;
esac
"""
# Built from pieces, so no address is committed as a literal.
TEST_ADDRESS = ".".join(("10", "9", "8", "7"))
SOURCE_TASKS = "- name: Same task\n  a: 1\n\n- name: Write the config for {{ host_address }}\n  b: 2\n"


class ChangedTaskLogTests(unittest.TestCase):
    """A host that would change gets log lines naming the tasks that changed, from the repository's own source.

    The script alone is tested in test_changed_tasks.py.
    """

    ROLES = "ansible/roles"

    def sandbox(self, drift_stderr: str) -> Sandbox:
        sandbox = Sandbox(self, CONTENTS_GH_STUB)
        sandbox.host(HOST_ONE, 11, WOULD_CHANGE, drift_stderr)
        sandbox.host(HOST_TWO, 0, CLEAN)
        contents = sandbox.stubs / "contents"
        (contents / "ansible/roles/r/tasks").mkdir(parents=True)
        (contents / "ansible/roles.json").write_text('[{"name": "r", "type": "dir"}]')
        (contents / "ansible/roles/r/tasks.json").write_text('[{"name": "main.yml", "type": "file"}]')
        (contents / "ansible/roles/r/tasks/main.yml").write_text(SOURCE_TASKS)
        return sandbox

    def plan(self, sandbox: Sandbox, **changes: str) -> Result:
        checked = sandbox.run(action_step("check"), check_env())
        self.assertEqual(checked.code, 0, checked.log)
        return sandbox.run(action_step("report"), report_env(**{"ROLES_DIR": self.ROLES, **changes}))

    def changed_lines(self, result: Result) -> list[str]:
        return [line for line in result.log.splitlines() if ": changed task" in line]

    def test_a_host_that_would_change_names_each_changed_task_by_role_and_source_line(self) -> None:
        stderr = "TASK [r : Same task] ****\nchanged: [localhost]\nTASK [r : Other task] ****\nok: [localhost]\n"
        result = self.plan(self.sandbox(stderr))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(
            self.changed_lines(result),
            [
                "host 1: changed tasks: 1 task(s) with 1 changed result(s)",
                "host 1: changed task: role=r; task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=1",
            ],
        )

    def test_the_clean_host_gets_no_such_line_and_the_source_is_asked_for_the_changed_host_only(self) -> None:
        sandbox = self.sandbox("TASK [r : Same task] ****\nchanged: [localhost]\n")
        result = self.plan(sandbox)
        self.assertFalse([line for line in self.changed_lines(result) if line.startswith("host 2:")])
        calls = (sandbox.stubs / "gh.log").read_text().splitlines()
        self.assertEqual(len(calls), 3, calls)
        self.assertTrue(all(f"ref={SHA}" in call for call in calls), calls)

    def test_a_rendered_name_a_loop_item_and_a_diff_line_never_reach_the_log(self) -> None:
        stderr = (
            f"TASK [r : Write the config for deploy@host-one at {TEST_ADDRESS}] ****\n"
            f"--- before: /etc/host-one.conf\n+++ after: /etc/host-one.conf\n+address = {TEST_ADDRESS}\n"
            "changed: [localhost] => (item=host-one)\n"
            f"changed: [localhost] => (item={TEST_ADDRESS})\n"
            "TASK [r : Unknown task for host-one] ****\nchanged: [localhost]\n"
        )
        result = self.plan(self.sandbox(stderr))
        lines = "\n".join(self.changed_lines(result))
        self.assertIn("task=[Write the config for ...]; source=ansible/roles/r/tasks/main.yml:4; results=2", lines)
        self.assertIn("unnamed task in role r; results=1", lines)
        for secret in ("host-one", TEST_ADDRESS, "item=", "/etc/", "--- before"):
            self.assertNotIn(secret, lines)

    def test_an_output_that_cannot_be_read_as_tasks_prints_the_count_only(self) -> None:
        result = self.plan(self.sandbox("changed: [localhost]\nchanged: [localhost]\nnot ansible output at all\n"))
        self.assertEqual(self.changed_lines(result), ["host 1: changed tasks: not read (2 changed result(s) counted)"])

    def test_a_source_that_cannot_be_read_prints_the_count_only(self) -> None:
        sandbox = self.sandbox("TASK [r : Same task] ****\nchanged: [localhost]\n")
        (sandbox.stubs / "gh.fail").write_text("")
        result = self.plan(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.changed_lines(result), ["host 1: changed tasks: not read (1 changed result(s) counted)"])

    def test_the_verdict_the_exit_the_outputs_and_the_summary_are_those_of_a_run_that_names_nothing(self) -> None:
        stderr = "TASK [r : Same task] ****\nchanged: [localhost]\n"
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                named = self.plan(self.sandbox(stderr), FAIL_ON_CHANGES=fail_on_changes)
                bare = self.plan(self.sandbox(stderr), FAIL_ON_CHANGES=fail_on_changes, ROLES_DIR="")
                self.assertEqual(named.code, bare.code)
                # The name of the failed-output artifact holds eight random bytes, so it is the one output that differs.
                self.assertEqual({k: v for k, v in named.outputs.items() if k != "failed-output-name"}, {k: v for k, v in bare.outputs.items() if k != "failed-output-name"})
                self.assertEqual(named.summary, bare.summary)
                self.assertEqual(bare.code, 1 if fail_on_changes == "true" else 0, bare.log)
                self.assertEqual(
                    [line for line in named.log.splitlines() if ": changed task" not in line],
                    bare.log.splitlines(),
                )

    def test_a_script_that_fails_changes_nothing_in_the_verdict(self) -> None:
        stderr = "TASK [r : Same task] ****\nchanged: [localhost]\n"
        failing = f'#!/usr/bin/env bash\ncase "$1" in *changed_tasks.py) echo boom >&2; exit 1;; esac\nexec "{sys.executable}" "$@"\n'
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                sandbox = self.sandbox(stderr)
                sandbox.stub("python3", failing)
                result = self.plan(sandbox, FAIL_ON_CHANGES=fail_on_changes)
                self.assertEqual(result.code, 1 if fail_on_changes == "true" else 0, result.log)
                self.assertEqual(self.changed_lines(result), [])
                self.assertNotIn("boom", result.log)

    def test_with_the_directory_empty_nothing_is_named_and_the_source_is_not_asked(self) -> None:
        sandbox = self.sandbox("TASK [r : Same task] ****\nchanged: [localhost]\n")
        result = self.plan(sandbox, ROLES_DIR="")
        self.assertEqual(self.changed_lines(result), [])
        self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_a_host_whose_diff_is_withheld_is_not_named(self) -> None:
        stderr = "TASK [r : Same task] ****\n--- before\n+api_token = 01234567" "89abcdef\nchanged: [localhost]\n"
        sandbox = self.sandbox(stderr)
        result = self.plan(sandbox)
        self.assertIn("kind=withheld", result.log)
        self.assertEqual(self.changed_lines(result), [])
        self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_a_host_that_failed_is_not_named_as_changed(self) -> None:
        sandbox = Sandbox(self, CONTENTS_GH_STUB)
        sandbox.host(HOST_ONE, 30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), "TASK [r : Same task] ****\nchanged: [localhost]\nfatal: [localhost]: FAILED!\n")
        sandbox.host(HOST_TWO, 0, CLEAN)
        result = self.plan(sandbox, SKIP_FAILED_HOSTS="true")
        self.assertEqual(self.changed_lines(result), [])


class SecondRunChangedTaskTests(unittest.TestCase):
    """A second run that changed something names its changed tasks, in the log and the job summary, as the plan does.

    The roles are read from the checkout of the planned commit (.src), never from the API: the apply step holds no token.
    The verdict, the exit and the failure of the host are those of a run that names nothing.
    """

    SECOND = "TASK [r : Same task] ****\nchanged: [localhost]\nTASK [r : Other task] ****\nok: [localhost]\n"
    HEADER = "host 1: changed tasks: 1 task(s) with 1 changed result(s)"
    LINE = "host 1: changed task: role=r; task=[Same task]; source=ansible/roles/r/tasks/main.yml:1; results=1"
    FAILED = "Host 1, the second run, which must change nothing: verdict applied, reason ok, exit 10."

    def sandbox(self, second_err: str, source: bool = True) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(10, APPLIED, second_err))
        if source:
            tasks = sandbox.dir / "apply-workspace" / ".src" / "ansible/roles/r/tasks"
            tasks.mkdir(parents=True)
            (tasks / "main.yml").write_text("- name: Same task\n  a: 1\n\n- name: Other task\n  b: 2\n")
        return sandbox

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(HOSTS=f"{HOST_ONE}\n", **changes), shared_actions_workspace(sandbox))

    def test_a_second_run_that_changed_something_names_the_changed_task_in_the_log_and_the_summary(self) -> None:
        result = self.apply(self.sandbox(self.SECOND))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(self.FAILED, result.log)
        self.assertEqual(changed_lines(result.log), [self.HEADER, self.LINE])
        self.assertEqual(changed_lines(result.summary), [self.HEADER, self.LINE])

    def test_the_names_come_from_the_checkout_and_the_apply_asks_no_api(self) -> None:
        sandbox = self.sandbox(self.SECOND)
        result = self.apply(sandbox)
        self.assertIn(self.LINE, result.log)
        self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_with_the_roles_directory_empty_the_verdict_stands_and_nothing_is_named(self) -> None:
        result = self.apply(self.sandbox(self.SECOND), ROLES_DIR="")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(self.FAILED, result.log)
        self.assertEqual(changed_lines(result.log), [])

    def test_a_second_run_whose_output_holds_a_secret_shaped_line_names_nothing(self) -> None:
        stderr = "TASK [r : Same task] ****\n--- before\n+api_token = 01234567" "89abcdef\nchanged: [localhost]\n"
        result = self.apply(self.sandbox(stderr))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(self.FAILED, result.log)
        self.assertNotIn("role=", result.log + result.summary)
        self.assertNotIn("89abcdef", result.log + result.summary)

    def test_a_checkout_that_cannot_be_read_leaves_the_verdict_and_prints_the_count_only(self) -> None:
        result = self.apply(self.sandbox(self.SECOND, source=False))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn(self.FAILED, result.log)
        self.assertEqual(changed_lines(result.log), ["host 1: changed tasks: not read (1 changed result(s) counted)"])

    def test_a_second_run_that_changed_nothing_names_nothing_and_passes(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(changed_lines(result.log), [])

    def test_a_missing_source_checkout_does_not_stop_a_clean_apply(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        self.assertFalse((sandbox.dir / "apply-workspace" / ".src").exists())
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertNotIn("Host 1, the second run", result.log)

    def test_the_cleaned_output_is_removed_when_the_step_ends(self) -> None:
        sandbox = self.sandbox(self.SECOND)
        result = self.apply(sandbox)
        self.assertIn(self.LINE, result.log)
        self.assertEqual(sorted((sandbox.temp / "ansible-apply").glob("host.err.*.clean")), [])

    def test_the_cleaned_output_is_written_under_a_private_umask(self) -> None:
        text = find_step_named("apply", "Apply on each host")["run"]
        self.assertIn('(umask 077 && : > "$cleaned") || return 0', text)
        self.assertIn('cleaned="$work/host.err.$(printf \'%05d\' "$num").clean"', text)


def changed_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if ": changed task" in line]


class SettledHostsTests(unittest.TestCase):
    """The gate job's outputs settled_hosts and unnamed_changing_hosts."""

    def settle(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("checks", "settle"), settle_env(**changes))

    def test_when_the_apply_never_ran_every_clean_host_is_named_once_sorted(self) -> None:
        result = self.settle(CLEAN_HOSTS="delta alpha bravo alpha", APPLY_NAMES="alpha bravo delta", APPLY="skipped")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["settled_hosts"], "alpha bravo delta")

    def test_a_host_that_planned_clean_and_was_applied_is_named_only_if_its_apply_passed(self) -> None:
        # Every clean host is also in the apply set. Check mode skips what a real apply runs, so a host that
        # plans clean and then fails its apply must not be named, whether the run is red or not.
        for apply in ("success", "failure", "cancelled"):
            with self.subTest(apply=apply):
                result = self.settle(CLEAN_HOSTS="alpha bravo charlie", APPLY_NAMES="alpha bravo charlie", APPLIED_HOSTS="bravo", APPLY=apply)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["settled_hosts"], "bravo")

    def test_a_clean_host_that_the_apply_never_covered_stays_named_beside_the_hosts_it_applied(self) -> None:
        result = self.settle(CLEAN_HOSTS="alpha bravo", APPLY_NAMES="alpha charlie", APPLIED_HOSTS="alpha charlie", APPLY="success")
        self.assertEqual(result.outputs["settled_hosts"], "alpha bravo charlie")

    def test_a_red_apply_names_the_hosts_that_passed_and_none_that_failed(self) -> None:
        result = self.settle(CLEAN_HOSTS="alpha", APPLY_NAMES="alpha bravo charlie", APPLIED_HOSTS="charlie", APPLY="failure")
        self.assertEqual(result.outputs["settled_hosts"], "charlie")

    def test_a_name_that_two_planned_hosts_shared_is_never_settled_whatever_the_apply_did(self) -> None:
        # The plan left the shared name out of its apply names; one host passing its apply must not bring it back.
        for apply in ("failure", "success"):
            with self.subTest(apply=apply):
                result = self.settle(CLEAN_HOSTS="", APPLY_NAMES="", APPLIED_HOSTS="alpha", APPLY=apply)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["settled_hosts"], "")

    def test_an_applied_name_is_settled_only_when_the_plan_chose_it(self) -> None:
        result = self.settle(APPLY_NAMES="bravo", APPLIED_HOSTS="alpha bravo", APPLY="failure")
        self.assertEqual(result.outputs["settled_hosts"], "bravo")

    def test_a_run_with_nothing_clean_and_nothing_applied_names_nothing(self) -> None:
        self.assertEqual(self.settle().outputs["settled_hosts"], "")

    def test_a_run_that_reaches_no_host_or_is_a_dry_run_or_whose_plan_did_not_pass_names_nothing(self) -> None:
        cases = {
            "no host reached": {"DELIVERY": "false"},
            "delivery not said": {"DELIVERY": ""},
            "a dry run": {"DRY_RUN": "true"},
            "a plan that failed": {"PLAN": "failure"},
            "a plan that was skipped": {"PLAN": "skipped"},
            "a plan that was cancelled": {"PLAN": "cancelled"},
        }
        for label, changes in cases.items():
            with self.subTest(case=label):
                result = self.settle(CLEAN_HOSTS="alpha", APPLIED_HOSTS="bravo", UNNAMED_CHANGING_HOSTS="charlie", **changes)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["settled_hosts"], "")
                self.assertEqual(result.outputs["unnamed_changing_hosts"], "")

    def test_a_name_that_is_not_a_host_name_is_left_out_and_nothing_runs(self) -> None:
        cases = {
            "an address": "alpha deploy@host-one",
            "a glob": "alpha *",
            "a command": "alpha $(id)",
            "upper case": "alpha Bravo",
            "a path": "alpha ansible/playbooks/x.yml",
            "too long": "alpha " + "a" * 33,
        }
        for label, listed in cases.items():
            with self.subTest(case=label):
                result = self.settle(CLEAN_HOSTS=listed, UNNAMED_CHANGING_HOSTS=listed, APPLIED_HOSTS=listed)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["settled_hosts"], "alpha")
                self.assertEqual(result.outputs["unnamed_changing_hosts"], "alpha")

    def test_the_hosts_that_only_hosts_held_back_are_named_sorted_and_are_not_settled(self) -> None:
        result = self.settle(CLEAN_HOSTS="alpha", UNNAMED_CHANGING_HOSTS="delta charlie delta")
        self.assertEqual(result.outputs["unnamed_changing_hosts"], "charlie delta")
        self.assertEqual(result.outputs["settled_hosts"], "alpha")

    def test_the_step_runs_on_every_way_out_and_the_workflow_outputs_are_the_gate_jobs(self) -> None:
        step = find_step("checks", "settle")
        self.assertEqual(step["if"], "always()")
        self.assertEqual(
            JOBS["checks"]["outputs"],
            {
                "settled_hosts": "${{ steps.settle.outputs.settled_hosts }}",
                "unnamed_changing_hosts": "${{ steps.settle.outputs.unnamed_changing_hosts }}",
            },
        )
        outputs = DOC[True]["workflow_call"]["outputs"]
        self.assertEqual(set(outputs), {"settled_hosts", "unnamed_changing_hosts"})
        self.assertEqual(outputs["settled_hosts"]["value"], workflow_output("settled_hosts"))
        self.assertEqual(outputs["unnamed_changing_hosts"]["value"], workflow_output("unnamed_changing_hosts"))

    def test_the_gate_job_keeps_its_name_and_its_first_step(self) -> None:
        self.assertEqual(JOBS["checks"]["name"], "Ansible checks passed")
        self.assertEqual(JOBS["checks"]["steps"][0]["name"], "Require every job to have ended as expected")


GATE_SETTLE_NAME = "Name the hosts this run settled"
GATE_REQUIRE_NAME = "Require every job to have ended as expected"
# The gate job runs only when the apply job did not conclude the run (see the apply job's last steps).
GATE_IF = "${{ always() && needs.apply.outputs.concluded != 'true' }}"


def workflow_output(name: str) -> str:
    """The workflow output value: the apply's when it concluded, else the gate job's. An empty value is an answer."""
    wrap = '{{"v":"{0}"}}'
    return (
        "${{ fromJSON(jobs.apply.outputs.concluded == 'true' && format('" + wrap + "', jobs.apply.outputs." + name
        + ") || format('" + wrap + "', jobs.checks.outputs." + name + ")).v }}"
    )


def require_env(**changes: str) -> dict[str, str]:
    """The environment of the gate's require step, and of the apply copy of it (which reads its own status as APPLY)."""
    values = {
        "DISCOVER": "success",
        "DELIVERY": "true",
        "LINT": "success",
        "SHARD": "success",
        "PLAN": "success",
        "APPLY": "success",
        "HAS_CHANGES": "true",
        "FAILED_HOSTS": "",
        "DRY_RUN": "false",
        "LINT_RUNS": "true",
        "SHARDS_RUN": "true",
        "RUN_SHARDS_ON_DELIVERY": "true",
        "SETTLE": "success",
        "JOB_STATUS": "success",
    }
    values.update(changes)
    return values


def require_body(job: str) -> str:
    return find_step_named(job, GATE_REQUIRE_NAME)["run"]


def concluded_block(body: str) -> str:
    """The lines the apply copy adds at the top of its require body, which conclude the run."""
    start = body.index("# The run is concluded here")
    end = body.index("problems=0\n")
    return body[start:end]


# Scenarios the two copies of the require step must judge alike: the changes to require_env for each.
REQUIRE_SCENARIOS: dict[str, dict[str, str]] = {
    "every job as expected": {},
    "a host skipped by a failed plan": {"FAILED_HOSTS": "1"},
    "lint skipped as discover said": {"LINT": "skipped", "LINT_RUNS": "false"},
    "lint skipped but it was to run": {"LINT": "skipped"},
    "lint ran but discover said it was skipped": {"LINT_RUNS": "false"},
    "shard skipped as discover said": {"SHARD": "skipped", "SHARDS_RUN": "false"},
    "shard ran but discover said it was skipped": {"SHARDS_RUN": "false"},
    "shard skipped but it was to run": {"SHARD": "skipped"},
    "delivery without shards, none ran": {"SHARDS_RUN": "false", "SHARD": "skipped", "RUN_SHARDS_ON_DELIVERY": "false"},
    "delivery with shards, lint skipped": {"LINT": "skipped"},
    "plan failed": {"PLAN": "failure"},
    "dry run": {"DRY_RUN": "true", "APPLY": "skipped"},
    "run that reaches no host": {"DELIVERY": "false", "PLAN": "skipped", "APPLY": "skipped"},
    "apply failed": {"APPLY": "failure", "JOB_STATUS": "failure"},
    "plan found no changes": {"HAS_CHANGES": "false", "APPLY": "skipped"},
}
# Scenarios the two copies of the settled-hosts step must name alike: the changes to settle_env for each.
SETTLE_SCENARIOS: dict[str, dict[str, str]] = {
    "clean host that failed its apply": {"CLEAN_HOSTS": "alpha bravo", "APPLY_NAMES": "alpha bravo", "APPLIED_HOSTS": "alpha", "APPLY": "failure"},
    "applied name the plan did not choose": {"APPLY_NAMES": "bravo", "APPLIED_HOSTS": "alpha bravo", "APPLY": "failure"},
    "apply never ran": {"CLEAN_HOSTS": "delta alpha", "APPLY_NAMES": "alpha bravo delta", "APPLY": "skipped"},
    "failed plan": {"PLAN": "failure", "CLEAN_HOSTS": "alpha", "APPLIED_HOSTS": "bravo"},
    "dry run": {"DRY_RUN": "true", "CLEAN_HOSTS": "alpha"},
    "held back": {"CLEAN_HOSTS": "alpha", "UNNAMED_CHANGING_HOSTS": "delta charlie", "APPLY": "success", "APPLIED_HOSTS": "alpha"},
    "name two hosts shared": {"CLEAN_HOSTS": "", "APPLY_NAMES": "", "APPLIED_HOSTS": "alpha", "APPLY": "success"},
    "run that reaches no host": {"DELIVERY": "false", "CLEAN_HOSTS": "alpha"},
}


class ApplyConcludesRunTests(unittest.TestCase):
    """The apply job concludes a delivery itself, so the gate job (checks) is skipped, and names the same hosts."""

    def require(self, job: str, **changes: str) -> Result:
        step = find_step_named("apply", GATE_REQUIRE_NAME) if job == "apply" else find_step_named("checks", GATE_REQUIRE_NAME)
        # The step's env is exactly its declared keys: the gate job's step does not read the apply's status.
        env = {key: value for key, value in require_env(**changes).items() if key in step["env"]}
        return Sandbox(self).run(step, env)

    def apply_settle(self, **changes: str) -> Result:
        return Sandbox(self).run(find_step("apply", "settle"), settle_env(**changes))

    def test_an_apply_that_ran_clean_concludes_green_names_its_hosts_and_the_gate_job_is_skipped(self) -> None:
        settled = self.apply_settle(CLEAN_HOSTS="alpha", APPLY_NAMES="alpha bravo", APPLIED_HOSTS="alpha bravo", APPLY="success")
        self.assertEqual(settled.code, 0, settled.log)
        self.assertEqual(settled.outputs["settled_hosts"], "alpha bravo")
        result = self.require("apply", SETTLE="success", JOB_STATUS="success")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["concluded"], "true")

    def test_a_plan_that_skipped_a_failed_host_leaves_the_apply_red_and_still_names_the_hosts_that_passed(self) -> None:
        settled = self.apply_settle(CLEAN_HOSTS="alpha", APPLY_NAMES="alpha", APPLIED_HOSTS="alpha", APPLY="success")
        self.assertEqual(settled.outputs["settled_hosts"], "alpha")
        result = self.require("apply", FAILED_HOSTS="1", SETTLE="success", JOB_STATUS="success")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["concluded"], "true")

    def test_one_failed_apply_is_red_and_names_only_the_hosts_that_passed(self) -> None:
        settled = self.apply_settle(CLEAN_HOSTS="alpha bravo", APPLY_NAMES="alpha bravo", APPLIED_HOSTS="alpha", APPLY="failure")
        self.assertEqual(settled.code, 0, settled.log)
        self.assertEqual(settled.outputs["settled_hosts"], "alpha")
        result = self.require("apply", APPLY="failure", JOB_STATUS="failure", SETTLE="success")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["concluded"], "true")

    def test_an_apply_that_dies_before_its_last_steps_concludes_nothing_and_the_gate_job_runs_red(self) -> None:
        for label, changes in {
            "settle never ran": {"SETTLE": "skipped"},
            "the job was cancelled": {"SETTLE": "success", "JOB_STATUS": "cancelled"},
        }.items():
            with self.subTest(case=label):
                result = self.require("apply", APPLY="cancelled", **changes)
                self.assertEqual(result.outputs.get("concluded", ""), "")
        # The gate job, which runs in that case, reads the apply's own result and is red when it was not a success.
        gate = self.require("checks", APPLY="cancelled")
        self.assertNotEqual(gate.code, 0, gate.log)

    def test_when_the_apply_was_skipped_the_gate_job_judges_the_run_as_it_does_today(self) -> None:
        result = self.require("checks", APPLY="skipped", HAS_CHANGES="false")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs.get("concluded", ""), "")

    def test_a_dry_run_and_a_pull_request_judge_the_gate_job_unchanged(self) -> None:
        dry = self.require("checks", DRY_RUN="true", APPLY="skipped")
        self.assertEqual(dry.code, 0, dry.log)
        pull_request = self.require("checks", DELIVERY="false", PLAN="skipped", APPLY="skipped", DISCOVER="success")
        self.assertEqual(pull_request.code, 0, pull_request.log)

    def test_the_apply_copy_of_the_require_step_is_the_gate_job_step_with_its_own_status_and_the_conclusion(self) -> None:
        # Same body, same names, except the conclusion block the apply copy adds at its top.
        gate_body = require_body("checks")
        apply_body = require_body("apply")
        self.assertEqual(apply_body.replace(concluded_block(apply_body), ""), gate_body)
        self.assertLess(apply_body.index("concluded=true"), apply_body.index("problems=0"))
        apply_step = find_step_named("apply", GATE_REQUIRE_NAME)
        self.assertEqual(apply_step["if"], "always()")
        self.assertEqual(apply_step["env"]["APPLY"], "${{ job.status }}")
        self.assertEqual(apply_step["env"]["SETTLE"], "${{ steps.settle.outcome }}")
        self.assertEqual(apply_step["env"]["JOB_STATUS"], "${{ job.status }}")
        self.assertEqual(find_step_named("checks", GATE_REQUIRE_NAME)["env"]["APPLY"], "${{ needs.apply.result }}")

    def test_the_settle_copy_in_the_apply_job_is_the_gate_job_copy_reading_the_apply_job(self) -> None:
        gate = find_step_named("checks", GATE_SETTLE_NAME)
        apply = find_step_named("apply", GATE_SETTLE_NAME)
        self.assertEqual(apply["run"], gate["run"])
        self.assertEqual(apply["if"], "always()")
        self.assertEqual(apply["env"]["APPLY"], "${{ job.status }}")
        self.assertEqual(apply["env"]["APPLIED_HOSTS"], "${{ steps.apply.outputs.applied_hosts }}")
        self.assertEqual({k: v for k, v in apply["env"].items() if k not in ("APPLY", "APPLIED_HOSTS")},
                         {k: v for k, v in gate["env"].items() if k not in ("APPLY", "APPLIED_HOSTS")})

    def test_the_apply_job_exposes_the_conclusion_and_the_two_host_lists_beside_applied_hosts(self) -> None:
        self.assertEqual(
            JOBS["apply"]["outputs"],
            {
                "applied_hosts": "${{ steps.apply.outputs.applied_hosts }}",
                "concluded": "${{ steps.require.outputs.concluded }}",
                "settled_hosts": "${{ steps.settle.outputs.settled_hosts }}",
                "unnamed_changing_hosts": "${{ steps.settle.outputs.unnamed_changing_hosts }}",
            },
        )

    def test_the_gate_job_is_skipped_only_when_the_apply_concluded_and_the_workflow_outputs_keep_empty_answers(self) -> None:
        self.assertEqual(JOBS["checks"]["if"], GATE_IF)
        outputs = DOC[True]["workflow_call"]["outputs"]
        self.assertEqual(outputs["settled_hosts"]["value"], workflow_output("settled_hosts"))
        self.assertIn("jobs.apply.outputs.concluded == 'true'", outputs["unnamed_changing_hosts"]["value"])

    def test_the_drift_check_and_the_plan_share_a_group_that_keeps_every_queued_plan(self) -> None:
        for label, jobs in (("gated", JOBS), ("drift", DRIFT_JOBS)):
            with self.subTest(workflow=label):
                plan = jobs["plan" if label == "gated" else "drift"]["concurrency"]
                self.assertEqual(plan, {"group": "ansible-plan-${{ github.repository }}", "cancel-in-progress": False, "queue": "max"})

    def test_the_two_require_copies_judge_every_scenario_alike(self) -> None:
        gate = find_step_named("checks", GATE_REQUIRE_NAME)
        applied = find_step_named("apply", GATE_REQUIRE_NAME)
        for label, changes in REQUIRE_SCENARIOS.items():
            with self.subTest(scenario=label):
                values = require_env(**changes)
                gate_result = Sandbox(self).run(gate, {k: v for k, v in values.items() if k in gate["env"]})
                apply_result = Sandbox(self).run(applied, {k: v for k, v in values.items() if k in applied["env"]})
                self.assertEqual(
                    apply_result.code == 0, gate_result.code == 0,
                    f"{label}: the gate job's copy exits {gate_result.code}, the apply job's copy {apply_result.code}",
                )

    def test_the_two_settle_copies_name_the_same_hosts_in_every_scenario(self) -> None:
        gate = find_step_named("checks", GATE_SETTLE_NAME)
        applied = find_step_named("apply", GATE_SETTLE_NAME)
        for label, changes in SETTLE_SCENARIOS.items():
            with self.subTest(scenario=label):
                values = settle_env(**changes)
                gate_result = Sandbox(self).run(gate, values)
                apply_result = Sandbox(self).run(applied, values)
                self.assertEqual(gate_result.code, 0, gate_result.log)
                self.assertEqual(apply_result.code, 0, apply_result.log)
                for key in ("settled_hosts", "unnamed_changing_hosts"):
                    self.assertEqual(apply_result.outputs[key], gate_result.outputs[key], f"{label}: {key}")

    def test_the_apply_copy_of_the_require_step_reads_the_same_env_as_the_gate_copy_but_its_own_status(self) -> None:
        gate_env = find_step_named("checks", GATE_REQUIRE_NAME)["env"]
        apply_env_keys = find_step_named("apply", GATE_REQUIRE_NAME)["env"]
        self.assertEqual(
            {k: v for k, v in apply_env_keys.items() if k not in ("APPLY", "SETTLE", "JOB_STATUS")},
            {k: v for k, v in gate_env.items() if k != "APPLY"},
        )


class GateTests(unittest.TestCase):
    def gate(self, **changes: str) -> int:
        step = JOBS["checks"]["steps"][0]
        return Sandbox(self).run(step, gate_env(**changes)).code

    def test_a_pull_request_with_every_check_green_passes(self) -> None:
        self.assertEqual(self.gate(), 0)

    def test_a_failed_lint_or_molecule_job_makes_the_gate_red(self) -> None:
        self.assertNotEqual(self.gate(LINT="failure"), 0)
        self.assertNotEqual(self.gate(SHARD="failure"), 0)
        self.assertNotEqual(self.gate(SHARD="skipped"), 0)
        self.assertNotEqual(self.gate(DISCOVER="failure"), 0)

    def test_a_plan_or_apply_that_ran_outside_a_delivery_run_makes_the_gate_red(self) -> None:
        self.assertNotEqual(self.gate(PLAN="success"), 0)
        self.assertNotEqual(self.gate(APPLY="success"), 0)

    def test_a_delivery_run_needs_a_green_plan_and_an_apply_that_matches_the_plan(self) -> None:
        delivery = {"DELIVERY": "true", "PLAN": "success"}
        self.assertEqual(self.gate(**delivery, HAS_CHANGES="true", APPLY="success"), 0)
        self.assertEqual(self.gate(**delivery, HAS_CHANGES="false", APPLY="skipped"), 0)
        self.assertNotEqual(self.gate(**delivery, HAS_CHANGES="true", APPLY="skipped"), 0)
        self.assertNotEqual(self.gate(**delivery, HAS_CHANGES="true", APPLY="failure"), 0)
        self.assertNotEqual(self.gate(DELIVERY="true", PLAN="failure", APPLY="skipped"), 0)
        self.assertEqual(self.gate(**delivery, DRY_RUN="true", HAS_CHANGES="true", APPLY="skipped"), 0)
        self.assertNotEqual(self.gate(**delivery, DRY_RUN="true", HAS_CHANGES="true", APPLY="success"), 0)

    def test_a_delivery_run_whose_apply_was_skipped_or_cancelled_is_red_even_though_the_plan_found_changes(self) -> None:
        # A newer pending apply replaces an older pending one, which ends
        # cancelled, and an apply that never started ends skipped. Neither may leave the run green.
        delivery = {"DELIVERY": "true", "PLAN": "success", "HAS_CHANGES": "true"}
        for result in ("skipped", "cancelled", "failure", ""):
            with self.subTest(apply=result):
                self.assertNotEqual(self.gate(**delivery, APPLY=result), 0)
        self.assertEqual(self.gate(**delivery, APPLY="success"), 0)

    def test_a_delivery_run_that_skipped_hosts_is_red_while_the_apply_of_the_others_succeeded(self) -> None:
        delivery = {"DELIVERY": "true", "PLAN": "success", "HAS_CHANGES": "true", "APPLY": "success"}
        self.assertEqual(self.gate(**delivery, FAILED_HOSTS="0"), 0)
        self.assertEqual(self.gate(**delivery, FAILED_HOSTS=""), 0)
        self.assertNotEqual(self.gate(**delivery, FAILED_HOSTS="1"), 0)
        self.assertNotEqual(self.gate(**delivery, FAILED_HOSTS="2"), 0)
        self.assertNotEqual(self.gate(**delivery, FAILED_HOSTS="garbage"), 0)
        # A partial plan with nothing to change on the hosts that passed skips the apply, and is red too.
        nothing = {"DELIVERY": "true", "PLAN": "success", "HAS_CHANGES": "false", "APPLY": "skipped"}
        self.assertEqual(self.gate(**nothing, FAILED_HOSTS="0"), 0)
        self.assertNotEqual(self.gate(**nothing, FAILED_HOSTS="1"), 0)

    def test_an_unknown_delivery_answer_is_red(self) -> None:
        self.assertNotEqual(self.gate(DELIVERY=""), 0)

    def test_a_delivery_run_that_skipped_the_rerun_needs_lint_and_the_shards_skipped(self) -> None:
        skipped = {"DELIVERY": "true", "LINT_RUNS": "false", "SHARDS_RUN": "false", "LINT": "skipped", "SHARD": "skipped", "PLAN": "success", "HAS_CHANGES": "true", "APPLY": "success"}
        self.assertEqual(self.gate(**skipped), 0)
        self.assertNotEqual(self.gate(**{**skipped, "LINT": "success"}), 0)
        self.assertNotEqual(self.gate(**{**skipped, "SHARD": "success"}), 0)
        self.assertNotEqual(self.gate(**{**skipped, "LINT": "failure"}), 0)
        self.assertNotEqual(self.gate(**{**skipped, "DISCOVER": "failure"}), 0)

    def test_a_run_that_reruns_still_needs_lint_and_the_shards_to_have_passed(self) -> None:
        self.assertNotEqual(self.gate(LINT_RUNS="true", LINT="skipped"), 0)
        self.assertNotEqual(self.gate(SHARDS_RUN="true", SHARD="skipped"), 0)
        self.assertNotEqual(self.gate(LINT_RUNS=""), 0)
        self.assertNotEqual(self.gate(SHARDS_RUN=""), 0)

    def test_a_run_that_reaches_no_host_cannot_skip_lint_or_the_shards_whatever_discover_said(self) -> None:
        self.assertNotEqual(self.gate(LINT_RUNS="false", LINT="skipped"), 0)
        self.assertNotEqual(self.gate(SHARDS_RUN="false", SHARD="skipped"), 0)
        self.assertNotEqual(self.gate(LINT_RUNS="false", SHARDS_RUN="false", LINT="skipped", SHARD="skipped"), 0)
        self.assertNotEqual(self.gate(RUN_SHARDS_ON_DELIVERY="false", SHARDS_RUN="false", SHARD="skipped"), 0)

    def test_a_delivery_without_shards_is_green_with_the_shards_skipped_and_lint_passed(self) -> None:
        self.assertEqual(self.gate(**NO_SHARDS), 0)

    def test_a_delivery_without_shards_is_red_when_lint_failed_or_was_skipped_with_the_shards_skipped(self) -> None:
        for lint in ("failure", "cancelled", "skipped", ""):
            with self.subTest(lint=lint):
                self.assertNotEqual(self.gate(**{**NO_SHARDS, "LINT": lint}), 0)

    def test_a_delivery_without_shards_is_red_when_the_plan_or_the_apply_failed_or_was_skipped(self) -> None:
        for name, result in (("PLAN", "failure"), ("PLAN", "skipped"), ("PLAN", "cancelled"), ("APPLY", "failure"), ("APPLY", "skipped"), ("APPLY", "cancelled"), ("APPLY", "")):
            with self.subTest(**{name: result}):
                self.assertNotEqual(self.gate(**{**NO_SHARDS, name: result}), 0)

    def test_a_delivery_without_shards_is_red_if_a_shard_ran_or_discover_gave_another_answer(self) -> None:
        self.assertNotEqual(self.gate(**{**NO_SHARDS, "SHARD": "success"}), 0)
        self.assertNotEqual(self.gate(**{**NO_SHARDS, "SHARD": "failure"}), 0)
        # Lint is never skipped there, and the shards are never run, whatever discover published.
        self.assertNotEqual(self.gate(**{**NO_SHARDS, "SHARDS_RUN": "true", "SHARD": "success"}), 0)
        self.assertNotEqual(self.gate(**{**NO_SHARDS, "LINT_RUNS": "false", "LINT": "skipped"}), 0)

    def test_a_delivery_with_the_shards_on_cannot_skip_only_one_of_lint_and_the_shards(self) -> None:
        both = {"DELIVERY": "true", "PLAN": "success", "HAS_CHANGES": "true", "APPLY": "success"}
        self.assertNotEqual(self.gate(**both, LINT_RUNS="true", SHARDS_RUN="false", SHARD="skipped"), 0)
        self.assertNotEqual(self.gate(**both, LINT_RUNS="false", SHARDS_RUN="true", LINT="skipped"), 0)

    def test_an_input_that_is_neither_true_nor_false_is_red(self) -> None:
        self.assertNotEqual(self.gate(RUN_SHARDS_ON_DELIVERY=""), 0)
        self.assertNotEqual(self.gate(RUN_SHARDS_ON_DELIVERY="yes"), 0)


class SshOptionTests(unittest.TestCase):
    def test_the_plan_and_apply_calls_pass_the_same_exact_ssh_options(self) -> None:
        planned = Sandbox(self)
        planned.host(HOST_ONE, 0, CLEAN)
        planned.host(HOST_TWO, 0, CLEAN)
        checked = planned.run(action_step("check"), check_env())
        self.assertEqual(checked.code, 0, checked.log)
        applied = Sandbox(self)
        for dest in (HOST_ONE, HOST_TWO):
            applied.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = applied.run(find_step_named("apply", "Apply on each host"), apply_env())
        self.assertEqual(result.code, 0, result.log)
        calls = planned.ssh_log() + applied.ssh_log()
        self.assertEqual(len(calls), 6)
        for call in calls:
            dest = call.split(" ")[-2]
            self.assertIn(dest, (HOST_ONE, HOST_TWO))
            tokens = call.split(" ")
            self.assertTrue(tokens[tokens.index("-i") + 1].endswith("/id.pub"), call)
            known_hosts = [token for token in tokens if token.startswith("UserKnownHostsFile=")]
            self.assertEqual(len(known_hosts), 1, call)
            self.assertTrue(known_hosts[0].endswith("/known_hosts"), call)
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA))


# The stand-in for ssh that knows the agent. At each call it records what a reader of the disk
# and of the agent would see: the mode of each key-related file in the plan directory
# (files.log), every file there that holds private key text (leaks.log), the key the agent
# offers to the target for its -i public file (<dest>.key.N) and, for each hop of a ProxyJump
# chain, the key the agent offers for the IdentityFile of the hop's stanza in the -F config
# (<alias>.key). A public file the agent does not hold is an authentication failure (255).
JUMP_SSH_STUB = """#!/usr/bin/env bash
set -eu
cat > /dev/null
@AGENT_LOOKUP@
dest="${@: -2:1}"
sha="${@: -1}"
echo "$*" >> "$STUB_DIR/ssh.log"
arguments=("$@")
identity=""
identities=0
config=""
chain=""
for index in "${!arguments[@]}"; do
  case "${arguments[$index]}" in
    -i) identity="${arguments[$((index + 1))]}"; identities=$((identities + 1)) ;;
    -F) config="${arguments[$((index + 1))]}"; cp "$config" "$STUB_DIR/config.copy" ;;
    ProxyJump=*) chain="${arguments[$index]#ProxyJump=}" ;;
  esac
done
plan=$(dirname "$identity")
echo "$identities" >> "$STUB_DIR/identities.log"
for file in "$plan"/*.pub "$plan"/known_hosts "$plan"/jump_config; do
  if [ -e "$file" ]; then
    echo "$(ls -ld "$file" | cut -c1-10) ${file##*/}" >> "$STUB_DIR/files.log"
  fi
done
for file in "$plan"/*; do
  [ -f "$file" ] || continue
  case "${file##*/}" in *.out | *.err | *.rc | *.dest | *.route | *.bundle | host.err*) continue ;; esac
  if grep -q 'PRIVATE KEY' "$file"; then
    echo "${file##*/}" >> "$STUB_DIR/leaks.log"
  fi
  for key_file in "$STUB_DIR"/agent/*; do
    [ -f "$key_file" ] || continue
    while IFS= read -r line; do
      if [ "${#line}" -ge 16 ] && [ "${line#-----}" = "$line" ] && grep -qF -- "$line" "$file"; then
        echo "${file##*/}" >> "$STUB_DIR/leaks.log"
      fi
    done < <(tail -n +2 "$key_file")
  done
done
if [ -n "$chain" ]; then
  IFS=, read -r -a hops <<< "$chain"
  for hop in "${hops[@]}"; do
    hop_identity=$(awk -v hop="$hop" '$1 == "Host" { on = ($2 == hop) } on && $1 == "IdentityFile" { print $2 }' "$config")
    hop_offered=$(agent_key_for_pub "$hop_identity") || { echo "ssh: Permission denied (publickey) at $hop." >&2; exit 255; }
    printf '%s\\n' "$hop_offered" > "$STUB_DIR/$hop.key"
  done
fi
offered=$(agent_key_for_pub "$identity") || { echo "ssh: Permission denied (publickey)." >&2; exit 255; }
count_file="$STUB_DIR/$dest.count"
n=$(( $(cat "$count_file" 2> /dev/null || echo 0) + 1 ))
echo "$n" > "$count_file"
printf '%s\\n' "$offered" > "$STUB_DIR/$dest.key.$n"
printf '%s\\n' "${identity##*/}" > "$STUB_DIR/$dest.identity.$n"
if [ -f "$STUB_DIR/$dest.authorised" ] && [ "$offered" != "$(cat "$STUB_DIR/$dest.authorised")" ]; then
  echo "ssh: Permission denied (publickey)." >&2
  exit 255
fi
base="$STUB_DIR/$dest"
if [ -f "$base.$n.rc" ]; then
  base="$base.$n"
fi
sed "s/@SHA@/$sha/g" "$base.out"
sed "s/@SHA@/$sha/g" "$base.err" >&2
exit "$(cat "$base.rc")"
"""
JUMP_SSH_STUB = JUMP_SSH_STUB.replace("@AGENT_LOOKUP@", AGENT_LOOKUP)

JUMP_HOST = "hop@gateway.example"
JUMP_KEY = "FAKE_JUMP_KEY_BODY_LINE_ONE_9876543210"
CHECK_KEY = "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789"
JUMP_ALIAS = "jump_hop"


def jump_config(plan: Path, extra: str = "") -> str:
    """The exact text the action writes for the hop, given the plan directory."""
    return (
        f"Host {JUMP_ALIAS}\n"
        "  HostName gateway.example\n"
        "  User hop\n"
        f"  IdentityFile {plan}/jump_id.pub\n"
        "  IdentitiesOnly yes\n"
        "  BatchMode yes\n"
        "  StrictHostKeyChecking yes\n"
        f"  UserKnownHostsFile {plan}/known_hosts\n"
        "  GlobalKnownHostsFile /dev/null\n"
        "  ConnectTimeout 30\n"
        "  ServerAliveInterval 30\n"
        "  ForwardAgent no\n"
        "  ClearAllForwardings yes\n"
        f"{extra}"
    )


class SshJumpTests(unittest.TestCase):
    """The optional jump hop: its argv, its config, its keys, its refusals and its silence."""

    def sandbox(self) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP_SSH_STUB)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        return sandbox

    def jump_check(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, **changes}
        return sandbox.run(action_step("check"), check_env(**values))

    def validate(self, **changes: str) -> Result:
        values = {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, **changes}
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**values))

    def seen(self, sandbox: Sandbox, name: str) -> str:
        return (sandbox.stubs / name).read_text()

    def test_a_jump_adds_the_config_file_and_the_proxy_jump_option_after_the_unchanged_options(self) -> None:
        sandbox = self.sandbox()
        result = self.jump_check(sandbox)
        self.assertEqual(result.code, 0, result.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 2)
        plan = sandbox.temp / "ansible-plan"
        for call, dest in zip(calls, (HOST_ONE, HOST_TWO)):
            tokens = call.split(" ")
            self.assertEqual(tokens[tokens.index("-F") + 1], f"{plan}/jump_config", call)
            tokens[tokens.index("-F") + 1] = "CONFIG"
            named = ssh_call_with_paths_named(" ".join(tokens))
            plain = expected_ssh_call(dest, SHA)
            self.assertEqual(named, plain[:-3] + ["-F", "CONFIG", "-o", f"ProxyJump={JUMP_ALIAS}"] + plain[-3:], call)

    def test_the_config_file_is_exactly_one_stanza_for_the_hop(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_check(sandbox).code, 0)
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(sandbox.temp / "ansible-plan"))

    def test_the_hop_has_its_own_strict_options_because_ssh_passes_none_of_the_outer_ones(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_check(sandbox).code, 0)
        lines = {line.strip() for line in self.seen(sandbox, "config.copy").splitlines()}
        plan = sandbox.temp / "ansible-plan"
        for option in (
            "IdentitiesOnly yes",
            "BatchMode yes",
            "StrictHostKeyChecking yes",
            f"UserKnownHostsFile {plan}/known_hosts",
            "GlobalKnownHostsFile /dev/null",
            "ConnectTimeout 30",
            "ServerAliveInterval 30",
            "ForwardAgent no",
            "ClearAllForwardings yes",
            f"IdentityFile {plan}/jump_id.pub",
        ):
            with self.subTest(option=option):
                self.assertIn(option, lines, f"the hop stanza lacks {option!r}")

    def test_the_check_key_is_never_offered_to_the_gateway_and_the_jump_key_never_to_a_target(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_check(sandbox).code, 0)
        plan = sandbox.temp / "ansible-plan"
        config = self.seen(sandbox, "config.copy")
        identities = re.findall(r"(?m)^\s*IdentityFile (\S+)$", config)
        self.assertEqual(identities, [f"{plan}/jump_id.pub"], "the hop names the jump key file and no other")
        self.assertNotIn(f"{plan}/id.pub\n", config)
        self.assertNotIn(CHECK_KEY, config)
        self.assertEqual(self.seen(sandbox, f"{JUMP_ALIAS}.key"), JUMP_KEY + "\n", "the agent offered the jump key to the hop")
        for dest in (HOST_ONE, HOST_TWO):
            self.assertEqual(offered(sandbox, dest), CHECK_KEY + "\n", "the agent offered the check key to the target")
        for call in sandbox.ssh_log():
            tokens = call.split(" ")
            self.assertEqual(tokens.count("-i"), 1, call)
            self.assertEqual(tokens[tokens.index("-i") + 1], f"{plan}/id.pub", call)
            self.assertNotIn("jump_id", call)
            self.assertNotIn(JUMP_KEY, call)
        self.assertNotIn(CHECK_KEY, self.seen(sandbox, f"{JUMP_ALIAS}.key"))
        self.assertEqual(logged(sandbox, "leaks.log"), [])

    def test_only_one_of_the_two_inputs_fails_the_validate_step_and_names_the_missing_one(self) -> None:
        only_host = self.validate(JUMP_KEY="")
        self.assertNotEqual(only_host.code, 0)
        self.assertIn("::error::jump-host is set but jump-key is empty", only_host.log)
        only_key = self.validate(JUMP_HOST="")
        self.assertNotEqual(only_key.code, 0)
        self.assertIn("::error::jump-key is set but jump-host is empty", only_key.log)
        for result in (only_host, only_key):
            self.assertNotIn(JUMP_HOST, result.log)
            self.assertNotIn(JUMP_KEY, result.log)
            self.assertNotIn("hosts_digest", result.outputs)
        self.assertEqual(self.validate().code, 0)
        self.assertEqual(self.validate(JUMP_HOST="", JUMP_KEY="").code, 0)

    def test_a_dry_run_still_needs_both_or_neither(self) -> None:
        stub = {"DRY_RUN": "true", "DRY_RUN_STUB": "stub/host.sh"}
        self.assertNotEqual(self.validate(JUMP_KEY="", **stub).code, 0)
        self.assertNotEqual(self.validate(JUMP_HOST="", **stub).code, 0)
        self.assertEqual(self.validate(**stub).code, 0)

    # Held in one place because the apply step holds the jump host to the same
    # form (ApplyJumpTests uses this list too).
    MALFORMED_JUMP_HOSTS = [
            "gateway.example",
            "@gateway.example",
            "hop@",
            "hop",
            "Hop@gateway.example",
            "1hop@gateway.example",
            "-hop@gateway.example",
            "hop@@gateway.example",
            "hop@gate@way.example",
            "a" * 33 + "@gateway.example",
            "hop@" + "a" * 254,
            "hop@-gateway.example",
            "hop@gateway.example-",
            "hop@gateway.example.",
            "hop@.gateway.example",
            "hop@gateway_example",
            "hop@gateway.example:2222",
            "hop@[::1]",
            "hop@gateway.example/",
            "hop@gateway.example#",
            "hop@gateway.example;id",
            "hop@gateway.example&id",
            "hop@gateway.example|id",
            "hop@$(id)",
            "hop@`id`",
            "hop@gateway.example,other@elsewhere.example",
            "hop@gateway.example'",
            'hop@gateway.example"',
            "hop@gateway.example\\",
            "hop@gateway.example%h",
            "hop@gateway.example*",
            "ho p@gateway.example",
            "hop@gate way.example",
            " hop@gateway.example",
            "hop@gateway.example ",
            "hop@gateway.example\t",
            "hop@gateway.example\r",
            "hop@gateway.example\n",
            "\nhop@gateway.example",
            "hop@gateway.example\nHost *",
            "hop@gateway.example\n  ProxyCommand touch /tmp/pwned",
            "hop@gateway.example\nhop@second.example",
            "hop@gateway.example\n  IdentityFile /root/.ssh/id_ed25519",
            "hop@gateway.example trailing",
            "-oProxyCommand=x@h",
            "-oProxyCommand=touch@pwned",
            "hop@gateway.example -oProxyCommand=x",
            "hop\n  Host *@gateway.example",
    ]

    def test_a_malformed_jump_host_fails_the_validate_step_and_is_never_echoed(self) -> None:
        for value in self.MALFORMED_JUMP_HOSTS:
            with self.subTest(jump_host=repr(value)):
                result = self.validate(JUMP_HOST=value)
                self.assertNotEqual(result.code, 0)
                self.assertRegex(result.log, r"::error::.*jump-host")
                for line in value.splitlines():
                    if line.strip():
                        self.assertNotIn(line.strip(), result.log)

    def test_a_well_formed_jump_host_passes_in_the_same_forms_the_hosts_input_allows(self) -> None:
        for value in ("hop@gateway.example", "a@b", "_svc-1@Gateway.EXAMPLE", "a" * 32 + "@" + "b" * 63 + ".example"):
            with self.subTest(jump_host=value):
                self.assertEqual(self.validate(JUMP_HOST=value).code, 0)

    def test_the_jump_host_is_checked_with_the_regular_expression_of_the_hosts_input(self) -> None:
        validate_text = action_step("validate")["run"]
        patterns = re.findall(r"'(\^\[a-z_\][^']*)'", validate_text)
        self.assertEqual(len(patterns), 1, "one home for the user@host expression")
        self.assertRegex(validate_text, r'grep -Eq "\$destination_pattern"')
        # The first hop, the hosts lines and the second hop.
        self.assertEqual(validate_text.count("$destination_pattern"), 3)

    def test_the_jump_inputs_default_to_empty_and_their_descriptions_say_where_the_host_key_goes(self) -> None:
        inputs = ACTION_DOC["inputs"]
        for name in ("jump-host", "jump-key"):
            self.assertEqual(inputs[name]["default"], "", name)
            self.assertIs(inputs[name]["required"], False, name)
        self.assertIn("known-hosts", inputs["jump-host"]["description"])
        self.assertIn("pass it from a secret", inputs["jump-key"]["description"].lower())
        self.assertIn("pass it from a secret", inputs["jump-host"]["description"].lower())

    def test_with_no_jump_the_ssh_argv_the_files_and_the_removals_are_exactly_what_they_were(self) -> None:
        sandbox = self.sandbox()
        sandbox.stub("rm", RM_STUB)
        result = sandbox.run(action_step("check"), check_env())
        self.assertEqual(result.code, 0, result.log)
        for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_TWO)):
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA))
            self.assertNotIn("-F", call.split(" "))
            self.assertNotIn("ProxyJump", call)
        self.assertEqual(set(self.seen(sandbox, "files.log").splitlines()), {"-rw------- id.pub", "-rw------- known_hosts"})
        self.assertFalse((sandbox.stubs / "config.copy").exists())
        self.assertFalse((sandbox.stubs / f"{JUMP_ALIAS}.key").exists())
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["id.pub", "known_hosts"])
        self.assertEqual(sorted(path.name for path in (sandbox.temp / "ansible-plan").iterdir() if not path.suffix), [])
        self.assertEqual(logged(sandbox, "leaks.log"), [])

    def test_the_key_and_the_config_are_private_while_ssh_runs_and_removed_after_every_way_out(self) -> None:
        def broken_date(sandbox: Sandbox) -> None:
            sandbox.stub("date", "#!/usr/bin/env bash\nexit 1\n")

        def dropped(sandbox: Sandbox) -> None:
            sandbox.host(HOST_ONE, 255, "", "ssh: connect to host gateway.example port 22: refused\n")

        cases = {
            "every host answered": (None, 0, True),
            "the jump dropped the connection": (dropped, 0, True),
            "the step stopped on a failing command after the files were written": (broken_date, 1, False),
        }
        for name, (prepare, code, asked) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                if prepare:
                    prepare(sandbox)
                result = self.jump_check(sandbox)
                self.assertEqual(result.code, code, result.log)
                if asked:
                    modes = set(self.seen(sandbox, "files.log").splitlines())
                    self.assertEqual(
                        modes,
                        {f"-rw------- {name}" for name in ("id.pub", "known_hosts", "jump_id.pub", "jump_config")},
                    )
                    self.assertEqual(logged(sandbox, "leaks.log"), [])
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), ["id.pub", "jump_config", "jump_id.pub", "known_hosts"], removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                for leftover in ("id.pub", "known_hosts", "jump_id.pub", "jump_config"):
                    self.assertFalse((sandbox.temp / "ansible-plan" / leftover).exists(), leftover)
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_a_dry_run_with_a_jump_writes_no_key_and_no_config_and_never_calls_ssh(self) -> None:
        sandbox = self.sandbox()
        values = check_env(
            DRY_RUN="true",
            DRY_RUN_STUB="stub/host.sh",
            WORKING_DIRECTORY=".github/fixtures/ansible-gated-apply",
            HOSTS="ci@first-stub-host\n",
            SSH_KEY="",
            KNOWN_HOSTS="",
            JUMP_HOST=JUMP_HOST,
            JUMP_KEY=JUMP_KEY,
        )
        sandbox.stub("rm", RM_STUB)
        result = sandbox.run(action_step("check"), values)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertEqual(sandbox.removals(), [])
        self.assertEqual([path.name for path in (sandbox.temp / "ansible-plan").iterdir() if not path.suffix], [])

    def test_a_failing_jump_is_reported_as_unreachable_and_no_name_reaches_any_output(self) -> None:
        refusal = f"ssh_exchange_identification: Connection closed by {JUMP_HOST} (gateway.example) while reaching host-one\n"
        sandbox = self.sandbox()
        sandbox.host(HOST_ONE, 255, "", refusal)
        sandbox.host(HOST_TWO, 255, "", refusal)
        checked = self.jump_check(sandbox)
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, FAIL_ON_CHANGES="true"))
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["outcome"], "unreachable")
        self.assertEqual(result.outputs["detail"], "unreachable (2)")
        self.assertIn("| host 1 | unreachable | the SSH connection failed (exit 255) |", result.summary)
        everything = checked.log + result.log + result.summary + self.seen(sandbox, "../github-output")
        for name in ("hop", "gateway", JUMP_HOST, "host-one", "host-two", JUMP_KEY, CHECK_KEY):
            self.assertNotIn(name, everything, name)

    def test_the_jump_host_is_replaced_in_a_host_text_that_reaches_the_summary(self) -> None:
        sandbox = self.sandbox()
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, f"warning: relayed by {JUMP_HOST} and gateway.example\n+greeting = NEW\n")
        self.assertEqual(self.jump_check(sandbox).code, 0)
        result = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("+greeting = NEW", result.summary)
        self.assertIn("relayed by the jump host and the jump host", result.summary)
        for name in ("gateway", JUMP_HOST):
            self.assertNotIn(name, result.summary + result.log)

    def test_no_step_of_a_jump_run_prints_the_jump_host(self) -> None:
        sandbox = self.sandbox()
        validated = self.validate()
        checked = self.jump_check(sandbox)
        reported = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST))
        for result in (validated, checked, reported):
            self.assertEqual(result.code, 0, result.log)
            for name in ("gateway", "hop@", JUMP_KEY):
                self.assertNotIn(name, result.log + result.summary)

    def test_the_alias_of_the_hop_is_not_a_name_the_hosts_input_can_hold(self) -> None:
        result = Sandbox(self).run(action_step("validate"), composite_validate_env(HOSTS=f"deploy@{JUMP_ALIAS}\n"))
        self.assertNotEqual(result.code, 0, "a target named like the alias would select the hop stanza")


APPLY_KEY = "FAKE_APPLY_KEY_BODY_LINE_ONE_5555555555"
JUMP_FILES = ("id.pub", "known_hosts", "jump_id.pub", "jump_config")


class ApplyJumpTests(unittest.TestCase):
    """The optional jump hop in the apply step: its argv, config, keys, refusals, silence, and parity with the action."""

    def sandbox(self, hosts: bool = True) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP_SSH_STUB)
        if hosts:
            for dest in (HOST_ONE, HOST_TWO):
                sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        return sandbox

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"SSH_KEY": APPLY_KEY, **changes}
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values))

    def jump_apply(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, **changes}
        return self.apply(sandbox, **values)

    def seen(self, sandbox: Sandbox, name: str) -> str:
        return (sandbox.stubs / name).read_text()

    def test_the_apply_key_is_refused_as_the_second_hop_key_before_any_file_or_host(self) -> None:
        sandbox = self.sandbox()
        result = self.jump_apply(sandbox, JUMP2_HOST=JUMP2_HOST, JUMP2_KEY=APPLY_KEY, JUMP2_HOSTS=f"{HOST_TWO}\n")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("ssh_jump2_key is the same as this job's own key", result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertFalse((sandbox.temp / "ansible-apply").exists(), "no file is written before the check")
        for value in (APPLY_KEY, JUMP2_KEY, JUMP_KEY):
            self.assertNotIn(value, result.log + result.summary, value)

    def test_a_jump_adds_the_config_file_and_the_proxy_jump_option_after_the_unchanged_options(self) -> None:
        sandbox = self.sandbox()
        result = self.jump_apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 4)
        work = sandbox.temp / "ansible-apply"
        for call in calls:
            tokens = call.split(" ")
            dest = tokens[-2]
            self.assertEqual(tokens[tokens.index("-F") + 1], f"{work}/jump_config", call)
            tokens[tokens.index("-F") + 1] = "CONFIG"
            named = ssh_call_with_paths_named(" ".join(tokens))
            plain = expected_ssh_call(dest, SHA)
            self.assertEqual(named, plain[:-3] + ["-F", "CONFIG", "-o", f"ProxyJump={JUMP_ALIAS}"] + plain[-3:], call)

    def test_the_config_file_is_exactly_one_stanza_for_the_hop(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_apply(sandbox).code, 0)
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(sandbox.temp / "ansible-apply"))

    def test_the_hop_has_its_own_strict_options_in_the_apply_too(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_apply(sandbox).code, 0)
        lines = {line.strip() for line in self.seen(sandbox, "config.copy").splitlines()}
        work = sandbox.temp / "ansible-apply"
        for option in (
            "IdentitiesOnly yes",
            "BatchMode yes",
            "StrictHostKeyChecking yes",
            f"UserKnownHostsFile {work}/known_hosts",
            "GlobalKnownHostsFile /dev/null",
            "ConnectTimeout 30",
            "ServerAliveInterval 30",
            "ForwardAgent no",
            "ClearAllForwardings yes",
            f"IdentityFile {work}/jump_id.pub",
        ):
            with self.subTest(option=option):
                self.assertIn(option, lines, f"the hop stanza lacks {option!r}")

    def test_the_apply_key_is_never_offered_to_the_gateway_and_the_jump_key_never_to_a_target(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.jump_apply(sandbox).code, 0)
        work = sandbox.temp / "ansible-apply"
        config = self.seen(sandbox, "config.copy")
        identities = re.findall(r"(?m)^\s*IdentityFile (\S+)$", config)
        self.assertEqual(identities, [f"{work}/jump_id.pub"], "the hop names the jump key file and no other")
        self.assertNotIn(f"{work}/id.pub\n", config)
        self.assertNotIn(APPLY_KEY, config)
        self.assertEqual(self.seen(sandbox, f"{JUMP_ALIAS}.key"), JUMP_KEY + "\n", "the agent offered the jump key to the hop")
        for dest in (HOST_ONE, HOST_TWO):
            self.assertEqual(offered(sandbox, dest), APPLY_KEY + "\n", "the agent offered the apply key to the target")
        self.assertNotIn(APPLY_KEY, self.seen(sandbox, f"{JUMP_ALIAS}.key"))
        self.assertNotIn(JUMP_KEY, offered(sandbox, HOST_ONE))
        self.assertEqual(logged(sandbox, "leaks.log"), [])
        for call in sandbox.ssh_log():
            tokens = call.split(" ")
            self.assertEqual(tokens.count("-i"), 1, call)
            self.assertEqual(tokens[tokens.index("-i") + 1], f"{work}/id.pub", call)
            self.assertNotIn("jump_id", call)
            self.assertNotIn(JUMP_KEY, call)

    def test_the_keys_and_the_config_are_private_while_ssh_runs_and_removed_on_every_way_out(self) -> None:
        cases = {
            "every host applied and clean": (0, (10, APPLIED, ""), (0, UNCHANGED, "")),
            "the first host refused": (1, (20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"), ""), None),
            "the first host was busy": (1, (21, summary_line("busy", 21, "apply", "@SHA@", 0), ""), None),
            "the connection was dropped": (1, (255, "", ""), None),
            "the answer was not a summary line": (1, (10, "nothing\n", ""), None),
            "the second run changed something": (1, (10, APPLIED, ""), (10, APPLIED, "")),
        }
        for name, (code, first, second) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                sandbox.host(HOST_ONE, first[0], first[1], first[2], second=second)
                result = self.jump_apply(sandbox)
                self.assertEqual(result.code, code, result.log)
                modes = set(self.seen(sandbox, "files.log").splitlines())
                self.assertEqual(modes, {f"-rw------- {file}" for file in JUMP_FILES})
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), ["host.err", "id.pub", "jump_config", "jump_id.pub", "known_hosts"], removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                for leftover in JUMP_FILES:
                    self.assertFalse((sandbox.temp / "ansible-apply" / leftover).exists(), f"{name}: {leftover}")
                self.assertEqual(logged(sandbox, "leaks.log"), [])
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_only_one_of_the_two_secrets_fails_before_any_file_or_host_and_names_the_missing_one(self) -> None:
        cases = (
            (JUMP_HOST, "", "ssh_jump_host", "ssh_jump_key"),
            ("", JUMP_KEY, "ssh_jump_key", "ssh_jump_host"),
        )
        for host, key, given, missing in cases:
            with self.subTest(missing=missing):
                sandbox = self.sandbox()
                result = self.apply(sandbox, JUMP_HOST=host, JUMP_KEY=key)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn(f"::error::{given} is set but {missing} is empty", result.log)
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertFalse((sandbox.temp / "ansible-apply").exists(), "no file is written before the check")
                for value in (JUMP_HOST, JUMP_KEY, APPLY_KEY):
                    self.assertNotIn(value, result.log + result.summary)

    def test_a_malformed_jump_host_fails_before_any_file_or_host_and_is_never_echoed(self) -> None:
        for value in SshJumpTests.MALFORMED_JUMP_HOSTS:
            with self.subTest(jump_host=repr(value)):
                sandbox = self.sandbox()
                result = self.jump_apply(sandbox, JUMP_HOST=value)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertRegex(result.log, r"::error::.*ssh_jump_host")
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertFalse((sandbox.temp / "ansible-apply").exists())
                for line in value.splitlines():
                    if line.strip():
                        self.assertNotIn(line.strip(), result.log)

    def test_a_well_formed_jump_host_is_accepted_in_the_forms_the_hosts_secret_allows(self) -> None:
        for value in ("hop@gateway.example", "a@b", "_svc-1@Gateway.EXAMPLE", "a" * 32 + "@" + "b" * 63 + ".example"):
            with self.subTest(jump_host=value):
                self.assertEqual(self.jump_apply(self.sandbox(), JUMP_HOST=value).code, 0)

    def test_the_missing_apply_key_and_known_hosts_are_still_refused_first_with_a_jump_set(self) -> None:
        for change, message in (
            ({"SSH_KEY": ""}, "The ssh_apply_key secret is empty."),
            ({"KNOWN_HOSTS": ""}, "The ssh_known_hosts secret is empty."),
        ):
            with self.subTest(change=message):
                sandbox = self.sandbox()
                result = self.jump_apply(sandbox, **change)
                self.assertNotEqual(result.code, 0)
                self.assertIn(message, result.log)
                self.assertEqual(sandbox.ssh_log(), [])

    def test_with_no_jump_the_ssh_argv_the_files_and_the_removals_are_exactly_what_they_were(self) -> None:
        sandbox = self.sandbox()
        sandbox.stub("rm", RM_STUB)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 4)
        for call in calls:
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(call.split(" ")[-2], SHA))
            self.assertNotIn("-F", call.split(" "))
            self.assertNotIn("ProxyJump", call)
        self.assertEqual(set(self.seen(sandbox, "files.log").splitlines()), {"-rw------- id.pub", "-rw------- known_hosts"})
        self.assertFalse((sandbox.stubs / "config.copy").exists())
        self.assertFalse((sandbox.stubs / f"{JUMP_ALIAS}.key").exists())
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["host.err", "id.pub", "known_hosts"])
        self.assertEqual(logged(sandbox, "leaks.log"), [])
        self.assertEqual(sorted(path.name for path in (sandbox.temp / "ansible-apply").iterdir()), [])

    def assert_silent(self, *texts: str) -> None:
        everything = "\n".join(texts)
        for name in ("gateway", "hop@", JUMP_HOST, JUMP_KEY, APPLY_KEY, HOST_ONE, "host-one"):
            self.assertNotIn(name, everything, name)

    def test_the_jump_host_and_keys_reach_neither_the_log_nor_the_summary_of_a_successful_apply(self) -> None:
        sandbox = self.sandbox()
        noise = f"relayed by {JUMP_HOST} (gateway.example) while reaching host-one\n"
        for dest in (HOST_ONE, HOST_TWO):
            sandbox.host(dest, 10, APPLIED, noise, second=(0, UNCHANGED, noise))
        result = self.jump_apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 1: applied, then a second run that changed nothing.", result.summary)
        self.assert_silent(result.log, result.summary)

    def test_the_jump_host_and_keys_reach_neither_the_log_nor_the_summary_of_a_refused_apply(self) -> None:
        sandbox = self.sandbox()
        noise = f"refused via {JUMP_HOST} (gateway.example)\n"
        sandbox.host(HOST_ONE, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"), noise)
        result = self.jump_apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("reason rollback", result.log)
        self.assert_silent(result.log, result.summary)

    def test_a_failing_jump_fails_the_apply_as_a_dropped_connection_and_names_no_host_or_jump(self) -> None:
        sandbox = self.sandbox()
        noise = f"ssh_exchange_identification: Connection closed by {JUMP_HOST} (gateway.example) while reaching host-one\n"
        sandbox.host(HOST_ONE, 255, "", noise)
        result = self.jump_apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("Host 1, apply: the SSH connection failed (exit 255).", result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 1)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)
        self.assert_silent(result.log, result.summary)

    def test_the_apply_step_writes_the_same_config_and_key_as_the_action_for_the_same_jump(self) -> None:
        planned = Sandbox(self)
        planned.stub("ssh", JUMP_SSH_STUB)
        planned.host(HOST_ONE, 0, CLEAN)
        planned.host(HOST_TWO, 0, CLEAN)
        checked = planned.run(action_step("check"), check_env(SSH_KEY=APPLY_KEY, JUMP_HOST=JUMP_HOST, JUMP_KEY=JUMP_KEY))
        self.assertEqual(checked.code, 0, checked.log)
        applied = self.sandbox()
        self.assertEqual(self.jump_apply(applied).code, 0)

        def named(box: Sandbox, directory: str, text: str) -> str:
            return text.replace(str(box.temp / directory), "@DIR@")

        plan_config = named(planned, "ansible-plan", self.seen(planned, "config.copy"))
        apply_config = named(applied, "ansible-apply", self.seen(applied, "config.copy"))
        self.assertIn("IdentityFile @DIR@/jump_id.pub\n", plan_config, "the directory name was normalised")
        self.assertEqual(plan_config, apply_config)
        self.assertEqual(self.seen(planned, f"{JUMP_ALIAS}.key"), self.seen(applied, f"{JUMP_ALIAS}.key"))

        def tail(box: Sandbox, directory: str) -> list[str]:
            tokens = named(box, directory, box.ssh_log()[0]).split(" ")
            return tokens[tokens.index("-F"):]

        self.assertEqual(tail(planned, "ansible-plan"), tail(applied, "ansible-apply"))
        self.assertEqual(tail(applied, "ansible-apply")[:4], ["-F", "@DIR@/jump_config", "-o", f"ProxyJump={JUMP_ALIAS}"])

    def test_the_stanza_the_destination_pattern_and_the_trap_in_the_apply_step_equal_the_actions(self) -> None:
        action_text = action_step("check")["run"]
        apply_text = find_step_named("apply", "Apply on each host")["run"]

        def normal(text: str) -> str:
            # The apply step's trap also removes the files the host's error output and its wrapper tail go to;
            # the action's plan step has no such files in its trap.
            text = text.replace(' "$work/host.err" "$work"/host.err.* "$work"/host.tail.*', "")
            return text.replace("$plan_dir", "$DIR").replace("$work", "$DIR")

        def stanza(text: str) -> list[str]:
            lines = [line.strip() for line in text.splitlines()]
            return [normal(line) for line in lines if line.startswith(("printf 'Host jump_hop", "printf '  "))]

        in_action = stanza(action_text)
        # Two stanzas of 13 lines: the first hop and the second hop.
        self.assertEqual(len(in_action), 26, in_action)
        self.assertEqual(in_action[0], "printf 'Host jump_hop\\n'")
        self.assertEqual(in_action[13], "printf 'Host jump_hop2\\n'")
        self.assertEqual(stanza(apply_text), in_action)

        action_patterns = re.findall(r"destination_pattern='([^']*)'", action_step("validate")["run"])
        apply_patterns = re.findall(r"destination_pattern='([^']*)'", apply_text)
        self.assertEqual(len(action_patterns), 1)
        self.assertEqual(apply_patterns, action_patterns)

        def lines_with(text: str, fragment: str) -> list[str]:
            return [normal(line.strip()) for line in text.splitlines() if fragment in line]

        # The trap that adds the jump files and the option that selects the hop.
        for fragment in ("trap 'stop_agent; rm -f", "-o ProxyJump=jump_hop", "load_key jump_id ", "load_key jump2_id ", "=ProxyJump=jump_hop,jump_hop2", "ssh_args_two=("):
            with self.subTest(line=fragment):
                in_action = lines_with(action_text, fragment)
                self.assertGreaterEqual(len(in_action), 1, fragment)
                self.assertEqual(lines_with(apply_text, fragment), in_action)


JUMP2_HOST = "relay@edge-t.example"
JUMP2_KEY = "FAKE_JUMP2_KEY_BODY_LINE_ONE_1357913579"
JUMP2_ALIAS = "jump_hop2"
HOST_THREE = "deploy@host-three"
TWO_HOP_CHAIN = f"{JUMP_ALIAS},{JUMP2_ALIAS}"
JUMP2_FILES = ("id.pub", "known_hosts", "jump_id.pub", "jump_config", "jump2_id.pub")

# The stand-in for ssh that knows the network. A host behind the second gateway
# (host-three) is reached only by the chain of both hops. See
# test_ansible_gated_apply.comments.md, block 11.
TOPOLOGY = """
chain=""
for argument in "$@"; do
  case "$argument" in ProxyJump=*) chain="${argument#ProxyJump=}" ;; esac
done
case "$chain" in *jump_hop2*) echo "$dest" >> "$STUB_DIR/gateway2.log" ;; esac
if [ "$dest" = "deploy@host-three" ]; then wanted="jump_hop,jump_hop2"; else wanted="jump_hop"; fi
if [ "$chain" != "$wanted" ]; then
  echo "ssh: no route to the destination by this chain" >&2
  exit 255
fi
"""
JUMP2_SSH_STUB = JUMP_SSH_STUB.replace('count_file="$STUB_DIR/$dest.count"', TOPOLOGY + 'count_file="$STUB_DIR/$dest.count"', 1)
assert JUMP2_SSH_STUB != JUMP_SSH_STUB

# The names the apply step and the workflow secrets give the action's inputs.
INPUT_TO_SECRET = (
    ("jump2-hosts", "ssh_jump2_hosts"),
    ("jump2-host", "ssh_jump2_host"),
    ("jump2-key", "ssh_jump2_key"),
    ("jump-host", "ssh_jump_host"),
    ("jump-key", "ssh_jump_key"),
)


def secret_names(text: str) -> str:
    for name, secret in INPUT_TO_SECRET:
        text = text.replace(name, secret)
    return text


def jump2_config(plan: Path) -> str:
    """The exact text the action adds to the config file for the second hop."""
    return (
        f"Host {JUMP2_ALIAS}\n"
        "  HostName edge-t.example\n"
        "  User relay\n"
        f"  IdentityFile {plan}/jump2_id.pub\n"
        "  IdentitiesOnly yes\n"
        "  BatchMode yes\n"
        "  StrictHostKeyChecking yes\n"
        f"  UserKnownHostsFile {plan}/known_hosts\n"
        "  GlobalKnownHostsFile /dev/null\n"
        "  ConnectTimeout 30\n"
        "  ServerAliveInterval 30\n"
        "  ForwardAgent no\n"
        "  ClearAllForwardings yes\n"
    )


def two_hop_values(**changes: str) -> dict[str, str]:
    values = {
        "HOSTS": f"{HOST_ONE}\n{HOST_TWO}\n{HOST_THREE}\n",
        "JUMP_HOST": JUMP_HOST,
        "JUMP_KEY": JUMP_KEY,
        "JUMP2_HOST": JUMP2_HOST,
        "JUMP2_KEY": JUMP2_KEY,
        "JUMP2_HOSTS": f"{HOST_THREE}\n",
    }
    values.update(changes)
    return values


def chain_of(call: str) -> str:
    return next(token for token in call.split(" ") if token.startswith("ProxyJump=")).removeprefix("ProxyJump=")


def gateway2_calls(sandbox: Sandbox) -> list[str]:
    path = sandbox.stubs / "gateway2.log"
    return path.read_text().splitlines() if path.exists() else []


# What each refusal of the second hop is, as the action words it. The apply step
# words the same refusals with the secret names (secret_names), and holds the same
# cases. Each is a change to two_hop_values.
SECOND_HOP_REFUSALS: dict[str, tuple[dict[str, str], str]] = {
    "a host with no key and no list": ({"JUMP2_KEY": "", "JUMP2_HOSTS": ""}, "jump2-host is set but jump2-key is empty"),
    "a key with no host and no list": ({"JUMP2_HOST": "", "JUMP2_HOSTS": ""}, "jump2-key is set but jump2-host is empty"),
    "a host and a list with no key": ({"JUMP2_KEY": ""}, "jump2-host is set but jump2-key is empty"),
    "a key and a list with no host": ({"JUMP2_HOST": ""}, "jump2-key is set but jump2-host is empty"),
    "a list with no second hop at all": ({"JUMP2_HOST": "", "JUMP2_KEY": ""}, "jump2-hosts is set but there is no second hop"),
    "a host and a key with an empty list": ({"JUMP2_HOSTS": ""}, "jump2-hosts is empty"),
    "a second hop without the first hop": ({"JUMP_HOST": "", "JUMP_KEY": ""}, "A second hop needs jump-host and jump-key"),
    "a listed host that is not a host": ({"JUMP2_HOSTS": "deploy@host-four\n"}, "is not in the hosts list"),
    "a listed host with a command after it": ({"JUMP2_HOSTS": f"{HOST_THREE};id\n"}, "is not in the hosts list"),
    "two hosts on one line": ({"JUMP2_HOSTS": f"{HOST_THREE} {HOST_ONE}\n"}, "is not in the hosts list"),
    "a listed host twice": ({"JUMP2_HOSTS": f"{HOST_THREE}\n{HOST_THREE}\n"}, "is listed twice"),
    "only blank lines": ({"JUMP2_HOSTS": "\n\n"}, "lists no host"),
    "the second hop's own address": (
        {"HOSTS": f"{HOST_ONE}\n{HOST_THREE}\ndeploy@edge-t.example\n", "JUMP2_HOSTS": "deploy@edge-t.example\n"},
        "address of the second hop itself",
    ),
    "the second hop's own address in capitals": (
        {"HOSTS": f"{HOST_ONE}\n{HOST_THREE}\ndeploy@EDGE-T.Example\n", "JUMP2_HOSTS": "deploy@EDGE-T.Example\n"},
        "address of the second hop itself",
    ),
    "the first hop's key as the second hop's": ({"JUMP2_KEY": JUMP_KEY}, "jump2-key is the same as jump-key"),
}


class SshJump2Tests(unittest.TestCase):
    """The second hop in the action: its argv, its config, its keys, its silence and its refusals."""

    def sandbox(self) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP2_SSH_STUB)
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            sandbox.host(dest, 0, CLEAN)
        return sandbox

    def check(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(action_step("check"), check_env(**two_hop_values(**changes)))

    def validate(self, **changes: str) -> Result:
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**two_hop_values(**changes)))

    def seen(self, sandbox: Sandbox, name: str) -> str:
        return (sandbox.stubs / name).read_text()

    def named_call(self, sandbox: Sandbox, call: str) -> list[str]:
        plan = sandbox.temp / "ansible-plan"
        tokens = call.split(" ")
        self.assertEqual(tokens[tokens.index("-F") + 1], f"{plan}/jump_config", call)
        tokens[tokens.index("-F") + 1] = "CONFIG"
        return ssh_call_with_paths_named(" ".join(tokens))

    def test_a_listed_host_is_called_through_both_hops(self) -> None:
        sandbox = self.sandbox()
        result = self.check(sandbox)
        self.assertEqual(result.code, 0, result.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 3)
        plain = expected_ssh_call(HOST_THREE, SHA)
        self.assertEqual(
            self.named_call(sandbox, calls[2]),
            plain[:-3] + ["-F", "CONFIG", "-o", f"ProxyJump={TWO_HOP_CHAIN}"] + plain[-3:],
            calls[2],
        )
        reported = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, JUMP2_HOST=JUMP2_HOST))
        self.assertEqual(reported.code, 0, reported.log)
        self.assertEqual(reported.outputs["outcome"], "ok")

    def test_only_listed_hosts_get_the_two_hop_chain(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.check(sandbox).code, 0)
        calls = sandbox.ssh_log()
        for call, dest in zip(calls[:2], (HOST_ONE, HOST_TWO)):
            plain = expected_ssh_call(dest, SHA)
            self.assertEqual(
                self.named_call(sandbox, call),
                plain[:-3] + ["-F", "CONFIG", "-o", f"ProxyJump={JUMP_ALIAS}"] + plain[-3:],
                call,
            )
            self.assertNotIn(JUMP2_ALIAS, call)
        self.assertEqual(gateway2_calls(sandbox), [HOST_THREE])
        # In the stand-in's network the second gateway refuses a host of the first hop,
        # so a chain widened to every host leaves a host unreachable in the report.
        reported = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, JUMP2_HOST=JUMP2_HOST))
        self.assertEqual(reported.code, 0, reported.log)
        self.assertEqual(reported.outputs["has_changes"], "false")

    def test_a_second_hop_listed_with_no_hop_set_fails_closed_even_if_validation_were_skipped(self) -> None:
        sandbox = self.sandbox()
        result = self.check(sandbox, JUMP2_HOST="", JUMP2_KEY="")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertNotIn(HOST_THREE, "".join(sandbox.ssh_log()))
        self.assertEqual(gateway2_calls(sandbox), [])

    def test_a_listed_host_the_second_hop_cannot_reach_is_unreachable_and_fails_the_report(self) -> None:
        sandbox = self.sandbox()
        sandbox.host(HOST_THREE, 255, "", "ssh: connect to host edge-t.example port 22: refused\n")
        checked = self.check(sandbox)
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, JUMP2_HOST=JUMP2_HOST, FAIL_ON_CHANGES="true"))
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["outcome"], "unreachable")
        self.assertEqual(result.outputs["detail"], "unreachable (1)")
        everything = checked.log + result.log + result.summary
        for name in ("edge-t", "relay@", JUMP2_HOST, JUMP2_KEY, "host-three"):
            self.assertNotIn(name, everything, name)

    def test_the_config_file_is_the_first_stanza_then_one_stanza_for_the_second_hop(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.check(sandbox).code, 0)
        plan = sandbox.temp / "ansible-plan"
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(plan, extra=jump2_config(plan)))

    def test_the_second_hop_has_its_own_strict_options_and_its_own_key_file(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.check(sandbox).code, 0)
        plan = sandbox.temp / "ansible-plan"
        config = self.seen(sandbox, "config.copy")
        second = config[config.index(f"Host {JUMP2_ALIAS}"):]
        lines = {line.strip() for line in second.splitlines()}
        for option in (
            "IdentitiesOnly yes",
            "BatchMode yes",
            "StrictHostKeyChecking yes",
            f"UserKnownHostsFile {plan}/known_hosts",
            "GlobalKnownHostsFile /dev/null",
            "ConnectTimeout 30",
            "ServerAliveInterval 30",
            "ForwardAgent no",
            "ClearAllForwardings yes",
            f"IdentityFile {plan}/jump2_id.pub",
        ):
            with self.subTest(option=option):
                self.assertIn(option, lines, f"the second hop stanza lacks {option!r}")
        self.assertEqual(re.findall(r"(?m)^\s*IdentityFile (\S+)$", second), [f"{plan}/jump2_id.pub"])
        self.assertEqual(re.findall(r"(?m)^\s*IdentityFile (\S+)$", config), [f"{plan}/jump_id.pub", f"{plan}/jump2_id.pub"])

    def test_each_key_is_offered_to_its_own_hop_only_and_none_reaches_an_argv(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.check(sandbox).code, 0)
        self.assertEqual(self.seen(sandbox, f"{JUMP2_ALIAS}.key"), JUMP2_KEY + "\n")
        self.assertEqual(self.seen(sandbox, f"{JUMP_ALIAS}.key"), JUMP_KEY + "\n")
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            self.assertEqual(offered(sandbox, dest), CHECK_KEY + "\n", dest)
        for other in (offered(sandbox, HOST_ONE), self.seen(sandbox, f"{JUMP_ALIAS}.key"), self.seen(sandbox, "config.copy")):
            self.assertNotIn(JUMP2_KEY, other)
        for other in (offered(sandbox, HOST_ONE), self.seen(sandbox, f"{JUMP2_ALIAS}.key")):
            self.assertNotIn(JUMP_KEY, other)
        self.assertNotIn(CHECK_KEY, self.seen(sandbox, f"{JUMP2_ALIAS}.key"))
        self.assertEqual(logged(sandbox, "leaks.log"), [])
        for call in sandbox.ssh_log():
            tokens = call.split(" ")
            self.assertEqual(tokens.count("-i"), 1, call)
            self.assertNotIn("jump2_id", call)
            for key in (JUMP2_KEY, JUMP_KEY, CHECK_KEY):
                self.assertNotIn(key, call)

    def test_the_second_key_and_the_config_are_private_while_ssh_runs_and_removed_after_every_way_out(self) -> None:
        def broken_date(sandbox: Sandbox) -> None:
            sandbox.stub("date", "#!/usr/bin/env bash\nexit 1\n")

        def dropped(sandbox: Sandbox) -> None:
            sandbox.host(HOST_THREE, 255, "", "ssh: connect to host edge-t.example port 22: refused\n")

        cases = {
            "every host answered": (None, 0, True),
            "the second hop dropped the connection": (dropped, 0, True),
            "the step stopped on a failing command after the files were written": (broken_date, 1, False),
        }
        for name, (prepare, code, asked) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                if prepare:
                    prepare(sandbox)
                result = self.check(sandbox)
                self.assertEqual(result.code, code, result.log)
                if asked:
                    self.assertEqual(set(self.seen(sandbox, "files.log").splitlines()), {f"-rw------- {file}" for file in JUMP2_FILES})
                    self.assertEqual(logged(sandbox, "leaks.log"), [])
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), sorted(JUMP2_FILES), removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                for leftover in JUMP2_FILES:
                    self.assertFalse((sandbox.temp / "ansible-plan" / leftover).exists(), leftover)
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_a_dry_run_with_a_second_hop_writes_no_key_and_no_config_and_never_calls_ssh(self) -> None:
        sandbox = self.sandbox()
        sandbox.stub("rm", RM_STUB)
        values = check_env(
            **two_hop_values(
                DRY_RUN="true",
                DRY_RUN_STUB="stub/host.sh",
                WORKING_DIRECTORY=".github/fixtures/ansible-gated-apply",
                HOSTS="ci@first-stub-host\n",
                SSH_KEY="",
                KNOWN_HOSTS="",
                JUMP2_HOSTS="ci@first-stub-host\n",
            )
        )
        result = sandbox.run(action_step("check"), values)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertEqual(sandbox.removals(), [])
        self.assertEqual([path.name for path in (sandbox.temp / "ansible-plan").iterdir() if not path.suffix], [])

    def test_with_the_first_hop_alone_nothing_of_the_second_is_written_or_removed(self) -> None:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP2_SSH_STUB)
        sandbox.stub("rm", RM_STUB)
        for dest in (HOST_ONE, HOST_TWO):
            sandbox.host(dest, 0, CLEAN)
        result = sandbox.run(action_step("check"), check_env(JUMP_HOST=JUMP_HOST, JUMP_KEY=JUMP_KEY))
        self.assertEqual(result.code, 0, result.log)
        plan = sandbox.temp / "ansible-plan"
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(plan))
        self.assertFalse((sandbox.stubs / f"{JUMP2_ALIAS}.key").exists())
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["id.pub", "jump_config", "jump_id.pub", "known_hosts"])
        self.assertEqual(gateway2_calls(sandbox), [])

    def test_the_second_hops_name_is_replaced_in_a_host_text_that_reaches_the_summary(self) -> None:
        sandbox = self.sandbox()
        noise = f"warning: relayed by {JUMP_HOST} then {JUMP2_HOST} and edge-t.example\n+greeting = NEW\n"
        sandbox.host(HOST_THREE, 11, WOULD_CHANGE, noise)
        self.assertEqual(self.check(sandbox).code, 0)
        result = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, JUMP2_HOST=JUMP2_HOST))
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("+greeting = NEW", result.summary)
        self.assertIn("relayed by the jump host then the second jump hop and the second jump hop", result.summary)
        for name in ("gateway", "edge-t", "relay@", JUMP_HOST, JUMP2_HOST):
            self.assertNotIn(name, result.summary + result.log)

    def test_no_step_of_a_two_hop_run_prints_either_hop_or_either_key(self) -> None:
        sandbox = self.sandbox()
        validated = self.validate()
        checked = self.check(sandbox)
        reported = sandbox.run(action_step("report"), report_env(JUMP_HOST=JUMP_HOST, JUMP2_HOST=JUMP2_HOST))
        for result in (validated, checked, reported):
            self.assertEqual(result.code, 0, result.log)
            for name in ("gateway", "hop@", "edge-t", "relay@", "host-three", JUMP_KEY, JUMP2_KEY, CHECK_KEY):
                self.assertNotIn(name, result.log + result.summary, name)

    def test_the_alias_of_the_second_hop_is_not_a_name_the_hosts_input_can_hold(self) -> None:
        result = Sandbox(self).run(action_step("validate"), composite_validate_env(HOSTS=f"deploy@{JUMP2_ALIAS}\n"))
        self.assertNotEqual(result.code, 0, "a target named like the alias would select the second stanza")

    def test_a_well_formed_second_hop_passes_and_publishes_the_digest_of_its_list(self) -> None:
        result = self.validate()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["jump2_hosts_digest"], digest([HOST_THREE]))
        self.assertIn("1 of them through the second hop", result.log)
        both = self.validate(JUMP2_HOSTS=f"{HOST_THREE}\n{HOST_ONE}\n")
        self.assertEqual(both.outputs["jump2_hosts_digest"], digest([HOST_THREE, HOST_ONE]))
        for name in (HOST_THREE, JUMP2_HOST, JUMP2_KEY):
            self.assertNotIn(name, result.log)

    def test_with_no_second_hop_the_digest_is_empty_and_the_route_is_off(self) -> None:
        result = self.validate(JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["jump2_hosts_digest"], "")
        self.assertIn("0 of them through the second hop", result.log)

    def test_a_host_may_be_both_pushed_and_behind_the_second_hop(self) -> None:
        result = self.validate(PUSH_HOSTS=f"{HOST_THREE}\n", PUSH_PLAYBOOK=PUSH_PLAYBOOK, PUSH_REPO_PRIVATE="false")
        self.assertEqual(result.code, 0, result.log)

    def test_each_refusal_of_the_second_hop_names_what_is_wrong_and_echoes_no_value(self) -> None:
        for name, (changes, message) in SECOND_HOP_REFUSALS.items():
            with self.subTest(case=name):
                result = self.validate(**changes)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("::error::", result.log)
                self.assertIn(message, result.log)
                self.assertNotIn("jump2_hosts_digest", result.outputs)
                for value in (JUMP2_HOST, JUMP2_KEY, JUMP_KEY, HOST_THREE, "edge-t"):
                    self.assertNotIn(value, result.log, value)

    def test_the_check_key_is_refused_as_the_second_hop_key_before_any_file_or_host(self) -> None:
        result = Sandbox(self).run(
            action_step("validate"),
            composite_validate_env(SSH_KEY=CHECK_KEY, **two_hop_values(JUMP2_KEY=CHECK_KEY)),
        )
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::error::", result.log)
        self.assertIn("jump2-key is the same as this job's own key", result.log)
        for value in (CHECK_KEY, JUMP2_KEY, JUMP_KEY):
            self.assertNotIn(value, result.log, value)

    def test_the_second_hop_host_is_without_a_second_line_and_in_the_form_of_a_hosts_line(self) -> None:
        for value in SshJumpTests.MALFORMED_JUMP_HOSTS:
            with self.subTest(jump2_host=repr(value)):
                result = self.validate(JUMP2_HOST=value)
                self.assertNotEqual(result.code, 0)
                self.assertRegex(result.log, r"::error::.*jump2-host")
                for line in value.splitlines():
                    if line.strip():
                        self.assertNotIn(line.strip(), result.log)

    def test_a_dry_run_still_needs_the_whole_second_hop_or_none(self) -> None:
        stub = {"DRY_RUN": "true", "DRY_RUN_STUB": "stub/host.sh"}
        self.assertNotEqual(self.validate(JUMP2_KEY="", **stub).code, 0)
        self.assertNotEqual(self.validate(JUMP2_HOSTS="", **stub).code, 0)
        self.assertEqual(self.validate(**stub).code, 0)


class ApplyJump2Tests(unittest.TestCase):
    """The second hop in the apply step: the same chain, files and refusals as the action, before any host."""

    def sandbox(self) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP2_SSH_STUB)
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        return sandbox

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"SSH_KEY": APPLY_KEY, **two_hop_values(**changes)}
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values))

    def seen(self, sandbox: Sandbox, name: str) -> str:
        return (sandbox.stubs / name).read_text()

    def test_a_listed_host_is_called_through_both_hops_and_every_other_host_through_the_first_alone(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 6)
        work = sandbox.temp / "ansible-apply"
        for call in calls:
            tokens = call.split(" ")
            dest = tokens[-2]
            self.assertEqual(tokens[tokens.index("-F") + 1], f"{work}/jump_config", call)
            tokens[tokens.index("-F") + 1] = "CONFIG"
            chain = TWO_HOP_CHAIN if dest == HOST_THREE else JUMP_ALIAS
            plain = expected_ssh_call(dest, SHA)
            self.assertEqual(ssh_call_with_paths_named(" ".join(tokens)), plain[:-3] + ["-F", "CONFIG", "-o", f"ProxyJump={chain}"] + plain[-3:], call)
        self.assertEqual(gateway2_calls(sandbox), [HOST_THREE, HOST_THREE])

    def test_the_config_file_is_the_first_stanza_then_one_stanza_for_the_second_hop(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.apply(sandbox).code, 0)
        work = sandbox.temp / "ansible-apply"
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(work, extra=jump2_config(work)))

    def test_each_key_is_offered_to_its_own_hop_only_and_none_reaches_an_argv(self) -> None:
        sandbox = self.sandbox()
        self.assertEqual(self.apply(sandbox).code, 0)
        work = sandbox.temp / "ansible-apply"
        config = self.seen(sandbox, "config.copy")
        self.assertEqual(re.findall(r"(?m)^\s*IdentityFile (\S+)$", config), [f"{work}/jump_id.pub", f"{work}/jump2_id.pub"])
        self.assertEqual(self.seen(sandbox, f"{JUMP2_ALIAS}.key"), JUMP2_KEY + "\n")
        self.assertEqual(self.seen(sandbox, f"{JUMP_ALIAS}.key"), JUMP_KEY + "\n")
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            self.assertEqual(offered(sandbox, dest), APPLY_KEY + "\n", dest)
        for other in (offered(sandbox, HOST_ONE), self.seen(sandbox, f"{JUMP_ALIAS}.key"), config):
            self.assertNotIn(JUMP2_KEY, other)
        for other in (offered(sandbox, HOST_ONE), self.seen(sandbox, f"{JUMP2_ALIAS}.key")):
            self.assertNotIn(JUMP_KEY, other)
        self.assertNotIn(APPLY_KEY, self.seen(sandbox, f"{JUMP2_ALIAS}.key"))
        self.assertEqual(logged(sandbox, "leaks.log"), [])
        for call in sandbox.ssh_log():
            self.assertNotIn("jump2_id", call)
            for key in (JUMP2_KEY, JUMP_KEY, APPLY_KEY):
                self.assertNotIn(key, call)

    def test_the_keys_and_the_config_are_private_while_ssh_runs_and_removed_on_every_way_out(self) -> None:
        cases = {
            "every host applied and clean": (0, (10, APPLIED, ""), (0, UNCHANGED, "")),
            "the first host refused": (1, (20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"), ""), None),
            "the connection was dropped": (1, (255, "", ""), None),
            "the second run changed something": (1, (10, APPLIED, ""), (10, APPLIED, "")),
        }
        for name, (code, first, second) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                sandbox.host(HOST_ONE, first[0], first[1], first[2], second=second)
                result = self.apply(sandbox)
                self.assertEqual(result.code, code, result.log)
                self.assertEqual(set(self.seen(sandbox, "files.log").splitlines()), {f"-rw------- {file}" for file in JUMP2_FILES})
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), sorted([*JUMP2_FILES, "host.err"]), removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                for leftover in JUMP2_FILES:
                    self.assertFalse((sandbox.temp / "ansible-apply" / leftover).exists(), f"{name}: {leftover}")
                self.assertEqual(logged(sandbox, "leaks.log"), [])
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_each_refusal_of_the_second_hop_comes_before_any_file_or_host_and_echoes_no_value(self) -> None:
        for name, (changes, message) in SECOND_HOP_REFUSALS.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                result = self.apply(sandbox, **changes)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn(secret_names(message), result.log)
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertFalse((sandbox.temp / "ansible-apply").exists(), "no file is written before the check")
                for value in (JUMP2_HOST, JUMP2_KEY, JUMP_KEY, APPLY_KEY, HOST_THREE, "edge-t"):
                    self.assertNotIn(value, result.log + result.summary, value)

    def test_a_malformed_second_hop_host_fails_before_any_file_or_host_and_is_never_echoed(self) -> None:
        for value in SshJumpTests.MALFORMED_JUMP_HOSTS:
            with self.subTest(jump2_host=repr(value)):
                sandbox = self.sandbox()
                result = self.apply(sandbox, JUMP2_HOST=value)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertRegex(result.log, r"::error::.*ssh_jump2_host")
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertFalse((sandbox.temp / "ansible-apply").exists())
                for line in value.splitlines():
                    if line.strip():
                        self.assertNotIn(line.strip(), result.log)

    def test_a_listed_host_the_second_hop_cannot_reach_fails_the_apply_loudly_and_is_not_skipped(self) -> None:
        sandbox = self.sandbox()
        noise = f"ssh: connect to host {JUMP2_HOST} port 22: refused (edge-t.example)\n"
        sandbox.host(HOST_THREE, 255, "", noise)
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("Host 3, apply: the SSH connection failed (exit 255).", result.log)
        self.assertEqual(sandbox.calls(HOST_THREE), 1)
        for name in ("edge-t", "relay@", JUMP2_HOST, JUMP2_KEY, "host-three"):
            self.assertNotIn(name, result.log + result.summary, name)

    def test_with_the_first_hop_alone_nothing_of_the_second_is_written_or_removed(self) -> None:
        sandbox = self.sandbox()
        sandbox.stub("rm", RM_STUB)
        result = self.apply(sandbox, HOSTS=f"{HOST_ONE}\n{HOST_TWO}\n", JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertEqual(result.code, 0, result.log)
        work = sandbox.temp / "ansible-apply"
        self.assertEqual(self.seen(sandbox, "config.copy"), jump_config(work))
        self.assertFalse((sandbox.stubs / f"{JUMP2_ALIAS}.key").exists())
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["host.err", "id.pub", "jump_config", "jump_id.pub", "known_hosts"])
        self.assertEqual(gateway2_calls(sandbox), [])

    def test_the_keys_and_the_second_hop_reach_neither_the_log_nor_the_summary_of_a_successful_apply(self) -> None:
        sandbox = self.sandbox()
        noise = f"relayed by {JUMP_HOST} then {JUMP2_HOST} (edge-t.example) while reaching host-three\n"
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            sandbox.host(dest, 10, APPLIED, noise, second=(0, UNCHANGED, noise))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("Host 3: applied, then a second run that changed nothing.", result.summary)
        for name in ("gateway", "hop@", "edge-t", "relay@", JUMP_HOST, JUMP2_HOST, JUMP_KEY, JUMP2_KEY, APPLY_KEY, "host-three"):
            self.assertNotIn(name, result.log + result.summary, name)

    def test_the_apply_step_writes_the_same_config_and_second_key_as_the_action_for_the_same_hops(self) -> None:
        planned = Sandbox(self)
        planned.stub("ssh", JUMP2_SSH_STUB)
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            planned.host(dest, 0, CLEAN)
        checked = planned.run(action_step("check"), check_env(**two_hop_values(SSH_KEY=APPLY_KEY)))
        self.assertEqual(checked.code, 0, checked.log)
        applied = self.sandbox()
        self.assertEqual(self.apply(applied).code, 0)

        def named(box: Sandbox, directory: str, text: str) -> str:
            return text.replace(str(box.temp / directory), "@DIR@")

        self.assertEqual(
            named(planned, "ansible-plan", self.seen(planned, "config.copy")),
            named(applied, "ansible-apply", self.seen(applied, "config.copy")),
        )
        self.assertEqual(self.seen(planned, f"{JUMP2_ALIAS}.key"), self.seen(applied, f"{JUMP2_ALIAS}.key"))
        expected = {HOST_ONE: JUMP_ALIAS, HOST_TWO: JUMP_ALIAS, HOST_THREE: TWO_HOP_CHAIN}
        self.assertEqual({call.split(" ")[-2]: chain_of(call) for call in planned.ssh_log()}, expected)
        self.assertEqual({call.split(" ")[-2]: chain_of(call) for call in applied.ssh_log()}, expected)


class Jump2ApplyGuardTests(unittest.TestCase):
    """The apply guard holds the second-hop list to the plan, as it holds the host list and the push list."""

    def guard(self, **changes: str) -> Result:
        values = {"PLANNED_JUMP2_DIGEST": digest([HOST_THREE]), "JUMP2_HOSTS": f"{HOST_THREE}\n"}
        values.update(changes)
        return Sandbox(self).run(find_step("apply", "guard"), apply_guard_env(**values))

    def test_the_planned_second_hop_list_passes(self) -> None:
        result = self.guard()
        self.assertEqual(result.code, 0, result.log)

    def test_with_no_second_hop_list_planned_or_given_the_guard_passes(self) -> None:
        result = Sandbox(self).run(find_step("apply", "guard"), apply_guard_env())
        self.assertEqual(result.code, 0, result.log)

    def test_a_list_the_plan_did_not_have_a_list_the_plan_had_and_a_different_list_are_refused(self) -> None:
        cases = {
            "the plan had no list": {"PLANNED_JUMP2_DIGEST": ""},
            "this run has no list": {"JUMP2_HOSTS": ""},
            "a different host": {"JUMP2_HOSTS": f"{HOST_ONE}\n"},
            "one more host": {"JUMP2_HOSTS": f"{HOST_THREE}\n{HOST_ONE}\n"},
            "another digest": {"PLANNED_JUMP2_DIGEST": digest([HOST_ONE])},
        }
        for name, changes in cases.items():
            with self.subTest(case=name):
                result = self.guard(**changes)
                self.assertNotEqual(result.code, 0, name)
                self.assertIn("second-hop hosts", result.log)

    def test_a_list_with_no_host_in_it_is_refused_whatever_the_plan_said(self) -> None:
        result = self.guard(JUMP2_HOSTS="\n", PLANNED_JUMP2_DIGEST="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("second-hop digest is missing", result.log)

    def test_the_planned_digest_must_be_64_lowercase_hex_digits(self) -> None:
        result = self.guard(PLANNED_JUMP2_DIGEST=digest([HOST_THREE]).upper())
        self.assertNotEqual(result.code, 0)

    def test_the_digest_the_action_publishes_is_the_one_the_apply_guard_recomputes(self) -> None:
        for listed_hosts in ([HOST_THREE], [HOST_THREE, HOST_ONE], [HOST_ONE]):
            with self.subTest(hosts=listed_hosts):
                listed = "".join(f"{host}\n" for host in listed_hosts)
                published = Sandbox(self).run(
                    action_step("validate"), composite_validate_env(**two_hop_values(JUMP2_HOSTS=listed))
                ).outputs["jump2_hosts_digest"]
                accepted = self.guard(JUMP2_HOSTS=listed, PLANNED_JUMP2_DIGEST=published)
                self.assertEqual(accepted.code, 0, accepted.log)


class Jump2ParityTests(unittest.TestCase):
    """The apply job cannot call the action, so it holds copies of the second hop's text; each pair is held equal."""

    def test_the_validation_block_is_the_same_text_in_the_action_and_in_the_apply_step_input_names_aside(self) -> None:
        action = snippet(action_step("validate")["run"], "# --- jump2 begin", "# --- jump2 end")
        applied = snippet(find_step_named("apply", "Apply on each host")["run"], "# --- jump2 begin", "# --- jump2 end")
        self.assertIn("same as jump-key", action)
        self.assertEqual(secret_names(action), applied)

    def test_the_one_call_function_is_the_same_text_in_the_action_and_in_the_apply_step(self) -> None:
        def function(text: str) -> str:
            found = re.search(r"(?ms)^[ ]*ssh_via\(\) \{\n.*?^[ ]*\}\n", text)
            assert found is not None
            return textwrap.dedent(found.group(0))

        in_action = function(action_step("check")["run"])
        self.assertIn("ssh_args_two", in_action)
        self.assertEqual(function(find_step_named("apply", "Apply on each host")["run"]), in_action)

    def test_every_ssh_call_of_the_action_and_the_apply_step_goes_through_that_function(self) -> None:
        for text in (action_step("check")["run"], find_step_named("apply", "Apply on each host")["run"]):
            calls = [line for line in text.splitlines() if re.search(r"\bssh \"\$\{args\[@\]\}\"", line)]
            self.assertEqual(len(calls), 1, calls)
            self.assertFalse([line for line in text.splitlines() if re.search(r"\bssh \"\$\{ssh_args", line)])
            for line in calls:
                self.assertIn("timeout \"$limit\" ssh", line)

    def test_every_call_of_that_function_names_the_identity_file_of_its_host(self) -> None:
        for text in (action_step("check")["run"], find_step_named("apply", "Apply on each host")["run"]):
            sites = [line.strip() for line in text.splitlines() if re.search(r"\bssh_via \"\$chain\"", line)]
            self.assertEqual(len(sites), 2, sites)
            for line in sites:
                self.assertIn('"$identity" -- "$dest"', line)


# Per-host keys. The map is one JSON object, {"user@host": "<private key text>"}: a
# host with an entry is called with that key and no other, and every other host
# keeps the shared key (README, "Per-host keys").
HOST_ONE_KEY = "-----BEGIN FAKE KEY-----\nFAKE_HOST_ONE_KEY_BODY_LINE_ONE_1111111111\nFAKE_HOST_ONE_KEY_BODY_LINE_TWO_1111111111\n-----END FAKE KEY-----"
HOST_TWO_KEY = "-----BEGIN FAKE KEY-----\nFAKE_HOST_TWO_KEY_BODY_LINE_ONE_2222222222\nFAKE_HOST_TWO_KEY_BODY_LINE_TWO_2222222222\n-----END FAKE KEY-----"
WRONG_KEY = "-----BEGIN FAKE KEY-----\nFAKE_WRONG_KEY_BODY_LINE_ONE_9999999999\n-----END FAKE KEY-----"

# The stand-in for ssh that knows which key each host trusts: a call whose identity
# file holds another key than the host's `<dest>.authorised` exits 255, as ssh does
# when a host refuses the key. See test_ansible_gated_apply.comments.md, block 12.
HOSTKEY_SSH_STUB = JUMP_SSH_STUB


def keymap(entries: dict[str, str]) -> str:
    return json.dumps(entries)


def key_lines(*keys: str) -> list[str]:
    """The lines of these keys that the steps mask and scan for: 16 characters or more and not a -----BEGIN/END line."""
    return [line for key in keys for line in key.splitlines() if len(line) >= 16 and not line.startswith("-----")]


def unmasked(text: str) -> str:
    """A log without the `::add-mask::` commands, which the runner consumes and never prints."""
    return "\n".join(line for line in text.splitlines() if not line.startswith("::add-mask::"))


def masked(text: str) -> list[str]:
    return [line.removeprefix("::add-mask::") for line in text.splitlines() if line.startswith("::add-mask::")]


class HostKeySandbox:
    """The common set-up of the tests of per-host keys: a sandbox whose ssh trusts one key per host."""

    @staticmethod
    def make(test: unittest.TestCase, mode: str, hosts: tuple[str, ...] = (HOST_ONE, HOST_TWO), authorised: dict[str, str] | None = None) -> Sandbox:
        sandbox = Sandbox(test)
        sandbox.stub("ssh", HOSTKEY_SSH_STUB)
        for dest in hosts:
            if mode == "check":
                sandbox.host(dest, 0, CLEAN)
            else:
                sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        for dest, key in (authorised or {}).items():
            sandbox.stubs.joinpath(f"{dest}.authorised").write_text(key)
        return sandbox


def offered(sandbox: Sandbox, dest: str, n: int = 1) -> str:
    return (sandbox.stubs / f"{dest}.key.{n}").read_text()


def raw_key_file(sandbox: Sandbox, dest: str, n: int = 1) -> str:
    """The bytes the key the call was offered was loaded into the agent as, trailing newlines included."""
    hex_of_key = offered(sandbox, dest, n).rstrip("\n").encode().hex()
    number = (sandbox.stubs / "ssh-add.index").read_text().splitlines().index(hex_of_key) + 1
    return (sandbox.stubs / f"ssh-add.input.{number}").read_text()


def identity_name(sandbox: Sandbox, dest: str, n: int = 1) -> str:
    return (sandbox.stubs / f"{dest}.identity.{n}").read_text().strip()


def logged(sandbox: Sandbox, name: str) -> list[str]:
    path = sandbox.stubs / name
    return path.read_text().splitlines() if path.exists() else []


class PerHostKeyTests(unittest.TestCase):
    """The check step: a host with an entry in the host check keys is called with that key and no other."""

    TRUSTED = {HOST_ONE: CHECK_KEY, HOST_TWO: HOST_TWO_KEY}

    def sandbox(self, authorised: dict[str, str] | None = None) -> Sandbox:
        return HostKeySandbox.make(self, "check", authorised=self.TRUSTED if authorised is None else authorised)

    def plan(self, sandbox: Sandbox, host_keys: str, **changes: str) -> tuple[Result, Result]:
        checked = sandbox.run(action_step("check"), check_env(HOST_KEYS=host_keys, **changes))
        return checked, sandbox.run(action_step("report"), report_env(HOST_KEYS=host_keys))

    def test_a_host_with_an_entry_gets_exactly_its_own_key_and_the_other_host_the_shared_key(self) -> None:
        cases = {
            "the second host has an entry": ({HOST_TWO: HOST_TWO_KEY}, {HOST_ONE: ("id.pub", CHECK_KEY), HOST_TWO: ("id.02.pub", HOST_TWO_KEY)}),
            "the first host has an entry": ({HOST_ONE: HOST_ONE_KEY}, {HOST_ONE: ("id.01.pub", HOST_ONE_KEY), HOST_TWO: ("id.pub", CHECK_KEY)}),
            "both hosts have an entry": ({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}, {HOST_ONE: ("id.01.pub", HOST_ONE_KEY), HOST_TWO: ("id.02.pub", HOST_TWO_KEY)}),
        }
        for name, (entries, expected) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox({dest: expected[dest][1] for dest in expected})
                checked, reported = self.plan(sandbox, keymap(entries))
                self.assertEqual(checked.code, 0, checked.log)
                self.assertEqual(reported.code, 0, reported.log)
                self.assertTrue(reported.summary.splitlines()[0].startswith("No changes:"), reported.summary)
                for dest, (file, key) in expected.items():
                    self.assertEqual(offered(sandbox, dest), key + "\n", dest)
                    self.assertEqual(identity_name(sandbox, dest), file, dest)
                self.assertEqual(sandbox.calls(HOST_ONE), 1)
                self.assertEqual(sandbox.calls(HOST_TWO), 1)

    def test_every_call_has_one_identity_option_and_otherwise_the_unchanged_argv(self) -> None:
        sandbox = self.sandbox()
        checked, _ = self.plan(sandbox, keymap({HOST_TWO: HOST_TWO_KEY}))
        self.assertEqual(checked.code, 0, checked.log)
        calls = sandbox.ssh_log()
        self.assertEqual(len(calls), 2)
        self.assertEqual(logged(sandbox, "identities.log"), ["1", "1"])
        plan = sandbox.temp / "ansible-plan"
        for call, dest, file in zip(calls, (HOST_ONE, HOST_TWO), ("id.pub", "id.02.pub")):
            tokens = call.split(" ")
            self.assertEqual(tokens[tokens.index("-i") + 1], f"{plan}/{file}", call)
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA), call)

    def test_a_wrong_key_for_demo1_fails_the_plan_for_demo1_alone(self) -> None:
        # The headline proof. Host two trusts only its own key. With the wrong key in
        # its entry it is the one host that cannot be reached; the host that keeps the
        # shared key is clean, the plan is red, and nothing printed holds a key.
        sandbox = self.sandbox()
        checked, reported = self.plan(sandbox, keymap({HOST_TWO: WRONG_KEY}))
        self.assertEqual(checked.code, 0, checked.log)
        self.assertNotEqual(reported.code, 0, reported.log)
        self.assertEqual(reported.outputs["has_changes"], "true")
        self.assertEqual(reported.outputs["outcome"], "unreachable")
        self.assertTrue(reported.summary.splitlines()[0].startswith("Plan failed: 1 of 2 hosts not clean"), reported.summary)
        self.assertIn("| host 1 | clean | - |", reported.summary)
        self.assertIn("| host 2 | failed | the SSH connection failed (exit 255) |", reported.summary)
        self.assertIn("::error::host 2: kind=unreachable", reported.log)
        self.assertIn("::notice::host 1: kind=ok;", reported.log)
        everything = unmasked(checked.log + reported.log) + reported.summary + sandbox.output.read_text()
        for line in key_lines(WRONG_KEY, HOST_TWO_KEY, CHECK_KEY):
            self.assertNotIn(line, everything, line)
        for name in ("host-one", "host-two"):
            self.assertNotIn(name, everything, name)
        # The same plan with the right key in the entry is green.
        sandbox = self.sandbox()
        checked, reported = self.plan(sandbox, keymap({HOST_TWO: HOST_TWO_KEY}))
        self.assertEqual(reported.code, 0, reported.log)
        self.assertEqual(reported.outputs["has_changes"], "false")
        self.assertIn("| host 2 | clean | - |", reported.summary)

    def test_with_no_host_keys_the_argv_the_files_and_the_removals_are_exactly_what_they_were(self) -> None:
        sandbox = self.sandbox({HOST_ONE: CHECK_KEY, HOST_TWO: CHECK_KEY})
        sandbox.stub("rm", RM_STUB)
        result = sandbox.run(action_step("check"), check_env())
        self.assertEqual(result.code, 0, result.log)
        for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_TWO)):
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA))
            self.assertEqual(call.split(" ")[call.split(" ").index("-i") + 1], f"{sandbox.temp}/ansible-plan/id.pub")
        self.assertEqual(set(logged(sandbox, "files.log")), {"-rw------- id.pub", "-rw------- known_hosts"})
        self.assertEqual(logged(sandbox, "identities.log"), ["1", "1"])
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["id.pub", "known_hosts"])
        self.assertEqual(masked(result.log), [])
        for dest in (HOST_ONE, HOST_TWO):
            self.assertEqual(offered(sandbox, dest), CHECK_KEY + "\n")
        self.assertEqual(sorted(path.name for path in (sandbox.temp / "ansible-plan").iterdir() if path.name.startswith("id")), [])

    def test_the_key_files_are_private_while_ssh_runs_and_removed_on_every_way_out(self) -> None:
        def broken_date(sandbox: Sandbox) -> None:
            sandbox.stub("date", "#!/usr/bin/env bash\nexit 1\n")

        def dropped(sandbox: Sandbox) -> None:
            sandbox.host(HOST_ONE, 255, "", "ssh: connect to host host-one port 22: refused\n")

        cases = {
            "every host answered": (None, 0, True),
            "a host dropped the connection": (dropped, 0, True),
            "the step stopped on a failing command after the files were written": (broken_date, 1, False),
        }
        for name, (prepare, code, asked) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                if prepare:
                    prepare(sandbox)
                result = sandbox.run(action_step("check"), check_env(HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY})))
                self.assertEqual(result.code, code, result.log)
                if asked:
                    self.assertEqual(set(logged(sandbox, "files.log")), {"-rw------- id.pub", "-rw------- id.02.pub", "-rw------- known_hosts"})
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), ["id.02.pub", "id.pub", "known_hosts"], removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                self.assertEqual([path.name for path in (sandbox.temp / "ansible-plan").iterdir() if path.name.startswith("id")], [])

    def test_the_key_files_are_removed_after_a_jump_and_after_a_second_hop(self) -> None:
        one_hop = {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        two_hops = {**one_hop, "JUMP2_HOST": JUMP2_HOST, "JUMP2_KEY": JUMP2_KEY, "JUMP2_HOSTS": f"{HOST_TWO}\n"}
        cases = {
            "one hop": (one_hop, ["id.02.pub", "id.pub", "jump_config", "jump_id.pub", "known_hosts"]),
            "two hops": (two_hops, ["id.02.pub", "id.pub", "jump2_id.pub", "jump_config", "jump_id.pub", "known_hosts"]),
        }
        for name, (changes, removed) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                result = sandbox.run(action_step("check"), check_env(HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}), **changes))
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), removed)
                self.assertEqual([path.name for path in (sandbox.temp / "ansible-plan").iterdir() if path.name.startswith("id")], [])

    def test_a_key_is_never_printed_but_each_of_its_lines_is_masked(self) -> None:
        for name, entries in (("the right key", {HOST_TWO: HOST_TWO_KEY}), ("the wrong key", {HOST_TWO: WRONG_KEY})):
            with self.subTest(case=name):
                sandbox = self.sandbox()
                checked, reported = self.plan(sandbox, keymap(entries))
                self.assertEqual(masked(checked.log), key_lines(*entries.values()))
                everything = unmasked(checked.log + reported.log) + reported.summary + sandbox.output.read_text()
                for line in key_lines(HOST_ONE_KEY, HOST_TWO_KEY, WRONG_KEY, CHECK_KEY):
                    self.assertNotIn(line, everything, line)
                self.assertNotIn("BEGIN FAKE KEY", everything)

    def test_a_diff_that_quotes_a_host_key_is_withheld_and_never_shown(self) -> None:
        quoted = key_lines(HOST_TWO_KEY)[0]
        sandbox = self.sandbox()
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, f"--- before\n+++ after\n+{quoted}\n")
        keys = keymap({HOST_TWO: HOST_TWO_KEY})
        checked, reported = self.plan(sandbox, keys)
        self.assertEqual(checked.code, 0, checked.log)
        self.assertNotEqual(reported.code, 0, reported.log)
        self.assertIn("scan-hits=ci-key-material", reported.log)
        self.assertEqual(reported.outputs["outcome"], "withheld")
        self.assertNotIn(quoted, unmasked(reported.log) + reported.summary)
        # Without the host keys the report step cannot know the line is a key: the scan
        # reads the shared key only, so this is what the host-key scan adds.
        other = sandbox.run(action_step("report"), report_env())
        self.assertNotIn("ci-key-material", other.log)

    def test_a_host_with_no_entry_and_no_shared_key_fails_in_the_validate_step_before_any_file_or_host(self) -> None:
        sandbox = self.sandbox()
        result = sandbox.run(action_step("validate"), composite_validate_env(SSH_KEY="", HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY})))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::error::A host has no key", result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertFalse((sandbox.temp / "ansible-plan").exists())
        # A dry run reads no key, so it is not held to this.
        dry = Sandbox(self).run(action_step("validate"), composite_validate_env(SSH_KEY="", HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}), DRY_RUN="true", DRY_RUN_STUB="stub/host.sh"))
        self.assertEqual(dry.code, 0, dry.log)
        # The old case is worded as it was: no host keys and no shared key.
        old = self.sandbox().run(action_step("check"), check_env(SSH_KEY=""))
        self.assertNotEqual(old.code, 0)
        self.assertIn("::error::The ssh_check_key secret is empty.", old.log)

    def test_an_entry_for_every_host_needs_no_shared_key(self) -> None:
        sandbox = self.sandbox({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY})
        checked, reported = self.plan(sandbox, keymap({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}), SSH_KEY="")
        self.assertEqual(checked.code, 0, checked.log)
        self.assertEqual(reported.code, 0, reported.log)
        self.assertEqual(identity_name(sandbox, HOST_ONE), "id.01.pub")
        self.assertEqual(identity_name(sandbox, HOST_TWO), "id.02.pub")

    def test_a_jump_host_and_a_per_host_key_give_the_unchanged_hop_argv_and_config(self) -> None:
        sandbox = self.sandbox()
        keys = keymap({HOST_TWO: HOST_TWO_KEY})
        result = sandbox.run(action_step("check"), check_env(HOST_KEYS=keys, JUMP_HOST=JUMP_HOST, JUMP_KEY=JUMP_KEY))
        self.assertEqual(result.code, 0, result.log)
        plan = sandbox.temp / "ansible-plan"
        for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_TWO)):
            tokens = call.split(" ")
            self.assertEqual(tokens[tokens.index("-F") + 1], f"{plan}/jump_config", call)
            tokens[tokens.index("-F") + 1] = "CONFIG"
            self.assertEqual(ssh_call_with_paths_named(" ".join(tokens)), through_the_jump(expected_ssh_call(dest, SHA)), call)
        self.assertEqual((sandbox.stubs / "config.copy").read_text(), jump_config(plan))
        self.assertEqual(offered(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")
        self.assertEqual(offered(sandbox, HOST_ONE), CHECK_KEY + "\n")
        self.assertEqual(logged(sandbox, "identities.log"), ["1", "1"])

    def test_a_key_pasted_with_trailing_newlines_is_written_with_exactly_one(self) -> None:
        # `jq --rawfile` keeps the newline a key file ends with.
        sandbox = self.sandbox()
        checked, reported = self.plan(sandbox, keymap({HOST_TWO: HOST_TWO_KEY + "\n\n"}))
        self.assertEqual(reported.code, 0, checked.log + reported.log)
        self.assertEqual(raw_key_file(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")
        self.assertEqual(raw_key_file(sandbox, HOST_ONE), CHECK_KEY + "\n")

    def test_a_key_with_crlf_line_ends_and_leading_whitespace_is_written_as_plain_lines(self) -> None:
        sandbox = self.sandbox()
        crlf = "  \r\n" + HOST_TWO_KEY.replace("\n", "\r\n") + "\r\n"
        checked, reported = self.plan(sandbox, keymap({HOST_TWO: crlf}))
        self.assertEqual(reported.code, 0, checked.log + reported.log)
        self.assertEqual(raw_key_file(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")

    def test_a_duplicate_json_key_silently_takes_the_last_value_which_the_readme_names(self) -> None:
        text = '{"%s": %s, "%s": %s}' % (HOST_TWO, json.dumps(WRONG_KEY), HOST_TWO, json.dumps(HOST_TWO_KEY))
        sandbox = self.sandbox()
        checked, reported = self.plan(sandbox, text)
        self.assertEqual(reported.code, 0, checked.log + reported.log)
        self.assertEqual(offered(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")

    def test_a_dry_run_with_host_keys_writes_no_key_and_never_calls_ssh(self) -> None:
        sandbox = self.sandbox()
        sandbox.stub("rm", RM_STUB)
        values = check_env(
            DRY_RUN="true",
            DRY_RUN_STUB="stub/host.sh",
            WORKING_DIRECTORY=".github/fixtures/ansible-gated-apply",
            HOSTS="ci@first-stub-host\n",
            SSH_KEY="",
            KNOWN_HOSTS="",
            HOST_KEYS=keymap({"ci@first-stub-host": HOST_TWO_KEY}),
        )
        result = sandbox.run(action_step("check"), values)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertEqual(masked(result.log), [])
        self.assertEqual([path.name for path in (sandbox.temp / "ansible-plan").iterdir() if path.name.startswith("id")], [])


# What each refusal of the host keys is, as both the action and the apply step word it.
# Each is a change to the values of the validate step (HOST_KEYS and the keys beside it).
HOST_KEY_REFUSALS: dict[str, tuple[dict[str, str], str]] = {
    "text that is not JSON": ({"HOST_KEYS": "not json at all"}, "not one JSON object"),
    "a JSON array": ({"HOST_KEYS": json.dumps([HOST_TWO_KEY])}, "not one JSON object"),
    "a JSON string": ({"HOST_KEYS": json.dumps(HOST_TWO_KEY)}, "not one JSON object"),
    "a JSON number": ({"HOST_KEYS": "5"}, "not one JSON object"),
    "an empty object": ({"HOST_KEYS": "{}"}, "empty object"),
    "a number for a key": ({"HOST_KEYS": json.dumps({HOST_TWO: 5})}, "not a non-empty string"),
    "a null for a key": ({"HOST_KEYS": json.dumps({HOST_TWO: None})}, "not a non-empty string"),
    "an object for a key": ({"HOST_KEYS": json.dumps({HOST_TWO: {"key": HOST_TWO_KEY}})}, "not a non-empty string"),
    "an empty key": ({"HOST_KEYS": json.dumps({HOST_TWO: ""})}, "not a non-empty string"),
    "a key of blanks": ({"HOST_KEYS": json.dumps({HOST_TWO: " \n\t\n"})}, "not a non-empty string"),
    "a host that is not in the list (a typo)": ({"HOST_KEYS": json.dumps({"deploy@host-twoo": HOST_TWO_KEY})}, "not in the hosts list"),
    "a host with a space after it": ({"HOST_KEYS": json.dumps({HOST_TWO + " ": HOST_TWO_KEY})}, "not in the hosts list"),
    "a host in another case": ({"HOST_KEYS": json.dumps({"Deploy@host-two": HOST_TWO_KEY})}, "not in the hosts list"),
    "an empty host name": ({"HOST_KEYS": json.dumps({"": HOST_TWO_KEY})}, "not in the hosts list"),
    "the same key for two hosts": ({"HOST_KEYS": json.dumps({HOST_ONE: HOST_TWO_KEY, HOST_TWO: HOST_TWO_KEY})}, "same key"),
    "the same key for two hosts, one with a trailing newline": ({"HOST_KEYS": json.dumps({HOST_ONE: HOST_TWO_KEY, HOST_TWO: HOST_TWO_KEY + "\n"})}, "same key"),
    "the same key for two hosts, one with CRLF line ends": ({"HOST_KEYS": json.dumps({HOST_ONE: HOST_TWO_KEY, HOST_TWO: HOST_TWO_KEY.replace("\n", "\r\n") + "\r\n"})}, "same key"),
    "the same key for two hosts, one with leading whitespace": ({"HOST_KEYS": json.dumps({HOST_ONE: HOST_TWO_KEY, HOST_TWO: "  \n\t" + HOST_TWO_KEY})}, "same key"),
    "the shared key with CRLF": ({"HOST_KEYS": json.dumps({HOST_TWO: CHECK_KEY + "\r\n"})}, "same as the shared key"),
    "the shared key with leading whitespace": ({"HOST_KEYS": json.dumps({HOST_TWO: "  " + CHECK_KEY})}, "same as the shared key"),
    "the key of the first hop with CRLF": ({"HOST_KEYS": json.dumps({HOST_TWO: JUMP_KEY + "\r\n"}), "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}, "same as a jump key"),
    "a host with no entry and no shared key": ({"HOST_KEYS": json.dumps({HOST_TWO: HOST_TWO_KEY}), "SSH_KEY": ""}, "A host has no key"),
    "the shared key": ({"HOST_KEYS": json.dumps({HOST_TWO: CHECK_KEY})}, "same as the shared key"),
    "the shared key with a trailing newline": ({"HOST_KEYS": json.dumps({HOST_TWO: CHECK_KEY + "\n"})}, "same as the shared key"),
    "the key of the first hop": ({"HOST_KEYS": json.dumps({HOST_TWO: JUMP_KEY}), "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}, "same as a jump key"),
    "the key of the second hop": (
        {"HOST_KEYS": json.dumps({HOST_TWO: JUMP2_KEY}), "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, "JUMP2_HOST": JUMP2_HOST, "JUMP2_KEY": JUMP2_KEY, "JUMP2_HOSTS": f"{HOST_TWO}\n"},
        "same as a jump key",
    ),
}


class HostKeyValidateTests(unittest.TestCase):
    """The host keys the validate step refuses, before any file is written or host asked, with no value in any message."""

    def validate(self, **changes: str) -> Result:
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**changes))

    def test_each_refusal_fails_the_step_with_its_own_message_and_echoes_no_value(self) -> None:
        for name, (changes, message) in HOST_KEY_REFUSALS.items():
            with self.subTest(case=name):
                result = self.validate(**changes)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertRegex(result.log, rf"::error::.*{re.escape(message)}")
                self.assertNotIn("jump2_hosts_digest", result.outputs, "the refusal comes before the step publishes its last output")
                for value in (changes["HOST_KEYS"], JUMP_KEY, JUMP2_KEY, CHECK_KEY, HOST_TWO_KEY):
                    for line in value.splitlines() + [value]:
                        if len(line.strip()) >= 8:
                            self.assertNotIn(line.strip(), result.log, line)

    def test_a_good_map_passes_with_or_without_a_shared_key_and_the_digest_is_the_hosts_alone(self) -> None:
        for name, changes in {
            "one host": {"HOST_KEYS": keymap({HOST_TWO: HOST_TWO_KEY})},
            "both hosts": {"HOST_KEYS": keymap({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY})},
            "no shared key, a key for every host": {"HOST_KEYS": keymap({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}), "SSH_KEY": ""},
            "a key with a trailing newline": {"HOST_KEYS": keymap({HOST_TWO: HOST_TWO_KEY + "\n"})},
            "with both jump hops": {"HOST_KEYS": keymap({HOST_TWO: HOST_TWO_KEY}), "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, "JUMP2_HOST": JUMP2_HOST, "JUMP2_KEY": JUMP2_KEY, "JUMP2_HOSTS": f"{HOST_TWO}\n"},
            "no host keys": {"HOST_KEYS": ""},
        }.items():
            with self.subTest(case=name):
                result = self.validate(**changes)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["hosts_digest"], digest([HOST_ONE, HOST_TWO]))

    def test_a_dry_run_still_refuses_a_bad_map(self) -> None:
        stub = {"DRY_RUN": "true", "DRY_RUN_STUB": "stub/host.sh"}
        self.assertNotEqual(self.validate(HOST_KEYS="{}", **stub).code, 0)
        self.assertEqual(self.validate(HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}), **stub).code, 0)

    def test_a_blank_line_in_the_hosts_list_is_not_a_host_an_empty_name_can_match(self) -> None:
        result = self.validate(HOSTS=f"{HOST_ONE}\n\n{HOST_TWO}\n", HOST_KEYS=json.dumps({"": HOST_TWO_KEY}))
        self.assertNotEqual(result.code, 0, result.log)

    def test_the_map_is_not_an_output_and_is_not_part_of_any_digest(self) -> None:
        plain = self.validate()
        keyed = self.validate(HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}))
        self.assertEqual(plain.outputs, keyed.outputs)
        self.assertNotIn("host-check-keys", json.dumps(ACTION_DOC["outputs"]))
        self.assertNotIn("host-check-keys", json.dumps(JOBS["plan"]["outputs"]))


class ApplyHostKeyTests(unittest.TestCase):
    """The apply step: a host with an entry in the host apply keys is called, both runs, with that key and no other."""

    TRUSTED = {HOST_ONE: APPLY_KEY, HOST_TWO: HOST_TWO_KEY}

    def sandbox(self, authorised: dict[str, str] | None = None) -> Sandbox:
        return HostKeySandbox.make(self, "apply", authorised=self.TRUSTED if authorised is None else authorised)

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"SSH_KEY": APPLY_KEY, **changes}
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values))

    def test_a_host_with_an_entry_gets_its_own_key_on_both_runs_and_the_other_host_the_shared_key(self) -> None:
        cases = {
            "the second host has an entry": ({HOST_TWO: HOST_TWO_KEY}, {HOST_ONE: ("id.pub", APPLY_KEY), HOST_TWO: ("id.02.pub", HOST_TWO_KEY)}),
            "the first host has an entry": ({HOST_ONE: HOST_ONE_KEY}, {HOST_ONE: ("id.01.pub", HOST_ONE_KEY), HOST_TWO: ("id.pub", APPLY_KEY)}),
            "both hosts have an entry": ({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}, {HOST_ONE: ("id.01.pub", HOST_ONE_KEY), HOST_TWO: ("id.02.pub", HOST_TWO_KEY)}),
        }
        for name, (entries, expected) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox({dest: expected[dest][1] for dest in expected})
                result = self.apply(sandbox, HOST_KEYS=keymap(entries))
                self.assertEqual(result.code, 0, result.log)
                for dest, (file, key) in expected.items():
                    self.assertEqual(sandbox.calls(dest), 2, dest)
                    for n in (1, 2):
                        self.assertEqual(offered(sandbox, dest, n), key + "\n", f"{dest} run {n}")
                        self.assertEqual(identity_name(sandbox, dest, n), file, f"{dest} run {n}")
                self.assertEqual(logged(sandbox, "identities.log"), ["1"] * 4)
                for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_ONE, HOST_TWO, HOST_TWO)):
                    self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA), call)

    def test_a_skipped_host_does_not_renumber_the_ones_after_it_so_each_keeps_its_own_key_file(self) -> None:
        # Host 1 is skipped. Host 2 is still the second place of the list, so it is called
        # with id.02 on both runs, and the key of the skipped host is never offered.
        sandbox = self.sandbox({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY})
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}), APPLY_HOSTS="2")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 0)
        self.assertEqual(sandbox.calls(HOST_TWO), 2)
        for n in (1, 2):
            self.assertEqual(identity_name(sandbox, HOST_TWO, n), "id.02.pub")
            self.assertEqual(offered(sandbox, HOST_TWO, n), HOST_TWO_KEY + "\n")

    def test_a_wrong_key_for_a_host_fails_the_apply_at_that_host_alone_and_prints_no_key(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: WRONG_KEY}))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::error::Host 2, apply: the SSH connection failed (exit 255).", result.log)
        self.assertEqual(sandbox.calls(HOST_ONE), 2)
        self.assertEqual(sandbox.calls(HOST_TWO), 1)
        everything = unmasked(result.log) + result.summary
        for line in key_lines(WRONG_KEY, HOST_TWO_KEY, APPLY_KEY):
            self.assertNotIn(line, everything, line)
        self.assertEqual(masked(result.log), key_lines(WRONG_KEY))
        right = self.sandbox()
        self.assertEqual(self.apply(right, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY})).code, 0)

    def test_with_no_host_keys_the_argv_the_files_and_the_removals_are_exactly_what_they_were(self) -> None:
        sandbox = self.sandbox({HOST_ONE: APPLY_KEY, HOST_TWO: APPLY_KEY})
        sandbox.stub("rm", RM_STUB)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_ONE, HOST_TWO, HOST_TWO)):
            self.assertEqual(ssh_call_with_paths_named(call), expected_ssh_call(dest, SHA))
            self.assertEqual(call.split(" ")[call.split(" ").index("-i") + 1], f"{sandbox.temp}/ansible-apply/id.pub")
        self.assertEqual(set(logged(sandbox, "files.log")), {"-rw------- id.pub", "-rw------- known_hosts"})
        self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), ["host.err", "id.pub", "known_hosts"])
        self.assertEqual(masked(result.log), [])

    def test_the_key_files_are_private_while_ssh_runs_and_removed_on_every_way_out(self) -> None:
        cases = {
            "every host applied and clean": (0, None),
            "the first host refused": (1, (HOST_ONE, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"))),
            "the second host dropped the connection": (1, (HOST_TWO, 255, "")),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                if change:
                    sandbox.host(change[0], change[1], change[2])
                result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}))
                self.assertEqual(result.code, code, result.log)
                self.assertEqual(set(logged(sandbox, "files.log")), {"-rw------- id.pub", "-rw------- id.02.pub", "-rw------- known_hosts"})
                removed = sandbox.removals()
                self.assertEqual(sorted(line.split("/")[-1] for line in removed), ["host.err", "id.02.pub", "id.pub", "known_hosts"], removed)
                self.assertTrue(all(line.startswith("-rw-------") for line in removed), removed)
                self.assertEqual([path.name for path in (sandbox.temp / "ansible-apply").iterdir() if path.name.startswith("id")], [])

    def test_the_key_files_are_removed_after_a_jump_and_after_a_second_hop(self) -> None:
        one_hop = {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        two_hops = {**one_hop, "JUMP2_HOST": JUMP2_HOST, "JUMP2_KEY": JUMP2_KEY, "JUMP2_HOSTS": f"{HOST_TWO}\n"}
        cases = {
            "one hop": (one_hop, ["host.err", "id.02.pub", "id.pub", "jump_config", "jump_id.pub", "known_hosts"]),
            "two hops": (two_hops, ["host.err", "id.02.pub", "id.pub", "jump2_id.pub", "jump_config", "jump_id.pub", "known_hosts"]),
        }
        for name, (changes, removed) in cases.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                sandbox.stub("rm", RM_STUB)
                result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}), **changes)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(sorted(line.split("/")[-1] for line in sandbox.removals()), removed)
                self.assertEqual([path.name for path in (sandbox.temp / "ansible-apply").iterdir() if path.name.startswith("id")], [])

    def test_a_key_pasted_with_trailing_newlines_is_written_with_exactly_one(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY + "\n\n"}))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(raw_key_file(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")
        self.assertEqual(raw_key_file(sandbox, HOST_ONE), APPLY_KEY + "\n")

    def test_a_key_with_crlf_line_ends_and_leading_whitespace_is_written_as_plain_lines(self) -> None:
        sandbox = self.sandbox()
        crlf = "  \r\n" + HOST_TWO_KEY.replace("\n", "\r\n") + "\r\n"
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: crlf}))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(raw_key_file(sandbox, HOST_TWO), HOST_TWO_KEY + "\n")

    def test_a_key_is_never_printed_but_each_of_its_lines_is_masked(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(masked(result.log), key_lines(HOST_TWO_KEY))
        everything = unmasked(result.log) + result.summary
        for line in key_lines(HOST_ONE_KEY, HOST_TWO_KEY, WRONG_KEY, APPLY_KEY):
            self.assertNotIn(line, everything, line)

    def test_a_host_with_no_entry_and_no_shared_key_fails_before_any_host_is_asked(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox, SSH_KEY="", HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::error::A host has no key", result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertFalse((sandbox.temp / "ansible-apply").exists(), "no directory and no key file is made before the refusal")
        # The host without a key is the last one: the first, which has a good key, is not applied either.
        last = self.sandbox()
        refused = self.apply(last, SSH_KEY="", HOST_KEYS=keymap({HOST_ONE: HOST_ONE_KEY}))
        self.assertNotEqual(refused.code, 0, refused.log)
        self.assertIn("::error::A host has no key", refused.log)
        self.assertEqual(last.ssh_log(), [])
        old = self.apply(self.sandbox(), SSH_KEY="")
        self.assertNotEqual(old.code, 0)
        self.assertIn("::error::The ssh_apply_key secret is empty.", old.log)

    def test_an_entry_for_every_host_needs_no_shared_key(self) -> None:
        sandbox = self.sandbox({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY})
        result = self.apply(sandbox, SSH_KEY="", HOST_KEYS=keymap({HOST_ONE: HOST_ONE_KEY, HOST_TWO: HOST_TWO_KEY}))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(identity_name(sandbox, HOST_ONE), "id.01.pub")
        self.assertEqual(identity_name(sandbox, HOST_TWO, 2), "id.02.pub")

    def test_each_refusal_comes_before_any_file_or_host_and_echoes_no_value(self) -> None:
        for name, (changes, message) in HOST_KEY_REFUSALS.items():
            with self.subTest(case=name):
                sandbox = self.sandbox()
                values = {"SSH_KEY": CHECK_KEY, **changes}
                result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values))
                self.assertNotEqual(result.code, 0, result.log)
                self.assertRegex(result.log, rf"::error::.*{re.escape(message)}")
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertFalse((sandbox.temp / "ansible-apply").exists(), "no file or directory before the refusal")
                for value in (changes["HOST_KEYS"], JUMP_KEY, JUMP2_KEY, CHECK_KEY, HOST_TWO_KEY):
                    for line in value.splitlines() + [value]:
                        if len(line.strip()) >= 8:
                            self.assertNotIn(line.strip(), result.log, line)

    def test_a_jump_host_and_a_per_host_key_give_the_unchanged_hop_argv_and_config(self) -> None:
        sandbox = self.sandbox()
        result = self.apply(sandbox, HOST_KEYS=keymap({HOST_TWO: HOST_TWO_KEY}), JUMP_HOST=JUMP_HOST, JUMP_KEY=JUMP_KEY)
        self.assertEqual(result.code, 0, result.log)
        work = sandbox.temp / "ansible-apply"
        for call, dest in zip(sandbox.ssh_log(), (HOST_ONE, HOST_ONE, HOST_TWO, HOST_TWO)):
            tokens = call.split(" ")
            self.assertEqual(tokens[tokens.index("-F") + 1], f"{work}/jump_config", call)
            tokens[tokens.index("-F") + 1] = "CONFIG"
            self.assertEqual(ssh_call_with_paths_named(" ".join(tokens)), through_the_jump(expected_ssh_call(dest, SHA)), call)
        self.assertEqual((sandbox.stubs / "config.copy").read_text(), jump_config(work))
        self.assertEqual(offered(sandbox, HOST_TWO, 2), HOST_TWO_KEY + "\n")
        self.assertEqual(offered(sandbox, HOST_ONE, 2), APPLY_KEY + "\n")


class HostKeysParityTests(unittest.TestCase):
    """The apply job cannot call the action, so it holds copies of the per-host key text; each pair is held equal."""

    def texts(self) -> tuple[str, str]:
        return action_step("check")["run"], find_step_named("apply", "Apply on each host")["run"]

    def test_the_validation_block_is_the_same_text_in_the_action_and_in_the_apply_step(self) -> None:
        action = snippet(action_step("validate")["run"], "# --- hostkeys-validate begin", "# --- hostkeys-validate end")
        applied = snippet(find_step_named("apply", "Apply on each host")["run"], "# --- hostkeys-validate begin", "# --- hostkeys-validate end")
        self.assertIn("unknown-host", action)
        self.assertEqual(action, applied)

    def test_the_write_block_is_the_same_text_in_the_action_and_in_the_apply_step_the_directory_aside(self) -> None:
        in_action, in_apply = (snippet(text, "# --- hostkeys-write begin", "# --- hostkeys-write end") for text in self.texts())
        self.assertIn('mask_key "$host_key_value"', in_action)
        self.assertEqual(in_action.replace("$plan_dir", "$DIR"), in_apply.replace("$work", "$DIR"))

    def test_the_two_blocks_are_each_in_one_step_only(self) -> None:
        self.assertEqual(action_step("check")["run"].count("hostkeys-validate"), 0)
        self.assertEqual(action_step("validate")["run"].count("hostkeys-write"), 0)
        for step in (action_step("validate"), action_step("check"), action_step("report"), find_step_named("apply", "Apply on each host")):
            self.assertIn("HOST_KEYS", step["env"], step.get("name"))

    def test_the_one_trap_stops_the_agent_and_removes_every_public_file_and_the_config(self) -> None:
        action, apply = self.texts()
        for text, directory in ((action, "plan_dir"), (apply, "work")):
            traps = [line.strip() for line in text.splitlines() if line.strip().startswith("trap ")]
            self.assertEqual(len(traps), 1, traps)
            self.assertTrue(traps[0].startswith("trap 'stop_agent; rm -f "), traps)
            for name in ("known_hosts", "jump_config"):
                self.assertIn(f'"${directory}/{name}"', traps[0])
            self.assertIn(f'"${directory}"/*.pub', traps[0])

    def test_the_agent_block_is_the_same_text_in_the_action_and_in_the_apply_step(self) -> None:
        in_action, in_apply = (snippet(text, "# --- agent-keys begin", "# --- agent-keys end") for text in self.texts())
        self.assertIn("ssh-add -", in_action)
        self.assertEqual(in_action, in_apply)

    def test_each_step_starts_the_agent_once_loads_its_keys_into_it_and_is_followed_by_a_stop_that_always_runs(self) -> None:
        action_steps = ACTION_STEPS
        names = [step.get("name", "") for step in action_steps]
        check = next(i for i, name in enumerate(names) if name.startswith("Check every host"))
        self.assertEqual(names[check + 1], "Stop the SSH agent")
        self.assertEqual(action_steps[check + 1].get("if"), "always()")
        steps = JOBS["apply"]["steps"]
        apply = next(i for i, step in enumerate(steps) if step.get("id") == "apply")
        self.assertEqual(steps[apply + 1].get("name"), "Stop the SSH agent")
        self.assertEqual(steps[apply + 1].get("if"), "always()")
        for text in (*self.texts(), steps[apply + 1]["run"], action_steps[check + 1]["run"]):
            self.assertNotIn("kill ", text)
        for text in self.texts():
            self.assertEqual(len(re.findall(r"(?m)^\s*start_agent$", text)), 1)
            self.assertIn('load_key id "$SSH_KEY"', text)

    def test_no_step_writes_a_private_key_to_a_file(self) -> None:
        # A write of one of the key variables with a redirect, or a file named for a key that is written.
        for text in (*self.texts(), action_step("report")["run"]):
            for line in text.splitlines():
                self.assertNotRegex(line, r'(printf|echo|cat)\b[^\n]*"\$\{?(SSH_KEY|JUMP_KEY|JUMP2_KEY|host_key_value|key)\}?"[^\n]*>\s*"?\$', line)
                self.assertNotRegex(line, r'jq [^\n]*\)\[\$dest\][^\n]*>', line)

    def test_a_key_is_read_from_the_environment_inside_jq_and_never_given_to_a_command(self) -> None:
        for text in (action_step("validate")["run"], action_step("check")["run"], action_step("report")["run"], find_step_named("apply", "Apply on each host")["run"]):
            self.assertNotRegex(text, r'--arg\w* \w+ "\$(HOST_KEYS|SSH_KEY|JUMP_KEY|JUMP2_KEY)"')
            self.assertNotRegex(text, r'jq [^\n]*"\$HOST_KEYS"')
            self.assertNotRegex(text, r'echo "?\$HOST_KEYS')


def pem(body: str) -> str:
    """A key in the shape of a real one: a PRIVATE KEY header and footer around a body line."""
    return "-----BEGIN OPENSSH PRIVATE " "KEY-----\n" + body + "\n-----END OPENSSH PRIVATE " "KEY-----"


PEM_CHECK = pem("PEMCHECKKEYLINEONE0123456789abcdef")
PEM_HOST_TWO = pem("PEMHOSTTWOKEYLINE0123456789abcdef")
PEM_JUMP = pem("PEMJUMPKEYLINEONE0123456789abcdef")
PEM_JUMP2 = pem("PEMJUMP2KEYLINEONE123456789abcdef")


def files_with_a_private_key_line(root: Path) -> list[str]:
    """Every file under root that holds a PRIVATE KEY line."""
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and "PRIVATE " "KEY" in path.read_text(errors="replace")
    )


def files_with_a_key_line(root: Path, lines: list[str]) -> list[str]:
    """Every file under root that holds one of these key lines."""
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and any(line in path.read_text(errors="replace") for line in lines)
    )


def action_step_named(fragment: str) -> dict[str, Any]:
    for step in ACTION_STEPS:
        if fragment in step.get("name", ""):
            return step
    raise KeyError(f"action/{fragment}")


class AgentKeysTests(unittest.TestCase):
    """The keys of the check and apply steps live in an agent: no private key is on disk, each key is loaded once, and the agent is stopped."""

    HOST_KEYS = keymap({HOST_TWO: PEM_HOST_TWO})
    PEMS = {"SSH_KEY": PEM_CHECK, "JUMP_KEY": PEM_JUMP, "JUMP2_KEY": PEM_JUMP2}

    def sandbox(self, status: str) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", JUMP2_SSH_STUB)
        for dest in (HOST_ONE, HOST_TWO, HOST_THREE):
            if status == "check":
                sandbox.host(dest, 0, CLEAN)
            else:
                sandbox.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        return sandbox

    def run_step(self, sandbox: Sandbox, status: str, **changes: str) -> Result:
        values = two_hop_values()
        values.update(self.PEMS)
        values["HOST_KEYS"] = self.HOST_KEYS
        values.update(changes)
        if status == "check":
            return sandbox.run(action_step("check"), check_env(**values))
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values))

    def test_no_file_holds_a_private_key_line_while_ssh_runs_or_after_the_step(self) -> None:
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                result = self.run_step(sandbox, status)
                self.assertEqual(result.code, 0, result.log)
                self.assertGreaterEqual(len(sandbox.ssh_log()), 3)
                self.assertEqual(logged(sandbox, "leaks.log"), [], "a file under the work directory held key text while ssh ran")
                self.assertEqual(files_with_a_private_key_line(sandbox.temp), [])
                self.assertNotIn("PRIVATE " "KEY", sandbox.github_env.read_text())
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_no_file_holds_key_text_when_the_scan_runs_on_a_failed_playbook(self) -> None:
        # The output scan gets the key lines only when it runs: the report step scans a shown diff, the
        # apply step scans the output of a failed playbook. Both run here with a failure, and a file the
        # scan leaves in the work directory holds key lines (bodies, which have no PRIVATE KEY header).
        body = key_lines(PEM_CHECK, PEM_HOST_TWO, PEM_JUMP, PEM_JUMP2)
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                if status == "check":
                    sandbox.host(HOST_TWO, 30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), "fatal: a task failed\n")
                    self.assertEqual(self.run_step(sandbox, status).code, 0)
                    reported = sandbox.run(action_step("report"), report_env(SSH_KEY=PEM_CHECK, HOST_KEYS=self.HOST_KEYS, JUMP_KEY=PEM_JUMP, JUMP2_KEY=PEM_JUMP2))
                    self.assertIn("playbook-failed", reported.log, reported.log)
                    work = sandbox.temp / "ansible-plan"
                else:
                    sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR)
                    result = self.run_step(sandbox, status)
                    self.assertIn("playbook-failed", result.log, result.log)
                    work = sandbox.temp / "ansible-apply"
                self.assertTrue(work.is_dir(), work)
                self.assertEqual(files_with_a_key_line(work, body), [], "a file in the work directory held key text")
                self.assertEqual(logged(sandbox, "leaks.log"), [])
                self.assertEqual(files_with_a_private_key_line(sandbox.temp), [])
                self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")

    def test_a_jump_key_body_line_in_the_output_is_flagged_on_both_sides(self) -> None:
        # A jump key is scanned like the target key: a failed playbook that prints one of its body lines
        # is flagged by the apply step, and a diff that quotes one is withheld by the report step.
        jump_line = key_lines(PEM_JUMP)[0]
        sandbox = self.sandbox("apply")
        sandbox.host(HOST_ONE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR + jump_line + "\n")
        result = self.run_step(sandbox, "apply")
        self.assertIn("playbook-failed", result.log, result.log)
        self.assertIn("scan-hits=ci-key-material", result.log, result.log)
        self.assertNotIn(jump_line, unmasked(result.log))
        sandbox = self.sandbox("check")
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, f"--- before\n+++ after\n+{jump_line}\n")
        self.assertEqual(self.run_step(sandbox, "check").code, 0)
        reported = sandbox.run(action_step("report"), report_env(SSH_KEY=PEM_CHECK, HOST_KEYS=self.HOST_KEYS, JUMP_KEY=PEM_JUMP, JUMP2_KEY=PEM_JUMP2))
        self.assertIn("scan-hits=ci-key-material", reported.log, reported.log)
        self.assertNotIn(jump_line, unmasked(reported.log) + reported.summary)

    def test_a_jump2_key_body_line_in_the_output_is_flagged_on_both_sides(self) -> None:
        # The second hop's key is scanned like the first: a failed playbook on the host behind it that
        # prints one of its body lines is flagged by the apply step, and a diff that quotes one is withheld
        # by the report step.
        jump2_line = key_lines(PEM_JUMP2)[0]
        sandbox = self.sandbox("apply")
        sandbox.host(HOST_THREE, 30, PLAYBOOK_FAILED, FAILED_TASK_ERROR + jump2_line + "\n")
        result = self.run_step(sandbox, "apply")
        self.assertIn("playbook-failed", result.log, result.log)
        self.assertIn("scan-hits=ci-key-material", result.log, result.log)
        self.assertNotIn(jump2_line, unmasked(result.log))
        sandbox = self.sandbox("check")
        sandbox.host(HOST_THREE, 11, WOULD_CHANGE, f"--- before\n+++ after\n+{jump2_line}\n")
        self.assertEqual(self.run_step(sandbox, "check").code, 0)
        reported = sandbox.run(action_step("report"), report_env(SSH_KEY=PEM_CHECK, HOST_KEYS=self.HOST_KEYS, JUMP_KEY=PEM_JUMP, JUMP2_KEY=PEM_JUMP2))
        self.assertIn("scan-hits=ci-key-material", reported.log, reported.log)
        self.assertNotIn(jump2_line, unmasked(reported.log) + reported.summary)

    def test_each_target_and_each_hop_is_offered_exactly_its_own_key(self) -> None:
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                self.assertEqual(self.run_step(sandbox, status).code, 0)
                self.assertEqual(offered(sandbox, HOST_ONE), PEM_CHECK + "\n")
                self.assertEqual(offered(sandbox, HOST_TWO), PEM_HOST_TWO + "\n")
                self.assertEqual(offered(sandbox, HOST_THREE), PEM_CHECK + "\n")
                self.assertEqual((sandbox.stubs / f"{JUMP_ALIAS}.key").read_text(), PEM_JUMP + "\n")
                self.assertEqual((sandbox.stubs / f"{JUMP2_ALIAS}.key").read_text(), PEM_JUMP2 + "\n")
                self.assertEqual(identity_name(sandbox, HOST_TWO), "id.02.pub")
                self.assertEqual(logged(sandbox, "identities.log"), ["1"] * len(logged(sandbox, "identities.log")))

    def test_a_key_shared_by_the_shared_slot_and_a_hop_is_loaded_once_and_both_still_work(self) -> None:
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                result = self.run_step(sandbox, status, JUMP_KEY=PEM_CHECK)
                self.assertEqual(result.code, 0, result.log)
                loaded = logged(sandbox, "ssh-add.log")
                self.assertEqual(len(loaded), len(set(loaded)), "a key was loaded twice")
                self.assertEqual(len(loaded), 3, "the check key, the second host's key and the second hop's key, once each")
                self.assertEqual({line.split(" ")[0] for line in logged(sandbox, "files.log")}, {"-rw-------"}, "every public file is private")
                self.assertEqual((sandbox.stubs / f"{JUMP_ALIAS}.key").read_text(), PEM_CHECK + "\n")
                self.assertEqual(offered(sandbox, HOST_ONE), PEM_CHECK + "\n")
                self.assertEqual(offered(sandbox, HOST_TWO), PEM_HOST_TWO + "\n")
                self.assertEqual(logged(sandbox, "leaks.log"), [])

    def test_a_key_the_agent_refuses_fails_the_step_before_any_host_and_prints_no_key(self) -> None:
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                sandbox.stub("ssh-add", "#!/usr/bin/env bash\ncat > /dev/null\nexit 1\n")
                result = self.run_step(sandbox, status)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("could not be loaded into the agent", result.log)
                self.assertEqual(sandbox.ssh_log(), [])
                self.assertNotIn("PEMCHECKKEYLINE", unmasked(result.log))
                self.assertFalse((sandbox.stubs / "agent").exists())

    def test_an_agent_that_gives_no_socket_fails_the_step_before_any_host(self) -> None:
        sandbox = self.sandbox("check")
        sandbox.stub("ssh-agent", "#!/usr/bin/env bash\necho nothing\n")
        result = self.run_step(sandbox, "check")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("The SSH agent did not report its socket and pid.", result.log)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_the_socket_and_the_pid_reach_the_later_steps_through_the_environment_file_and_nothing_else(self) -> None:
        for status in ("check", "apply"):
            with self.subTest(step=status):
                sandbox = self.sandbox(status)
                self.assertEqual(self.run_step(sandbox, status).code, 0)
                names = sorted(line.split("=")[0] for line in sandbox.github_env.read_text().splitlines())
                self.assertEqual(names, ["SSH_AGENT_PID", "SSH_AUTH_SOCK"])

    def test_the_stop_step_ends_the_agent_whose_pid_it_is_given_and_does_nothing_without_one(self) -> None:
        steps = {
            "check": action_step_named("Stop the SSH agent"),
            "apply": find_step_named("apply", "Stop the SSH agent"),
        }
        for status, step in steps.items():
            with self.subTest(step=status):
                sandbox = Sandbox(self)
                (sandbox.stubs / "agent").mkdir()
                (sandbox.stubs / "agent" / "key").write_text("held\n")
                # The agent's socket is a real unix socket: the stop acts only while it exists.
                sock = sandbox.temp / "agent.sock"
                listener = socket.socket(socket.AF_UNIX)
                self.addCleanup(listener.close)
                listener.bind(str(sock))
                self.assertEqual(sandbox.run(step, {}, {"SSH_AUTH_SOCK": str(sock)}).code, 0)
                self.assertTrue((sandbox.stubs / "agent" / "key").exists(), "no pid, so nothing is stopped")
                self.assertEqual(sandbox.run(step, {}, {"SSH_AGENT_PID": "4242", "SSH_AUTH_SOCK": str(sock)}).code, 0)
                self.assertFalse((sandbox.stubs / "agent").exists())
                (sandbox.stubs / "agent").mkdir()
                self.assertEqual(sandbox.run(step, {}, {"SSH_AGENT_PID": "4242; touch x", "SSH_AUTH_SOCK": str(sock)}).code, 0)
                self.assertTrue((sandbox.stubs / "agent").exists(), "a pid that is not digits is never acted on")
                # The socket is gone, as after the agent was stopped on the way out: the pid is not signalled.
                listener.close()
                sock.unlink()
                self.assertEqual(sandbox.run(step, {}, {"SSH_AGENT_PID": "4242", "SSH_AUTH_SOCK": str(sock)}).code, 0)
                self.assertTrue((sandbox.stubs / "agent").exists(), "no socket, so the pid is not signalled")


def stand_in_public_line(key: str) -> str:
    """The public line the agent stand-in prints for a key: the same derivation as ssh-add's."""
    return "ssh-stub-ed25519 " + key.encode().hex()


class AgentStandInTests(unittest.TestCase):
    """The stand-ins for ssh-agent, ssh-add and ssh: a key is named by its public line, and an ssh call names its key by a .pub file."""

    FIRST = "FIRST-STAND-IN-KEY-0123456789"
    SECOND = "SECOND-STAND-IN-KEY-0123456789"
    THIRD = "THIRD-STAND-IN-KEY-0123456789"
    HOST = "host.example"

    def sandbox(self) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh-agent", SSH_AGENT_STUB)
        sandbox.stub("ssh-add", SSH_ADD_STUB)
        return sandbox

    def run_with_agent(self, sandbox: Sandbox, body: str) -> Result:
        script = 'eval "$(ssh-agent -s)"\n' + body
        env = {"PATH": f"{sandbox.bin}{os.pathsep}{os.environ['PATH']}", "STUB_DIR": str(sandbox.stubs)}
        return sandbox.run_script(script, env, sandbox.dir)

    def test_ssh_add_loads_two_keys_and_lists_both_by_public_line(self) -> None:
        sandbox = self.sandbox()
        result = self.run_with_agent(
            sandbox,
            f"printf '%s\\n' '{self.FIRST}' | ssh-add -\nprintf '%s\\n' '{self.SECOND}' | ssh-add -\nssh-add -L\n",
        )
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(
            sorted(result.proc.stdout.splitlines()),
            sorted([stand_in_public_line(self.FIRST), stand_in_public_line(self.SECOND)]),
        )

    def test_a_public_file_selects_the_key_it_names_and_no_other(self) -> None:
        sandbox = self.sandbox()
        sandbox.host(self.HOST, 0, "")
        (sandbox.stubs / "second.pub").write_text(stand_in_public_line(self.SECOND) + "\n")
        result = self.run_with_agent(
            sandbox,
            f"printf '%s\\n' '{self.FIRST}' | ssh-add -\n"
            f"printf '%s\\n' '{self.SECOND}' | ssh-add -\n"
            f'ssh -T -i "$STUB_DIR/second.pub" -- {self.HOST} sha\n',
        )
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual((sandbox.stubs / f"{self.HOST}.offered").read_text(), self.SECOND + "\n")

    def test_a_public_file_the_agent_does_not_hold_is_an_authentication_failure(self) -> None:
        sandbox = self.sandbox()
        sandbox.host(self.HOST, 0, "")
        (sandbox.stubs / "third.pub").write_text(stand_in_public_line(self.THIRD) + "\n")
        result = self.run_with_agent(
            sandbox,
            f"printf '%s\\n' '{self.FIRST}' | ssh-add -\n"
            f'ssh -T -i "$STUB_DIR/third.pub" -- {self.HOST} sha\n',
        )
        self.assertEqual(result.code, 255, result.log)
        self.assertIn("Permission denied (publickey)", result.log)
        self.assertFalse((sandbox.stubs / f"{self.HOST}.offered").exists())

    def test_ssh_add_lists_no_identities_on_an_empty_agent(self) -> None:
        sandbox = self.sandbox()
        result = self.run_with_agent(sandbox, "ssh-add -L\n")
        self.assertEqual(result.code, 1, result.log)
        self.assertIn("no identities", result.log)

    def test_ssh_agent_kill_clears_the_loaded_keys(self) -> None:
        sandbox = self.sandbox()
        result = self.run_with_agent(
            sandbox,
            f"printf '%s\\n' '{self.FIRST}' | ssh-add -\neval \"$(ssh-agent -k)\"\nssh-add -L\n",
        )
        self.assertNotEqual(result.code, 0, result.log)
        self.assertFalse((sandbox.stubs / "agent").exists())


class SandboxStandInTests(unittest.TestCase):
    """A step run in a Sandbox has the agent stand-ins on PATH and a GITHUB_ENV file to read back."""

    KEY = "SANDBOX-STAND-IN-KEY-0123456789"
    HOST = "host.example"

    def step(self, body: str) -> dict[str, Any]:
        # The runner runs steps under `set -u`, so the step is run the same way here.
        return {"run": "set -u\n" + body, "env": {}}

    def test_a_step_in_the_sandbox_loads_a_key_and_ssh_accepts_its_public_file(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(self.HOST, 0, "")
        (sandbox.stubs / "mine.pub").write_text(stand_in_public_line(self.KEY) + "\n")
        result = sandbox.run(
            self.step(
                f"eval \"$(ssh-agent -s)\"\n"
                f"printf '%s\\n' '{self.KEY}' | ssh-add -\n"
                f'ssh -T -i "$STUB_DIR/mine.pub" -- {self.HOST} sha\n'
            ),
            {},
        )
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual((sandbox.stubs / f"{self.HOST}.offered").read_text(), self.KEY + "\n")

    def test_a_step_in_the_sandbox_writes_github_env_and_a_test_reads_it_back(self) -> None:
        sandbox = Sandbox(self)
        result = sandbox.run(self.step('echo "FROM_AGENT=loaded" >> "$GITHUB_ENV"\n'), {})
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.github_env.read_text(), "FROM_AGENT=loaded\n")

    def test_the_sandbox_puts_the_agent_stand_ins_on_path_beside_ssh(self) -> None:
        sandbox = Sandbox(self)
        result = sandbox.run(self.step("command -v ssh ssh-agent ssh-add\n"), {})
        self.assertEqual(result.code, 0, result.log)
        found = result.proc.stdout.splitlines()
        self.assertEqual(
            found,
            [str(sandbox.bin / name) for name in ("ssh", "ssh-agent", "ssh-add")],
        )


def readers_of(secret: str) -> list[tuple[str, str, str]]:
    return [
        (label, name, step.get("name", ""))
        for label, _, doc in WORKFLOW_FILES
        for name, job in doc["jobs"].items()
        for step in job["steps"]
        if secret in json.dumps(step)
    ]


class HostKeySecretScopeTests(unittest.TestCase):
    """The plan job and the drift check read only check keys, and the apply job only apply keys."""

    def test_the_host_check_keys_are_read_by_the_action_step_of_the_plan_and_of_the_drift_check_only(self) -> None:
        self.assertEqual(
            readers_of("secrets.ssh_host_check_keys"),
            [
                ("gated", "plan", "Check every host in check mode and write the plan"),
                ("drift", "drift", "Check every host in check mode, red on any drift"),
            ],
        )

    def test_the_host_apply_keys_are_read_by_the_apply_step_only_and_never_by_the_plan_or_the_drift_check(self) -> None:
        self.assertEqual(
            readers_of("secrets.ssh_host_apply_keys"),
            [("gated", "apply", "Apply on each host, then run it again to prove nothing is left to change")],
        )
        for text in (json.dumps(JOBS["plan"]), json.dumps(DRIFT_JOBS), DRIFT_WORKFLOW.read_text(), ACTION.read_text()):
            self.assertNotIn("ssh_host_apply_keys", text)
        self.assertNotIn("ssh_host_check_keys", json.dumps(JOBS["apply"]))
        self.assertNotIn("ssh_apply_key", DRIFT_WORKFLOW.read_text())

    def test_both_workflows_declare_the_host_check_keys_as_optional_and_the_gated_one_declares_the_apply_keys_as_not_passed(self) -> None:
        for label, _, doc in WORKFLOW_FILES:
            secrets = doc[True]["workflow_call"]["secrets"]
            with self.subTest(workflow=label):
                self.assertIs(secrets["ssh_host_check_keys"]["required"], False)
                self.assertIn("pass from a repository secret", " ".join(secrets["ssh_host_check_keys"]["description"].split()).lower())
        applied = DOC[True]["workflow_call"]["secrets"]["ssh_host_apply_keys"]
        self.assertIs(applied["required"], False)
        self.assertNotIn("Do not pass it", applied["description"])
        self.assertIn("pass the same secret from the caller too", " ".join(applied["description"].split()))
        self.assertIn("secret of the deployment environment", " ".join(applied["description"].split()))
        self.assertNotIn("ssh_host_apply_keys", DRIFT_DOC[True]["workflow_call"]["secrets"])

    def test_the_action_input_is_optional_empty_by_default_and_says_to_pass_it_from_a_secret(self) -> None:
        declared = ACTION_DOC["inputs"]["host-check-keys"]
        self.assertEqual(declared["default"], "")
        self.assertIs(declared["required"], False)
        self.assertIn("pass it from a secret", " ".join(declared["description"].split()).lower())
        self.assertEqual(action_step("validate")["env"]["HOST_KEYS"], "${{ inputs.host-check-keys }}")


PROOF_PUBLIC_KEY ="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPROOFKEYPROOFKEYPROOFKEYPROOFKEYPROOFKEYPROOF"


class SshJumpProofLineTests(unittest.TestCase):
    """The authorized_keys line the proof installs on the gateway, which the README gives the operator."""

    def line(self, host: str = "192.0.2.5", port: int = 22, key: str = PROOF_PUBLIC_KEY) -> str:
        return ssh_jump_proof.gateway_authorized_keys_line(host, port, key)

    def test_the_line_is_restrict_then_port_forwarding_one_permitopen_and_a_forced_command(self) -> None:
        self.assertEqual(
            self.line(),
            f'restrict,port-forwarding,permitopen="192.0.2.5:22",command="/usr/sbin/nologin" {PROOF_PUBLIC_KEY}',
        )

    def test_permitopen_is_exactly_one_destination_with_no_wildcard_and_no_list(self) -> None:
        options = self.line().split(" ", 1)[0]
        found = re.findall(r'permitopen="([^"]*)"', options)
        self.assertEqual(found, ["192.0.2.5:22"])
        self.assertNotIn("*", found[0])
        self.assertNotIn(",", found[0])
        self.assertEqual(options.count("permitopen"), 1)

    def test_the_line_carries_a_forced_command_unless_the_caller_asks_for_none(self) -> None:
        self.assertIn('command="/usr/sbin/nologin"', self.line())
        bare = ssh_jump_proof.gateway_authorized_keys_line("192.0.2.5", 22, PROOF_PUBLIC_KEY, forced_command=None)
        self.assertNotIn("command=", bare)

    def test_a_wildcard_a_list_or_an_injected_option_is_refused_before_it_reaches_the_line(self) -> None:
        key = PROOF_PUBLIC_KEY
        refused: dict[str, Callable[[], str]] = {
            "a wildcard host": lambda: self.line(host="*"),
            "a pattern host": lambda: self.line(host="10.0.0.*"),
            "two hosts": lambda: self.line(host="192.0.2.5,192.0.2.6"),
            "a quote in the host": lambda: self.line(host='192.0.2.5",permitopen="*:*'),
            "a space in the host": lambda: self.line(host="192.0.2.5 extra"),
            "port zero": lambda: self.line(port=0),
            "a port above the range": lambda: self.line(port=65536),
            "a second line in the key": lambda: self.line(key=key + "\nrestrict ssh-ed25519 AAAA"),
            "an option in the key": lambda: self.line(key='permitopen="*:*" ' + key),
        }
        for label, build in refused.items():
            with self.subTest(case=label), self.assertRaises(ssh_jump_proof.InvalidLineInput):
                build()

    def test_a_first_gateway_that_carries_a_second_hop_lists_that_gateway_too_and_nothing_else(self) -> None:
        extra = [ssh_jump_proof.Endpoint("192.0.2.9", 22)]
        line = ssh_jump_proof.gateway_authorized_keys_line("192.0.2.5", 22, PROOF_PUBLIC_KEY, also_permitted=extra)
        self.assertEqual(
            line,
            'restrict,port-forwarding,permitopen="192.0.2.5:22",permitopen="192.0.2.9:22",'
            f'command="/usr/sbin/nologin" {PROOF_PUBLIC_KEY}',
        )
        for bad in (ssh_jump_proof.Endpoint("*", 22), ssh_jump_proof.Endpoint("192.0.2.9", 0), ssh_jump_proof.Endpoint('x",permitopen="*:*', 22)):
            with self.subTest(extra=bad), self.assertRaises(ssh_jump_proof.InvalidLineInput):
                ssh_jump_proof.gateway_authorized_keys_line("192.0.2.5", 22, PROOF_PUBLIC_KEY, also_permitted=[bad])

    def test_the_target_line_forces_the_one_command_and_restricts_the_key(self) -> None:
        line = ssh_jump_proof.target_authorized_keys_line(Path("/x/run.sh"), PROOF_PUBLIC_KEY)
        self.assertEqual(line, f'restrict,command="/x/run.sh" {PROOF_PUBLIC_KEY}')

    def test_the_documented_account_has_no_shell_and_a_forced_command_and_only_the_control_runs_commands(self) -> None:
        documented = ssh_jump_proof.GATEWAY_ACCOUNTS[0]
        self.assertEqual(documented.name, ssh_jump_proof.JUMP_USER)
        self.assertEqual((documented.shell, documented.has_forced_command, documented.runs_commands), (ssh_jump_proof.NO_SHELL, True, False))
        runners = [account.name for account in ssh_jump_proof.GATEWAY_ACCOUNTS if account.runs_commands]
        self.assertEqual(runners, [ssh_jump_proof.CONTROL_USER])
        control = ssh_jump_proof.GATEWAY_ACCOUNTS[-1]
        self.assertEqual((control.shell, control.has_forced_command), (ssh_jump_proof.LOGIN_SHELL, False))


class SshJumpProofLogTests(unittest.TestCase):
    """What the proof reads out of an sshd log at DEBUG1."""

    LOG = "\n".join(
        [
            'Connection from 127.0.0.1 port 50000 on 127.0.0.2 port 22 rdomain ""',
            "debug1: userauth_pubkey: publickey test pkalg ssh-ed25519 pkblob ED25519 SHA256:aaa/bbb+ccc [preauth]",
            "debug1: userauth_pubkey: publickey test pkalg ssh-ed25519 pkblob ED25519 SHA256:zzz [preauth]",
            "Accepted publickey for proofjump from 127.0.0.1 port 50000 ssh2: ED25519 SHA256:aaa/bbb+ccc",
            "debug1: server_request_direct_tcpip: originator 127.0.0.1 port 65535, target 127.0.0.3 port 22",
            "debug1: server_request_direct_tcpip: originator 127.0.0.1 port 65535, target 127.0.0.3 port 2222",
            "Received request from 127.0.0.1 port 50000 to connect to host 127.0.0.3 port 2222, but the request was denied.",
            'Connection from 127.0.0.1 port 50002 on 127.0.0.2 port 22 rdomain ""',
        ]
    )

    def test_accepted_logins_give_user_source_and_fingerprint(self) -> None:
        self.assertEqual(
            ssh_jump_proof.accepted_logins(self.LOG),
            [ssh_jump_proof.Accepted("proofjump", "127.0.0.1", "SHA256:aaa/bbb+ccc")],
        )

    def test_offered_fingerprints_include_a_key_that_was_not_accepted(self) -> None:
        self.assertEqual(ssh_jump_proof.offered_fingerprints(self.LOG), {"SHA256:aaa/bbb+ccc", "SHA256:zzz"})

    def test_a_forward_is_permitted_only_when_it_was_requested_and_not_denied(self) -> None:
        self.assertEqual(ssh_jump_proof.requested_forwards(self.LOG), [ssh_jump_proof.Endpoint("127.0.0.3", 22), ssh_jump_proof.Endpoint("127.0.0.3", 2222)])
        self.assertEqual(ssh_jump_proof.denied_forwards(self.LOG), [ssh_jump_proof.Endpoint("127.0.0.3", 2222)])
        self.assertEqual(ssh_jump_proof.permitted_forwards(self.LOG), [ssh_jump_proof.Endpoint("127.0.0.3", 22)])

    def test_connections_are_counted_from_the_connection_lines(self) -> None:
        self.assertEqual(ssh_jump_proof.count_connections(self.LOG), 2)
        self.assertEqual(ssh_jump_proof.count_connections(""), 0)

    def test_outputs_and_recorded_ssh_calls_are_parsed_even_when_a_call_holds_a_double_dash_argument(self) -> None:
        self.assertEqual(ssh_jump_proof.parse_outputs("a=1\nb=x=y\nnoise\n"), {"a": "1", "b": "x=y"})
        recorded = f"-T\n--\nuser@host\n{ssh_jump_proof.CALL_END}\n-F\ncfg\n{ssh_jump_proof.CALL_END}\n"
        self.assertEqual(ssh_jump_proof.parse_ssh_calls(recorded), [["-T", "--", "user@host"], ["-F", "cfg"]])


class SshJumpProofFixtureTests(unittest.TestCase):
    """The proof runs the action's own steps, and its stand-in target answers in the form the action accepts."""

    def test_the_proof_loads_the_run_text_of_the_action_unchanged(self) -> None:
        defaults, steps = ssh_jump_proof.load_action(ACTION)
        self.assertEqual([step.step_id for step in steps], ["validate", "check", "report"])
        self.assertEqual([step.script for step in steps], [step["run"] for step in ACTION_STEPS if "run" in step and step.get("id") not in ("timing", "stop-agent")])
        self.assertEqual((defaults["jump-host"], defaults["jump-key"]), ("", ""))

    def test_the_stand_in_target_prints_a_summary_line_the_report_step_reads_as_clean(self) -> None:
        report_text = action_step("report")["run"]
        found = re.search(r"(?m)^\s*re='([^']+)'$", report_text)
        assert found is not None
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "target.sh"
            script.write_text(ssh_jump_proof.TARGET_COMMAND)
            printed = subprocess.run(["sh", str(script)], env={"SSH_ORIGINAL_COMMAND": SHA}, capture_output=True, text=True, check=True).stdout
        match = re.fullmatch(found.group(1), printed.rstrip("\n"))
        self.assertIsNotNone(match, printed)
        assert match is not None
        self.assertEqual((match.group(1), match.group(2), match.group(4), match.group(5)), ("unchanged", "0", SHA, "0"))

    def test_the_self_test_workflow_runs_on_a_change_to_what_it_proves_and_every_week(self) -> None:
        doc: dict[Any, Any] = yaml.safe_load(JUMP_SELF_WORKFLOW.read_text())
        triggers = doc[True]
        self.assertEqual(set(triggers), {"pull_request", "push", "schedule"})
        # The proof, its runner, the action it proves and the workflow itself: a change to any one runs it.
        proved = {
            ".github/actions/ssh-check-hosts/**",
            "tools/ssh_jump_proof.py",
            "tools/run_workflow_steps.py",
            ".github/workflows/ssh-jump-self.yml",
        }
        self.assertTrue(proved <= set(triggers["pull_request"]["paths"]), triggers["pull_request"])
        self.assertEqual(triggers["push"], {"branches": ["main"], "paths": triggers["pull_request"]["paths"]})
        # The weekly run is the control for a dependency the path list missed.
        self.assertEqual(len(triggers["schedule"]), 1)
        self.assertRegex(triggers["schedule"][0]["cron"], r"^\d+ \d+ \* \* \d$")
        self.assertEqual(doc["permissions"], {"contents": "read"})
        self.assertEqual(list(doc["jobs"]), ["jump-proof"])
        job = doc["jobs"]["jump-proof"]
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        self.assertIn("timeout-minutes", job)
        runs = [step.get("run", "") for step in job["steps"]]
        self.assertIn("python3 tools/ssh_jump_proof.py", runs)
        text = JUMP_SELF_WORKFLOW.read_text()
        self.assertNotIn("secrets.", text)
        self.assertNotIn("continue-on-error", text)
        for target, rest in re.findall(r"(?m)^\s*(?:- )?uses:\s*(\S+)(.*)$", text):
            self.assertRegex(target, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
            self.assertRegex(rest, r"^\s+# v\d")


def git(*args: str, cwd: Path) -> str:
    """Run git in a scratch repository with no hooks and no global or system configuration, so no signing key is read."""
    command = ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "core.hooksPath=/dev/null", *args]
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True, env=env).stdout.strip()


PIN_SOURCES = (
    ("gated", lambda: find_step("plan", "pin"), lambda: find_step_named("plan", "Verify the checkout")),
    ("drift", lambda: drift_step("drift", "pin"), lambda: drift_step_named("drift", "Verify the checkout")),
)


class GhReply(NamedTuple):
    """What the stub gh answers for one read: the body on stdout, the message on stderr, the exit code."""

    out: str
    err: str = ""
    code: int = 0


TAG_OBJECT_SHA = "c" * 40
PEELED_SHA = "d" * 40
TAG_REF = "refs/tags/v1.2.3"
SHARED_REPOSITORY = "branchLeft/github-workflows"
NOT_FOUND = GhReply('{"message":"Not Found","status":"404"}', "gh: Not Found (HTTP 404)", 1)


def plain_commit(sha: str = SHA) -> GhReply:
    return GhReply(json.dumps({"sha": sha, "tree": {"sha": "9" * 40}}))


def tag_object(object_type: Any = "commit", sha: Any = PEELED_SHA, verified: Any = True, verification: bool = True) -> GhReply:
    body: dict[str, Any] = {"sha": TAG_OBJECT_SHA, "object": {"type": object_type, "sha": sha}}
    if verification:
        body["verification"] = {"verified": verified, "reason": "valid"}
    return GhReply(json.dumps(body))


class PinTests(unittest.TestCase):
    """The commit the shared actions are taken from: never empty, never the default branch."""

    def workspace(self, sandbox: Sandbox) -> Path:
        path = sandbox.dir / "ws"
        path.mkdir()
        return path

    def resolve(
        self,
        pin: Any,
        record: Any = None,
        gh_exit: int = 0,
        existing: str = "",
        tag: GhReply | None = None,
        commit: GhReply | None = None,
        temp_dir: Path | None = None,
    ) -> tuple[Sandbox, Result]:
        """Run a pin step against a run record that holds `record` as its referenced workflows.

        See test_ansible_gated_apply.comments.md, block 1.
        """
        sandbox = Sandbox(self, gh_stub=RECORD_GH_STUB)
        ws = self.workspace(sandbox)
        if existing == "directory":
            (ws / ".gw").mkdir()
        elif existing == "file":
            (ws / ".gw").write_text("")
        elif existing == "link":
            (ws / ".gw").symlink_to(sandbox.dir / "nowhere")
        body: dict[str, Any] = {"id": 1} if record is None else {"id": 1, "referenced_workflows": record}
        (sandbox.stubs / "run.json").write_text(json.dumps(body))
        (sandbox.stubs / "gh.exit").write_text(f"{gh_exit}\n")
        for kind, reply in (("tag", tag or NOT_FOUND), ("commit", commit)):
            if reply is None:
                continue
            (sandbox.stubs / f"{kind}.out").write_text(reply.out)
            (sandbox.stubs / f"{kind}.err").write_text(reply.err)
            (sandbox.stubs / f"{kind}.exit").write_text(f"{reply.code}\n")
        step = pin()
        values = {"GH_TOKEN": "TOKEN_FOR_TEST", "REPO": "org/repo", "RUN_ID": "12345", "CALLED_WORKFLOW": step["env"]["CALLED_WORKFLOW"]}
        extra = {"GITHUB_WORKSPACE": str(ws)}
        if temp_dir is not None:
            extra["TMPDIR"] = str(temp_dir)
        return sandbox, sandbox.run(step, values, extra)

    def entry(self, workflow: str, sha: str, repo: str = "branchLeft/github-workflows", ref: str = "refs/heads/main") -> dict[str, str]:
        """One referenced workflow. The default ref is a branch, as the self-test's own local call shows; a test that models a tag pin passes TAG_REF."""
        return {"path": f"{repo}/.github/workflows/{workflow}@v1.2.3", "ref": ref, "sha": sha}

    def test_the_commit_of_the_workflow_that_was_called_is_published_logged_and_read_from_the_run_record(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            workflow = pin()["env"]["CALLED_WORKFLOW"].rsplit("/", 1)[1]
            for sha in (SHA, OTHER_SHA):
                with self.subTest(file=label, sha=sha[:1]):
                    sandbox, result = self.resolve(pin,[self.entry("docs-lint.yml", "c" * 40), self.entry(workflow, sha)])
                    self.assertEqual(result.code, 0, result.log)
                    self.assertEqual(result.outputs, {"sha": sha})
                    self.assertIn(sha, result.log)
                    self.assertEqual(
                        (sandbox.stubs / "gh.log").read_text().splitlines()[0],
                        "api repos/org/repo/actions/runs/12345",
                    )

    def test_the_same_workflow_called_twice_at_one_commit_passes(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            workflow = pin()["env"]["CALLED_WORKFLOW"].rsplit("/", 1)[1]
            with self.subTest(file=label):
                _, result = self.resolve(pin,[self.entry(workflow, SHA), self.entry(workflow, SHA)])
                self.assertEqual(result.code, 0, result.log)

    def test_no_commit_two_commits_or_a_commit_of_another_repository_is_refused_and_never_falls_back(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            workflow = pin()["env"]["CALLED_WORKFLOW"].rsplit("/", 1)[1]
            cases = {
                "no referenced workflows": None,
                "an empty list": [],
                "only another workflow": [self.entry("docs-lint.yml", SHA)],
                "the same name in another repository": [self.entry(workflow, SHA, repo="evil/github-workflows")],
                "the same name in another path": [{"path": f"branchLeft/github-workflows/.github/workflows/x/{workflow}@v1", "ref": "r", "sha": SHA}],
                "two commits": [self.entry(workflow, SHA), self.entry(workflow, OTHER_SHA)],
                "an empty commit": [self.entry(workflow, "")],
                "a branch name": [self.entry(workflow, "main")],
                "an upper-case commit": [self.entry(workflow, "A" * 40)],
                "a short commit": [self.entry(workflow, "a" * 39)],
                "a long commit": [self.entry(workflow, "a" * 41)],
                "a commit with a second line": [self.entry(workflow, SHA + "\nsha=" + OTHER_SHA)],
            }
            for name, record in cases.items():
                with self.subTest(file=label, case=name):
                    _, result = self.resolve(pin,record)
                    self.assertNotEqual(result.code, 0)
                    self.assertEqual(result.outputs, {})
                    self.assertIn("Refusing to fall back", result.log)

    def test_a_run_record_that_cannot_be_read_is_refused_and_names_the_permission(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                _, result = self.resolve(pin,[], gh_exit=1)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs, {})
                self.assertIn("actions: read", result.log)

    def test_a_run_id_that_is_not_a_number_is_refused_before_any_call(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                sandbox = Sandbox(self, gh_stub=RECORD_GH_STUB)
                ws = self.workspace(sandbox)
                step = pin()
                values = {"GH_TOKEN": "T", "REPO": "org/repo", "RUN_ID": "1/../2", "CALLED_WORKFLOW": step["env"]["CALLED_WORKFLOW"]}
                result = sandbox.run(step, values, {"GITHUB_WORKSPACE": str(ws)})
                self.assertNotEqual(result.code, 0)
                self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_a_path_the_caller_already_holds_is_refused(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            workflow = pin()["env"]["CALLED_WORKFLOW"].rsplit("/", 1)[1]
            for kind in ("directory", "file", "link"):
                with self.subTest(file=label, kind=kind):
                    _, result = self.resolve(pin,[self.entry(workflow, SHA)], existing=kind)
                    self.assertNotEqual(result.code, 0)
                    self.assertEqual(result.outputs, {})
                    self.assertIn(".gw already exists", result.log)

    def reads(self, sandbox: Sandbox) -> list[str]:
        """The calls the step made, without the run record read."""
        return [line for line in (sandbox.stubs / "gh.log").read_text().splitlines() if "/actions/runs/" not in line]

    def called_workflow(self, pin: Any) -> str:
        return pin()["env"]["CALLED_WORKFLOW"].rsplit("/", 1)[1]

    def test_a_signed_tag_object_is_peeled_to_its_commit_which_is_published_and_both_are_logged(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                sandbox, result = self.resolve(pin, [self.entry(self.called_workflow(pin), TAG_OBJECT_SHA, ref=TAG_REF)], tag=tag_object())
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs, {"sha": PEELED_SHA})
                self.assertIn(f"commit {PEELED_SHA}, the commit tag object {TAG_OBJECT_SHA} points at", result.log)
                self.assertEqual(self.reads(sandbox), [f"api repos/{SHARED_REPOSITORY}/git/tags/{TAG_OBJECT_SHA}"])

    def test_a_plain_commit_is_published_after_the_tag_read_found_nothing_and_the_commit_read_answered(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                sandbox, result = self.resolve(pin, [self.entry(self.called_workflow(pin), SHA)])
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs, {"sha": SHA})
                self.assertNotIn("tag object", result.log)
                self.assertEqual(
                    self.reads(sandbox),
                    [f"api repos/{SHARED_REPOSITORY}/git/tags/{SHA}", f"api repos/{SHARED_REPOSITORY}/git/commits/{SHA} --jq .sha"],
                )

    def test_a_lightweight_tag_is_refused_and_the_commit_read_is_never_made(self) -> None:
        # A lightweight tag names the commit itself, so the tag read answers 404 and the commit read
        # would answer: the pin would be taken with no signature test. The run record's ref says it was
        # a tag pin, so that fallback is closed.
        hostile = "refs/tags/v1.0.1\n::error::injected\n::set-output name=sha::" + OTHER_SHA
        for label, pin, _ in PIN_SOURCES:
            for ref in ("refs/tags/v1.0.1", "refs/tags/a/b", hostile):
                with self.subTest(file=label, ref=ref.split("\n")[0]):
                    sandbox, result = self.resolve(pin, [self.entry(self.called_workflow(pin), SHA, ref=ref)], tag=NOT_FOUND, commit=plain_commit(SHA))
                    self.assertNotEqual(result.code, 0, f"a lightweight tag was accepted: {result.log}")
                    self.assertEqual(result.outputs, {})
                    self.assertIn("lightweight", result.log)
                    self.assertIn("Refusing to fall back to the default branch.", result.log)
                    self.assertEqual(result.log.count("::error::"), 1, result.log)
                    self.assertNotIn("\n::", result.log)
                    self.assertEqual(self.reads(sandbox), [f"api repos/{SHARED_REPOSITORY}/git/tags/{SHA}"])

    def test_the_ref_of_any_selected_entry_that_is_a_tag_makes_it_a_tag_pin(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            workflow = self.called_workflow(pin)
            for order in ((TAG_REF, "refs/heads/main"), ("refs/heads/main", TAG_REF)):
                with self.subTest(file=label, order=order):
                    record = [self.entry(workflow, SHA, ref=ref) for ref in order]
                    sandbox, result = self.resolve(pin, record, tag=NOT_FOUND, commit=plain_commit(SHA))
                    self.assertNotEqual(result.code, 0, result.log)
                    self.assertEqual(result.outputs, {})
                    self.assertIn("lightweight", result.log)

    def test_a_ref_on_another_workflow_does_not_make_this_pin_a_tag_pin(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                record = [self.entry("docs-lint.yml", OTHER_SHA, ref=TAG_REF), self.entry(self.called_workflow(pin), SHA)]
                _, result = self.resolve(pin, record)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs, {"sha": SHA})

    def test_a_branch_a_commit_or_a_missing_ref_still_passes_through_the_commit_read(self) -> None:
        # Only a tag pin is closed here. A branch or commit pin is refused by the caller's own
        # CI (shared-infra CI-5 accepts only an exact release tag), not by this check.
        for label, pin, _ in PIN_SOURCES:
            workflow = self.called_workflow(pin)
            cases: dict[str, dict[str, str]] = {
                "a branch": self.entry(workflow, SHA, ref="refs/heads/main"),
                "a pull request": self.entry(workflow, SHA, ref="refs/pull/7/merge"),
                "a tag-like branch name": self.entry(workflow, SHA, ref="refs/heads/refs/tags/x"),
                "an empty ref": self.entry(workflow, SHA, ref=""),
                "no ref": {key: value for key, value in self.entry(workflow, SHA).items() if key != "ref"},
            }
            for name, entry in cases.items():
                with self.subTest(file=label, case=name):
                    sandbox, result = self.resolve(pin, [entry])
                    self.assertEqual(result.code, 0, result.log)
                    self.assertEqual(result.outputs, {"sha": SHA})
                    self.assertEqual(
                        self.reads(sandbox),
                        [f"api repos/{SHARED_REPOSITORY}/git/tags/{SHA}", f"api repos/{SHARED_REPOSITORY}/git/commits/{SHA} --jq .sha"],
                    )

    def test_every_answer_that_is_not_a_verified_tag_of_a_commit_or_a_plain_commit_is_refused_and_publishes_nothing(self) -> None:
        cases: dict[str, tuple[GhReply, GhReply | None, str]] = {
            "an unverified tag": (tag_object(verified=False), None, "not a verified tag (verified: false)"),
            "a tag with no verification": (tag_object(verification=False), None, "(verified: missing)"),
            "a verified flag that is the text true": (tag_object(verified="true"), None, "(verified: missing)"),
            "a verified flag that is the number one": (tag_object(verified=1), None, "(verified: missing)"),
            "a tag pointing at a tag": (tag_object(object_type="tag"), None, "of type tag, not a commit"),
            "a tag pointing at a tree": (tag_object(object_type="tree"), None, "of type tree, not a commit"),
            "a tag pointing at a blob": (tag_object(object_type="blob"), None, "of type blob, not a commit"),
            "a tag with no object type": (tag_object(object_type=None), None, "of type missing"),
            "a tag with a type that is not text": (tag_object(object_type=["commit"]), None, "of type missing"),
            "a tag with an empty type": (tag_object(object_type=""), None, "of type missing"),
            "a short commit id": (tag_object(sha="d" * 39), None, f"(found {'d' * 39})"),
            "a long commit id": (tag_object(sha="d" * 41), None, f"(found {'d' * 41})"),
            "an upper-case commit id": (tag_object(sha="D" * 40), None, f"(found {'D' * 40})"),
            "a commit id that is missing": (tag_object(sha=None), None, "(found missing)"),
            "a commit id that is a number": (tag_object(sha=7), None, "(found missing)"),
            "a commit id that is very long": (tag_object(sha="d" * 500), None, "(found " + "d" * 41 + ")"),
            "an answer that is not JSON": (GhReply("<html>oops</html>"), None, "could not be read"),
            "an answer that is an empty object": (GhReply("{}"), None, "of type missing"),
            "an answer whose object is text": (GhReply('{"object": "x"}'), None, "could not be read"),
            "a forbidden tag read": (GhReply('{"message":"Forbidden"}', "gh: Forbidden (HTTP 403)", 1), None, "answered: gh: Forbidden (HTTP 403)"),
            "a failing tag read": (GhReply("", "gh: Server Error (HTTP 500)", 1), None, "answered: gh: Server Error (HTTP 500)"),
            "a tag read that never reached GitHub": (GhReply("", "error connecting to api.github.com", 1), None, "answered: error connecting"),
            "a tag read that fails with no message": (GhReply("", "", 1), None, "answered: )"),
            "a tag read whose message only mentions a 404": (GhReply("", "gh: HTTP 404 was seen (HTTP 502)", 1), None, "answered: gh: HTTP 404 was seen"),
            "neither a tag object nor a commit": (NOT_FOUND, NOT_FOUND, "neither a tag object nor a commit"),
            "a forbidden commit read": (NOT_FOUND, GhReply("", "gh: Forbidden (HTTP 403)", 1), "answered: gh: Forbidden (HTTP 403)"),
            "a failing commit read": (NOT_FOUND, GhReply("", "gh: Server Error (HTTP 500)", 1), "answered: gh: Server Error (HTTP 500)"),
            "a commit read of another id": (NOT_FOUND, plain_commit(OTHER_SHA), "answered a different id"),
            "a commit read with no id": (NOT_FOUND, GhReply("{}"), "answered a different id"),
            "a commit read that is not JSON": (NOT_FOUND, GhReply("not json"), "answered a different id"),
        }
        for label, pin, _ in PIN_SOURCES:
            for name, (tag, commit, finding) in cases.items():
                with self.subTest(file=label, case=name):
                    ref = "refs/heads/main" if tag is NOT_FOUND else TAG_REF
                    sandbox, result = self.resolve(pin, [self.entry(self.called_workflow(pin), SHA, ref=ref)], tag=tag, commit=commit)
                    self.assertNotEqual(result.code, 0, f"{name} was accepted: {result.log}")
                    self.assertEqual(result.outputs, {})
                    self.assertIn(finding, result.log)
                    self.assertIn("Refusing to fall back to the default branch.", result.log)
                    self.assertEqual(result.log.count("::error::"), 1)

    def test_a_tag_read_that_fails_for_any_reason_but_a_404_never_reaches_the_commit_read(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            for stderr in ("gh: Forbidden (HTTP 403)", "gh: Server Error (HTTP 500)", "error connecting to api.github.com", ""):
                with self.subTest(file=label, stderr=stderr):
                    sandbox, result = self.resolve(pin, [self.entry(self.called_workflow(pin), SHA)], tag=GhReply("", stderr, 1))
                    self.assertNotEqual(result.code, 0)
                    self.assertEqual(self.reads(sandbox), [f"api repos/{SHARED_REPOSITORY}/git/tags/{SHA}"])

    def test_a_tag_that_peels_to_a_commit_is_never_checked_as_a_plain_commit_and_the_shared_repository_is_read_not_the_callers(self) -> None:
        for label, pin, _ in PIN_SOURCES:
            with self.subTest(file=label):
                sandbox, _ = self.resolve(pin, [self.entry(self.called_workflow(pin), TAG_OBJECT_SHA, ref=TAG_REF)], tag=tag_object(verified=False))
                for call in self.reads(sandbox):
                    self.assertTrue(call.startswith(f"api repos/{SHARED_REPOSITORY}/git/tags/"), call)
                self.assertEqual(len(self.reads(sandbox)), 1)

    def test_text_the_api_or_gh_sends_back_cannot_add_a_workflow_command_or_a_second_line_to_the_message(self) -> None:
        hostile = "x\n::error::injected\n::set-output name=sha::" + OTHER_SHA
        cases = {
            "a type": (tag_object(object_type=hostile), None),
            "a commit id": (tag_object(sha=hostile), None),
            "a tag read message": (GhReply("", "gh: Forbidden (HTTP 403)\n" + hostile, 1), None),
            "a first line of tag read message": (GhReply("", hostile, 1), None),
            "a commit read message": (NOT_FOUND, GhReply("", hostile, 1)),
        }
        # The ref the run record names is text too: a tag ref carrying a workflow command.
        refs = {name: "refs/heads/main" if tag is NOT_FOUND else TAG_REF for name, (tag, _) in cases.items()}
        refs["a ref"] = "refs/tags/v1\n::error::injected\n::set-output name=sha::" + OTHER_SHA
        cases["a ref"] = (NOT_FOUND, None)
        for label, pin, _ in PIN_SOURCES:
            for name, (tag, commit) in cases.items():
                with self.subTest(file=label, case=name):
                    _, result = self.resolve(pin, [self.entry(self.called_workflow(pin), SHA, ref=refs[name])], tag=tag, commit=commit)
                    self.assertNotEqual(result.code, 0)
                    self.assertEqual(result.outputs, {})
                    self.assertEqual(result.log.count("::error::"), 1, result.log)
                    self.assertNotIn("\n::", result.log)

    def test_the_scratch_file_for_the_error_text_is_removed_on_success_and_on_failure(self) -> None:
        answers = (
            ("peeled", {"tag": tag_object()}),
            ("plain", {}),
            ("refused", {"tag": tag_object(verified=False)}),
            ("unreadable", {"tag": GhReply("", "gh: Server Error (HTTP 500)", 1)}),
        )
        for label, pin, _ in PIN_SOURCES:
            for name, answer in answers:
                with self.subTest(file=label, answer=name):
                    scratch = Path(tempfile.mkdtemp(prefix="pin-temp-"))
                    self.addCleanup(shutil.rmtree, scratch, True)
                    self.resolve(pin, [self.entry(self.called_workflow(pin), SHA)], temp_dir=scratch, **answer)
                    self.assertEqual(list(scratch.iterdir()), [])

    def test_each_workflow_names_its_own_file_as_the_one_it_looks_for(self) -> None:
        self.assertEqual(
            find_step("plan", "pin")["env"]["CALLED_WORKFLOW"],
            "branchLeft/github-workflows/.github/workflows/ansible-gated-apply.yml",
        )
        self.assertEqual(
            drift_step("drift", "pin")["env"]["CALLED_WORKFLOW"],
            "branchLeft/github-workflows/.github/workflows/ansible-drift-check.yml",
        )

    def checkout(self, sandbox: Sandbox, with_action: bool = True) -> tuple[Path, str, str]:
        ws = self.workspace(sandbox)
        gw = ws / ".gw"
        gw.mkdir()
        git("init", "-q", cwd=gw)
        if with_action:
            target = gw / ".github/actions/ssh-check-hosts"
            target.mkdir(parents=True)
            (target / "action.yml").write_text("name: stand-in\n")
        else:
            (gw / "README").write_text("nothing\n")
        git("add", "-A", cwd=gw)
        git("commit", "-q", "-m", "first", cwd=gw)
        first = git("rev-parse", "HEAD", cwd=gw)
        git("commit", "-q", "--allow-empty", "-m", "second", cwd=gw)
        return ws, first, git("rev-parse", "HEAD", cwd=gw)

    def test_the_checkout_must_be_exactly_the_pinned_commit_and_hold_the_action(self) -> None:
        for label, _, verify in PIN_SOURCES:
            with self.subTest(file=label):
                sandbox = Sandbox(self)
                ws, first, second = self.checkout(sandbox)
                env = {"GITHUB_WORKSPACE": str(ws)}
                self.assertEqual(sandbox.run(verify(), {"PINNED_SHA": second}, env).code, 0)
                landed_elsewhere = sandbox.run(verify(), {"PINNED_SHA": first}, env)
                self.assertNotEqual(landed_elsewhere.code, 0)
                self.assertIn("not at the commit", landed_elsewhere.log)
                self.assertNotEqual(sandbox.run(verify(), {"PINNED_SHA": ""}, env).code, 0)
                bare = Sandbox(self)
                ws, _, head = self.checkout(bare, with_action=False)
                self.assertNotEqual(bare.run(verify(), {"PINNED_SHA": head}, {"GITHUB_WORKSPACE": str(ws)}).code, 0)


def drift_guard_env(**changes: str) -> dict[str, str]:
    values = {
        "EVENT_NAME": "schedule",
        "REF": "refs/heads/main",
        "DEFAULT_BRANCH": "main",
        "IS_FORK": "false",
        "SHA": SHA,
        "ENVIRONMENT": "ansible-plan",
        "HOST_LABEL": "edge-1",
        "HOST_TIMEOUT": "65",
        "CHECK_TIMEOUT": "90",
        "CHECK_REF": "",
        "GH_TOKEN": "TOKEN_FOR_TEST",
        "REPO": "org/repo",
    }
    values.update(changes)
    return values


# Answers `gh api repos/org/repo/compare/BASE...HEAD --jq .status` from stubs/compare.status (the word
# GitHub gives for HEAD against BASE) and stubs/compare.exit, and records every call.
COMPARE_GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/gh.log"
[ "$1" = api ] || exit 98
case "$2" in
  repos/*/compare/*) ;;
  *) exit 98 ;;
esac
code=$(cat "$STUB_DIR/compare.exit" 2> /dev/null || echo 0)
if [ "$code" != 0 ]; then
  echo "gh: HTTP 404" >&2
  exit "$code"
fi
cat "$STUB_DIR/compare.status"
"""


class DriftGuardTests(unittest.TestCase):
    def guard(self, **changes: str) -> Result:
        return Sandbox(self).run(drift_step("drift", "guard"), drift_guard_env(**changes))

    def test_a_schedule_and_a_manual_run_on_the_default_branch_pass_and_say_so(self) -> None:
        for event in ("schedule", "workflow_dispatch"):
            for branch in ("main", "trunk"):
                with self.subTest(event=event, branch=branch):
                    result = self.guard(EVENT_NAME=event, DEFAULT_BRANCH=branch, REF=f"refs/heads/{branch}")
                    self.assertEqual(result.code, 0, result.log)
                    self.assertEqual(result.outputs, {"refused": "false", "passed": "true", "budget": "85", "sha": SHA})

    def test_every_other_event_branch_fork_commit_or_label_is_refused_and_flagged_as_a_refusal(self) -> None:
        cases = {
            "push": {"EVENT_NAME": "push"},
            "pull request": {"EVENT_NAME": "pull_request", "REF": "refs/pull/1/merge"},
            "workflow run": {"EVENT_NAME": "workflow_run"},
            "repository dispatch": {"EVENT_NAME": "repository_dispatch"},
            "empty event": {"EVENT_NAME": ""},
            "another branch": {"REF": "refs/heads/feature"},
            "a tag": {"REF": "refs/tags/v1.0.0"},
            "payload without the default branch": {"DEFAULT_BRANCH": "", "REF": "refs/heads/"},
            "a fork": {"IS_FORK": "true"},
            "payload without the fork flag": {"IS_FORK": ""},
            "short commit": {"SHA": "a" * 39},
            "upper-case commit": {"SHA": "A" * 40},
            "commit with a second line": {"SHA": SHA + "\n" + SHA},
            "empty environment": {"ENVIRONMENT": ""},
            "environment with a space": {"ENVIRONMENT": "ansible plan"},
            "environment with a second line": {"ENVIRONMENT": "ansible-plan\nx"},
            "environment of 65 characters": {"ENVIRONMENT": "a" * 65},
            "environment starting with a dash": {"ENVIRONMENT": "-plan"},
            "empty label": {"HOST_LABEL": ""},
            "label with a space": {"HOST_LABEL": "edge 1"},
            "label with a second line": {"HOST_LABEL": "edge-1\nx"},
            "label of 33 characters": {"HOST_LABEL": "a" * 33},
            "label starting with a dash": {"HOST_LABEL": "-edge"},
            "host timeout of zero": {"HOST_TIMEOUT": "0"},
            "host timeout that is not a number": {"HOST_TIMEOUT": "65.5"},
            "empty host timeout": {"HOST_TIMEOUT": ""},
            "check timeout that is not a number": {"CHECK_TIMEOUT": "ninety"},
            "check timeout below ten minutes": {"CHECK_TIMEOUT": "9"},
            "check timeout above 350 minutes": {"CHECK_TIMEOUT": "351"},
            "check timeout with a second line": {"CHECK_TIMEOUT": "90\n90"},
        }
        for name, changes in cases.items():
            with self.subTest(case=name):
                result = self.guard(**changes)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs, {"refused": "true"})

    def test_the_hosts_get_five_minutes_less_than_the_job_bound(self) -> None:
        for check, budget in (("10", "5"), ("90", "85"), ("350", "345")):
            with self.subTest(check=check):
                result = self.guard(CHECK_TIMEOUT=check)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["budget"], budget)

    def test_a_label_of_thirty_two_characters_passes(self) -> None:
        self.assertEqual(self.guard(HOST_LABEL="a" + "b" * 31).code, 0)

    def compare(self, status: str = "ahead", code: int = 0, **changes: str) -> tuple[Result, Sandbox]:
        sandbox = Sandbox(self, COMPARE_GH_STUB)
        sandbox.stubs.joinpath("compare.status").write_text(status + "\n")
        sandbox.stubs.joinpath("compare.exit").write_text(f"{code}\n")
        return sandbox.run(drift_step("drift", "guard"), drift_guard_env(**changes)), sandbox

    def test_no_ref_asks_the_hosts_about_the_head_and_reads_nothing_from_github(self) -> None:
        sandbox = Sandbox(self, COMPARE_GH_STUB)
        result = sandbox.run(drift_step("drift", "guard"), drift_guard_env())
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["sha"], SHA)
        self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_the_head_itself_as_the_ref_passes_without_a_comparison(self) -> None:
        sandbox = Sandbox(self, COMPARE_GH_STUB)
        result = sandbox.run(drift_step("drift", "guard"), drift_guard_env(CHECK_REF=SHA))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["sha"], SHA)
        self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_an_ancestor_of_the_head_is_what_the_hosts_are_asked_about(self) -> None:
        result, sandbox = self.compare("ahead", CHECK_REF=OTHER_SHA)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["sha"], OTHER_SHA)
        self.assertEqual(result.outputs["passed"], "true")
        self.assertEqual((sandbox.stubs / "gh.log").read_text().splitlines(), [f"api repos/org/repo/compare/{OTHER_SHA}...{SHA} --jq .status"])

    def test_a_commit_that_is_not_an_ancestor_of_the_head_is_refused_and_flagged_as_a_refusal(self) -> None:
        for status in ("behind", "diverged", "identical", "", "ahead_by_one"):
            with self.subTest(status=status):
                result, _ = self.compare(status, CHECK_REF=OTHER_SHA)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs, {"refused": "true"})
                self.assertIn("ref input", result.log)

    def test_a_ref_that_cannot_be_compared_is_refused(self) -> None:
        result, _ = self.compare("ahead", code=1, CHECK_REF=OTHER_SHA)
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs, {"refused": "true"})

    def test_a_ref_that_is_not_a_full_commit_id_is_refused_before_github_is_asked(self) -> None:
        for ref in ("main", "refs/heads/main", "v1.0.0", "A" * 40, "a" * 39, "a" * 41, OTHER_SHA + "\n" + SHA, "a" * 40 + " ", "HEAD~1"):
            with self.subTest(ref=ref):
                result, sandbox = self.compare("ahead", CHECK_REF=ref)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs, {"refused": "true"})
                self.assertFalse((sandbox.stubs / "gh.log").exists())

    def test_a_ref_never_widens_what_the_guard_judges_of_the_run(self) -> None:
        for changes in ({"EVENT_NAME": "push"}, {"REF": "refs/heads/feature"}, {"REF": "refs/tags/v1.0.0"}, {"IS_FORK": "true"}):
            with self.subTest(changes=changes):
                result, _ = self.compare("ahead", CHECK_REF=OTHER_SHA, **changes)
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs, {"refused": "true"})

    def test_the_hosts_and_the_checkout_are_given_the_commit_the_guard_chose(self) -> None:
        self.assertEqual(drift_step("drift", "check")["with"]["sha"], "${{ steps.guard.outputs.sha }}")
        checkout = drift_step_named("drift", "Check out the repository with its whole history")
        self.assertEqual(checkout["with"]["ref"], "${{ steps.guard.outputs.sha }}")
        self.assertEqual(DRIFT_DOC[True]["workflow_call"]["inputs"]["ref"]["default"], "")


def drift_answers(**kinds: tuple[int, str, str]) -> dict[str, tuple[int, str, str]]:
    """Host answers by destination, in the order given."""
    return {f"ci@{name}": answer for name, answer in kinds.items()}


DRIFT_CLEAN = (0, CLEAN, "")


def drifted(count: int = 2) -> tuple[int, str, str]:
    return (11, summary_line("would-change", 11, "check", "@SHA@", count), "--- before\n+++ after\n-greeting = OLD\n+greeting = NEW\n")


def refused(code: int, verdict: str, reason: str) -> tuple[int, str, str]:
    return (code, summary_line(verdict, code, "check", "@SHA@", 0, reason), "")


class DriftReportTests(unittest.TestCase):
    """The check and report steps with fail-on-changes: what is red, and what the outcome says."""

    def run_report(self, answers: dict[str, tuple[int, str, str]], fail_on_changes: str = "true") -> Result:
        sandbox = Sandbox(self)
        for dest, (code, out, err) in answers.items():
            sandbox.host(dest, code, out, err)
        listed = "".join(f"{dest}\n" for dest in answers)
        checked = sandbox.run(action_step("check"), check_env(HOSTS=listed))
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env(FAIL_ON_CHANGES=fail_on_changes))
        for name in answers:
            self.assertNotIn(name, result.log + result.summary + json.dumps(result.outputs), name)
            self.assertNotIn(name.split("@")[1], result.log + result.summary + json.dumps(result.outputs), name)
        return result

    def test_every_host_clean_is_green_with_no_drift_and_no_changes(self) -> None:
        result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=DRIFT_CLEAN))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["outcome"], "ok")
        self.assertEqual(result.outputs["has_changes"], "false")
        self.assertEqual(result.outputs["detail"], "none")
        self.assertTrue(result.summary.splitlines()[0].startswith("No drift:"), result.summary)

    def test_a_host_that_would_change_is_red_in_a_drift_check_and_green_in_a_plan(self) -> None:
        for drifting in (1, 2, 3):
            with self.subTest(drifting=drifting):
                answers = drift_answers(alpha=DRIFT_CLEAN, beta=drifted(), gamma=drifted(5), delta=drifted(7))
                answers = dict(list(answers.items())[: 1 + drifting])
                red = self.run_report(answers)
                self.assertNotEqual(red.code, 0)
                self.assertEqual(red.outputs["outcome"], "drift")
                self.assertEqual(red.outputs["detail"], f"drift: {drifting} changed")
                first = red.summary.splitlines()[0]
                self.assertTrue(first.startswith("Not clean at commit"), first)
                self.assertIn(f"drift: {drifting} changed", first)
                self.assertNotIn("approval", first)
                green = self.run_report(answers, fail_on_changes="false")
                self.assertEqual(green.code, 0, green.log)
                self.assertEqual(green.outputs["has_changes"], "true")
                self.assertTrue(green.summary.splitlines()[0].startswith(f"Changes: {drifting} of"), green.summary)

    def test_a_refusal_is_not_drift_and_names_its_reason(self) -> None:
        cases = [
            (refused(21, "busy", "ok"), "refused: busy"),
            (refused(20, "refused", "not-on-main"), "refused: not-on-main"),
            (refused(20, "refused", "rollback"), "refused: rollback"),
            (refused(20, "refused", "signer-not-allowed"), "refused: signer-not-allowed"),
            (refused(20, "refused", "playbook-not-allowed"), "refused: playbook-not-allowed"),
            (refused(20, "refused", "an-unlisted-reason"), "refused: other"),
        ]
        for answer, kind in cases:
            with self.subTest(kind=kind):
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], "refused")
                self.assertEqual(result.outputs["detail"], f"{kind} (1)")
                self.assertIn(f"| {kind} |", result.summary)
                self.assertNotIn("drift:", result.summary)

    def test_a_real_refusal_line_with_no_count_is_read_as_its_refusal(self) -> None:
        # pull_trigger.py prints changed=- on a refusal and a busy host, not a count: the judge must read that line.
        cases = [
            (20, "refused", "not-on-main", "refused: not-on-main"),
            (20, "refused", "rollback", "refused: rollback"),
            (20, "refused", "unsigned", "refused: unsigned"),
            (20, "refused", "bad-signature", "refused: bad-signature"),
            (20, "refused", "signer-not-allowed", "refused: signer-not-allowed"),
            (20, "refused", "playbook-not-allowed", "refused: playbook-not-allowed"),
            (20, "refused", "an-unlisted-reason", "refused: other"),
            (21, "busy", "ok", "refused: busy"),
        ]
        for code, verdict, reason, kind in cases:
            with self.subTest(kind=kind):
                answer = (code, real_refusal(verdict, code, "check", reason), "")
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], "refused")
                self.assertEqual(result.outputs["detail"], f"{kind} (1)")
                self.assertIn(f"| {kind} |", result.summary)
                self.assertNotIn("drift:", result.summary)

    def test_a_real_failure_line_with_no_count_is_a_failed_host_and_not_no_answer(self) -> None:
        cases = [(30, "failed", "playbook-failed"), (31, "timed-out", "timeout"), (40, "error", "internal-error")]
        for code, verdict, reason in cases:
            with self.subTest(verdict=verdict):
                answer = (code, real_refusal(verdict, code, "check", reason), "")
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], "failed")
                self.assertEqual(result.outputs["detail"], "failed (1)")

    def test_a_real_refusal_line_that_carries_the_hosts_floor_is_read_as_its_refusal(self) -> None:
        # The host's floor rides the end of the line when the host refuses a rollback: the judge must still read it.
        answer = (20, real_refusal("refused", 20, "check", "rollback", floor=f" floor={OTHER_SHA}"), "")
        result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["outcome"], "refused")
        self.assertEqual(result.outputs["detail"], "refused: rollback (1)")
        self.assertIn("| refused: rollback |", result.summary)
        self.assertNotIn("drift:", result.summary)

    def test_a_dash_count_never_makes_an_unchanged_host_clean_or_a_would_change_host_drift(self) -> None:
        cases = [(0, "unchanged"), (11, "would-change")]
        for code, verdict in cases:
            with self.subTest(verdict=verdict):
                answer = (code, real_refusal(verdict, code, "check", "ok"), "")
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], "failed")
                self.assertEqual(result.outputs["detail"], "failed (1)")

    def test_a_count_that_is_neither_a_number_nor_a_dash_is_still_no_answer(self) -> None:
        for bad in ("x", ""):
            with self.subTest(changed=bad):
                answer = (20, summary_line("refused", 20, "check", "@SHA@", bad, "rollback"), "")
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], "no-answer")
                self.assertEqual(result.outputs["detail"], "no usable answer (1)")

    def test_an_unreachable_host_an_unreadable_answer_and_a_failed_playbook_are_each_named_and_red(self) -> None:
        cases = [
            ((255, "", "ssh: connect to host: refused\n"), "unreachable", "unreachable (1)"),
            ((0, "hello\n", ""), "no-answer", "no usable answer (1)"),
            ((0, "", ""), "no-answer", "no usable answer (1)"),
            ((30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), ""), "failed", "failed (1)"),
            ((31, summary_line("timed-out", 31, "check", "@SHA@", 0, "timeout"), ""), "failed", "failed (1)"),
            ((40, summary_line("error", 40, "check", "@SHA@", 0, "internal"), ""), "failed", "failed (1)"),
            ((0, summary_line("unchanged", 0, "check", "@SHA@", 2), ""), "failed", "failed (1)"),
        ]
        for answer, outcome, detail in cases:
            with self.subTest(outcome=outcome, detail=detail, exit=answer[0]):
                result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
                self.assertNotEqual(result.code, 0)
                self.assertEqual(result.outputs["outcome"], outcome)
                self.assertEqual(result.outputs["detail"], detail)

    def test_a_drifted_host_whose_diff_is_withheld_is_named_as_withheld_and_not_as_drift(self) -> None:
        secret = (11, summary_line("would-change", 11, "check", "@SHA@", 1), "+api_token = 01234567" "89abcdef\n")
        large = (11, summary_line("would-change", 11, "check", "@SHA@", 1), "+line of changed text\n" * 20000)
        for answer in (secret, large):
            result = self.run_report(drift_answers(alpha=DRIFT_CLEAN, beta=answer))
            self.assertNotEqual(result.code, 0)
            self.assertEqual(result.outputs["outcome"], "withheld")
            self.assertEqual(result.outputs["detail"], "diff withheld (1)")
            self.assertNotIn("0123456789abcdef", result.summary + result.log)

    def test_more_than_one_kind_gives_a_mixed_outcome_with_every_kind_counted(self) -> None:
        answers = drift_answers(alpha=drifted(), bravo=drifted(), charlie=refused(21, "busy", "ok"), delta=(255, "", ""), echo=DRIFT_CLEAN)
        result = self.run_report(answers)
        self.assertNotEqual(result.code, 0)
        self.assertEqual(result.outputs["outcome"], "mixed")
        self.assertEqual(result.outputs["detail"], "drift: 2 changed; refused: busy (1); unreachable (1)")

    def test_two_kinds_of_refusal_are_still_one_refused_outcome(self) -> None:
        answers = drift_answers(alpha=refused(21, "busy", "ok"), bravo=refused(20, "refused", "rollback"))
        result = self.run_report(answers)
        self.assertEqual(result.outputs["outcome"], "refused")
        self.assertEqual(result.outputs["detail"], "refused: busy (1); refused: rollback (1)")


class ReportLogTests(unittest.TestCase):
    """The report step prints, for each host it asked, clean or not, one line with the reason (issue 73).

    See test_ansible_gated_apply.comments.md, block 2.
    """

    HOST_LINE = re.compile(r"^::(error|notice)::host [0-9]+: ")
    STRICT = re.compile(
        r"^::(error|notice)::host [0-9]+: kind=(ok|unreachable|no-answer|failed|refused: [a-z-]+|withheld|drift); "
        r"note=[A-Za-z0-9 _./:;,()=-]+; scan-hits=(none|[a-z-]+(, [a-z-]+)*); diff-bytes=[0-9]+; running-total=[0-9]+; limit=(none|per-host|total|per-host,total); "
        r"playbook=([A-Za-z0-9_./-]+|-)$"
    )
    PLAYBOOK = "ansible/playbooks/host.yml"
    SECRET_LINES = {
        "private-key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        "aws-access-key": "AKIA" + "ABCDEFGHIJKLMNOP",
        "github-token": "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "slack-token": "xoxb-" "0123456789-abcdefghij",
        "payment-key": "sk_" + "live_0123456789abcdefghijABCD",
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJ" "zdWIiOiIxMjM0NTY3ODkwIn0.",
        "credential-assignment": "api_token = 01234567" "89abcdef",
        "ci-key-material": "FAKE_PRIVATE_KEY_BODY_LINE_ONE_0123456789",
    }

    def report(
        self,
        answers: dict[str, tuple[int, str, str]],
        fail_on_changes: str = "false",
        jump_host: str = "",
        tamper: Any = None,
        jump2_host: str = "",
    ) -> tuple[Sandbox, Result]:
        sandbox = Sandbox(self)
        for dest, (code, out, err) in answers.items():
            sandbox.host(dest, code, out, err)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{dest}\n" for dest in answers)))
        self.assertEqual(checked.code, 0, checked.log)
        if tamper is not None:
            tamper(sandbox)
        return sandbox, sandbox.run(
            action_step("report"), report_env(FAIL_ON_CHANGES=fail_on_changes, JUMP_HOST=jump_host, JUMP2_HOST=jump2_host)
        )

    def every_host_line(self, result: Result) -> list[str]:
        return [line for line in result.proc.stdout.splitlines() if self.HOST_LINE.match(line)]

    def host_lines(self, result: Result) -> list[str]:
        """The lines of the hosts that are not clean; a clean host's `kind=ok` line is left out."""
        return [line for line in self.every_host_line(result) if " kind=ok; " not in line]

    def second_host_line(self, answer: tuple[int, str, str], fail_on_changes: str = "false") -> str:
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=answer), fail_on_changes)
        lines = self.host_lines(result)
        self.assertEqual(len(lines), 1, result.log)
        self.assertRegex(lines[0], self.STRICT)
        return lines[0]

    def test_an_unreachable_host_prints_its_kind_and_not_its_name_or_its_error_text(self) -> None:
        answer = (255, "", "ssh: connect to host bravo port 22: STDERR_PLANT refused\n")
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=answer))
        self.assertEqual(
            self.host_lines(result),
            ["::error::host 2: kind=unreachable; note=the SSH connection failed (exit 255); scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=-"],
        )
        for text in ("bravo", "STDERR_PLANT", "port 22"):
            self.assertNotIn(text, result.log)

    def test_a_call_stopped_at_its_limit_is_a_no_answer_that_says_so(self) -> None:
        self.assertEqual(
            self.second_host_line((124, "", "")),
            "::error::host 2: kind=no-answer; note=the call was stopped at its limit (exit 124); scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=-",
        )

    def test_a_host_reached_after_the_time_was_spent_says_it_was_not_asked(self) -> None:
        hosts = [HOST_ONE, HOST_TWO, "deploy@host-three"]
        sandbox = Sandbox(self)
        for dest in hosts:
            sandbox.host(dest, 0, CLEAN)
        sandbox.clock(1000, 1000, 1060, 1130)
        checked = sandbox.run(action_step("check"), check_env(HOSTS="".join(f"{h}\n" for h in hosts), TOTAL_TIMEOUT_MINUTES="2"))
        self.assertEqual(checked.code, 0, checked.log)
        result = sandbox.run(action_step("report"), report_env())
        self.assertEqual(
            self.host_lines(result),
            [
                "::error::host 3: kind=no-answer; note=not asked: the time given to the check was spent before this host; "
                "scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=-"
            ],
        )

    def test_an_answer_for_another_commit_shows_the_playbook_it_named(self) -> None:
        answer = (0, summary_line("unchanged", 0, "check", OTHER_SHA, 0), "")
        self.assertEqual(
            self.second_host_line(answer),
            f"::error::host 2: kind=no-answer; note=the summary line names another commit or exit status (exit 0); "
            f"scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook={self.PLAYBOOK}",
        )

    def test_an_answer_that_is_not_one_summary_line_prints_no_playbook_and_none_of_its_text(self) -> None:
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=(0, "garbage OUTPUT_PLANT\n", "")))
        self.assertEqual(
            self.host_lines(result),
            ["::error::host 2: kind=no-answer; note=the host did not answer with one summary line (exit 0); scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=-"],
        )
        self.assertNotIn("OUTPUT_PLANT", result.log)

    def test_a_refusal_a_busy_host_and_a_failure_print_their_kind_and_reason(self) -> None:
        cases = [
            (refused(20, "refused", "rollback"), "refused: rollback", "verdict refused, reason rollback, exit 20"),
            (refused(20, "refused", "an-unlisted-reason"), "refused: other", "verdict refused, reason an-unlisted-reason, exit 20"),
            (refused(21, "busy", "ok"), "refused: busy", "verdict busy, reason ok, exit 21"),
            ((20, real_refusal("refused", 20, "check", "unsigned"), ""), "refused: unsigned", "verdict refused, reason unsigned, exit 20"),
            ((21, real_refusal("busy", 21, "check", "ok"), ""), "refused: busy", "verdict busy, reason ok, exit 21"),
            (
                (30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), "fatal: ERR_PLANT\n"),
                "failed",
                "verdict failed, reason playbook-failed, exit 30",
            ),
        ]
        for answer, kind, note in cases:
            # The diff is the answer's standard error, so its size is that text's length.
            size = len(answer[2])
            with self.subTest(kind=kind, note=note):
                self.assertEqual(
                    self.second_host_line(answer),
                    f"::error::host 2: kind={kind}; note={note}; scan-hits=none; "
                    f"diff-bytes={len(answer[2])}; running-total={len(answer[2])}; limit=none; playbook={self.PLAYBOOK}",
                )

    def test_a_withheld_diff_prints_the_pattern_name_and_never_the_text_it_matched(self) -> None:
        body = "+api_token = 01234567" "89abcdef\n"
        answer = (11, summary_line("would-change", 11, "check", "@SHA@", 1), body)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=answer))
        self.assertEqual(
            self.host_lines(result),
            [
                "::error::host 2: kind=withheld; note=the diff matched a secret pattern (credential-assignment) and is withheld; "
                f"scan-hits=credential-assignment; diff-bytes={len(body)}; running-total=0; limit=none; playbook={self.PLAYBOOK}"
            ],
        )
        self.assertNotIn("0123456789abcdef", result.log)

    def test_a_diff_too_large_to_show_prints_its_kind_with_no_hits(self) -> None:
        body = "+line of changed text\n" * 20000
        answer = (11, summary_line("would-change", 11, "check", "@SHA@", 1), body)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=answer))
        self.assertEqual(
            self.host_lines(result),
            [
                "::error::host 2: kind=withheld; note=the diff is too large to show whole, so it cannot be approved from here; "
                f"scan-hits=none; diff-bytes={len(body)}; running-total=0; limit=per-host; playbook={self.PLAYBOOK}"
            ],
        )
        self.assertNotIn("line of changed text", result.log)

    def boundary_case(self, body: str, expected_bytes: int, shown: bool) -> None:
        self.assertEqual(len(body.encode("latin-1")), expected_bytes)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body)))
        if shown:
            self.assertEqual(result.code, 0, result.log)
            self.assertEqual(
                self.host_lines(result),
                [f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes={expected_bytes}; running-total={expected_bytes}; limit=none; playbook={self.PLAYBOOK}"],
            )
            self.assertIn(body, result.summary)
        else:
            self.assertNotEqual(result.code, 0, result.log)
            self.assertEqual(
                self.host_lines(result),
                [
                    "::error::host 2: kind=withheld; note=the diff is too large to show whole, so it cannot be approved from here; "
                    f"scan-hits=none; diff-bytes={expected_bytes}; running-total=0; limit=per-host; playbook={self.PLAYBOOK}"
                ],
            )
            self.assertNotIn(body, result.summary)

    def test_a_diff_of_349999_bytes_is_shown_whole(self) -> None:
        # One host, 99 bytes under the 350000-byte per-host cap: whole lines of 100 bytes, then one of 99.
        self.boundary_case(("+" + "a" * 98 + "\n") * 3499 + "+" + "a" * 97 + "\n", 349999, shown=True)

    def test_a_diff_of_350000_bytes_is_shown_whole(self) -> None:
        # Exactly the per-host cap: the cap is a limit, not a size that is withheld.
        self.boundary_case(("+" + "a" * 98 + "\n") * 3500, 350000, shown=True)

    def test_a_diff_of_350001_bytes_is_withheld_with_limit_per_host(self) -> None:
        self.boundary_case(("+" + "a" * 98 + "\n") * 3499 + "+" + "a" * 99 + "\n", 350001, shown=False)

    def test_a_backtick_filled_plan_at_the_cap_fails_closed_before_its_summary_passes_one_step_limit(self) -> None:
        # One host's diff of 350000 bytes, all backticks: under the per-host cap, so it is shown. Its fence is one
        # backtick longer than the longest run, written at the top and the bottom, so the summary is about 1.05 MB,
        # past GitHub's 1 MiB step limit. Such a summary would be dropped with the step green. The step must fail
        # closed, write no plan, and name the size.
        body = "`" * 349999 + "\n"
        self.assertEqual(len(body.encode("latin-1")), 350000)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body)))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("The plan is too large to show in one job summary", result.log)
        self.assertNotIn("`" * 1000, result.summary)
        self.assertLess(len(result.summary.encode("latin-1")), 1000)

    def test_a_cumulative_plan_of_914000_bytes_under_the_1000000_total_cap_is_shown_whole(self) -> None:
        # The release plan of workspace#4823 was 914011 bytes in all, over the old 900000 total cap. Every diff is
        # under the 350000 per-host cap and the running total stays under 1000000, so all four are shown and none is withheld.
        first = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 3000)
        second = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 3000)
        third = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 2000)
        fourth = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 1140)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=first, charlie=second, delta=third, echo=fourth))
        self.assertNotIn("too large", result.log)
        self.assertEqual(
            self.every_host_line(result)[1:],
            [
                f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes=300000; running-total=300000; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 3: kind=drift; note=-; scan-hits=none; diff-bytes=300000; running-total=600000; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 4: kind=drift; note=-; scan-hits=none; diff-bytes=200000; running-total=800000; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 5: kind=drift; note=-; scan-hits=none; diff-bytes=114000; running-total=914000; limit=none; playbook={self.PLAYBOOK}",
            ],
        )

    def test_a_diff_under_the_per_host_cap_that_takes_the_total_past_1000000_is_withheld_with_limit_total(self) -> None:
        # Each diff is 260000 bytes, under the 350000 per-host cap. Three are shown (780000 in all); the fourth would
        # take the running total to 1040000, so it is withheld and its line names the total cap alone.
        body =("+" + "a" * 98 + "\n") * 2600
        self.assertEqual(len(body), 260000)
        answers = drift_answers(
            alpha=DRIFT_CLEAN,
            bravo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body),
            charlie=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body),
            delta=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body),
            echo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), body),
        )
        _, result = self.report(answers)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(
            self.every_host_line(result)[1:],
            [
                f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes=260000; running-total=260000; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 3: kind=drift; note=-; scan-hits=none; diff-bytes=260000; running-total=520000; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 4: kind=drift; note=-; scan-hits=none; diff-bytes=260000; running-total=780000; limit=none; playbook={self.PLAYBOOK}",
                "::error::host 5: kind=withheld; note=the diff is too large to show whole, so it cannot be approved from here; "
                f"scan-hits=none; diff-bytes=260000; running-total=780000; limit=total; playbook={self.PLAYBOOK}",
            ],
        )

    def test_a_diff_over_the_per_host_cap_that_also_takes_the_total_past_1000000_is_withheld_with_limit_per_host_total(self) -> None:
        # The first diff is 250000 bytes and is shown. The second is 800000 bytes: over the 350000 per-host cap, and
        # over the total cap with the first (1050000). Both caps are named, and its bytes do not count toward the total.
        small = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 2500)
        big = (11, summary_line("would-change", 11, "check", "@SHA@", 1), ("+" + "a" * 98 + "\n") * 8000)
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=small, charlie=big))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(
            self.every_host_line(result)[1:],
            [
                f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes=250000; running-total=250000; limit=none; playbook={self.PLAYBOOK}",
                "::error::host 3: kind=withheld; note=the diff is too large to show whole, so it cannot be approved from here; "
                f"scan-hits=none; diff-bytes=800000; running-total=250000; limit=per-host,total; playbook={self.PLAYBOOK}",
            ],
        )

    def test_a_withheld_diff_does_not_count_toward_the_total_that_caps_the_later_hosts(self) -> None:
        # The first host's diff matches a secret pattern and is withheld, so none of it is shown. Its bytes must not
        # count toward the 1000000-byte total, or the small diff of the second host is withheld as too large.
        withheld = "+api_token = 01234567" "89abcdef\n" + "+line of changed text\n" * 48000
        small = "+small change\n"
        answers = drift_answers(
            alpha=(11, summary_line("would-change", 11, "check", "@SHA@", 1), withheld),
            bravo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), small),
        )
        _, result = self.report(answers)
        self.assertNotIn("too large", result.log)
        self.assertEqual(
            self.every_host_line(result)[1],
            f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes={len(small)}; running-total={len(small)}; "
            f"limit=none; playbook={self.PLAYBOOK}",
        )
        self.assertIn(small, result.summary)

    def test_the_look_lines_of_a_shown_diff_reach_the_log_in_a_group_and_a_withheld_diff_adds_none(self) -> None:
        # The look (pull_trigger README, "The look") is printed to the host's standard error after a check. Its
        # lines are shown in the job summary, and the same ones go to the log in a group; nothing else does.
        look = "look issue=4082 name=pull-trigger-program-example kind=file_sha256 result=" + "a" * 64
        look_summary = "look-summary declared=1 here=1 refused=0 file=ok"
        not_a_look = "look issue=4082 name=pull-trigger-program-example kind=run_command result=NOT_A_LOOK_PLANT"
        withheld_look = "look issue=4083 name=withheld-fact kind=unit_active result=active"
        answers = drift_answers(
            alpha=(0, CLEAN, f"{look}\n{look_summary}\n{not_a_look}\n"),
            bravo=(11, summary_line("would-change", 11, "check", "@SHA@", 1), f"+api_token = 01234567" f"89abcdef\n{withheld_look}\n"),
        )
        _, result = self.report(answers)
        self.assertIn(look, result.summary)
        self.assertIn(look_summary, result.summary)
        self.assertIn(
            f"::group::look\nhost 1: {look}\nhost 1: {look_summary}\n::endgroup::\n",
            result.proc.stdout,
            result.log,
        )
        self.assertNotIn("NOT_A_LOOK_PLANT", result.log)
        self.assertNotIn(withheld_look, result.log)
        self.assertNotIn("host 2: look", result.proc.stdout)

    def test_each_look_line_shape_is_copied_and_a_line_that_only_nearly_matches_is_not(self) -> None:
        # The result= class and the end of the line ($ anchor), one line each (pull_trigger README, "The look").
        name = "name=pull-trigger-program-example"
        copied = [
            f"look issue=4082 {name} kind=file_sha256 result={'a' * 64}",
            f"look issue=4082 {name} kind=http_status result=200",
            f"look issue=4082 {name} kind=unit_active result=maintenance",
            f"look issue=4082 {name} kind=file_sha256 result=absent",
            f"look issue=4082 {name} kind=http_status result=timeout",
            f"look issue=4082 {name} kind=ssh_public_key result=ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAbcdefgh",
            f"look issue=4082 {name} kind=ssh_public_key result=not-ssh-key",
            "look-refused entry=2 reason=path-not-allowed",
            "look-summary declared=1 here=1 refused=0 file=ok",
        ]
        not_copied = [
            f"look issue=4082 {name} kind=unit_active result=active TRAILING_PLANT",
            f"look issue=4082 {name} kind=unit_active result=active ",
            f"look issue=4082 {name} kind=unit_active result=active!",
            f"look issue=4082 {name} kind=unit_active result=ACTIVE",
            f"look issue=4082 {name} kind=unit_active result=failed-to-start",
            f"look issue=4082 {name} kind=file_sha256 result=active",
            f"look issue=4082 {name} kind=http_status result=unknown",
            f"look issue=4082 {name} kind=http_status result=2000",
            f"look issue=4082 {name} kind=file_sha256 result={'a' * 63}",
            f"look issue=4082 {name} kind=ssh_public_key result=ssh-dss AAAAC3NzaC1kc3MAAACBAbcdefgh",
            f"look issue=4082 {name} kind=ssh_public_key result=ssh-ed25519  AAAAC3NzaC1lZDI1NTE5AAAAIAbcdefgh",
            "look-refused entry=2 reason=path-not-allowed TRAILING_PLANT",
            "look-summary declared=1 here=1 refused=0 file=ok TRAILING_PLANT",
        ]
        answers = drift_answers(alpha=(0, CLEAN, "\n".join(copied + not_copied) + "\n"))
        _, result = self.report(answers)
        group = result.proc.stdout.split("::group::look\n", 1)[1].split("::endgroup::", 1)[0]
        self.assertEqual(group.splitlines(), [f"host 1: {line}" for line in copied], result.proc.stdout)
        self.assertNotIn("TRAILING_PLANT", result.proc.stdout)
        # A clean host's output is not written to the job summary, so no line that is not copied
        # reaches it either: the summary holds only the look lines the log holds.
        # A whole-line check: a line of 63 characters is a substring of a copied line of 64.
        summary_lines = result.summary.splitlines()
        for line in not_copied:
            self.assertFalse(any(s_line.endswith(line) for s_line in summary_lines), line)

    def test_every_host_line_prints_its_diff_size_and_the_running_total_of_the_diffs_shown(self) -> None:
        small = "+small change\n"
        drift = (11, summary_line("would-change", 11, "check", "@SHA@", 1), small)
        answers = drift_answers(alpha=DRIFT_CLEAN, bravo=drift, charlie=drift, delta=(255, "", ""))
        _, result = self.report(answers)
        n = len(small)
        self.assertEqual(
            self.every_host_line(result),
            [
                f"::notice::host 1: kind=ok; note=-; scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 2: kind=drift; note=-; scan-hits=none; diff-bytes={n}; running-total={n}; limit=none; playbook={self.PLAYBOOK}",
                f"::notice::host 3: kind=drift; note=-; scan-hits=none; diff-bytes={n}; running-total={2 * n}; limit=none; playbook={self.PLAYBOOK}",
                "::error::host 4: kind=unreachable; note=the SSH connection failed (exit 255); scan-hits=none; "
                f"diff-bytes=0; running-total={2 * n}; limit=none; playbook=-",
            ],
        )

    def test_every_host_asked_prints_exactly_one_line_clean_or_not(self) -> None:
        answers = drift_answers(
            alpha=DRIFT_CLEAN, bravo=(255, "", ""), charlie=refused(21, "busy", "ok"), delta=DRIFT_CLEAN, echo=drifted(), foxtrot=(0, "", "")
        )
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                _, result = self.report(answers, fail_on_changes)
                lines = self.every_host_line(result)
                labels = sorted(re.match(r"^::[a-z]+::(host [0-9]+):", line).group(1) for line in lines)  # type: ignore[union-attr]
                self.assertEqual(labels, ["host 1", "host 2", "host 3", "host 4", "host 5", "host 6"], lines)
                for line in lines:
                    self.assertRegex(line, self.STRICT)

    def test_a_clean_host_is_a_notice_that_names_its_playbook(self) -> None:
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=DRIFT_CLEAN), fail_on_changes)
                self.assertEqual(result.code, 0, result.log)
                tail = f"kind=ok; note=-; scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook={self.PLAYBOOK}"
                self.assertEqual(self.every_host_line(result), [f"::notice::host 1: {tail}", f"::notice::host 2: {tail}"])

    def test_a_clean_host_line_is_the_shape_the_delivery_approver_reads(self) -> None:
        # The approver (the workspace's ci_deploy_approve.py, condition m) reads `host N: kind=..; ..; playbook=<path>`
        # from the plan job's log and refuses a host with no such line. Its pattern, with the runner's prefix swapped
        # for the workflow command this test sees.
        approver = re.compile(r"^::(?:notice|warning|error)::host ([0-9]+): kind=[A-Za-z-]+; .*; playbook=(\S+)$")
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=drifted(), charlie=DRIFT_CLEAN))
        found = {}
        for line in self.every_host_line(result):
            match = approver.match(line)
            self.assertIsNotNone(match, line)
            found[int(match.group(1))] = match.group(2)  # type: ignore[union-attr]
        self.assertEqual(found, {1: self.PLAYBOOK, 2: self.PLAYBOOK, 3: self.PLAYBOOK})

    def test_a_host_that_would_change_is_a_notice_in_a_plan_and_an_error_in_a_drift_check(self) -> None:
        answers = drift_answers(alpha=DRIFT_CLEAN, bravo=drifted())
        size = len(drifted()[2])
        tail = f"host 2: kind=drift; note=-; scan-hits=none; diff-bytes={size}; running-total={size}; limit=none; playbook={self.PLAYBOOK}"
        _, plan = self.report(answers, "false")
        self.assertEqual(plan.code, 0, plan.log)
        self.assertEqual(self.host_lines(plan), [f"::notice::{tail}"])
        _, drift = self.report(answers, "true")
        self.assertNotEqual(drift.code, 0)
        self.assertEqual(self.host_lines(drift), [f"::error::{tail}"])

    def test_the_failed_plan_headline_counts_the_hosts_that_are_not_clean_by_kind(self) -> None:
        answers = drift_answers(alpha=DRIFT_CLEAN, bravo=(255, "", ""), charlie=refused(21, "busy", "ok"))
        _, result = self.report(answers)
        first = f"Plan failed: 2 of 3 hosts not clean (refused: busy (1); unreachable (1)), so no approval is requested for commit {SHA}."
        self.assertEqual(result.summary.splitlines()[0], first)
        self.assertIn(f"::error::{first}", result.proc.stdout.splitlines())
        self.assertNotIn("gave no usable answer", result.summary + result.log)
        mixed = drift_answers(alpha=DRIFT_CLEAN, bravo=drifted(), charlie=(255, "", ""))
        _, result = self.report(mixed)
        self.assertEqual(
            result.summary.splitlines()[0],
            f"Plan failed: 2 of 3 hosts not clean (drift: 1 changed; unreachable (1)), so no approval is requested for commit {SHA}.",
        )

    def test_the_drift_headline_counts_the_hosts_that_are_not_clean_by_kind(self) -> None:
        answers = drift_answers(alpha=DRIFT_CLEAN, bravo=(255, "", ""), charlie=refused(21, "busy", "ok"))
        _, result = self.report(answers, "true")
        first = f"Not clean at commit {SHA}: 2 of 3 hosts not clean (refused: busy (1); unreachable (1))."
        self.assertEqual(result.summary.splitlines()[0], first)
        self.assertIn(f"::error::{first}", result.proc.stdout.splitlines())

    def test_the_table_is_on_the_log_and_the_diff_is_not(self) -> None:
        answers = drift_answers(alpha=DRIFT_CLEAN, bravo=drifted(), charlie=(255, "", ""))
        _, result = self.report(answers)
        lines = result.proc.stdout.splitlines()
        for row in ("| Host | Result | Note |", "| host 1 | clean | - |", "| host 2 | changes | - |", "| host 3 | failed | the SSH connection failed (exit 255) |"):
            self.assertIn(row, lines)
        self.assertIn("+greeting = NEW", result.summary)
        for text in ("+greeting = NEW", "-greeting = OLD", "--- before", "+++ after"):
            self.assertNotIn(text, result.log)

    def test_a_second_hop_name_in_a_host_line_is_redacted_as_it_is_from_the_diff(self) -> None:
        # The playbook is the one field of a host line that a host writes; a path that names the second hop is redacted.
        named = summary_line("would-change", 11, "check", "@SHA@", 1).replace("ansible/playbooks/host.yml", "ansible/playbooks/hop2.example.yml")
        answer = (11, named, "--- before\n+++ after\n-greeting = OLD\n+greeting = NEW\n")
        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=answer), jump2_host="ci2@hop2.example")
        lines = self.host_lines(result)
        self.assertEqual(len(lines), 1, result.log)
        self.assertTrue(lines[0].endswith("playbook=ansible/playbooks/the second jump hop.yml"), lines[0])
        for text in ("hop2.example", "ci2@"):
            self.assertNotIn(text, result.log)

    def test_a_planted_secret_in_a_diff_never_reaches_the_log(self) -> None:
        key = check_env()["SSH_KEY"]
        self.assertEqual(self.SECRET_LINES["ci-key-material"], key)
        planted = [
            "--- before",
            "+++ after",
            "connecting to ci@alpha as deploy: alpha is changing, via gateway.example",
            "+PLANTED_DIFF_BODY_LINE",
            *(f"+x: {text}" for name, text in self.SECRET_LINES.items() if name != "credential-assignment"),
            f"+{self.SECRET_LINES['credential-assignment']}",
        ]
        answers = {
            "ci@alpha": (11, summary_line("would-change", 11, "check", "@SHA@", 1), "\n".join(planted) + "\n"),
            "ci@bravo": (30, summary_line("failed", 30, "check", "@SHA@", 0, "playbook-failed"), "fatal: STDERR_PLANT at ci@bravo\n"),
            "ci@charlie": (0, "garbage OUTPUT_PLANT ci@charlie\n", ""),
            "ci@delta": (255, "", "ssh: connect to host delta port 22: STDERR_PLANT\n"),
        }
        names = ", ".join(self.SECRET_LINES)
        for fail_on_changes in ("false", "true"):
            with self.subTest(fail_on_changes=fail_on_changes):
                _, result = self.report(answers, fail_on_changes, jump_host="hop@gateway.example")
                log = result.proc.stdout + result.proc.stderr
                # Host 1 is first and withheld, so the running total is still zero when its line is printed.
                self.assertRegex(log, rf"scan-hits={re.escape(names)}; diff-bytes=[0-9]+; running-total=0; limit=none; playbook={re.escape(self.PLAYBOOK)}")
                for text in (
                    *self.SECRET_LINES.values(),
                    "BEGIN OPENSSH",
                    "PLANTED_DIFF_BODY_LINE",
                    "--- before",
                    "+++ after",
                    "is changing",
                    "ci@",
                    "alpha",
                    "bravo",
                    "charlie",
                    "delta",
                    "gateway.example",
                    "hop@",
                    "STDERR_PLANT",
                    "OUTPUT_PLANT",
                    "fatal:",
                ):
                    self.assertNotIn(text, log, text)
                for line in self.host_lines(result):
                    self.assertRegex(line, self.STRICT)

    def test_a_value_that_would_start_a_workflow_command_is_defanged(self) -> None:
        def forge(sandbox: Sandbox) -> None:
            (sandbox.temp / "ansible-plan" / "00002.rc").write_text("7\n::error::forged-line%0A::error::more\n")

        _, result = self.report(drift_answers(alpha=DRIFT_CLEAN, bravo=(0, "hello\n", "")), tamper=forge)
        lines = result.proc.stdout.splitlines()
        self.assertEqual([line for line in lines if line.startswith(("::error::forged", "::error::more"))], [])
        self.assertEqual(len(self.host_lines(result)), 1, result.log)
        for line in lines:
            if line.startswith("::") or line.startswith("| host"):
                self.assertNotIn("%", line)


class LookResultsTests(unittest.TestCase):
    """The judge's look regex accepts every result the program can print, and no other (tools/look-results.json).

    See test_ansible_gated_apply.comments.md, block 13.
    """

    NAME = "pull-trigger-program-example"
    SAMPLES = {
        "sha256": "a" * 64,
        "status": "200",
        "key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAbcdefgh",
        "uptime": "ops1-web=99.9990 status-api=100.0000 2026-11-26T10:00:00Z",
    }
    UPTIME_TIME = "2026-11-26T10:00:00Z"
    UPTIME_WORDS = ["absent", "not-regular", "not-report", "path-not-allowed", "skipped-time", "too-large", "unreadable"]

    def look_re(self) -> str:
        text = (REPO / ".github/actions/ssh-check-hosts/action.yml").read_text(encoding="utf-8")
        match = re.search(r"^        look_re='(.+)'$", text, re.MULTILINE)
        self.assertIsNotNone(match, "the judge's look_re line is not where this test expects it")
        assert match is not None
        return match.group(1)

    def accepts(self, line: str) -> bool:
        proc = subprocess.run(["grep", "-E", self.look_re()], input=line + "\n", capture_output=True, text=True, check=False)
        return proc.returncode == 0 and proc.stdout == line + "\n"

    def committed(self) -> dict[str, Any]:
        return json.loads((REPO / "tools/look-results.json").read_text(encoding="utf-8"))["kinds"]

    def test_the_judge_accepts_every_result_the_program_can_print(self) -> None:
        for kind, values in sorted(self.committed().items()):
            results = list(values["words"]) + [self.SAMPLES[shape] for shape in values["shapes"]]
            for result in results:
                with self.subTest(kind=kind, result=result):
                    self.assertTrue(self.accepts(f"look issue=4082 name={self.NAME} kind={kind} result={result}"))

    def test_the_judge_refuses_a_result_of_another_kind_or_one_nearly_matching(self) -> None:
        for kind, result in [
            ("file_sha256", "port-not-allowed"),
            ("unit_active", "port-not-allowed"),
            ("http_status", "path-not-allowed"),
            ("unit_active", "failed-to-start"),
            ("unit_active", "ACTIVE"),
            ("http_status", "200 OK"),
            ("file_sha256", "a" * 63),
        ]:
            with self.subTest(kind=kind, result=result):
                self.assertFalse(self.accepts(f"look issue=4082 name={self.NAME} kind={kind} result={result}"))

    def uptime_line(self, result: str) -> str:
        return f"look issue=2103 name=ops1-uptime-90d kind=uptime_90d result={result}"

    def test_the_judge_copies_a_well_formed_uptime_line(self) -> None:
        for result in [
            f"ops1-web=99.9990 status-api=100.0000 {self.UPTIME_TIME}",
            f"a=0.0000 {self.UPTIME_TIME}",
            f"web-1_b=42.5000 {self.UPTIME_TIME}",
            f"{self.UPTIME_TIME}",
        ]:
            with self.subTest(result=result):
                self.assertTrue(self.accepts(self.uptime_line(result)))

    def test_the_judge_copies_each_closed_uptime_word(self) -> None:
        for word in self.UPTIME_WORDS:
            with self.subTest(word=word):
                self.assertTrue(self.accepts(self.uptime_line(word)))

    def test_the_judge_refuses_a_crafted_uptime_line(self) -> None:
        for label, result in [
            ("an extra field", f"web=99.9990 {self.UPTIME_TIME} run=whoami"),
            ("a :: command after the time", f"web=99.9990 {self.UPTIME_TIME} ::set-output name=x::y"),
            ("a :: command before the result", f"::warning::web=99.9990 {self.UPTIME_TIME}"),
            ("an escape code after the time", f"web=99.9990 {self.UPTIME_TIME}\x1b[31m"),
            ("an escape code before the key", f"\x1b[2Jweb=99.9990 {self.UPTIME_TIME}"),
            ("an over-long key", f"{'k' * 65}=99.9990 {self.UPTIME_TIME}"),
            ("a figure of 100.0001", f"web=100.0001 {self.UPTIME_TIME}"),
            ("a figure of 101", f"web=101.0000 {self.UPTIME_TIME}"),
            ("a figure of 999.9990", f"web=999.9990 {self.UPTIME_TIME}"),
            ("a newline inside the line", f"web=99.9990\n{self.UPTIME_TIME}"),
        ]:
            with self.subTest(label=label):
                self.assertFalse(self.accepts(self.uptime_line(result)))

    def test_the_committed_words_are_the_words_of_the_program(self) -> None:
        program = os.environ.get("LOOK_PROGRAM", "")
        if not program:
            self.skipTest("set LOOK_PROGRAM to shared-infra's pull_trigger.py to compare the committed list with it")
        sys.path.insert(0, str(REPO / "tools"))
        import ast

        import look_results

        derived = look_results.derive(ast.parse(Path(program).read_text(encoding="utf-8")))
        self.assertEqual(
            derived,
            self.committed(),
            "the program's result words changed: regenerate tools/look-results.json with tools/look_results.py",
        )


FIXTURE = REPO / ".github/fixtures/ansible-gated-apply"
LINT_JOB = "lint"
INSTALL_STEPS = ("Create the tool environment", "Install the pinned tools")
# The venv's bin directory under the sandbox's RUNNER_TEMP, where the steps look for a tool.
VENV_BIN = "ansible-venv/bin"
RECORDING_TOOL = """#!/usr/bin/env bash
name="${0##*/}"
printf '%s\\n' "$@" > "$STUB_DIR/$name.argv"
"""


def shards_env(**changes: str) -> dict[str, str]:
    values = {
        "WORKING_DIRECTORY": ".",
        "ANSIBLE_DIRECTORY": "ansible",
        "ROLE_DIRECTORIES": "roles/*\n",
    }
    values.update(changes)
    return values


GOOD_SCENARIO = "dependency:\n  name: galaxy\n  enabled: false\ndriver:\n  name: docker\n"
EMPTY_COLLECTIONS = "---\ncollections: []\n"


class ShardDiscoveryTests(unittest.TestCase):
    """The discover step's rule on requirements.yml and on each shard's Molecule dependency step."""

    def discover(
        self,
        scenario: str | None = GOOD_SCENARIO,
        requirements: str | None = EMPTY_COLLECTIONS,
        extra: dict[str, str] | None = None,
    ) -> Result:
        """Run the step on a project with one role, `alpha`. `extra` maps a path under the Ansible directory to its text."""
        sandbox = Sandbox(self)
        ansible = sandbox.dir / "ansible"
        scenario_dir = ansible / "roles" / "alpha" / "molecule" / "default"
        scenario_dir.mkdir(parents=True)
        if scenario is not None:
            scenario_dir.joinpath("molecule.yml").write_text(scenario)
        if requirements is not None:
            ansible.joinpath("requirements.yml").write_text(requirements)
        for relative, text in (extra or {}).items():
            target = ansible / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return sandbox.run(find_step("discover", "shards"), shards_env())

    def test_a_scenario_that_disables_the_dependency_step_and_an_empty_collection_list_pass(self) -> None:
        result = self.discover()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(json.loads(result.outputs["matrix"]), {"include": [{"name": "roles/alpha", "path": "roles/alpha"}]})

    def test_an_absent_requirements_file_passes_because_nothing_reads_it(self) -> None:
        self.assertEqual(self.discover(requirements=None).code, 0)

    def test_requirements_that_list_anything_else_fail_and_name_the_file(self) -> None:
        cases = {
            "a collection": "---\ncollections:\n  - name: ansible.posix\n    version: 2.2.2\n",
            "a role": "---\ncollections: []\nroles:\n  - name: geerlingguy.docker\n",
            "an empty roles list beside the collections": "---\ncollections: []\nroles: []\n",
            "an unknown key": "---\ncollections: []\nextra: 1\n",
            "a bare list": "---\n- name: ansible.posix\n",
            "a null collections value": "---\ncollections:\n",
            "a scalar": "---\njust text\n",
            "a comment only": "---\n# nothing here\n",
            "an empty file": "",
            "a file that is not YAML": "collections: [\n",
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                result = self.discover(requirements=text)
                self.assertNotEqual(result.code, 0, label)
                self.assertIn("requirements.yml must hold only", result.log)
                self.assertNotIn("matrix", result.outputs)

    def test_a_requirements_path_that_is_a_dangling_link_fails(self) -> None:
        sandbox = Sandbox(self)
        scenario_dir = sandbox.dir / "ansible" / "roles" / "alpha" / "molecule" / "default"
        scenario_dir.mkdir(parents=True)
        scenario_dir.joinpath("molecule.yml").write_text(GOOD_SCENARIO)
        (sandbox.dir / "ansible" / "requirements.yml").symlink_to(sandbox.dir / "nowhere.yml")
        self.assertNotEqual(sandbox.run(find_step("discover", "shards"), shards_env()).code, 0)

    def test_a_requirements_file_in_the_role_directory_that_lists_anything_fails(self) -> None:
        """Molecule's prerun installs these from Galaxy; it searches the six paths of ansible-compat's REQUIREMENT_LOCATIONS."""
        paths = [
            "requirements.yml",
            "roles/requirements.yml",
            "collections/requirements.yml",
            "tests/requirements.yml",
            "tests/integration/requirements.yml",
            "tests/unit/requirements.yml",
        ]
        listed = {
            "a collection": "---\ncollections:\n  - name: ansible.posix\n",
            "a role": "---\ncollections: []\nroles:\n  - name: geerlingguy.docker\n",
            "a bare list": "---\n- name: ansible.posix\n",
            "a file that is not YAML": "collections: [\n",
        }
        for path in paths:
            for label, text in listed.items():
                with self.subTest(path=path, case=label):
                    result = self.discover(extra={f"roles/alpha/{path}": text})
                    self.assertNotEqual(result.code, 0)
                    self.assertIn(f"roles/alpha/{path} must hold only 'collections: []'", result.log)
                    self.assertNotIn("matrix", result.outputs)

    def test_an_empty_collections_list_in_the_role_directory_passes(self) -> None:
        """Prerun installs nothing from an empty list (run for real with Molecule)."""
        for path in ("requirements.yml", "roles/requirements.yml", "tests/integration/requirements.yml"):
            with self.subTest(path=path):
                result = self.discover(extra={f"roles/alpha/{path}": EMPTY_COLLECTIONS})
                self.assertEqual(result.code, 0, result.log)

    def test_a_role_requirements_path_that_is_a_dangling_link_fails(self) -> None:
        sandbox = Sandbox(self)
        role = sandbox.dir / "ansible" / "roles" / "alpha"
        role.joinpath("molecule", "default").mkdir(parents=True)
        role.joinpath("molecule", "default", "molecule.yml").write_text(GOOD_SCENARIO)
        (role / "requirements.yml").symlink_to(sandbox.dir / "nowhere.yml")
        result = sandbox.run(find_step("discover", "shards"), shards_env())
        self.assertNotEqual(result.code, 0)
        self.assertIn("roles/alpha/requirements.yml must hold only", result.log)

    def test_a_galaxy_file_anywhere_under_the_ansible_directory_fails(self) -> None:
        """Prerun installs a galaxy.yml's dependencies from Galaxy, in the role directory, one level below it, or two levels above it."""
        galaxy = "---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\ndependencies:\n  branchleft.other: '*'\n"
        places = [
            "galaxy.yml",
            "roles/alpha/galaxy.yml",
            "roles/alpha/branchleft/galaxy.yml",
            "roles/alpha/deeper/still/galaxy.yml",
            "galaxy.yaml",
            "roles/alpha/galaxy.yaml",
        ]
        for place in places:
            with self.subTest(place=place):
                result = self.discover(extra={place: galaxy})
                self.assertNotEqual(result.code, 0)
                self.assertIn(f"{place} must not exist", result.log)
                self.assertNotIn("matrix", result.outputs)

    def test_a_galaxy_file_that_is_a_dangling_link_fails(self) -> None:
        sandbox = Sandbox(self)
        role = sandbox.dir / "ansible" / "roles" / "alpha"
        role.joinpath("molecule", "default").mkdir(parents=True)
        role.joinpath("molecule", "default", "molecule.yml").write_text(GOOD_SCENARIO)
        (sandbox.dir / "ansible" / "galaxy.yml").symlink_to(sandbox.dir / "nowhere.yml")
        result = sandbox.run(find_step("discover", "shards"), shards_env())
        self.assertNotEqual(result.code, 0)
        self.assertIn("galaxy.yml must not exist", result.log)

    def discover_with_links(self, links: dict[str, str], files: dict[str, str]) -> Result:
        """Run the step on a project with one role, `alpha`, and a tree `ext` beside the Ansible directory.

        See test_ansible_gated_apply.comments.md, block 14.
        """
        sandbox = Sandbox(self)
        ansible = sandbox.dir / "ansible"
        scenario_dir = ansible / "roles" / "alpha" / "molecule" / "default"
        scenario_dir.mkdir(parents=True)
        scenario_dir.joinpath("molecule.yml").write_text(GOOD_SCENARIO)
        ansible.joinpath("requirements.yml").write_text(EMPTY_COLLECTIONS)
        for relative, text in files.items():
            target = sandbox.dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        for relative, destination in links.items():
            link = ansible / relative
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(sandbox.dir / destination)
        return sandbox.run(find_step("discover", "shards"), shards_env())

    def test_a_link_in_the_role_directory_that_leaves_the_ansible_directory_fails(self) -> None:
        """Prerun resolves each entry of the role directory, so a link renamed from galaxy.yml still reaches the file it names."""
        galaxy = "---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\ndependencies:\n  community.general: '*'\n"
        cases = {
            "a renamed link to a file": ({"roles/alpha/notes.yml": "ext/galaxy.yml"}, {"ext/galaxy.yml": galaxy}),
            "a link to a directory": ({"roles/alpha/branchleft": "ext/ns"}, {"ext/ns/galaxy.yml": galaxy}),
            "a link to a directory with no galaxy file in it": ({"roles/alpha/branchleft": "ext/ns"}, {"ext/ns/other.yml": "---\n"}),
            "a link to a file with an ordinary name": ({"roles/alpha/notes.yml": "ext/plain.yml"}, {"ext/plain.yml": "---\n"}),
        }
        for label, (links, files) in cases.items():
            with self.subTest(case=label):
                result = self.discover_with_links(links, files)
                self.assertNotEqual(result.code, 0, label)
                (name,) = links
                self.assertIn(f"{name} is a link that leaves the Ansible directory", result.log)
                self.assertNotIn("matrix", result.outputs)

    def test_a_role_directory_that_is_a_link_out_of_the_ansible_directory_fails(self) -> None:
        """The role directory is the working directory of the run, so prerun reads ../../galaxy.yml from where the link points."""
        files = {
            "ext/roles/x/molecule/default/molecule.yml": GOOD_SCENARIO,
            "ext/galaxy.yml": "---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\n",
        }
        result = self.discover_with_links({"roles/x": "ext/roles/x"}, files)
        self.assertNotEqual(result.code, 0)
        self.assertIn("roles/x is a link that leaves the Ansible directory", result.log)
        self.assertNotIn("matrix", result.outputs)

    def discover_with_linked_parent(self, destination: str) -> Result:
        """Run the step on a project whose `roles` directory is itself a link to `destination` under the sandbox."""
        sandbox = Sandbox(self)
        ansible = sandbox.dir / "ansible"
        ansible.mkdir()
        ansible.joinpath("requirements.yml").write_text(EMPTY_COLLECTIONS)
        scenario_dir = sandbox.dir / destination / "x" / "molecule" / "default"
        scenario_dir.mkdir(parents=True)
        scenario_dir.joinpath("molecule.yml").write_text(GOOD_SCENARIO)
        sandbox.dir.joinpath("ext", "galaxy.yml").parent.mkdir(exist_ok=True)
        sandbox.dir.joinpath("ext", "galaxy.yml").write_text("---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\ndependencies:\n  community.general: '*'\n")
        ansible.joinpath("roles").symlink_to(sandbox.dir / destination)
        return sandbox.run(find_step("discover", "shards"), shards_env())

    def test_a_role_directory_reached_through_a_linked_parent_out_of_the_ansible_directory_fails(self) -> None:
        """Molecule runs in the physical directory, so the role directory is judged by where it is, not by whether it is a link."""
        result = self.discover_with_linked_parent("ext/roles")
        self.assertNotEqual(result.code, 0)
        self.assertIn("roles/x is a role directory whose physical path leaves the Ansible directory", result.log)
        self.assertNotIn("matrix", result.outputs)

    def test_a_role_directory_reached_through_a_linked_parent_inside_the_ansible_directory_passes(self) -> None:
        """The control: a linked parent is refused for where it leads, not for being a link."""
        result = self.discover_with_linked_parent("ansible/real_roles")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(json.loads(result.outputs["matrix"]), {"include": [{"name": "roles/x", "path": "roles/x"}]})

    def test_a_link_in_the_role_directory_that_cannot_be_resolved_fails(self) -> None:
        """A dangling link has no resolved path to judge, and macOS realpath fails on it, so it is refused rather than guessed at."""
        result = self.discover_with_links({"roles/alpha/notes.yml": "nowhere.yml"}, {})
        self.assertNotEqual(result.code, 0)
        self.assertIn("roles/alpha/notes.yml is a link that cannot be resolved", result.log)
        self.assertNotIn("matrix", result.outputs)

    def test_a_link_in_the_role_directory_to_a_galaxy_file_inside_the_tree_fails_by_what_it_names(self) -> None:
        """A renamed link to a galaxy.yml that is inside the tree is caught by the link rule as well as by the file rule."""
        galaxy = "---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\n"
        for name in ("galaxy.yml", "galaxy.yaml"):
            with self.subTest(target=name):
                result = self.discover_with_links({"roles/alpha/notes.yml": f"ansible/roles/alpha/files/{name}"}, {f"ansible/roles/alpha/files/{name}": galaxy})
                self.assertNotEqual(result.code, 0)
                self.assertIn("roles/alpha/notes.yml is a link to a file named galaxy.yml or galaxy.yaml", result.log)

    def test_a_link_in_the_role_directory_into_a_directory_holding_a_galaxy_file_fails(self) -> None:
        galaxy = "---\nnamespace: branchleft\nname: probe\nversion: 1.0.0\n"
        cases = {
            "to the directory": ("ansible/roles/alpha/files", {"ansible/roles/alpha/files/galaxy.yml": galaxy}),
            "to a file in it": ("ansible/roles/alpha/files/other.yml", {"ansible/roles/alpha/files/galaxy.yaml": galaxy, "ansible/roles/alpha/files/other.yml": "---\n"}),
        }
        for label, (destination, files) in cases.items():
            with self.subTest(case=label):
                result = self.discover_with_links({"roles/alpha/ns": destination}, files)
                self.assertNotEqual(result.code, 0)
                self.assertIn("roles/alpha/ns is a link into a directory holding a galaxy.yml or galaxy.yaml", result.log)

    def test_a_link_that_stays_inside_the_tree_and_names_no_galaxy_file_passes(self) -> None:
        """The control: the rule refuses what prerun can read, not every link. A deeper link out of the tree is not read by prerun."""
        cases = {
            "an entry linked to a file in the tree": ({"roles/alpha/notes.yml": "ansible/roles/alpha/files/plain.yml"}, {"ansible/roles/alpha/files/plain.yml": "---\n"}),
            "an entry linked to a directory in the tree": ({"roles/alpha/docs": "ansible/roles/alpha/files"}, {"ansible/roles/alpha/files/plain.yml": "---\n"}),
            "a link two levels down that leaves the tree": ({"roles/alpha/files/shared": "ext/shared.conf"}, {"ext/shared.conf": "x\n"}),
        }
        for label, (links, files) in cases.items():
            with self.subTest(case=label):
                result = self.discover_with_links(links, files)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(json.loads(result.outputs["matrix"]), {"include": [{"name": "roles/alpha", "path": "roles/alpha"}]})

    def test_a_scenario_that_does_not_disable_the_dependency_step_fails(self) -> None:
        cases = {
            "enabled": "dependency:\n  name: galaxy\n  enabled: true\n",
            "no dependency key": "driver:\n  name: docker\n",
            "dependency without enabled": "dependency:\n  name: galaxy\n",
            "enabled as the string false": "dependency:\n  enabled: 'false'\n",
            "dependency not a mapping": "dependency: galaxy\n",
            "a list at the top": "- dependency:\n    enabled: false\n",
            "a file that is not YAML": "dependency: [\n",
            "an empty file": "",
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                result = self.discover(scenario=text)
                self.assertNotEqual(result.code, 0, label)
                self.assertIn("dependency.enabled to false", result.log)
                self.assertNotIn("matrix", result.outputs)

    def test_a_role_with_no_scenario_still_fails(self) -> None:
        result = self.discover(scenario=None)
        self.assertNotEqual(result.code, 0)
        self.assertIn("molecule/default/molecule.yml", result.log)

    def test_the_fixture_project_passes_the_rule(self) -> None:
        sandbox = Sandbox(self)
        values = shards_env(WORKING_DIRECTORY=str(FIXTURE))
        result = sandbox.run(find_step("discover", "shards"), values)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(json.loads(result.outputs["matrix"]), {"include": [{"name": "roles/fixture_config", "path": "roles/fixture_config"}]})


def logical_lines(text: str) -> list[str]:
    """The requirement lines of a pip file, with backslash continuations joined and comments dropped."""
    joined: list[str] = []
    pending = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not pending and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            pending += line[:-1].rstrip() + " "
            continue
        joined.append((pending + line).strip())
        pending = ""
    if pending:
        joined.append(pending.strip())
    return joined


TOOLS = {"ansible", "ansible-lint", "molecule", "molecule-plugins", "yamllint", "mypy", "ruff"}
EXACT_PIN = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9._,-]+\])?==(?P<version>\d+(?:\.\d+)*)", re.ASCII)
HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}", re.ASCII)


class LockTests(unittest.TestCase):
    """The fixture's lock. The same facts shared-infra's ansible/checks/check_pins.py checks of its own."""

    def setUp(self) -> None:
        self.chosen = (FIXTURE / "ansible/requirements.in").read_text()
        self.lock = (FIXTURE / "ansible/requirements.txt").read_text()

    def test_requirements_in_pins_each_tool_exactly_and_names_nothing_else(self) -> None:
        names: set[str] = set()
        for line in logical_lines(self.chosen):
            match = EXACT_PIN.fullmatch(line)
            self.assertIsNotNone(match, line)
            assert match is not None
            names.add(match["name"])
        self.assertEqual(names, TOOLS)

    def test_every_line_of_the_lock_is_an_exact_pin_with_a_hash(self) -> None:
        lines = logical_lines(self.lock)
        self.assertGreater(len(lines), 40)
        for line in lines:
            requirement = line.split(" --hash=")[0].split(" ; ")[0]
            self.assertIsNotNone(EXACT_PIN.fullmatch(requirement), line)
            self.assertRegex(line, HASH, f"{requirement} has no hash")

    def test_the_lock_agrees_with_requirements_in(self) -> None:
        locked: dict[str, str] = {}
        for line in logical_lines(self.lock):
            match = EXACT_PIN.match(line)
            assert match is not None
            locked.setdefault(match["name"].lower(), match["version"])
        for line in logical_lines(self.chosen):
            match = EXACT_PIN.fullmatch(line)
            assert match is not None
            self.assertEqual(locked.get(match["name"].lower()), match["version"], line)

    def test_the_lock_header_records_a_universal_hashed_compile_of_requirements_in(self) -> None:
        header = " ".join(line for line in self.lock.splitlines()[:3] if line.startswith("#"))
        for fact in ("uv pip compile requirements.in", "--universal", "--generate-hashes", "--python-version 3.12"):
            self.assertIn(fact, header)


class InstallStepTests(unittest.TestCase):
    """The install steps of the lint and shard jobs: hashes required, no Galaxy, and one wording."""

    def test_the_lint_and_shard_jobs_carry_the_same_environment_and_install_steps(self) -> None:
        for name in INSTALL_STEPS:
            with self.subTest(step=name):
                self.assertEqual(find_step_named("lint", name), find_step_named("shard", name))

    def test_no_pip_install_in_the_workflow_lacks_the_hash_and_virtualenv_flags(self) -> None:
        seen = 0
        for job_name, job in JOBS.items():
            for step in job["steps"]:
                for line in str(step.get("run", "")).splitlines():
                    if re.search(r"\bpip\b.*\binstall\b|\binstall\b.*\bpip\b", line):
                        seen += 1
                        self.assertIn("--require-hashes", line, f"{job_name}: {line}")
                        self.assertIn("--require-virtualenv", line, f"{job_name}: {line}")
        self.assertGreaterEqual(seen, 2)

    def test_both_jobs_run_pip_with_the_hash_flag_against_the_lock(self) -> None:
        for job in ("lint", "shard"):
            with self.subTest(job=job):
                sandbox = Sandbox(self)
                self.install_stub(sandbox, "pip")
                result = sandbox.run(find_step_named(job, "Install the pinned tools"), {"ANSIBLE_DIRECTORY": "ansible"})
                self.assertEqual(result.code, 0, result.log)
                argv = (sandbox.stubs / "pip.argv").read_text().split()
                self.assertEqual(argv, ["install", "--require-virtualenv", "--require-hashes", "-r", "ansible/requirements.txt"])

    def test_the_workflow_never_checks_out_its_own_repository_by_the_job_workflow_sha(self) -> None:
        # `github.job_workflow_sha` is empty on the runner, so a second checkout that
        # takes it silently takes main (measured in the docs-lint self run). The lint
        # commands live in this file instead, and the self-test reads them from here.
        text = WORKFLOW.read_text()
        self.assertNotIn("job_workflow_sha", text)
        self.assertNotIn("job_workflow_ref", text)
        for job_name, job in JOBS.items():
            pin_seen = False
            # The plan job resolves the commit from the run record in a `pin` step. The apply job takes
            # the commit the plan resolved, in a `shared` step that refuses an empty or malformed one.
            pin_id = ""
            for step in job["steps"]:
                if step.get("id") in ("pin", "shared"):
                    pin_seen = True
                    pin_id = str(step["id"])
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    with_ = step.get("with", {})
                    if with_.get("repository") == "branchLeft/github-workflows":
                        # The shared actions, at the commit the run record names (the pin step).
                        # The pair is allowed only where a `pin` step runs before this checkout;
                        # elsewhere `steps.pin.outputs.sha` is empty and checks out main.
                        self.assertTrue(pin_seen, f"{job_name}: {step.get('name')} checks out the shared actions with no pin step before it")
                        self.assertEqual(with_.get("ref"), f"${{{{ steps.{pin_id}.outputs.sha }}}}", f"{job_name}: {step.get('name')}")
                        continue
                    self.assertNotIn("repository", with_, f"{job_name}: {step.get('name')}")
                    self.assertNotIn("ref", with_, f"{job_name}: {step.get('name')}")

    def test_nothing_fetches_a_collection_from_galaxy_or_sets_a_collections_path(self) -> None:
        text = WORKFLOW.read_text()
        for forbidden in ("ansible-galaxy", "collection install", "ANSIBLE_COLLECTIONS_PATH"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")))

    @staticmethod
    def install_stub(sandbox: Sandbox, tool: str) -> None:
        directory = sandbox.temp / VENV_BIN
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / tool
        target.write_text(RECORDING_TOOL)
        target.chmod(0o755)


# Stand-ins for the venv's molecule and python: each appends its working directory
# and arguments to one log, so the order and the place of every call can be read.
TOOL_STUB = """#!/usr/bin/env bash
echo "$(basename "$0") $(basename "$PWD") $*" >> "$STUB_DIR/tools.log"
"""


# A call of the molecule program, by path or by name with one of its actions.
MOLECULE_CALL = r"bin/molecule|\bmolecule\s+(?:test|check|create|prepare|converge|idempotence|verify|destroy|lint)\b"


class RoleTestEntryPointTests(unittest.TestCase):
    """Delivery tests a role by the caller's own entry point, so it cannot run a sequence the gate does not."""

    def sandbox(self) -> Sandbox:
        sandbox = Sandbox(self)
        tools = sandbox.temp / "ansible-venv" / "bin"
        tools.mkdir(parents=True)
        for name in ("molecule", "python"):
            (tools / name).write_text(TOOL_STUB)
            (tools / name).chmod(0o755)
        (sandbox.dir / "roles" / "demo").mkdir(parents=True)
        (sandbox.dir / "harness").mkdir()
        (sandbox.dir / "harness" / "run.py").write_text("")
        return sandbox

    def test_test_the_role_is_the_only_step_of_the_shard_job_that_runs_molecule_or_a_role_test(self) -> None:
        runners = [step["name"] for step in JOBS["shard"]["steps"] if re.search(MOLECULE_CALL + "|ROLE_TEST_COMMAND", step.get("run", ""))]
        self.assertEqual(runners, ["Test the role"])

    def test_no_other_job_runs_molecule(self) -> None:
        for name, job in JOBS.items():
            if name == "shard":
                continue
            for step in job.get("steps", []):
                with self.subTest(job=name, step=step.get("name")):
                    self.assertNotRegex(step.get("run", ""), MOLECULE_CALL)

    def test_the_step_takes_its_command_from_the_declared_input_and_the_role_from_the_matrix(self) -> None:
        step = find_step_named("shard", "Test the role")
        self.assertEqual(step["env"], {"ROLE_PATH": "${{ matrix.path }}", "ROLE_TEST_COMMAND": "${{ inputs.role-test-command }}"})
        declared = DOC[True]["workflow_call"]["inputs"]["role-test-command"]
        self.assertEqual((declared["type"], declared["required"], declared["default"]), ("string", False, ""))

    def test_a_set_command_is_run_from_the_ansible_directory_with_the_role_and_molecule_is_never_called(self) -> None:
        sandbox = self.sandbox()
        result = sandbox.run(find_step_named("shard", "Test the role"), {"ROLE_PATH": "roles/demo", "ROLE_TEST_COMMAND": "harness/run.py"})
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual((sandbox.stubs / "tools.log").read_text().splitlines(), [f"python {sandbox.dir.name} harness/run.py roles/demo"])

    def test_no_command_runs_molecule_test_then_molecule_check_in_the_role_directory(self) -> None:
        sandbox = self.sandbox()
        result = sandbox.run(find_step_named("shard", "Test the role"), {"ROLE_PATH": "roles/demo", "ROLE_TEST_COMMAND": ""})
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual((sandbox.stubs / "tools.log").read_text().splitlines(), ["molecule demo test", "molecule demo check"])

    def test_a_failing_test_command_fails_the_step_and_molecule_is_not_tried_after_it(self) -> None:
        sandbox = self.sandbox()
        sandbox.temp.joinpath("ansible-venv/bin/python").write_text("#!/usr/bin/env bash\nexit 3\n")
        result = sandbox.run(find_step_named("shard", "Test the role"), {"ROLE_PATH": "roles/demo", "ROLE_TEST_COMMAND": "harness/run.py"})
        self.assertEqual(result.code, 3, result.log)
        self.assertFalse((sandbox.stubs / "tools.log").exists())

    def test_a_command_that_is_not_a_plain_relative_python_file_is_refused_before_anything_runs(self) -> None:
        for bad in ("ABSOLUTE", "harness/../harness/run.py", "harness/run.sh", "harness/run.py; id", "-m.py", "harness/missing.py"):
            with self.subTest(command=bad):
                sandbox = self.sandbox()
                # Every refused name exists, so only the shape check can refuse it.
                for name in ("harness/run.sh", "harness/run.py; id", "-m.py"):
                    (sandbox.dir / name).write_text("")
                bad = str(sandbox.dir / "harness" / "run.py") if bad == "ABSOLUTE" else bad
                result = sandbox.run(find_step_named("shard", "Test the role"), {"ROLE_PATH": "roles/demo", "ROLE_TEST_COMMAND": bad})
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("::error::role-test-command", result.log)
                self.assertFalse((sandbox.stubs / "tools.log").exists())


class LintStepTests(unittest.TestCase):
    """Each lint command, run with a recording stand-in for its tool."""

    def argv(self, step_name: str, tool: str) -> list[str]:
        sandbox = Sandbox(self)
        InstallStepTests.install_stub(sandbox, tool)
        result = sandbox.run(find_step_named(LINT_JOB, step_name), {"ANSIBLE_DIRECTORY": "ansible"})
        self.assertEqual(result.code, 0, result.log)
        return (sandbox.stubs / f"{tool}.argv").read_text().split()

    def test_ansible_lint_runs_offline_strict_over_the_ansible_directory(self) -> None:
        # The sandbox has no network, so the offline pin has to be an assertion on the arguments.
        self.assertEqual(self.argv("ansible-lint at the production profile", "ansible-lint"), ["--offline", "--strict", "ansible"])

    def test_yamllint_runs_strict_with_the_project_configuration(self) -> None:
        self.assertEqual(self.argv("yamllint every YAML file", "yamllint"), ["--strict", "-c", ".yamllint", "ansible"])


class DependabotTests(unittest.TestCase):
    def test_dependabot_watches_the_fixture_lock_with_the_uv_ecosystem(self) -> None:
        config = yaml.safe_load((REPO / ".github/dependabot.yml").read_text())
        entries = [
            entry
            for entry in config["updates"]
            if entry.get("package-ecosystem") == "uv" and entry.get("directory") == "/.github/fixtures/ansible-gated-apply/ansible"
        ]
        self.assertEqual(len(entries), 1)
        self.assertIsInstance(entries[0].get("schedule"), dict)
        self.assertTrue((FIXTURE / "ansible/requirements.in").is_file())


class LintFailFixtureTests(unittest.TestCase):
    RULE = "name[missing]"
    SUMMARY = "Failed: 1 failure(s), 0 warning(s)"

    @property
    def job(self) -> dict[str, Any]:
        document: dict[Any, Any] = yaml.safe_load(SELF_WORKFLOW.read_text())
        return document["jobs"]["lint-expected-fail"]

    def test_the_failing_role_sits_beside_the_real_project_and_shares_its_lint_configuration(self) -> None:
        self.assertTrue((FIXTURE / "lint-fail/roles/lint_fail/tasks/main.yml").is_file())
        self.assertFalse((FIXTURE / "ansible/lint-fail").exists())
        for name in (".ansible-lint", ".yamllint"):
            self.assertFalse((FIXTURE / "lint-fail" / name).exists(), name)
            self.assertTrue((FIXTURE / name).is_file(), name)

    def test_the_readme_the_job_and_the_task_agree_on_the_rule_id_and_the_status(self) -> None:
        readme = (FIXTURE / "lint-fail/README.md").read_text()
        text = str(self.job["steps"][-1]["run"])
        for fact in (self.RULE, self.SUMMARY):
            self.assertIn(fact, readme)
            self.assertIn(fact, text)
        self.assertRegex(readme, r"Exit status of ansible-lint: `2`")
        self.assertIn('[ "$status" = 2 ]', text)
        task = (FIXTURE / "lint-fail/roles/lint_fail/tasks/main.yml").read_text()
        self.assertNotRegex(task, r"(?m)^\s*-?\s*name:")

    def test_the_job_runs_the_lint_jobs_own_steps_by_name_and_is_bounded(self) -> None:
        text = str(self.job["steps"][-1]["run"])
        self.assertIn("timeout-minutes", self.job)
        self.assertIn(".github/workflows/ansible-gated-apply.yml lint", text)
        names = [step.get("name") for step in JOBS[LINT_JOB]["steps"]]
        for step_name in (*INSTALL_STEPS, "ansible-lint at the production profile"):
            self.assertIn(f'--step "{step_name}"', text)
            self.assertIn(step_name, names)

    def run_assertions(self, status: int, log: str) -> Result:
        sandbox = Sandbox(self)
        stub = sandbox.bin / "python3"
        stub.write_text(f"#!/usr/bin/env bash\ncat <<'LOG'\n{log}\nLOG\nexit {status}\n")
        stub.chmod(0o755)
        return sandbox.run(self.job["steps"][-1], {})

    def test_the_job_passes_only_for_the_named_rule_with_the_violation_status(self) -> None:
        good = f"{self.SUMMARY} in 5 files\n{self.RULE}: All tasks should be named.\n"
        self.assertEqual(self.run_assertions(2, good).code, 0)
        bad = {
            "a clean run": (0, good),
            "another failure status": (1, good),
            "a runner refusal": (99, good),
            "another rule": (2, f"{self.SUMMARY}\nyaml[truthy]: Truthy value.\n"),
            "the rule without the one-failure line": (2, f"Failed: 3 failure(s), 0 warning(s)\n{self.RULE}: All tasks should be named.\n"),
            "no output": (2, ""),
        }
        for label, (status, log) in bad.items():
            with self.subTest(case=label):
                self.assertNotEqual(self.run_assertions(status, log).code, 0, label)


WORKFLOW_TEXT = """\
jobs:
  work:
    defaults:
      run:
        working-directory: ${{ inputs.base }}
    steps:
      - name: One
        env:
          WHO: ${{ inputs.who }}
        run: |
          echo "one $WHO" >> "$OUT"
          mkdir -p "$RUNNER_TEMP/bin"
          printf '#!/usr/bin/env bash\\necho from-the-tool\\n' > "$RUNNER_TEMP/bin/sometool"
          chmod +x "$RUNNER_TEMP/bin/sometool"
          echo "$RUNNER_TEMP/bin" >> "$GITHUB_PATH"
          echo "FROM_ONE=carried" >> "$GITHUB_ENV"
      - name: Two
        env:
          WHO: ${{ inputs.who }}
        run: |
          echo "two $WHO $FROM_ONE $(sometool) $(pwd -P | xargs basename)" >> "$OUT"
      - name: Fails
        run: exit 7
      - name: After the failure
        run: echo after >> "$OUT"
      - name: Remote
        uses: example/action@v1
      - name: Guarded
        if: always()
        run: echo guarded
      - name: Foreign expression
        env:
          SHA: ${{ github.sha }}
        run: echo "$SHA"
      - name: Expression in the body
        run: echo "${{ inputs.who }}"
"""


class RunWorkflowStepsTests(unittest.TestCase):
    """tools/run_workflow_steps.py, which lets a self-test job run the workflow's own steps."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="run-steps-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.workflow = self.dir / "workflow.yml"
        self.workflow.write_text(WORKFLOW_TEXT)
        self.out = self.dir / "out.txt"
        (self.dir / "base").mkdir()
        (self.dir / "other").mkdir()
        os.environ["OUT"] = str(self.out)
        self.addCleanup(os.environ.pop, "OUT", None)

    def run_main(self, *arguments: str) -> int:
        base = ["--input", f"base={self.dir / 'base'}"]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return run_workflow_steps.main([str(self.workflow), "work", *base, *arguments])

    def written(self) -> list[str]:
        return self.out.read_text().splitlines() if self.out.exists() else []

    def test_it_runs_the_steps_in_order_with_inputs_in_the_working_directory_and_the_path_and_env_files(self) -> None:
        status = self.run_main("--input", "who=alice", "--step", "One", "--step", "Two")
        self.assertEqual(status, 0)
        self.assertEqual(self.written(), ["one alice", "two alice carried from-the-tool base"])

    def test_a_step_input_replaces_the_input_for_that_step_only(self) -> None:
        status = self.run_main("--input", "who=alice", "--step", "One", "--step", "Two", "--step-input", "Two", "who=bob")
        self.assertEqual(status, 0)
        self.assertEqual(self.written()[0], "one alice")
        self.assertTrue(self.written()[1].startswith("two bob "), self.written())

    def test_the_first_failing_step_stops_the_run_and_its_own_status_is_returned(self) -> None:
        status = self.run_main("--input", "who=a", "--step", "One", "--step", "Fails", "--step", "After the failure")
        self.assertEqual(status, 7)
        self.assertEqual(self.written(), ["one a"])

    def test_a_request_it_cannot_honour_exits_99_before_any_step_runs(self) -> None:
        cases = {
            "an unknown step": ["--step", "One", "--step", "Nope"],
            "a step that uses an action": ["--step", "One", "--step", "Remote"],
            "a step with a condition": ["--step", "One", "--step", "Guarded"],
            "an expression it does not know": ["--step", "One", "--step", "Foreign expression"],
            "an expression in the run text": ["--step", "One", "--step", "Expression in the body"],
            "no steps": [],
            "a step input for a step that is not run": ["--step", "One", "--step-input", "Two", "who=x"],
            "a step input that is not NAME=VALUE": ["--step", "One", "--step-input", "One", "who"],
        }
        for label, arguments in cases.items():
            with self.subTest(case=label):
                self.assertEqual(self.run_main("--input", "who=a", *arguments), 99, label)
                self.assertEqual(self.written(), [], label)

    def test_an_input_nobody_gave_exits_99(self) -> None:
        self.assertEqual(self.run_main("--step", "One"), 99)
        self.assertEqual(self.written(), [])

    def test_an_unknown_job_or_an_unreadable_workflow_exits_99(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run_workflow_steps.main([str(self.workflow), "nojob", "--step", "One"]), 99)
            self.assertEqual(run_workflow_steps.main([str(self.dir / "missing.yml"), "work", "--step", "One"]), 99)

    def test_it_reads_the_real_workflow_and_resolves_every_step_it_is_asked_for(self) -> None:
        job = run_workflow_steps.load_job(WORKFLOW, LINT_JOB)
        planned = run_workflow_steps.plan_steps(
            job,
            [*INSTALL_STEPS, "ansible-lint at the production profile"],
            {"ansible-directory": "ansible", "working-directory": "."},
            {"ansible-lint at the production profile": {"ansible-directory": "lint-fail"}},
        )
        self.assertEqual([name for name, _, _ in planned], [*INSTALL_STEPS, "ansible-lint at the production profile"])
        self.assertEqual(planned[1][2], {"ANSIBLE_DIRECTORY": "ansible"})
        self.assertEqual(planned[2][2], {"ANSIBLE_DIRECTORY": "lint-fail"})

    def test_the_github_token_expression_is_answered_with_a_fixed_stand_in_that_is_not_a_credential(self) -> None:
        value = run_workflow_steps.substitute("${{ github.token }}", {})
        self.assertEqual(value, run_workflow_steps.CONTEXT_STAND_INS["github.token"])
        self.assertNotRegex(value, r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}")

    def test_the_github_repository_expression_is_answered_with_the_example_repository(self) -> None:
        self.assertEqual(run_workflow_steps.substitute("${{ github.repository }}", {}), "example-org/example-repo")

    def test_every_other_expression_still_raises_including_a_near_miss_of_the_answered_ones(self) -> None:
        for text in (
            "${{ github.sha }}",
            "${{ secrets.GH_TOKEN }}",
            "${{ github.token2 }}",
            "${{ github.tokens }}",
            "${{ github.repository2 }}",
            "${{ github.repositor }}",
        ):
            with self.subTest(expression=text), self.assertRaises(run_workflow_steps.UsageError):
                run_workflow_steps.substitute(text, {})


# ---------------------------------------------------------------------------
# The push route: a host that never opens a connection is sent a git bundle of
# Narrative: test_ansible_gated_apply.comments.md, block 3.

PUSH_PLAYBOOK = "ansible/playbooks/pushed.yml"
PUSH_RE = (
    "^push-receiver verdict=([a-z-]+) exit=([0-9]+) reason=([a-z-]+) mode=(check|apply) "
    "commit=([0-9a-f]{40}) playbook=[A-Za-z0-9_./-]+ changed=([0-9]+)( floor=[0-9a-f]{40})?"
    "( health=(green|red|known-red) count=([0-9]{1,6}))?$"
)
PLAYBOOK_RE = "^[A-Za-z0-9_][A-Za-z0-9_./-]*$"
PUSH_STUB_DIR = REPO / ".github/fixtures/ansible-gated-apply/stub"

# Records the exact arguments of each call (separated by NUL) and the whole of its
# standard input, then answers as the ordinary stand-in does. The last argument is
# the command: a bare commit for a pull, '<mode> <commit> <playbook>' for a push.
PUSH_SSH_STUB = """#!/usr/bin/env bash
set -eu
dest="${@: -2:1}"
command="${@: -1}"
echo "$*" >> "$STUB_DIR/ssh.log"
count_file="$STUB_DIR/$dest.count"
n=$(( $(cat "$count_file" 2> /dev/null || echo 0) + 1 ))
echo "$n" > "$count_file"
printf '%s\\0' "$@" > "$STUB_DIR/argv.$dest.$n"
cat > "$STUB_DIR/stdin.$dest.$n"
read -r -a words <<< "$command"
sha="${words[0]}"
if [ "${#words[@]}" -gt 1 ]; then
  sha="${words[1]}"
fi
base="$STUB_DIR/$dest"
if [ -f "$base.$n.rc" ]; then
  base="$base.$n"
fi
sed "s/@SHA@/$sha/g" "$base.out"
sed "s/@SHA@/$sha/g" "$base.err" >&2
exit "$(cat "$base.rc")"
"""


def push_line(verdict: str, code: int, mode: str, commit: str, changed: int, reason: str = "ok", floor: str = "") -> str:
    return (
        f"push-receiver verdict={verdict} exit={code} reason={reason} mode={mode} "
        f"commit={commit} playbook={PUSH_PLAYBOOK} changed={changed}{floor}\n"
    )


PUSH_CLEAN = push_line("unchanged", 0, "check", "@SHA@", 0)
PUSH_WOULD_CHANGE = push_line("would-change", 11, "check", "@SHA@", 2)
PUSH_APPLIED = push_line("applied", 10, "apply", "@SHA@", 2)
PUSH_UNCHANGED = push_line("unchanged", 0, "apply", "@SHA@", 0)


MAIN_REF = "refs/remotes/origin/main"


class Workspace:
    """A scratch git repository standing in for the caller's checkout: three commits, so the bundle carries history.

    The tip of main is `refs/remotes/origin/main`, at the head, as a full-history checkout of a push to main has it."""

    def __init__(self, test: unittest.TestCase, shallow: bool = False) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="gated-apply-workspace-"))
        test.addCleanup(shutil.rmtree, self.dir, True)
        source = self.dir / "source"
        source.mkdir()
        git("init", "-q", "-b", "main", cwd=source)
        for number in range(3):
            (source / "file.txt").write_text(f"content {number}\n")
            git("add", "file.txt", cwd=source)
            git("commit", "-q", "-m", f"commit {number}", cwd=source)
        self.head = git("rev-parse", "HEAD", cwd=source)
        # A delivery's checkout (fetch-depth 0) holds the tip of main as a remote-tracking ref.
        git("update-ref", MAIN_REF, self.head, cwd=source)
        self.path = source
        if shallow:
            clone = self.dir / "shallow"
            git("clone", "-q", "--depth", "1", f"file://{source}", str(clone), cwd=self.dir)
            self.path = clone

    def extra(self) -> dict[str, str]:
        return {"GITHUB_WORKSPACE": str(self.path)}

    def read_bundle(self, bundle: bytes, test: unittest.TestCase) -> int:
        """Verify the bytes as a git bundle in an empty repository and return the number of commits it carries."""
        scratch = self.dir / "receiver"
        shutil.rmtree(scratch, True)
        scratch.mkdir()
        file = scratch / "in.bundle"
        file.write_bytes(bundle)
        git("init", "-q", cwd=scratch)
        git("bundle", "verify", str(file), cwd=scratch)
        git("fetch", "-q", str(file), "HEAD", cwd=scratch)
        test.assertEqual(git("rev-parse", "FETCH_HEAD", cwd=scratch), self.head)
        return int(git("rev-list", "--count", "FETCH_HEAD", cwd=scratch))


def push_sandbox(test: unittest.TestCase) -> Sandbox:
    sandbox = Sandbox(test)
    sandbox.stub("ssh", PUSH_SSH_STUB)
    return sandbox


def argv_of(sandbox: Sandbox, dest: str, n: int = 1) -> list[str]:
    raw = (sandbox.stubs / f"argv.{dest}.{n}").read_bytes().decode()
    return raw.split("\0")[:-1]


def stdin_of(sandbox: Sandbox, dest: str, n: int = 1) -> bytes:
    return (sandbox.stubs / f"stdin.{dest}.{n}").read_bytes()


def named(argv: list[str]) -> list[str]:
    """An argv with the key, the known_hosts and the jump config paths replaced by names."""
    out = list(argv)
    for index, token in enumerate(out):
        if token in ("-i", "-F"):
            out[index + 1] = "KEY" if token == "-i" else "CONFIG"
        elif token.startswith("UserKnownHostsFile="):
            out[index] = "UserKnownHostsFile=KNOWN"
    return out


def through_the_jump(argv: list[str]) -> list[str]:
    """The expected argv with the hop the steps add when a jump host is given, before the `--`."""
    at = argv.index("--")
    return argv[:at] + ["-F", "CONFIG", "-o", "ProxyJump=jump_hop"] + argv[at:]


def snippet(text: str, begin: str, end: str) -> str:
    found = re.search(re.escape(begin) + r"[^\n]*\n(.*?)" + re.escape(end), text, re.S)
    if not found:
        raise AssertionError(f"{begin} not found")
    return textwrap.dedent(found.group(1))


def assignment(text: str, name: str) -> list[str]:
    """The quoted right-hand sides of every `name='...'` line of a step."""
    return re.findall(rf"(?m)^\s*{name}='([^']*)'$", text)


class PushValidateTests(unittest.TestCase):
    """What the action refuses about the push list and its inputs before any key is read."""

    def validate(self, **changes: str) -> Result:
        values = {
            "PUSH_HOSTS": f"{HOST_TWO}\n",
            "PUSH_PLAYBOOK": PUSH_PLAYBOOK,
            "PUSH_REPO_PRIVATE": "false",
            "JUMP_HOST": JUMP_HOST,
            "JUMP_KEY": JUMP_KEY,
        }
        values.update(changes)
        return Sandbox(self).run(action_step("validate"), composite_validate_env(**values))

    def test_a_push_list_inside_the_hosts_list_passes_and_publishes_its_own_digest_and_never_logs_a_host(self) -> None:
        result = self.validate()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["push_hosts_digest"], digest([HOST_TWO]))
        self.assertEqual(result.outputs["hosts_digest"], digest([HOST_ONE, HOST_TWO]))
        self.assertNotIn(HOST_TWO, result.log)
        both = self.validate(PUSH_HOSTS=f"{HOST_TWO}\n{HOST_ONE}\n")
        self.assertEqual(both.outputs["push_hosts_digest"], digest([HOST_TWO, HOST_ONE]))

    def test_with_no_push_list_the_route_is_off_and_every_other_push_input_is_ignored(self) -> None:
        for changes in ({}, {"PUSH_PLAYBOOK": "../x", "PUSH_REPO_PRIVATE": "true", "PUSH_DRY_RUN_STUB": "x"}):
            with self.subTest(changes=changes):
                result = self.validate(PUSH_HOSTS="", **changes)
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["push_hosts_digest"], "")
                self.assertIn("0 of them by push", result.log)

    def test_a_push_host_that_is_not_a_listed_host_a_duplicate_or_a_malformed_line_is_refused(self) -> None:
        cases = {
            "not a listed host": "deploy@host-three\n",
            "listed twice": f"{HOST_TWO}\n{HOST_TWO}\n",
            "two hosts on one line": f"{HOST_ONE} {HOST_TWO}\n",
            "a leading space": f" {HOST_TWO}\n",
            "a command after the host": f"{HOST_TWO};id\n",
            "only blank lines": "\n\n",
        }
        for name, listed in cases.items():
            with self.subTest(case=name):
                result = self.validate(PUSH_HOSTS=listed)
                self.assertNotEqual(result.code, 0, name)
                self.assertNotIn("push_hosts_digest", result.outputs, name)

    def test_the_push_playbook_must_be_a_relative_path_of_plain_characters_with_no_dotdot(self) -> None:
        for playbook in ("", "/etc/passwd", "../x.yml", "a/../b.yml", "a/..b.yml", "a b.yml", "a;id", "-x.yml", ".hidden.yml", "a\nb.yml"):
            with self.subTest(playbook=repr(playbook)):
                self.assertNotEqual(self.validate(PUSH_PLAYBOOK=playbook).code, 0)
        for playbook in (PUSH_PLAYBOOK, "play_1.yml", "a-b/c.d/e.yml"):
            with self.subTest(playbook=playbook):
                self.assertEqual(self.validate(PUSH_PLAYBOOK=playbook).code, 0)

    def test_a_repository_that_is_not_known_to_be_public_is_refused(self) -> None:
        for value in ("true", "", "null", "False", "0", "public"):
            with self.subTest(private=repr(value)):
                result = self.validate(PUSH_REPO_PRIVATE=value)
                self.assertNotEqual(result.code, 0)
                self.assertIn("public", result.log)

    def test_a_push_needs_the_jump_host_and_its_key(self) -> None:
        for changes in ({"JUMP_HOST": "", "JUMP_KEY": ""}, {"JUMP_HOST": JUMP_HOST, "JUMP_KEY": ""}, {"JUMP_HOST": "", "JUMP_KEY": JUMP_KEY}):
            with self.subTest(changes=sorted(k for k, v in changes.items() if not v)):
                self.assertNotEqual(self.validate(**changes).code, 0)

    def test_a_dry_run_with_a_push_list_needs_the_stand_in_of_the_receiver(self) -> None:
        self.assertNotEqual(self.validate(DRY_RUN="true", DRY_RUN_STUB="stub/host.sh").code, 0)
        self.assertEqual(self.validate(DRY_RUN="true", DRY_RUN_STUB="stub/host.sh", PUSH_DRY_RUN_STUB="stub/push-receiver.sh").code, 0)


class PushPlanTests(unittest.TestCase):
    """The plan step and the drift check send the push command with the bundle, and judge the push receiver's line."""

    def setUp(self) -> None:
        self.ws = Workspace(self)

    def check(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {
            "SHA": self.ws.head,
            "PUSH_HOSTS": f"{HOST_TWO}\n",
            "PUSH_PLAYBOOK": PUSH_PLAYBOOK,
            "JUMP_HOST": JUMP_HOST,
            "JUMP_KEY": JUMP_KEY,
        }
        values.update(changes)
        return sandbox.run(action_step("check"), check_env(**values), self.ws.extra())

    def report(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {"SHA": self.ws.head, "JUMP_HOST": JUMP_HOST}
        values.update(changes)
        return sandbox.run(action_step("report"), report_env(**values), self.ws.extra())

    def planned(self, pulled: tuple[int, str, str], pushed: tuple[int, str, str], **report: str) -> tuple[Sandbox, Result, Result]:
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, *pulled)
        sandbox.host(HOST_TWO, *pushed)
        checked = self.check(sandbox)
        self.assertEqual(checked.code, 0, checked.log)
        return sandbox, checked, self.report(sandbox, **report)

    def test_a_pushed_host_gets_check_the_commit_the_playbook_and_the_bundle_and_a_pulled_host_gets_the_commit_alone(self) -> None:
        sandbox, _, _ = self.planned((0, CLEAN, ""), (0, PUSH_CLEAN, ""))
        head = self.ws.head
        pulled = named(argv_of(sandbox, HOST_ONE))
        self.assertEqual(pulled, through_the_jump(expected_ssh_call(HOST_ONE, head)))
        self.assertEqual(stdin_of(sandbox, HOST_ONE), b"")
        pushed = named(argv_of(sandbox, HOST_TWO))
        self.assertEqual(pushed, through_the_jump(expected_ssh_call(HOST_TWO, f"check {head} {PUSH_PLAYBOOK}")))
        bundle = stdin_of(sandbox, HOST_TWO)
        self.assertEqual(bundle, (sandbox.temp / "ansible-plan" / "push.bundle").read_bytes())
        self.assertEqual(self.ws.read_bundle(bundle, self), 3)
        # No call anywhere tells a host to fetch or to pull.
        for dest in (HOST_ONE, HOST_TWO):
            self.assertNotRegex(argv_of(sandbox, dest)[-1], r"fetch|pull|git")

    def test_the_plan_never_sends_apply_and_every_pushed_host_reads_the_same_bundle_from_its_start(self) -> None:
        sandbox = push_sandbox(self)
        for dest in (HOST_ONE, HOST_TWO):
            sandbox.host(dest, 0, PUSH_CLEAN)
        result = self.check(sandbox, PUSH_HOSTS=f"{HOST_ONE}\n{HOST_TWO}\n")
        self.assertEqual(result.code, 0, result.log)
        bundles = []
        for dest in (HOST_ONE, HOST_TWO):
            command = argv_of(sandbox, dest)[-1]
            self.assertEqual(command, f"check {self.ws.head} {PUSH_PLAYBOOK}")
            bundles.append(stdin_of(sandbox, dest))
        self.assertEqual(bundles[0], bundles[1])
        self.assertTrue(bundles[0])

    def test_a_clean_pushed_host_and_a_clean_pulled_host_give_no_changes(self) -> None:
        _, _, result = self.planned((0, CLEAN, ""), (0, PUSH_CLEAN, ""))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "false")
        self.assertTrue(result.summary.splitlines()[0].startswith("No changes:"))

    def test_a_pushed_host_that_would_change_gives_changes_and_shows_its_diff(self) -> None:
        _, _, result = self.planned((0, CLEAN, ""), (11, PUSH_WOULD_CHANGE, "--- before\n+++ after\n-greeting = OLD\n+greeting = NEW\n"))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertTrue(result.summary.splitlines()[0].startswith("Changes: 1 of 2"))
        self.assertIn("+greeting = NEW", result.summary)

    def test_a_pushed_host_that_answers_with_the_line_of_the_pull_trigger_is_refused(self) -> None:
        _, _, result = self.planned((0, CLEAN, ""), (0, CLEAN, ""))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertEqual(result.outputs["outcome"], "no-answer")

    def test_a_pulled_host_that_answers_with_the_line_of_the_push_receiver_is_refused(self) -> None:
        _, _, result = self.planned((0, PUSH_CLEAN, ""), (0, PUSH_CLEAN, ""))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertEqual(result.outputs["outcome"], "no-answer")

    def test_a_push_line_for_another_mode_commit_or_exit_status_or_with_more_lines_is_refused(self) -> None:
        bad_answers = [
            push_line("unchanged", 0, "apply", "@SHA@", 0),
            push_line("unchanged", 0, "check", OTHER_SHA, 0),
            push_line("unchanged", 11, "check", "@SHA@", 0),
            push_line("unchanged", 0, "check", "@SHA@", 3),
            PUSH_CLEAN + PUSH_CLEAN,
            "",
            "hello\n",
        ]
        for answer in bad_answers:
            with self.subTest(answer=answer):
                _, _, result = self.planned((0, CLEAN, ""), (0, answer, ""))
                self.assertNotEqual(result.code, 0, answer)
                self.assertEqual(result.outputs["has_changes"], "true", answer)

    def test_a_clean_exit_with_changes_counted_is_never_no_changes_on_a_pushed_host(self) -> None:
        _, _, result = self.planned((0, CLEAN, ""), (0, push_line("unchanged", 0, "check", "@SHA@", 1), ""))
        self.assertNotEqual(result.outputs["has_changes"], "false")

    def test_a_shallow_checkout_a_head_that_is_not_the_commit_and_a_directory_that_is_no_repository_are_refused_before_any_host_is_asked(self) -> None:
        shallow = Workspace(self, shallow=True)
        sandbox = push_sandbox(self)
        empty = sandbox.dir / "empty"
        empty.mkdir()
        cases = {
            "shallow": ({"SHA": shallow.head}, {"GITHUB_WORKSPACE": str(shallow.path)}, "shallow"),
            "head is another commit": ({"SHA": OTHER_SHA}, self.ws.extra(), "not at the commit"),
            "no repository": ({"SHA": self.ws.head}, {"GITHUB_WORKSPACE": str(empty)}, "shallow"),
        }
        for name, (changes, extra, message) in cases.items():
            with self.subTest(case=name):
                fresh = push_sandbox(self)
                values = {"PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, **changes}
                result = fresh.run(action_step("check"), check_env(**values), extra)
                self.assertNotEqual(result.code, 0, name)
                self.assertIn(message, result.log)
                self.assertEqual(fresh.ssh_log(), [], name)

    def test_a_dry_run_hands_a_real_bundle_to_the_receiver_stand_in_and_never_calls_ssh(self) -> None:
        stubs = self.ws.path / "stub"
        stubs.mkdir()
        for name in ("host.sh", "push-receiver.sh"):
            shutil.copy2(PUSH_STUB_DIR / name, stubs / name)
        sandbox = push_sandbox(self)
        hosts = "ci@first-stub-host\nci@second-stub-host\n"
        values = {
            "DRY_RUN": "true",
            "DRY_RUN_STUB": "stub/host.sh",
            "PUSH_DRY_RUN_STUB": "stub/push-receiver.sh",
            "HOSTS": hosts,
            "PUSH_HOSTS": "ci@second-stub-host\n",
            "SSH_KEY": "",
            "KNOWN_HOSTS": "",
        }
        checked = self.check(sandbox, **values)
        self.assertEqual(checked.code, 0, checked.log)
        self.assertEqual(sandbox.ssh_log(), [])
        result = self.report(sandbox, DRY_RUN="true", SSH_KEY="")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["has_changes"], "true")
        self.assertIn("+greeting = NEW_VALUE", result.summary)
        self.assertTrue(result.summary.startswith("DRY RUN"), result.summary)
        # The stand-in verified the bundle and the commit it was given, so a pushed host that is clean says so.
        clean = self.check(push_sandbox(self), **{**values, "PUSH_HOSTS": "ci@first-stub-host\n"})
        self.assertEqual(clean.code, 0, clean.log)

    def test_the_real_stand_ins_refuse_the_wrong_line_in_both_directions(self) -> None:
        stubs = self.ws.path / "stub"
        stubs.mkdir()
        for name in ("host.sh", "push-receiver.sh"):
            shutil.copy2(PUSH_STUB_DIR / name, stubs / name)
        common = {
            "DRY_RUN": "true",
            "DRY_RUN_STUB": "stub/host.sh",
            "PUSH_DRY_RUN_STUB": "stub/push-receiver.sh",
            "HOSTS": "ci@first-stub-host\nci@wrong-line-host\n",
            "SSH_KEY": "",
            "KNOWN_HOSTS": "",
        }
        for pushed in ("ci@wrong-line-host\n", "ci@first-stub-host\n"):
            with self.subTest(pushed=pushed):
                sandbox = push_sandbox(self)
                self.assertEqual(self.check(sandbox, **common, PUSH_HOSTS=pushed).code, 0)
                result = self.report(sandbox, DRY_RUN="true", SSH_KEY="")
                self.assertNotEqual(result.code, 0, result.log)
                self.assertEqual(result.outputs["outcome"], "no-answer")


class PushApplyGuardTests(unittest.TestCase):
    """The apply guard holds the push list to the plan, as it holds the host list."""

    def guard(self, **changes: str) -> Result:
        values = {
            "PLANNED_PUSH_DIGEST": digest([HOST_TWO]),
            "PUSH_HOSTS": f"{HOST_TWO}\n",
            "PUSH_PLAYBOOK": PUSH_PLAYBOOK,
            "PUSH_REPO_PRIVATE": "false",
        }
        values.update(changes)
        return Sandbox(self).run(find_step("apply", "guard"), apply_guard_env(**values))

    def test_the_planned_push_list_passes_and_says_the_job_pushes(self) -> None:
        result = self.guard()
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["push"], "true")

    def test_with_no_push_list_planned_or_given_the_job_does_not_push(self) -> None:
        result = Sandbox(self).run(find_step("apply", "guard"), apply_guard_env())
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(result.outputs["push"], "false")

    def test_a_push_list_the_plan_did_not_have_a_list_the_plan_had_and_a_different_list_are_refused(self) -> None:
        cases = {
            "the plan had no list": {"PLANNED_PUSH_DIGEST": ""},
            "this run has no list": {"PUSH_HOSTS": ""},
            "a different host": {"PUSH_HOSTS": f"{HOST_ONE}\n"},
            "one more host": {"PUSH_HOSTS": f"{HOST_TWO}\n{HOST_ONE}\n"},
            "another digest": {"PLANNED_PUSH_DIGEST": digest([HOST_ONE])},
        }
        for name, changes in cases.items():
            with self.subTest(case=name):
                result = self.guard(**changes)
                self.assertNotEqual(result.code, 0, name)
                self.assertIn("pushed hosts", result.log)

    def test_a_push_list_with_no_host_in_it_is_refused_whatever_the_plan_said(self) -> None:
        result = self.guard(PUSH_HOSTS="\n", PLANNED_PUSH_DIGEST="")
        self.assertNotEqual(result.code, 0)
        self.assertIn("push digest is missing", result.log)

    def test_the_push_playbook_and_the_public_repository_are_checked_again_in_the_apply_job(self) -> None:
        for playbook in ("", "../x.yml", "/x.yml", "a b.yml", "a/../b.yml", "a;id"):
            with self.subTest(playbook=repr(playbook)):
                self.assertNotEqual(self.guard(PUSH_PLAYBOOK=playbook).code, 0)
        for value in ("true", "", "null"):
            with self.subTest(private=repr(value)):
                result = self.guard(PUSH_REPO_PRIVATE=value)
                self.assertNotEqual(result.code, 0)
                self.assertIn("public", result.log)

    def test_the_push_digest_the_action_publishes_is_the_one_the_apply_guard_recomputes(self) -> None:
        for pushed in ([HOST_TWO], [HOST_TWO, HOST_ONE], [HOST_ONE]):
            with self.subTest(pushed=pushed):
                listed = "".join(f"{host}\n" for host in pushed)
                published = Sandbox(self).run(
                    action_step("validate"),
                    composite_validate_env(
                        PUSH_HOSTS=listed, PUSH_PLAYBOOK=PUSH_PLAYBOOK, PUSH_REPO_PRIVATE="false", JUMP_HOST=JUMP_HOST, JUMP_KEY=JUMP_KEY
                    ),
                ).outputs["push_hosts_digest"]
                accepted = self.guard(PUSH_HOSTS=listed, PLANNED_PUSH_DIGEST=published)
                self.assertEqual(accepted.code, 0, accepted.log)


class PushApplyTests(unittest.TestCase):
    """The apply step sends the apply command with the bundle to a pushed host, twice, and judges the push receiver's line."""

    def setUp(self) -> None:
        self.ws = Workspace(self)

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        values = {
            "SHA": self.ws.head,
            "PUSH_HOSTS": f"{HOST_TWO}\n",
            "PUSH_PLAYBOOK": PUSH_PLAYBOOK,
            "JUMP_HOST": JUMP_HOST,
            "JUMP_KEY": JUMP_KEY,
        }
        values.update(changes)
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values), self.ws.extra())

    def pushed_host(self, sandbox: Sandbox, first: tuple[int, str, str], second: tuple[int, str, str] | None) -> None:
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, *first, second=second)

    def test_a_pushed_host_gets_apply_the_commit_the_playbook_and_a_fresh_whole_bundle_for_each_run(self) -> None:
        sandbox = push_sandbox(self)
        self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        head = self.ws.head
        expected = through_the_jump(expected_ssh_call(HOST_TWO, f"apply {head} {PUSH_PLAYBOOK}"))
        for run in (1, 2):
            self.assertEqual(named(argv_of(sandbox, HOST_TWO, run)), expected, run)
            self.assertEqual(self.ws.read_bundle(stdin_of(sandbox, HOST_TWO, run), self), 3, run)
            self.assertEqual(named(argv_of(sandbox, HOST_ONE, run)), through_the_jump(expected_ssh_call(HOST_ONE, head)), run)
            self.assertEqual(stdin_of(sandbox, HOST_ONE, run), b"", run)
        self.assertEqual(stdin_of(sandbox, HOST_TWO, 1), stdin_of(sandbox, HOST_TWO, 2))
        for line in sandbox.ssh_log():
            self.assertNotRegex(line.rsplit(" -- ", 1)[1], r"fetch|pull|git")
        self.assertNotIn(HOST_TWO, result.log + result.summary)

    def test_a_delivery_goes_to_the_pushed_host_alone_in_front_of_the_bundle_and_into_no_argument_log_or_file(self) -> None:
        for sent, value in (("stand-in-value", "stand-in-value"), ("other~!value\r\n\n", "other~!value")):
            with self.subTest(value=value):
                sandbox = push_sandbox(self)
                self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
                result = self.apply(sandbox, PUSH_DELIVERY=sent, PUSH_DELIVERY_NAME="demo-file")
                self.assertEqual(result.code, 0, result.log)
                header = f"# branchleft delivery v1 demo-file {len(value)}\n{value}\n".encode()
                for run in (1, 2):
                    received = stdin_of(sandbox, HOST_TWO, run)
                    self.assertEqual(received[: len(header)], header, run)
                    self.assertEqual(self.ws.read_bundle(received[len(header) :], self), 3, run)
                    self.assertEqual(stdin_of(sandbox, HOST_ONE, run), b"", run)
                self.assertNotIn(value, result.log + result.summary + "".join(sandbox.ssh_log()))
                for path in sandbox.temp.rglob("*"):
                    if path.is_file():
                        self.assertNotIn(value.encode(), path.read_bytes(), str(path))

    def test_an_empty_delivery_sends_the_bundle_alone_whatever_the_name(self) -> None:
        for empty in ("", "\n", "\r\n"):
            with self.subTest(empty=empty):
                sandbox = push_sandbox(self)
                self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
                result = self.apply(sandbox, PUSH_DELIVERY=empty, PUSH_DELIVERY_NAME="demo-file")
                self.assertEqual(result.code, 0, result.log)
                self.assertEqual(self.ws.read_bundle(stdin_of(sandbox, HOST_TWO), self), 3)

    def test_a_delivery_with_a_space_a_second_line_or_no_name_is_refused_before_any_host_and_never_printed(self) -> None:
        cases = {
            "a space": ("stand-in value", "demo-file"),
            "two lines": ("stand-in\nvalue", "demo-file"),
            "not ascii": ("stand-in-\u00e9value", "demo-file"),
            "too long": ("stand-in-value" * 400, "demo-file"),
            "no name": ("stand-in-value", ""),
            "a path as a name": ("stand-in-value", "../x"),
        }
        for case, (value, name) in cases.items():
            with self.subTest(case=case):
                sandbox = push_sandbox(self)
                self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
                result = self.apply(sandbox, PUSH_DELIVERY=value, PUSH_DELIVERY_NAME=name)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertIn("ssh_push_delivery", result.log)
                self.assertNotIn("stand-in", result.log + result.summary)
                self.assertEqual(sandbox.ssh_log(), [])

    def test_only_the_apply_step_reads_the_delivery_secret(self) -> None:
        text = WORKFLOW.read_text()
        self.assertEqual(text.count("secrets.ssh_push_delivery"), 1)
        self.assertIn("secrets.ssh_push_delivery", find_step_named("apply", "Apply on each host")["env"]["PUSH_DELIVERY"])
        for path in (ACTION, DRIFT_WORKFLOW):
            self.assertNotIn("push_delivery", path.read_text())

    def test_a_pushed_host_that_answers_with_the_line_of_the_pull_trigger_is_refused(self) -> None:
        sandbox = push_sandbox(self)
        self.pushed_host(sandbox, (10, APPLIED, ""), (0, UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("did not answer with one summary line", result.log)
        self.assertNotIn("Applied commit", result.log)

    def test_a_pulled_host_that_answers_with_the_line_of_the_push_receiver_is_refused(self) -> None:
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, 10, PUSH_APPLIED, second=(0, PUSH_UNCHANGED, ""))
        sandbox.host(HOST_TWO, 10, PUSH_APPLIED, second=(0, PUSH_UNCHANGED, ""))
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("did not answer with one summary line", result.log)
        self.assertEqual(sandbox.calls(HOST_TWO), 0)

    def test_a_push_line_for_the_check_mode_another_commit_or_exit_or_a_second_change_fails_the_job(self) -> None:
        cases = {
            "mode check": ((10, push_line("applied", 10, "check", "@SHA@", 2), ""), (0, PUSH_UNCHANGED, "")),
            "another commit": ((10, push_line("applied", 10, "apply", OTHER_SHA, 2), ""), (0, PUSH_UNCHANGED, "")),
            "another exit": ((10, push_line("applied", 0, "apply", "@SHA@", 2), ""), (0, PUSH_UNCHANGED, "")),
            "unchanged with a change counted": ((0, push_line("unchanged", 0, "apply", "@SHA@", 1), ""), None),
            "the second run changes again": ((10, PUSH_APPLIED, ""), (10, PUSH_APPLIED, "")),
            "nothing": ((10, "nothing\n", ""), None),
        }
        for name, (first, second) in cases.items():
            with self.subTest(case=name):
                sandbox = push_sandbox(self)
                self.pushed_host(sandbox, first, second)
                result = self.apply(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertNotIn("Applied commit", result.log)

    def test_a_pushed_host_that_refuses_fails_the_job_with_the_reason_and_is_not_asked_again(self) -> None:
        sandbox = push_sandbox(self)
        self.pushed_host(sandbox, (20, push_line("refused", 20, "apply", "@SHA@", 0, "rollback"), ""), None)
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn("reason rollback", result.log)
        self.assertEqual(sandbox.calls(HOST_TWO), 1)

    def test_a_pushed_host_that_refuses_a_rollback_names_both_commits_when_its_line_carries_the_floor(self) -> None:
        sandbox = push_sandbox(self)
        line = push_line("refused", 20, "apply", "@SHA@", 0, "rollback", floor=f" floor={OTHER_SHA}")
        self.pushed_host(sandbox, (20, line, ""), None)
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn(f"The planned commit is {self.ws.head}.", result.log)
        self.assertIn(f"The host's last applied commit is {OTHER_SHA}.", result.log)
        self.assertEqual(sandbox.calls(HOST_TWO), 1)

    def test_a_pushed_host_that_refuses_a_rollback_with_no_floor_names_the_planned_commit(self) -> None:
        sandbox = push_sandbox(self)
        self.pushed_host(sandbox, (20, push_line("refused", 20, "apply", "@SHA@", 0, "rollback"), ""), None)
        result = self.apply(sandbox)
        self.assertNotEqual(result.code, 0)
        self.assertIn(f"The planned commit is {self.ws.head}.", result.log)
        self.assertIn("The host's last applied commit is in the host's journal.", result.log)

    def test_a_push_needs_the_jump_host_and_its_key_and_asks_no_host_without_them(self) -> None:
        sandbox = push_sandbox(self)
        self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
        result = self.apply(sandbox, JUMP_HOST="", JUMP_KEY="")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("jump", result.log)
        self.assertEqual(sandbox.ssh_log(), [])

    def test_a_shallow_checkout_a_head_that_is_not_the_commit_and_a_directory_that_is_no_repository_are_refused_before_any_host_is_asked(self) -> None:
        shallow = Workspace(self, shallow=True)
        base = push_sandbox(self)
        empty = base.dir / "empty"
        empty.mkdir()
        cases = {
            "shallow": ({"SHA": shallow.head}, {"GITHUB_WORKSPACE": str(shallow.path)}, "shallow"),
            "head is another commit": ({"SHA": OTHER_SHA}, self.ws.extra(), "not at the commit"),
            "no repository": ({"SHA": self.ws.head}, {"GITHUB_WORKSPACE": str(empty)}, "shallow"),
        }
        for name, (changes, extra, message) in cases.items():
            with self.subTest(case=name):
                sandbox = push_sandbox(self)
                self.pushed_host(sandbox, (10, PUSH_APPLIED, ""), (0, PUSH_UNCHANGED, ""))
                values = {"PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY, **changes}
                result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values), extra)
                self.assertNotEqual(result.code, 0, name)
                self.assertIn(message, result.log)
                self.assertEqual(sandbox.ssh_log(), [], name)


# ---------------------------------------------------------------------------
# The release tags in the bundle (T8 of shared-infra docs/pull-signer-trust.md).
# Narrative: test_ansible_gated_apply.comments.md, block 4.

RELEASE_NAME = re.compile(r"release/[0-9]{8}\.[0-9]{1,4}")
SSH_SIGNATURE_START = b"-----BEGIN SSH SIGNATURE-----"
SSH_GOOD = re.compile(r'Good "git" signature with [A-Z0-9-]+ key (SHA256:[A-Za-z0-9+/]+)')


class ReleaseKey:
    """An SSH key pair made for one test: the private key signs, the fingerprint is what a host would trust."""

    def __init__(self, test: unittest.TestCase, directory: Path, name: str) -> None:
        self.private = directory / name
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(self.private)], check=True)
        listed = subprocess.run(["ssh-keygen", "-l", "-f", f"{self.private}.pub"], capture_output=True, text=True, check=True).stdout
        self.fingerprint = listed.split()[1]


class ReleaseWorkspace(Workspace):
    """The scratch checkout, with the means to make tags in it as the owner's release would be made."""

    def sign_tag(self, name: str, key: ReleaseKey, target: str | None = None, message: str | None = None) -> str:
        """An annotated tag `name` signed with `key`, on `target` (a commit, or another tag), and its ref."""
        git("-c", "gpg.format=ssh", "-c", f"user.signingkey={key.private}", "tag", "-s", "-m", message or name, name, target or self.head, cwd=self.path)
        return f"refs/tags/{name}"

    def lightweight_tag(self, name: str) -> str:
        git("tag", name, self.head, cwd=self.path)
        return f"refs/tags/{name}"

    def parent(self) -> str:
        return git("rev-parse", "HEAD~1", cwd=self.path)


def bundle_heads(bundle: bytes, scratch: Path) -> list[str]:
    """The ref names the bundle carries, which are what a receiver can fetch."""
    file = scratch / "heads.bundle"
    file.write_bytes(bundle)
    listing = git("bundle", "list-heads", str(file), cwd=scratch)
    return sorted(line.split(" ", 1)[1] for line in listing.splitlines())


class ReceiverAdmission:
    """What the receiver does with the release tags of a bundle, written out from shared-infra's pull_trigger.

    See test_ansible_gated_apply.comments.md, block 5.
    """

    def __init__(self, test: unittest.TestCase, directory: Path, key: ReleaseKey) -> None:
        self.directory = directory
        self.key = key
        self.test = test

    def verdict(self, bundle: bytes, commit: str) -> str:
        """`admitted`, or the receiver's reason `release-tag-missing`."""
        repo = self.directory / "receiver-admission"
        shutil.rmtree(repo, True)
        repo.mkdir()
        file = repo / "in.bundle"
        file.write_bytes(bundle)
        git("init", "-q", "--bare", ".", cwd=repo)
        git("fetch", "-q", "--no-tags", str(file), "+HEAD:refs/quarantine", "+refs/tags/release/*:refs/pull-trigger/release/*", cwd=repo)
        fields = "%(objectname) %(objecttype) %(tag) %(*objecttype) %(*objectname)"
        for line in git("for-each-ref", f"--format={fields}", "refs/pull-trigger/release/", cwd=repo).splitlines():
            parts = line.split(" ")
            if len(parts) != 5:
                continue
            tag_id, kind, name, target_kind, target = parts
            if kind != "tag" or target_kind != "commit" or target != commit or not RELEASE_NAME.fullmatch(name):
                continue
            raw = subprocess.run(["git", "--git-dir", str(repo), "cat-file", "tag", tag_id], capture_output=True, check=True).stdout
            if raw.split(b"\n", 2)[:2] != [f"object {commit}".encode(), b"type commit"]:
                continue
            if self.signed_by_release_key(raw, repo):
                return "admitted"
        return "release-tag-missing"

    def signed_by_release_key(self, raw: bytes, scratch: Path) -> bool:
        starts = raw.rfind(SSH_SIGNATURE_START)
        if starts < 0:
            return False
        (scratch / "tag.sig").write_bytes(raw[starts:])
        done = subprocess.run(
            ["ssh-keygen", "-Y", "check-novalidate", "-n", "git", "-s", str(scratch / "tag.sig")],
            input=raw[:starts],
            capture_output=True,
            check=False,
        )
        if done.returncode != 0:
            return False
        found = (SSH_GOOD.fullmatch(line.strip()) for line in done.stdout.decode().splitlines())
        return any(good is not None and good.group(1) == self.key.fingerprint for good in found)


def bundle_snippet_sources() -> dict[str, str]:
    """The two copies of the bundle snippet: the action's, and the apply job's."""
    return {
        "the action": snippet(action_step("check")["run"], "# --- bundle begin", "# --- bundle end"),
        "the apply job": snippet(find_step_named("apply", "Apply on each host")["run"], "# --- bundle begin", "# --- bundle end"),
    }


def made_bundle(text: str, ws: Workspace, sha: str | None = None) -> bytes:
    """Run the snippet's make_bundle in the scratch checkout, as the step does, and return the bundle."""
    out = ws.dir / "made.bundle"
    out.unlink(missing_ok=True)
    script = 'set -euo pipefail\nfail() { echo "::error::$1" >&2; exit 1; }\n' + text + '\nmake_bundle "$1" "$2"\n'
    done = subprocess.run(
        ["bash", "-c", script, "bash", str(out), sha or ws.head],
        env={**os.environ, "GITHUB_WORKSPACE": str(ws.path)},
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return out.read_bytes()


class PushReleaseTagTests(unittest.TestCase):
    """The bundle carries the release tags that name the commit, so a host that requires one can read them."""

    def setUp(self) -> None:
        self.ws = ReleaseWorkspace(self)
        self.release = ReleaseKey(self, self.ws.dir, "release-key")
        self.other = ReleaseKey(self, self.ws.dir, "other-key")
        self.receiver = ReceiverAdmission(self, self.ws.dir, self.release)

    def each_source(self) -> Any:
        for label, text in bundle_snippet_sources().items():
            with self.subTest(source=label):
                yield text

    def test_a_signed_release_tag_that_names_the_commit_is_in_the_bundle_and_the_receiver_admits_it(self) -> None:
        ref = self.ws.sign_tag("release/20261119.1", self.release)
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(bundle_heads(bundle, self.ws.dir), sorted(["HEAD", MAIN_REF, ref]))
            self.assertEqual(self.ws.read_bundle(bundle, self), 3)
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "admitted")

    def test_with_no_release_tag_the_bundle_is_the_commit_and_the_tip_of_main_and_a_receiver_that_requires_a_tag_refuses_it(self) -> None:
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(bundle_heads(bundle, self.ws.dir), sorted(["HEAD", MAIN_REF]))
            self.assertEqual(self.ws.read_bundle(bundle, self), 3)
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "release-tag-missing")

    def test_a_tag_that_is_there_but_is_not_put_in_the_bundle_is_refused_by_the_receiver(self) -> None:
        # The failure this change closes: the owner signed a release, the checkout holds it, and a bundle
        # made without it is the same commit that no host which requires a tag will apply.
        self.ws.sign_tag("release/20261119.1", self.release)
        for text in self.each_source():
            bare = subprocess.run(
                ["git", "-C", str(self.ws.path), "bundle", "create", str(self.ws.dir / "bare.bundle"), "HEAD"],
                capture_output=True,
                check=True,
            )
            self.assertEqual(bare.returncode, 0)
            self.assertEqual(self.receiver.verdict((self.ws.dir / "bare.bundle").read_bytes(), self.ws.head), "release-tag-missing")
            self.assertEqual(self.receiver.verdict(made_bundle(text, self.ws), self.ws.head), "admitted")

    def test_every_release_tag_that_names_the_commit_is_sent_and_only_those(self) -> None:
        first = self.ws.sign_tag("release/20261119.1", self.release)
        second = self.ws.sign_tag("release/20261119.2", self.release)
        # Not sent: a tag on another commit, a lightweight tag, a tag of a tag, a tag outside release/.
        self.ws.sign_tag("release/20261118.1", self.release, target=self.ws.parent())
        self.ws.lightweight_tag("release/20261119.3")
        self.ws.sign_tag("release/20261119.4", self.release, target="refs/tags/release/20261119.1")
        self.ws.sign_tag("v1.0.0", self.release)
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(bundle_heads(bundle, self.ws.dir), sorted(["HEAD", MAIN_REF, first, second]))
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "admitted")

    def test_the_sender_carries_a_tag_it_cannot_vouch_for_and_the_receiver_alone_judges_its_signature(self) -> None:
        ref = self.ws.sign_tag("release/20261119.1", self.other)
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertIn(ref, bundle_heads(bundle, self.ws.dir))
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "release-tag-missing")

    def test_a_tag_for_another_commit_does_not_admit_this_one(self) -> None:
        self.ws.sign_tag("release/20261119.1", self.release, target=self.ws.parent())
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(bundle_heads(bundle, self.ws.dir), sorted(["HEAD", MAIN_REF]))
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "release-tag-missing")

    def test_the_checks_of_the_checkout_come_before_any_tag_is_read(self) -> None:
        self.ws.sign_tag("release/20261119.1", self.release)
        for text in self.each_source():
            with self.assertRaises(AssertionError) as raised:
                made_bundle(text, self.ws, sha=OTHER_SHA)
            self.assertIn("not at the commit being delivered", str(raised.exception))

    def test_the_plan_step_sends_the_release_tag_in_the_bundle_to_a_pushed_host(self) -> None:
        self.ws.sign_tag("release/20261119.1", self.release)
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, PUSH_CLEAN)
        values = {"SHA": self.ws.head, "PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        result = sandbox.run(action_step("check"), check_env(**values), self.ws.extra())
        self.assertEqual(result.code, 0, result.log)
        bundle = stdin_of(sandbox, HOST_TWO)
        self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "admitted")

    def test_the_apply_step_sends_the_release_tag_in_the_bundle_to_a_pushed_host_on_both_runs(self) -> None:
        self.ws.sign_tag("release/20261119.1", self.release)
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 10, PUSH_APPLIED, second=(0, PUSH_UNCHANGED, ""))
        values = {"SHA": self.ws.head, "PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values), self.ws.extra())
        self.assertEqual(result.code, 0, result.log)
        for run in (1, 2):
            self.assertEqual(self.receiver.verdict(stdin_of(sandbox, HOST_TWO, run), self.ws.head), "admitted", run)


# ---------------------------------------------------------------------------
# The tip of main in the bundle (shared-infra pull_trigger.py `require_ancestor_of_main`).
# Narrative: test_ansible_gated_apply.comments.md, block 6.


class MainWorkspace(Workspace):
    """The scratch checkout, with the means to move the tip of main it holds."""

    def set_main(self, commit: str) -> None:
        git("update-ref", MAIN_REF, commit, cwd=self.path)

    def drop_main(self) -> None:
        git("update-ref", "-d", MAIN_REF, cwd=self.path)

    def parent(self) -> str:
        return git("rev-parse", "HEAD~1", cwd=self.path)

    def next_commit(self) -> str:
        """A commit on top of the head, which main can have moved on to."""
        return git("commit-tree", "-p", self.head, "-m", "next", f"{self.head}^{{tree}}", cwd=self.path)


class MainAdmission:
    """What the receiver asks of the tip of main in a bundle, written out from shared-infra's pull_trigger.

    See test_ansible_gated_apply.comments.md, block 7.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def verdict(self, bundle: bytes, commit: str) -> str:
        """`on-main`, or the receiver's reason `not-on-main`."""
        repo = self.directory / "receiver-main"
        shutil.rmtree(repo, True)
        repo.mkdir()
        file = repo / "in.bundle"
        file.write_bytes(bundle)
        git("init", "-q", "--bare", ".", cwd=repo)
        git("fetch", "-q", "--no-tags", str(file), "+HEAD:refs/quarantine", cwd=repo)
        if not git("bundle", "list-heads", str(file), MAIN_REF, cwd=repo):
            return "not-on-main"
        git("fetch", "-q", "--no-tags", str(file), f"+{MAIN_REF}:refs/pull-trigger/main", cwd=repo)
        behind = subprocess.run(["git", "--git-dir", str(repo), "merge-base", "--is-ancestor", commit, "refs/pull-trigger/main"], check=False)
        return "on-main" if behind.returncode == 0 else "not-on-main"


class PushMainTipTests(unittest.TestCase):
    """The bundle carries the tip of main, so a receiver that has no main of its own can tell the commit is on it."""

    def setUp(self) -> None:
        self.ws = MainWorkspace(self)
        self.receiver = MainAdmission(self.ws.dir)

    def each_source(self) -> Any:
        for label, text in bundle_snippet_sources().items():
            with self.subTest(source=label):
                yield text

    def tip_in(self, bundle: bytes) -> str:
        file = self.ws.dir / "tip.bundle"
        file.write_bytes(bundle)
        return git("bundle", "list-heads", str(file), MAIN_REF, cwd=self.ws.dir).split(" ", 1)[0]

    def test_the_bundle_carries_the_tip_of_main_under_its_own_name_and_the_receiver_finds_the_commit_on_it(self) -> None:
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertIn(MAIN_REF, bundle_heads(bundle, self.ws.dir))
            self.assertEqual(self.tip_in(bundle), self.ws.head)
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "on-main")

    def test_a_bundle_of_the_commit_alone_is_refused_by_the_receiver_which_is_what_the_sender_did_before(self) -> None:
        bare = self.ws.dir / "bare.bundle"
        subprocess.run(["git", "-C", str(self.ws.path), "bundle", "create", str(bare), "HEAD"], capture_output=True, check=True)
        self.assertEqual(self.receiver.verdict(bare.read_bytes(), self.ws.head), "not-on-main")
        for text in self.each_source():
            self.assertEqual(self.receiver.verdict(made_bundle(text, self.ws), self.ws.head), "on-main")

    def test_when_main_has_moved_on_the_tip_sent_is_the_tip_the_checkout_holds_and_the_commit_is_behind_it(self) -> None:
        later = self.ws.next_commit()
        self.ws.set_main(later)
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(self.tip_in(bundle), later)
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "on-main")

    def test_a_commit_that_is_not_behind_the_tip_is_still_sent_and_the_receiver_alone_refuses_it(self) -> None:
        self.ws.set_main(self.ws.parent())
        for text in self.each_source():
            bundle = made_bundle(text, self.ws)
            self.assertEqual(self.tip_in(bundle), self.ws.parent())
            self.assertEqual(self.receiver.verdict(bundle, self.ws.head), "not-on-main")

    def test_a_checkout_that_holds_no_tip_of_main_is_refused_before_a_bundle_is_made(self) -> None:
        self.ws.drop_main()
        for text in self.each_source():
            with self.assertRaises(AssertionError) as raised:
                made_bundle(text, self.ws)
            self.assertIn("no tip of main", str(raised.exception))
            self.assertFalse((self.ws.dir / "made.bundle").exists())

    def test_the_plan_step_sends_the_tip_of_main_in_the_bundle_to_a_pushed_host(self) -> None:
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, PUSH_CLEAN)
        values = {"SHA": self.ws.head, "PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        result = sandbox.run(action_step("check"), check_env(**values), self.ws.extra())
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.receiver.verdict(stdin_of(sandbox, HOST_TWO), self.ws.head), "on-main")

    def test_the_apply_step_sends_the_tip_of_main_in_the_bundle_to_a_pushed_host_on_both_runs(self) -> None:
        # The second run is the delivery's zero-changes pass: a receiver that refuses it refuses the delivery.
        sandbox = push_sandbox(self)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 10, PUSH_APPLIED, second=(0, PUSH_UNCHANGED, ""))
        values = {"SHA": self.ws.head, "PUSH_HOSTS": f"{HOST_TWO}\n", "PUSH_PLAYBOOK": PUSH_PLAYBOOK, "JUMP_HOST": JUMP_HOST, "JUMP_KEY": JUMP_KEY}
        result = sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values), self.ws.extra())
        self.assertEqual(result.code, 0, result.log)
        for run in (1, 2):
            self.assertEqual(self.receiver.verdict(stdin_of(sandbox, HOST_TWO, run), self.ws.head), "on-main", run)


class PushParityTests(unittest.TestCase):
    """The apply job cannot call the action, so it holds copies; each pair is held equal here."""

    def test_the_bundle_snippet_is_the_same_text_in_the_action_and_in_the_apply_job(self) -> None:
        action = snippet(action_step("check")["run"], "# --- bundle begin", "# --- bundle end")
        applied = snippet(find_step_named("apply", "Apply on each host")["run"], "# --- bundle begin", "# --- bundle end")
        self.assertIn("git -C \"$GITHUB_WORKSPACE\" bundle create \"$file\" \"${refs[@]}\"", action)
        self.assertEqual(action, applied)

    def test_the_push_line_is_the_contract_and_the_same_in_the_action_and_in_the_apply_job(self) -> None:
        self.assertEqual(assignment(action_step("report")["run"], "push_re"), [PUSH_RE])
        self.assertEqual(assignment(find_step_named("apply", "Apply on each host")["run"], "push_re"), [PUSH_RE])

    def test_the_push_playbook_form_is_the_same_in_the_action_and_in_the_apply_guard(self) -> None:
        self.assertEqual(assignment(action_step("validate")["run"], "playbook_re"), [PLAYBOOK_RE])
        self.assertEqual(assignment(find_step("apply", "guard")["run"], "playbook_re"), [PLAYBOOK_RE])


# The job-level keys and the step names the two workflows had before the push
# route (origin/main at 675fe41). The push route adds steps and options; it takes
# none away, and a caller that passes none of its inputs runs what it ran.
FROZEN_JOB_KEYS = {
    "gated": {
        "discover": ["concurrency", "name", "outputs", "permissions", "runs-on", "timeout-minutes"],
        "lint": ["concurrency", "defaults", "if", "name", "needs", "runs-on", "timeout-minutes"],
        "shard": ["concurrency", "defaults", "env", "if", "name", "needs", "runs-on", "strategy", "timeout-minutes"],
        "plan": ["concurrency", "environment", "if", "name", "needs", "outputs", "permissions", "runs-on", "timeout-minutes"],
        "apply": ["concurrency", "environment", "if", "name", "needs", "outputs", "runs-on", "timeout-minutes"],
        "checks": ["if", "name", "needs", "outputs", "runs-on", "timeout-minutes"],
    },
    "drift": {
        "drift": ["concurrency", "environment", "name", "permissions", "runs-on", "timeout-minutes"],
    },
}
FROZEN_STEP_NAMES = {
    ("gated", "discover"): ["Checkout", "Decide whether this run may reach a host", "Confirm the merge queue passed this commit", "List the Molecule shards from the repository tree"],
    ("gated", "lint"): ["Checkout", "Create the tool environment", "Install the pinned tools", "yamllint every YAML file under the Ansible directory", "ansible-lint at the production profile", "Type-check the Python", "Lint the Python", "Check the Python formatting"],
    ("gated", "shard"): ["Checkout", "Refuse a redirected container engine", "Create the tool environment", "Install the pinned tools", "Test the role"],
    ("gated", "plan"): ["Checkout", "Refuse outside a push to the default branch, and check the inputs", "Resolve the commit this workflow was called at", "Check out the shared actions at that commit", "Verify the checkout is that commit", "Check every host in check mode and write the plan"],
    ("gated", "apply"): ["Refuse unless this is the approved, planned push", "Apply on each host, then run it again to prove nothing is left to change"],
    ("gated", "checks"): ["Require every job to have ended as expected"],
    ("drift", "drift"): ["Refuse outside a schedule or a manual run on the default branch", "Resolve the commit this workflow was called at", "Check out the shared actions at that commit", "Verify the checkout is that commit", "Check every host in check mode, red on any drift"],
}
PUSH_DECISION = "Decide whether any host is pushed to"
# The two steps prepare-command adds to discover: the caller's preparation, and the rerun decision
# that used to be the end of the context step.
PREPARE_STEP = "Prepare the delivery"
RERUN_STEP = "Decide whether lint and Molecule run"
PUSH_CHECKOUT = "Check out the repository with its whole history, to push it"
PUSH_CONDITIONS = {"plan": "steps.push.outputs.push == 'true'", "drift": "steps.push.outputs.push == 'true'", "apply": "steps.guard.outputs.push == 'true'"}


class PushOffTests(unittest.TestCase):
    """With every push input empty, the callers that exist today run what they ran."""

    def test_the_job_level_keys_and_the_existing_steps_of_every_job_are_the_ones_the_workflows_had(self) -> None:
        for label, jobs in (("gated", JOBS), ("drift", DRIFT_JOBS)):
            for name, job in jobs.items():
                with self.subTest(workflow=label, job=name):
                    self.assertEqual(sorted(k for k in job if k != "steps"), FROZEN_JOB_KEYS[label][name])
                    steps = [step.get("name") for step in job["steps"]]
                    added = {PUSH_DECISION, PUSH_CHECKOUT}
                    if label == "gated" and name == "discover":
                        added |= {PREPARE_STEP, RERUN_STEP}
                    if label == "gated" and name == "plan":
                        # The previous run's task record, read for the repeat flag.
                        added |= {"Read the task record of the caller's previous run"}
                    if label == "gated" and name == "checks":
                        # The names of the hosts the run left settled, for the caller of the workflow.
                        added |= {"Name the hosts this run settled"}
                    if label == "gated" and name == "apply":
                        # The shared actions, checked out for the script that names a failed task.
                        added |= {"Take the commit of the shared actions the plan resolved", "Check out the shared actions at that commit", "Verify the checkout is that commit", "Stop the SSH agent", "Check out the repository at the planned commit, to name a changed task"}
                        added |= {GATE_SETTLE_NAME, GATE_REQUIRE_NAME}
                    self.assertEqual([s for s in steps if s not in added], FROZEN_STEP_NAMES[(label, name)])

    def test_every_step_the_push_route_adds_is_conditional_on_the_push_decision_or_only_makes_it(self) -> None:
        for label, jobs in (("gated", JOBS), ("drift", DRIFT_JOBS)):
            for name, job in jobs.items():
                for step in job["steps"]:
                    if step.get("name") == PUSH_DECISION:
                        # Reads one secret, writes one output, reaches nothing.
                        self.assertEqual(sorted(step["env"]), ["PUSH_HOSTS"])
                        self.assertNotIn("uses", step)
                        self.assertNotIn("if", step)
                        self.assertNotRegex(step["run"], r"ssh|git |curl|gh ")
                        self.assertEqual(re.findall(r">> \"\$GITHUB_OUTPUT\"", step["run"]), ['>> "$GITHUB_OUTPUT"'] * 2)
                    elif step.get("name") == PUSH_CHECKOUT:
                        self.assertEqual(step["if"], PUSH_CONDITIONS[name], f"{label}/{name}")
                        self.assertNotIn("run", step)

    def test_with_no_push_list_the_plan_and_apply_calls_are_byte_for_byte_the_pull_calls_with_nothing_on_stdin(self) -> None:
        planned = push_sandbox(self)
        for dest in (HOST_ONE, HOST_TWO):
            planned.host(dest, 0, CLEAN)
        elsewhere = planned.dir / "not-a-repository"
        elsewhere.mkdir()
        # The workspace is no repository, so any use of git by the push route would fail the step.
        checked = planned.run(action_step("check"), check_env(PUSH_PLAYBOOK="ignored/without/a/list.yml"), {"GITHUB_WORKSPACE": str(elsewhere)})
        self.assertEqual(checked.code, 0, checked.log)
        applied = push_sandbox(self)
        for dest in (HOST_ONE, HOST_TWO):
            applied.host(dest, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = applied.run(find_step_named("apply", "Apply on each host"), apply_env(PUSH_PLAYBOOK="ignored/without/a/list.yml"), {"GITHUB_WORKSPACE": str(elsewhere)})
        self.assertEqual(result.code, 0, result.log)
        for sandbox, runs in ((planned, (1,)), (applied, (1, 2))):
            for dest in (HOST_ONE, HOST_TWO):
                for run in runs:
                    self.assertEqual(named(argv_of(sandbox, dest, run)), expected_ssh_call(dest, SHA), (dest, run))
                    self.assertEqual(stdin_of(sandbox, dest, run), b"", (dest, run))
        self.assertFalse((planned.temp / "ansible-plan" / "push.bundle").exists())
        self.assertFalse((applied.temp / "ansible-apply" / "push.bundle").exists())
        routes = sorted(path.read_text().strip() for path in (planned.temp / "ansible-plan").glob("*.route"))
        self.assertEqual(routes, ["pull", "pull"])


# The delivery suffix of the checks' groups: a push to the default branch of the
# repository itself shares one suffix, so a newer push queues behind an older one
# that has started and replaces one that is still pending; every other run gets
# a suffix of its own, so it meets nothing here.
DELIVERY_SUFFIX = (
    "${{ github.event_name == 'push' "
    "&& github.ref == format('refs/heads/{0}', github.event.repository.default_branch) "
    "&& github.event.repository.fork != true "
    "&& 'delivery' || format('run-{0}-{1}', github.run_id, github.run_attempt) }}"
)
PLAN_GROUP = "ansible-plan-${{ github.repository }}"
APPLY_GROUP = "ansible-apply-${{ github.repository }}-${{ inputs.environment }}"
CHECK_GROUPS = {
    "discover": "ansible-ci-discover-${{ github.repository }}-${{ inputs.environment }}-" + DELIVERY_SUFFIX,
    "lint": "ansible-ci-lint-${{ github.repository }}-${{ inputs.environment }}-" + DELIVERY_SUFFIX,
    "shard": "ansible-ci-shard-${{ github.repository }}-${{ inputs.environment }}-${{ matrix.name }}-" + DELIVERY_SUFFIX,
}


class ConcurrencyTests(unittest.TestCase):
    """A newer delivery run never cancels a check or an apply that has started, and replaces only a run still pending."""

    def test_the_apply_job_has_its_own_group_that_never_cancels(self) -> None:
        concurrency = JOBS["apply"]["concurrency"]
        self.assertEqual(concurrency["group"], APPLY_GROUP)
        self.assertIs(concurrency["cancel-in-progress"], False)

    def test_no_other_job_shares_the_apply_group(self) -> None:
        apply_group = JOBS["apply"]["concurrency"]["group"]
        for label, jobs in (("gated", JOBS), ("drift", DRIFT_JOBS)):
            for name, job in jobs.items():
                if (label, name) != ("gated", "apply"):
                    with self.subTest(workflow=label, job=name):
                        self.assertNotEqual(job.get("concurrency", {}).get("group"), apply_group)

    def test_no_job_that_holds_a_key_or_an_environment_or_applies_can_be_cancelled_by_a_group(self) -> None:
        for label, jobs in (("gated", JOBS), ("drift", DRIFT_JOBS)):
            for name, job in jobs.items():
                text = json.dumps(job)
                if "environment" in job or "ssh_apply_key" in text or "ssh_check_key" in text or "Apply on each host" in text:
                    with self.subTest(workflow=label, job=name):
                        # Exactly False: an expression or a string such as "true" would pass `is not True`.
                        self.assertIs(job.get("concurrency", {}).get("cancel-in-progress", False), False)

    def test_no_job_of_the_gated_workflow_cancels_in_progress_and_each_check_has_the_group_pinned_here(self) -> None:
        for name, job in JOBS.items():
            if "concurrency" in job:
                with self.subTest(job=name):
                    self.assertIs(job["concurrency"]["cancel-in-progress"], False)
        for name, group in CHECK_GROUPS.items():
            with self.subTest(job=name):
                self.assertEqual(JOBS[name]["concurrency"], {"group": group, "cancel-in-progress": False})

    def test_a_molecule_leg_has_a_group_of_its_own_so_the_legs_do_not_cancel_each_other(self) -> None:
        self.assertIn("${{ matrix.name }}", JOBS["shard"]["concurrency"]["group"])

    def test_the_checks_groups_are_distinct_from_each_other(self) -> None:
        self.assertEqual(len(set(CHECK_GROUPS.values())), len(CHECK_GROUPS))

    def test_the_suffix_is_the_same_decision_as_the_discover_step_makes(self) -> None:
        # Both the suffix and the delivery decision of a push read the same three facts. A schedule or a
        # manual run delivers by its own arm of the decision and gets a group of its own in the check jobs:
        # those jobs touch no host, so they have nothing to queue behind.
        decision = find_step("discover", "context")["run"]
        push_arm = decision.split("push)", 1)[1].split(";;", 1)[0]
        for fact in ('"$REF" = "refs/heads/$DEFAULT_BRANCH"', '"$IS_FORK" != true'):
            self.assertIn(fact, push_arm)
        for group in CHECK_GROUPS.values():
            self.assertIn("github.event_name == 'push'", group)

    def test_plan_and_the_drift_check_share_one_group_that_never_cancels(self) -> None:
        for label, job in (("plan", JOBS["plan"]), ("drift", DRIFT_JOBS["drift"])):
            with self.subTest(job=label):
                self.assertEqual(job["concurrency"], {"group": PLAN_GROUP, "cancel-in-progress": False, "queue": "max"})
        self.assertEqual(JOBS["plan"]["concurrency"]["group"], DRIFT_JOBS["drift"]["concurrency"]["group"])

    def test_neither_workflow_has_a_workflow_level_group(self) -> None:
        # One would queue a newer run behind a run that is waiting for approval.
        for label, doc in (("gated", DOC), ("drift", DRIFT_DOC)):
            with self.subTest(workflow=label):
                self.assertNotIn("concurrency", doc)

    def test_the_checks_job_has_no_group_and_is_not_conditional_on_one(self) -> None:
        self.assertNotIn("concurrency", JOBS["checks"])
        self.assertEqual(JOBS["checks"]["if"], GATE_IF)


# --- What GitHub does with a job's concurrency group, evaluated rather than read as text -------------------
#
# Narrative: test_ansible_gated_apply.comments.md, block 8.

_TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>\d+(?:\.\d+)?)|(?P<op>\|\||&&|==|!=|[!(),.])|(?P<name>[A-Za-z_][A-Za-z0-9_-]*))")


def _tokens(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    position = 0
    while text[position:].strip():
        match = _TOKEN.match(text, position)
        if match is None:
            raise ValueError(f"cannot read the expression at {text[position:]!r}")
        kind = str(match.lastgroup)
        found.append((kind, match.group(kind)))
        position = match.end()
    return found


def _number(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    try:
        return float(value)
    except ValueError:
        return float("nan")


def _loose_equal(left: Any, right: Any) -> bool:
    """GitHub's `==`: two strings compare without case, two of one other type directly, mixed types as numbers."""
    if isinstance(left, str) and isinstance(right, str):
        return left.lower() == right.lower()
    if left is None and right is None:
        return True
    if type(left) is type(right):
        return bool(left == right)
    return _number(left) == _number(right)


def _truthy(value: Any) -> bool:
    return not (value is None or value is False or value == 0 or value == "")


class _Parser:
    """`||`, `&&`, `==`, `!=`, `!`, parentheses, string and number literals, true/false/null, `a.b.c` and format()."""

    def __init__(self, text: str, contexts: dict[str, Any]) -> None:
        self.tokens = _tokens(text)
        self.at = 0
        self.contexts = contexts

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")

    def take(self, expected: str | None = None) -> tuple[str, str]:
        kind, value = self.peek()
        if kind == "end" or (expected is not None and value != expected):
            raise ValueError(f"expected {expected!r}, found {value!r}")
        self.at += 1
        return kind, value

    def parse(self) -> Any:
        value = self.either()
        if self.peek()[0] != "end":
            raise ValueError(f"unread tail {self.peek()[1]!r}")
        return value

    def either(self) -> Any:
        value = self.both()
        while self.peek()[1] == "||":
            self.take()
            right = self.both()
            value = value if _truthy(value) else right
        return value

    def both(self) -> Any:
        value = self.equal()
        while self.peek()[1] == "&&":
            self.take()
            right = self.equal()
            value = right if _truthy(value) else value
        return value

    def equal(self) -> Any:
        value = self.unary()
        while self.peek()[1] in ("==", "!="):
            operator = self.take()[1]
            same = _loose_equal(value, self.unary())
            value = same if operator == "==" else not same
        return value

    def unary(self) -> Any:
        if self.peek()[1] == "!":
            self.take()
            return not _truthy(self.unary())
        return self.primary()

    def primary(self) -> Any:
        kind, value = self.take()
        if kind == "str":
            return value[1:-1].replace("''", "'")
        if kind == "num":
            return float(value)
        if value == "(":
            inner = self.either()
            self.take(")")
            return inner
        if self.peek()[1] == "(":
            return self.call(value)
        if value in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[value]
        found: Any = self.contexts
        path = [value]
        while self.peek()[1] == ".":
            self.take()
            path.append(self.take()[1])
        for part in path:
            found = found.get(part) if isinstance(found, dict) else None
        return found

    def call(self, name: str) -> Any:
        if name != "format":
            raise ValueError(f"the workflow's groups use format() only, not {name}()")
        self.take("(")
        arguments = [self.either()]
        while self.peek()[1] == ",":
            self.take()
            arguments.append(self.either())
        self.take(")")
        return re.sub(r"\{(\d+)\}", lambda match: str(arguments[1 + int(match.group(1))]), str(arguments[0]))


def evaluate(text: str, contexts: dict[str, Any]) -> Any:
    """A value that is one `${{ ... }}`, or a string with such parts in it, as GitHub would read it."""
    whole = re.fullmatch(r"\s*\$\{\{(.*)\}\}\s*", text, re.DOTALL)
    if whole is not None:
        return _Parser(whole.group(1), contexts).parse()
    return re.sub(r"\$\{\{(.*?)\}\}", lambda match: str(_Parser(match.group(1), contexts).parse()), text, flags=re.DOTALL)


def run_contexts(event_name: str, ref: str, run_id: int, *, matrix_name: str = "roles/example", fork: bool = False) -> dict[str, Any]:
    return {
        "github": {
            "event_name": event_name,
            "ref": ref,
            "repository": "org/repo",
            "run_id": run_id,
            "run_attempt": 1,
            "event": {"repository": {"default_branch": "main", "fork": fork}},
        },
        "inputs": {"environment": "ansible-hosts"},
        "matrix": {"name": matrix_name},
    }


def main_push(run_id: int, *, matrix_name: str = "roles/example", fork: bool = False) -> dict[str, Any]:
    return run_contexts("push", "refs/heads/main", run_id, matrix_name=matrix_name, fork=fork)


def pull_request(run_id: int, number: int) -> dict[str, Any]:
    return run_contexts("pull_request", f"refs/pull/{number}/merge", run_id)


def group_of(concurrency: dict[str, Any], contexts: dict[str, Any]) -> tuple[str, bool]:
    """The group name, and whether the group cancels a running job, for one run, from the job's `concurrency` block."""
    cancel = concurrency["cancel-in-progress"]
    cancels = cancel if isinstance(cancel, bool) else _truthy(evaluate(str(cancel), contexts))
    return str(evaluate(concurrency["group"], contexts)), cancels


class GroupScheduler:
    """One running and one pending job per group, as GitHub holds them."""

    def __init__(self) -> None:
        self.running: dict[str, str] = {}
        self.pending: dict[str, str] = {}
        self.cancelled: list[str] = []

    def submit(self, label: str, group: str, cancel_in_progress: bool) -> None:
        if cancel_in_progress:
            for held in (self.running.pop(group, None), self.pending.pop(group, None)):
                if held is not None:
                    self.cancelled.append(held)
            self.running[group] = label
        elif group not in self.running:
            self.running[group] = label
        else:
            replaced = self.pending.get(group)
            if replaced is not None:
                self.cancelled.append(replaced)
            self.pending[group] = label

    def finish(self, group: str) -> None:
        del self.running[group]
        if group in self.pending:
            self.running[group] = self.pending.pop(group)


# The three check jobs as ansible-gated-apply.yml had them up to v1.2.3: the same group, cancelling.
BEFORE_CHECKS_CANCELLED = {name: {**JOBS[name]["concurrency"], "cancel-in-progress": True} for name in CHECK_GROUPS}


def submit_run(scheduler: GroupScheduler, label: str, name: str, contexts: dict[str, Any], concurrency: dict[str, Any]) -> str:
    group, cancels = group_of(concurrency, contexts)
    scheduler.submit(f"{name}:{label}", group, cancels)
    return group


class DeliveryDoesNotStarveTests(unittest.TestCase):
    """A push to main never cancels the delivery of an earlier push to main that has started."""

    def test_the_evaluator_reads_the_delivery_suffix_the_way_github_does(self) -> None:
        group = JOBS["lint"]["concurrency"]["group"]
        self.assertEqual(evaluate(group, main_push(11)), "ansible-ci-lint-org/repo-ansible-hosts-delivery")
        self.assertEqual(evaluate(group, main_push(22)), "ansible-ci-lint-org/repo-ansible-hosts-delivery")
        self.assertEqual(evaluate(group, pull_request(33, 7)), "ansible-ci-lint-org/repo-ansible-hosts-run-33-1")
        self.assertEqual(evaluate(group, main_push(44, fork=True)), "ansible-ci-lint-org/repo-ansible-hosts-run-44-1")
        self.assertEqual(evaluate(group, run_contexts("push", "refs/heads/feature", 55)), "ansible-ci-lint-org/repo-ansible-hosts-run-55-1")

    def test_a_second_push_to_main_cancels_nothing_that_has_started(self) -> None:
        for name in CHECK_GROUPS:
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                first = submit_run(scheduler, "run-1", name, main_push(1), JOBS[name]["concurrency"])
                second = submit_run(scheduler, "run-2", name, main_push(2), JOBS[name]["concurrency"])
                self.assertEqual(first, second)
                self.assertEqual(scheduler.running[first], f"{name}:run-1")
                self.assertEqual(scheduler.pending[first], f"{name}:run-2")
                self.assertEqual(scheduler.cancelled, [])

    def test_the_newest_push_replaces_an_older_one_that_is_still_pending_and_runs_after_the_one_in_flight(self) -> None:
        for name in CHECK_GROUPS:
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                groups = {submit_run(scheduler, f"run-{number}", name, main_push(number), JOBS[name]["concurrency"]) for number in (1, 2, 3)}
                (group,) = groups
                self.assertEqual(scheduler.cancelled, [f"{name}:run-2"])
                self.assertEqual(scheduler.running[group], f"{name}:run-1")
                self.assertEqual(scheduler.pending[group], f"{name}:run-3")
                scheduler.finish(group)
                self.assertEqual(scheduler.running[group], f"{name}:run-3")
                self.assertEqual(scheduler.cancelled, [f"{name}:run-2"])

    def test_the_configuration_before_the_change_cancelled_the_delivery_in_flight(self) -> None:
        # The same rule, run on the previous setting: this is the starvation. Each push cancelled the run
        # before it, so with a push every few minutes no run lived to reach the plan.
        for name in CHECK_GROUPS:
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                for number in (1, 2, 3):
                    submit_run(scheduler, f"run-{number}", name, main_push(number), BEFORE_CHECKS_CANCELLED[name])
                self.assertEqual(scheduler.cancelled, [f"{name}:run-1", f"{name}:run-2"])
                self.assertEqual(list(scheduler.running.values()), [f"{name}:run-3"])

    def test_a_run_that_is_not_a_delivery_is_in_a_group_of_its_own_so_the_checks_never_cancel_it(self) -> None:
        for name in CHECK_GROUPS:
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                groups = [
                    submit_run(scheduler, "main", name, main_push(1), JOBS[name]["concurrency"]),
                    submit_run(scheduler, "pr-7-first", name, pull_request(2, 7), JOBS[name]["concurrency"]),
                    submit_run(scheduler, "pr-7-second", name, pull_request(3, 7), JOBS[name]["concurrency"]),
                    submit_run(scheduler, "fork", name, main_push(4, fork=True), JOBS[name]["concurrency"]),
                ]
                self.assertEqual(len(set(groups)), 4)
                self.assertEqual(scheduler.cancelled, [])

    def test_a_pull_request_run_was_never_cancelled_by_this_workflow_so_the_caller_owns_that(self) -> None:
        # Even on the previous setting, two pull-request runs of one pull request met no group here: each
        # had its own. A caller that wants the older one cancelled sets a workflow-level group of its own.
        for name in CHECK_GROUPS:
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                for run_id in (2, 3):
                    submit_run(scheduler, f"pr-7-{run_id}", name, pull_request(run_id, 7), BEFORE_CHECKS_CANCELLED[name])
                self.assertEqual(scheduler.cancelled, [])

    def test_the_molecule_legs_of_one_run_do_not_replace_each_other(self) -> None:
        scheduler = GroupScheduler()
        groups = {submit_run(scheduler, "run-1", "shard", main_push(1, matrix_name=leg), JOBS["shard"]["concurrency"]) for leg in ("roles/a", "roles/b", "patterns/c")}
        self.assertEqual(len(groups), 3)
        self.assertEqual(scheduler.cancelled, [])
        self.assertEqual(len(scheduler.running), 3)

    def test_the_plan_and_the_apply_never_cancel_a_job_that_has_started(self) -> None:
        for name in ("plan", "apply"):
            with self.subTest(job=name):
                scheduler = GroupScheduler()
                for number in (1, 2, 3):
                    submit_run(scheduler, f"run-{number}", name, main_push(number), JOBS[name]["concurrency"])
                (group,) = scheduler.running
                self.assertEqual(scheduler.running[group], f"{name}:run-1")
                self.assertEqual(scheduler.cancelled, [f"{name}:run-2"])


# The stand-in for ssh that makes every host wait, on its first call, until all the others have made theirs:
# only hosts that are asked at the same time get through, so a step that asks them in turn fails here.
_RENDEZVOUS_WAIT = (
    'if [ "$n" = 1 ]; then\n'
    '  : > "$STUB_DIR/arrived.$dest"\n'
    "  for _ in $(seq 1 100); do\n"
    '    [ "$(ls "$STUB_DIR" | grep -c "^arrived[.]")" -ge "$(cat "$STUB_DIR/rendezvous.count")" ] && break\n'
    "    sleep 0.1\n"
    "  done\n"
    '  [ "$(ls "$STUB_DIR" | grep -c "^arrived[.]")" -ge "$(cat "$STUB_DIR/rendezvous.count")" ] || { echo "no rendezvous" >&2; exit 97; }\n'
    "  sleep 1\n"
    "fi\n"
)
assert SSH_STUB.count('base="$STUB_DIR/$dest"\n') == 1
RENDEZVOUS_SSH_STUB = SSH_STUB.replace('base="$STUB_DIR/$dest"\n', _RENDEZVOUS_WAIT + 'base="$STUB_DIR/$dest"\n', 1)

# A `timeout` that stops the call of one host at once, as the real one does at its limit (exit 124).
STOPPING_TIMEOUT_STUB = """#!/usr/bin/env bash
echo "$1" >> "$STUB_DIR/timeout.log"
shift
case " $* " in
  *" deploy@host-three "*) exit 124 ;;
esac
exec "$@"
"""

# A host whose answer leaves a directory where the plan step will write that host's exit status, so the
# job of that host cannot run to its end.
BREAKING_SSH_STUB = SSH_STUB.replace(
    'base="$STUB_DIR/$dest"\n',
    'case "$dest" in *host-two) mkdir "$RUNNER_TEMP/ansible-plan/00002.rc" ;; esac\nbase="$STUB_DIR/$dest"\n',
    1,
)
THREE = [HOST_ONE, HOST_TWO, "deploy@host-three"]
FOUR = [*THREE, "deploy@host-four"]


def hosts_text(hosts: list[str]) -> str:
    return "".join(f"{host}\n" for host in hosts)


def table_row(text: str, number: int) -> list[str]:
    row = next(line for line in text.splitlines() if line.startswith(f"| {number} | "))
    return [cell.strip() for cell in row.strip("|").split("|")]


class HostsAtOnceTests(unittest.TestCase):
    def rendezvous(self, hosts: list[str]) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", RENDEZVOUS_SSH_STUB)
        sandbox.stubs.joinpath("rendezvous.count").write_text(f"{len(hosts)}\n")
        return sandbox

    def apply(self, sandbox: Sandbox, hosts: list[str], **changes: str) -> Result:
        values = {"HOSTS": hosts_text(hosts), "CONTINUE_PAST_FAILED_APPLY": "true", **changes}
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**values), shared_actions_workspace(sandbox))

    def test_the_apply_asks_every_host_at_the_same_time(self) -> None:
        sandbox = self.rendezvous(THREE)
        for host in THREE:
            sandbox.host(host, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, THREE)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(host) for host in THREE], [2, 2, 2])

    def test_the_plan_asks_every_host_at_the_same_time(self) -> None:
        sandbox = self.rendezvous(THREE)
        for host in THREE:
            sandbox.host(host, 0, CLEAN)
        result = sandbox.run(action_step("check"), check_env(HOSTS=hosts_text(THREE)))
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(host) for host in THREE], [1, 1, 1])
        # A host that was asked in turn would have waited in vain for the others and ended with exit 97.
        answers = [(sandbox.temp / "ansible-plan" / f"{n:05d}.rc").read_text().strip() for n in (1, 2, 3)]
        self.assertEqual(answers, ["0", "0", "0"])

    def test_one_failed_and_one_stopped_host_turn_the_apply_red_and_every_host_is_reported(self) -> None:
        sandbox = Sandbox(self)
        sandbox.stub("timeout", STOPPING_TIMEOUT_STUB)
        sandbox.host(HOST_ONE, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host(HOST_TWO, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"))
        sandbox.host("deploy@host-three", 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host("deploy@host-four", 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, FOUR)
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual([table_row(result.summary, n)[4] for n in (1, 2, 3, 4)], ["ok", "failed", "timeout", "ok"], result.summary)
        for number in (1, 2, 3, 4):
            self.assertIn(f"::group::Host {number}: ", result.log)
        self.assertIn("Host 1: applied, then a second run that changed nothing.", result.summary)
        self.assertIn("Host 4: applied, then a second run that changed nothing.", result.summary)
        self.assertIn("Host 2: FAILED, ", result.summary)
        self.assertIn("Host 3: FAILED, ", result.summary)
        self.assertEqual([sandbox.calls(HOST_ONE), sandbox.calls(HOST_TWO), sandbox.calls("deploy@host-four")], [2, 1, 2])
        self.assertIn("2 host(s) failed their apply: 2, 3.", result.log)
        self.assertIn("Not every host succeeded: 2, 3.", result.summary)

    def test_the_summary_gives_each_host_a_start_an_end_and_the_seconds_it_took(self) -> None:
        sandbox = Sandbox(self)
        for host in (HOST_ONE, HOST_TWO):
            sandbox.host(host, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, [HOST_ONE, HOST_TWO])
        self.assertEqual(result.code, 0, result.log)
        for number in (1, 2):
            _, started, ended, seconds, outcome, _, wave = table_row(result.summary, number)
            self.assertRegex(started, r"^\d\d:\d\d:\d\d$")
            self.assertRegex(ended, r"^\d\d:\d\d:\d\d$")
            self.assertRegex(seconds, r"^\d+$")
            self.assertEqual(outcome, "ok")
            self.assertEqual(wave, "1")
        self.assertIn("Every host succeeded.", result.summary)
        self.assertNotIn("deploy@", result.log + result.summary)

    def test_each_hosts_lines_are_one_group_and_the_groups_do_not_overlap(self) -> None:
        sandbox = Sandbox(self)
        for host in FOUR:
            sandbox.host(host, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"))
        result = self.apply(sandbox, FOUR)
        self.assertNotEqual(result.code, 0, result.log)
        owner = ""
        order: list[str] = []
        for line in result.log.splitlines():
            if line.startswith("::group::Host "):
                self.assertEqual(owner, "", result.log)
                owner = line.removeprefix("::group::Host ").split(":")[0]
                order.append(owner)
            elif line.startswith("::group::"):
                owner = "-"
            elif line == "::endgroup::":
                owner = ""
            elif line.startswith("::error::Host ") and owner not in ("", "-"):
                self.assertTrue(line.startswith(f"::error::Host {owner}, "), line)
        self.assertEqual(order, ["1", "2", "3", "4"])

    def test_the_time_limit_of_a_call_still_applies_to_every_host_and_both_of_its_runs(self) -> None:
        sandbox = Sandbox(self)
        for host in THREE:
            sandbox.host(host, 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, THREE, HOST_TIMEOUT_MINUTES="7")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(sandbox.timeouts(), ["7m"] * 6)

    def test_without_the_input_the_hosts_are_asked_in_turn_and_the_first_failure_stops_the_rest(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 20, summary_line("refused", 20, "apply", "@SHA@", 0, "rollback"))
        sandbox.host(HOST_TWO, 10, APPLIED, second=(0, UNCHANGED, ""))
        sandbox.host("deploy@host-three", 10, APPLIED, second=(0, UNCHANGED, ""))
        result = self.apply(sandbox, THREE, CONTINUE_PAST_FAILED_APPLY="false")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(host) for host in THREE], [1, 0, 0])
        self.assertEqual([table_row(result.summary, n)[4] for n in (1, 2, 3)], ["failed", "not-run", "not-run"], result.summary)

    def test_a_plan_job_that_does_not_run_to_its_end_turns_the_step_red_and_the_host_is_listed(self) -> None:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", BREAKING_SSH_STUB)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 0, CLEAN)
        sandbox.host("deploy@host-three", 0, CLEAN)
        result = sandbox.run(action_step("check"), check_env(HOSTS=hosts_text(THREE)))
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("::group::Host 2: failed", result.log)
        self.assertIn("::group::Host 1: done", result.log)
        self.assertIn("::group::Host 3: done", result.log)
        timing = (sandbox.temp / "ansible-plan-fanout" / "timing.md").read_text()
        self.assertEqual([table_row(timing, n)[4] for n in (1, 2, 3)], ["done", "failed", "done"], timing)
        self.assertIn("Not every host succeeded: 2.", timing)

    def test_the_plan_writes_a_time_for_each_host_that_the_job_summary_shows_after_the_plan(self) -> None:
        sandbox = Sandbox(self)
        sandbox.host(HOST_ONE, 0, CLEAN)
        sandbox.host(HOST_TWO, 11, WOULD_CHANGE, "--- before\n+++ after\n-a = 1\n+a = 2\n")
        self.assertEqual(sandbox.run(action_step("check"), check_env()).code, 0)
        self.assertEqual(sandbox.summary.read_text(), "")
        report = sandbox.run(action_step("report"), report_env())
        self.assertEqual(report.code, 0, report.log)
        shown = sandbox.run(action_step("timing"), {})
        self.assertEqual(shown.code, 0, shown.log)
        lines = sandbox.summary.read_text().splitlines()
        self.assertFalse(lines[0].startswith("### Check"), lines[0])
        self.assertTrue(any(line.startswith("### Check, host by host") for line in lines))
        self.assertEqual(table_row(sandbox.summary.read_text(), 2)[5], "ssh exit 11")


# The stand-in for ssh that writes when each call of a host begins and when it ends, in one file, and
# takes half a second over each call. A host asked after another has ended begins after that host's
# last "end" line; a host asked while another is running begins before it.
_EVENT_LOG = (
    'echo "begin $dest $n" >> "$STUB_DIR/events.log"\n'
    "sleep 0.5\n"
    'echo "end $dest $n" >> "$STUB_DIR/events.log"\n'
)
assert SSH_STUB.count('base="$STUB_DIR/$dest"\n') == 1
EVENT_SSH_STUB = SSH_STUB.replace('base="$STUB_DIR/$dest"\n', _EVENT_LOG + 'base="$STUB_DIR/$dest"\n', 1)

FIRST_HOP = "hop@Host-Three"
SECOND_HOP = "relay@HOST-TWO"
HOST_FOUR = "deploy@host-four"
# The hops come first in the list, so no wave is the list's own order. Host numbers: 1 the first hop, 2 the
# second hop, 3 and 4 neither.
HOP_HOSTS = [HOST_THREE, HOST_TWO, HOST_ONE, HOST_FOUR]
HOP_NAMES = re.compile(r"host-(one|two|three|four)|gateway|relay|hop@|deploy@", re.IGNORECASE)


def hop_values(**changes: str) -> dict[str, str]:
    values = {
        "HOSTS": hosts_text(HOP_HOSTS),
        "JUMP_HOST": FIRST_HOP,
        "JUMP_KEY": JUMP_KEY,
        "JUMP2_HOST": SECOND_HOP,
        "JUMP2_KEY": JUMP2_KEY,
        "JUMP2_HOSTS": f"{HOST_FOUR}\n",
        "CONTINUE_PAST_FAILED_APPLY": "true",
    }
    values.update(changes)
    return values


def events_of(sandbox: Sandbox) -> list[tuple[str, str]]:
    """The begin and end lines of every call, in the order they were written."""
    path = sandbox.stubs / "events.log"
    return [(words[0], words[1]) for words in (line.split(" ") for line in path.read_text().splitlines())]


def first_begin(events: list[tuple[str, str]], dest: str) -> int:
    return events.index(("begin", dest))


def last_end(events: list[tuple[str, str]], dest: str) -> int:
    return max(index for index, event in enumerate(events) if event == ("end", dest))


class HopWaveTests(unittest.TestCase):
    """With the hosts at once, a host that is a hop for others is applied after the hosts reached through it."""

    def sandbox(self, hosts: list[str], failing: tuple[str, ...] = ()) -> Sandbox:
        sandbox = Sandbox(self)
        sandbox.stub("ssh", EVENT_SSH_STUB)
        for host in hosts:
            if host in failing:
                sandbox.host(host, 30, summary_line("failed", 30, "apply", "@SHA@", 0, "playbook-failed"))
            else:
                sandbox.host(host, 10, APPLIED, second=(0, UNCHANGED, ""))
        return sandbox

    def apply(self, sandbox: Sandbox, **changes: str) -> Result:
        return sandbox.run(find_step_named("apply", "Apply on each host"), apply_env(**hop_values(**changes)), shared_actions_workspace(sandbox))

    def waves(self, result: Result, count: int) -> list[str]:
        return [table_row(result.summary, number)[6] for number in range(1, count + 1)]

    def test_the_first_hop_is_applied_last_and_the_second_hop_before_it_after_every_other_host_has_ended(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        events = events_of(sandbox)
        for other in (HOST_ONE, HOST_FOUR):
            self.assertGreater(first_begin(events, HOST_TWO), last_end(events, other), "the second hop began before a host of wave 1 had ended")
            self.assertGreater(first_begin(events, HOST_THREE), last_end(events, other), "the first hop began before a host of wave 1 had ended")
        self.assertGreater(first_begin(events, HOST_THREE), last_end(events, HOST_TWO), "the first hop began before the second hop had ended")
        self.assertEqual([sandbox.calls(host) for host in HOP_HOSTS], [2, 2, 2, 2])

    def test_the_hops_are_found_by_their_host_part_whatever_the_user_or_the_case(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.waves(result, 4), ["3", "2", "1", "1"], result.summary)

    def test_the_log_gives_each_wave_by_count_only_and_no_host_name(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        wave_lines = [line for line in result.log.splitlines() if re.match(r"wave \d: ", line)]
        self.assertEqual(wave_lines, ["wave 1: 2 hosts", "wave 2: 1 host", "wave 3: 1 host"])
        self.assertEqual(result.log.count(" has ended."), 3)
        self.assertIsNone(HOP_NAMES.search(result.log + result.summary), result.log)

    def test_the_table_shows_every_selected_host_with_its_wave_and_the_record_holds_it_too(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox)
        self.assertEqual(result.code, 0, result.log)
        self.assertIn("| Host | Started (UTC) | Ended (UTC) | Seconds | Result | Detail | Wave |", result.summary)
        record = json.loads((sandbox.temp / "ansible-apply-fanout" / "fanout.json").read_text())
        self.assertEqual({host["number"]: host["wave"] for host in record["hosts"]}, {1: 3, 2: 2, 3: 1, 4: 1})

    def test_a_failed_host_of_an_earlier_wave_does_not_stop_a_later_wave(self) -> None:
        cases = {
            "a host of wave 1": (HOST_ONE,),
            "the second hop": (HOST_TWO,),
            "every host but the first hop": (HOST_ONE, HOST_TWO, HOST_FOUR),
        }
        for name, failing in cases.items():
            with self.subTest(name):
                sandbox = self.sandbox(HOP_HOSTS, failing)
                result = self.apply(sandbox)
                self.assertNotEqual(result.code, 0, result.log)
                self.assertEqual(sandbox.calls(HOST_THREE), 2, result.log)
                self.assertEqual(sandbox.calls(HOST_TWO), 1 if HOST_TWO in failing else 2, result.log)
                self.assertEqual(self.waves(result, 4), ["3", "2", "1", "1"], result.summary)
                events = events_of(sandbox)
                self.assertGreater(first_begin(events, HOST_THREE), last_end(events, HOST_TWO), "the first hop began before the second hop had ended")
                self.assertIn("Host 1: applied, then a second run that changed nothing.", result.summary)
                self.assertIn(f"{len(failing)} host(s) failed their apply", result.log)

    def test_with_no_hop_configured_there_is_one_wave_as_before(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox, JUMP_HOST="", JUMP_KEY="", JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertEqual(result.code, 0, result.log)
        wave_lines = [line for line in result.log.splitlines() if re.match(r"wave \d: ", line)]
        self.assertEqual(wave_lines, ["wave 1: 4 hosts"])
        self.assertEqual(result.log.count(" has ended."), 1)
        self.assertEqual(self.waves(result, 4), ["1", "1", "1", "1"], result.summary)

    def test_a_hop_that_was_not_planned_is_not_applied_and_the_others_stay_in_wave_one(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox, APPLY_HOSTS="3 4")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(host) for host in HOP_HOSTS], [0, 0, 2, 2])
        self.assertEqual([table_row(result.summary, number)[6] for number in (3, 4)], ["1", "1"])
        self.assertIn("Host 1: skipped, its plan failed.", result.summary)

    def test_the_second_hop_alone_is_a_second_wave(self) -> None:
        hosts = [HOST_TWO, HOST_ONE, HOST_FOUR]
        sandbox = self.sandbox(hosts)
        result = self.apply(sandbox, HOSTS=hosts_text(hosts), JUMP_HOST="hop@gateway.example")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.waves(result, 3), ["2", "1", "1"], result.summary)
        events = events_of(sandbox)
        for other in (HOST_ONE, HOST_FOUR):
            self.assertGreater(first_begin(events, HOST_TWO), last_end(events, other), "the second hop began before a host of wave 1 had ended")
        self.assertIn("wave 2: 1 host", result.log)
        self.assertNotIn("wave 3", result.log)

    def test_the_first_hop_alone_is_a_second_wave_of_its_own(self) -> None:
        hosts = [HOST_THREE, HOST_ONE]
        sandbox = self.sandbox(hosts)
        result = self.apply(sandbox, HOSTS=hosts_text(hosts), JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(self.waves(result, 2), ["3", "1"], result.summary)
        events = events_of(sandbox)
        self.assertGreater(first_begin(events, HOST_THREE), last_end(events, HOST_ONE), "the first hop began before a host of wave 1 had ended")

    def test_a_selected_host_that_cannot_be_compared_with_a_hop_refuses_before_any_host_or_key(self) -> None:
        hosts = [HOST_ONE, "deploy@bad host"]
        sandbox = self.sandbox(hosts)
        result = self.apply(sandbox, HOSTS=hosts_text(hosts), JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertNotEqual(result.code, 0, result.log)
        self.assertIn("Host 2 is not of the form user@host, so it cannot be compared with the hops.", result.log)
        self.assertIn("The hosts could not be put in waves.", result.log)
        self.assertEqual(sandbox.ssh_log(), [])
        self.assertFalse((sandbox.temp / "ansible-apply" / "id.pub").exists())
        self.assertFalse((sandbox.stubs / "agent").exists(), "the agent was stopped, so its keys are gone")
        self.assertNotIn("bad host", result.log + result.summary)

    def test_a_host_that_is_not_selected_is_not_compared(self) -> None:
        hosts = [HOST_ONE, "deploy@bad host"]
        sandbox = self.sandbox(hosts)
        result = self.apply(sandbox, HOSTS=hosts_text(hosts), APPLY_HOSTS="1", JUMP2_HOST="", JUMP2_KEY="", JUMP2_HOSTS="")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual([sandbox.calls(host) for host in hosts], [2, 0])

    def test_without_the_input_the_table_and_the_record_have_no_wave_column_though_the_hops_are_still_last(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="false")
        self.assertEqual(result.code, 0, result.log)
        self.assertEqual(len(table_row(result.summary, 1)), 6)
        self.assertNotIn("Wave", result.summary)
        self.assertTrue((sandbox.temp / "ansible-apply-fanout" / "waves.txt").exists())
        self.assertNotIn("wave", (sandbox.temp / "ansible-apply-fanout" / "fanout.json").read_text())

    def test_one_at_a_time_applies_the_hops_last_second_hop_then_first_hop_and_every_other_host_in_its_order(self) -> None:
        sandbox = self.sandbox(HOP_HOSTS)
        result = self.apply(sandbox, CONTINUE_PAST_FAILED_APPLY="false")
        self.assertEqual(result.code, 0, result.log)
        order = [dest for kind, dest in events_of(sandbox) if kind == "begin"]
        self.assertEqual(order, [HOST_ONE, HOST_ONE, HOST_FOUR, HOST_FOUR, HOST_TWO, HOST_TWO, HOST_THREE, HOST_THREE])
        self.assertEqual([sandbox.calls(host) for host in HOP_HOSTS], [2, 2, 2, 2])


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-snapshot"]:
        SNAPSHOT.write_text(snapshot_text())
    else:
        unittest.main()
