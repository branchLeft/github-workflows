"""Tests of the total cap in .github/actions/ssh-check-hosts/action.yml (workspace#5151 option a).

The accounting is inline bash in the action's plan step, so these tests read that step's run block
and pin the lines that decide what counts toward total_cap. Each rule has a sabotage in the PR:
counting a clean host, or letting an over-cap total through, turns a test red.
"""

from __future__ import annotations

import unittest
from pathlib import Path

ACTION = Path(__file__).resolve().parent.parent / ".github/actions/ssh-check-hosts/action.yml"


def plan_run_block() -> str:
    # The action is read as text (no YAML library: the CI step runs with the stdlib only). The
    # accounting is in the one file that holds total_cap; the assertion below keeps it that way.
    text = ACTION.read_text(encoding="utf-8")
    if text.count("total_cap=1000000") != 1:
        raise AssertionError("expected exactly one total_cap=1000000 in the action")
    return text


class TotalCapTests(unittest.TestCase):
    def setUp(self) -> None:
        # Whitespace-normalised, so the tests do not depend on the step's indentation.
        self.run = "\n".join(line.strip() for line in plan_run_block().splitlines())

    def test_cap_is_unchanged(self) -> None:
        self.assertIn("total_cap=1000000", self.run)
        self.assertIn("per_host_cap=350000", self.run)

    def test_clean_hosts_do_not_count(self) -> None:
        # Red if the clean-host guard is removed, so unchanged hosts are counted toward the cap.
        self.assertIn('total_part=0\nif [ "$verdict" != clean ]; then\ntotal_part=$size', self.run)

    def test_withheld_check_uses_counted_part(self) -> None:
        # Red if the cap check reads the whole size, not the counted part.
        self.assertIn('[ $((total_bytes + total_part)) -gt "$total_cap" ]', self.run)
        self.assertNotIn("total_bytes + size)) -gt", self.run)

    def test_over_cap_total_is_withheld(self) -> None:
        # Red if the over-cap total no longer withholds the host.
        self.assertIn(
            'elif [ "$size" -gt "$per_host_cap" ] || [ $((total_bytes + total_part)) -gt "$total_cap" ]; then\nshow=false',
            self.run,
        )

    def test_clean_output_not_in_summary(self) -> None:
        # Red if a clean host's whole output is written to the job summary again (Medium 1 of review):
        # a clean host writes only its look lines, through the grep, never the cat of its output.
        self.assertIn('if [ "$verdict" = clean ]; then\ntr -d \'\\r\' < "$cleaned" | grep -E "$look_re"', self.run)
        self.assertIn('else\ncat "$cleaned"', self.run)

    def test_only_shown_counted_part_is_added(self) -> None:
        self.assertIn('if [ "$show" = true ]; then\ntotal_bytes=$((total_bytes + total_part))', self.run)


if __name__ == "__main__":
    unittest.main()
