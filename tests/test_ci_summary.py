"""Regression tests for the CI unittest summary helper."""
import contextlib
import importlib.util
import io
import pathlib
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SUMMARY_PATH = ROOT / "scripts" / "ci-test-summary.py"


def load_summary():
    spec = importlib.util.spec_from_file_location("ci_test_summary", SUMMARY_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError("unable to load ci-test-summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ImportedCase(unittest.TestCase):
    """Looks like a test when imported into another module."""

    def test_imported_case(self):
        pass


class SummaryLoader(unittest.TestCase):
    def test_loader_ignores_imported_testcase_classes(self):
        summary = load_summary()
        module = types.ModuleType("synthetic_summary_module")
        exec(
            "import unittest\n"
            "class LocalCase(unittest.TestCase):\n"
            "    def test_local_case(self):\n"
            "        pass\n",
            module.__dict__,
        )
        module.ImportedCase = ImportedCase

        suite = summary.LocalTestLoader().loadTestsFromModule(module)
        self.assertEqual(suite.countTestCases(), 1)

    def test_main_fails_when_a_pattern_collects_no_tests(self):
        summary = load_summary()
        original_patterns = summary.PATTERNS
        original_run_pattern = summary.run_pattern
        output = io.StringIO()
        summary.PATTERNS = ("missing-pattern-*.py",)
        summary.run_pattern = lambda pattern: unittest.TestResult()
        try:
            with contextlib.redirect_stdout(output):
                status = summary.main()
        finally:
            summary.PATTERNS = original_patterns
            summary.run_pattern = original_run_pattern

        self.assertEqual(status, 1)
        self.assertIn(
            "UNIT_TEST_SUITE_ERROR pattern=missing-pattern-*.py "
            "reason=no-tests-collected",
            output.getvalue(),
        )

    def test_main_fails_on_unexpected_successes(self):
        summary = load_summary()
        original_patterns = summary.PATTERNS
        original_run_pattern = summary.run_pattern
        output = io.StringIO()

        result = unittest.TestResult()
        result.testsRun = 1
        result.unexpectedSuccesses = [unittest.FunctionTestCase(lambda: None)]
        summary.PATTERNS = ("synthetic-pattern.py",)
        summary.run_pattern = lambda pattern: result
        try:
            with contextlib.redirect_stdout(output):
                status = summary.main()
        finally:
            summary.PATTERNS = original_patterns
            summary.run_pattern = original_run_pattern

        self.assertEqual(status, 1)
        self.assertIn("unexpected_successes=1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
