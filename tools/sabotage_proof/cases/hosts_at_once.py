"""Every host is asked at the same time, each host's result is kept apart, and a failed host turns the step red."""

from __future__ import annotations

from ..files import ACTION, GATED_APPLY
from ..model import Case, Edit
from ..suites import HOSTS_AT_ONCE

AT_THE_SAME_TIME_APPLY = "test_the_apply_asks_every_host_at_the_same_time"
AT_THE_SAME_TIME_PLAN = "test_the_plan_asks_every_host_at_the_same_time"
FAILED_AND_STOPPED = "test_one_failed_and_one_stopped_host_turn_the_apply_red_and_every_host_is_reported"
IN_TURN = "test_without_the_input_the_hosts_are_asked_in_turn_and_the_first_failure_stops_the_rest"
JOB_NOT_ENDED = "test_a_plan_job_that_does_not_run_to_its_end_turns_the_step_red_and_the_host_is_listed"

CASES: list[Case] = [
    Case(
        "hosts at once: the apply asks the hosts in turn though the input is on",
        [Edit(GATED_APPLY, 'apply_job "$j" "$dest" &', 'apply_job "$j" "$dest"')],
        [HOSTS_AT_ONCE(AT_THE_SAME_TIME_APPLY)],
    ),
    Case(
        "hosts at once: the plan asks the hosts in turn",
        [Edit(ACTION, 'check_job "$i" "$dest" "$route" &', 'check_job "$i" "$dest" "$route"')],
        [HOSTS_AT_ONCE(AT_THE_SAME_TIME_PLAN)],
    ),
    Case(
        "hosts at once: the apply reports before the last host has ended",
        [
            Edit(
                GATED_APPLY,
                'done <<< "$HOSTS"\n              wait\n              if [ "$in_wave" -gt 0 ]; then',
                'done <<< "$HOSTS"\n              if [ "$in_wave" -gt 0 ]; then',
            ),
        ],
        [HOSTS_AT_ONCE(AT_THE_SAME_TIME_APPLY)],
    ),
    Case(
        "hosts at once: the apply takes the report's failure for success",
        [Edit(GATED_APPLY, 'python3 "$fanout_script" "${report_args[@]}" || fanout_rc=$?', 'python3 "$fanout_script" "${report_args[@]}" || fanout_rc=0')],
        [HOSTS_AT_ONCE(FAILED_AND_STOPPED)],
    ),
    Case(
        "hosts at once: the apply does not say which hosts were not run after a failure in turn",
        [Edit(GATED_APPLY, 'report_args+=(--serial --order "$fanout/order.txt")', "true")],
        [HOSTS_AT_ONCE(IN_TURN)],
    ),
    Case(
        "hosts at once: without the input the apply goes on to the host after a failed one",
        [Edit(GATED_APPLY, 'if [ "$stopped" = false ]; then\n                apply_job "$number" "${dests[$number]}"', 'if true; then\n                apply_job "$number" "${dests[$number]}"')],
        [HOSTS_AT_ONCE(IN_TURN)],
    ),
    Case(
        "hosts at once: a plan job that did not run to its end does not turn the step red",
        [
            Edit(
                ACTION,
                '[ "$fanout_rc" -eq 0 ] || fail "The check of a host did not run to its end',
                'true || fail "The check of a host did not run to its end',
            ),
        ],
        [HOSTS_AT_ONCE(JOB_NOT_ENDED)],
    ),
    Case(
        "hosts at once: the time of each host is not added to the job summary",
        [Edit(ACTION, 'cat "$timing" >> "$GITHUB_STEP_SUMMARY"', "true")],
        [HOSTS_AT_ONCE("test_the_plan_writes_a_time_for_each_host_that_the_job_summary_shows_after_the_plan")],
    ),
]
