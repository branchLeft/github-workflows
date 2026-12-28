"""The apply job's own copy of the gate's steps: each rule it holds, broken on its own."""

from __future__ import annotations

from ..files import GATED_APPLY
from ..model import Case, Edit, Suite
from ..suites import SETTLED_HOSTS
from ..text import in_copy

APPLY_CONCLUDES = Suite("ApplyConcludesRunTests")

CASES: list[Case] = [
    Case(
        "apply copy keeps a failed plan host's apply green",
        [in_copy(GATED_APPLY, "apply", '"" | 0) ;;', '"" | 0) ;;\n                *) ;;')],
        [APPLY_CONCLUDES("test_a_plan_that_skipped_a_failed_host_leaves_the_apply_red_and_still_names_the_hosts_that_passed")],
    ),
    Case(
        "apply copy drops the lint expectation of a delivery",
        [in_copy(GATED_APPLY, "apply", 'true) expect lint "$LINT" success ;;', "true) ;;")],
        [APPLY_CONCLUDES("test_the_two_require_copies_judge_every_scenario_alike")],
    ),
    Case(
        "apply copy drops the shard expectation of a delivery",
        [in_copy(GATED_APPLY, "apply", 'true) expect shard "$SHARD" success ;;', "true) ;;")],
        [APPLY_CONCLUDES("test_the_two_require_copies_judge_every_scenario_alike")],
    ),
    Case(
        "apply copy names a clean host whose apply failed",
        [in_copy(GATED_APPLY, "apply", 'if [ "$APPLY" != skipped ] && printf', "if false && printf")],
        [APPLY_CONCLUDES("test_one_failed_apply_is_red_and_names_only_the_hosts_that_passed")],
    ),
    Case(
        "apply copy names an applied host the plan did not choose",
        [in_copy(GATED_APPLY, "apply", 'grep -qxF -- "$name" || continue', "true")],
        [APPLY_CONCLUDES("test_the_two_settle_copies_name_the_same_hosts_in_every_scenario")],
    ),
    Case(
        "apply copy concludes a cancelled job",
        [in_copy(GATED_APPLY, "apply", '&& [ "$JOB_STATUS" != cancelled ]; then', "; then")],
        [APPLY_CONCLUDES("test_an_apply_that_dies_before_its_last_steps_concludes_nothing_and_the_gate_job_runs_red")],
    ),
    Case(
        "apply copy concludes when its settle step did not succeed",
        [in_copy(GATED_APPLY, "apply", '[ "$SETTLE" = success ] && ', "")],
        [APPLY_CONCLUDES("test_an_apply_that_dies_before_its_last_steps_concludes_nothing_and_the_gate_job_runs_red")],
    ),
    Case(
        "apply copy never writes the conclusion",
        [in_copy(GATED_APPLY, "apply", 'echo "concluded=true" >> "$GITHUB_OUTPUT"', "true")],
        [APPLY_CONCLUDES("test_an_apply_that_ran_clean_concludes_green_names_its_hosts_and_the_gate_job_is_skipped")],
    ),
    Case(
        "the gate job runs whatever the apply concluded",
        [Edit(GATED_APPLY, "    if: ${{ always() && needs.apply.outputs.concluded != 'true' }}\n", "    if: always()\n")],
        [APPLY_CONCLUDES("test_the_gate_job_is_skipped_only_when_the_apply_concluded_and_the_workflow_outputs_keep_empty_answers")],
    ),
    Case(
        "the settled hosts output takes the gate job's value when the apply concluded",
        [Edit(GATED_APPLY, "${{ fromJSON(jobs.apply.outputs.concluded == 'true' && format('{{\"v\":\"{0}\"}}', jobs.apply.outputs.settled_hosts)",
              "${{ fromJSON(jobs.apply.outputs.concluded != 'true' && format('{{\"v\":\"{0}\"}}', jobs.apply.outputs.settled_hosts)")],
        [SETTLED_HOSTS("test_the_step_runs_on_every_way_out_and_the_workflow_outputs_are_the_gate_jobs")],
    ),
    Case(
        "the gate job's copy keeps a failed plan host's gate green",
        [in_copy(GATED_APPLY, "checks", '"" | 0) ;;', '"" | 0) ;;\n                *) ;;')],
        [APPLY_CONCLUDES("test_the_two_require_copies_judge_every_scenario_alike")],
    ),
]
