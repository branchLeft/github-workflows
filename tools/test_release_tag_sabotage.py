#!/usr/bin/env python3
"""Sabotage proof for tools/release_tag.py: break each guard, require the tests red.

Run: python3 tools/test_release_tag_sabotage.py. Exit 0 only when the intact copy
is green and every broken copy goes red. Stdlib only.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

TOOLS = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Case:
    name: str
    old: str
    new: str


CASES = [
    Case("subject not anchored", "fullmatch(subject.strip())", "search(subject.strip())"),
    Case("no changelog heading check", "        if has_heading(changelog_at(sha), version):", "        if True:"),
    Case("walk does not stop at a tagged release", "            break", "            continue"),
    Case("pending not oldest first", "return list(reversed(found))", "return found"),
    Case("tag ref path wrong", '"ref": f"refs/tags/{version}"', '"ref": f"refs/heads/{version}"'),
]


def unit_run(directory: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "test_release_tag.py"],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    status = 0
    if unit_run(TOOLS).returncode != 0:
        print("FAIL intact tools are not green")
        return 1
    print("ok intact tools are green")
    source = (TOOLS / "release_tag.py").read_text(encoding="utf-8")
    for case in CASES:
        if source.count(case.old) != 1:
            print(f"FAIL {case.name}: the text it breaks is not unique")
            status = 1
            continue
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch)
            (copy / "release_tag.py").write_text(source.replace(case.old, case.new), encoding="utf-8")
            (copy / "test_release_tag.py").write_text((TOOLS / "test_release_tag.py").read_text(encoding="utf-8"), encoding="utf-8")
            (copy / "release_fragments.py").write_text((TOOLS / "release_fragments.py").read_text(encoding="utf-8"), encoding="utf-8")
            if unit_run(copy).returncode == 0:
                print(f"FAIL {case.name}: the broken copy stayed green")
                status = 1
            else:
                print(f"ok {case.name}: red")
    return status


if __name__ == "__main__":
    sys.exit(main())
