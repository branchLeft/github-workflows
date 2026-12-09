"""Choose which planned hosts an apply covers, and name the hosts a run has left settled.

The plan step of the ssh-check-hosts action writes one row per host (its place in the host list, its
verdict and the playbook its own answer named) and calls `select`. The apply job calls `names` on the
playbook each applied host answered with. A host is named by its playbook (`ansible/playbooks/edge1.yml`
is `edge1`): the host list is a secret, so only these names, which the repository already shows, and
numbers ever reach an output. A name that no listed host answers with selects nothing.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ROW = re.compile(r"^([1-9][0-9]{0,3}) (clean|changes|failed) (\S+)$")
MAX_NAMES = 64
PLAYBOOK_SUFFIXES = (".yml", ".yaml")


@dataclass(frozen=True)
class Row:
    number: int
    verdict: str
    name: str | None


@dataclass(frozen=True)
class Selection:
    apply: tuple[int, ...]
    clean: tuple[str, ...]
    unmatched: int


def parse_names(text: str) -> tuple[str, ...] | None:
    """The names of a one-line, space-separated list, or None when one is malformed or there are too many."""
    if "\n" in text or "\r" in text:
        return None
    names = text.split()
    if len(names) > MAX_NAMES or not all(NAME.match(name) for name in names):
        return None
    return tuple(sorted(set(names)))


def name_of_playbook(playbook: str) -> str | None:
    """The host name a playbook path stands for: its last part without .yml or .yaml, if that is a name."""
    last = playbook.rsplit("/", 1)[-1]
    for suffix in PLAYBOOK_SUFFIXES:
        if last.endswith(suffix):
            last = last[: -len(suffix)]
            break
    return last if NAME.match(last) else None


def parse_rows(text: str) -> list[Row] | None:
    """The rows of the plan's file, or None when any line is not exactly a row."""
    rows: list[Row] = []
    for line in text.splitlines():
        found = ROW.match(line)
        if found is None:
            return None
        rows.append(Row(int(found.group(1)), found.group(2), name_of_playbook(found.group(3))))
    return rows


def select(rows: Sequence[Row], only: tuple[str, ...]) -> Selection:
    """The hosts to apply, the names of the clean hosts, and how many wanted names no host answered with.

    With no `only`, every host that is clean or would change is applied. With it, a host that would change
    is applied whatever its name (a drift is never left behind), and a clean host only when it is named.
    A failed host is never applied.
    """
    wanted = set(only)
    apply = sorted(
        row.number
        for row in rows
        if row.verdict == "changes" or (row.verdict == "clean" and (not wanted or row.name in wanted))
    )
    clean = sorted({row.name for row in rows if row.verdict == "clean" and row.name is not None})
    answered = {row.name for row in rows if row.name is not None}
    return Selection(tuple(apply), tuple(clean), len(wanted - answered))


def settle(*lists: Iterable[str]) -> tuple[str, ...]:
    """The names in every list, each once, sorted; a malformed name is left out."""
    return tuple(sorted({name for names in lists for name in names if NAME.match(name)}))


def command_check(args: argparse.Namespace) -> int:
    if parse_names(args.only) is None:
        print("only-hosts must be one line of at most 64 names, each of lowercase letters, digits, dash and underscore, at most 32 characters.")
        return 2
    return 0


def command_select(args: argparse.Namespace) -> int:
    only = parse_names(args.only)
    if only is None:
        return 2
    try:
        rows = parse_rows(Path(args.rows).read_text())
    except OSError:
        return 2
    if rows is None:
        return 2
    chosen = select(rows, only)
    print("apply_hosts=" + " ".join(str(number) for number in chosen.apply))
    print("clean_hosts=" + " ".join(chosen.clean))
    print(f"unmatched={chosen.unmatched}")
    return 0


def command_names(args: argparse.Namespace) -> int:
    names: list[str] = []
    for path in sorted(Path(args.dir).glob("*.fanout.playbook")):
        try:
            found = name_of_playbook(path.read_text().strip())
        except OSError:
            continue
        if found is not None:
            names.append(found)
    print(" ".join(settle(names)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="refuse an only-hosts value that is not a list of names")
    check.add_argument("--only", required=True)
    pick = commands.add_parser("select", help="print the hosts to apply and the clean host names")
    pick.add_argument("--only", required=True)
    pick.add_argument("--rows", required=True)
    named = commands.add_parser("names", help="print the host names of the playbooks the applied hosts answered with")
    named.add_argument("--dir", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return command_check(args)
    if args.command == "select":
        return command_select(args)
    return command_names(args)


if __name__ == "__main__":
    sys.exit(main())
