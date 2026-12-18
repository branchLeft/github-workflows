"""Print the lines one named task printed in a failed host's log, at most a set number of them.

The apply job calls this for a host that failed, on that host's own fanout log, so the wrapper's last
lines that the control plane's rescue prints reach the job log. A block is the lines after a TASK header
whose name is exactly the named task (with or without its role prefix, `../roles/control_plane : `), up
to the next TASK, PLAY or PLAY RECAP header. No other task's block is ever printed. A line that starts
with `::` is printed with a space in front, so the host's text can never be read as a workflow command.
A log that is missing, or holds no such task, prints nothing and succeeds: the failure is already named.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path

HEADER = re.compile(r"^TASK \[(.*)\] \*+\s*$")
ENDS_BLOCK = ("TASK [", "PLAY [", "PLAY RECAP")
ROLE_SEPARATOR = " : "
DEFAULT_MAX_LINES = 20


def header_name(line: str) -> str | None:
    match = HEADER.match(line.rstrip("\n"))
    return match.group(1) if match else None


def is_named(header: str, task: str) -> bool:
    """True when the header is the task, alone or after its role prefix, and nothing else."""
    return header == task or header.endswith(ROLE_SEPARATOR + task)


def block_lines(text: str, task: str) -> list[str]:
    lines: list[str] = []
    inside = False
    for raw in text.splitlines():
        if raw.startswith(ENDS_BLOCK):
            inside = False
            if raw.startswith("TASK [") and is_named(header_name(raw) or "", task):
                inside = True
            continue
        if inside:
            lines.append(raw)
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES)
    args = parser.parse_args(argv)
    try:
        text = args.log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    for line in block_lines(text, args.task)[: max(args.max_lines, 0)]:
        print(" " + line if line.lstrip().startswith("::") else line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
