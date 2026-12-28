"""What a delivery by schedule or manual run may do: the default branch alone, the hosts it names, and the hosts it settles."""

from __future__ import annotations

from ..files import (
    ACTION,
    GATED_APPLY,
    HOST_SELECT,
    HOST_SELECT_TESTS,
    TASK_RECORD,
    TASK_RECORD_TESTS,
)
from ..model import Case, Edit
from ..suites import (
    APPLIED_HOSTS,
    APPLY_TRIGGER_EVENTS,
    FIND_PREVIOUS,
    HOST_SELECT_COMMANDS,
    HOST_SELECT_NAMES,
    HOST_SELECT_ROWS,
    ONLY_HOSTS_APPLY_GUARD,
    ONLY_HOSTS_INPUT,
    ONLY_HOSTS_PLAN,
    ONLY_HOSTS_VALIDATE,
    PLAN_GUARD,
    SCHEDULED_SHARDS,
    SETTLED_HOSTS,
    TRIGGER_EVENTS,
)
from ..text import in_copy, indented

NARROWING = "(not wanted or row.name in wanted)"
CHOSEN = 'row.verdict in ("clean", "changes") and ' + NARROWING
RANGE_CHECK = indented(
    r"""
    [ "$number" -le "$host_count" ] || fail "The planned apply hosts name a host beyond the end of the hosts list."
    """,
    12,
)

CASES: list[Case] = [
    # A schedule and a manual run reach a host only on the default branch of the repository itself.
    Case(
        "default branch only: discover lets a schedule or a manual run deliver from any ref",
        [
            Edit(
                GATED_APPLY,
                'if [ -n "$DEFAULT_BRANCH" ] && [ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] && [ "$IS_FORK" = false ]; then',
                'if [ -n "$DEFAULT_BRANCH" ] && [ "$IS_FORK" = false ]; then',
            ),
        ],
        [TRIGGER_EVENTS("test_a_schedule_or_a_manual_run_of_any_other_ref_does_not_deliver")],
    ),
    Case(
        "default branch only: discover lets a schedule or a manual run deliver from a fork or when the event says nothing of forks",
        [
            Edit(
                GATED_APPLY,
                'if [ -n "$DEFAULT_BRANCH" ] && [ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] && [ "$IS_FORK" = false ]; then',
                'if [ -n "$DEFAULT_BRANCH" ] && [ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] && [ "$IS_FORK" != true ]; then',
            ),
        ],
        [TRIGGER_EVENTS("test_a_schedule_or_a_manual_run_must_say_the_repository_is_no_fork")],
    ),
    Case(
        "default branch only: discover lets every event deliver from the default branch",
        [Edit(GATED_APPLY, "            schedule | workflow_dispatch)\n              if [ -n", "            *)\n              if [ -n")],
        [TRIGGER_EVENTS("test_an_event_that_is_not_one_of_the_three_never_delivers_on_the_default_branch")],
    ),
    Case(
        "default branch only: the plan guard takes a schedule or a manual run of any branch or tag",
        [
            Edit(
                GATED_APPLY,
                '[ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] || fail "The plan job runs only for the default branch."',
                ":",
            ),
        ],
        [PLAN_GUARD("test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused")],
    ),
    Case(
        "default branch only: the plan guard takes a schedule or a manual run whose event says nothing of forks",
        [
            Edit(
                GATED_APPLY,
                '[ "$EVENT_NAME" = push ] || [ "$IS_FORK" = false ] || fail "The plan job runs for a schedule or a manual run only when the event says the repository is not a fork."',
                ":",
            ),
        ],
        [PLAN_GUARD("test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused")],
    ),
    Case(
        "default branch only: the plan guard takes any event",
        [
            Edit(
                GATED_APPLY,
                '*) fail "The plan job runs only for a push, a schedule or a manual run, not for $EVENT_NAME." ;;',
                "*) ;;",
            ),
        ],
        [PLAN_GUARD("test_every_event_but_the_three_is_refused_even_on_the_default_branch")],
    ),
    Case(
        "default branch only: the plan guard takes a payload that names no default branch",
        [Edit(GATED_APPLY, '[ -n "$DEFAULT_BRANCH" ] || fail "The event does not name the default branch of the repository."\n          [ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] || fail "The plan job', '[ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] || fail "The plan job')],
        [PLAN_GUARD("test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused")],
    ),
    Case(
        "default branch only: the apply guard takes a schedule or a manual run of any branch or tag",
        [
            Edit(
                GATED_APPLY,
                '[ "$REF" = "refs/heads/$DEFAULT_BRANCH" ] || fail "The apply job runs only for the default branch."',
                ":",
            ),
        ],
        [APPLY_TRIGGER_EVENTS("test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused")],
    ),
    Case(
        "default branch only: the apply guard takes a schedule or a manual run whose event says nothing of forks",
        [
            Edit(
                GATED_APPLY,
                '[ "$EVENT_NAME" = push ] || [ "$IS_FORK" = false ] || fail "The apply job runs for a schedule or a manual run only when the event says the repository is not a fork."',
                ":",
            ),
        ],
        [APPLY_TRIGGER_EVENTS("test_a_schedule_or_a_manual_run_of_a_branch_a_tag_or_a_fork_is_refused")],
    ),
    Case(
        "default branch only: the apply guard takes any event",
        [
            Edit(
                GATED_APPLY,
                '*) fail "The apply job runs only for a push, a schedule or a manual run, not for $EVENT_NAME." ;;',
                "*) ;;",
            ),
        ],
        [APPLY_TRIGGER_EVENTS("test_every_event_but_the_three_is_refused_even_on_the_default_branch")],
    ),
    # only-hosts: it narrows the apply to the hosts it names, a host that would change and is not named is
    # held back and listed, and a name that no host in the caller's list answers with selects nothing.
    Case(
        "only-hosts: a clean host that is not named is applied all the same",
        [Edit(HOST_SELECT, NARROWING, "True")],
        [
            ONLY_HOSTS_PLAN("test_a_clean_host_that_is_not_named_is_not_applied_but_is_still_named_clean"),
            ONLY_HOSTS_PLAN("test_only_the_named_hosts_that_are_clean_or_would_change_are_applied"),
        ],
    ),
    Case(
        "only-hosts: a host that would change is applied whether or not it is named",
        [Edit(HOST_SELECT, CHOSEN, 'row.verdict == "changes" or (row.verdict == "clean" and ' + NARROWING + ")")],
        [
            ONLY_HOSTS_PLAN("test_a_host_that_would_change_and_is_not_named_is_not_applied_and_is_listed"),
            ONLY_HOSTS_PLAN("test_when_every_host_that_would_change_is_held_back_the_plan_reports_nothing_to_apply"),
        ],
    ),
    Case(
        "only-hosts: a host that would change and is named is left out",
        [Edit(HOST_SELECT, CHOSEN, 'row.verdict == "clean" and ' + NARROWING)],
        [ONLY_HOSTS_PLAN("test_a_host_that_would_change_and_is_named_is_applied_and_is_not_listed_as_held")],
    ),
    Case(
        "only-hosts: the hosts that would change and are held back are not listed",
        [Edit(HOST_SELECT, 'held = [row for row in rows if row.verdict == "changes" and row not in chosen]', "held: list[Row] = []")],
        [ONLY_HOSTS_PLAN("test_a_host_that_would_change_and_is_not_named_is_not_applied_and_is_listed")],
    ),
    Case(
        "only-hosts: an approval is asked although every host that would change is held back",
        [Edit(ACTION, 'if [ -n "$ONLY_HOSTS" ] && [ "$changing_applied" -eq 0 ]; then\n          echo "has_changes=false"', 'if false; then\n          echo "has_changes=false"')],
        [ONLY_HOSTS_PLAN("test_when_every_host_that_would_change_is_held_back_the_plan_reports_nothing_to_apply")],
    ),
    Case(
        "only-hosts: a name that no host answers with turns the list into no list and every host is applied",
        [Edit(HOST_SELECT, NARROWING, "(not wanted.intersection(r.name for r in rows) or row.name in wanted)")],
        [
            ONLY_HOSTS_PLAN("test_a_name_that_no_host_answers_with_selects_nothing_and_is_counted_but_never_printed"),
            ONLY_HOSTS_PLAN("test_only_a_host_of_the_callers_list_can_be_selected_whatever_is_named"),
        ],
    ),
    Case(
        "only-hosts: a name selects every host whose playbook name starts with it",
        [Edit(HOST_SELECT, NARROWING, '(not wanted or any((row.name or "\\0").startswith(w) for w in wanted))')],
        [ONLY_HOSTS_PLAN("test_a_name_is_matched_whole_never_as_a_part_of_a_playbook_name")],
    ),
    Case(
        "only-hosts: a host that failed its plan is applied when it is named",
        [Edit(HOST_SELECT, 'row.verdict in ("clean", "changes") and', 'row.verdict in ("clean", "changes", "failed") and')],
        [ONLY_HOSTS_PLAN("test_a_failed_host_is_never_applied_even_when_it_is_named")],
    ),
    Case(
        "only-hosts: two hosts that answer with one name do not refuse a selection by name",
        [Edit(HOST_SELECT, "if wanted and single != answered:", "if False:")],
        [ONLY_HOSTS_PLAN("test_two_hosts_that_answer_with_one_name_refuse_the_plan_before_anything_is_named")],
    ),
    Case(
        "only-hosts: a name that two hosts answered with names both",
        [Edit(HOST_SELECT, "return row.name if row.name in single else None", "return row.name")],
        [ONLY_HOSTS_PLAN("test_two_hosts_that_answer_with_one_name_are_named_neither_when_no_names_were_given")],
    ),
    Case(
        "only-hosts: a playbook that is no host name is taken as a name all the same",
        [Edit(HOST_SELECT, "return last if NAME.match(last) else None", "return last or None")],
        [ONLY_HOSTS_PLAN("test_a_playbook_that_is_no_host_name_names_no_host")],
    ),
    Case(
        "only-hosts: a name may be upper case, a path or an address",
        [Edit(HOST_SELECT, 'NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")', 'NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_@/.*-]{0,31}$")')],
        [ONLY_HOSTS_VALIDATE("test_a_list_that_is_not_names_is_refused_before_any_host_is_asked"), ONLY_HOSTS_VALIDATE("test_the_rule_of_a_name_is_one_in_the_discover_job_and_in_the_script")],
    ),
    Case(
        "only-hosts: the discover job lets a list that is not names through",
        [Edit(GATED_APPLY, 'if ! [[ "$only_host" =~ $only_host_re ]]; then', "if false; then")],
        [ONLY_HOSTS_INPUT("test_a_list_that_is_not_names_stops_the_run_and_the_log_does_not_repeat_it")],
    ),
    Case(
        "only-hosts: the discover job lets a list of more than sixty-four names through",
        [Edit(GATED_APPLY, 'if [ "${#only_hosts[@]}" -gt 64 ]; then', "if false; then")],
        [ONLY_HOSTS_INPUT("test_a_list_that_is_not_names_stops_the_run_and_the_log_does_not_repeat_it")],
    ),
    Case(
        "only-hosts: the discover job lets a list of spaces alone through",
        [Edit(GATED_APPLY, 'if [ "${#only_hosts[@]}" -eq 0 ]; then', "if false; then")],
        [ONLY_HOSTS_INPUT("test_a_list_that_is_not_names_stops_the_run_and_the_log_does_not_repeat_it")],
    ),
    Case(
        "only-hosts: the action lets a list of spaces alone through",
        [Edit(HOST_SELECT, "if names is None or (args.only and not names):", "if names is None:")],
        [HOST_SELECT_COMMANDS("test_check_refuses_a_value_of_spaces_alone")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "only-hosts: the action lets a list that is not names through",
        [Edit(ACTION, '          python3 "$GITHUB_ACTION_PATH/host_select.py" check --only="$ONLY_HOSTS" > /dev/null \\\n', "          true \\\n")],
        [ONLY_HOSTS_VALIDATE("test_a_list_that_is_not_names_is_refused_before_any_host_is_asked")],
    ),
    Case(
        "only-hosts: the drift check takes a list",
        [Edit(ACTION, '[ "$FAIL_ON_CHANGES" != true ] || fail "only-hosts is a setting of the plan and is refused with fail-on-changes."', ":")],
        [ONLY_HOSTS_VALIDATE("test_a_list_is_refused_for_the_drift_check")],
    ),
    Case(
        "only-hosts: the apply guard refuses a partial list although names were given",
        [Edit(GATED_APPLY, 'if [ "$SKIP_FAILED_HOSTS" != true ] && [ -z "$ONLY_HOSTS" ]; then', 'if [ "$SKIP_FAILED_HOSTS" != true ]; then')],
        [ONLY_HOSTS_APPLY_GUARD("test_a_partial_list_passes_when_only_hosts_is_set_and_is_refused_when_it_is_not")],
    ),
    Case(
        "only-hosts: the apply guard takes a place outside the host list when names were given",
        [Edit(GATED_APPLY, RANGE_CHECK, "")],
        [ONLY_HOSTS_APPLY_GUARD("test_a_list_that_names_a_place_outside_the_host_list_is_refused_with_only_hosts_set")],
    ),
    Case(
        "only-hosts: the apply guard takes hosts that were not planned when names were given",
        [Edit(GATED_APPLY, '[ "$digest" = "$PLANNED_DIGEST" ] || fail "The hosts are not the hosts that were planned."', ":")],
        [ONLY_HOSTS_APPLY_GUARD("test_the_host_digest_still_binds_the_host_list_with_only_hosts_set")],
    ),
    # settled_hosts and the hosts the apply names.
    Case(
        "settled hosts: a failed plan still names its hosts",
        [in_copy(GATED_APPLY, "checks", '&& [ "$DRY_RUN" != true ] && [ "$PLAN" = success ]; then', '&& [ "$DRY_RUN" != true ]; then')],
        [SETTLED_HOSTS("test_a_run_that_reaches_no_host_or_is_a_dry_run_or_whose_plan_did_not_pass_names_nothing")],
    ),
    Case(
        "settled hosts: a dry run names its hosts",
        [in_copy(GATED_APPLY, "checks", 'if [ "$DELIVERY" = true ] && [ "$DRY_RUN" != true ] && [ "$PLAN" = success ]; then', 'if [ "$DELIVERY" = true ] && [ "$PLAN" = success ]; then')],
        [SETTLED_HOSTS("test_a_run_that_reaches_no_host_or_is_a_dry_run_or_whose_plan_did_not_pass_names_nothing")],
    ),
    Case(
        "settled hosts: a name that is not a host name is kept",
        [in_copy(GATED_APPLY, "checks", '[[ "$name" =~ $name_re ]] || continue', "true", 3)],
        [SETTLED_HOSTS("test_a_name_that_is_not_a_host_name_is_left_out_and_nothing_runs")],
    ),
    Case(
        "settled hosts: the hosts the apply settled are not named",
        [in_copy(GATED_APPLY, "checks", "for name in $APPLIED_HOSTS; do", "for name in; do")],
        [SETTLED_HOSTS("test_a_clean_host_that_the_apply_never_covered_stays_named_beside_the_hosts_it_applied")],
    ),
    Case(
        "settled hosts: a host that plans clean and then fails its apply is named",
        [in_copy(GATED_APPLY, "checks", 'if [ "$APPLY" != skipped ] && printf \'%s\\n\' "$apply_set" | grep -qxF -- "$name"; then', "if false; then")],
        [
            SETTLED_HOSTS("test_a_host_that_planned_clean_and_was_applied_is_named_only_if_its_apply_passed"),
            SETTLED_HOSTS("test_a_red_apply_names_the_hosts_that_passed_and_none_that_failed"),
        ],
    ),
    Case(
        "settled hosts: a clean host is dropped from the names though the apply never ran",
        [in_copy(GATED_APPLY, "checks", 'if [ "$APPLY" != skipped ] && printf', "if printf")],
        [SETTLED_HOSTS("test_when_the_apply_never_ran_every_clean_host_is_named_once_sorted")],
    ),
    Case(
        "settled hosts: the hosts only-hosts held back are not named",
        [in_copy(GATED_APPLY, "checks", "for name in $UNNAMED_CHANGING_HOSTS; do", "for name in; do")],
        [SETTLED_HOSTS("test_the_hosts_that_only_hosts_held_back_are_named_sorted_and_are_not_settled")],
    ),
    Case(
        "settled hosts: an applied name the plan did not choose is settled",
        [in_copy(GATED_APPLY, "checks", '              printf \'%s\\n\' "$apply_set" | grep -qxF -- "$name" || continue\n', "")],
        [
            SETTLED_HOSTS("test_a_name_that_two_planned_hosts_shared_is_never_settled_whatever_the_apply_did"),
            SETTLED_HOSTS("test_an_applied_name_is_settled_only_when_the_plan_chose_it"),
        ],
    ),
    Case(
        "settled hosts: the apply names a host whose name the plan did not choose",
        [Edit(GATED_APPLY, ' --allowed "$APPLY_NAMES")', ")")],
        [
            APPLIED_HOSTS("test_a_name_the_plan_did_not_choose_is_named_for_no_host_whichever_of_two_sharing_it_passed"),
            APPLIED_HOSTS("test_a_host_that_passed_is_named_only_when_the_plan_chose_its_name"),
        ],
    ),
    Case(
        "host select (script): names ignores the names the plan chose",
        [Edit(HOST_SELECT, "if args.allowed is not None:", "if False:")],
        [HOST_SELECT_COMMANDS("test_names_keeps_only_the_names_the_plan_chose_so_a_shared_name_is_out_when_one_host_passed")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "settled hosts: a name that two applied hosts share is named",
        [Edit(HOST_SELECT, "    single = only_once(names)\n", "    single = frozenset(names)\n")],
        [APPLIED_HOSTS("test_a_name_that_two_applied_hosts_share_is_named_for_neither")],
    ),
    Case(
        "settled hosts: a host whose apply and second run have not both passed is named",
        [
            Edit(
                GATED_APPLY,
                '            ask "$1" "$2" "apply" "10:applied" "0:unchanged"\n            first="$REPLY_VERDICT"\n',
                '            ask "$1" "$2" "apply" "10:applied" "0:unchanged"\n            first="$REPLY_VERDICT"\n            printf \'%s\\n\' "$REPLY_PLAYBOOK" > "$fanout/$(printf \'%05d\' "$1").fanout.playbook"\n',
            ),
            Edit(
                GATED_APPLY,
                "            printf '%s\\n' \"$REPLY_PLAYBOOK\" > \"$fanout/$(printf '%05d' \"$1\").fanout.playbook\"\n          }",
                "          }",
            ),
        ],
        [APPLIED_HOSTS("test_a_host_whose_second_run_changed_something_is_not_named")],
    ),
    Case(
        "settled hosts: the apply names no host",
        [Edit(GATED_APPLY, "            printf '%s\\n' \"$REPLY_PLAYBOOK\" > \"$fanout/$(printf '%05d' \"$1\").fanout.playbook\"\n", "")],
        [APPLIED_HOSTS("test_every_host_that_passed_both_runs_is_named_by_its_playbook")],
    ),
    Case(
        "settled hosts: the apply writes its names after the exits a red run takes",
        [
            Edit(
                GATED_APPLY,
                '          echo "applied_hosts=$applied_hosts" >> "$GITHUB_OUTPUT"\n',
                "",
            ),
            Edit(
                GATED_APPLY,
                '            fail "$failed host(s) failed their apply: $failed_hosts. The other planned hosts were still applied; the run is red."\n          fi\n',
                '            fail "$failed host(s) failed their apply: $failed_hosts. The other planned hosts were still applied; the run is red."\n          fi\n          echo "applied_hosts=$applied_hosts" >> "$GITHUB_OUTPUT"\n',
            ),
        ],
        [APPLIED_HOSTS("test_the_names_are_written_before_the_step_can_end_red")],
    ),
    # The record of the previous run is read from any run of the default branch that had a plan.
    Case(
        "task record: a run of another branch in the list is read",
        [
            Edit(
                TASK_RECORD,
                'if int(r["id"]) < int(run_id) and r.get("head_branch") == branch and r.get("event") in ACCEPTED_EVENTS),',
                'if int(r["id"]) < int(run_id) and r.get("event") in ACCEPTED_EVENTS),',
            ),
        ],
        [
            FIND_PREVIOUS("test_a_run_of_another_branch_is_never_read_though_the_list_holds_it"),
            FIND_PREVIOUS("test_only_a_run_of_another_branch_in_the_list_gives_no_record"),
        ],
        TASK_RECORD_TESTS,
    ),
    Case(
        "task record: a run of a kind that has no plan is read",
        [
            Edit(
                TASK_RECORD,
                'if int(r["id"]) < int(run_id) and r.get("head_branch") == branch and r.get("event") in ACCEPTED_EVENTS),',
                'if int(r["id"]) < int(run_id) and r.get("head_branch") == branch),',
            ),
        ],
        [FIND_PREVIOUS("test_a_run_of_a_kind_that_has_no_plan_is_never_read_though_the_list_holds_it")],
        TASK_RECORD_TESTS,
    ),
    Case(
        "task record: the list of runs is not asked for by branch",
        [Edit(TASK_RECORD, '"-f", f"branch={branch}", "-f", "per_page=30"', '"-f", "per_page=30"')],
        [FIND_PREVIOUS("test_the_run_record_names_the_workflow_and_the_default_branch_and_the_list_is_not_filtered_by_event")],
        TASK_RECORD_TESTS,
    ),
    Case(
        "task record: the list of runs is filtered by the event of the run that asks",
        [Edit(TASK_RECORD, '"-f", f"branch={branch}", "-f", "per_page=30"', '"-f", f"event={event}", "-f", f"branch={branch}", "-f", "per_page=30"')],
        [
            FIND_PREVIOUS("test_the_run_record_names_the_workflow_and_the_default_branch_and_the_list_is_not_filtered_by_event"),
        ],
        TASK_RECORD_TESTS,
    ),
    Case(
        "task record: a schedule run and a manual run have no record to read",
        [Edit(TASK_RECORD, 'ACCEPTED_EVENTS = ("push", "schedule", "workflow_dispatch")', 'ACCEPTED_EVENTS = ("push",)')],
        [
            FIND_PREVIOUS("test_a_record_of_a_schedule_run_or_a_manual_run_is_read_as_a_push_run_is"),
            FIND_PREVIOUS("test_the_run_that_asks_may_be_a_schedule_run_or_a_manual_run_too"),
        ],
        TASK_RECORD_TESTS,
    ),
    Case(
        "task record: a run on another branch reads the record of the default branch",
        [Edit(TASK_RECORD, "event in ACCEPTED_EVENTS and head_branch == branch):", "event in ACCEPTED_EVENTS):")],
        [FIND_PREVIOUS("test_a_run_on_another_branch_asks_for_nothing")],
        TASK_RECORD_TESTS,
    ),
    # The same controls, at the script's own tests.
    Case(
        "host select (script): a clean host that is not named is applied all the same",
        [Edit(HOST_SELECT, NARROWING, "True")],
        [HOST_SELECT_ROWS("test_a_named_clean_host_is_applied_and_a_clean_host_not_named_is_not")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "host select (script): a host that would change is applied whether or not it is named",
        [Edit(HOST_SELECT, CHOSEN, 'row.verdict == "changes" or (row.verdict == "clean" and ' + NARROWING + ")")],
        [HOST_SELECT_ROWS("test_a_host_that_would_change_and_is_not_named_is_never_applied_and_is_listed")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "host select (script): a name that no host answers with turns the list into no list",
        [Edit(HOST_SELECT, NARROWING, "(not wanted.intersection(r.name for r in rows) or row.name in wanted)")],
        [HOST_SELECT_ROWS("test_a_name_that_no_host_answers_with_selects_nothing")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "host select (script): two hosts with one name do not refuse a selection by name",
        [Edit(HOST_SELECT, "if wanted and single != answered:", "if False:")],
        [HOST_SELECT_ROWS("test_two_hosts_with_one_name_refuse_a_selection_by_name")],
        HOST_SELECT_TESTS,
    ),
    Case(
        "host select (script): a playbook name may be upper case",
        [Edit(HOST_SELECT, 'NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")', 'NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")')],
        [HOST_SELECT_NAMES("test_a_playbook_that_is_no_host_name_stands_for_no_host")],
        HOST_SELECT_TESTS,
    ),
    # A schedule or a manual run is a delivery, so run-shards-on-delivery keeps its cost down as on a push.
    Case(
        "delivery cost: the input that skips the shards reads the event and so misses a schedule",
        [Edit(GATED_APPLY, 'if [ "$DELIVERY" = true ] && [ "$RUN_SHARDS_ON_DELIVERY" = false ]; then', 'if [ "$DELIVERY" = true ] && [ "${EVENT_NAME:-}" = push ] && [ "$RUN_SHARDS_ON_DELIVERY" = false ]; then')],
        [SCHEDULED_SHARDS("test_a_schedule_and_a_manual_run_are_deliveries_so_the_input_that_skips_the_shards_holds_for_them")],
    ),
]
