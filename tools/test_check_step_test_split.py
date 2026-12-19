"""Tests of tools/check_step_test_split.py: a class dropped from, or repeated in, the two step-test jobs goes red.

The real-files test is the one the sabotage proof breaks (tools/sabotage_proof/cases/step_split.py).
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from types import ModuleType

from check_step_test_split import JOBS, MODULE, REPO, WORKFLOW, problems, test_classes

FIXTURE_MODULE = """import unittest


class AlphaTests(unittest.TestCase):
    pass


class BetaTests(AlphaTests):
    pass


class GammaTests(unittest.TestCase):
    pass


class Helper:
    pass
"""


def workflow(first: str, second: str) -> str:
    return (
        "jobs:\n"
        "  unit-tests:\n"
        "    steps:\n"
        "      - run: cd tools && python3 -m unittest test_ansible_gated_apply." + first + "\n"
        "  sabotage:\n"
        "    steps:\n"
        "      - run: echo test_ansible_gated_apply.AlphaTests\n"
        "  unit-tests-second-half:\n"
        "    steps:\n"
        "      - run: cd tools && python3 -m unittest test_ansible_gated_apply." + second + "\n"
    )


class FixtureTests(unittest.TestCase):
    def test_a_complete_split_passes(self) -> None:
        text = workflow("AlphaTests test_ansible_gated_apply.BetaTests", "GammaTests")
        self.assertEqual(problems(text, FIXTURE_MODULE), [])

    def test_a_class_the_module_defines_but_no_list_names_is_missing(self) -> None:
        text = workflow("AlphaTests", "GammaTests")
        self.assertEqual(
            problems(text, FIXTURE_MODULE),
            ["missing: BetaTests is in neither job's list, so it never runs"],
        )

    def test_a_class_named_in_both_jobs_is_duplicated(self) -> None:
        text = workflow(
            "AlphaTests test_ansible_gated_apply.BetaTests",
            "GammaTests test_ansible_gated_apply.BetaTests",
        )
        self.assertEqual(
            problems(text, FIXTURE_MODULE),
            ["duplicated: BetaTests is listed 2 times (unit-tests and unit-tests-second-half)"],
        )

    def test_a_listed_name_the_module_does_not_define_is_unknown(self) -> None:
        text = workflow(
            "AlphaTests test_ansible_gated_apply.BetaTests",
            "GammaTests test_ansible_gated_apply.ZetaTests",
        )
        self.assertEqual(
            problems(text, FIXTURE_MODULE),
            [
                "unknown: ZetaTests is listed but is not a TestCase class of test_ansible_gated_apply.py"
            ],
        )

    def test_a_subclass_of_a_test_class_is_a_test_class_and_a_helper_is_not(self) -> None:
        self.assertEqual(test_classes(FIXTURE_MODULE), {"AlphaTests", "BetaTests", "GammaTests"})

    def test_a_name_in_another_job_does_not_count_as_listed(self) -> None:
        # The fixture's sabotage job names AlphaTests; that job is not one of the two lists.
        text = workflow("BetaTests", "GammaTests")
        self.assertEqual(
            problems(text, FIXTURE_MODULE),
            ["missing: AlphaTests is in neither job's list, so it never runs"],
        )


class ModuleLoadError(ImportError):
    """The apply module could not be loaded for the discovery check."""


def load_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("apply_module_for_split_check", path)
    if spec is None or spec.loader is None:
        raise ModuleLoadError
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RealFilesTests(unittest.TestCase):
    def test_the_real_files_name_every_class_exactly_once(self) -> None:
        self.assertEqual(problems(WORKFLOW.read_text(), MODULE.read_text()), [])

    def test_the_guard_finds_the_same_classes_as_unittest_runs(self) -> None:
        module = load_module(MODULE)
        ran = {
            name
            for name, value in vars(module).items()
            if isinstance(value, type)
            and issubclass(value, unittest.TestCase)
            and value.__module__ == module.__name__
        }
        derived = test_classes(MODULE.read_text())
        self.assertEqual(derived, ran)
        self.assertGreater(len(derived), 0)

    def test_the_two_jobs_are_the_ones_the_guard_reads(self) -> None:
        self.assertEqual(JOBS, ("unit-tests", "unit-tests-second-half"))
        self.assertTrue((REPO / "tools/check_step_test_split.py").is_file())


if __name__ == "__main__":
    unittest.main()
