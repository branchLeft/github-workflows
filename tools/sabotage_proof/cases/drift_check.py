"""The drift workflow: what it may hold, what its guard refuses, and when its alert runs."""

from __future__ import annotations

from ..files import DRIFT_CHECK
from ..model import Case, Edit
from ..suites import ALERT, DRIFT_GUARD, STRUCTURE
from ..text import indented

CASES: list[Case] = [
    Case(
        "apply key passed in the drift workflow",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    fail-on-changes: 'true'
                    """,
                    10,
                ),
                indented(
                    r"""
                    fail-on-changes: 'true'
                    apply-key: ${{ secrets.ssh_apply_key }}
                    """,
                    10,
                ),
            ),
        ],
        [
            STRUCTURE("test_the_drift_workflow_takes_the_declared_inputs_and_three_required_secrets_and_no_apply_key"),
            STRUCTURE("test_the_drift_workflow_is_two_jobs_and_the_key_job_never_applies"),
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
                    environment: ${{ inputs.environment }}
                    """,
                    4,
                ),
                indented(
                    r"""
                    timeout-minutes: ${{ inputs.check-timeout-minutes }}
                    """,
                    4,
                ),
            ),
        ],
        [STRUCTURE("test_the_drift_workflow_is_two_jobs_and_the_key_job_never_applies")],
    ),
    Case(
        "drift job hard-codes the apply environment",
        [Edit(DRIFT_CHECK, "    environment: ${{ inputs.environment }}\n", "    environment: production\n")],
        [STRUCTURE("test_the_drift_workflow_is_two_jobs_and_the_key_job_never_applies")],
    ),
    Case(
        "environment on the drift alert job",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    name: Open or update the drift issue
                    """,
                    4,
                ),
                indented(
                    r"""
                    name: Open or update the drift issue
                    environment: production
                    """,
                    4,
                ),
            ),
        ],
        [STRUCTURE("test_the_drift_workflow_is_two_jobs_and_the_key_job_never_applies")],
    ),
    Case(
        "drift guard drops the environment name check",
        [
            Edit(
                DRIFT_CHECK,
                indented(
                    r"""
                    [[ "$ENVIRONMENT" =~ $environment_re ]] \
                      || fail "The environment input must name a deployment environment: letters, digits, dot, underscore and dash, at most 64 characters."
                    """,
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
]
