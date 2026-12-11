"""The fixture of card blocks, and the shapes the rehearsal passes around."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Block:
    id: str
    card: str
    step: str
    tag: str
    kind: str
    inline: bool
    text: str
    good: str


@dataclass(frozen=True)
class Step:
    card: str
    step: str
    tag: str


@dataclass(frozen=True)
class Fixture:
    source_sha256: str
    fenced: int
    steps: tuple[Step, ...]
    blocks: dict[str, Block]


def load_fixture(path: Path) -> Fixture:
    raw = json.loads(path.read_text())
    blocks = {
        b["id"]: Block(b["id"], b["card"], b["step"], b["tag"], b["kind"], b["inline"], b["text"],
                       b["good"])
        for b in raw["blocks"]
    }
    steps = tuple(Step(s["card"], s["step"], s["tag"]) for s in raw["steps"])
    return Fixture(raw["source_sha256"], raw["fenced"], steps, blocks)


@dataclass
class Outcome:
    """What one block did: the exit status, the output without sudo prompts, the prompts seen."""

    rc: int
    out: str
    prompts: list[str] = field(default_factory=list)
    timed_out: bool = False
    dead: bool = False

    @property
    def lines(self) -> list[str]:
        return [ln for ln in self.out.splitlines() if ln.strip()]
