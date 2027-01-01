#!/usr/bin/env python3
"""Checks .github/CODEOWNERS against a fixed table of sample paths.

See test_codeowners.comments.md, block 1.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from codeowners_match import Entry, owners_of, parse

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

# The only workflow files that may have no owner: ordinary tests of the gates.
RELEASED_WORKFLOWS: frozenset[str] = frozenset(
    {
        ".github/workflows/ansible-gated-step-self.yml",
        ".github/workflows/assert-no-hetzner-deletes-self.yml",
        ".github/workflows/attest-and-verify-image-ci.yml",
        ".github/workflows/check-apply-gate-self.yml",
        ".github/workflows/check-verify-job-hardened-self.yml",
        ".github/workflows/deploy-order-self.yml",
        ".github/workflows/image-scan-report.yml",
        ".github/workflows/image-scan-self.yml",
        ".github/workflows/package-attestations-self.yml",
        ".github/workflows/plan-has-changes-self.yml",
        ".github/workflows/spend-gate-self.yml",
        ".github/workflows/ssh-jump-self.yml",
        ".github/workflows/verify-tag-signer-self.yml",
    }
)

CATCH_ALL_PATTERNS: frozenset[str] = frozenset({"*", "/*", "**", "/**", "**/*"})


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
    _owned(".github/workflows/docs-lint.yml", "criterion 3, shared line"),
    _owned(".github/workflows/standards.yml", "criterion 3, shared line"),
    _owned(".github/workflows/docs-lint-self.yml", "criterion 3, the required docs-lint check"),
    _owned(".github/workflows/opv-lint.yml", "criterion 3, reusable gate"),
    _owned(".github/workflows/image-scan.yml", "criterion 3, reusable gate"),
    _owned(".github/workflows/ansible-gated-apply.yml", "criterion 3, deploy gate"),
    _owned(".github/workflows/ansible-gated-step.yml", "criterion 3, deploy gate"),
    _owned(".github/workflows/nightly-image-rescan.yml", "criterion 3, reusable SEC-6 gate"),
    _owned(".github/actions/spend-gate/spend-gate.py", "criterion 3"),
    _released("sub/.github/actions/a/b.py", "released: a nested path is no action of this repo"),
    _owned(".github/actions/spend-gate/action.yml", "barrier: composite action"),
    _owned(
        ".github/actions/verify-tag-signer/verify-tag-signer.py", "barrier: signature check script"
    ),
    _owned(
        ".github/actions/attest-and-verify-image/verify-image-attestation.sh",
        "barrier: attestation check",
    ),
    _owned(
        ".github/actions/attest-and-verify-image/prove-wrong-identity-rejected.sh",
        "barrier: run by the action",
    ),
    _owned(
        ".github/actions/ssh-check-hosts/host_output_scan.py", "barrier: secret scan of host output"
    ),
    _owned(".github/actions/image-scan/grype-config.yaml", "barrier: scanner settings"),
    _owned(".github/actions/image-scan/syft-config.yaml", "barrier: scanner settings"),
    _owned(
        ".github/actions/image-scan/tool-pins.json",
        "barrier: scanner checksums, owner's when unsure",
    ),
    _released(
        ".github/actions/spend-gate/fixtures/preview-no-changes.json", "released: gate fixture"
    ),
    _released(
        ".github/actions/assert-environment-gated/fixtures/stub-gh.sh", "released: gate fixture"
    ),
    _released(".github/actions/spend-gate/test_spend_gate.py", "released: gate test"),
    _released(
        ".github/actions/attest-and-verify-image/test-verify-image-attestation.sh",
        "released: gate test",
    ),
    _released(".github/actions/attest-and-verify-image/action.test.js", "released: gate test"),
    _released(".github/actions/spend-gate/spend-gate.md", "released: engineering doc"),
    _released(".github/actions/spend-gate/spend-gate.comments.md", "released: engineering doc"),
    _released(".github/actions/attest-and-verify-image/README.md", "released: engineering doc"),
    _released(".github/actions/_testing/script_import.py", "released: test helper"),
    _released(".github/actions/image-scan/report-images.txt", "released: manual report list"),
    _owned(".github/CODEOWNERS", "criterion 1, shared line"),
    _released(".github/workflows/spend-gate-self.yml", "released: self-test of a gate"),
    _owned(".github/workflows/opv-lint-self.yml", "every workflow file is owned"),
    _owned(".github/workflows/codeowners-self.yml", "every workflow file is owned"),
    _released(".github/workflows/ansible-gated-step-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/assert-no-hetzner-deletes-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/check-apply-gate-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/check-verify-job-hardened-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/deploy-order-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/image-scan-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/package-attestations-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/plan-has-changes-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/ssh-jump-self.yml", "released: self-test of a gate"),
    _released(".github/workflows/verify-tag-signer-self.yml", "released: self-test of a gate"),
    _owned(".github/workflows/ledger-self.yml", "runs a gate over this repo"),
    _owned(".github/workflows/brand-new-workflow.yml", "a new workflow is owned from birth"),
    _owned(".github/workflows/ansible-drift-check.yml", "criterion 3, holds secrets and a write"),
    _owned(".github/workflows/ansible-gated-apply-self.yml", "criterion 3, carries an environment"),
    _owned(".github/workflows/assert-environment-gated-self.yml", "criterion 3, environment"),
    _owned(".github/workflows/ssh-check-hosts-self.yml", "criterion 3, carries an environment"),
    _owned(".github/workflows/release.yml", "criterion 3, holds a write permission"),
    _owned(
        ".github/workflows/release-gate-self.yml", "criterion 3, runs the release fragment gate"
    ),
    _released("CHANGELOG.md", "released: only a release pull request changes it"),
    _released(".github/workflows/image-scan-report.yml", "released: manual report"),
    _released("sub/.github/workflows/a.yml", "released: a nested path is no workflow"),
    _released(".github/dependabot.yml", "released: update settings"),
    _owned("x/CODEOWNERS", "criterion 1"),
    _owned("x/ruleset.json", "criterion 1"),
    _owned("x/branch-protection.json", "criterion 1"),
    _owned("tools/docs-lint.sh", "barrier: the docs-lint gate other repos run"),
    _owned("tools/opv-lint.sh", "barrier: the opv-lint gate other repos run"),
    _owned("tools/lint-common.sh", "barrier: machinery of both lint gates"),
    _owned("tools/docs.markdownlint-cli2.jsonc", "barrier: rule settings of the docs-lint gate"),
    _owned("tools/lint-node/run.sh", "barrier: runs the lint tools"),
    _owned("tools/release_gate.py", "barrier: the release fragment gate"),
    _owned("tools/release_fragments.py", "barrier: release fragment rules"),
    _owned("tools/release_next.py", "barrier: runs with the release App key"),
    _owned("tools/release_commit.py", "barrier: runs with the release App key"),
    _owned("tools/release_tag.py", "barrier: runs with the release App key"),
    _owned("tools/ledger.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/ledger_checks.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/ledger_http.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/ledger_model.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/ledger_owners.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/codeowners_match.py", "barrier: the matcher the ledger's owner-path rule uses"),
    _owned("tools/ledger_read.py", "barrier: the ledger, which judges the delivery route"),
    _owned("tools/ledger_rules.py", "barrier: the ledger, which judges the delivery route"),
    _released("tools/docs-lint.test.sh", "released: gate test"),
    _released("tools/opv-lint.test.sh", "released: gate test"),
    _released("tools/docs-lint-workflow.test.sh", "released: gate test"),
    _released("tools/test_release_gate.py", "released: gate test"),
    _released("tools/test_ledger.py", "released: gate test"),
    _released("tools/test_ledger_sabotage.py", "released: gate test"),
    _released("tools/ledger.md", "released: engineering doc"),
    _released("tools/sabotage.py", "released: test tool"),
    _released(
        "tools/resolve-pinned-ref.sh",
        "released: reference copy of an inlined body, a test keeps it equal",
    ),
    _released("tools/lint-node/package-lock.json", "released: lockfile"),
    _released("tools/lint-node/package.json", "released: version pins"),
    _released("tools/lint-requirements.txt", "released: version pins"),
    _released("tools/docs-lint.comments.md", "released: engineering doc"),
    _released("tools/test_ansible_gated_apply.py", "released: gate test"),
    _released("tools/test_codeowners.py", "released: gate test"),
    _released("tools/test_codeowners.md", "released: engineering doc"),
    _released(".release/README.md", "released: engineering doc"),
    _released(".release/some-change.md", "released: a release fragment"),
    _owned(".pre-commit-hooks.yaml", "criterion 1"),
    _owned(".opv-lintignore", "criterion 1"),
    _owned(".docs-lintignore", "criterion 1"),
    _owned(".standards.mode", "criterion 1"),
    _owned(".standardsignore", "criterion 1"),
    _owned(".standards-db-tooling", "criterion 1"),
    _owned("keys/allowed_signers", "criterion 2"),
    _released("ansible/trust/host.txt", "released: this repo holds no trust directory"),
    _owned("CLAUDE.md", "agent instructions"),
    _owned("sub/CLAUDE.md", "agent instructions"),
    _owned(".claude/settings.json", "agent instructions"),
    _owned(".github/workflows/lint-self.yml", "every workflow file is owned"),
    _owned(".github/workflows/kics-self.yml", "every workflow file is owned"),
    _released(".github/workflows/attest-and-verify-image-ci.yml", "released: self-test of a gate"),
    _released(".github/workflows/ansible-gated-step.md", "released: engineering doc"),
    _released(".github/fixtures/ansible-gated-apply/README.md", "released: gate fixture"),
    _released(".yamllint.yml", "released: lint settings of this repo"),
    _released(".npmrc", "released: no guard"),
    _released("Pulumi.prod.yaml", "released: no guard"),
    _released("ansible/library/x.py", "released: no guard"),
    _released("ansible/roles/r/module_utils/x.py", "released: no guard"),
    _released("ansible/filter_plugins/x.py", "released: no guard"),
    _released("etc/sudoers", "released: no guard"),
    _released("etc/sudoers.d/x", "released: no guard"),
    _released("home/.ssh/authorized_keys", "released: no guard"),
    _released("mail/x.ts", "released: mail code"),
    _owned("README.md", "human-facing doc"),
    _owned("LICENSE", "human-facing doc"),
    _released("tools/docs-lint-rules.md", "released gate prose"),
    _released("tools/opv-lint-rules.md", "released gate prose"),
    _released("tools/resolve-pinned-ref.md", "released gate prose"),
    _released("docs/RUNBOOK.md", "unowned prose"),
    _released(".editorconfig", "unowned file"),
    _released(".gitignore", "unowned file"),
    _released("scripts/run.sh", "dropped name-only line"),
    _released("x/deploy-notes.md", "dropped name-only line"),
    _released("x/approval.py", "dropped name-only line"),
    _released("x/guard.py", "dropped name-only line"),
)


def structural_problems(lines: Sequence[str]) -> list[str]:
    entries = parse(lines)
    problems: list[str] = []
    for entry in entries:
        if entry.pattern in CATCH_ALL_PATTERNS:
            problems.append(f"catch-all line: {entry.pattern}")
        if entry.owners not in ((OWNER,), ()):
            problems.append(f"line {entry.pattern} must name exactly the owner team or no owner")
        if not entry.owners and entry.pattern in SHARED_SET:
            problems.append(f"shared line {entry.pattern} must name the owner team")
    if re.search(r"#\d+", "\n".join(lines)):
        problems.append("a work-item reference (#<digits>) appears in the file")
    tail = entries[-len(SHARED_SET) :]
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


ROOT = Path(__file__).resolve().parent.parent


def hold_reasons(text: str, is_action: bool) -> list[str]:
    """Why a workflow or action file stays owned, read from its own text."""
    out: list[str] = []
    if re.search(r"^\s+workflow_call:", text, re.M) or re.search(
        r"^on:.*\bworkflow_call\b", text, re.M
    ):
        out.append("reusable workflow")
    if (
        re.search(r"(?<![\w-])secrets\.(?!GITHUB_TOKEN\b)[A-Za-z_]", text)
        or re.search(r"(?<![\w-])secrets\[", text)
        or re.search(r"secrets:\s*inherit", text)
    ):
        out.append("secrets")
    if re.search(r"^\s+environment:", text, re.M):
        out.append("environment")
    if re.search(r"^\s+[a-z-]+:\s*write\s*(#.*)?$", text, re.M) or re.search(
        r"permissions:\s*write-all", text
    ):
        out.append("write permission")
    if re.search(r"workflow_call:", text) and re.search(r"^\s{4}secrets:\s*$", text, re.M):
        out.append("workflow_call secrets")
    if not is_action and not re.search(r"^permissions:", text, re.M):
        start = re.search(r"^jobs:\s*$", text, re.M)
        body = text[start.end() :] if start else ""
        pattern = r"^  (?=[A-Za-z0-9_.-]+:\s*(?:#.*)?$)"
        jobs = re.split(pattern, body, flags=re.M)[1:]
        if not jobs or any(not re.search(r"^    permissions:", job, re.M) for job in jobs):
            out.append("no permissions block")
    return out


def automation_files(root: Path) -> list[Path]:
    found = [*(root / ".github" / "workflows").glob("*.y*ml")]
    found += [*(root / ".github" / "actions").glob("*/action.y*ml")]
    return sorted(found)


def workflow_problems(lines: Sequence[str], root: Path = ROOT) -> list[str]:
    entries = parse(lines)
    problems: list[str] = []
    for file in sorted((root / ".github" / "workflows").glob("*")):
        rel = file.relative_to(root).as_posix()
        if file.suffix != ".md" and rel not in RELEASED_WORKFLOWS and not owners_of(rel, entries):
            problems.append(f"{rel} is a workflow file and must be owned")
    for file in automation_files(root):
        rel = file.relative_to(root).as_posix()
        reasons = hold_reasons(file.read_text(encoding="utf-8"), "/actions/" in rel)
        if reasons and not owners_of(rel, entries):
            problems.append(f"{rel} matches the hold rule ({', '.join(reasons)}) but is not owned")
    return problems


def problems_in(lines: Sequence[str]) -> list[str]:
    return structural_problems(lines) + sample_problems(lines) + workflow_problems(lines)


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
    cases.append(
        (
            "move the shared docs-lint.yml line to the top",
            _move_to_top(lines, "/.github/workflows/docs-lint.yml"),
        )
    )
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
