"""Print the lines one named task printed in a failed host's standard error, cleaned for the job log.

The apply job calls this inside `ask()`, for a host whose playbook failed, on that host's standard error
(the file the playbook's TASK output goes to), after host_output_scan.py has reported `hits=none` and before
that file is emptied. A block is the lines after a TASK header whose name is exactly the named task (with or
without its role prefix, `../roles/control_plane : `), up to the next TASK, PLAY or PLAY RECAP header.
No other task's block is ever printed.

A header counts only as Ansible writes one: at column 0, the name in brackets, then a run of `*` padding.
An indented copy of one, or one without the padding, opens nothing. A column-0 copy with the padding can
still be written by a task's own output; the job gates the call on the secret scan of the whole file, which
covers that text too.

Each printed line is cleaned: terminal escape sequences and control characters are removed, it is cut to
MAX_LINE characters, and a line that starts with `::` or `##[` is prefixed with `?`, the same idiom as
host_fanout.safe_lines, so that the runner can never read it as a workflow command. The runner trims leading
whitespace before it looks for `::`, so leading whitespace is removed first and never relied on.

A file that is missing, or holds no such task, prints nothing and succeeds.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path

HEADER = re.compile(r"^TASK \[(?P<name>.+)\] \*{3,}\s*$")
ENDS_BLOCK = ("TASK [", "PLAY [", "PLAY RECAP")
ROLE_SEPARATOR = " : "
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
DEFAULT_MAX_LINES = 20
MAX_LINE = 300
CUT = " ...[cut]"


def header_name(line: str) -> str | None:
    match = HEADER.match(line)
    return match.group("name") if match else None


def is_named(header: str, task: str) -> bool:
    """True when the header is the task, alone or after its role prefix, and nothing else."""
    return header == task or header.endswith(ROLE_SEPARATOR + task)


def block_lines(text: str, task: str) -> list[str]:
    lines: list[str] = []
    inside = False
    for raw in text.replace("\r", "").split("\n"):
        if raw.startswith(ENDS_BLOCK):
            inside = raw.startswith("TASK [") and is_named(header_name(raw) or "", task)
            continue
        if inside:
            lines.append(raw)
    return lines


def clean(line: str) -> str:
    """One line made safe for the job log: no escapes or control characters, no leading space, no command."""
    text = CONTROL.sub("", ANSI.sub("", line)).lstrip()
    if len(text) > MAX_LINE:
        text = text[:MAX_LINE] + CUT
    if text.startswith(("::", "##[")):
        text = "?" + text
    return text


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
        print(clean(line))
    return 0


if __name__ == "__main__":
    sys.exit(main())
