#!/usr/bin/env python3
"""Checks .github/CODEOWNERS against a fixed table of sample paths.

Usage: python3 tools/test_codeowners.py [--codeowners PATH]
See tools/test_codeowners.md for what each check proves.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

OWNER = "@branchLeft/branchleft-admin"

SHARED_SET: tuple[str, ...] = (
    "/.standardsignore",
    "/.standards.mode",
    "/.docs-lint*",
    "/.standards-db-tooling",
    "/.github/CODEOWNERS",
    "/.github/workflows/standards.yml",
    "/.github/workflows/docs-lint.yml",
)

CATCH_ALL_PATTERNS: frozenset[str] = frozenset({"*", "/*", "**", "/**", "**/*"})


@dataclass(frozen=True)
class Entry:
    pattern: str
    owners: tuple[str, ...]


@dataclass(frozen=True)
class Sample:
    path: str
    klass: str
    owned: bool


def _owned(path: str, klass: str) -> Sample:
    return Sample(path, klass, True)


def _released(path: str, klass: str) -> Sample:
    return Sample(path, klass, False)


SAMPLES: tuple[Sample, ...] = (
    _owned(".github/workflows/docs-lint.yml", "class 1, shared line"),
    _owned(".github/workflows/standards.yml", "class 1, shared line"),
    _owned(".github/workflows/docs-lint-self.yml", "class 1, workflow"),
    _owned(".github/workflows/opv-lint.yml", "class 1, reusable workflow"),
    _owned(".github/workflows/image-scan.yml", "class 1, reusable workflow"),
    _owned(".github/workflows/ansible-gated-apply.yml", "class 1, reusable workflow"),
    _owned(".github/workflows/spend-gate-self.yml", "class 1, self-test workflow"),
    _owned(".github/workflows/codeowners-self.yml", "class 1, self-test workflow"),
    _owned(".github/workflows/image-scan-report.yml", "class 1, workflow"),
    _owned(".github/actions/spend-gate/spend-gate.py", "class 1, action"),
    _owned(".github/actions/verify-tag-signer/action.yml", "class 1, action"),
    _owned(".github/dependabot.yml", "class 1, Dependabot settings"),
    _owned(".github/CODEOWNERS", "class 1 and 2, shared line"),
    _owned(".github/allowed_signers", "class 1 and 3"),
    _released("sub/.github/workflows/a.yml", "released: a nested path is no workflow"),
    _owned("x/CODEOWNERS", "class 2"),
    _owned("x/ruleset.json", "class 2"),
    _owned("x/branch-protection.json", "class 2"),
    _owned("keys/allowed_signers", "class 3, trust root"),
    _owned("ansible/trust/host.txt", "class 3, trust root"),
    _owned(".pre-commit-hooks.yaml", "class 3, published hook definitions"),
    _owned("LICENSE", "class 3"),
    _owned(".opv-lintignore", "class 4"),
    _owned(".docs-lintignore", "class 4"),
    _owned(".standards.mode", "class 4"),
    _owned(".standardsignore", "class 4"),
    _owned(".standards-db-tooling", "class 4"),
    _owned("README.md", "class 6, human-facing prose"),
    _released("tools/docs-lint.sh", "dropped: lint tool, CI checks it"),
    _released("tools/docs-lint.test.sh", "dropped: test"),
    _released("tools/sabotage.py", "dropped: build script"),
    _released("tools/resolve-pinned-ref.sh", "dropped: lint tool"),
    _released("tools/test_ansible_gated_apply.py", "dropped: test"),
    _released("tools/test_codeowners.py", "dropped: test"),
    _released("tools/test_codeowners.md", "dropped: engineering doc"),
    _released("tools/docs-lint-rules.md", "dropped: engineering doc"),
    _released("tools/opv-lint-rules.md", "dropped: engineering doc"),
    _released("tools/resolve-pinned-ref.md", "dropped: engineering doc"),
    _released("RUNBOOK.md", "dropped: engineering doc"),
    _released(".editorconfig", "dropped: format config"),
    _released(".gitignore", "dropped: format config"),
    _released("scripts/run.sh", "dropped name-only line"),
    _released("x/deploy-notes.md", "dropped name-only line"),
)


def parse(lines: Sequence[str]) -> list[Entry]:
    entries: list[Entry] = []
    for raw in lines:
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        tokens = text.split()
        entries.append(Entry(tokens[0], tuple(tokens[1:])))
    return entries


def _glob_to_regex(glob: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("/**", i) and i + 3 == len(glob):
            out.append("/.*")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return "".join(out)


def matches(pattern: str, path: str) -> bool:
    dir_only = pattern.endswith("/")
    body = pattern.rstrip("/")
    anchored = body.startswith("/") or "/" in body
    body = body.lstrip("/")
    last_segment = body.rsplit("/", 1)[-1]
    reaches_children = dir_only or not ("*" in last_segment or "?" in last_segment)
    prefix = "" if anchored else "(?:.*/)?"
    rx = re.compile(prefix + _glob_to_regex(body))
    parts = path.split("/")
    for k in range(1, len(parts) + 1):
        is_dir = k < len(parts)
        allowed = reaches_children if is_dir else not dir_only
        if allowed and rx.fullmatch("/".join(parts[:k])):
            return True
    return False


def owners_of(path: str, entries: Sequence[Entry]) -> tuple[str, ...]:
    result: tuple[str, ...] = ()
    for entry in entries:
        if matches(entry.pattern, path):
            result = entry.owners
    return result


def structural_problems(lines: Sequence[str]) -> list[str]:
    entries = parse(lines)
    problems: list[str] = []
    for entry in entries:
        if entry.pattern in CATCH_ALL_PATTERNS:
            problems.append(f"catch-all line: {entry.pattern}")
        if entry.owners != (OWNER,):
            problems.append(f"line {entry.pattern} must have exactly the owner team")
    if re.search(r"#\d+", "\n".join(lines)):
        problems.append("a work-item reference (#<digits>) appears in the file")
    tail = entries[-len(SHARED_SET):]
    if tuple(e.pattern for e in tail) != SHARED_SET:
        problems.append("the last seven lines are not the shared set in template order")
    return problems


def sample_problems(lines: Sequence[str]) -> list[str]:
    entries = parse(lines)
    problems: list[str] = []
    for sample in SAMPLES:
        owned = bool(owners_of(sample.path, entries))
        if owned != sample.owned:
            want = "owned" if sample.owned else "not owned"
            got = "owned" if owned else "not owned"
            problems.append(f"{sample.path} ({sample.klass}): expected {want}, got {got}")
    return problems


def problems_in(lines: Sequence[str]) -> list[str]:
    return structural_problems(lines) + sample_problems(lines)


def _index_of(lines: Sequence[str], pattern: str) -> int:
    for i, raw in enumerate(lines):
        tokens = raw.split()
        if tokens and tokens[0] == pattern and not raw.lstrip().startswith("#"):
            return i
    raise ValueError(f"no line for {pattern}")


def _without(lines: Sequence[str], index: int) -> list[str]:
    return [raw for i, raw in enumerate(lines) if i != index]


def _move_to_top(lines: Sequence[str], pattern: str) -> list[str]:
    i = _index_of(lines, pattern)
    return [lines[i]] + _without(lines, i)


def sabotage_cases(lines: Sequence[str]) -> list[tuple[str, list[str]]]:
    cases: list[tuple[str, list[str]]] = []
    for i, raw in enumerate(lines):
        tokens = raw.split()
        if tokens and not raw.lstrip().startswith("#"):
            cases.append((f"delete {tokens[0]}", _without(lines, i)))
    cases.append(("append a catch-all", [*lines, f"*  {OWNER}"]))
    cases.append(("append an unowned /.github/actions/", [*lines, "/.github/actions/"]))
    cases.append(("move the shared docs-lint.yml line to the top",
                  _move_to_top(lines, "/.github/workflows/docs-lint.yml")))
    return cases


def run_sabotage(lines: Sequence[str]) -> list[str]:
    failures: list[str] = []
    for name, broken in sabotage_cases(lines):
        found = problems_in(broken)
        if found:
            print(f"sabotage red as expected: {name} ({len(found)} problem(s))")
        else:
            failures.append(f"sabotage stayed green: {name}")
    return failures


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codeowners", default=".github/CODEOWNERS")
    args = parser.parse_args(list(argv))
    lines = Path(args.codeowners).read_text(encoding="utf-8").splitlines()
    problems = problems_in(lines)
    if problems:
        print(f"RED: {args.codeowners}")
        for problem in problems:
            print(f"  {problem}")
        return 1
    print(f"green: {len(SAMPLES)} samples and the structure checks pass")
    failures = run_sabotage(lines)
    if failures:
        print("RED: the checks missed a sabotage")
        for failure in failures:
            print(f"  {failure}")
        return 1
    print("green: every sabotage case turned the checks red")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
