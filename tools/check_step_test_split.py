"""Refuse a workflow whose step-test jobs do not name every test class of the apply module exactly once.

The jobs "unit-tests" and "unit-tests-second-half" of ansible-gated-apply-self.yml name the classes of
tools/test_ansible_gated_apply.py by hand. A class in neither list never runs, and one in both runs twice.
This compares the lists with the TestCase classes the module defines, and exits 1 naming each problem.
"""

from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".github/workflows/ansible-gated-apply-self.yml"
MODULE = REPO / "tools/test_ansible_gated_apply.py"
JOBS = ("unit-tests", "unit-tests-second-half")
JOB_LINE = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
CLASS_REF = re.compile(r"\btest_ansible_gated_apply\.([A-Z]\w*)")


def listed_classes(workflow_text: str) -> dict[str, list[str]]:
    """The class names each step-test job lists, in order of appearance. A job missing from the file lists none."""
    lists: dict[str, list[str]] = {job: [] for job in JOBS}
    current = ""
    for line in workflow_text.splitlines():
        job = JOB_LINE.match(line)
        if job:
            current = job.group(1)
            continue
        if current in lists:
            lists[current].extend(CLASS_REF.findall(line))
    return lists


def base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def test_classes(module_text: str) -> set[str]:
    """The classes unittest runs: those subclassing TestCase, directly or through another such class in the module."""
    classes = [node for node in ast.parse(module_text).body if isinstance(node, ast.ClassDef)]
    found: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name not in found and any(
                base_name(base) in found | {"TestCase"} for base in node.bases
            ):
                found.add(node.name)
                changed = True
    return found


def problems(workflow_text: str, module_text: str) -> list[str]:
    lists = listed_classes(workflow_text)
    counts: Counter[str] = Counter(name for names in lists.values() for name in names)
    found = test_classes(module_text)
    out: list[str] = []
    for name in sorted(found):
        if counts[name] == 0:
            out.append(f"missing: {name} is in neither job's list, so it never runs")
        elif counts[name] > 1:
            where = " and ".join(job for job in JOBS if name in lists[job])
            out.append(f"duplicated: {name} is listed {counts[name]} times ({where})")
    for name in sorted(set(counts) - found):
        out.append(f"unknown: {name} is listed but is not a TestCase class of {MODULE.name}")
    return out


def main() -> int:
    found = problems(WORKFLOW.read_text(), MODULE.read_text())
    for line in found:
        print(line)
    if found:
        print(f"{len(found)} problem(s); fix the lists in {WORKFLOW.relative_to(REPO)}")
        return 1
    print(
        f"ok: every TestCase class of {MODULE.name} is listed exactly once across {' and '.join(JOBS)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
