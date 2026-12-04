#!/usr/bin/env python3
"""Sabotage proof for the pr-hygiene gate: break each guard, require its check red.

Run: python3 tools/test_pr_hygiene_sabotage.py. Exit 0 only when the intact tree is
green and every broken copy goes red for the expected reason. Stdlib only.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

TOOLS = Path(__file__).resolve().parent
WORKFLOW = TOOLS.parent / ".github" / "workflows" / "pr-hygiene.yml"
SOURCES = ("pr_hygiene.py", "test_pr_hygiene.py")
BASE_REF = "ref: ${{ github.event.pull_request.base.sha }}"
HEAD_REF = "ref: ${{ github.event.pull_request.head.sha }}"
PIN_STEP = "- name: Resolve the revision the base commit pins"
PIN_CHECK = 'if [ "$n" -ne 1 ]; then'
CHECKOUT_AT_BASE = re.compile(
    r"uses: actions/checkout@[^\n]*\n\s+with:\n"
    r"\s+ref: \$\{\{ github\.event\.pull_request\.base\.sha \}\}\n"
    r"\s+sparse-checkout: \.github/workflows")
PINNED = "branchLeft/github-workflows/.github/workflows/pr-hygiene.yml@v1.2.3"


@dataclass(frozen=True)
class Case:
    """One guard in pr_hygiene.py: `old` becomes `new`, and `expect` must go red."""

    name: str
    old: str
    new: str
    expect: str


CASES = [
    Case("existence check removed",
         'return blob.get("number") == number and blob.get("pull_request") is None',
         "return True",
         "test_a_pull_request_reads_false"),
    Case("failed read reads False, not None",
         '    if not isinstance(blob, dict):\n        return None\n    return blob.get("number")',
         '    if not isinstance(blob, dict):\n        return False\n    return blob.get("number")',
         "test_a_failed_read_reads_none"),
    Case("unreadable named issue no longer refused",
         "        if found is None:\n            unread.append(number)",
         "        if False:\n            unread.append(number)",
         "test_an_unreadable_named_issue_is_refused_not_passed"),
    Case("redirects followed, token resent to another host",
         "_OPENER = urllib.request.build_opener(_NoRedirect())",
         "_OPENER = urllib.request.build_opener()",
         "test_a_redirect_is_not_followed_and_the_token_is_not_resent"),
    Case("one owner-decision label dropped",
         'frozenset({"needs-rob-judgment", "owner:decision"})',
         'frozenset({"needs-rob-judgment"})',
         "test_each_owner_decision_label_fails"),
]


def run(cmd: List[str], cwd: Path, env: Dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def mutate(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise AssertionError("mutation did not apply exactly once: %r" % old)
    return source.replace(old, new)


def unit_run(tools: Path, env: Dict[str, str]) -> subprocess.CompletedProcess[str]:
    return run([sys.executable, "test_pr_hygiene.py"], tools, env)


def pin_script(text: str) -> str:
    """The run: text of the pin step, dedented, as the runner would execute it."""
    lines = text[text.index(PIN_STEP):].split("\n")
    start = next(k for k, line in enumerate(lines) if line.strip() == "run: |")
    indent = len(lines[start]) - len(lines[start].lstrip())
    body: List[str] = []
    for line in lines[start + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    first = next(line for line in body if line.strip())
    pad = len(first) - len(first.lstrip())
    return "\n".join(line[pad:] for line in body) + "\n"


def pin_violations(script: str, tmp: Path, env: Dict[str, str]) -> List[str]:
    """Run the pin step on a caller with 0, 1 and 2 pins; name each wrong outcome."""
    wrong: List[str] = []
    fixtures = {
        "zero pins": ([], False),
        "one pin": ([PINNED], True),
        "two pins": ([PINNED, PINNED.replace("v1.2.3", "v1.2.4")], False),
    }
    for label, (lines, should_pass) in fixtures.items():
        fixture = tmp / label.replace(" ", "-")
        (fixture / ".github" / "workflows").mkdir(parents=True)
        (fixture / ".github" / "workflows" / "caller.yml").write_text(
            "\n".join("uses: " + line for line in lines) + "\n", encoding="utf-8")
        output = fixture / "github_output"
        output.write_text("", encoding="utf-8")
        script_path = fixture / "pin.sh"
        script_path.write_text(script, encoding="utf-8")
        step_env = dict(env, GITHUB_OUTPUT=str(output))
        result = run(["bash", str(script_path)], fixture, step_env)
        passed = result.returncode == 0
        if passed != should_pass:
            wrong.append("%s: %s" % (label, "accepted" if passed else "refused"))
    return wrong


def main() -> int:
    env = dict(os.environ)
    sources = {name: (TOOLS / name).read_text(encoding="utf-8") for name in SOURCES}
    workflow = WORKFLOW.read_text(encoding="utf-8")
    failures: List[str] = []

    intact = unit_run(TOOLS, env)
    if intact.returncode != 0 or "\nOK" not in intact.stdout + intact.stderr:
        failures.append("intact tree: unit tests are not green")
    else:
        print("GREEN intact: unit tests pass")

    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        for index, case in enumerate(CASES):
            tools = tmp / ("case%d" % index) / "tools"
            tools.mkdir(parents=True)
            for name in SOURCES:
                body = sources[name]
                if name == "pr_hygiene.py":
                    body = mutate(body, case.old, case.new)
                (tools / name).write_text(body, encoding="utf-8")
            broken = unit_run(tools, env)
            report = broken.stdout + broken.stderr
            if broken.returncode != 0 and ("FAIL: %s (" % case.expect) in report:
                print("RED   %s: %s" % (case.name, case.expect))
            else:
                failures.append("%s: %s did not go red" % (case.name, case.expect))

        base_count = len(CHECKOUT_AT_BASE.findall(workflow))
        if base_count != 2:
            failures.append("intact workflow: %d base-sha checkouts, expected 2" % base_count)
        else:
            print("GREEN intact: both jobs check out the base commit")
        head_text = workflow.replace(BASE_REF, HEAD_REF)
        if len(CHECKOUT_AT_BASE.findall(head_text)) == 0:
            print("RED   base-sha checkout sabotaged to head.sha: no base-sha checkout")
        else:
            failures.append("base-sha checkout sabotaged to head.sha: still passes")

        script = pin_script(workflow)
        wrong = pin_violations(script, tmp / "intact", env)
        if wrong:
            failures.append("intact pin step: " + "; ".join(wrong))
        else:
            print("GREEN intact: pin step refuses 0 and 2 pins, accepts 1")
        unguarded = pin_script(workflow.replace(PIN_CHECK, "if false; then"))
        wrong = pin_violations(unguarded, tmp / "unguarded", env)
        if wrong:
            print("RED   exactly-one pin check removed: " + "; ".join(wrong))
        else:
            failures.append("exactly-one pin check removed: still refuses 0 and 2 pins")

    for failure in failures:
        print("FAIL  " + failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
