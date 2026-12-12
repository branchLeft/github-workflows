"""Static check: a block that uses a typed or derived value must test it first.

The cards define three shell functions in the first `read` step of a card: `need NAME ...`
(every named variable is non-empty), `old_ok` (the typed present-account name is not empty,
not the Terminal's own account, not the agent or new admin account, and has the number typed
with it) and `agent_ok`. A block that uses a value starts with the matching call, joined to
the rest of the block by `&&`, so a failed check skips everything after it.

This module reads the blocks of the fixture, not the card text it was made from, and names
each block that refers to such a value before its guard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from model import Block, Fixture

REF = re.compile(r"\$\{?([A-Z][A-Z0-9_]*)")
ASSIGN = re.compile(r"(?:^|[;&|{(]\s*|\s)([A-Z][A-Z0-9_]*)=")
SAFE = {"HOME", "PATH", "USER", "PWD", "TMP", "TERM", "SHELL", "SECONDS"}
OLD = {"OLD_USER", "OLD_UID"}
READ = re.compile(r"^(?:[^\n]*; )?read -rs? [A-Z_]+")
# Shell function bodies in the first read block mention the names they test.
DEFINITION = re.compile(r"^need\(\) \{")


@dataclass(frozen=True)
class Need:
    block: str
    guards: tuple[str, ...]
    names: tuple[str, ...]


def is_read_block(block: Block) -> bool:
    return bool(READ.match(block.text)) and "read -r" in block.text.split("\n", 1)[0]


def checked_text(block: Block) -> str:
    """The text of a block without its definitions and its read and export statements."""
    text = block.text
    if is_read_block(block):
        found = list(re.finditer(r"export [A-Z_ ]+(?:;|$)", text))
        text = text[found[-1].end():] if found else text
    return text


def used_values(block: Block) -> tuple[str, ...]:
    """The typed or derived values this block refers to and does not itself assign first."""
    text = checked_text(block)
    refs = set(REF.findall(text))
    assigned = set(ASSIGN.findall(text))
    return tuple(sorted(refs - SAFE - assigned))


def guard_list(block: Block) -> tuple[str, ...]:
    names = used_values(block)
    out: list[str] = []
    if set(names) & OLD:
        out.append("old_ok")
    if "AGENT_USER" in names:
        out.append("agent_ok")
    rest = tuple(n for n in names if n not in OLD | {"AGENT_USER"})
    if rest:
        out.append("need " + " ".join(rest))
    return tuple(out)


def first_unguarded(block: Block, name: str) -> bool:
    """True when the value is referred to before a guard that covers it."""
    text = checked_text(block)
    pos_ref = min(m.start() for m in re.finditer(r"\$\{?" + name + r"\b", text))
    if name in OLD and 0 <= text.find("old_ok &&") < pos_ref:
        return False
    for guard in ("agent_ok &&", "fresh_ok &&", "made_ok &&"):
        if name == "AGENT_USER" and 0 <= text.find(guard) < pos_ref:
            return False
    if name in {"NEW_USER", "NEW_UID"} and 0 <= text.find("new_ok &&") < pos_ref:
        return False
    for m in re.finditer(r"need ([A-Z_ ]+?) &&", text):
        if name in m.group(1).split() and m.start() < pos_ref:
            return False
    return True


def problems(fixture: Fixture) -> list[str]:
    out: list[str] = []
    for block in fixture.blocks.values():
        if "<<'PROBES'" in block.text:
            continue
        for name in used_values(block):
            # an assignment of the same name in the block, before its use, counts only when the
            # block then tests it: those blocks are written with `need NAME` after the assignment
            if first_unguarded(block, name):
                out.append(f"[{block.id}] uses ${name} before testing it")
    return out


def blocks_needing_empty_run(fixture: Fixture) -> list[tuple[Block, tuple[str, ...]]]:
    """Every block with a guard to prove, with the names its guards test."""
    result: list[tuple[Block, tuple[str, ...]]] = []
    for block in fixture.blocks.values():
        if "<<'PROBES'" in block.text:
            continue
        names = used_values(block)
        if names:
            result.append((block, names))
    return result


def selftest(fixture: Fixture) -> list[str]:
    """Take one guard off one block and show that the check names that block."""
    target = fixture.blocks["6.4"]
    stripped = Block(target.id, target.card, target.step, target.tag, target.kind, target.inline,
                     target.text.replace("old_ok && ", "", 1), target.good)
    sabotaged = Fixture(fixture.source_sha256, fixture.fenced, fixture.steps,
                        {**fixture.blocks, target.id: stripped})
    found = [line for line in problems(sabotaged) if line.startswith("[6.4]")]
    return [] if found else ["the check did not notice a guard taken off block 6.4"]


def main(argv: list[str]) -> int:
    from model import load_fixture  # noqa: PLC0415

    fixture = load_fixture(Path(argv[1]))
    found = problems(fixture)
    for line in found:
        print(line)
    print(f"{len(fixture.blocks)} blocks, {len(found)} use a typed or derived value before "
          "testing it")
    red = selftest(fixture)
    for line in red:
        print(line)
    if not red:
        print("sabotage: with the guard taken off block 6.4 the check names it (red), as it must")
    return 1 if (found or red) else 0


if __name__ == "__main__":
    import sys  # noqa: PLC0415

    raise SystemExit(main(sys.argv))
