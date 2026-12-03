"""Text for an edit, written without the indentation of the file it will be found in."""

from __future__ import annotations

import textwrap


def indented(text: str, by: int) -> str:
    """Dedent `text` and indent every non-blank line by `by` spaces, to match the file it breaks.

    A fragment may stop mid-line; it ends in a newline only if the block does.
    """
    body = textwrap.dedent(text.removeprefix("\n"))
    return "".join(f"{' ' * by}{line}" if line.strip() else line for line in body.splitlines(keepends=True))
