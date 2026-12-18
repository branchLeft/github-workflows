"""The deploy wrapper's last lines that a failed host's apply prints, and what keeps them to one named task."""

from __future__ import annotations

from ..files import GATED_APPLY, TAIL
from ..model import Case, Edit, Suite
from ..suites import APPLY

NAMED_BLOCK_TESTS = Suite("NamedTaskPrints")
OTHER_TASKS = Suite("OtherTasksNeverPrint")
CLEAN = Suite("CleanLines")
CAP = Suite("Cap")
SCAN_GATE_TEST = "test_a_secret_hit_anywhere_in_the_file_prints_no_wrapper_block"

CASES: list[Case] = [
    Case(
        "wrapper tail: the exact-name match is broken, so another task's block can print",
        [Edit(TAIL, "    return header == task or header.endswith(ROLE_SEPARATOR + task)", "    return task in header")],
        [OTHER_TASKS("test_a_task_whose_name_only_contains_the_named_one_does_not_match")],
        tests="tools/test_host_task_tail.py",
    ),
    Case(
        "wrapper tail: every task's block is read, not only the named one",
        [Edit(TAIL, "            inside = raw.startswith(\"TASK [\") and is_named(header_name(raw) or \"\", task)", "            inside = True")],
        [OTHER_TASKS("test_another_tasks_block_with_a_marker_line_never_prints")],
        tests="tools/test_host_task_tail.py",
    ),
    Case(
        "wrapper tail: the defanging is dropped, so a line can start a workflow command",
        [Edit(TAIL, '        text = "?" + text', "        pass")],
        [CLEAN("test_a_line_with_leading_space_then_add_mask_cannot_be_a_command")],
        tests="tools/test_host_task_tail.py",
    ),
    Case(
        "wrapper tail: the cap of twenty lines is dropped",
        [Edit(TAIL, "    for line in block_lines(text, args.task)[: max(args.max_lines, 0)]:", "    for line in block_lines(text, args.task):")],
        [CAP("test_at_most_twenty_lines_print")],
        tests="tools/test_host_task_tail.py",
    ),
    Case(
        "wrapper tail: the secret scan no longer gates the block",
        [Edit(GATED_APPLY, 'if [ "$scan_hits" = none ] && [ -s "$errfile" ]; then', 'if [ -s "$errfile" ]; then')],
        [APPLY(SCAN_GATE_TEST)],
    ),
]
