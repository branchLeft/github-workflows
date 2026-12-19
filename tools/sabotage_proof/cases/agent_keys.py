"""The keys of the check and apply steps live in an agent: one is put back on disk, one is loaded twice, the agent is left running."""

from __future__ import annotations

from ..files import ACTION, GATED_APPLY
from ..model import Case, Edit
from ..suites import AGENT_KEYS, HOST_KEYS_PARITY, STRUCTURE

NO_FILE = "test_no_file_holds_a_private_key_line_while_ssh_runs_or_after_the_step"
ONCE = "test_a_key_shared_by_the_shared_slot_and_a_hop_is_loaded_once_and_both_still_work"
NO_SCAN_FILE = "test_no_file_holds_key_text_when_the_scan_runs_on_a_failed_playbook"
NO_WRITE = "test_no_step_writes_a_private_key_to_a_file"
ALWAYS = "test_each_step_starts_the_agent_once_loads_its_keys_into_it_and_is_followed_by_a_stop_that_always_runs"
SAME_BLOCK = "test_the_agent_block_is_the_same_text_in_the_action_and_in_the_apply_step"
JUMP_OUTPUT = "test_a_jump_key_body_line_in_the_output_is_flagged_on_both_sides"
JUMP2_OUTPUT = "test_a_jump2_key_body_line_in_the_output_is_flagged_on_both_sides"

LOAD_SHARED = 'load_key id "$SSH_KEY"'
DEDUPE = 'if [ "${loaded_keys[$index]}" = "$key" ]; then'


def side(label: str, path: str, directory: str) -> list[Case]:
    return [
        Case(
            f"agent keys, {label}: the shared key is also written to a file",
            [Edit(path, LOAD_SHARED, f'printf \'%s\\n\' "$SSH_KEY" > "${directory}/id"\n          {LOAD_SHARED}')],
            [AGENT_KEYS(NO_FILE), HOST_KEYS_PARITY(NO_WRITE)],
        ),
        Case(
            f"agent keys, {label}: a key seen twice is loaded twice",
            [Edit(path, DEDUPE, "if false; then")],
            [AGENT_KEYS(ONCE)],
        ),
    ]


CASES: list[Case] = [
    *side("plan side", ACTION, "$plan_dir"),
    *side("apply side", GATED_APPLY, "$work"),
    Case(
        "key lines, plan side: the scan's key lines are written to a file",
        [Edit(ACTION, '--keylines <(key_lines) --allowances "$allowance_text")', '--keylines <(key_lines | tee "$plan_dir/keylines") --allowances "$allowance_text")')],
        [AGENT_KEYS(NO_SCAN_FILE)],
    ),
    Case(
        "key lines, apply side: the scan's key lines are written to a file",
        [Edit(GATED_APPLY, '--keylines <(key_lines) 2> /dev/null)', '--keylines <(key_lines | tee "$work/keylines") 2> /dev/null)')],
        [AGENT_KEYS(NO_SCAN_FILE)],
    ),
    Case(
        "agent keys, plan side: the stop of the agent does not always run",
        [Edit(ACTION, "      id: stop-agent\n      if: always()\n", "      id: stop-agent\n")],
        [HOST_KEYS_PARITY(ALWAYS)],
    ),
    Case(
        "agent keys, apply side: the stop of the agent does not always run",
        [Edit(GATED_APPLY, "      - name: Stop the SSH agent\n        if: always()\n", "      - name: Stop the SSH agent\n")],
        [HOST_KEYS_PARITY(ALWAYS), STRUCTURE("test_the_apply_job_steps_are_the_guard_then_the_apply_with_no_if_but_the_push_checkout")],
    ),
    Case(
        "key lines, both sides: the jump key is left out of the scan's key lines",
        [
            Edit(ACTION, 'if [ -n "$JUMP_KEY" ]; then', "if false; then"),
            Edit(GATED_APPLY, 'if [ -n "$JUMP_KEY" ]; then', "if false; then"),
        ],
        [AGENT_KEYS(JUMP_OUTPUT)],
    ),
    Case(
        "key lines, both sides: the second hop's key is left out of the scan's key lines",
        [
            Edit(ACTION, 'if [ -n "$JUMP2_KEY" ]; then', "if false; then"),
            Edit(GATED_APPLY, 'if [ -n "$JUMP2_KEY" ]; then', "if false; then"),
        ],
        [AGENT_KEYS(JUMP2_OUTPUT)],
    ),
    Case(
        "agent keys: the apply step's copy of the agent block drifts from the action's",
        [Edit(GATED_APPLY, "      echo \"::add-mask::$line\"", "      echo \"::add-mask:: $line\"")],
        [HOST_KEYS_PARITY(SAME_BLOCK)],
    ),
]
