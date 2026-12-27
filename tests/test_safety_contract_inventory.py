"""Static inventory contracts for safety-gap tests.

The stale-owned rule case is intentionally an expected failure until the
runtime can prove generation ownership. Keep the test in the suite so a future
change cannot silently delete the safety signal while leaving CI green.
"""
from __future__ import annotations

import ast
from pathlib import Path
import unittest


WATCHDOG_INVARIANTS = Path(__file__).with_name("test_watchdog_invariants.py")
STALE_OWNED_TEST = "test_stale_owned_priority_rules_must_recover_safely"


class SafetyContractInventory(unittest.TestCase):
    def test_stale_owned_gap_is_collected_as_expected_failure(self):
        source = WATCHDOG_INVARIANTS.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(WATCHDOG_INVARIANTS))

        methods = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == STALE_OWNED_TEST
        ]
        self.assertEqual(
            len(methods),
            1,
            "the stale-owned safety contract must exist exactly once",
        )

        decorators = methods[0].decorator_list
        expected_failure = any(
            isinstance(decorator, ast.Attribute)
            and decorator.attr == "expectedFailure"
            and isinstance(decorator.value, ast.Name)
            and decorator.value.id == "unittest"
            for decorator in decorators
        )
        self.assertTrue(
            expected_failure,
            "the stale-owned gap must remain an explicit unittest.expectedFailure",
        )


if __name__ == "__main__":
    unittest.main()
