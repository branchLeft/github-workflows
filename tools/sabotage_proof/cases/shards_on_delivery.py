"""run-shards-on-delivery: no shard on a delivery, lint always, and a gate that still reads every job."""

from __future__ import annotations

from ..files import GATED_APPLY
from ..model import Case, Edit
from ..suites import GATE, RERUN_DECISION, SKIP_RERUN_DECLARATION
from ..text import indented

CASES: list[Case] = [
    Case(
        "gate ignores lint when the shards were skipped on a delivery",
        [Edit(GATED_APPLY, 'true) expect lint "$LINT" success ;;', "true) ;;")],
        [
            GATE("test_a_delivery_without_shards_is_red_when_lint_failed_or_was_skipped_with_the_shards_skipped"),
            GATE("test_a_run_that_reruns_still_needs_lint_and_the_shards_to_have_passed"),
        ],
    ),
    Case(
        "gate accepts a shard that ran on a delivery that runs none",
        [Edit(GATED_APPLY, 'false) expect shard "$SHARD" skipped ;;', 'false) expect shard "$SHARD" "$SHARD" ;;')],
        [GATE("test_a_delivery_without_shards_is_red_if_a_shard_ran_or_discover_gave_another_answer")],
    ),
    Case(
        "gate lets a run that reaches no host skip lint or the shards",
        [
            Edit(
                GATED_APPLY,
                indented(
                    """
                    echo "A run that reaches no host must run lint and Molecule."
                    problems=1
                    """,
                    14,
                ),
                indented('echo "A run that reaches no host must run lint and Molecule."', 14),
            ),
        ],
        [GATE("test_a_run_that_reaches_no_host_cannot_skip_lint_or_the_shards_whatever_discover_said")],
    ),
    Case(
        "gate lets a delivery without shards skip lint",
        [
            Edit(
                GATED_APPLY,
                indented(
                    """
                    echo "A delivery without shards must run lint and no Molecule shard."
                    problems=1
                    """,
                    14,
                ),
                indented('echo "A delivery without shards must run lint and no Molecule shard."', 14),
            ),
        ],
        [GATE("test_a_delivery_without_shards_is_red_if_a_shard_ran_or_discover_gave_another_answer")],
    ),
    Case(
        "gate lets a delivery with shards skip one of lint and the shards",
        [
            Edit(
                GATED_APPLY,
                indented(
                    """
                    echo "A delivery with shards must run lint and Molecule together or skip both."
                    problems=1
                    """,
                    12,
                ),
                indented('echo "A delivery with shards must run lint and Molecule together or skip both."', 12),
            ),
        ],
        [GATE("test_a_delivery_with_the_shards_on_cannot_skip_only_one_of_lint_and_the_shards")],
    ),
    Case(
        "discover lets the merge queue's proof skip lint on a delivery without shards",
        [Edit(GATED_APPLY, indented("lint=true\nshards=false\n", 12), indented("shards=false\n", 12))],
        [RERUN_DECISION("test_a_delivery_without_shards_runs_lint_and_no_shard_whatever_the_merge_queue_proved")],
    ),
    Case(
        "discover runs the shards on a delivery without shards",
        [Edit(GATED_APPLY, indented("lint=true\nshards=false\n", 12), indented("lint=true\nshards=$rerun\n", 12))],
        [RERUN_DECISION("test_a_delivery_without_shards_runs_lint_and_no_shard_whatever_the_merge_queue_proved")],
    ),
    Case(
        "discover drops the shards on a run that reaches no host",
        [Edit(GATED_APPLY, 'if [ "$DELIVERY" = true ] && [ "$RUN_SHARDS_ON_DELIVERY" = false ]; then', 'if [ "$RUN_SHARDS_ON_DELIVERY" = false ]; then')],
        [RERUN_DECISION("test_a_run_that_reaches_no_host_runs_the_shards_whatever_the_input_says")],
    ),
    Case(
        "the shard job ignores discover's answer",
        [Edit(GATED_APPLY, "if: needs.discover.outputs.shards_run == 'true'", "if: needs.discover.outputs.lint_runs == 'true'")],
        [SKIP_RERUN_DECLARATION("test_lint_and_the_shards_run_unless_discover_says_the_merge_queue_already_did")],
    ),
    Case(
        "the input defaults to no shards on a delivery",
        [
            Edit(
                GATED_APPLY,
                indented(
                    """
                    type: boolean
                    required: false
                    default: true
                    prepare-command:
                    """,
                    6,
                ),
                indented(
                    """
                    type: boolean
                    required: false
                    default: false
                    prepare-command:
                    """,
                    6,
                ),
            ),
        ],
        [SKIP_RERUN_DECLARATION("test_run_shards_on_delivery_defaults_to_running_them")],
    ),
]
