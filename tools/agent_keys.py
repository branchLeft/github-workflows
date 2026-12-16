"""Load SSH private keys into a job's agent without writing them to disk.

Each key is read from a named environment variable, passed to ``ssh-add -``
on standard input, and only its PUBLIC line (from ``ssh-add -L``) is written
to ``<name>.pub`` in the given directory. The agent's socket and pid go to
``$GITHUB_ENV`` so later steps of the job use the agent. Nothing secret is
printed: key lines are emitted only as ``::add-mask::`` commands.

Usage::

    agent_keys.py start --dir DIR --key NAME=ENVVAR [--key ...]
    agent_keys.py stop --dir DIR
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

AGENT_LINE = re.compile(r"^(SSH_AUTH_SOCK|SSH_AGENT_PID)=([^;\s]+);", re.MULTILINE)
NAME = re.compile(r"^[a-z][a-z0-9_.]{0,31}$")


class HelperError(Exception):
    """A refusal whose message names no key value."""


def parse_key_spec(spec: str) -> tuple[str, str]:
    name, sep, env_name = spec.partition("=")
    if not sep or not NAME.match(name) or not env_name.isidentifier():
        raise HelperError(f"A key spec must be NAME=ENVVAR, not {spec.split('=', 1)[0]!r}.")
    return name, env_name


def public_lines(run_output: str) -> set[str]:
    return {line for line in run_output.splitlines() if line.strip()}


def agent_list() -> set[str]:
    done = subprocess.run(["ssh-add", "-L"], capture_output=True, text=True, check=False)
    # Exit 1 means the agent holds no identities yet; any other failure is an error.
    if done.returncode == 1:
        return set()
    if done.returncode != 0:
        raise HelperError("The agent could not list its keys.")
    return public_lines(done.stdout)


def start_agent(github_env: Path | None) -> None:
    done = subprocess.run(["ssh-agent", "-s"], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise HelperError("The agent could not be started.")
    found = dict(AGENT_LINE.findall(done.stdout))
    if "SSH_AUTH_SOCK" not in found or "SSH_AGENT_PID" not in found:
        raise HelperError("The agent did not report its socket and pid.")
    if github_env is not None:
        with github_env.open("a", encoding="utf-8") as handle:
            handle.write(f"SSH_AUTH_SOCK={found['SSH_AUTH_SOCK']}\n")
            handle.write(f"SSH_AGENT_PID={found['SSH_AGENT_PID']}\n")
    # Also visible to this process, so the loads below use this agent.
    os.environ["SSH_AUTH_SOCK"] = found["SSH_AUTH_SOCK"]
    os.environ["SSH_AGENT_PID"] = found["SSH_AGENT_PID"]


def load_key(directory: Path, name: str, key_text: str) -> None:
    before = agent_list()
    # Each key line is masked before anything else can print it.
    for line in key_text.replace("\r", "").splitlines():
        if len(line) >= 16 and not line.startswith("-----"):
            print(f"::add-mask::{line}")
    done = subprocess.run(
        ["ssh-add", "-"],
        input=(key_text.replace("\r", "").strip() + "\n").encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        raise HelperError(f"The key {name} could not be loaded into the agent.")
    added = agent_list() - before
    if len(added) != 1:
        raise HelperError(f"The key {name} did not add exactly one identity to the agent.")
    (directory / f"{name}.pub").write_text(next(iter(added)) + "\n", encoding="utf-8")


def cmd_start(directory: Path, keys: Sequence[tuple[str, str]], github_env: Path | None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    start_agent(github_env)
    for name, env_name in keys:
        value = os.environ.get(env_name, "")
        if value == "":
            continue
        load_key(directory, name, value)


def cmd_stop(directory: Path) -> None:
    pid = os.environ.get("SSH_AGENT_PID", "")
    if pid.isdigit():
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    for path in directory.glob("*.pub"):
        path.unlink()


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="agent_keys.py")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("--dir", type=Path, required=True)
    start.add_argument("--key", action="append", default=[])
    stop = sub.add_parser("stop")
    stop.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(list(argv))
    try:
        if args.command == "start":
            keys = [parse_key_spec(spec) for spec in args.key]
            github_env = os.environ.get("GITHUB_ENV")
            cmd_start(args.dir, keys, Path(github_env) if github_env else None)
        else:
            cmd_stop(args.dir)
    except HelperError as error:
        print(f"::error::{error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
