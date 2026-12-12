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
        "changed tasks: the templated names that fit are listed beside the fixed one",
        [Edit(CHANGED_TASKS, "    return exact or fitting\n", "    return exact + fitting\n")],
        [NAMES("test_a_fixed_name_beats_a_templated_name_that_also_fits")],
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
        [Edit(CHANGED_TASKS, "    except SourceError:\n        return [count_only]\n", "    except SourceError:\n        rows = []\n")],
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
