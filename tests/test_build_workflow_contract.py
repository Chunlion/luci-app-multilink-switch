"""Static contracts for the build workflow action pins.

These checks inspect source text only. They keep the CI action runtime on the
verified Node24 commits while guarding the workflow's existing permissions,
triggers, artifact semantics, and optional BrowserView gate.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".github/workflows/build.yml"


class BuildWorkflowContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = BUILD.read_text(encoding="utf-8")

    def test_build_actions_are_pinned_to_verified_node24_commits(self):
        expected_counts = {
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1 (Node24)": 2,
            "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v4.3.0 (Node24)": 1,
            "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2 (Node24)": 2,
        }
        for action, count in expected_counts.items():
            self.assertEqual(self.workflow.count(action), count, action)
        for stale in (
            "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
            "actions/cache@0057852bfaa89a56745cba8c7296529d2fc39830",
            "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
        ):
            self.assertNotIn(stale, self.workflow)

    def test_ci_permissions_and_triggers_remain_unchanged(self):
        self.assertIn("on:\n  push:\n  pull_request:\n  workflow_dispatch:\n", self.workflow)
        self.assertIn("permissions:\n  contents: read\n", self.workflow)
        self.assertNotIn("contents: write", self.workflow)
        self.assertIn("matrix:\n        version: ['24.10.7', '25.12.2']", self.workflow)
        self.assertIn("key: immutable-sdk-${{ runner.os }}-${{ matrix.version }}-ramips-mt7621", self.workflow)

    def test_browser_gate_and_artifact_contracts_remain_unchanged(self):
        self.assertIn(
            "if: ${{ github.event_name == 'workflow_dispatch' && inputs.browser_tests }}",
            self.workflow,
        )
        self.assertIn("CDW_BROWSER_TESTS: '1'", self.workflow)
        self.assertIn("tests.test_ui_rpc.BrowserView -v", self.workflow)
        self.assertIn("if: ${{ always() }}", self.workflow)
        self.assertIn("if-no-files-found: error", self.workflow)
        self.assertIn("retention-days: 14", self.workflow)


if __name__ == "__main__":
    unittest.main()
