"""Text for an edit, written without the indentation of the file it will be found in."""

from __future__ import annotations

import textwrap


def indented(text: str, by: int) -> str:
    """Dedent `text`, dropping one leading newline, then put every line that has text on it `by` spaces in.

    See text.comments.md, block 1.
    """
    body = textwrap.dedent(text.removeprefix("\n"))
    return "".join(f"{' ' * by}{line}" if line.strip() else line for line in body.splitlines(keepends=True))


# The two copies of the gate's steps in ansible-gated-apply.yml: the apply job's, which comes first in the
# file, and the gate job's. Each copy is one step, from its name to the next step's name (or the end).
_COPY_STEPS = {
    "Require every job to have ended as expected": "require",
    "Name the hosts this run settled": "settle",
}


def in_copy(path: str, which: str, old: str, new: str, count: int = 1) -> "Edit":
    """An edit whose text is found only inside one copy of a gate step: `which` is "apply" or "checks".

    The copies are identical text, so an edit of the file would match twice. This takes the copy's
    region (from its step name to the next step), finds `old` inside it, and replaces the whole region
    so the edit is unique in the file. Both steps are searched; `old` must be in exactly one of them.
    """
    from .files import REPO
    from .model import Edit

    text = (REPO / path).read_text()
    for name in _COPY_STEPS:
        marker = f"      - name: {name}\n"
        starts = [i for i in range(len(text)) if text.startswith(marker, i)]
        if len(starts) != 2:
            raise ValueError(f"{path}: the step {name!r} is found {len(starts)} time(s), expected 2")
        start = starts[0] if which == "apply" else starts[1]
        end = text.find("\n      - name: ", start + 1)
        end = len(text) if end == -1 else end + 1
        region = text[start:end]
        if region.count(old) == count:
            return Edit(path, region, region.replace(old, new), 1)
    raise ValueError(f"{path}: {old[:60]!r} is not found {count} time(s) in the {which} copy of a gate step")
