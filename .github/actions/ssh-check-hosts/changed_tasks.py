"""Name the Ansible tasks a host's check-mode output reports as changed, from the public source.

See changed_tasks.comments.md, block 1.
"""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import FrameType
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
RUN_SECONDS = 30.0
MIN_RUN_SECONDS = 0.01
HEADER_SEPARATOR = " : "

SHA = re.compile(r"^[0-9a-f]{40}$")
LABEL = re.compile(r"^host [1-9][0-9]{0,3}$")
ROLES_DIR = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
ROLE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
TASK_FILE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\.ya?ml$")
CHANGED = re.compile(r"changed: \[[^\]]*\]")
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
DASH_KEY = re.compile(r"^(\s*-\s+)([A-Za-z_][A-Za-z0-9_.]*):(?:\s+(.*))?$")
BARE_NAME = re.compile(r"^(\s*)name:(?:\s+(.*))?$")
# A line is written only from these characters. Brackets are kept to frame a task name.
UNSAFE_LINE = re.compile(r"[^A-Za-z0-9 _./:;,()=\[\]-]")


class SourceError(Exception):
    """The repository's own text could not be read, or not within the limits."""


class RunTooLongError(Exception):
    """The run passed its time bound."""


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


def fits_pieces(pieces: list[str], rendered: str) -> bool:
    """Whether a rendered name is the fixed pieces in order, with one character or more where a template was.

    Each piece is looked for once, at its first place after the one before, so the work grows with the
    length of the name and the number of pieces and never with their product.
    """
    first, *middle, last = pieces
    end = len(rendered) - len(last)
    if not (rendered.startswith(first) and rendered.endswith(last)):
        return False
    at = len(first)
    for piece in middle:
        found = rendered.find(piece, at + 1)
        if found < 0:
            return False
        at = found + len(piece)
    return at + 1 <= end


def matcher(name: str) -> Callable[[str], bool] | None:
    """A test of a rendered name against a source name, or None when the source name is too bare to tell tasks apart.

    A name with a template in it matches by its fixed pieces and is refused when they are too short.
    """
    pieces = TEMPLATE.split(name)
    if len(pieces) == 1:
        return lambda rendered: rendered == name
    if sum(len(piece.strip()) for piece in pieces) < MIN_FIXED_TEXT:
        return None
    return lambda rendered: fits_pieces(pieces, rendered)


def candidates(rendered: str, tasks: Sequence[SourceTask]) -> list[SourceTask]:
    """Every source task a rendered name can be, none when the name is longer than a name is ever shown."""
    if len(rendered) > NAME_LIMIT:
        return []
    found: list[SourceTask] = []
    for task in tasks:
        test = matcher(task.name)
        if test is not None and test(rendered):
            found.append(task)
    return found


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


def role_directory(role: str) -> str:
    """The role's directory name. Ansible keeps a role given by path as written ("../roles/x"), so its last part is the name."""
    return role.rsplit("/", 1)[-1]


def describe(header: str, results: int, roles: frozenset[str], read: Callable[[str], list[SourceTask]]) -> str:
    """The row for one changed task. It holds the role and the source's own text, never the header's."""
    tail = f"results={results}"
    role, separator, rendered = header.partition(HEADER_SEPARATOR)
    if not separator:
        return f"changed task: unnamed task outside any role; {tail}"
    role = role_directory(role)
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


def plain(text: str) -> str:
    """The text without colour codes and without control characters."""
    return CONTROL.sub("", ANSI.sub("", text))


def count_only(label: str, total: int) -> str:
    """The line for a host whose changed tasks are not named: only how many changed results were counted."""
    if total == 0:
        return f"{label}: changed tasks: not read (no changed result found in the output)"
    return f"{label}: changed tasks: not read ({total} changed result(s) counted)"


def report(text: str, label: str, source: Source | None, max_rows: int = MAX_ROWS) -> list[str]:
    """The log lines for one host: its changed tasks named from the source, or only a count.

    See changed_tasks.comments.md, block 2.
    """
    lines = split_lines(plain(text))
    grouped, total = changed_tasks(lines)
    named = [item for item in grouped if item.header]
    if total == 0 or not named or source is None:
        return [count_only(label, total)]
    reader = RoleReader(source)
    try:
        roles = source.role_names()
        rows = [describe(item.header, item.results, roles, reader) for item in named]
    except SourceError:
        return [count_only(label, total)]
    outside = total - sum(item.results for item in named)
    if outside:
        rows.append(f"changed outside any TASK header (a handler or the play itself); results={outside}")
    out = [f"{label}: changed tasks: {len(named)} task(s) with {total - outside} changed result(s)"]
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


class LocalSource:
    """The roles of a checkout of the repository at the planned commit, read from its files."""

    def __init__(self, root: Path, roles_dir: str) -> None:
        self.root = root.resolve()
        self.roles_dir = roles_dir

    def listing(self, directory: Path, kind: str) -> list[str]:
        try:
            names = []
            for entry in directory.iterdir():
                if entry.is_symlink():
                    continue
                if (kind == "dir" and entry.is_dir()) or (kind == "file" and entry.is_file()):
                    names.append(entry.name)
            return sorted(names)
        except OSError as error:
            raise SourceError from error

    def role_names(self) -> frozenset[str]:
        return frozenset(name for name in self.listing(self.root / self.roles_dir, "dir") if ROLE.match(name))

    def role_tasks(self, role: str) -> list[SourceTask]:
        base = f"{self.roles_dir}/{role}/tasks"
        folder = self.root / base
        files = [name for name in self.listing(folder, "file") if TASK_FILE.match(name)][:MAX_FILES_PER_ROLE]
        found: list[SourceTask] = []
        for name in files:
            try:
                body = (folder / name).read_bytes()
            except OSError as error:
                raise SourceError from error
            if len(body) <= MAX_FILE_BYTES:
                found += source_names(f"{base}/{name}", body.decode("utf-8", errors="replace"))
        return found


def make_local_source(root: Path, roles_dir: str) -> Source | None:
    """The source read from a checkout, or None when the roles directory is not of the shape the action passes."""
    if not (ROLES_DIR.match(roles_dir) and ".." not in roles_dir.split("/")):
        return None
    return LocalSource(root, roles_dir)


def make_source(gh: Gh, repo: str, sha: str, roles_dir: str) -> Source | None:
    """The source to read, or None when what names it is not of the shapes the action passes."""
    parts = roles_dir.split("/")
    if not (REPO.match(repo) and SHA.match(sha) and ROLES_DIR.match(roles_dir) and ".." not in parts):
        return None
    return GhSource(gh, repo, sha, roles_dir)


def bound_seconds(requested: float) -> float:
    """The time a run may take: what was asked, but never more than RUN_SECONDS and never none."""
    if not requested >= MIN_RUN_SECONDS:
        return MIN_RUN_SECONDS
    return min(requested, RUN_SECONDS)


def bounded(seconds: float, work: Callable[[], list[str]]) -> list[str]:
    """The result of work, or RunTooLongError raised in it once seconds have passed, whatever it is doing."""

    def trip(signum: int, frame: FrameType | None) -> None:
        raise RunTooLongError

    previous = signal.signal(signal.SIGALRM, trip)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return work()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def main(argv: Sequence[str], gh: Gh = run_gh, source: Source | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", maxsplit=1)[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--label", default="host")
    parser.add_argument("--repo", default="")
    parser.add_argument("--sha", default="")
    parser.add_argument("--roles-dir", default="")
    parser.add_argument("--source-root", default="")
    parser.add_argument("--max-rows", type=int, default=MAX_ROWS)
    parser.add_argument("--max-seconds", type=float, default=RUN_SECONDS)
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return USAGE_ERROR if stop.code else 0
    try:
        text = args.file.read_bytes().decode("latin-1")
    except OSError:
        return USAGE_ERROR
    label = args.label if LABEL.match(args.label) else "host"
    if source is None and args.source_root:
        source = make_local_source(Path(args.source_root), args.roles_dir)
    if source is None:
        source = make_source(gh, args.repo, args.sha, args.roles_dir)
    rows = max(1, min(args.max_rows, MAX_ROWS))
    try:
        out = bounded(bound_seconds(args.max_seconds), lambda: report(text, label, source, rows))
    except Exception:  # noqa: BLE001 - a count is always safe to print, and the check's verdict must not move
        out = [count_only(label, sum(1 for line in split_lines(plain(text)) if CHANGED.match(line)))]
    sys.stdout.write("".join(UNSAFE_LINE.sub("?", line) + "\n" for line in out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
