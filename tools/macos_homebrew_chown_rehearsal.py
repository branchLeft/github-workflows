#!/usr/bin/env python3
"""Throwaway rehearsal: is `sudo chown -hR administrator:admin /opt/homebrew` safe and reversible? (DO NOT MERGE)

Runs only on a one-use GitHub-hosted macOS runner, which has passwordless sudo and nothing secret on it.
Every account name here is invented. The only secret-shaped value is a random throwaway password made at
run time for sysadminctl: it is never printed, never written to disk, and is scrubbed from any output.
One invocation runs one named step: ``macos_homebrew_chown_rehearsal.py <step>``. Each step prints exactly
one ``RESULT <name>: PASS|FAIL <detail>`` line and exits 1 on FAIL. Chown timings print as ``TIMING``.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ADMIN_USER = "administrator"
ADMIN_GROUP = "admin"
STAFF_USER = "staff-agent"
BREW_PREFIX = "/opt/homebrew"
BREW = f"{BREW_PREFIX}/bin/brew"
FOLDERS = (BREW_PREFIX, f"{BREW_PREFIX}/bin", f"{BREW_PREFIX}/Cellar")
BREW_ENV = ("HOMEBREW_NO_AUTO_UPDATE=1", "HOMEBREW_NO_ANALYTICS=1")
STAT_FORMAT = "%Su:%Sg %Sp"
STATE_DIR = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / "hb-chown-rehearsal"
SNAPSHOT_FILE = STATE_DIR / "snapshot.txt"
SENTINEL_LINK = Path(BREW_PREFIX) / "bin" / "hb-chown-sentinel"
SENTINEL_TARGET = STATE_DIR / "outside-target.txt"


class RehearsalError(Exception):
    """A stat could not be read, or a snapshot file is not one this script wrote."""


@dataclass(frozen=True)
class Stat:
    """Owner, group and symbolic mode of one path, as `stat -f '%Su:%Sg %Sp'` prints them."""

    owner: str
    group: str
    mode: str

    def show(self) -> str:
        return f"{self.owner}:{self.group} {self.mode}"


@dataclass(frozen=True)
class Snapshot:
    """What the runner looked like before the chown: the three folders, brew, and a symlink sentinel."""

    folders: dict[str, Stat]
    brew_version: str
    sentinel_link: str
    sentinel_link_stat: Stat
    sentinel_target: str
    sentinel_target_stat: Stat

    def original_owner(self) -> str:
        return self.folders[BREW_PREFIX].owner

    def original_group(self) -> str:
        return self.folders[BREW_PREFIX].group


@dataclass(frozen=True)
class Outcome:
    name: str
    problems: list[str]
    detail: str

    def line(self) -> str:
        if self.problems:
            return f"RESULT {self.name}: FAIL " + "; ".join(self.problems)
        return f"RESULT {self.name}: PASS {self.detail}"


def parse_stat_line(line: str) -> Stat:
    """Parse one line of `stat -f '%Su:%Sg %Sp'`, for example 'runner:admin drwxr-xr-x'.

    Raises:
        RehearsalError: the line does not have the owner:group and mode fields.
    """
    fields = line.split()
    if len(fields) != 2 or ":" not in fields[0]:
        msg = f"not a stat line: {line!r}"
        raise RehearsalError(msg)
    owner, group = fields[0].split(":", 1)
    return Stat(owner=owner, group=group, mode=fields[1])


def render_snapshot(snap: Snapshot) -> str:
    rows = [f"brew\t{snap.brew_version}"]
    for path in FOLDERS:
        s = snap.folders[path]
        rows.append(f"folder\t{path}\t{s.owner}\t{s.group}\t{s.mode}")
    link = snap.sentinel_link_stat
    rows.append(f"link\t{snap.sentinel_link}\t{link.owner}\t{link.group}\t{link.mode}")
    tgt = snap.sentinel_target_stat
    rows.append(f"target\t{snap.sentinel_target}\t{tgt.owner}\t{tgt.group}\t{tgt.mode}")
    return "\n".join(rows) + "\n"


def parse_snapshot(text: str) -> Snapshot:
    """Read back what render_snapshot wrote. A missing or unknown row is an error, not a guess.

    Raises:
        RehearsalError: a row is unknown or malformed, or a required row is missing.
    """
    brew_version = ""
    folders: dict[str, Stat] = {}
    link_path = ""
    link_stat: Stat | None = None
    target_path = ""
    target_stat: Stat | None = None
    for row in text.splitlines():
        cols = row.split("\t")
        tag = cols[0]
        if tag == "brew" and len(cols) == 2:
            brew_version = cols[1]
        elif tag == "folder" and len(cols) == 5:
            folders[cols[1]] = Stat(owner=cols[2], group=cols[3], mode=cols[4])
        elif tag == "link" and len(cols) == 5:
            link_path = cols[1]
            link_stat = Stat(owner=cols[2], group=cols[3], mode=cols[4])
        elif tag == "target" and len(cols) == 5:
            target_path = cols[1]
            target_stat = Stat(owner=cols[2], group=cols[3], mode=cols[4])
        else:
            msg = f"unknown snapshot row: {row!r}"
            raise RehearsalError(msg)
    missing = [p for p in FOLDERS if p not in folders]
    if missing or link_stat is None or target_stat is None or not brew_version:
        msg = f"snapshot incomplete: missing folders {missing}"
        raise RehearsalError(msg)
    return Snapshot(
        folders=folders,
        brew_version=brew_version,
        sentinel_link=link_path,
        sentinel_link_stat=link_stat,
        sentinel_target=target_path,
        sentinel_target_stat=target_stat,
    )


def expected_after_chown(before: Snapshot) -> dict[str, Stat]:
    """The folders must now be owned by the new owner's group, with every mode unchanged."""
    return {p: Stat(ADMIN_USER, ADMIN_GROUP, s.mode) for p, s in before.folders.items()}


def diff_stats(expected: dict[str, Stat], actual: dict[str, Stat]) -> list[str]:
    problems: list[str] = []
    for path, want in expected.items():
        got = actual.get(path)
        if got != want:
            shown = got.show() if got is not None else "not read"
            problems.append(f"{path} is {shown}, expected {want.show()}")
    return problems


def is_outside(path: str, prefix: str) -> bool:
    return not (path == prefix or path.startswith(prefix + "/"))


def scrub(text: str, secret: str) -> str:
    return text.replace(secret, "<redacted>") if secret else text


def run(argv: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    # argv is a fixed list built in this file from constants; no shell is involved.
    return subprocess.run(argv, capture_output=True, text=True, check=False, cwd=cwd)  # noqa: S603


def as_user(user: str, argv: list[str], brew_env: bool = False) -> subprocess.CompletedProcess[str]:
    """Run argv as another local account. From / so a home folder that user cannot read is no problem."""
    env_prefix = ["env", *BREW_ENV] if brew_env else []
    return run(["sudo", "-n", "-H", "-u", user, *env_prefix, *argv], cwd="/")


def tail(text: str, limit: int = 300) -> str:
    return text.strip()[-limit:]


def stat_path(path: str) -> Stat:
    """Owner, group and mode of path, read with stat -f.

    Raises:
        RehearsalError: stat exited non-zero for path.
    """
    out = run(["stat", "-f", STAT_FORMAT, path])
    if out.returncode != 0:
        msg = f"stat failed for {path}: {tail(out.stderr)}"
        raise RehearsalError(msg)
    return parse_stat_line(out.stdout)


def read_snapshot() -> Snapshot:
    """The snapshot the snapshot step wrote.

    Raises:
        RehearsalError: there is no snapshot file, so the snapshot step did not run.
    """
    if not SNAPSHOT_FILE.exists():
        msg = f"no snapshot at {SNAPSHOT_FILE}; the snapshot step did not run"
        raise RehearsalError(msg)
    return parse_snapshot(SNAPSHOT_FILE.read_text(encoding="utf-8"))


def timed(label: str, argv: list[str]) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    result = run(argv)
    elapsed = time.monotonic() - start
    print(f"TIMING {label} elapsed_seconds={elapsed:.1f} exit={result.returncode}", flush=True)
    return result, elapsed


def step_snapshot() -> Outcome:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    folders = {p: stat_path(p) for p in FOLDERS}
    version = run([BREW, "--version"], cwd="/")
    if version.returncode != 0:
        return Outcome("snapshot", [f"brew --version exited {version.returncode}"], "")
    brew_version = version.stdout.strip().splitlines()[0]
    # A sentinel proves what chown -h does: the link inside /opt/homebrew changes owner,
    # and the file it points to, outside the tree, must not change owner at all.
    SENTINEL_TARGET.write_text("sentinel, outside /opt/homebrew\n", encoding="utf-8")
    if SENTINEL_LINK.is_symlink():
        SENTINEL_LINK.unlink()
    os.symlink(SENTINEL_TARGET, SENTINEL_LINK)
    snap = Snapshot(
        folders=folders,
        brew_version=brew_version,
        sentinel_link=str(SENTINEL_LINK),
        sentinel_link_stat=stat_path(str(SENTINEL_LINK)),
        sentinel_target=str(SENTINEL_TARGET),
        sentinel_target_stat=stat_path(str(SENTINEL_TARGET)),
    )
    SNAPSHOT_FILE.write_text(render_snapshot(snap), encoding="utf-8")
    shown = "; ".join(f"{p} {folders[p].show()}" for p in FOLDERS)
    return Outcome("snapshot", [], f"{shown}; {brew_version}; sentinel link owner {snap.sentinel_link_stat.owner}")


def create_user(name: str, admin: bool) -> str | None:
    """Create a local account with a random throwaway password. Returns an error text, or None on success."""
    secret = secrets.token_urlsafe(24)
    argv = ["sudo", "/usr/sbin/sysadminctl", "-addUser", name, "-password", secret]
    if admin:
        argv.append("-admin")
    out = run(argv, cwd="/")
    if out.returncode != 0:
        text = scrub(out.stdout + out.stderr, secret)
        return f"sysadminctl could not create {name} (exit {out.returncode}): {tail(text)}"
    return None


def groups_of(user: str) -> list[str] | None:
    out = run(["id", "-Gn", user], cwd="/")
    if out.returncode != 0:
        return None
    return out.stdout.split()


def step_accounts() -> Outcome:
    problems: list[str] = []
    for name in (ADMIN_USER, STAFF_USER):
        if groups_of(name) is not None:
            problems.append(f"account {name} already exists on this runner")
    if not problems:
        for name, admin in ((ADMIN_USER, True), (STAFF_USER, False)):
            error = create_user(name, admin)
            if error is not None:
                problems.append(error)
    admin_groups = groups_of(ADMIN_USER) or []
    staff_groups = groups_of(STAFF_USER)
    if staff_groups is None:
        problems.append(f"id could not read {STAFF_USER}")
    if ADMIN_GROUP not in admin_groups:
        problems.append(f"{ADMIN_USER} is not in the {ADMIN_GROUP} group")
    if staff_groups is not None and ADMIN_GROUP in staff_groups:
        problems.append(f"{STAFF_USER} is in the {ADMIN_GROUP} group")
    return Outcome(
        "accounts",
        problems,
        f"{ADMIN_USER} in {ADMIN_GROUP}; {STAFF_USER} not in {ADMIN_GROUP}",
    )


def step_chown() -> Outcome:
    snap = read_snapshot()
    result, elapsed = timed(
        "chown",
        ["sudo", "/usr/sbin/chown", "-hR", f"{ADMIN_USER}:{ADMIN_GROUP}", BREW_PREFIX],
    )
    if result.returncode != 0:
        return Outcome("chown", [f"chown exited {result.returncode}: {tail(result.stderr)}"], "")
    after = {p: stat_path(p) for p in FOLDERS}
    problems = diff_stats(expected_after_chown(snap), after)
    link_now = stat_path(snap.sentinel_link)
    if link_now.owner != ADMIN_USER:
        problems.append(f"sentinel link is {link_now.show()}, expected owner {ADMIN_USER} (chown -h should reach it)")
    target_now = stat_path(snap.sentinel_target)
    if target_now != snap.sentinel_target_stat:
        problems.append(
            f"sentinel target outside the tree changed from {snap.sentinel_target_stat.show()} "
            f"to {target_now.show()}"
        )
    shown = "; ".join(f"{p} {after[p].show()}" for p in FOLDERS)
    return Outcome("chown", problems, f"in {elapsed:.1f}s; {shown}; target unchanged")


def step_brew_as_new_owner() -> Outcome:
    problems: list[str] = []
    version = as_user(ADMIN_USER, [BREW, "--version"], brew_env=True)
    if version.returncode != 0:
        problems.append(f"brew --version as {ADMIN_USER} exited {version.returncode}: {tail(version.stderr)}")
    install = as_user(ADMIN_USER, [BREW, "install", "tree"], brew_env=True)
    if install.returncode != 0:
        problems.append(f"brew install tree exited {install.returncode}: {tail(install.stderr)}")
    if not Path(f"{BREW_PREFIX}/bin/jq").exists():
        jq = as_user(ADMIN_USER, [BREW, "install", "jq"], brew_env=True)
        if jq.returncode != 0:
            problems.append(f"brew install jq exited {jq.returncode}: {tail(jq.stderr)}")
    tree_v = as_user(ADMIN_USER, [f"{BREW_PREFIX}/bin/tree", "--version"])
    if tree_v.returncode != 0:
        problems.append(f"tree --version exited {tree_v.returncode}")
    cellar = stat_path(f"{BREW_PREFIX}/Cellar/tree")
    if cellar.owner != ADMIN_USER:
        problems.append(f"Cellar/tree is owned by {cellar.owner}, expected {ADMIN_USER}")
    first_line = version.stdout.strip().splitlines()[0] if version.stdout.strip() else "no output"
    detail = f"{first_line}; tree installed as {ADMIN_USER}"
    return Outcome("brew-as-new-owner", problems, detail)


def step_non_admin_runs_tool() -> Outcome:
    problems: list[str] = []
    jq = as_user(STAFF_USER, [f"{BREW_PREFIX}/bin/jq", "--version"])
    if jq.returncode != 0:
        problems.append(f"jq --version as {STAFF_USER} exited {jq.returncode}: {tail(jq.stderr)}")
    tree = as_user(STAFF_USER, [f"{BREW_PREFIX}/bin/tree", "--version"])
    if tree.returncode != 0:
        problems.append(f"tree --version as {STAFF_USER} exited {tree.returncode}: {tail(tree.stderr)}")
    probe = f"{BREW_PREFIX}/bin/hb-chown-probe"
    write = as_user(STAFF_USER, ["touch", probe])
    if write.returncode == 0 or Path(probe).exists():
        problems.append(f"{STAFF_USER} could write into {BREW_PREFIX}/bin")
    return Outcome(
        "non-admin-runs-tool",
        problems,
        f"jq {jq.stdout.strip()}; tree {tree.stdout.strip()}; touch into bin refused",
    )


def step_undo() -> Outcome:
    try:
        snap = read_snapshot()
    except RehearsalError as err:
        return Outcome("undo", [str(err)], "")
    owner = f"{snap.original_owner()}:{snap.original_group()}"
    result, elapsed = timed("undo", ["sudo", "/usr/sbin/chown", "-hR", owner, BREW_PREFIX])
    if result.returncode != 0:
        return Outcome("undo", [f"undo chown exited {result.returncode}: {tail(result.stderr)}"], "")
    after = {p: stat_path(p) for p in FOLDERS}
    problems = diff_stats(snap.folders, after)
    link_now = stat_path(snap.sentinel_link)
    if link_now.owner != snap.sentinel_link_stat.owner:
        problems.append(f"sentinel link owner is {link_now.owner}, expected {snap.sentinel_link_stat.owner}")
    target_now = stat_path(snap.sentinel_target)
    if target_now != snap.sentinel_target_stat:
        problems.append("sentinel target outside the tree changed during undo")
    return Outcome("undo", problems, f"back to {owner} in {elapsed:.1f}s; folders match snapshot")


STEPS: dict[str, Callable[[], Outcome]] = {
    "snapshot": step_snapshot,
    "accounts": step_accounts,
    "chown": step_chown,
    "brew-as-new-owner": step_brew_as_new_owner,
    "non-admin-runs-tool": step_non_admin_runs_tool,
    "undo": step_undo,
}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in STEPS:
        print(f"usage: {Path(argv[0]).name} <{'|'.join(STEPS)}>", file=sys.stderr)
        return 2
    name = argv[1]
    try:
        outcome = STEPS[name]()
    except RehearsalError as err:
        outcome = Outcome(name, [str(err)], "")
    print(outcome.line(), flush=True)
    return 1 if outcome.problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
