"""The health field of a host's reply line: each reader accepts it, red is applied and unhealthy, anything else is refused.

The tests are in tools/test_read_health.py. Each case breaks one line of one reader and requires the test that guards it to
go red.
"""

from __future__ import annotations

from ..files import ACTION, GATED_APPLY
from ..model import Case, Edit, Suite

TESTS = "tools/test_read_health.py"
STEP = ".github/workflows/ansible-gated-step.yml"
FANOUT = ".github/actions/ssh-check-hosts/host_fanout.py"

PATTERN = Suite("ReplyPatternTests")
APPLY = Suite("ApplyHealthTests")
WAVES = Suite("WaveHealthTests")
PUSH_APPLY = Suite("PushApplyHealthTests")
CHECK = Suite("CheckHealthTests")
PUSH_CHECK = Suite("PushCheckHealthTests")
STEP_SEND = Suite("StepHealthTests")
FANOUT_TESTS = Suite("FanoutHealthTests")

FIELD = "( health=(green|red|known-red) count=([0-9]{1,6}))?$'"
PULL_APPLY = "mode=apply commit=([0-9a-f]{40}) playbook=[A-Za-z0-9_./-]+ changed=([0-9]+|-)( floor=[0-9a-f]{40})?" + FIELD
PUSH_LINE = "mode=(check|apply) commit=([0-9a-f]{40}) playbook=[A-Za-z0-9_./-]+ changed=([0-9]+)( floor=[0-9a-f]{40})?" + FIELD
PULL_CHECK = "mode=check commit=([0-9a-f]{40}) playbook=[A-Za-z0-9_./-]+ changed=([0-9]+|-)( floor=[0-9a-f]{40})?" + FIELD
STEP_LINE = "step=([a-z][a-z0-9_]{0,31}|-)" + FIELD
GOOD = PATTERN("test_a_line_with_each_good_field_matches_every_reader")
BAD = PATTERN("test_any_other_form_of_the_field_matches_no_reader")
SPELLING = PATTERN("test_the_four_patterns_read_the_field_with_one_spelling")
APPLY_GREEN = APPLY("test_green_and_known_red_are_applied_and_the_summary_shows_the_word_and_the_count_only")
APPLY_RED = APPLY("test_red_is_applied_and_unhealthy_with_its_own_exit_status_and_the_host_is_not_settled")
WAVE_ONE = WAVES("test_red_in_wave_one_starts_neither_later_wave_and_the_same_wave_still_ends")
WAVE_TWO = WAVES("test_red_in_wave_two_starts_no_third_wave")
REFUSED_FIRST = WAVES("test_a_refused_first_ask_that_said_red_still_stops_every_later_wave")
REFUSED_SECOND = WAVES("test_a_second_run_that_said_red_is_refused_with_exit_one_and_still_stops_every_later_wave")
REFUSED_SECOND_WAVE = WAVES("test_a_second_run_that_said_red_in_the_second_wave_stops_the_third")
NO_ANSWER = WAVES("test_a_result_check_that_does_not_answer_yes_or_no_ends_the_step_and_no_later_wave_is_asked")
PUSH_RED = PUSH_APPLY("test_a_pushed_host_that_is_red_is_unhealthy_and_gets_no_second_run")
STEP_RED = STEP_SEND("test_red_is_applied_and_unhealthy_with_its_own_exit_status_and_no_second_run")
CHECK_REFUSED = CHECK("test_a_clean_or_changing_check_reply_that_carries_the_field_is_refused_in_a_plan_and_in_a_drift_check")
APPLY_MALFORMED = APPLY("test_a_malformed_field_is_refused_as_a_malformed_reply_and_none_of_its_text_is_printed")
STEP_MALFORMED = STEP_SEND("test_a_malformed_field_is_refused_as_a_malformed_reply_and_none_of_its_text_is_printed")


def no_field(text: str) -> str:
    """The pattern as it was before the field: the optional group taken out."""
    return text.replace(FIELD, "$'")


CASES: list[Case] = [
    # The strict pattern restored, at each reader: a line that carries the field is no answer.
    Case(
        "read health: the apply job's pull pattern is the strict one again",
        [Edit(GATED_APPLY, PULL_APPLY, no_field(PULL_APPLY))],
        [GOOD, SPELLING, APPLY_GREEN, WAVES("test_every_host_green_in_three_waves_is_green_as_before")],
        TESTS,
    ),
    Case(
        "read health: the apply job's push pattern is the strict one again",
        [Edit(GATED_APPLY, PUSH_LINE, no_field(PUSH_LINE))],
        [GOOD, SPELLING, PATTERN("test_the_pushed_host_pattern_is_the_same_text_in_the_action_and_in_the_apply_job"), PUSH_APPLY("test_a_pushed_host_that_is_green_or_known_red_is_applied")],
        TESTS,
    ),
    Case(
        "read health: the action's pull pattern is the strict one again",
        [Edit(ACTION, PULL_CHECK, no_field(PULL_CHECK))],
        [GOOD, SPELLING, CHECK_REFUSED],
        TESTS,
    ),
    Case(
        "read health: the action's push pattern is the strict one again",
        [Edit(ACTION, PUSH_LINE, no_field(PUSH_LINE))],
        [GOOD, SPELLING, PATTERN("test_the_pushed_host_pattern_is_the_same_text_in_the_action_and_in_the_apply_job"), PUSH_CHECK("test_a_pushed_check_reply_that_carries_the_field_is_refused")],
        TESTS,
    ),
    Case(
        "read health: the step sender's pattern is the strict one again",
        [Edit(STEP, STEP_LINE, no_field(STEP_LINE))],
        [GOOD, SPELLING, STEP_SEND("test_green_and_known_red_are_applied_and_the_summary_shows_the_word_and_the_count")],
        TESTS,
    ),
    # Red read as applied.
    Case(
        "read health: the apply job reads red as applied",
        [Edit(GATED_APPLY, 'if [ "$f_health" = red ]; then\n              unhealthy', 'if [ "$f_health" = redd ]; then\n              unhealthy')],
        [APPLY_RED, WAVE_ONE, PUSH_RED, APPLY("test_red_on_the_second_run_is_just_as_unhealthy")],
        TESTS,
    ),
    Case(
        "read health: the step sender reads red as applied",
        [Edit(STEP, 'if [ "$f_health" = red ]; then', 'if [ "$f_health" = redd ]; then')],
        [STEP_RED, STEP_SEND("test_red_on_the_second_run_is_unhealthy_too")],
        TESTS,
    ),
    Case(
        "read health: red is read as unhealthy but ends the apply job with the status of any other failure",
        [Edit(GATED_APPLY, '          unhealthy() {\n            echo "::error::$1"\n            exit 12', '          unhealthy() {\n            echo "::error::$1"\n            exit 1')],
        [APPLY_RED, PATTERN("test_the_exit_status_of_an_unhealthy_host_is_the_same_everywhere_it_is_named")],
        TESTS,
    ),
    Case(
        "read health: red ends the step sender with the status of any other failure",
        [Edit(STEP, '          unhealthy() {\n            echo "::error::$1"\n            exit 12', '          unhealthy() {\n            echo "::error::$1"\n            exit 1')],
        [STEP_RED, PATTERN("test_the_exit_status_of_an_unhealthy_host_is_the_same_everywhere_it_is_named")],
        TESTS,
    ),
    Case(
        "read health: a serial run ends with the status of any other failure after a red host",
        [Edit(GATED_APPLY, 'so the run is red and no later host is asked."\n              exit 12', 'so the run is red and no later host is asked."\n              exit 1')],
        [APPLY_RED],
        TESTS,
    ),
    Case(
        "read health: a waved run ends with the status of any other failure after a red host",
        [Edit(GATED_APPLY, 'so the run is red and no later wave starts."\n              exit 12', 'so the run is red and no later wave starts."\n              exit 1')],
        [WAVE_ONE, WAVE_TWO],
        TESTS,
    ),
    # Red reported as settled.
    Case(
        "read health: a red host leaves its playbook, so the gate job names it settled",
        [
            Edit(
                GATED_APPLY,
                '          unhealthy() {\n            echo "::error::$1"',
                "          unhealthy() {\n"
                '            printf \'%s\\n\' "${line##* playbook=}" | cut -d\' \' -f1 > "$fanout/$(printf \'%05d\' "$num").fanout.playbook"\n'
                '            echo "::error::$1"',
            ),
        ],
        [APPLY_RED, APPLY("test_a_red_host_is_never_named_settled_by_the_gate_job"), WAVE_ONE],
        TESTS,
    ),
    Case(
        "read health: the report counts an unhealthy host's job as a success",
        [Edit(FANOUT, "    if code == 0:\n        return HostResult(number, OK, 0, started, ended, note_of(directory, number))", "    if code in (0, UNHEALTHY_EXIT):\n        return HostResult(number, OK, 0, started, ended, note_of(directory, number))")],
        [FANOUT_TESTS("test_an_unhealthy_exit_is_its_own_result_and_never_ok"), FANOUT_TESTS("test_the_record_and_the_table_name_the_unhealthy_host"), APPLY_RED, WAVE_ONE],
        TESTS,
    ),
    # The field ignored.
    Case(
        "read health: the apply job never halts on a red host, so the next wave starts",
        [Edit(GATED_APPLY, "unhealthy=yes) halted=true ;;", "unhealthy=yes) ;;")],
        [WAVE_ONE, WAVE_TWO],
        TESTS,
    ),
    Case(
        "read health: the command that finds a red host breaks only the exit-status half of its check",
        [Edit(FANOUT, "== str(UNHEALTHY_EXIT) for path", "== str(UNHEALTHY_EXIT + 1) for path")],
        [FANOUT_TESTS("test_the_unhealthy_command_answers_yes_only_when_a_host_ended_with_that_status")],
        TESTS,
    ),
    Case(
        "read health: the command that finds a red host never finds one, by either half of its check",
        [
            Edit(FANOUT, "== str(UNHEALTHY_EXIT) for path", "== str(UNHEALTHY_EXIT + 1) for path"),
            Edit(FANOUT, 'if any(directory.glob("*.fanout.red")):', "if False:"),
        ],
        [
            WAVE_ONE,
            WAVE_TWO,
            FANOUT_TESTS("test_the_unhealthy_command_answers_yes_only_when_a_host_ended_with_that_status"),
            FANOUT_TESTS("test_the_unhealthy_command_answers_yes_for_a_refused_reply_that_said_red"),
        ],
        TESTS,
    ),
    Case(
        "read health: a reply that said red but is refused leaves no mark, so the next wave starts",
        [Edit(GATED_APPLY, """              : > "$fanout/$(printf '%05d' "$num").fanout.red"\n""", "              :\n")],
        [REFUSED_FIRST, REFUSED_SECOND, REFUSED_SECOND_WAVE],
        TESTS,
    ),
    Case(
        "read health: the command that finds a red host ignores the mark of a refused reply",
        [Edit(FANOUT, 'if any(directory.glob("*.fanout.red")):', "if False:")],
        [FANOUT_TESTS("test_the_unhealthy_command_answers_yes_for_a_refused_reply_that_said_red"), REFUSED_FIRST, REFUSED_SECOND],
        TESTS,
    ),
    Case(
        "read health: a hold that fails does not end the step, and the next wave starts",
        [Edit(GATED_APPLY, '''|| fail "The hosts of wave $wave could not be held."\n                continue\n''', "|| true\n")],
        [WAVES("test_a_hold_that_fails_ends_the_step_and_no_later_wave_is_asked")],
        TESTS,
    ),
    Case(
        "read health: a result check that answers neither word is taken as no",
        [Edit(GATED_APPLY, '''*) fail "The results of the hosts of wave $wave could not be read." ;;''', "*) ;;")],
        [NO_ANSWER],
        TESTS,
    ),
    Case(
        "read health: a result check that crashes is taken as no",
        [Edit(GATED_APPLY, '''|| unhealthy_answer="unread"''', '''|| true''')],
        [NO_ANSWER],
        TESTS,
    ),
    Case(
        "read health: a held wave leaves no result, so its hosts are reported as having none",
        [Edit(FANOUT, '        (directory / f"{stem(number)}.fanout.exit").write_text(f"{FAILED_EXIT}\\n", encoding="utf-8")\n', "")],
        [FANOUT_TESTS("test_the_hold_command_writes_a_failed_result_for_each_host_of_the_wave_and_no_other"), FANOUT_TESTS("test_a_held_host_is_reported_failed_with_its_reason_never_missing")],
        TESTS,
    ),
    Case(
        "read health: a check reply that carries the field from a pulled host is accepted",
        [Edit(ACTION, 'if [ -n "${BASH_REMATCH[7]}" ]; then', 'if [ -n "${BASH_REMATCH[7]}" ] && false; then')],
        [CHECK_REFUSED],
        TESTS,
    ),
    Case(
        "read health: a check reply that carries the field from a pushed host is accepted",
        [Edit(ACTION, 'if [ -n "${BASH_REMATCH[8]}" ]; then', 'if [ -n "${BASH_REMATCH[8]}" ] && false; then')],
        [PUSH_CHECK("test_a_pushed_check_reply_that_carries_the_field_is_refused")],
        TESTS,
    ),
    # A malformed field accepted.
    Case(
        "read health: the apply job accepts any word for the health",
        [Edit(GATED_APPLY, PULL_APPLY, PULL_APPLY.replace("(green|red|known-red)", "([a-z-]+)"))],
        [BAD, SPELLING, APPLY_MALFORMED],
        TESTS,
    ),
    Case(
        "read health: the step sender accepts a missing count",
        [Edit(STEP, STEP_LINE, STEP_LINE.replace("count=([0-9]{1,6})", "count=([0-9]*)"))],
        [BAD, SPELLING, STEP_MALFORMED],
        TESTS,
    ),
    Case(
        "read health: the apply job accepts a field repeated on a pushed host's line",
        [Edit(GATED_APPLY, PUSH_LINE, PUSH_LINE.replace(")?$'", ")*$'"))],
        [BAD, SPELLING],
        TESTS,
    ),
    Case(
        "read health: the action accepts text after the field",
        [Edit(ACTION, PULL_CHECK, PULL_CHECK.replace("))?$'", "))?'"))],
        [BAD, SPELLING],
        TESTS,
    ),
    Case(
        "read health: the apply job accepts a count of any length",
        [Edit(GATED_APPLY, PULL_APPLY, PULL_APPLY.replace("count=([0-9]{1,6})", "count=([0-9]+)"))],
        [BAD, SPELLING],
        TESTS,
    ),
    # Nothing from the host's text is printed.
    Case(
        "read health: a refused reply is printed back to the log",
        [Edit(GATED_APPLY, 'fail "Host $num, $label: the host did not answer with one summary line (exit $rc)."', 'fail "Host $num, $label: the host did not answer with one summary line (exit $rc): $line"')],
        [APPLY_MALFORMED],
        TESTS,
    ),
    Case(
        "read health: a refused step reply is printed back to the log",
        [Edit(STEP, 'fail "$label: the host did not answer with one step summary line (exit $rc)."', 'fail "$label: the host did not answer with one step summary line (exit $rc): $line"')],
        [STEP_MALFORMED],
        TESTS,
    ),
]
