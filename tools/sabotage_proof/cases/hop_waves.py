"""A host that is a hop for others is applied only after the hosts reached through it have ended, and a failure never stops a later wave."""

from __future__ import annotations

from ..files import GATED_APPLY, HOST_FANOUT_TESTS
from ..model import Case, Edit
from ..suites import HOP_WAVES

FANOUT = ".github/actions/ssh-check-hosts/host_fanout.py"
ORDERED = "test_the_first_hop_is_applied_last_and_the_second_hop_before_it_after_every_other_host_has_ended"
FAILED_WAVE = "test_a_failed_host_of_an_earlier_wave_does_not_stop_a_later_wave"
SECOND_HOP_ALONE = "test_the_second_hop_alone_is_a_second_wave"
FIRST_HOP_ALONE = "test_the_first_hop_alone_is_a_second_wave_of_its_own"
TABLE = "test_the_table_shows_every_selected_host_with_its_wave_and_the_record_holds_it_too"
ONE_AT_A_TIME = "test_one_at_a_time_applies_the_hops_last_second_hop_then_first_hop_and_every_other_host_in_its_order"
UNREADABLE = "test_a_selected_host_that_cannot_be_compared_with_a_hop_refuses_before_any_host_or_key"

CASES: list[Case] = [
    Case(
        "hop waves: a serial report walks the hosts in numeric order, so a hop after a failed plain host is reported failed",
        [Edit(FANOUT, "    visit = list(numbers) if order is None else list(order)", "    visit = list(numbers)")],
        ["ReportTests.test_a_serial_run_in_apply_order_marks_the_hops_not_run_when_a_plain_host_fails"],
        HOST_FANOUT_TESTS,
    ),
    Case(
        "hop waves: one at a time, the apply order is the list's order, so a hop is applied first",
        [Edit(FANOUT, "    return sorted(waves, key=lambda number: (waves[number], number))", "    return sorted(waves, key=lambda number: (1, number))")],
        [HOP_WAVES(ONE_AT_A_TIME)],
    ),
    Case(
        "hop waves: one at a time, the loop does not follow the waves' order",
        [Edit(GATED_APPLY, '            done < "$fanout/order.txt"', '            done < <(sort -n "$fanout/order.txt")')],
        [HOP_WAVES(ONE_AT_A_TIME)],
    ),
    Case(
        "hop waves: the first hop is applied in wave 1 with the hosts reached through it",
        [Edit(FANOUT, "            if address == first:\n                wave = 3", "            if address == first:\n                wave = 1")],
        [HOP_WAVES(ORDERED), HOP_WAVES(FIRST_HOP_ALONE)],
    ),
    Case(
        "hop waves: the second hop is applied in wave 1 with the hosts reached through it",
        [Edit(FANOUT, "if second is not None and address == second:\n                wave = 2", "if second is not None and address == second:\n                wave = 1")],
        [HOP_WAVES(ORDERED), HOP_WAVES(SECOND_HOP_ALONE)],
    ),
    Case(
        "hop waves: the hops are told by the whole destination, so another user hides them",
        [Edit(FANOUT, "    return found.group(1).lower()", "    return found.group(0).lower()")],
        [HOP_WAVES(ORDERED)],
    ),
    Case(
        "hop waves: the hops are told with the case of the name kept",
        [Edit(FANOUT, "    return found.group(1).lower()", "    return found.group(1)")],
        [HOP_WAVES(ORDERED)],
    ),
    Case(
        "hop waves: a wave is started without waiting for the one before it to end",
        [Edit(GATED_APPLY, '              done <<< "$HOSTS"\n              wait\n              if [ "$in_wave" -gt 0 ]; then', '              done <<< "$HOSTS"\n              if [ "$in_wave" -gt 0 ]; then')],
        [HOP_WAVES(ORDERED)],
    ),
    Case(
        "hop waves: a failure in a wave stops the waves after it",
        [
            Edit(
                GATED_APPLY,
                '              wait\n              if [ "$in_wave" -gt 0 ]; then',
                '              wait\n              if grep -qvx 0 "$fanout"/*.fanout.exit; then break; fi\n              if [ "$in_wave" -gt 0 ]; then',
            ),
        ],
        [HOP_WAVES(FAILED_WAVE)],
    ),
    Case(
        "hop waves: a selected host that cannot be read is taken for no hop",
        [
            Edit(
                FANOUT,
                '                raise WaveError("host", number) from None',
                '                address = ""',
            ),
        ],
        [HOP_WAVES(UNREADABLE)],
    ),
    Case(
        "hop waves: the waves are not given to the report, so the table has no wave",
        [Edit(GATED_APPLY, '            report_args+=(--waves "$fanout/waves.txt")', "            true")],
        [HOP_WAVES(TABLE)],
    ),
    Case(
        "hop waves: the waves file holds no host, so no host is put in any wave",
        [Edit(GATED_APPLY, '          python3 "$fanout_script" waves --out "$fanout/waves.txt" || fail "The hosts could not be put in waves."', '          : > "$fanout/waves.txt"')],
        [HOP_WAVES(ORDERED)],
    ),
]
