"""Name the Ansible tasks a host's check-mode output reports as changed, from the public source.

See changed_tasks.comments.md, block 1.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple, Protocol

from host_output_scan import CONTROL, NAME_LIMIT, UNSAFE_NAME, detect, segments, split_lines
from ssh_task_record import REPO, Gh, GhError, run_gh

USAGE_ERROR = 2
MAX_ROWS = 10
MAX_CANDIDATES = 3
MAX_ROLES_READ = 5
MAX_FILES_PER_ROLE = 40
MAX_FILE_BYTES = 300_000
BUDGET_SECONDS = 120.0
MIN_FIXED_TEXT = 6
HEADER_SEPARATOR = " : "

SHA = re.compile(r"^[0-9a-f]{40}$")
LABEL = re.compile(r"^host [1-9][0-9]{0,3}$")
ROLES_DIR = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
ROLE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
TASK_FILE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\.ya?ml$")
CHANGED = re.compile(r"changed: \[[^\]]*\]")
TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
DASH_KEY = re.compile(r"^(\s*-\s+)([A-Za-z_][A-Za-z0-9_.]*):(?:\s+(.*))?$")
BARE_NAME = re.compile(r"^(\s*)name:(?:\s+(.*))?$")
# A line is written only from these characters. Brackets are kept to frame a task name.
UNSAFE_LINE = re.compile(r"[^A-Za-z0-9 _./:;,()=\[\]-]")


class SourceError(Exception):
    """The repository's own text could not be read, or not within the limits."""


class SourceTask(NamedTuple):
    """One task name as written in a role's source, and where."""

    path: str
    line: int
    name: str


class Changed(NamedTuple):
    """The changed results that fell under one TASK header, whose text is "" for none."""

    header: str
    results: int


class Source(Protocol):
    """The public source of the roles: what the roles are called, and the task names of one."""

    def role_names(self) -> frozenset[str]: ...

    def role_tasks(self, role: str) -> list[SourceTask]: ...


def scalar(value: str) -> str | None:
    """The text of a YAML scalar written on one line, or None when it is not a plain or quoted one."""
    value = value.strip()
    if not value or value[0] in ">|&*!%@`[{#":
        return None
    if value[0] in "\"'":
        quote = value[0]
        text = ""
        index = 1
        while index < len(value):
            char = value[index]
            if quote == '"' and char == "\\" and index + 1 < len(value):
                text += value[index + 1]
                index += 2
                continue
            if char == quote:
                if quote == "'" and value[index + 1 : index + 2] == "'":
                    text += "'"
                    index += 2
                    continue
                rest = value[index + 1 :].strip()
                return (text or None) if rest == "" or rest.startswith("#") else None
            text += char
            index += 1
        return None
    cut = value.find(" #")
    return (value if cut < 0 else value[:cut]).strip() or None


def source_names(path: str, text: str) -> list[SourceTask]:
    """The `name:` of each task in one file, with its line, as the file writes it.

    A name is taken only where it is the key of a list item, or a key at the column of the first key of
    the item above it, so a `name:` that is an option of a module is not read as a task's.
    """
    found: list[SourceTask] = []
    key_column = -1
    for number, line in enumerate(text.split("\n"), start=1):
        dash = DASH_KEY.match(line)
        if dash is not None:
            key_column = len(dash.group(1))
            if dash.group(2) == "name":
                value = scalar(dash.group(3) or "")
                if value is not None:
                    found.append(SourceTask(path, number, value))
            continue
        bare = BARE_NAME.match(line)
        if bare is not None and len(bare.group(1)) == key_column:
            value = scalar(bare.group(2) or "")
            if value is not None:
                found.append(SourceTask(path, number, value))
    return found


def matcher(name: str) -> tuple[bool, Callable[[str], bool]] | None:
    """Whether a source name is a fixed text, and a test of a rendered name against it.

    A name with a template in it matches by its fixed pieces and is refused when they are too short
    to tell one task from another.
    """
    pieces = TEMPLATE.split(name)
    if len(pieces) == 1:
        return True, lambda rendered: rendered == name
    if sum(len(piece.strip()) for piece in pieces) < MIN_FIXED_TEXT:
        return None
    pattern = re.compile("^" + ".+?".join(re.escape(piece) for piece in pieces) + "$", re.DOTALL)
    return False, lambda rendered: pattern.match(rendered) is not None


def candidates(rendered: str, tasks: Sequence[SourceTask]) -> list[SourceTask]:
    """The source tasks a rendered name can be: the fixed names that equal it, else the templated ones that fit."""
    exact: list[SourceTask] = []
    fitting: list[SourceTask] = []
    for task in tasks:
        built = matcher(task.name)
        if built is None or not built[1](rendered):
            continue
        (exact if built[0] else fitting).append(task)
    return exact or fitting


def shown_name(name: str) -> str:
    """A source name as it is shown: each template written `...`, unsafe characters turned into `?`, cut."""
    return UNSAFE_NAME.sub("?", TEMPLATE.sub("...", name))[:NAME_LIMIT].strip()


def changed_tasks(lines: list[str]) -> tuple[list[Changed], int]:
    """Each TASK header with a changed result under it, in order of first sight, and all changed results."""
    order: list[str] = []
    counts: dict[str, int] = {}
    total = 0
    for part in segments(lines):
        here = sum(1 for line in part.lines if CHANGED.match(line))
        if here == 0:
            continue
        total += here
        header = part.name if part.task > 0 else ""
        if header not in counts:
            order.append(header)
            counts[header] = 0
        counts[header] += here
    return [Changed(header, counts[header]) for header in order], total


def describe(header: str, results: int, roles: frozenset[str], read: Callable[[str], list[SourceTask]]) -> str:
    """The row for one changed task. It holds the role and the source's own text, never the header's."""
    tail = f"results={results}"
    role, separator, rendered = header.partition(HEADER_SEPARATOR)
    if not separator:
        return f"changed task: unnamed task outside any role; {tail}"
    if role not in roles:
        return f"changed task: unnamed task in a role not found in the source; {tail}"
    unnamed = f"changed task: unnamed task in role {role}; {tail}"
    try:
        found = candidates(rendered, read(role))
    except SourceError:
        return unnamed
    if not found or len(found) > MAX_CANDIDATES:
        return unnamed
    names = {shown_name(task.name) for task in found}
    where = ",".join(f"{task.path}:{task.line}" for task in found)
    shown = names.pop() if len(names) == 1 else f"one of {len(found)} source names"
    if detect([shown], [], []):
        shown = "not shown"
    return f"changed task: role={role}; task=[{shown}]; source={where}; {tail}"


class RoleReader:
    """The task names of the roles asked for, each role read once and at most MAX_ROLES_READ of them."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.cache: dict[str, list[SourceTask]] = {}

    def __call__(self, role: str) -> list[SourceTask]:
        if role not in self.cache:
            if len(self.cache) >= MAX_ROLES_READ:
                raise SourceError
            self.cache[role] = self.source.role_tasks(role)
        return self.cache[role]


def report(text: str, label: str, source: Source | None, max_rows: int = MAX_ROWS) -> list[str]:
    """The log lines for one host: its changed tasks named from the source, or only a count.

    See changed_tasks.comments.md, block 2.
    """
    lines = split_lines(CONTROL.sub("", text))
    grouped, total = changed_tasks(lines)
    count_only = f"{label}: changed tasks: not read ({total} changed result(s) counted)"
    named = [item for item in grouped if item.header]
    if total == 0 or not named or source is None:
        return [count_only]
    reader = RoleReader(source)
    try:
        roles = source.role_names()
        rows = [describe(item.header, item.results, roles, reader) for item in grouped if item.header]
    except SourceError:
        return [count_only]
    outside = sum(item.results for item in grouped if not item.header)
    if outside:
        rows.append(f"changed outside any TASK header (a handler or the play itself); results={outside}")
    out = [f"{label}: changed tasks: {len(named)} task(s) with {total} changed result(s)"]
    out += [f"{label}: {row}" for row in rows[:max_rows]]
    if len(rows) > max_rows:
        out.append(f"{label}: {len(rows) - max_rows} more changed task row(s) not listed")
    return out


class GhSource:
    """The roles of one repository at one commit, read through the GitHub contents API."""

    def __init__(self, gh: Gh, repo: str, sha: str, roles_dir: str, clock: Callable[[], float] = time.monotonic) -> None:
        self.gh = gh
        self.repo = repo
        self.sha = sha
        self.roles_dir = roles_dir
        self.clock = clock
        self.stop = clock() + BUDGET_SECONDS

    def ask(self, path: str, raw: bool = False) -> bytes:
        if self.clock() > self.stop:
            raise SourceError
        args = ["api", "-X", "GET"]
        if raw:
            args += ["-H", "Accept: application/vnd.github.raw+json"]
        args += [f"repos/{self.repo}/contents/{path}", "-f", f"ref={self.sha}"]
        try:
            return self.gh(args)
        except GhError as error:
            raise SourceError from error

    def listing(self, path: str, kind: str) -> list[str]:
        try:
            entries = json.loads(self.ask(path))
            return sorted(str(entry["name"]) for entry in entries if entry["type"] == kind)
        except (ValueError, KeyError, TypeError) as error:
            raise SourceError from error

    def role_names(self) -> frozenset[str]:
        return frozenset(name for name in self.listing(self.roles_dir, "dir") if ROLE.match(name))

    def role_tasks(self, role: str) -> list[SourceTask]:
        base = f"{self.roles_dir}/{role}/tasks"
        files = [name for name in self.listing(base, "file") if TASK_FILE.match(name)][:MAX_FILES_PER_ROLE]
        found: list[SourceTask] = []
        for name in files:
            body = self.ask(f"{base}/{name}", raw=True)
            if len(body) <= MAX_FILE_BYTES:
                found += source_names(f"{base}/{name}", body.decode("utf-8", errors="replace"))
        return found


def make_source(gh: Gh, repo: str, sha: str, roles_dir: str) -> Source | None:
    """The source to read, or None when what names it is not of the shapes the action passes."""
    parts = roles_dir.split("/")
    if not (REPO.match(repo) and SHA.match(sha) and ROLES_DIR.match(roles_dir) and ".." not in parts):
        return None
    return GhSource(gh, repo, sha, roles_dir)


def main(argv: Sequence[str], gh: Gh = run_gh, source: Source | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", maxsplit=1)[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--label", default="host")
    parser.add_argument("--repo", default="")
    parser.add_argument("--sha", default="")
    parser.add_argument("--roles-dir", default="")
    parser.add_argument("--max-rows", type=int, default=MAX_ROWS)
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return USAGE_ERROR if stop.code else 0
    try:
        text = args.file.read_bytes().decode("latin-1")
    except OSError:
        return USAGE_ERROR
    label = args.label if LABEL.match(args.label) else "host"
    if source is None:
        source = make_source(gh, args.repo, args.sha, args.roles_dir)
    try:
        out = report(text, label, source, max(1, min(args.max_rows, MAX_ROWS)))
    except Exception:  # noqa: BLE001 - a count is always safe to print, and the check's verdict must not move
        out = [f"{label}: changed tasks: not read ({sum(1 for line in text.split(chr(10)) if CHANGED.match(line))} changed result(s) counted)"]
    sys.stdout.write("".join(UNSAFE_LINE.sub("?", line) + "\n" for line in out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
