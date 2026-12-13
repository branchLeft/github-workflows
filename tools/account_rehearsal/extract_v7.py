"""Extract the command blocks of the later and removal cards (v7) into a fixture.

The parser is the one the v6 rehearsal uses (extract_blocks.py); this module only changes which
card headings it recognises: `## Card L1:` to `## Card R2:` and `## Card L4 (optional):`, so the
v6 card file is read the same way as before and is not touched.

  extract_v7.py CARDS.md MAP.json OUT.json
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import extract_blocks

extract_blocks.CARD_RX = re.compile(r"^## Card ([LR]\d+)\b")


def main(argv: list[str]) -> int:
    cards, mapping, out = (Path(a) for a in argv[1:4])
    return extract_blocks.main(["extract_v7", str(cards), str(mapping), "-", str(out)])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
