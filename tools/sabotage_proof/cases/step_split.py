"""The split of the apply self-test's classes over its two step-test jobs: a class dropped from either list goes red."""

from __future__ import annotations

from ..files import SELF_APPLY
from ..model import Case, Edit

CASES: list[Case] = [
    Case(
        "a test class dropped from the step-test lists is not noticed",
        [Edit(SELF_APPLY, " test_ansible_gated_apply.PinTests", "")],
        ["RealFilesTests.test_the_real_files_name_every_class_exactly_once"],
        tests="tools/test_check_step_test_split.py",
    ),
]
