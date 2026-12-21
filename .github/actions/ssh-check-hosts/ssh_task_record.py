"""Keep the task each host failed its plan on, and flag the host that fails on it again.

The plan step of the ssh-check-hosts action calls `host` for each failed host and `summary` once.
The plan job calls `previous` before the action, and the apply job calls `skipped` for each host
whose plan failed. A record holds host labels and task names only. Every problem with an earlier
record, a missing one included, gives "no repeat flag" and never a failure.

`previous` reads the record of the latest earlier run of the same workflow on the default branch,
whatever started it: a push, a schedule or a manual run. A run on any other branch is never read.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import sys
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path

VERSION = 1
MEMBER = "record.json"
TASK_LIMIT = 120
NOTE_LIMIT = 200
RECORD_LIMIT = 65536
CANDIDATE_RUNS = 10
# The events whose runs have a plan to compare, and the branch they are read from. The list of runs is
# asked for by branch alone, so a run of another kind is passed over here, in the code.
ACCEPTED_EVENTS = ("push", "schedule", "workflow_dispatch")
DEFAULT_BRANCH = "main"
GH_TIMEOUT_SECONDS = 60
REPEAT_NOTE = "repeat: the previous run failed on this task too"
LABEL = re.compile(r"^host [1-9][0-9]{0,3}$")
NUMBER = re.compile(r"^[1-9][0-9]{0,3}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
ID = re.compile(r"^[0-9]{1,18}$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+|\b[0-9]{1,3}(?:\.[0-9]{1,3}){3}\b")
UNSAFE = re.compile(r"[^A-Za-z0-9 _./:;,()=-]")

Hosts = dict[str, str]
Gh = Callable[[Sequence[str]], bytes]


class GhError(Exception):
    """The gh command failed or answered nothing usable."""


def run_gh(args: Sequence[str]) -> bytes:
    """Run gh with these arguments and return what it printed.

    Raises:
        GhError: gh could not be run, timed out or exited non-zero.
    """
    try:
        # No shell, and gh is the runner's own: the callers build every argument.
        done = subprocess.run(["gh", *args], capture_output=True, check=True, timeout=GH_TIMEOUT_SECONDS)  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError) as error:
        raise GhError("gh failed") from error  # noqa: TRY003
    return done.stdout


def clean(text: str, hide: Sequence[str], limit: int) -> str:
    """The text with each hidden name and each address replaced, then only safe characters, cut to limit."""
    for name in sorted({h for h in hide if h}, key=len, reverse=True):
        text = re.sub(re.escape(name), "a host name", text, flags=re.IGNORECASE)
    text = ADDRESS.sub("a host name", text)
    return UNSAFE.sub("?", text).strip()[:limit].strip()


def parse_record(data: bytes) -> Hosts | None:
    """The hosts of a record, or None when it is not exactly a record this module wrote."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("version") != VERSION or set(doc) != {"version", "hosts"}:
        return None
    hosts = doc["hosts"]
    if not isinstance(hosts, dict):
        return None
    for label, task in hosts.items():
        if not isinstance(label, str) or not LABEL.match(label):
            return None
        if not isinstance(task, str) or not task or len(task) > TASK_LIMIT or UNSAFE.search(task):
            return None
    return dict(hosts)


def read_record(path: str) -> Hosts:
    """The hosts of the record at path; empty when path is empty, missing or unreadable."""
    if not path:
        return {}
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {}
    if len(data) > RECORD_LIMIT:
        return {}
    return parse_record(data) or {}


def write_record(path: str, hosts: Hosts) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    scratch = target.with_name(target.name + ".tmp")
    scratch.write_text(json.dumps({"version": VERSION, "hosts": hosts}, sort_keys=True, separators=(",", ":")) + "\n")
    scratch.replace(target)


def render(task: str, repeat: bool) -> str:
    return f"task {task} ({REPEAT_NOTE})" if repeat else f"task {task}"


def host_label(number: str) -> str | None:
    return f"host {number}" if NUMBER.match(number) else None


def is_repeat(previous: Hosts, label: str, task: str) -> bool:
    return previous.get(label) == task


def find_previous(gh: Gh, repo: str, run_id: str, name: str, branch: str = DEFAULT_BRANCH) -> tuple[str, Hosts]:
    """The run id and hosts of the latest earlier run's record of this workflow, or ("", {}).

    Only runs of the default branch count: the current run must be on it, the list of runs is asked for
    by that branch with no filter on the event, and each listed run is held to the branch and to one of
    ACCEPTED_EVENTS before its record is looked at.
    """
    if not (REPO.match(repo) and ID.match(run_id) and NAME.match(name) and BRANCH.match(branch)):
        return "", {}
    try:
        current = json.loads(gh(["api", f"repos/{repo}/actions/runs/{run_id}"]))
        workflow_id, event, head_branch = str(current["workflow_id"]), str(current["event"]), str(current["head_branch"])
        if not (ID.match(workflow_id) and event in ACCEPTED_EVENTS and head_branch == branch):
            return "", {}
        listing = json.loads(gh(["api", "-X", "GET", f"repos/{repo}/actions/workflows/{workflow_id}/runs",
                                 "-f", f"branch={branch}", "-f", "per_page=30"]))
        earlier = sorted((int(r["id"]) for r in listing["workflow_runs"]
                          if int(r["id"]) < int(run_id) and r.get("head_branch") == branch and r.get("event") in ACCEPTED_EVENTS),
                         reverse=True)
        for candidate in earlier[:CANDIDATE_RUNS]:
            found = json.loads(gh(["api", "-X", "GET", f"repos/{repo}/actions/runs/{candidate}/artifacts",
                                   "-f", f"name={name}", "-f", "per_page=10"]))
            live = sorted((int(a["id"]) for a in found["artifacts"] if a["name"] == name and a["expired"] is False), reverse=True)
            if not live:
                continue
            archive = zipfile.ZipFile(io.BytesIO(gh(["api", f"repos/{repo}/actions/artifacts/{live[0]}/zip"])))
            if archive.getinfo(MEMBER).file_size > RECORD_LIMIT:
                return "", {}
            hosts = parse_record(archive.read(MEMBER))
            return (str(candidate), hosts) if hosts is not None else ("", {})
    except (GhError, ValueError, KeyError, TypeError, zipfile.BadZipFile, OSError):
        return "", {}
    return "", {}


def command_previous(args: argparse.Namespace, gh: Gh) -> int:
    run, hosts = find_previous(gh, args.repo, args.run_id, args.name, args.branch)
    if run:
        write_record(args.out, hosts)
        print(f"Read the task record of run {run}: {len(hosts)} failed host(s).")
    else:
        print("No usable task record of an earlier run, so no host is flagged as a repeat.")
    return 0


def command_host(args: argparse.Namespace) -> int:
    label = host_label(args.host)
    task = clean(args.task, args.hide, TASK_LIMIT)
    if label is None or not task:
        return 0
    current = read_record(args.record)
    current[label] = task
    write_record(args.record, current)
    print(render(task, is_repeat(read_record(args.previous), label, task)))
    return 0


def command_summary(args: argparse.Namespace) -> int:
    previous = read_record(args.previous)
    out = {label.removeprefix("host "): render(task, is_repeat(previous, label, task))
           for label, task in sorted(read_record(args.record).items(), key=lambda item: int(item[0].removeprefix("host ")))}
    print(json.dumps(out, separators=(",", ":")))
    return 0


def command_skipped(args: argparse.Namespace) -> int:
    try:
        tasks = json.loads(args.tasks)
    except ValueError:
        return 0
    note = tasks.get(args.host) if isinstance(tasks, dict) else None
    if isinstance(note, str) and NUMBER.match(args.host):
        text = clean(note, args.hide, NOTE_LIMIT)
        if text:
            print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    previous = commands.add_parser("previous", help="read the latest earlier record of the workflow")
    for option in ("repo", "run-id", "name", "out"):
        previous.add_argument(f"--{option}", required=True)
    previous.add_argument("--branch", default=DEFAULT_BRANCH, help="the default branch of the repository")
    host = commands.add_parser("host", help="record a failed host's task and print its note")
    host.add_argument("--previous", default="")
    host.add_argument("--record", required=True)
    host.add_argument("--host", required=True)
    host.add_argument("--task", required=True)
    host.add_argument("--hide", action="append", default=[])
    summary = commands.add_parser("summary", help="print the note of each recorded host as one JSON object")
    summary.add_argument("--previous", default="")
    summary.add_argument("--record", required=True)
    skipped = commands.add_parser("skipped", help="print the note of one host from the plan's JSON object")
    skipped.add_argument("--tasks", required=True)
    skipped.add_argument("--host", required=True)
    skipped.add_argument("--hide", action="append", default=[])
    return parser


def main(argv: Sequence[str] | None = None, gh: Gh = run_gh) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "previous":
        return command_previous(args, gh)
    if args.command == "host":
        return command_host(args)
    if args.command == "summary":
        return command_summary(args)
    return command_skipped(args)


if __name__ == "__main__":
    sys.exit(main())
