"""Choose which planned hosts an apply covers, and name the hosts a run has left settled.

The plan step of the ssh-check-hosts action writes one row per host (its place in the host list, its
verdict and the playbook its own answer named) and calls `select`. The apply job calls `names` on the
playbook each applied host answered with. A host is named by its playbook (`ansible/playbooks/alpha.yml`
is `alpha`): the host list is a secret, so only these names, which the repository already shows, and
numbers ever reach an output. A name that no listed host answers with selects nothing.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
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


class AmbiguousNamesError(ValueError):
    """Two hosts answered with the same playbook name, so a name cannot say which host is meant."""


@dataclass(frozen=True)
class Selection:
    apply: tuple[int, ...]  # the places of the hosts to apply
    apply_names: tuple[str, ...]  # the names of those hosts
    clean: tuple[str, ...]  # the names of every clean host
    held: tuple[str, ...]  # the names of the hosts that would change and are not applied
    held_count: int  # how many such hosts there are, named or not
    changing_applied: int  # how many hosts to apply would change
    unmatched: int  # how many wanted names no host answered with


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


def only_once(names: Iterable[str | None]) -> frozenset[str]:
    """The names that exactly one host answered with: a name two hosts share says nothing of either."""
    counts = Counter(name for name in names if name is not None)
    return frozenset(name for name, count in counts.items() if count == 1)


def select(rows: Sequence[Row], only: tuple[str, ...]) -> Selection:
    """The hosts to apply, the names around them, and how many wanted names no host answered with.

    With no `only`, every host that is clean or would change is applied, as a push always did. With it,
    only a host that is named and is clean or would change is applied: a host that would change and is
    not named is held back and listed, never applied. A failed host is never applied. A name that two
    hosts answered with makes a selection by name refuse (it cannot say which host is meant); with no
    `only` it names neither host.

    Raises:
        AmbiguousNamesError: `only` is given and two hosts answered with the same name.
    """
    wanted = set(only)
    answered = {row.name for row in rows if row.name is not None}
    single = only_once(row.name for row in rows)
    if wanted and single != answered:
        raise AmbiguousNamesError

    def name_of(row: Row) -> str | None:
        return row.name if row.name in single else None

    chosen = [row for row in rows if row.verdict in ("clean", "changes") and (not wanted or row.name in wanted)]
    held = [row for row in rows if row.verdict == "changes" and row not in chosen]
    return Selection(
        tuple(sorted(row.number for row in chosen)),
        tuple(sorted({n for row in chosen if (n := name_of(row)) is not None})),
        tuple(sorted({n for row in rows if row.verdict == "clean" and (n := name_of(row)) is not None})),
        tuple(sorted({n for row in held if (n := name_of(row)) is not None})),
        len(held),
        sum(1 for row in chosen if row.verdict == "changes"),
        len(wanted - answered),
    )


def settle(*lists: Iterable[str]) -> tuple[str, ...]:
    """The names in every list, each once, sorted; a malformed name is left out."""
    return tuple(sorted({name for names in lists for name in names if NAME.match(name)}))


def command_check(args: argparse.Namespace) -> int:
    names = parse_names(args.only)
    # A value of spaces alone is set for the shell and empty for this script, so it is refused here.
    if names is None or (args.only and not names):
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
    try:
        chosen = select(rows, only)
    except AmbiguousNamesError:
        print("Two hosts answered with the same playbook name, so only-hosts cannot say which host it means.", file=sys.stderr)
        return 2
    print("apply_hosts=" + " ".join(str(number) for number in chosen.apply))
    print("apply_names=" + " ".join(chosen.apply_names))
    print("clean_hosts=" + " ".join(chosen.clean))
    print("held_hosts=" + " ".join(chosen.held))
    print(f"held_count={chosen.held_count}")
    print(f"changing_applied={chosen.changing_applied}")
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
    # A name two hosts share says nothing of either, so it is left out. The plan already left a shared name out
    # of the names it chose to apply, so a name outside that list is left out too, whichever hosts passed.
    single = only_once(names)
    if args.allowed is not None:
        single = single & frozenset(args.allowed.split())
    print(" ".join(settle(single)))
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
    named.add_argument("--allowed", default=None, help="the names the plan chose to apply; a name outside it is left out")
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
