"""The drift workflow: what it may hold and what its guard refuses."""

from __future__ import annotations

from ..files import DRIFT_CHECK
from ..model import Case, Edit
from ..suites import DRIFT_GUARD, STRUCTURE
from ..text import indented

CASES: list[Case] = [
    Case(
        "apply key passed in the drift workflow",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    fail-on-changes: 'true'""",
                    10,
                ),
                indented(
                    r"""
                    fail-on-changes: 'true'
                    apply-key: ${{ secrets.ssh_apply_key }}""",
                    10,
                ),
            ),
        ],
        [
            STRUCTURE("test_the_drift_workflow_takes_the_declared_inputs_and_three_required_secrets_and_no_apply_key"),
            STRUCTURE("test_the_drift_workflow_is_one_job_and_it_never_applies_and_opens_no_issue"),
        ],
    ),
    Case(
        "environment key deleted from the drift job",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    timeout-minutes: ${{ inputs.check-timeout-minutes }}
                    # The environment that holds the check key and the host list. Its
                    # deployment-branch policy (the default branch only) is what keeps them from
                    # a job on any other branch, which the guard step below cannot, because the
                    # environment is read before any step runs.
                    environment: ${{ inputs.environment }}""",
                    4,
                ),
                indented(
                    r"""
                    timeout-minutes: ${{ inputs.check-timeout-minutes }}""",
                    4,
                ),
            ),
        ],
        [STRUCTURE("test_the_drift_workflow_is_one_job_and_it_never_applies_and_opens_no_issue")],
    ),
    Case(
        "drift job hard-codes the apply environment",
        [Edit(DRIFT_CHECK, "    environment: ${{ inputs.environment }}\n", "    environment: production\n")],
        [STRUCTURE("test_the_drift_workflow_is_one_job_and_it_never_applies_and_opens_no_issue")],
    ),
    Case(
        "drift guard drops the environment name check",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r'''
                    [[ "$ENVIRONMENT" =~ $environment_re ]] \
                      || fail "The environment input must name a deployment environment: letters, digits, dot, underscore and dash, at most 64 characters."''',
                    10,
                ),
                "",
            ),
        ],
        [DRIFT_GUARD("test_every_other_event_branch_fork_commit_or_label_is_refused_and_flagged_as_a_refusal")],
    ),
    Case(
        "a drift secret is required again",
        [
            Edit(
                DRIFT_CHECK,
                "The known_hosts lines of the hosts. Store it as a secret of the\n"
                + indented("environment, or pass it from the caller. Empty, the check refuses.\n", 10)
                + "        required: false\n",
                "The known_hosts lines of the hosts. Store it as a secret of the\n"
                + indented("environment, or pass it from the caller. Empty, the check refuses.\n", 10)
                + "        required: true\n",
            ),
        ],
        [STRUCTURE("test_the_drift_workflow_takes_the_declared_inputs_and_three_required_secrets_and_no_apply_key")],
    ),
    Case(
        "drift guard accepts every event",
        [Edit(DRIFT_CHECK, indented("schedule | workflow_dispatch) ;;", 12), indented("*) ;;", 12))],
        [DRIFT_GUARD("test_every_other_event_branch_fork_commit_or_label_is_refused_and_flagged_as_a_refusal")],
    ),
    Case(
        "drift guard drops the fork check",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r'''
                    [ "$IS_FORK" = false ] || fail "The drift check runs only in the repository itself, never in a fork."''',
                    10,
                ),
                "",
            ),
        ],
        [DRIFT_GUARD("test_every_other_event_branch_fork_commit_or_label_is_refused_and_flagged_as_a_refusal")],
    ),
    Case(
        "write permission on the drift job",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    permissions:
                      actions: read
                      contents: read""",
                    4,
                ),
                indented(
                    r"""
                    permissions:
                      actions: read
                      contents: write""",
                    4,
                ),
            ),
        ],
        [STRUCTURE("test_no_permission_to_write_is_granted_and_no_step_opens_an_issue")],
    ),
    Case(
        "host-shaped pattern added to the drift guard",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    sha_re='^[0-9a-f]{40}$'
                    label_re=""",
                    10,
                ),
                indented(
                    r"""
                    host_re='^[a-z_][a-z0-9_-]{0,31}@'
                    sha_re='^[0-9a-f]{40}$'
                    label_re=""",
                    10,
                ),
            ),
        ],
        [STRUCTURE("test_the_host_list_is_validated_in_the_action_and_nowhere_else")],
    ),
    Case(
        "check timeout range not validated in the drift guard",
        [Edit(DRIFT_CHECK, '{ [ "$CHECK_TIMEOUT" -ge 10 ] && [ "$CHECK_TIMEOUT" -le 350 ]; } \\\n', "true \\\n")],
        [DRIFT_GUARD("test_every_other_event_branch_fork_commit_or_label_is_refused_and_flagged_as_a_refusal")],
    ),
    Case(
        "hosts given the whole job bound",
        [
            Edit(
                DRIFT_CHECK,
                'echo "budget=$((CHECK_TIMEOUT - 5))"',
                'echo "budget=$((CHECK_TIMEOUT))"',
            ),
        ],
        [DRIFT_GUARD("test_the_hosts_get_five_minutes_less_than_the_job_bound")],
    ),
    Case(
        "drift job given no total time",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    total-timeout: ${{ steps.guard.outputs.budget }}""",
                    10,
                ),
                "",
            ),
        ],
        [STRUCTURE("test_the_drift_job_is_bounded_by_the_caller_input_and_gives_the_hosts_less_than_that")],
    ),
    Case(
        "issues: write granted to the drift job",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    permissions:
                      actions: read
                      contents: read""",
                    4,
                ),
                indented(
                    r"""
                    permissions:
                      actions: read
                      contents: read
                      issues: write""",
                    4,
                ),
            ),
        ],
        [STRUCTURE("test_no_permission_to_write_is_granted_and_no_step_opens_an_issue")],
    ),
    Case(
        "a step that opens an issue added to the drift job",
        [
            Edit(
                DRIFT_CHECK,
                'echo "The shared actions are at $head."',
                'echo "The shared actions are at $head."\n          gh issue create --title drift --body drift',
            ),
        ],
        [STRUCTURE("test_no_permission_to_write_is_granted_and_no_step_opens_an_issue")],
    ),
    Case(
        "drift job does not pass the jump key",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    jump-key: ${{ secrets.ssh_jump_key }}""",
                    10,
                ),
                "",
            ),
        ],
        [STRUCTURE("test_the_drift_workflow_is_one_job_and_it_never_applies_and_opens_no_issue")],
    ),
    Case(
        "drift jump secrets declared as required",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                      line goes in ssh_known_hosts.
                    required: false""",
                    8,
                ),
                indented(
                    r"""
                      line goes in ssh_known_hosts.
                    required: true""",
                    8,
                ),
            ),
        ],
        [
            STRUCTURE("test_both_workflows_declare_the_two_jump_secrets_as_optional_and_say_both_or_neither"),
            STRUCTURE("test_the_drift_workflow_takes_the_declared_inputs_and_three_required_secrets_and_no_apply_key"),
        ],
    ),
    Case(
        "drift guard: passed output never written",
        [Edit(DRIFT_CHECK, '            echo "passed=true"\n', "")],
        [DRIFT_GUARD("test_a_schedule_and_a_manual_run_on_the_default_branch_pass_and_say_so")],
    ),
]
