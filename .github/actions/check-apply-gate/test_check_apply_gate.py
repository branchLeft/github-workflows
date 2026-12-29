#!/usr/bin/env python3
"""Tests for check-apply-gate: every way a caller can break the contract must be
named, and the callers that keep it must pass. Each failing case is a one-edit
mutation of a passing fixture, so a case that stops changing its text is itself
a failure."""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_testing"))
from script_import import load_script  # noqa: E402

FIXTURES = HERE / "fixtures"
SUMMARY = "Write the plan to the job summary"
PLAN_FILE = "preview-plan.json"


def _load_module():
    return load_script(HERE, "check-apply-gate.py", "check_apply_gate")


gate = _load_module()


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def findings(text: str, plan="plan", apply="apply", verdict="noop", summary=None):
    return gate.check_pair(gate.job_blocks(text), plan, apply, verdict, summary)


def codes(found) -> set[str]:
    return {item.code for item in found}


class PassingCallers(unittest.TestCase):
    def test_a_caller_that_keeps_the_contract_passes(self):
        self.assertEqual(findings(read("gate-pass.yml"), summary=SUMMARY), [])

    def test_a_caller_that_combines_the_verdict_with_another_check_passes(self):
        self.assertEqual(findings(read("gate-pass-combined.yml"), apply="deploy"), [])

    def test_every_spelling_of_needs_and_if_is_read(self):
        text = read("gate-pass.yml")
        for old, new in (
            ("needs: [plan]", "needs: plan"),
            ("needs: [plan]", "needs:\n      - plan"),
            ("needs: [plan]", "needs: [setup, plan]"),
        ):
            with self.subTest(new=new):
                self.assertIn(old, text)
                self.assertEqual(findings(text.replace(old, new)), [])
        wrapped = text.replace(
            "if: >-\n      github.event_name", "if: ${{ github.event_name"
        ).replace("!= 'false'\n    steps:\n      - name: Apply", "!= 'false' }}\n    steps:\n      - name: Apply")
        self.assertIn("${{ github.event_name", wrapped)
        self.assertEqual(findings(wrapped), [])

    def test_two_pairs_in_one_workflow_are_each_checked(self):
        text = read("gate-pass.yml")
        second = text.split("jobs:\n", 1)[1].replace("plan:", "plan2:").replace("apply:", "apply2:")
        second = second.replace("apply-gate:", "apply-gate2:")
        second = second.replace("needs: [plan]", "needs: [plan2]").replace("needs.plan.outputs", "needs.plan2.outputs")
        second = second.replace("id: noop", "id: noop2").replace("steps.noop.", "steps.noop2.")
        jobs = gate.job_blocks(text + second)
        self.assertEqual(gate.check_pair(jobs, "plan2", "apply2", "noop2", None), [])
        self.assertEqual(gate.check_pair(jobs, "plan", "apply", "noop", None), [])


# (what is broken, the text it replaces, its replacement, the code that must be named)
BROKEN = (
    ("the apply condition tests == 'true'", "has_changes != 'false'", "has_changes == 'true'", "GATE-IF-OPERAND"),
    ("an or starts the job on its own", "&&\n      needs.plan", "||\n      needs.plan", "GATE-IF-OR"),
    ("the operand is negated", "needs.plan.outputs.has_changes != 'false'", "!(needs.plan.outputs.has_changes != 'false')", "GATE-IF-OPERAND"),
    ("the operand names another job", "needs.plan.outputs", "needs.other.outputs", "GATE-IF-OPERAND"),
    ("the operand is ORed in a group", "github.ref == 'refs/heads/main' &&", "(github.ref == 'refs/heads/main' || true) &&", "GATE-IF-OR"),
    ("always() lets a failed plan start the apply", "github.event_name == 'push' &&", "always() && github.event_name == 'push' &&", "GATE-IF-STATUS"),
    ("failure() is a status function too", "github.event_name == 'push' &&", "failure() && github.event_name == 'push' &&", "GATE-IF-STATUS"),
    ("the apply job does not need the plan", "needs: [plan]", "needs: [setup]", "GATE-NEEDS"),
    ("the apply job needs nothing", "    needs: [plan]\n", "", "GATE-NEEDS"),
    (
        "the apply condition is gone",
        "    if: >-\n      github.event_name == 'push' && github.ref == 'refs/heads/main' &&\n      needs.plan.outputs.has_changes != 'false'\n",
        "",
        "GATE-IF-MISSING",
    ),
    ("the plan job publishes another step", "steps.noop.outputs.has_changes", "steps.other.outputs.has_changes", "GATE-OUTPUT"),
    ("the plan job publishes a constant", "${{ steps.noop.outputs.has_changes }}", "'false'", "GATE-OUTPUT"),
    ("the plan job publishes nothing", "    outputs:\n      has_changes: ${{ steps.noop.outputs.has_changes }}\n", "", "GATE-OUTPUT"),
    ("the verdict step can be skipped", "        id: noop\n        if: always()\n", "        id: noop\n", "GATE-VERDICT-ALWAYS"),
    ("the verdict step skips on a condition", "        id: noop\n        if: always()\n", "        id: noop\n        if: success()\n", "GATE-VERDICT-ALWAYS"),
    ("the verdict step has another id", "        id: noop\n", "        id: renamed\n", "GATE-VERDICT-STEP"),
    (
        "the plan job runs another repo's action",
        "uses: branchLeft/github-workflows/.github/actions/plan-has-changes@",
        "uses: someone/else/.github/actions/plan-has-changes@",
        "GATE-ACTION",
    ),
    (
        "the plan job calls the action twice",
        "      - name: Write the plan to the job summary\n",
        "      - name: Again\n        uses: branchLeft/github-workflows/.github/actions/plan-has-changes@0123456789abcdef0123456789abcdef01234567 # v1.0.10\n      - name: Write the plan to the job summary\n",
        "GATE-ACTION",
    ),
)


class BrokenCallers(unittest.TestCase):
    def test_each_break_is_named(self):
        text = read("gate-pass.yml")
        for what, old, new, code in BROKEN:
            with self.subTest(what=what):
                self.assertIn(old, text, "the case no longer changes the fixture")
                self.assertIn(code, codes(findings(text.replace(old, new, 1))))

    def test_the_summary_written_before_the_verdict_is_named(self):
        text = read("gate-pass.yml")
        self.assertEqual(codes(findings(text, summary="Checkout")), {"GATE-ORDER"})
        self.assertEqual(codes(findings(text, summary="No such step")), {"GATE-ORDER"})

    def test_a_missing_job_is_named(self):
        text = read("gate-pass.yml")
        self.assertEqual(codes(findings(text, plan="nope")), {"GATE-NO-JOB"})
        self.assertEqual(codes(findings(text, apply="nope")), {"GATE-NO-JOB"})

    def test_a_combining_step_that_ignores_the_action_is_named(self):
        text = read("gate-pass-combined.yml")
        old = "steps.plan_verdict.outputs.has_changes"
        self.assertIn(old, text)
        self.assertEqual(codes(findings(text.replace(old, "steps.other.outputs.has_changes"), apply="deploy")), {"GATE-VERDICT-SOURCE"})

    def test_a_workflow_with_two_jobs_of_one_name_is_unreadable(self):
        text = read("gate-pass.yml") + "  plan:\n    runs-on: ubuntu-latest\n"
        with self.assertRaises(gate.Unreadable):
            gate.job_blocks(text)

    def test_a_workflow_with_no_jobs_is_unreadable(self):
        with self.assertRaises(gate.Unreadable):
            gate.job_blocks("name: nothing\n")

    def test_a_quoted_or_is_not_an_or(self):
        text = read("gate-pass.yml").replace("refs/heads/main'", "refs/heads/a||b'", 1)
        self.assertEqual(findings(text), [])


def plan_findings(text: str, plan_jobs=("plan",), plan_file=PLAN_FILE):
    return gate.check_plan_file(gate.job_blocks(text), list(plan_jobs), plan_file, gate.DEFAULT_SAVE_STEP)


SAVE_STEP = "      - name: Save the update plan for the no-change check\n"
SAVE_RUN = "        run: pulumi preview --stack production --save-plan preview-plan.json > /dev/null\n"
SUMMARY_STEP = "      - name: Write the plan to the job summary\n"


def before_summary(step: str) -> tuple[str, str]:
    """The text and replacement that add a whole step to the plan job, ahead of the summary step."""
    return SUMMARY_STEP, step + SUMMARY_STEP


# (what is broken, the text it replaces, its replacement, the code that must be named)
PLAN_BROKEN = (
    ("the save step may fail the job", "        continue-on-error: true\n" + SAVE_RUN, SAVE_RUN, "GATE-PLAN-SAVE"),
    ("the save step lets stdout through", " > /dev/null\n", "\n", "GATE-PLAN-SAVE"),
    ("the save step writes another file", "--save-plan preview-plan.json", "--save-plan other.json", "GATE-PLAN-SAVE"),
    ("the save step is not the named step", SAVE_STEP, "      - name: Keep the plan\n", "GATE-PLAN-SAVE"),
    (
        "a step prints the saved plan",
        *before_summary("      - name: Show it\n        run: cat preview-plan.json\n"),
        "GATE-PLAN-READ",
    ),
    (
        "a step uploads",
        *before_summary("      - name: Keep it\n        uses: actions/upload-artifact@abc # v4\n"),
        "GATE-PLAN-READ",
    ),
    (
        "a step globs over the JSON files",
        *before_summary("      - name: Show them\n        run: cat *.json\n"),
        "GATE-PLAN-READ",
    ),
    (
        "a second step saves a plan",
        *before_summary("      - name: Save again\n        run: pulumi preview --save-plan again.json\n"),
        "GATE-PLAN-READ",
    ),
    ("the action reads another file", "plan-file: preview-plan.json", "plan-file: other.json", "GATE-PLAN-INPUT"),
    ("the action is given no plan file", "          plan-file: preview-plan.json\n", "", "GATE-PLAN-INPUT"),
    ("a job that is not a plan job names it", "        run: echo apply\n", "        run: cat preview-plan.json\n", "GATE-PLAN-READ"),
    (
        "a step names the plan file without its extension",
        *before_summary("      - name: Show it\n        run: cat preview-plan\n"),
        "GATE-PLAN-READ",
    ),
    (
        "a step names the plan file with another extension",
        *before_summary("      - name: Show it\n        run: cat preview-plan.js\n"),
        "GATE-PLAN-READ",
    ),
    (
        "a step globs on the plan file's stem",
        *before_summary("      - name: Show it\n        run: cat preview-plan*\n"),
        "GATE-PLAN-READ",
    ),
    ("the save step sends only stderr to /dev/null", " > /dev/null\n", " 2> /dev/null\n", "GATE-PLAN-SAVE"),
    ("a later command sends to /dev/null instead", "preview-plan.json > /dev/null\n", "preview-plan.json; echo done > /dev/null\n", "GATE-PLAN-SAVE"),
    ("something follows the redirect", "> /dev/null\n", "> /dev/null; cat preview-plan.json\n", "GATE-PLAN-SAVE"),
    (
        "the save step prints the file on a later line",
        SAVE_RUN,
        "        run: |\n          pulumi preview --stack production --save-plan preview-plan.json > /dev/null\n          cat preview-plan.json\n",
        "GATE-PLAN-SAVE",
    ),
    (
        "the save step saves a second plan",
        SAVE_RUN,
        "        run: |\n          pulumi preview --save-plan again.json\n          pulumi preview --stack production --save-plan preview-plan.json > /dev/null\n",
        "GATE-PLAN-SAVE",
    ),
    (
        "the check job has a step that prints the plan",
        "      - name: Check the apply gate\n",
        "      - name: Show it\n        run: cat preview-plan.json\n      - name: Check the apply gate\n",
        "GATE-PLAN-READ",
    ),
    (
        "the check job runs another repo's check",
        "uses: branchLeft/github-workflows/.github/actions/check-apply-gate@",
        "uses: someone/else/.github/actions/check-apply-gate@",
        "GATE-PLAN-READ",
    ),
    (
        "the check job sets the plan file in its own env",
        "    timeout-minutes: 5\n",
        "    timeout-minutes: 5\n    env:\n      PLAN: preview-plan.json\n",
        "GATE-PLAN-READ",
    ),
)


class PlanFile(unittest.TestCase):
    def test_a_plan_job_that_keeps_the_plan_to_itself_passes(self):
        self.assertEqual(plan_findings(read("gate-pass.yml")), [])
        self.assertEqual(plan_findings(read("gate-pass-combined.yml")), [])

    def test_each_way_to_expose_the_plan_is_named(self):
        text = read("gate-pass.yml")
        for what, old, new, code in PLAN_BROKEN:
            with self.subTest(what=what):
                self.assertIn(old, text, "the case no longer changes the fixture")
                self.assertIn(code, codes(plan_findings(text.replace(old, new, 1))))

    def test_a_comment_that_mentions_the_plan_is_not_a_read(self):
        text = read("gate-pass.yml").replace(
            SUMMARY_STEP, "      - name: Note\n        run: |\n          # preview-plan.json is saved above\n          echo noted\n" + SUMMARY_STEP, 1
        )
        self.assertEqual(plan_findings(text), [])

    def test_the_fixture_that_prints_the_plan_fails(self):
        self.assertEqual(codes(plan_findings(read("gate-fail-plan-read.yml"))), {"GATE-PLAN-READ"})

    def test_the_job_that_runs_the_check_may_name_the_plan_file(self):
        for name in ("gate-pass.yml", "gate-pass-combined.yml"):
            with self.subTest(fixture=name):
                text = read(name)
                self.assertIn("check-apply-gate@", text)
                self.assertIn("plan-file: preview-plan.json", text.split("check-apply-gate@", 1)[1])
                self.assertEqual(plan_findings(text), [])


class Experimental(unittest.TestCase):
    def test_a_workflow_that_never_sets_it_passes(self):
        for name in ("gate-pass.yml", "gate-pass-combined.yml"):
            self.assertEqual(gate.check_experimental(read(name)), [])

    def test_a_comment_is_not_a_setting(self):
        self.assertEqual(gate.check_experimental(read("gate-pass.yml") + "# PULUMI_EXPERIMENTAL is not set\n"), [])

    def test_any_mention_in_the_workflow_is_named(self):
        text = read("gate-pass.yml").replace(
            "    timeout-minutes: 10\n", "    timeout-minutes: 10\n    env:\n      PULUMI_EXPERIMENTAL: 'true'\n", 1
        )
        self.assertIn("PULUMI_EXPERIMENTAL", text)
        self.assertEqual(codes(gate.check_experimental(text)), {"GATE-PLAN-EXPERIMENTAL"})


class ShowSecrets(unittest.TestCase):
    def test_a_workflow_that_never_uses_it_passes(self):
        for name in ("gate-pass.yml", "gate-pass-combined.yml"):
            self.assertEqual(gate.check_show_secrets(read(name)), [])

    def test_a_comment_is_not_a_use(self):
        self.assertEqual(gate.check_show_secrets(read("gate-pass.yml") + "# never --show-secrets\n"), [])

    def test_the_flag_on_the_save_command_is_named(self):
        old = "pulumi preview --stack production --save-plan"
        text = read("gate-pass.yml").replace(old, "pulumi preview --show-secrets --stack production --save-plan", 1)
        self.assertIn("--show-secrets", text)
        self.assertEqual(codes(gate.check_show_secrets(text)), {"GATE-PLAN-SHOW-SECRETS"})


class VerdictSource(unittest.TestCase):
    ENV = "          PLAN_HAS_CHANGES: ${{ steps.plan_verdict.outputs.has_changes }}\n"

    def broken(self, old, new):
        text = read("gate-pass-combined.yml")
        self.assertIn(old, text)
        return codes(findings(text.replace(old, new, 1), apply="deploy"))

    def test_a_comment_that_mentions_the_output_is_not_a_source(self):
        self.assertEqual(self.broken(self.ENV, "          # " + self.ENV.strip() + "\n"), {"GATE-VERDICT-SOURCE"})

    def test_an_env_binding_that_is_never_read_is_not_a_source(self):
        self.assertEqual(self.broken('"$PLAN_HAS_CHANGES"', '"$OTHER"'), {"GATE-VERDICT-SOURCE"})

    def test_a_variable_that_is_not_bound_from_the_output_is_not_a_source(self):
        self.assertEqual(self.broken(self.ENV, ""), {"GATE-VERDICT-SOURCE"})

    def test_a_binding_outside_env_is_not_a_source(self):
        # The same line under `with:` or in another step's env is not this step's env.
        self.assertEqual(self.broken("        env:\n" + self.ENV, "        with:\n" + self.ENV), {"GATE-VERDICT-SOURCE"})
        self.assertEqual(
            self.broken("        env:\n" + self.ENV, "        env:\n          OTHER: x\n        with:\n" + self.ENV),
            {"GATE-VERDICT-SOURCE"},
        )

    def test_the_variable_may_be_read_with_braces(self):
        text = read("gate-pass-combined.yml").replace('"$PLAN_HAS_CHANGES"', '"${PLAN_HAS_CHANGES}"')
        self.assertEqual(findings(text, apply="deploy"), [])


class LongRunsOfSpaces(unittest.TestCase):
    def test_a_comment_is_stripped_and_a_hash_without_a_space_is_not_a_comment(self):
        for value, want in (("a # b", "a"), ("a\t# b", "a"), ("a#b", "a#b"), ("a#b # c", "a#b"), ("  a  ", "a"), ("# c", "# c"), ("", "")):
            with self.subTest(value=value):
                self.assertEqual(gate._strip_comment(value), want)

    def test_a_very_long_run_of_spaces_costs_one_pass(self):
        started = time.monotonic()
        self.assertEqual(gate._strip_comment("a" + " " * 100_000 + "# c"), "a")
        self.assertEqual(gate._strip_comment("a" + " " * 100_000 + "b"), "a" + " " * 100_000 + "b")
        padded = read("gate-pass.yml").replace("needs: [plan]", "needs: [plan]" + " " * 100_000 + "# c", 1)
        self.assertEqual(findings(padded), [])
        self.assertLess(time.monotonic() - started, 2)


class Command(unittest.TestCase):
    def run_main(self, text, *args):
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False, encoding="utf-8") as handle:
            handle.write(text)
        path = pathlib.Path(handle.name)
        self.addCleanup(path.unlink)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = gate.main(
                ["check-apply-gate.py", "--workflow", str(path), "--verdict-step", "noop", "--plan-file", PLAN_FILE, *args]
            )
        return status, out.getvalue()

    def test_a_passing_workflow_exits_zero(self):
        status, out = self.run_main(read("gate-pass.yml"), "--pairs", "plan:apply", "--summary-step", SUMMARY)
        self.assertEqual(status, 0, out)
        self.assertIn("ok:", out)

    def test_a_broken_workflow_exits_one_and_names_the_code_as_an_annotation(self):
        status, out = self.run_main(read("gate-fail-or.yml"), "--pairs", "plan:apply")
        self.assertEqual(status, 1)
        self.assertIn("::error file=", out)
        self.assertIn("GATE-IF-OR apply:", out)

    def test_every_pair_is_reported_not_just_the_first(self):
        status, out = self.run_main(read("gate-fail-or.yml"), "--pairs", "plan:apply nope:apply")
        self.assertEqual(status, 1)
        self.assertIn("GATE-IF-OR", out)
        self.assertIn("GATE-NO-JOB nope", out)

    def test_a_pair_that_is_not_plan_colon_apply_fails(self):
        for pairs in ("plan", "plan:", ":apply", "a:b:c", " "):
            with self.subTest(pairs=pairs):
                status, out = self.run_main(read("gate-pass.yml"), "--pairs", pairs)
                self.assertEqual(status, 1)
                self.assertIn("GATE-UNREADABLE", out)

    def test_a_missing_workflow_file_fails(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = gate.main(
                [
                    "check-apply-gate.py",
                    "--workflow",
                    "/nonexistent/x.yml",
                    "--pairs",
                    "plan:apply",
                    "--verdict-step",
                    "noop",
                    "--plan-file",
                    PLAN_FILE,
                ]
            )
        self.assertEqual(status, 1)
        self.assertIn("GATE-UNREADABLE", out.getvalue())

    def test_the_script_imports_on_python_3_9(self):
        # `X | None` annotations fail at import on 3.9 without this line.
        source = (HERE / "check-apply-gate.py").read_text(encoding="utf-8")
        self.assertIn("from __future__ import annotations", source)


PUSH = "github.event_name == 'push'"
MAIN = "github.ref == 'refs/heads/main'"
REQUIRED = (PUSH, MAIN)
REQUIRED_INPUT = "\n".join(REQUIRED)
PLAN_IF = "    if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n"
APPLY_IF = (
    "    if: >-\n"
    "      github.event_name == 'push' && github.ref == 'refs/heads/main' &&\n"
    "      needs.plan.outputs.has_changes != 'false'\n"
)
APPLY_IF_WITHOUT_PUSH = "    if: >-\n      github.ref == 'refs/heads/main' &&\n      needs.plan.outputs.has_changes != 'false'\n"
APPLY_IF_WITHOUT_MAIN = "    if: >-\n      github.event_name == 'push' &&\n      needs.plan.outputs.has_changes != 'false'\n"
ACTION_YML = HERE / "action.yml"


def swapped(text: str, old: str, new: str) -> str:
    """The text with one `if:` replaced; fails if the case no longer changes the fixture."""
    assert old in text, "the case no longer changes the fixture"
    return text.replace(old, new, 1)


def required_findings(text, operands=REQUIRED, plan_jobs=("plan",), apply_jobs=("apply",)):
    return gate.check_required_operands(gate.job_blocks(text), list(plan_jobs), list(apply_jobs), list(operands))


class RequiredOperands(unittest.TestCase):
    run_main = Command.run_main

    def run_with(self, text, *args, operands=REQUIRED_INPUT):
        return self.run_main(text, "--pairs", "plan:apply", "--required-operands", operands, *args)

    def assert_one_missing(self, found, job, operand):
        self.assertEqual([(item.code, item.job) for item in found], [("GATE-REQUIRED-OPERAND", job)], found)
        self.assertIn(f"`{operand}`", found[0].message)

    def test_a_caller_with_both_operands_on_both_jobs_passes(self):
        self.assertEqual(required_findings(read("gate-pass-operands.yml")), [])

    def test_the_new_passing_fixture_passes_every_other_check(self):
        status, out = self.run_main(read("gate-pass-operands.yml"), "--pairs", "plan:apply", "--summary-step", SUMMARY)
        self.assertEqual(status, 0, out)

    def test_an_apply_condition_wrapped_in_an_expression_block_passes(self):
        text = read("gate-pass-operands.yml")
        wrapped = swapped(text, APPLY_IF, "    if: ${{ " + PUSH + " && " + MAIN + " && needs.plan.outputs.has_changes != 'false' }}\n")
        self.assertEqual(required_findings(wrapped), [])
        plan = swapped(text, PLAN_IF, "    if: ${{ " + PUSH + " && " + MAIN + " }}\n")
        self.assertEqual(required_findings(plan), [])

    def test_a_plan_condition_with_an_extra_operand_passes(self):
        text = swapped(read("gate-pass-operands.yml"), PLAN_IF, PLAN_IF.rstrip("\n") + " && github.event.repository.is_template != true\n")
        self.assertEqual(required_findings(text), [])

    def test_a_plan_condition_ending_in_status_functions_passes(self):
        text = swapped(read("gate-pass-operands.yml"), PLAN_IF, PLAN_IF.rstrip("\n") + " && !failure() && !cancelled()\n")
        self.assertEqual(required_findings(text), [])

    def test_an_apply_condition_missing_one_operand_is_named_on_the_apply_job(self):
        text = read("gate-pass-operands.yml")
        for what, replacement, operand in (
            ("the push", APPLY_IF_WITHOUT_PUSH, PUSH),
            ("the branch", APPLY_IF_WITHOUT_MAIN, MAIN),
        ):
            with self.subTest(missing=what):
                found = required_findings(swapped(text, APPLY_IF, replacement))
                self.assert_one_missing(found, "apply", operand)
                self.assertNotIn(f"`{PUSH if operand == MAIN else MAIN}`", found[0].message)

    def test_a_plan_condition_missing_one_operand_is_named_on_the_plan_job(self):
        text = read("gate-pass-operands.yml")
        for what, replacement, operand in (
            ("the push", "    if: " + MAIN + "\n", PUSH),
            ("the branch", "    if: " + PUSH + "\n", MAIN),
        ):
            with self.subTest(missing=what):
                self.assert_one_missing(required_findings(swapped(text, PLAN_IF, replacement)), "plan", operand)

    def test_a_plan_job_with_no_condition_is_named_once_per_operand(self):
        found = required_findings(swapped(read("gate-pass-operands.yml"), PLAN_IF, ""))
        self.assertEqual([(item.code, item.job) for item in found], [("GATE-REQUIRED-OPERAND", "plan")] * 2)
        for item, operand in zip(found, REQUIRED):
            self.assertIn(f"`{operand}`", item.message)

    def test_an_apply_job_with_no_condition_is_named_once_per_operand(self):
        found = required_findings(swapped(read("gate-pass-operands.yml"), APPLY_IF, ""))
        self.assertEqual([(item.code, item.job) for item in found], [("GATE-REQUIRED-OPERAND", "apply")] * 2)
        for item, operand in zip(found, REQUIRED):
            self.assertIn(f"`{operand}`", item.message)

    def test_an_operand_only_inside_a_quoted_string_is_not_an_operand(self):
        text = read("gate-pass-operands.yml")
        quoted = PUSH + ' && env.NOTE == "x && ' + MAIN + '"'
        for job, old, new in (
            ("plan", PLAN_IF, "    if: " + quoted + "\n"),
            ("apply", APPLY_IF, "    if: >-\n      " + quoted + " &&\n      needs.plan.outputs.has_changes != 'false'\n"),
        ):
            with self.subTest(job=job):
                self.assert_one_missing(required_findings(swapped(text, old, new), operands=(MAIN,)), job, MAIN)

    def test_an_operand_only_inside_an_or_group_is_not_an_operand(self):
        text = read("gate-pass-operands.yml")
        grouped = "(" + MAIN + " || github.ref == 'refs/heads/dev')"
        apply_found = required_findings(
            swapped(text, APPLY_IF, "    if: >-\n      " + PUSH + " && " + grouped + " &&\n      needs.plan.outputs.has_changes != 'false'\n")
        )
        self.assert_one_missing(apply_found, "apply", MAIN)
        plan_found = required_findings(swapped(text, PLAN_IF, "    if: " + PUSH + " && " + grouped + "\n"))
        self.assertEqual({item.code for item in plan_found}, {"GATE-REQUIRED-OPERAND"})
        self.assertEqual({item.job for item in plan_found}, {"plan"})
        self.assertTrue(any(f"`{MAIN}`" in item.message for item in plan_found), plan_found)

    def test_a_reworded_operand_is_not_the_operand(self):
        text = read("gate-pass-operands.yml")
        dev = "github.ref == 'refs/heads/dev'"
        self.assert_one_missing(required_findings(swapped(text, PLAN_IF, "    if: " + PUSH + " && " + dev + "\n")), "plan", MAIN)
        self.assert_one_missing(required_findings(swapped(text, APPLY_IF, APPLY_IF_WITHOUT_MAIN.replace("      " + PUSH, "      " + PUSH + " && " + dev))), "apply", MAIN)

    def test_a_longer_operand_that_contains_the_required_one_is_not_accepted(self):
        text = read("gate-pass-operands.yml")
        for longer in ("github.ref == 'refs/heads/main2'", "!(" + MAIN + ")", "(" + MAIN + ")", MAIN + " == true", "x" + MAIN):
            with self.subTest(longer=longer):
                found = required_findings(swapped(text, PLAN_IF, "    if: " + PUSH + " && " + longer + "\n"))
                self.assert_one_missing(found, "plan", MAIN)

    def test_a_shorter_operand_that_the_condition_contains_is_not_accepted(self):
        found = required_findings(read("gate-pass-operands.yml"), operands=("github.event_name",))
        self.assertEqual([(item.code, item.job) for item in found], [("GATE-REQUIRED-OPERAND", "plan"), ("GATE-REQUIRED-OPERAND", "apply")])

    def test_whitespace_differences_do_not_change_the_match(self):
        text = read("gate-pass-operands.yml")
        spaced = swapped(text, PLAN_IF, "    if: github.event_name   ==\t'push'   &&  github.ref == 'refs/heads/main'  \n")
        self.assertEqual(required_findings(spaced), [])
        operands = ("  github.event_name \t== 'push'  ", "github.ref   ==   'refs/heads/main'")
        self.assertEqual(required_findings(text, operands=[" ".join(o.split()) for o in operands]), [])
        status, out = self.run_with(text, operands="\r\n".join(operands) + "\r\n")
        self.assertEqual(status, 0, out)

    def test_a_trailing_or_after_both_operands_is_rejected_on_the_plan_job(self):
        text = read("gate-pass-operands.yml")
        tails = (" && github.event.repository.is_template != true || true", " && github.event.repository.is_template != true || false")
        for tail in tails:
            with self.subTest(tail=tail):
                plan_if = PLAN_IF.rstrip("\n") + tail + "\n"
                changed = swapped(text, PLAN_IF, plan_if)
                self.assertIn(PUSH, gate.and_operands(gate.condition_of(plan_if.split("if: ", 1)[1])))
                self.assertIn(MAIN, gate.and_operands(gate.condition_of(plan_if.split("if: ", 1)[1])))
                found = required_findings(changed)
                self.assertEqual([(item.code, item.job) for item in found], [("GATE-REQUIRED-OPERAND", "plan")], found)
                self.assertIn("||", found[0].message)

    def test_an_or_in_the_plan_condition_is_not_the_apply_side_code(self):
        found = required_findings(swapped(read("gate-pass-operands.yml"), PLAN_IF, PLAN_IF.rstrip("\n") + " || true\n"))
        self.assertNotIn("GATE-IF-OR", {item.code for item in found})
        self.assertIn("GATE-REQUIRED-OPERAND", {item.code for item in found})

    def test_an_or_inside_quotes_in_the_plan_condition_is_not_rejected(self):
        text = swapped(read("gate-pass-operands.yml"), PLAN_IF, PLAN_IF.rstrip("\n") + " && github.actor != 'a||b'\n")
        self.assertEqual(required_findings(text), [])

    def test_an_or_in_the_apply_condition_is_still_the_apply_side_code(self):
        text = swapped(
            read("gate-pass-operands.yml"),
            "has_changes != 'false'\n    steps:",
            "has_changes != 'false' || true\n    steps:",
        )
        self.assertIn("GATE-IF-OR", codes(findings(text)))
        self.assertEqual(required_findings(text), [])

    def test_a_job_listed_in_two_pairs_is_named_once_per_operand(self):
        text = swapped(read("gate-pass-operands.yml"), APPLY_IF, APPLY_IF_WITHOUT_PUSH)
        found = required_findings(text, plan_jobs=("plan", "plan"), apply_jobs=("apply", "apply"))
        self.assert_one_missing(found, "apply", PUSH)

    def test_a_job_that_is_not_in_the_workflow_is_left_to_the_missing_job_check(self):
        text = read("gate-pass-operands.yml")
        self.assertEqual(required_findings(text, plan_jobs=("nope",), apply_jobs=("nope",)), [])
        status, out = self.run_main(text, "--pairs", "nope:apply", "--required-operands", REQUIRED_INPUT)
        self.assertEqual(status, 1)
        self.assertIn("GATE-NO-JOB nope", out)

    def test_the_input_is_one_operand_per_line_with_blank_lines_ignored(self):
        self.assertEqual(gate.parse_required_operands(""), [])
        self.assertEqual(gate.parse_required_operands("  \n\t\r\n \n"), [])
        self.assertEqual(gate.parse_required_operands(f"\n  {PUSH}  \r\n\n{MAIN}\n"), [PUSH, MAIN])
        self.assertEqual(gate.parse_required_operands("a ==\t'b'"), ["a == 'b'"])

    def test_a_listed_operand_is_kept_twice_not_deduped(self):
        self.assertEqual(gate.parse_required_operands(f"{PUSH}\n{PUSH}"), [PUSH, PUSH])

    def test_an_input_line_holding_a_top_level_and_is_unreadable(self):
        for line in (PUSH + " && " + MAIN, "a &&", "&& a", "a&&b"):
            with self.subTest(line=line):
                with self.assertRaises(gate.Unreadable):
                    gate.parse_required_operands(PUSH + "\n" + line)

    def test_an_and_inside_quotes_or_parentheses_in_an_input_line_is_allowed(self):
        for line in ("env.X == 'a && b'", "(" + PUSH + " && " + MAIN + ")", 'env.X == "a && b"'):
            with self.subTest(line=line):
                self.assertEqual(gate.parse_required_operands(line), [line])

    def test_an_input_line_holding_an_and_fails_the_run_as_unreadable(self):
        status, out = self.run_with(read("gate-pass-operands.yml"), operands=PUSH + " && " + MAIN)
        self.assertEqual(status, 1)
        self.assertIn("::error file=", out)
        self.assertIn("GATE-UNREADABLE", out)
        self.assertNotIn("ok:", out)

    def test_a_passing_workflow_with_the_input_exits_zero(self):
        status, out = self.run_with(read("gate-pass-operands.yml"))
        self.assertEqual(status, 0, out)
        self.assertIn("ok:", out)

    def test_a_failing_workflow_with_the_input_names_each_missing_operand(self):
        status, out = self.run_with(read("gate-fail-required-operand.yml"))
        self.assertEqual(status, 1)
        annotations = [line for line in out.splitlines() if line.startswith("::error")]
        self.assertEqual(len(annotations), 2, out)
        for annotation, operand in zip(annotations, REQUIRED):
            self.assertIn("GATE-REQUIRED-OPERAND apply:", annotation)
            self.assertIn(f"`{operand}`", annotation)
        self.assertNotIn("ok:", out)

    def test_a_job_listed_in_two_pairs_is_annotated_once_per_operand_by_the_command(self):
        status, out = self.run_main(
            read("gate-fail-required-operand.yml"), "--pairs", "plan:apply plan:apply", "--required-operands", REQUIRED_INPUT
        )
        self.assertEqual(status, 1)
        self.assertEqual(out.count("GATE-REQUIRED-OPERAND apply:"), 2, out)

    def test_the_failing_fixture_is_red_only_because_of_the_input(self):
        status, out = self.run_main(read("gate-fail-required-operand.yml"), "--pairs", "plan:apply", "--summary-step", SUMMARY)
        self.assertEqual(status, 0, out)
        self.assertIn("ok:", out)

    def test_an_empty_or_blank_input_switches_the_check_off(self):
        for operands in ("", "\n", " \t \r\n  \n"):
            with self.subTest(operands=operands):
                status, out = self.run_with(read("gate-fail-required-operand.yml"), operands=operands)
                self.assertEqual(status, 0, out)
                self.assertIn("ok:", out)

    def test_the_other_checks_still_fail_with_the_input_given(self):
        status, out = self.run_with(read("gate-fail-or.yml"))
        self.assertEqual(status, 1)
        self.assertIn("GATE-IF-OR apply:", out)

    def test_the_action_passes_the_input_only_through_env(self):
        lines = ACTION_YML.read_text(encoding="utf-8").splitlines()
        used = [line for line in lines if "inputs." in line]
        self.assertIn("        REQUIRED_OPERANDS: ${{ inputs.required-operands }}", used)
        for line in used:
            self.assertRegex(line, r"^        [A-Z_]+: \$\{\{ inputs\.[a-z-]+ \}\}$")
        self.assertIn('--required-operands "$REQUIRED_OPERANDS"', "\n".join(lines))


HAS = "needs.plan.outputs.has_changes != 'false'"
PLAN_OK = "needs.plan.result == 'success'"
NOT_FAILED = "!failure()"
NOT_CANCELLED = "!cancelled()"


def apply_with(*operands: str, needs: str = "needs: [plan]") -> str:
    """The passing fixture with the apply job's `if:` rebuilt from these operands."""
    text = read("gate-pass.yml")
    text = swapped(text, "needs: [plan]", needs)
    return swapped(text, APPLY_IF, "    if: >-\n      " + " &&\n      ".join(operands) + "\n")


def status_codes(*operands: str, needs: str = "needs: [plan]") -> set[str]:
    return codes(findings(apply_with(*operands, needs=needs)))


class StatusFunctions(unittest.TestCase):
    """An apply may name `!failure()` and `!cancelled()`, and only beside its own plan's
    `result == 'success'` with the plan in `needs`. Any other status function lets a failed
    or skipped plan start the apply, where an unset verdict reads as 'ask'."""

    BASE = (PUSH, MAIN)
    run_main = Command.run_main

    def test_an_apply_with_no_status_function_still_passes(self):
        self.assertEqual(status_codes(*self.BASE, HAS), set())

    def test_both_negated_status_functions_beside_the_plan_result_pass(self):
        for operands in (
            (*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED),
            (NOT_FAILED, NOT_CANCELLED, *self.BASE, PLAN_OK, HAS),
            (*self.BASE, NOT_CANCELLED, PLAN_OK, NOT_FAILED, HAS),
            (*self.BASE, HAS, PLAN_OK, NOT_FAILED, NOT_CANCELLED, NOT_FAILED),
        ):
            with self.subTest(operands=operands):
                self.assertEqual(status_codes(*operands), set())

    def test_the_plan_may_be_one_of_several_needs_and_may_be_written_as_a_block_list(self):
        full = (*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)
        for needs in ("needs: [setup, plan]", "needs: plan", "needs:\n      - plan"):
            with self.subTest(needs=needs):
                self.assertEqual(status_codes(*full, needs=needs), set())

    def test_a_success_call_is_a_status_function_and_is_refused(self):
        self.assertIn("GATE-IF-STATUS", status_codes(*self.BASE, HAS, "success()"))

    def test_the_condition_in_an_expression_block_passes(self):
        text = apply_with(*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)
        wrapped = text.replace("    if: >-\n      ", "    if: ${{ ", 1).replace("!cancelled()\n    steps:", "!cancelled() }}\n    steps:", 1)
        self.assertIn("${{ ", wrapped)
        self.assertEqual(findings(wrapped), [])

    def test_the_command_passes_a_workflow_that_uses_them(self):
        text = apply_with(*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)
        status, out = self.run_main(text, "--pairs", "plan:apply", "--summary-step", SUMMARY)
        self.assertEqual(status, 0, out)

    # (what is broken, the operands the apply carries)
    REFUSED = (
        ("only `!failure()`", (*BASE, PLAN_OK, HAS, NOT_FAILED)),
        ("only `!cancelled()`", (*BASE, PLAN_OK, HAS, NOT_CANCELLED)),
        ("both, without the plan's result", (*BASE, HAS, NOT_FAILED, NOT_CANCELLED)),
        ("both, with another job's result in place of the plan's", (*BASE, "needs.other.result == 'success'", HAS, NOT_FAILED, NOT_CANCELLED)),
        ("both, with a result that is not exactly success", (*BASE, "needs.plan.result != 'failure'", HAS, NOT_FAILED, NOT_CANCELLED)),
        ("both, with the result compared to skipped", (*BASE, "needs.plan.result == 'skipped'", HAS, NOT_FAILED, NOT_CANCELLED)),
        ("both, with the plan's result in a group", (*BASE, "(" + PLAN_OK + ")", HAS, NOT_FAILED, NOT_CANCELLED)),
        ("always()", (*BASE, PLAN_OK, HAS, "always()")),
        ("always() beside both negations", (*BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED, "always()")),
        ("a negated always()", (*BASE, PLAN_OK, HAS, "!always()")),
        ("a bare failure()", (*BASE, PLAN_OK, HAS, "failure()", NOT_CANCELLED)),
        ("a bare cancelled()", (*BASE, PLAN_OK, HAS, NOT_FAILED, "cancelled()")),
        ("a negated success()", (*BASE, PLAN_OK, HAS, "!success()")),
        ("a negated success() in a group", (*BASE, PLAN_OK, HAS, "!(success())")),
        ("a negated success() with no plan result", (*BASE, HAS, "!success()")),
        ("the negations in a group", (*BASE, PLAN_OK, HAS, "(!failure() && !cancelled())")),
        ("a spaced negation", (*BASE, PLAN_OK, HAS, "! failure()", NOT_CANCELLED)),
        ("an upper-case ALWAYS()", (*BASE, HAS, "ALWAYS()")),
        ("a mixed-case Failure()", (*BASE, HAS, "Failure()", NOT_CANCELLED)),
        ("a status function inside another call", (*BASE, HAS, "format('{0}', always())")),
        ("a status function compared with a value", (*BASE, PLAN_OK, HAS, "failure() == false", NOT_CANCELLED)),
    )

    def test_each_refused_shape_is_named(self):
        for what, operands in self.REFUSED:
            with self.subTest(what=what):
                self.assertIn("GATE-IF-STATUS", status_codes(*operands))

    def test_the_plan_must_be_in_needs(self):
        self.assertIn("GATE-IF-STATUS", status_codes(*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED, needs="needs: [setup]"))
        self.assertIn("GATE-NEEDS", status_codes(*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED, needs="needs: [setup]"))

    def test_an_or_is_still_named_beside_allowed_operands(self):
        for what, operands in (
            ("after the negations", (*self.BASE, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED + " || true")),
            ("after the plan result", (*self.BASE, PLAN_OK + " || true", HAS, NOT_FAILED, NOT_CANCELLED)),
            ("in front of the whole condition", ("true || " + PUSH, MAIN, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)),
        ):
            with self.subTest(what=what):
                self.assertIn("GATE-IF-OR", status_codes(*operands))

    def test_an_or_appended_to_the_has_changes_operand_is_named(self):
        for tail in (" || true", " || always()", " || needs.plan.result == 'failure'"):
            with self.subTest(tail=tail):
                found = status_codes(*self.BASE, PLAN_OK, HAS + tail, NOT_FAILED, NOT_CANCELLED)
                self.assertIn("GATE-IF-OR", found)
                self.assertIn("GATE-IF-OPERAND", found)
        self.assertIn("GATE-IF-OR", status_codes(*self.BASE, HAS + " || true"))

    def test_the_has_changes_operand_is_still_required_beside_the_negations(self):
        self.assertIn("GATE-IF-OPERAND", status_codes(*self.BASE, PLAN_OK, NOT_FAILED, NOT_CANCELLED))
        self.assertIn("GATE-IF-OPERAND", status_codes(*self.BASE, PLAN_OK, "needs.plan.outputs.has_changes == 'true'", NOT_FAILED, NOT_CANCELLED))

    def test_a_status_function_named_in_a_quoted_string_is_read_as_one(self):
        # Not a call, but a quote that a splitter misreads would hide a real one, so the
        # strict reading applies and this operand is not one of the allowed shapes.
        self.assertIn("GATE-IF-STATUS", status_codes(*self.BASE, HAS, "github.actor != 'always()'"))

    def test_the_command_names_a_refused_apply(self):
        text = apply_with(*self.BASE, HAS, NOT_FAILED, NOT_CANCELLED)
        status, out = self.run_main(text, "--pairs", "plan:apply")
        self.assertEqual(status, 1)
        self.assertIn("GATE-IF-STATUS apply:", out)



class StatusShapes(unittest.TestCase):
    """With a status function anywhere in an apply's `if:`, every `&&` operand must be one of a short
    list of exact shapes; no bracket, group, function, nested quote or `||` is read at all, because
    GitHub reads the whole condition and a splitter that models its grammar will miss a form."""

    ALLOWED = (PUSH, MAIN, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)

    def refused(self, *operands: str) -> None:
        self.assertIn("GATE-IF-STATUS", status_codes(*operands), operands)

    def test_the_reviewers_index_form_hiding_the_required_operands_is_refused(self):
        self.refused(PUSH, "!github.event[0", PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED, "0]")

    def test_the_reviewers_index_form_hiding_only_the_plan_result_is_refused(self):
        self.refused(PUSH, MAIN, HAS, NOT_FAILED, NOT_CANCELLED, "github.event[0", PLAN_OK, "0]")

    def test_forms_in_the_same_spirit_are_refused(self):
        tail = (PUSH, MAIN, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)
        for what, operands in (
            ("an index around the pair", (PUSH, "github.event[0", PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED, "1]")),
            ("an index in a string key", (*tail, "github.event['a'] == 'b'")),
            ("an object filter", (*tail, "github.event.commits.*.id")),
            ("an object filter as the whole of an operand", (*tail, "github.event.*")),
            ("format()", (*tail, "format('{0}', 'x')")),
            ("fromJSON()", (*tail, "fromJSON('true')")),
            ("contains()", (*tail, "contains(github.ref, 'main')")),
            ("a function the shapes do not list, beside every status function", (*tail, "startsWith(github.ref, 'refs/')")),
            ("a group around another operand", (*tail, "(github.actor == 'a')")),
            ("a nested expression block", (*tail, "${{ true }}")),
            ("a nested expression block around the pair", (PUSH, MAIN, HAS, "${{ !failure() && !cancelled() }}")),
            ("a quoted string holding an and", (PUSH, MAIN, HAS, NOT_FAILED, NOT_CANCELLED, "github.actor == 'a && needs.plan.result == ''success'''")),
            ("a quoted string holding the plan result", (PUSH, MAIN, HAS, NOT_FAILED, NOT_CANCELLED, "github.actor == '" + PLAN_OK + "'")),
            ("a doubled quote in a string", (*tail, "github.actor == 'it''s'")),
            ("a double-quoted string", (*tail, 'github.actor == "a"')),
            ("a trailing comment in the condition", (PUSH, MAIN, PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED + " # always true")),
            ("a newline inside a string", (*tail, "github.actor == 'a\n      && b'")),
            ("an empty operand", (*tail, "")),
            ("a bare literal", (*tail, "true")),
            ("a number operand", (*tail, "1")),
            ("a negated comparison", (*tail, "!(github.actor == 'a')")),
            ("an or", (*tail, "github.actor == 'a' || true")),
            ("another job's has_changes", (*tail, "needs.other.outputs.has_changes != 'false'")),
            ("the plan's result with no quotes", (PUSH, MAIN, "needs.plan.result == success", HAS, NOT_FAILED, NOT_CANCELLED)),
            ("a deeper github path", (*tail, "github.event.head_commit.message == 'x'")),
            ("a bare failure() beside the pair", (*tail, "failure()")),
            ("a bare cancelled() beside the pair", (*tail, "cancelled()")),
            ("another job's result as an extra operand", (*tail, "needs.other.result == 'success'")),
            ("a string holding a bracket", (*tail, "github.actor == 'a[0]'")),
            ("a string holding an expression block", (*tail, "github.actor == '${{ x }}'")),
            ("a string holding an or", (*tail, "github.actor == 'a || b'")),
        ):
            with self.subTest(what=what):
                self.refused(*operands)

    def test_every_status_function_spelling_switches_the_strict_reading_on(self):
        for call in ("always()", "ALWAYS()", "Failure ()", "cancelled\t()", "SUCCESS()"):
            with self.subTest(call=call):
                self.refused(PUSH, MAIN, HAS, "contains(github.ref, 'main')", call)

    def test_the_shapes_the_callers_use_are_accepted_beside_the_pair(self):
        for operand in (
            "github.event.repository.is_template != true",
            "github.event_name == 'push'",
            "github.ref == 'refs/heads/main'",
            "github.repository == 'branchLeft/shared-infra'",
            "needs.plan.outputs.flag == 'true'",
            "needs.plan.outputs.flag != 'false'",
        ):
            with self.subTest(operand=operand):
                self.assertEqual(status_codes(*self.ALLOWED, operand), set())

    def test_a_condition_with_no_status_function_is_not_held_to_the_shapes(self):
        # Exactly today's reading: an extra operand of any form passes when no status function is named.
        for operand in ("github.event.repository.is_template != true", "contains(github.ref, 'main')", "github.actor == 'a[b'"):
            with self.subTest(operand=operand):
                self.assertEqual(status_codes(PUSH, MAIN, HAS, operand), set())

    def test_the_whole_value_expression_block_is_unwrapped_before_the_shapes_are_read(self):
        text = apply_with(*self.ALLOWED)
        wrapped = text.replace("    if: >-\n      ", "    if: ${{ ", 1).replace("!cancelled()\n    steps:", "!cancelled() }}\n    steps:", 1)
        self.assertIn("${{ ", wrapped)
        self.assertEqual(findings(wrapped), [])


DISPATCH = "contains(fromJSON('[\"push\",\"workflow_dispatch\"]'), github.event_name)"


def dispatch_status_codes(*operands: str, asked=(DISPATCH, MAIN), needs: str = "needs: [plan]") -> set[str]:
    """The status-function apply with these operands, checked with the given required operands."""
    text = apply_with(*operands, needs=needs)
    return codes(gate.check_pair(gate.job_blocks(text), "plan", "apply", "noop", None, tuple(asked)))


class DispatchOperand(unittest.TestCase):
    """A status-function apply may name the push-or-dispatch operand in place of the push
    operand, and only when the caller lists that exact text in required-operands. The
    required ref and plan-result operands stay as they are."""

    RESULT_AND_NEGATIONS = (PLAN_OK, HAS, NOT_FAILED, NOT_CANCELLED)
    run_main = Command.run_main

    def test_the_exact_operand_is_accepted_when_asked_for(self):
        self.assertEqual(dispatch_status_codes(DISPATCH, MAIN, *self.RESULT_AND_NEGATIONS), set())

    def test_the_exact_operand_is_refused_when_not_asked_for(self):
        self.assertIn("GATE-IF-STATUS", dispatch_status_codes(DISPATCH, MAIN, *self.RESULT_AND_NEGATIONS, asked=()))

    def test_the_list_may_be_spaced_after_each_comma_when_asked_for(self):
        spaced = "contains(fromJSON('[\"push\", \"workflow_dispatch\"]'), github.event_name)"
        self.assertEqual(dispatch_status_codes(spaced, MAIN, *self.RESULT_AND_NEGATIONS, asked=(spaced, MAIN)), set())
        self.assertIn("GATE-IF-STATUS", dispatch_status_codes(spaced, MAIN, *self.RESULT_AND_NEGATIONS, asked=(MAIN,)))

    def test_the_push_operand_is_still_accepted_whether_or_not_dispatch_is_asked_for(self):
        self.assertEqual(dispatch_status_codes(PUSH, MAIN, *self.RESULT_AND_NEGATIONS, asked=()), set())
        self.assertEqual(dispatch_status_codes(PUSH, MAIN, *self.RESULT_AND_NEGATIONS), set())

    VARIANTS = (
        ("pull_request added", "contains(fromJSON('[\"push\",\"workflow_dispatch\",\"pull_request\"]'), github.event_name)"),
        ("schedule added", "contains(fromJSON('[\"push\",\"workflow_dispatch\",\"schedule\"]'), github.event_name)"),
        ("merge_group added", "contains(fromJSON('[\"push\",\"workflow_dispatch\",\"merge_group\"]'), github.event_name)"),
        ("only workflow_dispatch", "contains(fromJSON('[\"workflow_dispatch\"]'), github.event_name)"),
        ("order reversed", "contains(fromJSON('[\"workflow_dispatch\",\"push\"]'), github.event_name)"),
        ("double quotes around the list", 'contains(fromJSON("[\\"push\\",\\"workflow_dispatch\\"]"), github.event_name)'),
        ("another context than github.event_name", "contains(fromJSON('[\"push\",\"workflow_dispatch\"]'), github.ref)"),
        ("another function", "startsWith(fromJSON('[\"push\",\"workflow_dispatch\"]'), github.event_name)"),
        ("negated", "!contains(fromJSON('[\"push\",\"workflow_dispatch\"]'), github.event_name)"),
        ("with an or", DISPATCH + " || true"),
        ("with an or in front", "true || " + DISPATCH),
    )

    def test_each_refused_variant_is_named_when_dispatch_is_asked_for(self):
        for what, operand in self.VARIANTS:
            with self.subTest(what=what):
                found = dispatch_status_codes(operand, MAIN, *self.RESULT_AND_NEGATIONS)
                self.assertIn("GATE-IF-STATUS", found, found)

    def test_a_variant_with_an_or_is_also_named_as_an_or(self):
        self.assertIn("GATE-IF-OR", dispatch_status_codes(DISPATCH + " || true", MAIN, *self.RESULT_AND_NEGATIONS))
        self.assertIn("GATE-IF-OR", dispatch_status_codes("true || " + DISPATCH, MAIN, *self.RESULT_AND_NEGATIONS))

    def test_a_missing_ref_is_still_named_with_the_new_form(self):
        text = apply_with(DISPATCH, *self.RESULT_AND_NEGATIONS)
        required = required_findings(text, operands=(DISPATCH, MAIN), plan_jobs=(), apply_jobs=("apply",))
        self.assertEqual([(item.code, item.job) for item in required], [("GATE-REQUIRED-OPERAND", "apply")], required)
        self.assertIn(f"`{MAIN}`", required[0].message)

    def test_a_missing_plan_result_is_still_named_with_the_new_form(self):
        self.assertIn("GATE-IF-STATUS", dispatch_status_codes(DISPATCH, MAIN, HAS, NOT_FAILED, NOT_CANCELLED))

    def test_the_command_passes_a_caller_that_names_the_new_operand_on_both_jobs(self):
        text = read("gate-pass-operands.yml").replace(PUSH, DISPATCH)
        status, out = self.run_main(
            text, "--pairs", "plan:apply", "--summary-step", SUMMARY, "--required-operands", DISPATCH + "\n" + MAIN
        )
        self.assertEqual(status, 0, out)

    def test_the_command_refuses_the_new_operand_when_the_input_does_not_name_it(self):
        text = read("gate-pass-operands.yml").replace(PUSH, DISPATCH)
        status, out = self.run_main(text, "--pairs", "plan:apply", "--required-operands", MAIN)
        self.assertEqual(status, 0, out)
        status, out = self.run_main(text, "--pairs", "plan:apply", "--required-operands", PUSH + "\n" + MAIN)
        self.assertEqual(status, 1, out)
        self.assertIn("GATE-REQUIRED-OPERAND", out)


SABOTAGED = "CHECK_APPLY_GATE_SABOTAGED"


@unittest.skipIf(os.environ.get(SABOTAGED), "running inside a sabotaged copy")
class DispatchSabotage(unittest.TestCase):
    """Each half of the push-or-dispatch rule is broken in a copy of this action; the
    DispatchOperand tests must go red by assertion, naming the half that was broken."""

    def red_when(self, control: str, broken: str) -> set[str]:
        with tempfile.TemporaryDirectory(prefix="check-apply-gate-sabotage-") as tmp:
            actions = pathlib.Path(tmp, ".github", "actions")
            for each in (HERE.name, "_testing"):
                shutil.copytree(HERE.parent / each, actions / each, ignore=shutil.ignore_patterns("__pycache__"))
            script = actions / HERE.name / "check-apply-gate.py"
            text = script.read_text(encoding="utf-8")
            self.assertEqual(text.count(control), 1, "the control moved: update the sabotage")
            script.write_text(text.replace(control, broken), encoding="utf-8")
            red = subprocess.run(
                [sys.executable, str(actions / HERE.name / pathlib.Path(__file__).name), "-v", "DispatchOperand"],
                capture_output=True,
                text=True,
                env={**os.environ, SABOTAGED: "1"},
                check=False,
            )
        self.assertNotEqual(red.returncode, 0, red.stderr)
        self.assertNotIn("ERROR:", red.stderr)
        return set(re.findall(r"^FAIL: (\w+) ", red.stderr, re.MULTILINE))

    def test_dropping_the_asked_for_half_goes_red(self):
        failed = self.red_when(" and any(_without_whitespace(a) == wanted for a in asked)", "")
        self.assertIn("test_the_exact_operand_is_refused_when_not_asked_for", failed)

    def test_dropping_the_exact_text_half_goes_red(self):
        failed = self.red_when("_without_whitespace(operand) == wanted and any(", "any(")
        self.assertIn("test_each_refused_variant_is_named_when_dispatch_is_asked_for", failed)


if __name__ == "__main__":
    unittest.main()
