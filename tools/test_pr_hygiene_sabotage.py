#!/usr/bin/env python3
"""Sabotage proof for the pr-hygiene gate: break each guard, require its check red.

Run: python3 tools/test_pr_hygiene_sabotage.py. Exit 0 only when the intact tree
is green and every broken copy goes red for the expected reason.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List

TOOLS = Path(__file__).resolve().parent
WORKFLOW = TOOLS.parent / ".github" / "workflows" / "pr-hygiene.yml"
DOC = TOOLS / "pr-hygiene.md"
SOURCES = ("pr_hygiene.py", "pr_hygiene_markers.py", "pr_hygiene_review.py")
TEST_MODULES = ("test_pr_hygiene", "test_pr_hygiene_review", "test_pr_hygiene_markers",
                "test_pr_hygiene_cli", "test_pr_hygiene_workflow", "test_pr_hygiene_ties")
JOBS = ("names-issue", "owner-decision-label", "reviewer-approval", "no-inline-markers")
BASE_REF = "ref: ${{ github.event.pull_request.base.sha }}"
HEAD_REF = "ref: ${{ github.event.pull_request.head.sha }}"
PIN_STEP = "- name: Resolve the revision the base commit pins"
PIN_CHECK = 'if [ "$n" -ne 1 ]; then'
CHECKOUT_AT_BASE = re.compile(
    r"uses: actions/checkout@[^\n]*\n\s+with:\n"
    r"\s+ref: \$\{\{ github\.event\.pull_request\.base\.sha \}\}\n"
    r"\s+sparse-checkout: \.github/workflows")
PASS_IN_QUEUE = "if: github.event_name == 'merge_group'"
PINNED = "branchLeft/github-workflows/.github/workflows/pr-hygiene.yml@v1.2.3"
JOB_ID = re.compile(r"^  ([a-z-]+):\n    name: ([a-z-]+)$", re.M)
WRITE_PERMISSION = re.compile(r"^\s+[a-z-]+: write$", re.M)


@dataclass(frozen=True)
class Case:
    """One guard: in `source`, `old` becomes `new`, and the test `expect` must go red."""

    name: str
    source: str
    old: str
    new: str
    expect: str


CASES = [
    Case("existence check removed", "pr_hygiene.py",
         'return blob.get("number") == number and blob.get("pull_request") is None',
         "return True",
         "test_a_pull_request_reads_false"),
    Case("failed read reads False, not None", "pr_hygiene.py",
         '    if not isinstance(blob, dict):\n        return None\n    return blob.get("number")',
         '    if not isinstance(blob, dict):\n        return False\n    return blob.get("number")',
         "test_a_failed_read_reads_none"),
    Case("unreadable named issue no longer refused", "pr_hygiene.py",
         "        if found is None:\n            unread.append(number)",
         "        if False:\n            unread.append(number)",
         "test_an_unreadable_named_issue_is_refused_not_passed"),
    Case("redirects followed, token resent to another host", "pr_hygiene.py",
         "_OPENER = urllib.request.build_opener(_NoRedirect())",
         "_OPENER = urllib.request.build_opener()",
         "test_a_redirect_is_not_followed_and_the_token_is_not_resent"),
    Case("one owner-decision label dropped", "pr_hygiene.py",
         'frozenset({"needs-rob-judgment", "owner:decision"})',
         'frozenset({"needs-rob-judgment"})',
         "test_each_owner_decision_label_fails"),
    Case("a blank label input becomes an empty list", "pr_hygiene.py",
         '"PR_HYGIENE_OWNER_DECISION_LABELS", ""))) or OWNER_DECISION_LABELS',
         '"PR_HYGIENE_OWNER_DECISION_LABELS", "")))',
         "test_a_blank_label_input_is_the_default_not_an_empty_list"),
    Case("an approval of an older head accepted", "pr_hygiene.py",
         "if latest.commit_id != head:", "if False:",
         "test_an_older_commit_id_fails_even_when_the_body_names_the_head"),
    Case("a bot matched by id alone, not by type", "pr_hygiene_review.py",
         'return user_type == "Bot" and user_id is not None and user_id == expected_id',
         "return user_id is not None and user_id == expected_id",
         "test_a_user_with_the_reviewers_id_is_not_the_reviewer"),
    Case("a change request no longer counts", "pr_hygiene_review.py",
         'STANDING = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")',
         'STANDING = ("APPROVED", "DISMISSED")',
         "test_a_later_change_request_fails"),
    Case("any author accepted", "pr_hygiene.py",
         "if not agent and not dependabot:", "if False:",
         "test_another_person_fails"),
    Case("the added-line scan switched off", "pr_hygiene_markers.py",
         '        if raw.startswith("+"):', "        if False:",
         "test_the_replayed_diff_with_a_clause_allow_fails"),
    Case("an owner approval of an older head accepted", "pr_hygiene.py",
         'latest.state == "APPROVED" and latest.commit_id == head:',
         'latest.state == "APPROVED":',
         "test_an_owner_approval_of_an_older_head_does_not_count"),
    Case("an incomplete file list accepted", "pr_hygiene.py",
         "if view.changed_files is None or view.changed_files != len(files):", "if False:",
         "test_a_file_list_shorter_than_the_count_is_refused"),
    Case("an unreadable patchless file skipped", "pr_hygiene.py",
         'raise _Unreadable("could not read %s at the head" % row.filename)',
         "return [], False",
         "test_a_file_with_no_patch_that_cannot_be_read_is_refused"),
    Case("a cut-short listing read as complete", "pr_hygiene.py",
         "            return out\n    return None", "            return out\n    return out",
         "test_a_listing_longer_than_the_cap_is_none_not_truncated"),
    Case("an approval bound by commit_id alone, not its Reviewed-head line", "pr_hygiene.py",
         "if heads[0] != head:", "if False:",
         "test_a_commit_id_moved_to_the_head_does_not_bind_an_older_reviewed_head"),
    Case("more than one Reviewed-head line accepted", "pr_hygiene.py",
         "if len(heads) != 1:", "if len(heads) < 1:",
         "test_two_reviewed_head_lines_fail_even_when_both_are_the_head"),
    Case("the owner's pull request recognised by login", "pr_hygiene.py",
         "if reviews_mod.is_person(view.author_id, view.author_type, policy.owner_ids):",
         "if view.author_login.casefold() in {n.casefold() for n in policy.owner_logins}:",
         "test_a_user_with_the_owners_login_but_another_id_is_not_the_owner"),
    Case("an owner approval recognised without the id", "pr_hygiene_review.py",
         'return user_type == "User" and user_id is not None and user_id in ids',
         'return user_type == "User"',
         "test_an_approval_by_the_owners_login_with_another_id_does_not_count"),
    Case("reviews ordered by id, not submission time", "pr_hygiene_review.py",
         "key=lambda r: (r.submitted_at, r.review_id)", "key=lambda r: r.review_id",
         "test_a_change_request_submitted_later_wins_over_a_higher_id_approval"),
    Case("a cut-short patch trusted", "pr_hygiene.py",
         "if markers.patch_line_counts(row.patch) != (row.additions, row.deletions):",
         "if False:",
         "test_a_patch_shorter_than_its_additions_needs_the_owners_approval"),
    Case("a review with a null user fails the whole check", "pr_hygiene_review.py",
         "        if not isinstance(user, dict):\n            continue",
         "        if not isinstance(user, dict):\n            return None",
         "test_a_review_with_a_null_user_is_ignored_not_fatal"),
    Case("an unreadable reviewer review ignored", "pr_hygiene.py",
         "for a in parsed.unreadable):", "for a in []):",
         "test_a_broken_review_by_the_reviewer_app_is_refused"),
    Case("an unreadable owner review ignored", "pr_hygiene.py",
         "for a in found_reviews.unreadable):", "for a in []):",
         "test_an_unreadable_owner_review_is_refused_not_ignored"),
    Case("the owner ids input default drops an account", "pr-hygiene.yml",
         'default: "311375434,20224212"', 'default: "311375434"',
         "test_the_declared_inputs_and_their_defaults"),
    Case("an input wired to a misspelt environment variable", "pr-hygiene.yml",
         "PR_HYGIENE_REVIEWER_BOT_ID: ${{ inputs.reviewer-bot-id }}",
         "PR_HYGIENE_REVIEWER_BOT_IDD: ${{ inputs.reviewer-bot-id }}",
         "test_the_bot_id_inputs_reach_the_tool"),
    # names-issue with no token: the form check, and the grammar it stands on.
    Case("the form check passes with no issue named", "pr_hygiene.py",
         '        return Verdict("fail", NAMES_NO_ISSUE)\n    unread: List[int] = []',
         '        return Verdict("pass", FORM_ONLY)\n    unread: List[int] = []',
         "test_a_row_passes_exactly_when_it_names_a_workspace_issue"),
    Case("the form-only pass no longer says existence was not checked", "pr_hygiene.py",
         'FORM_ONLY = "form only: existence not checked (no token)"',
         'FORM_ONLY = "checked"',
         "test_the_passing_text_says_existence_was_not_checked"),
    Case("no token falls back to the job's own token", "pr_hygiene.py",
         'issues_token = env.get("ISSUES_READ_TOKEN", "").strip()',
         'issues_token = env.get("ISSUES_READ_TOKEN", "").strip() or token',
         "test_names_issue_without_a_token_passes_on_form_and_reads_no_issue"),
    Case("the read-token secret wired to a misspelt variable", "pr-hygiene.yml",
         "ISSUES_READ_TOKEN: ${{ secrets.issues_read_token }}",
         "ISSUES_READ_TOKENN: ${{ secrets.issues_read_token }}",
         "test_names_issue_with_the_secret_reads_the_issue"),
    Case("grammar: the Refs verb dropped", "pr_hygiene.py",
         "(?P<verb>refs?|close", "(?P<verb>close",
         "test_a_row_passes_exactly_when_it_names_a_workspace_issue"),
    Case("grammar: fenced text read as a trailer", "pr_hygiene.py",
         'if fenced or line.lstrip().startswith(">") or _INDENTED.match(line):',
         'if line.lstrip().startswith(">") or _INDENTED.match(line):',
         "test_every_row_matches_the_workspace_parser"),
    Case("grammar: quoted text read as a trailer", "pr_hygiene.py",
         'if fenced or line.lstrip().startswith(">") or _INDENTED.match(line):',
         "if fenced or _INDENTED.match(line):",
         "test_every_row_matches_the_workspace_parser"),
    Case("grammar: indented text read as a trailer", "pr_hygiene.py",
         'if fenced or line.lstrip().startswith(">") or _INDENTED.match(line):',
         'if fenced or line.lstrip().startswith(">"):',
         "test_what_must_not_match"),
    Case("grammar: back-ticked text read as a trailer", "pr_hygiene.py",
         'line = _CODE_SPAN.sub(lambda c: "\\0" * len(c.group()), line)',
         "line = line",
         "test_every_row_matches_the_workspace_parser"),
    Case("grammar: an issue URL no longer read", "pr_hygiene.py",
         "/issues/(?P<un>\\d+))\"", "/issuez/(?P<un>\\d+))\"",
         "test_qualified_bare_url_and_several_in_one_trailer"),
    Case("grammar: a bare number read as the workspace's", "pr_hygiene.py",
         'repo = m.group("r") or m.group("ur") or home',
         'repo = m.group("r") or m.group("ur") or WORKSPACE',
         "test_a_bare_reference_is_the_pull_requests_own_repo"),
]


def run(cmd: List[str], cwd: Path, env: Dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def mutate(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise AssertionError("mutation did not apply exactly once: %r" % old)
    return source.replace(old, new)


def unit_run(tools: Path, env: Dict[str, str]) -> subprocess.CompletedProcess[str]:
    return run([sys.executable, "-m", "unittest", *TEST_MODULES], tools, env)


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


def job_names(text: str) -> List[str]:
    """The job ids, each of which must equal its `name:`; a mismatch is listed as such."""
    return [a if a == b else "%s!=%s" % (a, b) for a, b in JOB_ID.findall(text)]


# (name, a function that is True when the workflow text is intact, the sabotaged text)
WorkflowGuard = Callable[[str], bool]


def workflow_guards(workflow: str) -> List[tuple[str, WorkflowGuard, str]]:
    return [
        ("every job checks out the base commit",
         lambda t: len(CHECKOUT_AT_BASE.findall(t)) == len(JOBS),
         workflow.replace(BASE_REF, HEAD_REF)),
        ("every job resolves the pin",
         lambda t: t.count(PIN_STEP) == len(JOBS),
         workflow.replace(PIN_STEP, "- name: Resolve nothing", 1)),
        ("every job passes at once in a merge queue",
         lambda t: t.count(PASS_IN_QUEUE) == len(JOBS),
         workflow.replace(PASS_IN_QUEUE, "if: false", 1)),
        ("the four jobs and their contexts are named exactly",
         lambda t: job_names(t) == list(JOBS),
         workflow.replace("  reviewer-approval:\n    name: reviewer-approval",
                          "  reviewer-approval:\n    name: reviewer", 1)),
        ("no job holds a write permission",
         lambda t: WRITE_PERMISSION.search(t) is None,
         workflow.replace("pull-requests: read", "pull-requests: write", 1)),
    ]


def main() -> int:
    env = dict(os.environ)
    sources = {name: (TOOLS / name).read_text(encoding="utf-8")
               for name in SOURCES + tuple(m + ".py" for m in TEST_MODULES)}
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
            root = tmp / ("case%d" % index)
            tools = root / "tools"
            tools.mkdir(parents=True)
            (root / ".github" / "workflows").mkdir(parents=True)
            copied = workflow
            if case.source == WORKFLOW.name:
                copied = mutate(workflow, case.old, case.new)
            (root / ".github" / "workflows" / WORKFLOW.name).write_text(copied, encoding="utf-8")
            shutil.copy(DOC, tools / DOC.name)
            for name, body in sources.items():
                if name == case.source:
                    body = mutate(body, case.old, case.new)
                (tools / name).write_text(body, encoding="utf-8")
            broken = unit_run(tools, env)
            report = broken.stdout + broken.stderr
            if broken.returncode != 0 and ("FAIL: %s (" % case.expect) in report:
                print("RED   %s: %s" % (case.name, case.expect))
            else:
                failures.append("%s: %s did not go red" % (case.name, case.expect))

        for name, intact_when, sabotaged in workflow_guards(workflow):
            if not intact_when(workflow):
                failures.append("intact workflow: %s does not hold" % name)
            else:
                print("GREEN intact: %s" % name)
            if sabotaged == workflow:
                failures.append("%s: the sabotage changed nothing" % name)
            elif intact_when(sabotaged):
                failures.append("%s: still holds when sabotaged" % name)
            else:
                print("RED   %s: sabotaged copy fails the guard" % name)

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
