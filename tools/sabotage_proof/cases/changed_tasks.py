"""The naming of the tasks a host would change, from the repository's own source and nothing the host printed.

The script is changed_tasks.py and its call is in the report step of the action. Each case breaks one line.
"""

from __future__ import annotations

from ..files import ACTION, CHANGED_TASKS, CHANGED_TASKS_TESTS
from ..model import Case, Edit, Suite
from ..suites import CHANGED_TASK_LOG, STRUCTURE

NAMES = Suite("NameTests")
CAPS = Suite("CapTests")
FAIL_CLOSED = Suite("FailClosedTests")
GH_SOURCE = Suite("GhSourceTests")
COMMAND = Suite("CommandTests")
TIME_BOUND = Suite("TimeBoundTests")

NAMED_PRINTED_BACK = (
    "    if not found or len(found) > MAX_CANDIDATES:\n        return unnamed\n",
    '    if not found or len(found) > MAX_CANDIDATES:\n        return f"changed task: role={role}; task=[{rendered}]; {tail}"\n',
)
CALL = 'if [ "$kind" = drift ] && [ -n "$ROLES_DIR" ]; then'
RUN = '--roles-dir "$ROLES_DIR" 2> /dev/null) || changed_lines=""'

CASES: list[Case] = [
    # What a task is called is read from the source, and the rendered name a host printed is never shown.
    Case(
        "changed tasks: a name no source name matches is printed as the host rendered it",
        [Edit(CHANGED_TASKS, *NAMED_PRINTED_BACK)],
        [
            NAMES("test_a_rendered_name_that_no_source_name_matches_is_not_printed_either"),
            NAMES("test_a_templated_name_with_too_little_fixed_text_matches_nothing"),
            NAMES("test_more_candidates_than_the_cap_gives_the_fixed_unnamed_row"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a templated source name keeps its template, and with it the way to a value",
        [Edit(CHANGED_TASKS, 'TEMPLATE.sub("...", name)', "name")],
        [NAMES("test_a_rendered_name_holding_an_address_or_a_hostname_is_never_printed")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a role the source does not hold is printed from the header",
        [
            Edit(
                CHANGED_TASKS,
                '    if role not in roles:\n        return f"changed task: unnamed task in a role not found in the source; {tail}"\n',
                '    if not role:\n        return f"changed task: unnamed task in a role not found in the source; {tail}"\n',
            ),
        ],
        [
            NAMES("test_a_role_the_source_does_not_hold_is_not_named"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a secret-looking source name is shown",
        [Edit(CHANGED_TASKS, '    if detect([shown], [], []):\n        shown = "not shown"\n', '    if False:\n        shown = "not shown"\n')],
        [NAMES("test_a_source_name_that_reads_as_a_secret_is_not_shown_but_its_place_is")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: of several names that fit, one is printed as certain",
        [Edit(CHANGED_TASKS, '    shown = names.pop() if len(names) == 1 else f"one of {len(found)} source names"\n', "    shown = sorted(names)[0]\n")],
        [
            NAMES("test_a_fixed_name_and_a_templated_name_that_both_fit_are_both_pointed_at_and_neither_is_chosen"),
            NAMES("test_two_source_names_that_fit_are_both_pointed_at_and_neither_is_chosen"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: only the fixed name is listed when a fixed and a templated name both fit",
        [Edit(CHANGED_TASKS, "        if test is not None and test(rendered):\n            found.append(task)\n", "        if test is not None and test(rendered):\n            found.append(task)\n            if task.name == rendered:\n                return [task]\n")],
        [NAMES("test_a_fixed_name_and_a_templated_name_that_both_fit_are_both_pointed_at_and_neither_is_chosen")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a rendered name of any length is matched",
        [Edit(CHANGED_TASKS, "    if len(rendered) > NAME_LIMIT:\n        return []\n", "    if False:\n        return []\n")],
        [NAMES("test_a_rendered_name_over_the_limit_is_never_matched_and_the_row_names_the_role_alone")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a name of templates is matched by backtracking",
        [
            Edit(
                CHANGED_TASKS,
                "    return lambda rendered: fits_pieces(pieces, rendered)\n",
                '    pattern = re.compile("^" + ".+?".join(re.escape(piece) for piece in pieces) + "$", re.DOTALL)\n    return lambda rendered: pattern.match(rendered) is not None\n',
            )
        ],
        [NAMES("test_a_name_of_eight_templates_is_matched_in_one_pass_whatever_the_header")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a gap left by a template may hold no character",
        [Edit(CHANGED_TASKS, "    return at + 1 <= end\n", "    return at <= end\n")],
        [NAMES("test_a_name_of_templates_matches_with_at_least_one_character_in_each_gap")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a name option of a module is read as the name of a task",
        [Edit(CHANGED_TASKS, "        if bare is not None and len(bare.group(1)) == key_column:\n", "        if bare is not None:\n")],
        [NAMES("test_a_name_option_of_a_module_is_not_read_as_the_name_of_a_task")],
        CHANGED_TASKS_TESTS,
    ),
    # Any trouble in the reading gives the count only.
    Case(
        "changed tasks: an output with no task header is named all the same",
        [Edit(CHANGED_TASKS, "    if total == 0 or not named or source is None:\n", "    if total == 0 or source is None:\n")],
        [
            FAIL_CLOSED("test_an_output_with_no_task_header_prints_the_count_only"),
            FAIL_CLOSED("test_an_output_that_is_not_ansible_output_prints_the_count_only"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a source that cannot be read leaves an empty list and no count",
        [Edit(CHANGED_TASKS, "    except SourceError:\n        return [count_only(label, total)]\n", "    except SourceError:\n        rows = []\n")],
        [
            FAIL_CLOSED("test_a_source_that_cannot_be_read_prints_the_count_only"),
            GH_SOURCE("test_a_failed_listing_of_the_roles_gives_the_count_only"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a failure inside the report is not caught",
        [Edit(CHANGED_TASKS, "    except Exception:  # noqa: BLE001", "    except KeyError:  # noqa: BLE001")],
        [COMMAND("test_a_failure_inside_the_report_still_prints_the_count_and_exits_zero")],
        CHANGED_TASKS_TESTS,
    ),
    # The list is cut and says so, and the reading has bounds.
    Case(
        "changed tasks: the list is not cut",
        [Edit(CHANGED_TASKS, 'for row in rows[:max_rows]]', "for row in rows]")],
        [CAPS("test_the_list_is_cut_at_the_cap_and_says_how_many_rows_are_not_listed")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the list is cut and says nothing",
        [Edit(CHANGED_TASKS, "    if len(rows) > max_rows:\n", "    if False:\n")],
        [CAPS("test_the_list_is_cut_at_the_cap_and_says_how_many_rows_are_not_listed")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: any number of roles is read",
        [Edit(CHANGED_TASKS, "            if len(self.cache) >= MAX_ROLES_READ:\n", "            if False:\n")],
        [CAPS("test_at_most_five_roles_are_read_and_the_others_are_named_by_role_alone")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the reading has no time bound",
        [Edit(CHANGED_TASKS, "        if self.clock() > self.stop:\n", "        if False:\n")],
        [GH_SOURCE("test_the_time_given_to_the_reading_is_a_bound")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a middle piece of a name may touch the piece before it",
        [Edit(CHANGED_TASKS, "        found = rendered.find(piece, at + 1)\n", "        found = rendered.find(piece, at)\n")],
        [NAMES("test_a_name_of_templates_matches_with_at_least_one_character_in_each_gap")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the whole run has no time bound",
        [
            Edit(
                CHANGED_TASKS,
                "        out = bounded(bound_seconds(args.max_seconds), lambda: report(text, label, source, rows))\n",
                "        out = report(text, label, source, rows)\n",
            )
        ],
        [
            TIME_BOUND("test_a_reading_that_sleeps_past_the_bound_gives_the_count_line_and_exit_zero"),
            TIME_BOUND("test_a_reading_that_computes_past_the_bound_gives_the_count_line_and_exit_zero"),
            COMMAND("test_a_gh_that_never_answers_is_cut_at_the_bound_and_leaves_the_count_and_exit_zero"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the time bound may be asked for as long as is wanted",
        [Edit(CHANGED_TASKS, "    return min(requested, RUN_SECONDS)\n", "    return requested\n")],
        [TIME_BOUND("test_the_bound_is_thirty_seconds_at_most_whatever_is_asked")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the bound is longer than the thirty seconds",
        [Edit(CHANGED_TASKS, "RUN_SECONDS = 30.0\n", "RUN_SECONDS = 300.0\n")],
        [TIME_BOUND("test_the_bound_is_thirty_seconds_at_most_whatever_is_asked")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the time bound is left running after the report",
        [Edit(CHANGED_TASKS, "    finally:\n        signal.setitimer(signal.ITIMER_REAL, 0)\n", "    finally:\n        signal.setitimer(signal.ITIMER_REAL, 600)\n")],
        [TIME_BOUND("test_the_timer_is_off_again_when_the_run_ends_in_time_and_when_it_does_not")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: coloured output is not read as plain output",
        [Edit(CHANGED_TASKS, "    return CONTROL.sub(\"\", ANSI.sub(\"\", text))\n", "    return CONTROL.sub(\"\", text)\n")],
        [FAIL_CLOSED("test_coloured_output_is_read_as_plain_output")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: a host with no changed result found is said to have had none counted",
        [Edit(CHANGED_TASKS, "    if total == 0:\n        return f\"{label}: changed tasks: not read (no changed result found in the output)\"\n", "")],
        [FAIL_CLOSED("test_an_output_with_no_changed_result_does_not_say_that_none_were_counted")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: the headline counts the results the rows list apart",
        [Edit(CHANGED_TASKS, "task(s) with {total - outside} changed", "task(s) with {total} changed")],
        [FAIL_CLOSED("test_the_headline_counts_the_results_the_rows_name_and_not_the_ones_listed_apart")],
        CHANGED_TASKS_TESTS,
    ),
    Case(
        "changed tasks: any repository, commit or directory is asked for",
        [Edit(CHANGED_TASKS, '    if not (REPO.match(repo) and SHA.match(sha) and ROLES_DIR.match(roles_dir) and ".." not in parts):\n', "    if not REPO.match(repo):\n")],
        [
            GH_SOURCE("test_names_that_are_not_of_the_shapes_the_action_passes_make_no_source"),
            COMMAND("test_arguments_of_the_wrong_shape_leave_the_count_and_ask_nothing"),
        ],
        CHANGED_TASKS_TESTS,
    ),
    # The step that calls it.
    Case(
        "changed tasks: a host that failed or was withheld is named as changed",
        [Edit(ACTION, CALL, 'if [ -n "$ROLES_DIR" ]; then')],
        [
            CHANGED_TASK_LOG("test_a_host_that_failed_is_not_named_as_changed"),
            CHANGED_TASK_LOG("test_a_host_whose_diff_is_withheld_is_not_named"),
        ],
    ),
    Case(
        "changed tasks: the source is asked for with the directory empty",
        [Edit(ACTION, CALL, 'if [ "$kind" = drift ]; then')],
        [CHANGED_TASK_LOG("test_with_the_directory_empty_nothing_is_named_and_the_source_is_not_asked")],
    ),
    Case(
        "changed tasks: a script that fails fails the step",
        [Edit(ACTION, RUN, '--roles-dir "$ROLES_DIR" 2> /dev/null)')],
        [CHANGED_TASK_LOG("test_a_script_that_fails_changes_nothing_in_the_verdict")],
    ),
    Case(
        "changed tasks: what the script writes to its error stream reaches the log",
        [Edit(ACTION, RUN, '--roles-dir "$ROLES_DIR") || changed_lines=""')],
        [CHANGED_TASK_LOG("test_a_script_that_fails_changes_nothing_in_the_verdict")],
    ),
    Case(
        "changed tasks: the commit asked about is not the commit checked",
        [Edit(ACTION, '--sha "$SHA" --roles-dir', '--sha "" --roles-dir')],
        [CHANGED_TASK_LOG("test_a_host_that_would_change_names_each_changed_task_by_role_and_source_line")],
    ),
    Case(
        "changed tasks: the naming is off unless a caller turns it on",
        [Edit(ACTION, "    default: 'ansible/roles'\n", "    default: ''\n")],
        [STRUCTURE("test_the_action_inputs_outputs_and_defaults_are_the_declared_ones")],
    ),
]
