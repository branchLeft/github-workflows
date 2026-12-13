"""Extract the command blocks of the account-move cards into the rehearsal fixture.

Run by the workflow on the committed card files (cards/), so the blocks it rehearses are the
ones that are posted. The fixture holds only the fenced and inline command text, with stand-in
names substituted from map.json. FORBIDDEN.txt may be "-" (the owner's real names are checked
where the card file is written, not in the repository). Usage:

  extract_blocks.py CARDS.md MAP.json FORBIDDEN.txt|- OUT.json
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

CARD_RX = re.compile(r"^## Card (N?\d+a?):")
STEP_RX = re.compile(r"^(\d+)\. (.*)$")
FENCE_RX = re.compile(r"^(\s*)```")
TAG_RX = re.compile(r"^\[([^\]]+)\]")
SPAN_RX = re.compile(r"`([^`]+)`")
INLINE_SKIP_CARDS = {"9"}


@dataclass
class Block:
    id: str
    card: str
    step: str
    tag: str
    kind: str
    text: str
    good: str = ""
    inline: bool = False


@dataclass
class Parser:
    lines: list[str]
    blocks: list[Block] = field(default_factory=list)
    steps: list[dict[str, str]] = field(default_factory=list)

    def run(self) -> list[Block]:
        card = "0"
        i = 0
        step = ""
        tag = ""
        kind = "step"
        seen: dict[str, int] = {}
        while i < len(self.lines):
            line = self.lines[i]
            m = CARD_RX.match(line)
            if m:
                card, step, tag, kind = m.group(1), "", "", "step"
                i += 1
                continue
            sm = STEP_RX.match(line) if card != "0" else None
            if sm:
                step, kind = sm.group(1), "step"
                tm = TAG_RX.match(sm.group(2))
                tag = tm.group(1) if tm else ""
                self.steps.append({"card": card, "step": step, "tag": tag})
            elif line.startswith("**Verify:**"):
                step, kind, tag = "v", "verify", ""
                self.inline_spans(card, line, "v")
            elif line.startswith("**Go back"):
                step, kind, tag = "gb", "goback", ""
                if card not in INLINE_SKIP_CARDS and "```" not in line:
                    self.inline_spans(card, line, "gb")
            elif line.startswith("---"):
                step, kind = "", "step"
            fm = FENCE_RX.match(line)
            if fm and (step or card == "0"):
                indent = len(fm.group(1))
                j = i + 1
                body: list[str] = []
                while j < len(self.lines) and not FENCE_RX.match(self.lines[j]):
                    body.append(self.lines[j][indent:] if self.lines[j].strip() else "")
                    j += 1
                bid_step = step or "shell"
                key = f"{card}.{bid_step}"
                seen[key] = seen.get(key, 0) + 1
                good, j2 = self.good_after(j + 1)
                self.blocks.append(
                    Block(id=key + ("" if seen[key] == 1 else f".{seen[key]}"), card=card,
                          step=bid_step, tag=tag, kind=kind, text="\n".join(body), good=good)
                )
                i = j2 if good else j + 1
                continue
            i += 1
        return self.blocks

    def good_after(self, start: int) -> tuple[str, int]:
        j = start
        while j < len(self.lines) and not self.lines[j].strip():
            j += 1
        if j < len(self.lines) and self.lines[j].lstrip().startswith("Good:"):
            out = [self.lines[j].strip()]
            j += 1
            while j < len(self.lines) and self.lines[j].strip() and not STEP_RX.match(self.lines[j]) \
                    and not self.lines[j].startswith("**") and not FENCE_RX.match(self.lines[j]):
                out.append(self.lines[j].strip())
                j += 1
            return " ".join(out), j
        return "", start

    def inline_spans(self, card: str, line: str, step: str) -> None:
        count = 0
        for span in SPAN_RX.findall(line):
            if not span.startswith(("/usr/", "/bin/", "/sbin/", "old_ok ", "agent_ok ", "need ")) \
                    or re.search(r"\bNAME\b", span):
                continue
            count += 1
            self.blocks.append(
                Block(id=f"{card}.{step}.i{count}", card=card, step=step, tag="",
                      kind="inline", text=span, inline=True)
            )


def substitute(text: str, pairs: list[tuple[str, str]]) -> str:
    for old, new in pairs:
        text = text.replace(old, new)
    return text


def main(argv: list[str]) -> int:
    cards_path, map_path, forbid_path, out_path = (Path(a) for a in argv[1:5])
    raw = cards_path.read_text()
    pairs = [(a, b) for a, b in json.loads(map_path.read_text())]
    parser = Parser(raw.splitlines())
    blocks = parser.run()
    forbidden = [] if str(forbid_path) == "-" else \
        [t.lower() for t in forbid_path.read_text().split() if t]
    out: list[dict[str, object]] = []
    for b in blocks:
        text = substitute(b.text, pairs)
        good = substitute(b.good, pairs)
        low = (text + "\n" + good).lower()
        hits = [t for t in forbidden if t in low]
        if hits:
            print(f"FORBIDDEN {hits} left in block {b.id}", file=sys.stderr)
            return 2
        out.append({"id": b.id, "card": b.card, "step": b.step, "tag": b.tag, "kind": b.kind,
                    "inline": b.inline, "text": text, "good": good})
    fenced = sum(1 for b in blocks if not b.inline)
    doc = {"source_sha256": hashlib.sha256(raw.encode()).hexdigest(), "fenced": fenced,
           "steps": parser.steps, "blocks": out}
    out_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(parser.steps)} steps, {fenced} fenced blocks, {len(blocks) - fenced} inline, "
          f"card sha256 {doc['source_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
